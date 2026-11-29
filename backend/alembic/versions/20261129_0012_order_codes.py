"""Add a daily code allocator without updating existing orders or identities."""
from alembic import op
import sqlalchemy as sa

revision = "20261129_0012"
down_revision = "20261129_0011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("order_code_counters",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("last_value", sa.Integer(), nullable=False),
        sa.CheckConstraint("last_value BETWEEN 1 AND 9999", name="ck_order_code_counter_range"))


def downgrade():
    # Keep allocation history when rolling application code back.
    raise RuntimeError("Keep daily order code allocation history during application rollback")
