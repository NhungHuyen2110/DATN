"""Single-design checkout using immutable Admin quotes and existing commerce payments.

No production policy is shipped. Policy amounts are operator configuration, never
catalog estimates. Cancellation consumes the binding forever; reorder needs a
separately reviewed design. No inventory/capacity reservation is implied.
"""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
from pathlib import Path
from urllib.parse import urlparse
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, model_validator
from sqlalchemy import select

from app.models import AtelierDesign as Design, Order, OrderItem, AtelierQuoteResponse
from app.schemas.order import CheckoutRequest
from app.services import atelier_pricing as pricing, atelier_review as review
from app.services.orders import lock_user, serialize_order, transaction
from shared.atelier_dispatch import digest


class Policy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: StrictStr = Field(min_length=1, max_length=100)
    approved: Literal[True]
    approved_by: StrictStr = Field(min_length=1, max_length=150)
    evidence: StrictStr = Field(min_length=1, max_length=1000)
    mode: Literal['limited', 'ongoing'] = 'limited'
    valid_until: datetime | None = None
    payment_methods: list[Literal['cod','sepay']] = Field(min_length=1, max_length=2)
    shipping_vnd: StrictStr = Field(pattern=r'^(0|[1-9][0-9]{0,12})$')
    tax_mode: Literal['no_additional_tax_verified', 'included_in_official_quote']
    tax_rate_bps: int = Field(default=0, ge=0, le=10000, strict=True)
    legacy_fulfillment_versions: list[StrictStr] = Field(default_factory=list, max_length=20)
    fulfillment_enabled: StrictBool
    fulfillment_evidence: StrictStr = Field(min_length=1, max_length=1000)

    @model_validator(mode='after')
    def valid(self):
        if (self.approved is not True
                or (self.mode == 'limited' and (self.valid_until is None or self.valid_until.utcoffset() is None
                    or self.valid_until <= datetime.now(timezone.utc)))
                or (self.mode == 'ongoing' and self.valid_until is not None)
                or (self.tax_mode == 'no_additional_tax_verified' and self.tax_rate_bps != 0)
                or len(set(self.payment_methods)) != len(self.payment_methods)
                or any(not s.strip() for s in (self.version,self.approved_by,self.evidence,self.fulfillment_evidence))):
            raise ValueError('Approved, unexpired, explicit custom commerce policy required')
        return self


def local_policy():
    """Explicit operator-installed local commerce terms, independent of AI demo."""
    path = Path(__file__).resolve().parents[2] / '.custom-order-local.json'
    if not path.is_file():
        return None
    try:
        origins = [urlparse(v.strip()) for v in os.getenv('CORS_ORIGINS', '').split(',') if v.strip()]
        if not origins or any(v.hostname not in ('localhost', '127.0.0.1') or v.scheme != 'http' for v in origins):
            raise ValueError('Local commerce requires loopback origins')
        value = json.loads(path.read_text(encoding='utf-8'))
        if value.pop('local_only', None) is not True or value.get('payment_methods') != ['cod']:
            raise ValueError('Local mode allows COD only; QR remains a presentation preview')
        return Policy.model_validate(value)
    except (ValueError, TypeError, OSError):
        raise HTTPException(503, 'Cấu hình mua thiết kế riêng tại local chưa hợp lệ.') from None


def policy():
    if os.getenv('LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED', 'false') != 'false':
        raise HTTPException(503, 'Chức năng đặt thiết kế riêng đang tạm dừng.')
    from shared import atelier_operations as operations
    if operations.selected():
        try:
            value = operations.configured()
            return Policy.model_validate(value['commerce'])
        except (ValueError, KeyError, TypeError, OSError):
            raise HTTPException(503, 'Cấu hình đặt thiết kế riêng đang tạm dừng.') from None
    local = local_policy()
    if local:
        return local
    if (os.getenv('LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED') != 'true' or
            os.getenv('LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED', 'false') != 'false'):
        raise HTTPException(503, 'Custom order chưa được bật.')
    try:
        raw = os.environ['LUMIERE_ATELIER_CUSTOM_ORDER_POLICY']
        if len(raw) > 8192:
            raise ValueError('Oversized policy')
        data = json.loads(raw)
        if not isinstance(data,dict) or data.get('approved') is not True:
            raise ValueError('Explicit approval required')
        return Policy.model_validate(data)
    except (KeyError, ValueError, TypeError):
        raise HTTPException(503, 'Cần policy custom order được duyệt: thanh toán, giao hàng, thuế và chế tác.') from None


class Purchase(CheckoutRequest):
    # Reuse exactly the existing shipping validators, without a catalog/cart scope.
    cart_item_ids: None = None
    buy_now: None = None
    coupon_code: None = None
    redeemed_points: Literal[0] = 0
    expected_submission_revision: int = Field(ge=1, le=10000, strict=True)
    official_quote_sha256: str = Field(pattern=pricing.HASH)
    expected_total_vnd: StrictStr = Field(pattern=r'^[0-9]{1,17}$')
    policy_sha256: str = Field(pattern=pricing.HASH)

    @model_validator(mode='after')
    def validate_scope(self):
        return self


class QuoteDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: Literal['accepted', 'declined']
    official_quote_sha256: str = Field(pattern=pricing.HASH)
    expected_submission_revision: int = Field(ge=1, le=10000, strict=True)
    reason: StrictStr | None = Field(default=None, max_length=2000)

    @model_validator(mode='after')
    def clean(self):
        if self.reason is not None:
            if any(ord(c) < 32 and c not in '\n\t\r' for c in self.reason):
                raise ValueError('Invalid reason')
            self.reason = self.reason.strip() or None
        if self.decision == 'accepted' and self.reason:
            raise ValueError('A reason is only used when declining')
        return self


def response_fields(row):
    if row is None:
        return None
    return dict(decision=row.decision, reason=row.reason, quote_sha256=row.quote_sha256,
                responded_at=row.responded_at.isoformat())


def respond(db, actor, design_id, body):
    body = QuoteDecision.model_validate(body)
    with transaction(db):
        lock_user(db, actor.id, 'customer')
        design = db.scalar(select(Design).where(Design.id == design_id, Design.user_id == actor.id)
                           .with_for_update().execution_options(populate_existing=True))
        if design is None:
            raise HTTPException(404, 'Không tìm thấy thiết kế.')
        quote, _ = approved_quote(db, design)
        quote_hash = digest(quote)
        if body.official_quote_sha256 != quote_hash or body.expected_submission_revision != design.submission_revision:
            raise HTTPException(409, 'Báo giá đã thay đổi. Vui lòng tải lại.')
        existing = db.get(AtelierQuoteResponse, design.id)
        if existing:
            if (existing.decision, existing.reason, existing.quote_sha256) != (body.decision, body.reason, quote_hash):
                raise HTTPException(409, 'Phản hồi báo giá đã được ghi nhận, không thể ghi đè.')
            return response_fields(existing)
        if db.scalar(select(Order.id).where(Order.custom_design_id == design.id)):
            raise HTTPException(409, 'Thiết kế đã có đơn hàng.')
        row = AtelierQuoteResponse(design_id=design.id, user_id=actor.id, decision=body.decision,
                                   reason=body.reason, quote_sha256=quote_hash)
        db.add(row)
        db.flush()
        return response_fields(row)


def approved_quote(db, design):
    image = review.selected(db, design)
    quote = design.confirmed_pricing_snapshot or {}
    frozen = design.submission_snapshot or {}
    try:
        amount = pricing.official_amount(quote.get('amount_vnd'))
        reviewed_at = datetime.fromisoformat(quote['reviewed_at'])
    except (ValueError,TypeError,KeyError):
        raise HTTPException(409, 'Báo giá chính thức chưa hợp lệ.') from None
    if (design.status != 'approved' or not design.validated_proposal or not frozen
            or not review.valid_submission_binding(design,image)
            or frozen.get('proposal') != design.validated_proposal
            or frozen.get('proposal_sha256') != design.proposal_sha256
            or frozen.get('selected_generation_id') != str(image.id)
            or frozen.get('selected_image_sha256') != image.image_sha256
            or frozen.get('revision') != design.submission_revision
            or frozen.get('pricing') != design.pricing_snapshot
            or design.confirmed_price_vnd != amount
            or quote.get('schema_version') != 'atelier-official-price-v1'
            or quote.get('currency') != 'VND' or quote.get('design_id') != str(design.id)
            or quote.get('submission_revision') != design.submission_revision
            or quote.get('submission_sha256') != digest(frozen)
            or quote.get('selected_generation_id') != str(image.id)
            or quote.get('proposal_sha256') != design.proposal_sha256
            or design.reviewed_role != 'admin' or not design.reviewed_by or not design.reviewed_at
            or quote.get('reviewer_id') != design.reviewed_by
            or reviewed_at.utcoffset() is None or reviewed_at != design.reviewed_at):
        raise HTTPException(409, 'Thiết kế hoặc báo giá chính thức chưa đủ điều kiện.')
    return quote, amount


def availability(design,db=None):
    response = db.get(AtelierQuoteResponse, design.id) if db is not None else None
    existing = db.scalar(select(Order).where(Order.custom_design_id==design.id)) if db is not None else None
    base = dict(customer_response=response_fields(response),
                official_quote_sha256=digest(design.confirmed_pricing_snapshot) if design.confirmed_pricing_snapshot else None,
                existing_order_id=existing.id if existing else None,
                approval_complete=design.status == 'approved')
    try:
        configured = policy()
        eligible = design.status == 'approved' and bool(design.confirmed_pricing_snapshot) and bool(response and response.decision == 'accepted')
        return {**base, 'eligible':eligible and existing is None,
                'reason':'order_already_bound' if existing else None if eligible else 'approval_required',
                'payment_methods':configured.payment_methods}
    except HTTPException:
        return {**base,'eligible':False,'reason':'custom_policy_required'}


def checkout(db, actor, design_id, body=None):
    """GET preview and POST purchase share locks, quote checks and total calculation."""
    with transaction(db):
        lock_user(db, actor.id, 'customer')
        design = db.scalar(select(Design).where(Design.id==design_id,Design.user_id==actor.id)
                           .with_for_update().execution_options(populate_existing=True))
        if design is None:
            raise HTTPException(404, 'Không tìm thấy thiết kế.')
        existing = db.scalar(select(Order).where(Order.custom_design_id==design.id))
        if body is not None:
            body = Purchase.model_validate(body)
            from app.services.payment_providers import require_new_payment_method
            require_new_payment_method(body.payment_method)
            request_hash = digest(body.model_dump(mode='json'))
            if existing:
                if existing.status == 'cancelled' or existing.custom_request_sha256 != request_hash:
                    raise HTTPException(409, 'Thiết kế đã có đơn hoặc đơn đã hủy; không thể tạo lại.')
                return serialize_order(db,existing)
        configured = policy()
        quote, amount = approved_quote(db,design)
        response = db.get(AtelierQuoteResponse, design.id)
        if response is None or response.decision != 'accepted' or response.quote_sha256 != digest(quote):
            raise HTTPException(409, 'Vui lòng chấp nhận báo giá chính thức trước khi đặt hàng.')
        shipping = Decimal(configured.shipping_vnd)
        total = amount + shipping
        # Tax is included in the immutable official quote, never added as a
        # hidden fee or packed into shipping. No catalog arithmetic is changed.
        tax = (amount * configured.tax_rate_bps / (10000+configured.tax_rate_bps)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        quote_hash = digest(quote)
        if body is None:
            return dict(eligible=existing is None,existing_order_id=existing.id if existing else None,
                official_price_vnd=str(amount),shipping_vnd=str(shipping),total_vnd=str(total),
                tax_mode=configured.tax_mode,tax_rate_bps=configured.tax_rate_bps,included_tax_vnd=str(tax),
                currency='VND',payment_methods=configured.payment_methods,
                policy_sha256=digest(configured.model_dump(mode='json')),
                submission_revision=design.submission_revision,official_quote_sha256=quote_hash)
        if (body.expected_submission_revision != design.submission_revision or body.official_quote_sha256 != quote_hash
                or Decimal(body.expected_total_vnd) != total or body.policy_sha256 != digest(configured.model_dump(mode='json'))
                or body.payment_method not in configured.payment_methods):
            raise HTTPException(409, 'Báo giá hoặc phương thức thanh toán đã thay đổi.')
        from app.services.order_codes import next_order_code
        name = str(design.validated_proposal.get('design_name') or 'Thiết kế riêng')[:255]
        snapshot = dict(schema_version='atelier-order-v1',official_quote=quote,submission=design.submission_snapshot,
            tax=dict(mode=configured.tax_mode,rate_bps=configured.tax_rate_bps,included_vnd=str(tax)),
            customer_response=response_fields(response),
            quote_sha256=quote_hash,name=name,policy=configured.model_dump(mode='json'),
            inventory='not_applicable',capacity_reserved=False)
        order = Order(code=next_order_code(db),user_id=actor.id,source='custom',custom_design_id=design.id,
            custom_snapshot=snapshot,custom_request_sha256=request_hash,
            recipient_name=body.recipient_name,phone=body.phone,address=body.address,
            status='pending',payment_status='unpaid',payment_method=body.payment_method,stock_restored=False,
            subtotal_vnd=amount,shipping_vnd=shipping,discount_vnd=0,points_discount_vnd=0,
            redeemed_points=0,earned_points=0,total_vnd=total,
            items=[OrderItem(source='custom',custom_design_id=design.id,custom_reference='ATELIER:'+str(design.id),
                product_id=None,sku=None,product_name=name,quantity=1,unit_price_vnd=amount,line_total_vnd=amount)])
        if body.payment_method == 'vnpay':
            from app.services.payment_providers import get_provider
            get_provider().amount_units(total)
        db.add(order)
        db.flush()
        if body.payment_method == 'sepay':
            from app.services.sepay import create_session
            create_session(db,order)
        # Return the persisted Numeric scale on the first response too. Without
        # refreshing, concurrent/idempotent replay returned "1200000.00" while
        # the original in-memory response returned "1200000" for the same order.
        db.refresh(order)
        for item in order.items:
            db.refresh(item)
        return serialize_order(db,order)


def active_order_policy(order):
    """Revalidate the immutable approval before new fulfillment/payment work.

    Expiry/revocation never prevents reading, cancellation review or recording
    actual money already received. A new checkout policy cannot extend an old
    order's approval interval or silently change its commercial terms.
    """
    from shared import atelier_operations as operations
    ongoing = policy() if operations.selected() else None
    if ((not ongoing and os.getenv('LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED') != 'true' and local_policy() is None) or
            os.getenv('LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED', 'false') != 'false'):
        raise HTTPException(409, 'Policy custom order đã dừng hoặc bị thu hồi; cần kiểm tra thủ công.')
    try:
        frozen = (order.custom_snapshot or {}).get('policy', {})
        # Explicit operator carry-forward of PROMPT25 fulfillment only. No old
        # snapshot, price, shipping amount, tax or payment method is rewritten.
        if ongoing and frozen.get('version') in ongoing.legacy_fulfillment_versions:
            frozen = {**frozen, 'mode':'ongoing', 'valid_until':None}
        configured = Policy.model_validate(frozen)
        if order.payment_method not in configured.payment_methods:
            raise ValueError('Payment method not approved for this order')
        if ongoing and not ongoing.fulfillment_enabled:
            configured = configured.model_copy(update={'fulfillment_enabled':False})
        return configured
    except (ValueError, TypeError):
        raise HTTPException(409, 'Policy của đơn custom không còn hợp lệ; cần kiểm tra thủ công.') from None


def transition(order, new_status):
    if order.payment_status != 'unpaid' and new_status == 'cancelled':
        raise HTTPException(409, 'Đơn custom đã thanh toán cần policy hoàn tiền và đối soát riêng.')
    if new_status != 'cancelled' and not active_order_policy(order).fulfillment_enabled:
        raise HTTPException(409, 'Chưa có policy chế tác được duyệt cho đơn này.')
    if order.payment_method != 'cod' and new_status != 'cancelled' and order.payment_status != 'paid':
        raise HTTPException(409, 'Thanh toán chưa được xác nhận.')
