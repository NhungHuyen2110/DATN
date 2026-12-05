"""Add customer quote responses without changing designs, orders or ledger."""
from alembic import op
import sqlalchemy as sa

revision = '20261204_0021'
down_revision = '20261203_0020'
branch_labels = depends_on = None


def upgrade():
    op.create_table('atelier_quote_responses',
        sa.Column('design_id', sa.Uuid(), sa.ForeignKey('atelier_designs.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('quote_sha256', sa.String(64), nullable=False),
        sa.Column('decision', sa.String(8), nullable=False),
        sa.Column('reason', sa.Text()),
        sa.Column('responded_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("decision IN ('accepted','declined')", name='ck_atelier_quote_decision'),
        sa.CheckConstraint("quote_sha256 ~ '^[0-9a-f]{64}$'", name='ck_atelier_quote_response_hash'),
        sa.CheckConstraint('reason IS NULL OR length(reason) <= 2000', name='ck_atelier_quote_response_reason'))
    op.execute("""
    CREATE FUNCTION atelier_quote_response_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE d atelier_designs%ROWTYPE;
    BEGIN
      IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'preserve customer quote response' USING ERRCODE='23514';
      END IF;
      SELECT * INTO d FROM atelier_designs WHERE id=NEW.design_id FOR KEY SHARE;
      IF d.id IS NULL OR d.user_id <> NEW.user_id OR d.status <> 'approved'
        OR d.confirmed_pricing_snapshot IS NULL
        OR EXISTS(SELECT 1 FROM orders WHERE custom_design_id=NEW.design_id) THEN
        RAISE EXCEPTION 'invalid customer quote response' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER atelier_quote_response_guard BEFORE INSERT OR UPDATE OR DELETE ON atelier_quote_responses
      FOR EACH ROW EXECUTE FUNCTION atelier_quote_response_guard();
    CREATE FUNCTION atelier_order_acceptance_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.source='custom' AND NOT EXISTS(SELECT 1 FROM atelier_quote_responses r
        WHERE r.design_id=NEW.custom_design_id AND r.user_id=NEW.user_id AND r.decision='accepted'
          AND r.quote_sha256=NEW.custom_snapshot->>'quote_sha256'
          AND NEW.custom_snapshot->'customer_response'->>'decision'='accepted'
          AND NEW.custom_snapshot->'customer_response'->>'quote_sha256'=r.quote_sha256) THEN
        RAISE EXCEPTION 'customer must accept the official quote' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER atelier_order_acceptance_guard BEFORE INSERT ON orders
      FOR EACH ROW EXECUTE FUNCTION atelier_order_acceptance_guard();
    """)


def downgrade():
    raise RuntimeError('Preserve customer decisions; use a forward migration')
