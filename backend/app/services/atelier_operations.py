"""Daily account quotas plus a cumulative operator allocation on the old ledger.

Daily/rolling counters never settle historical holds. Every reservation consumes
the cumulative envelope, including failed calls. Only the existing evidence-based
lifecycle can settle a hold; this service has no ledger mutation or provider I/O.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import cast, func, Numeric, or_, select

from app.models import AtelierAIUsage as Usage, AtelierGenerationRun as Run
from app.services.atelier_admission import ContentLimits, ImageLimits
from shared import atelier_operations as configuration
from shared.atelier_dispatch import MODEL, IMAGE_MODEL
from shared.atelier_image import ImageError, estimated_neurons

selected = configuration.selected


class Ongoing:
    @model_validator(mode='after')
    def interval(self):
        if not self.approved or self.valid_until is not None:
            raise ValueError('Explicit ongoing approval required')
        return self


class ContentPolicy(Ongoing, ContentLimits):
    valid_until: None = None
    operations: dict
    daily_global_calls: int = Field(gt=0)
    daily_account_calls: int = Field(gt=0)


class ImagePolicy(Ongoing, ImageLimits):
    valid_until: None = None
    operations: dict
    daily_global_calls: int = Field(gt=0)
    daily_account_calls: int = Field(gt=0)


def provider_policy(provider, now=None):
    try:
        value = configuration.configured(now)
        if os.getenv('LUMIERE_ATELIER_'+provider.upper()+'_POLICY_REVOKED', 'false') != 'false':
            raise ValueError('Provider revoked')
        common = dict(approved=True, approved_by=value['approved_by'],
            approved_at=value['approved_at'], valid_until=None, version=value['version'],
            evidence_ref=value['evidence_ref'], evidence_sha256=value['evidence_sha256'],
            operations=configuration.scope(value))
        cls = ContentPolicy if provider == 'groq' else ImagePolicy
        policy = cls.model_validate_json(__import__('json').dumps({**value['providers'][provider], **common}))
        expected_model = MODEL if provider == 'groq' else IMAGE_MODEL
        if (policy.provider != provider or policy.model != expected_model
                or policy.window_seconds != 86400
                or policy.daily_account_calls > policy.daily_global_calls
                or policy.atelier_allocation_with_external_headroom
                or policy.bound_method != 'operator_estimate_stop_threshold_v1'):
            raise ValueError('Invalid operations resource limits')
        if provider == 'cloudflare' and (policy.output_bound_verified
                or policy.reservation_neurons < estimated_neurons(policy.max_output_width, policy.max_output_height)):
            raise ValueError('Invalid estimated image reservation')
        resource = 'tokens' if provider == 'groq' else 'neurons'
        reserve = policy.reservation_tokens if provider == 'groq' else policy.reservation_neurons
        if any(b.calls < 1 or getattr(b, resource) < reserve for b in (
                policy.global_budget, policy.provider_budget, policy.account_budget,
                policy.short_window_budget, policy.long_window_budget)):
            raise ValueError('Allocation cannot reserve one invocation')
        return policy
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        raise HTTPException(503, 'Dịch vụ thiết kế đang tạm dừng. Vui lòng liên hệ cửa hàng.') from None


def day(now):
    # Vietnam/Thailand UTC+7, without depending on host or container timezone.
    local = now.astimezone(timezone(timedelta(hours=7)))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc), (start+timedelta(days=1)).astimezone(timezone.utc)


def deny(reason, message, retry_at=None):
    raise HTTPException(429, dict(reason=reason, message=message,
        retry_at=retry_at.isoformat() if retry_at else None))


def check_capacity(db, policy, user_id, now, *, claiming=None):
    resource = 'tokens' if policy.provider == 'groq' else 'neurons'
    requested = Decimal(str(policy.reservation_tokens if resource == 'tokens' else policy.reservation_neurons))
    exclude = (Usage.id != claiming,) if claiming else ()
    scope = (Usage.provider == policy.provider, *exclude)
    if db.scalar(select(Usage.id).where(Usage.usage_details.contains({'bound_exceeded': True})).limit(1)):
        raise HTTPException(503, 'Chi phí sử dụng cần được kiểm tra. Vui lòng liên hệ cửa hàng.')
    if db.scalar(select(Usage.id).where(*scope, or_(
            ~Usage.reservation_units.has_key('calls'), ~Usage.reservation_units.has_key(resource),
            Usage.reservation_units.has_key('cost'))).limit(1)):
        raise HTTPException(503, 'Lịch sử sử dụng cần được đối soát. Vui lòng liên hệ cửa hàng.')
    units = cast(Usage.reservation_units[resource].astext, Numeric)
    calls = cast(Usage.reservation_units['calls'].astext, Numeric)
    # Full cumulative reservation units: historical unknowns/holds do not roll
    # off, and a daily rollover or policy version change cannot replenish this.
    for extra, budget in (((), policy.global_budget), ((), policy.provider_budget),
                          ((Usage.user_id == user_id,), policy.account_budget)):
        used_calls, used_units = db.execute(select(func.coalesce(func.sum(calls), 0),
            func.coalesce(func.sum(units), 0)).where(*scope, *extra)).one()
        if used_calls+1 > budget.calls or used_units+requested > getattr(budget, resource):
            deny('allocation', 'Hạn mức dịch vụ đã hết. Cửa hàng cần kiểm tra ngân sách trước khi mở thêm lượt.')
    active_scope = (Usage.reservation_settled_at.is_(None), *exclude,
        Usage.run_id.in_(select(Run.id).where(Run.status.in_(('reserved', 'running', 'unknown')))))
    for extra, maximum in (((), policy.global_concurrency),
            ((Usage.provider == policy.provider,), policy.provider_concurrency),
            ((Usage.user_id == user_id,), policy.account_concurrency)):
        if db.scalar(select(func.count()).select_from(Usage).where(*active_scope, *extra)) >= maximum:
            deny('busy', 'Đang có yêu cầu được xử lý hoặc chờ xác minh. Vui lòng kiểm tra lịch sử trước khi tiếp tục.')
    start, end = day(now)
    waits = []
    for extra, maximum in (((), policy.daily_global_calls),
                           ((Usage.user_id == user_id,), policy.daily_account_calls)):
        count = db.scalar(select(func.count()).select_from(Usage).where(*scope, *extra, Usage.reserved_at >= start))
        if count+1 > maximum:
            waits.append((end, 'daily', 'Đã hết lượt thiết kế hôm nay. Hạn mức ngày làm mới lúc 00:00 (giờ Việt Nam).'))
    # Rolling guards include delayed claims and observations. Persistent holds
    # stay in the cumulative allocation above, never masquerade as new calls.
    observed = cast(Usage.usage_details['response_observed_at_us'].astext, Numeric)
    for seconds, budget in ((policy.short_window_seconds, policy.short_window_budget),
                            (policy.long_window_seconds, policy.long_window_budget)):
        cutoff = now-timedelta(seconds=seconds)
        rows = db.execute(select(Usage.reserved_at, Usage.dispatch_claimed_at, observed, calls, units).where(*scope,
            or_(Usage.reserved_at >= cutoff, Usage.dispatch_claimed_at >= cutoff,
                observed >= int(cutoff.timestamp()*1000000)))).all()
        if sum(r[3] for r in rows)+1 > budget.calls or sum(r[4] for r in rows)+requested > getattr(budget, resource):
            dates = [v for r in rows for v in (r[0], r[1],
                datetime.fromtimestamp(float(r[2])/1000000, timezone.utc) if r[2] is not None else None) if v]
            waits.append((max(dates)+timedelta(seconds=seconds), 'provider_window',
                'Đã đạt giới hạn sử dụng trong khoảng thời gian này. Vui lòng chờ đến thời điểm được thông báo.'))
    if claiming:
        # Recheck dispatch pacing under the same locks; delayed reservations
        # cannot bunch provider calls after their admission cooldown expires.
        latest = db.scalar(select(func.max(Usage.dispatch_claimed_at)).where(*exclude))
        if latest and latest+timedelta(seconds=policy.cooldown_seconds) > now:
            waits.append((latest+timedelta(seconds=policy.cooldown_seconds), 'cooldown', 'Vui lòng chờ trước lượt AI tiếp theo.'))
        if waits:
            retry, reason, message = max(waits, key=lambda item:item[0])
            deny(reason, message, retry)
        return
    count, latest = db.execute(select(func.count(), func.max(Usage.reserved_at)).where(
        Usage.user_id == user_id, Usage.reserved_at >= now-timedelta(seconds=policy.rate_window_seconds))).one()
    if count >= policy.rate_max_requests or (latest and latest+timedelta(seconds=policy.cooldown_seconds) > now):
        waits.append((latest+timedelta(seconds=max(policy.rate_window_seconds, policy.cooldown_seconds)), 'rate', 'Vui lòng chờ trước lượt AI tiếp theo.'))
    if waits:
        retry, reason, message = max(waits, key=lambda item:item[0])
        deny(reason, message, retry)


def capabilities(db, user, now=None):
    from app.services.atelier_admission import locks
    now = locks(db, 'groq', user.id) if now is None else now
    start, end = day(now)
    result = dict(content_enabled=False, image_enabled=False, mode='account_daily', quota={})
    for provider, name in (('groq', 'content'), ('cloudflare', 'image')):
        info = dict(remaining=0, retry_at=None, message='Dịch vụ đang tạm dừng.')
        try:
            policy = provider_policy(provider, now)
            used = db.scalar(select(func.count()).select_from(Usage).where(
                Usage.user_id == user.id, Usage.provider == provider, Usage.reserved_at >= start))
            info.update(remaining=max(0, policy.daily_account_calls-used), limit=policy.daily_account_calls,
                        resets_at=end.isoformat(), message='')
            check_capacity(db, policy, user.id, now)
            if provider == 'cloudflare':
                from app.services.atelier_image_storage import configured
                configured()
            result[name+'_enabled'] = True
        except HTTPException as error:
            info.update(error.detail if isinstance(error.detail, dict) else {'message': error.detail})
        except (ValueError, OSError, ImageError):
            info['message'] = 'Dịch vụ ảnh đang tạm dừng.'
        result['quota'][name] = info
    return result
