from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Numeric, String, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from uuid import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from .order_item import OrderItem
    from .user import User


class OrderCodeCounter(Base):
    __tablename__ = "order_code_counters"
    __table_args__ = (CheckConstraint("last_value BETWEEN 1 AND 9999", name="ck_order_code_counter_range"),)

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    last_value: Mapped[int] = mapped_column(nullable=False)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_orders_id_user"),
        UniqueConstraint('custom_design_id',name='uq_orders_custom_design_id'),
        CheckConstraint("status IN ('pending','confirmed','packing','shipping','delivered','cancelled')", name="ck_orders_status"),
        CheckConstraint("payment_status IN ('unpaid','paid','refunded')", name="ck_orders_payment_status"),
        CheckConstraint("payment_method IN ('cod','vnpay','sepay')", name="ck_orders_payment_method"),
        CheckConstraint("subtotal_vnd >= 0 AND shipping_vnd >= 0 AND discount_vnd >= 0 AND discount_vnd <= subtotal_vnd", name="ck_orders_amounts"),
        CheckConstraint("total_vnd = subtotal_vnd + shipping_vnd - discount_vnd - points_discount_vnd", name="ck_orders_total"),
        CheckConstraint("redeemed_points >= 0 AND points_discount_vnd = redeemed_points * 100 AND points_discount_vnd <= (subtotal_vnd - discount_vnd) * 0.20 AND earned_points >= 0", name="ck_orders_points"),
        CheckConstraint("(source = 'custom' AND NOT stock_restored) OR (source = 'catalog' AND ((status = 'cancelled' AND stock_restored) OR (status <> 'cancelled' AND NOT stock_restored)))", name="ck_orders_stock_restored"),
        CheckConstraint("(source = 'catalog' AND custom_design_id IS NULL AND custom_snapshot IS NULL AND custom_request_sha256 IS NULL) OR (source = 'custom' AND custom_design_id IS NOT NULL AND custom_snapshot IS NOT NULL AND custom_request_sha256 IS NOT NULL AND coupon_id IS NULL AND coupon_code IS NULL AND discount_vnd = 0 AND redeemed_points = 0 AND points_discount_vnd = 0 AND earned_points = 0)", name="ck_orders_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default='catalog')
    custom_design_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey('atelier_designs.id', name='fk_orders_custom_design', ondelete='RESTRICT'))
    custom_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    custom_request_sha256: Mapped[str | None] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    recipient_name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(10), nullable=False)
    address: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    payment_status: Mapped[str] = mapped_column(String(20), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(20), server_default="cod", nullable=False)
    stock_restored: Mapped[bool] = mapped_column(Boolean, nullable=False)
    subtotal_vnd: Mapped[Decimal] = mapped_column(Numeric(38, 2), nullable=False)
    shipping_vnd: Mapped[Decimal] = mapped_column(Numeric(38, 2), nullable=False)
    discount_vnd: Mapped[Decimal] = mapped_column(Numeric(38, 2), nullable=False)
    points_discount_vnd: Mapped[Decimal] = mapped_column(Numeric(38, 2), nullable=False, default=0, server_default='0')
    redeemed_points: Mapped[Decimal] = mapped_column(Numeric(50, 0), nullable=False, default=0, server_default='0')
    earned_points: Mapped[Decimal] = mapped_column(Numeric(50, 0), nullable=False, default=0, server_default='0')
    total_vnd: Mapped[Decimal] = mapped_column(Numeric(38, 2), nullable=False)
    coupon_id: Mapped[int | None] = mapped_column(ForeignKey("coupons.id", ondelete="RESTRICT"), nullable=True)
    coupon_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    user: Mapped["User"] = relationship("User")
    items: Mapped[list["OrderItem"]] = relationship("OrderItem", back_populates="order", order_by="OrderItem.id")
    payments = relationship('PaymentTransaction',lazy='selectin',viewonly=True)

    @property
    def coupon_discount_vnd(self):
        return self.discount_vnd

    @property
    def custom_design(self):
        if self.source != 'custom':
            return None
        snapshot = self.custom_snapshot or {}
        submission = snapshot.get('submission', {})
        proposal = submission.get('proposal', {})
        return dict(name=snapshot.get('name'), description=proposal.get('description'),
                    material=proposal.get('material'), gemstone=proposal.get('gemstone'),
                    visual_style=proposal.get('visual_style'), requirements=submission.get('requirements', {}),
                    image_version=submission.get('selected_image_version'),
                    image_url=f'/orders/{self.id}/custom-image',
                    official_quote=snapshot.get('official_quote'),
                    customer_response=snapshot.get('customer_response'),
                    progress_label={'pending':'Chờ tiếp nhận', 'confirmed':'Đã tiếp nhận',
                        'packing':'Đang chế tác và hoàn thiện', 'shipping':'Đang giao',
                        'delivered':'Đã giao', 'cancelled':'Đã hủy'}.get(self.status))

    @property
    def custom_quote(self):
        snapshot = self.custom_snapshot or {}
        quote = snapshot.get('official_quote', {})
        return ({**{key: quote.get(key) for key in ('currency','amount_vnd','submission_revision','reviewer_id','reviewed_at','submission_sha256')},
                 'quote_sha256':snapshot.get('quote_sha256')} if snapshot else None)

    @property
    def confirmed_paid_amount_vnd(self):
        if self.payment_status == 'refunded':
            return None  # A refund status alone does not provide refund-ledger evidence.
        valid = [p for p in self.payments if p.status == 'succeeded' and not p.review_required
                 and p.verified_at is not None and p.provider == self.payment_method and p.amount_vnd == self.total_vnd]
        if len(valid) == 1 and self.payment_status == 'paid':
            return valid[0].amount_vnd
        return Decimal(0) if not valid and self.payment_status == 'unpaid' else None
