"""Keep existing products visible without changing identity or inventory."""
from alembic import op
import sqlalchemy as sa

revision = '20261129_0013'
down_revision = '20261129_0012'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('products', sa.Column('is_visible', sa.Boolean(), nullable=False,
                                      server_default=sa.true()))


def downgrade():
    # Preserve visibility decisions during application rollback.
    raise RuntimeError('Retain is_visible during application rollback')
