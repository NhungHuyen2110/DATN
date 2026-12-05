"""Explicit custom orders; catalog FKs and order/product uniqueness retained.

Downgrade refuses ANY custom binding, including cancelled orders. No data is
deleted. Upgrade/downgrade must run transactionally, after writers are quiesced.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '20261203_0020'
down_revision = '20261203_0019'
branch_labels = depends_on = None


def upgrade():
    op.add_column('orders',sa.Column('source',sa.String(8),nullable=False,server_default='catalog'))
    op.add_column('orders',sa.Column('custom_design_id',sa.Uuid()))
    op.add_column('orders',sa.Column('custom_snapshot',JSONB(none_as_null=True)))
    op.add_column('orders',sa.Column('custom_request_sha256',sa.String(64)))
    op.create_foreign_key('fk_orders_custom_design','orders','atelier_designs',['custom_design_id'],['id'],ondelete='RESTRICT')
    op.create_unique_constraint('uq_orders_custom_design_id','orders',['custom_design_id'])
    op.drop_constraint('ck_orders_stock_restored','orders',type_='check')
    op.create_check_constraint('ck_orders_stock_restored','orders',"(source = 'custom' AND NOT stock_restored) OR (source = 'catalog' AND ((status = 'cancelled' AND stock_restored) OR (status <> 'cancelled' AND NOT stock_restored)))")
    op.create_check_constraint('ck_orders_source','orders',"(source = 'catalog' AND custom_design_id IS NULL AND custom_snapshot IS NULL AND custom_request_sha256 IS NULL) OR (source = 'custom' AND custom_design_id IS NOT NULL AND custom_snapshot IS NOT NULL AND custom_request_sha256 IS NOT NULL AND coupon_id IS NULL AND coupon_code IS NULL AND discount_vnd = 0 AND redeemed_points = 0 AND points_discount_vnd = 0 AND earned_points = 0)")
    op.add_column('order_items',sa.Column('source',sa.String(8),nullable=False,server_default='catalog'))
    op.add_column('order_items',sa.Column('custom_design_id',sa.Uuid()))
    op.add_column('order_items',sa.Column('custom_reference',sa.String(64)))
    op.alter_column('order_items','product_id',nullable=True)
    op.alter_column('order_items','sku',nullable=True)
    op.create_foreign_key('fk_order_items_custom_design','order_items','atelier_designs',['custom_design_id'],['id'],ondelete='RESTRICT')
    op.create_unique_constraint('uq_order_items_custom_design','order_items',['custom_design_id'])
    op.create_check_constraint('ck_order_items_source','order_items',"(source = 'catalog' AND product_id IS NOT NULL AND sku IS NOT NULL AND custom_design_id IS NULL AND custom_reference IS NULL) OR (source = 'custom' AND product_id IS NULL AND sku IS NULL AND custom_design_id IS NOT NULL AND custom_reference IS NOT NULL AND quantity = 1)")
    op.execute("""
    CREATE FUNCTION atelier_custom_order_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE d atelier_designs%ROWTYPE; p orders%ROWTYPE;
    BEGIN
      IF TG_TABLE_NAME = 'orders' THEN
        IF TG_OP = 'UPDATE' AND (OLD.source IS DISTINCT FROM NEW.source OR
          OLD.custom_design_id IS DISTINCT FROM NEW.custom_design_id OR
          (OLD.source = 'custom' AND (to_jsonb(OLD) - ARRAY['status','payment_status','updated_at'])
            IS DISTINCT FROM (to_jsonb(NEW) - ARRAY['status','payment_status','updated_at']))) THEN
          RAISE EXCEPTION 'immutable custom order contract' USING ERRCODE='23514';
        END IF;
        IF NEW.source = 'custom' AND TG_OP = 'INSERT' THEN
          SELECT * INTO d FROM atelier_designs WHERE id = NEW.custom_design_id FOR KEY SHARE;
          IF d.id IS NULL OR d.status <> 'approved' OR d.user_id <> NEW.user_id
            OR d.reviewed_role <> 'admin' OR d.confirmed_pricing_snapshot IS NULL
            OR d.confirmed_price_vnd IS NULL OR d.confirmed_price_vnd <= 0
            OR NEW.custom_snapshot->'official_quote' IS DISTINCT FROM d.confirmed_pricing_snapshot
            OR NEW.custom_snapshot->'submission' IS DISTINCT FROM d.submission_snapshot
            OR d.confirmed_pricing_snapshot->>'currency' IS DISTINCT FROM 'VND'
            OR d.confirmed_pricing_snapshot->>'design_id' IS DISTINCT FROM d.id::text
            OR d.confirmed_pricing_snapshot->>'submission_revision' IS DISTINCT FROM d.submission_revision::text
            OR d.confirmed_pricing_snapshot->>'reviewer_id' IS DISTINCT FROM d.reviewed_by::text
            OR (d.confirmed_pricing_snapshot->>'amount_vnd')::numeric IS DISTINCT FROM d.confirmed_price_vnd
            OR NEW.subtotal_vnd <> d.confirmed_price_vnd
            OR jsonb_typeof(NEW.custom_snapshot) IS DISTINCT FROM 'object'
            OR octet_length(NEW.custom_snapshot::text) > 350000
            OR NEW.custom_request_sha256 !~ '^[0-9a-f]{64}$'
            OR NEW.status <> 'pending' OR NEW.payment_status <> 'unpaid' THEN
            RAISE EXCEPTION 'invalid approved custom quote binding' USING ERRCODE='23514';
          END IF;
        END IF;
      ELSE
        IF TG_OP = 'DELETE' THEN
          IF OLD.source = 'custom' THEN RAISE EXCEPTION 'preserve custom line' USING ERRCODE='23514'; END IF;
          RETURN OLD;
        END IF;
        IF TG_OP = 'UPDATE' AND (OLD.source IS DISTINCT FROM NEW.source OR
          (OLD.source = 'custom' AND to_jsonb(OLD) IS DISTINCT FROM to_jsonb(NEW))) THEN
          RAISE EXCEPTION 'immutable custom line' USING ERRCODE='23514';
        END IF;
        SELECT * INTO p FROM orders WHERE id = NEW.order_id FOR KEY SHARE;
        IF NEW.source IS DISTINCT FROM p.source OR (NEW.source = 'custom' AND
          (NEW.custom_design_id IS DISTINCT FROM p.custom_design_id OR
           NEW.unit_price_vnd IS DISTINCT FROM p.subtotal_vnd OR
           NEW.product_name IS DISTINCT FROM p.custom_snapshot->>'name' OR
           NEW.custom_reference IS DISTINCT FROM 'ATELIER:' || p.custom_design_id::text)) THEN
          RAISE EXCEPTION 'mixed or malformed order line' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER atelier_custom_order_guard BEFORE INSERT OR UPDATE ON orders
      FOR EACH ROW EXECUTE FUNCTION atelier_custom_order_guard();
    CREATE TRIGGER atelier_custom_line_guard BEFORE INSERT OR UPDATE OR DELETE ON order_items
      FOR EACH ROW EXECUTE FUNCTION atelier_custom_order_guard();
    CREATE FUNCTION atelier_custom_order_complete() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.source = 'custom' AND NOT EXISTS (SELECT 1 FROM order_items
        WHERE order_id = NEW.id AND source = 'custom' AND custom_design_id = NEW.custom_design_id) THEN
        RAISE EXCEPTION 'custom order requires its single line' USING ERRCODE='23514';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER atelier_custom_order_complete AFTER INSERT OR UPDATE ON orders
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION atelier_custom_order_complete();
    """)


def downgrade():
    # Acquire locks before checking, so a writer cannot race the refusal condition.
    op.execute('LOCK TABLE orders, order_items IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM orders WHERE source <> 'catalog' OR custom_design_id IS NOT NULL) OR EXISTS(SELECT 1 FROM order_items WHERE source <> 'catalog' OR product_id IS NULL OR sku IS NULL)")):
        raise RuntimeError('Downgrade refused: preserve custom order data; forward repair required')
    op.execute('DROP TRIGGER atelier_custom_order_complete ON orders')
    op.execute('DROP FUNCTION atelier_custom_order_complete()')
    op.execute('DROP TRIGGER atelier_custom_order_guard ON orders')
    op.execute('DROP TRIGGER atelier_custom_line_guard ON order_items')
    op.execute('DROP FUNCTION atelier_custom_order_guard()')
    op.drop_constraint('ck_order_items_source','order_items',type_='check')
    op.drop_constraint('uq_order_items_custom_design','order_items',type_='unique')
    op.drop_constraint('fk_order_items_custom_design','order_items',type_='foreignkey')
    op.alter_column('order_items','product_id',nullable=False)
    op.alter_column('order_items','sku',nullable=False)
    for column in ('custom_reference','custom_design_id','source'):
        op.drop_column('order_items',column)
    op.drop_constraint('ck_orders_source','orders',type_='check')
    op.drop_constraint('ck_orders_stock_restored','orders',type_='check')
    op.create_check_constraint('ck_orders_stock_restored','orders',"(status = 'cancelled' AND stock_restored) OR (status <> 'cancelled' AND NOT stock_restored)")
    op.drop_constraint('uq_orders_custom_design_id','orders',type_='unique')
    op.drop_constraint('fk_orders_custom_design','orders',type_='foreignkey')
    for column in ('custom_request_sha256','custom_snapshot','custom_design_id','source'):
        op.drop_column('orders',column)
