"""Loyalty ledger, coupon tiers and consent-based marketing outbox."""
from alembic import op
import sqlalchemy as sa

revision = "20261130_0015"
down_revision = "20261129_0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("marketing_opt_in", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("marketing_consented_at", sa.DateTime(timezone=True)))
    op.add_column("users", sa.Column("marketing_token", sa.String(64)))
    op.create_unique_constraint("uq_users_marketing_token", "users", ["marketing_token"])
    op.add_column("coupons", sa.Column("target_tier", sa.String(10), nullable=False, server_default="all"))
    op.create_check_constraint("ck_coupon_tier", "coupons", "target_tier IN ('all','member','vip','pro')")
    op.create_unique_constraint("uq_orders_id_user", "orders", ["id", "user_id"])
    op.create_table("loyalty_accounts",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("total_points", sa.Numeric(50, 0), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("total_points >= 0", name="ck_loyalty_balance"))
    op.create_table("loyalty_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("loyalty_accounts.user_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("points_delta", sa.Numeric(50, 0), nullable=False),
        sa.Column("event_type", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["order_id", "user_id"], ["orders.id", "orders.user_id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("order_id", "event_type", name="uq_loyalty_order_event"),
        sa.CheckConstraint("(event_type = 'earn' AND points_delta >= 0) OR (event_type = 'reversal' AND points_delta <= 0)", name="ck_loyalty_event"))
    op.create_index("ix_loyalty_transactions_user_id", "loyalty_transactions", ["user_id"])
    op.create_table("marketing_campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_name", sa.String(150), nullable=False),
        sa.Column("target_tier", sa.String(10), nullable=False),
        sa.Column("coupon_id", sa.Integer(), sa.ForeignKey("coupons.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("next_send_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("target_tier IN ('all','member','vip','pro')", name="ck_campaign_tier"),
        sa.CheckConstraint("status IN ('draft','queued','completed')", name="ck_campaign_status"))
    op.create_table("campaign_recipients",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("marketing_campaigns.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("delivery_status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(100)),
        sa.UniqueConstraint("campaign_id", "user_id", name="uq_campaign_recipient"),
        sa.CheckConstraint("delivery_status IN ('pending','sending','sent','failed','unknown','skipped')", name="ck_recipient_status"),
        sa.CheckConstraint("attempt_count BETWEEN 0 AND 1", name="ck_recipient_attempt"))
    op.create_index("ix_campaign_recipients_campaign_id", "campaign_recipients", ["campaign_id"])


def downgrade():
    raise RuntimeError("Retain loyalty ledger, consent and delivery evidence; roll back application code only")
