"""Database outbox. API queues only; a separately invoked worker delivers mail.

SMTP cannot provide exactly-once delivery. A durable 'sending' claim is never
retried, including after a crash, timeout or uncertain database commit.
"""
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import secrets
import smtplib
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import func, select
from app.models import CampaignRecipient, Coupon, MarketingCampaign, LoyaltyTierMilestone, Role, User
from app.services import loyalty
from app.services.coupons import aware, failure_reason
from app.services.orders import transaction
from app.services.email_settings import setting, sender, origin


def now():
    return datetime.now(timezone.utc)


def preference(db, user_id, enabled):
    with transaction(db):
        user = db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
        if enabled and not user.marketing_opt_in:
            user.marketing_consented_at = now()
            user.marketing_token = secrets.token_urlsafe(32)
        user.marketing_opt_in = enabled
    return {"marketing_opt_in": enabled}


def unsubscribe(db, token):
    with transaction(db):
        user = db.scalar(select(User).where(User.marketing_token == token).with_for_update())
        if user:
            user.marketing_opt_in = False
    return {"message": "Đã hủy đăng ký nhận email khuyến mãi."}


def campaign(db, ident, lock=False):
    query = select(MarketingCampaign).where(MarketingCampaign.id == ident)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    result = db.scalar(query)
    if result is None:
        raise HTTPException(404, "Không tìm thấy chiến dịch")
    return result


def check_coupon(db, c):
    if c.automatic_tier:
        from app.core.loyalty_policy import MEMBER_BENEFITS
        code = next(code for code, (target, _) in MEMBER_BENEFITS.items() if target == c.automatic_tier)
        coupon = db.scalar(select(Coupon).where(Coupon.code == code))
        from app.services.coupons import valid_benefit
        if coupon is None or not coupon.member_benefit or not valid_benefit(coupon) or not coupon.is_active:
            raise HTTPException(409, 'Membership benefit is not provisioned and active')
        return coupon
    coupon = db.get(Coupon, c.coupon_id)
    if (coupon is None or not coupon.is_active or not aware(coupon.starts_at) <= now() < aware(coupon.ends_at)
            or (coupon.usage_limit is not None and coupon.used_count >= coupon.usage_limit)
            or (coupon.target_tier != "all" and coupon.target_tier != c.target_tier)):
        raise HTTPException(409, "Coupon không khả dụng hoặc không phù hợp đối tượng")
    return coupon


def eligible(db, user, c, coupon):
    if not user or not user.is_active or user.role.name != "customer" or not user.marketing_opt_in or not user.marketing_token:
        return False
    user_tier = loyalty.tier(loyalty.balance(db, user.id))
    if c.automatic_tier:
        return user_tier == c.automatic_tier
    return (c.target_tier == "all" or c.target_tier == user_tier) and (
        failure_reason(db, coupon, user.id, max(coupon.min_order_vnd, 0), now()) is None)


def audience(db, c):
    coupon = check_coupon(db, c)
    return [u.id for u in db.scalars(select(User).join(Role).where(Role.name == "customer",
        User.is_active.is_(True), User.marketing_opt_in.is_(True)).order_by(User.id)) if eligible(db, u, c, coupon)]


def describe(db, c):
    counts = dict(db.execute(select(CampaignRecipient.delivery_status, func.count()).where(
        CampaignRecipient.campaign_id == c.id).group_by(CampaignRecipient.delivery_status)).all())
    return {k: getattr(c, k) for k in ("id", "campaign_name", "target_tier", "coupon_id", "subject", "content", "status", "created_by", "created_at", "sent_at")} | {
        "delivery_counts": {s: counts.get(s, 0) for s in ("pending", "sending", "sent", "failed", "unknown", "skipped")}}


def save(db, actor_id, payload, ident=None):
    with transaction(db):
        if ident is None:
            c = MarketingCampaign(**payload.model_dump(), created_by=actor_id, status="draft")
            db.add(c)
        else:
            c = campaign(db, ident, True)
            if c.status != "draft":
                raise HTTPException(409, "Chỉ được sửa bản nháp")
            for key, value in payload.model_dump().items():
                setattr(c, key, value)
        check_coupon(db, c)
        db.flush()
        result = describe(db, c)
    return result


def preview(db, ident):
    c = campaign(db, ident)
    coupon = check_coupon(db, c)
    return dict(subject=c.subject, content=c.content + "\n\nMã ưu đãi: " + coupon.code +
                "\nHủy đăng ký: [liên kết riêng cho từng khách hàng]", eligible_recipients=len(audience(db, c)))


def queue(db, ident):
    with transaction(db):
        c = campaign(db, ident, True)
        if c.status == "draft":
            recipients = audience(db, c)
            if not recipients:
                raise HTTPException(409, 'Không có người nhận đủ điều kiện')
            for user_id in recipients:
                db.add(CampaignRecipient(campaign_id=c.id, user_id=user_id, delivery_status="pending", attempt_count=0))
            c.status = "queued"
            db.flush()
        result = describe(db, c)
    return result


def smtp_send(message):
    # Fail closed. Local development/test must use a mock transport.
    if setting("MARKETING_EMAIL_ENABLED", "false").lower() != "true":
        raise RuntimeError("Marketing delivery disabled")
    from app.services.email_transport import send
    send(message)


def process_one(db, ident, *, dry_run=True, transport=None):
    """At most one recipient per invocation, with durable campaign-wide pacing.

    Each claim commits BEFORE SMTP. No order or payment transaction is involved.
    A stranded sending row needs manual SMTP reconciliation; never reset it.
    """
    c = campaign(db, ident)
    if dry_run:
        return preview(db, ident) | {"dry_run": True}
    base = setting("MARKETING_PUBLIC_BASE_URL").rstrip("/")
    try:
        origin(base)
    except ValueError:
        raise RuntimeError("Configure HTTPS origin MARKETING_PUBLIC_BASE_URL without a path") from None
    parsed = urlparse(base)
    if transport is None and setting("MARKETING_EMAIL_ENABLED", "false").lower() != "true":
        raise RuntimeError("Marketing delivery disabled")
    from_address = sender()
    with transaction(db):
        c = campaign(db, ident, True)
        if c.status != "queued" or (c.next_send_at and aware(c.next_send_at) > now()):
            return {"processed": False}
        r = db.scalar(select(CampaignRecipient).where(CampaignRecipient.campaign_id == ident,
            CampaignRecipient.delivery_status == "pending").order_by(CampaignRecipient.id).with_for_update())
        if r is None:
            c.status = "completed"
            c.sent_at = now()
            return {"processed": False}
        r.delivery_status, r.attempt_count = "sending", 1
        recipient_id, user_id = r.id, r.user_id
        c.next_send_at = now() + timedelta(seconds=2)
    # Recheck after claiming; opt-out/lock changes serialize against this user.
    with transaction(db):
        user = db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
        c = campaign(db, ident)
        r = db.get(CampaignRecipient, recipient_id)
        try:
            coupon = check_coupon(db, c)
        except HTTPException:
            coupon = None
        if coupon is None or not eligible(db, user, c, coupon):
            r.delivery_status = "skipped"
        else:
            url = base + "/api/marketing/unsubscribe?token=" + user.marketing_token
            message = EmailMessage()
            message["From"], message["To"], message["Subject"] = from_address, user.email, c.subject
            message["Message-ID"] = f"<lumiere-campaign-{ident}-recipient-{recipient_id}@{parsed.hostname}>"
            message["List-Unsubscribe"] = f"<{url}>"
            greeting = ('Xin chào ' + user.full_name + ',\n\n') if c.automatic_tier and user.full_name else ''
            message.set_content(greeting + c.content + "\n\nMã ưu đãi: " + coupon.code + "\nHủy đăng ký nhận khuyến mãi: " + url)
            try:
                (transport or smtp_send)(message)
                r.delivery_status, r.sent_at = "sent", now()
            except (smtplib.SMTPRecipientsRefused, smtplib.SMTPAuthenticationError, smtplib.SMTPSenderRefused):
                r.delivery_status, r.last_error = "failed", "smtp_rejected"
            except Exception:
                r.delivery_status, r.last_error = "unknown", "delivery_requires_reconciliation"
    return {"processed": True}


def record_tier_milestones(db, user_id, previous, current, *, notify):
    """Account row is locked by caller. Milestones persist even without consent."""
    from app.core.loyalty_policy import VIP_POINTS, PRO_POINTS, MEMBER_BENEFITS
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    insert = pg_insert if db.get_bind().dialect.name == 'postgresql' else sqlite_insert
    user = db.get(User, user_id)
    for target, threshold in [('vip', VIP_POINTS), ('pro', PRO_POINTS)]:
        if current < threshold:
            continue
        if db.get(LoyaltyTierMilestone, (user_id, target)):
            continue
        db.add(LoyaltyTierMilestone(user_id=user_id, tier=target))
        db.flush()
        if not notify or previous >= threshold or not user.marketing_opt_in or not user.marketing_token:
            continue
        code, percent = next((code, percent) for code, (t, percent) in MEMBER_BENEFITS.items() if t == target)
        db.execute(insert(MarketingCampaign).values(automatic_tier=target,
            campaign_name='Loyalty upgrade ' + target.upper(), target_tier=target, coupon_id=None,
            subject='LUMIÈRE — Chúc mừng nâng hạng ' + target.upper(),
            content=f'Bạn đã đạt hạng {target.upper()}. Ưu đãi {code}: giảm {percent}% một lần mỗi ngày theo giờ Việt Nam. Có thể kết hợp điểm thưởng.',
            status='queued', created_by=user_id).on_conflict_do_nothing(index_elements=['automatic_tier']))
        c = db.scalar(select(MarketingCampaign).where(MarketingCampaign.automatic_tier == target).with_for_update().execution_options(populate_existing=True))
        c.status = 'queued'
        c.sent_at = None
        db.add(CampaignRecipient(campaign_id=c.id, user_id=user_id, delivery_status='pending', attempt_count=0))
        db.flush()
