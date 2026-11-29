"""Add optional product prose; preserve existing catalog and descriptions."""
from alembic import op
import sqlalchemy as sa

revision = '20261129_0014'
down_revision = '20261129_0013'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column['name']: column for column in sa.inspect(bind).get_columns('products')}
    if 'description' in columns:
        column = columns['description']
        if not isinstance(column['type'], sa.Text) or not column['nullable']:
            raise RuntimeError('Existing description column requires manual schema review')
        return
    op.add_column('products', sa.Column('description', sa.Text(), nullable=True))


def downgrade():
    raise RuntimeError('Retain description data during application rollback')
