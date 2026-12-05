"""Current intent kept separate from explicit long-term preferences; additive only."""
from alembic import op
import sqlalchemy as sa

revision = '20261201_0018'
down_revision = '20261201_0017'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('atelier_design_intents',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('document', sa.JSON(none_as_null=True), nullable=True),
        sa.Column('reference_product_id', sa.Integer(), sa.ForeignKey('products.id', ondelete='SET NULL')),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('revision >= 1', name='ck_atelier_intent_revision'))


def downgrade():
    raise RuntimeError('Preserve design briefs; disable routes instead of dropping customer data')
