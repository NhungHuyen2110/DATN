"""Separate reward balance, daily benefits and consent-aware tier milestones.

No coupon provisioning and no email enqueue. PostgreSQL transactional DDL.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261130_0016'
down_revision = '20261130_0015'
branch_labels = None
depends_on = None

EVENT_CHECK = "(event_type = 'earn' AND points_delta >= 0 AND qualifying_delta = points_delta) OR (event_type = 'reversal' AND points_delta <= 0 AND qualifying_delta = points_delta) OR (event_type = 'redeem' AND points_delta < 0 AND qualifying_delta = 0) OR (event_type = 'release' AND points_delta > 0 AND qualifying_delta = 0)"


def upgrade():
    # Lock against order/payment writes before validating the Phase 1 invariant.
    op.execute('LOCK TABLE orders, loyalty_accounts, loyalty_transactions IN SHARE ROW EXCLUSIVE MODE')
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM loyalty_accounts a WHERE a.total_points <>
            (SELECT coalesce(sum(t.points_delta),0) FROM loyalty_transactions t WHERE t.user_id=a.user_id))
        THEN RAISE EXCEPTION 'Loyalty ledger mismatch; reconcile before migration'; END IF;
    END $$""")
    op.add_column('loyalty_accounts', sa.Column('available_points', sa.Numeric(50,0), nullable=False, server_default='0'))
    op.execute('UPDATE loyalty_accounts SET available_points = total_points')
    op.create_check_constraint('ck_loyalty_available', 'loyalty_accounts', 'available_points >= 0')
    op.add_column('loyalty_transactions', sa.Column('qualifying_delta', sa.Numeric(50,0), nullable=False, server_default='0'))
    op.execute('UPDATE loyalty_transactions SET qualifying_delta = points_delta')
    op.drop_constraint('ck_loyalty_event', 'loyalty_transactions', type_='check')
    op.create_check_constraint('ck_loyalty_event', 'loyalty_transactions', EVENT_CHECK)
    for name, precision, scale in [('points_discount_vnd',38,2), ('redeemed_points',50,0), ('earned_points',50,0)]:
        op.add_column('orders', sa.Column(name, sa.Numeric(precision,scale), nullable=False, server_default='0'))
    op.execute('UPDATE orders SET earned_points = floor((subtotal_vnd-discount_vnd)/10000)')
    op.drop_constraint('ck_orders_total', 'orders', type_='check')
    op.create_check_constraint('ck_orders_total', 'orders', 'total_vnd = subtotal_vnd + shipping_vnd - discount_vnd - points_discount_vnd')
    op.create_check_constraint('ck_orders_points', 'orders', 'redeemed_points >= 0 AND points_discount_vnd = redeemed_points * 100 AND points_discount_vnd <= (subtotal_vnd - discount_vnd) * 0.20 AND earned_points >= 0')
    op.add_column('coupons', sa.Column('member_benefit', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('coupon_usages', sa.Column('benefit_day', sa.Date()))
    op.drop_index('uq_coupon_usages_active_customer', table_name='coupon_usages')
    op.create_index('uq_coupon_usages_active_customer', 'coupon_usages', ['coupon_id','user_id'], unique=True,
                    postgresql_where=sa.text("status = 'active' AND benefit_day IS NULL"))
    op.create_index('uq_member_benefit_daily', 'coupon_usages', ['user_id','benefit_day'], unique=True,
                    postgresql_where=sa.text("status = 'active' AND benefit_day IS NOT NULL"))
    op.alter_column('marketing_campaigns', 'coupon_id', existing_type=sa.Integer(), nullable=True)
    op.add_column('marketing_campaigns', sa.Column('automatic_tier', sa.String(10)))
    op.create_unique_constraint('uq_marketing_campaigns_automatic_tier', 'marketing_campaigns', ['automatic_tier'])
    op.create_check_constraint('ck_campaign_kind', 'marketing_campaigns', "(automatic_tier IS NULL AND coupon_id IS NOT NULL) OR (automatic_tier IS NOT NULL AND automatic_tier IN ('vip','pro') AND automatic_tier = target_tier AND coupon_id IS NULL)")
    op.create_table('loyalty_tier_milestones',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('tier', sa.String(10), primary_key=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("tier IN ('vip','pro')", name='ck_loyalty_milestone_tier'))
    # Baseline historical achievements WITHOUT creating campaigns/recipients.
    for target, threshold in [('vip',500),('pro',1500)]:
        # Preserve achievements even when an old refund lowered the current tier.
        op.execute(f"""INSERT INTO loyalty_tier_milestones(user_id,tier)
            SELECT user_id,'{target}' FROM (
                SELECT user_id,sum(points_delta) OVER (PARTITION BY user_id ORDER BY id) AS cumulative
                FROM loyalty_transactions
            ) history GROUP BY user_id HAVING max(cumulative) >= {threshold}""")


def downgrade():
    raise RuntimeError('Retain reward ledger and daily benefit evidence; destructive downgrade is not supported')
