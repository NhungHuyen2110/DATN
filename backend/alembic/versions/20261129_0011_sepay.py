"""Add SePay without rewriting existing orders or payment history."""
from alembic import op
import sqlalchemy as sa

revision = "20261129_0011"
down_revision = "20261122_0010"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_orders_payment_method", "orders", type_="check")
    op.create_check_constraint("ck_orders_payment_method", "orders", "payment_method IN ('cod','vnpay','sepay')")
    op.add_column("payment_transactions", sa.Column("sepay_details", sa.JSON(), nullable=True))
    op.create_table("sepay_webhooks",
        sa.Column("transaction_id", sa.String(100), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))


def downgrade():
    # Rolling back code is safe; discarding bank audit history is not automatic.
    raise RuntimeError("Keep the additive SePay schema and audit history when rolling back application code")
