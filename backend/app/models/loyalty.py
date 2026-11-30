"""Persistent loyalty ledger and marketing outbox."""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, synonym
from app.core.database import Base


class LoyaltyAccount(Base):
    __tablename__ = "loyalty_accounts"
    __table_args__ = (CheckConstraint("total_points >= 0", name="ck_loyalty_balance"),
                     CheckConstraint("available_points >= 0", name="ck_loyalty_available"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    total_points: Mapped[Decimal] = mapped_column(Numeric(50, 0), nullable=False, server_default="0")
    qualifying_points = synonym('total_points')
    available_points: Mapped[Decimal] = mapped_column(Numeric(50, 0), nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class LoyaltyTransaction(Base):
    __tablename__ = "loyalty_transactions"
    __table_args__ = (
        UniqueConstraint("order_id", "event_type", name="uq_loyalty_order_event"),
        ForeignKeyConstraint(["order_id", "user_id"], ["orders.id", "orders.user_id"], ondelete="RESTRICT"),
        CheckConstraint("(event_type = 'earn' AND points_delta >= 0 AND qualifying_delta = points_delta) OR (event_type = 'reversal' AND points_delta <= 0 AND qualifying_delta = points_delta) OR (event_type = 'redeem' AND points_delta < 0 AND qualifying_delta = 0) OR (event_type = 'release' AND points_delta > 0 AND qualifying_delta = 0)", name="ck_loyalty_event"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("loyalty_accounts.user_id", ondelete="RESTRICT"), index=True)
    order_id: Mapped[int] = mapped_column(nullable=False)
    points_delta: Mapped[Decimal] = mapped_column(Numeric(50, 0), nullable=False)
    qualifying_delta: Mapped[Decimal] = mapped_column(Numeric(50, 0), nullable=False, default=0, server_default="0")
    event_type: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MarketingCampaign(Base):
    __tablename__ = "marketing_campaigns"
    __table_args__ = (
        CheckConstraint("target_tier IN ('all','member','vip','pro')", name="ck_campaign_tier"),
        CheckConstraint("status IN ('draft','queued','completed')", name="ck_campaign_status"),
        CheckConstraint("(automatic_tier IS NULL AND coupon_id IS NOT NULL) OR (automatic_tier IS NOT NULL AND automatic_tier IN ('vip','pro') AND automatic_tier = target_tier AND coupon_id IS NULL)", name='ck_campaign_kind'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_name: Mapped[str] = mapped_column(String(150))
    target_tier: Mapped[str] = mapped_column(String(10))
    coupon_id: Mapped[int | None] = mapped_column(ForeignKey("coupons.id", ondelete="RESTRICT"))
    automatic_tier: Mapped[str | None] = mapped_column(String(10), unique=True)
    subject: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), server_default="draft")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_send_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoyaltyTierMilestone(Base):
    __tablename__ = 'loyalty_tier_milestones'
    __table_args__ = (CheckConstraint("tier IN ('vip','pro')", name='ck_loyalty_milestone_tier'),)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'), primary_key=True)
    tier: Mapped[str] = mapped_column(String(10), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CampaignRecipient(Base):
    __tablename__ = "campaign_recipients"
    __table_args__ = (
        UniqueConstraint("campaign_id", "user_id", name="uq_campaign_recipient"),
        CheckConstraint("delivery_status IN ('pending','sending','sent','failed','unknown','skipped')", name="ck_recipient_status"),
        CheckConstraint("attempt_count BETWEEN 0 AND 1", name="ck_recipient_attempt"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("marketing_campaigns.id", ondelete="RESTRICT"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    delivery_status: Mapped[str] = mapped_column(String(10), server_default="pending")
    attempt_count: Mapped[int] = mapped_column(server_default="0")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(100))
