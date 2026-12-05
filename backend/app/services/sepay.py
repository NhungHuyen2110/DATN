"""SePay bank webhooks. No browser or QR response can confirm receipt of money."""
from datetime import datetime, timedelta, timezone
import hmac
import os
import re
from secrets import token_hex
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import Order, PaymentTransaction, SepayWebhook
from app.schemas.payment import PaymentResponse
from app.services.orders import lock_user, transaction
from app.services.payments import order_lock
from app.services.payment_providers import aware


REFERENCE = r"LM([0-9A-F]{1,8})X[0-9A-F]{12}"


def configuration():
    bank = os.getenv("SEPAY_BANK_CODE", "VietinBank").strip()
    account = os.getenv("SEPAY_ACCOUNT_NUMBER", "").strip()
    name = os.getenv("SEPAY_ACCOUNT_NAME", "").strip()
    key = os.getenv("SEPAY_WEBHOOK_API_KEY", "")
    prefix = os.getenv("SEPAY_TRANSFER_PREFIX", "SEVQR")
    try:
        minutes = int(os.getenv("SEPAY_PAYMENT_TIMEOUT_MINUTES", "15"))
    except ValueError:
        minutes = 0
    if (os.getenv("SEPAY_ENABLED", "false").lower() != "true" or bank != "VietinBank"
            or not re.fullmatch(r"[0-9]{6,20}", account) or not name or len(key) < 16
            or prefix != "SEVQR" or not 1 <= minutes <= 60):
        raise HTTPException(503, "Cấu hình thanh toán SePay chưa sẵn sàng")
    return dict(bank=bank, account=account, name=name, key=key, prefix=prefix, minutes=minutes)


def authenticate(authorization):
    config = configuration()
    expected = "Apikey " + config["key"]
    if not hmac.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "Webhook không được xác thực")
    return config


def payment_for(db, order):
    return db.scalar(select(PaymentTransaction).where(
        PaymentTransaction.order_id == order.id, PaymentTransaction.provider == "sepay"))


def create_session(db, order, payment=None):
    if order.source == 'custom':
        from app.services.atelier_orders import active_order_policy
        active_order_policy(order)
    config = configuration()
    amount = order.total_vnd
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value() or amount >= 10**13:
        raise HTTPException(409, "Số tiền VietQR phải là số nguyên VND hợp lệ")
    now = datetime.now(timezone.utc)
    if payment is None:
        payment = PaymentTransaction(order_id=order.id, provider="sepay", amount_vnd=amount,
                                     status="pending", review_required=False)
        db.add(payment)
    payment.reference = f"LM{order.id:X}X{token_hex(6).upper()}"
    payment.created_at = now
    payment.expires_at = now + timedelta(minutes=config["minutes"])
    payment.status = "pending"
    payment.sepay_details = {k: config[k] for k in ("bank", "account", "name", "prefix")}
    db.flush()
    return payment


def serialize(order, payment):
    details = payment.sepay_details
    content = details["prefix"] + " " + payment.reference
    policy_active = True
    if order.source == 'custom':
        from app.services.atelier_orders import active_order_policy
        try:
            active_order_policy(order)
        except HTTPException:
            policy_active = False
    state = ("succeeded" if order.payment_status == "paid" else
             "review" if payment.review_required else
             "cancelled" if order.status == "cancelled" or payment.status == "failed" else
             "expired" if aware(payment.expires_at) <= datetime.now(timezone.utc) else "pending")
    if state == 'pending' and not policy_active:
        state = 'review'  # Existing presentation hides transfer instructions; no payment state mutation.
    return {"order_id": order.id, "order_code": order.code, "payment_status": order.payment_status,
            "can_retry": policy_active and order.status == "pending" and order.payment_status == "unpaid" and not payment.review_required,
            "state": state, "transaction": PaymentResponse.model_validate(payment).model_dump(),
            "bank": details["bank"], "account_number": details["account"], "account_name": details["name"],
            "transfer_content": content, "server_time": datetime.now(timezone.utc),
            "qr_url": "https://vietqr.app/img?" + urlencode({"acc": details["account"],
                "bank": details["bank"], "amount": int(payment.amount_vnd), "des": content,
                "template": "compact", "holder": details["name"]}) if state == "pending" and policy_active else None}


def session(db, user_id, order_id, action=None):
    with transaction(db):
        lock_user(db, user_id, "customer")
        order = order_lock(db, order_id)
        if order.user_id != user_id or order.payment_method != "sepay":
            raise HTTPException(404, "Không tìm thấy thanh toán")
        payment = payment_for(db, order)
        if payment is None:
            raise HTTPException(404, "Không tìm thấy thanh toán")
        if action in {"retry", "cancel"}:
            if order.status != "pending" or order.payment_status != "unpaid" or payment.review_required:
                raise HTTPException(409, "Thanh toán cần đối soát hoặc không thể thay đổi")
            if action == "retry":
                if payment.status == "failed" or aware(payment.expires_at) <= datetime.now(timezone.utc):
                    create_session(db, order, payment)
            else:
                payment.status = "failed"
        result = serialize(order, payment)
    return result


def webhook(db, payload, config):
    data = payload.model_dump(mode="json")
    ident = str(payload.id)
    with transaction(db):
        # The unique event insert serializes concurrent deliveries, even when no order exists.
        insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
        inserted = db.execute(insert(SepayWebhook).values(transaction_id=ident, payload=data,
            outcome="received").on_conflict_do_nothing(index_elements=["transaction_id"]))
        if inserted.rowcount == 0:
            return {"success": True}
        event = db.get(SepayWebhook, ident)
        matches = list(re.finditer(r"(?<![A-Z0-9])" + REFERENCE + r"(?![A-Z0-9])", payload.content.upper()))
        if len(matches) != 1 or not re.search(r"\bSEVQR\b", payload.content.upper()):
            event.outcome = "unmatched_reference"
            return {"success": True}
        match = matches[0]
        order = db.scalar(select(Order).where(Order.id == int(match.group(1), 16)).with_for_update()
                          .execution_options(populate_existing=True))
        if order is None or order.payment_method != "sepay":
            event.outcome = "unknown_order"
            return {"success": True}
        event.order_id = order.id
        payment = payment_for(db, order)
        if payment is None:
            event.outcome = "missing_payment"
            return {"success": True}
        details = payment.sepay_details
        if payload.transferType != "in":
            event.outcome = "outgoing"
        elif payload.accountNumber != details["account"] or payload.gateway != details["bank"]:
            event.outcome = "wrong_account"
        elif match.group(0) != payment.reference:
            event.outcome = "stale_reference"
        elif payload.transferAmount != payment.amount_vnd or payment.amount_vnd != order.total_vnd:
            event.outcome = "amount_mismatch"
        elif (order.status != "pending" or order.stock_restored or payment.status != "pending"
              or order.payment_status != "unpaid" or payment.review_required):
            event.outcome = "ineligible_order"
        elif aware(payment.expires_at) <= datetime.now(timezone.utc):
            event.outcome = "expired"
        else:
            event.outcome = "paid"
            payment.status = "succeeded"
            payment.provider_transaction_id = ident
            payment.verified_at = datetime.now(timezone.utc)
            order.payment_status = "paid"
            from app.services.loyalty import reconcile_order
            reconcile_order(db, order)
        if event.outcome not in {"paid", "outgoing"} and payment.status != "succeeded":
            payment.review_required = True
        db.flush()
    return {"success": True}
