"""Additive Phase 3.1; no existing rows or columns touched."""
from alembic import op
import sqlalchemy as sa

revision = '20261201_0017'
down_revision = '20261130_0016'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('atelier_briefs',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('preferences', sa.JSON(), nullable=False))
    op.create_table('atelier_profiles',
        sa.Column('graph_key', sa.String(36), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), unique=True),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('fingerprint', sa.String(64), nullable=False),
        sa.Column('generation', sa.Integer(), nullable=False),
        sa.Column('synced_fingerprint', sa.String(64)),
        sa.CheckConstraint('generation >= 1', name='ck_atelier_generation'))


def downgrade():
    raise RuntimeError('Preserve personalization data; disable routes/worker instead of destructive downgrade')
