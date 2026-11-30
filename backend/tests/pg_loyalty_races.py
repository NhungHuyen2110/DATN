"""Opt-in only: LOYALTY_TEST_DATABASE_URL must identify a dedicated *_test DB.

Creates a unique fixture schema; never uses the application's configured DB.
Run explicitly, outside offline discovery: python backend/tests/pg_loyalty_races.py
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from pathlib import Path
import sys
from threading import Barrier, Event
import unittest
from unittest.mock import patch
from uuid import uuid4
import sqlalchemy as sa
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(os.getenv('LOYALTY_TEST_DATABASE_URL'), 'No dedicated PostgreSQL test URL supplied')
class LoyaltyRaces(unittest.TestCase):
    def setUp(self):
        url = sa.engine.make_url(os.environ['LOYALTY_TEST_DATABASE_URL'])
        if url.get_backend_name() != 'postgresql' or not (url.database or '').endswith('_test'):
            raise RuntimeError('Only a dedicated PostgreSQL *_test database is allowed')
        with patch('dotenv.load_dotenv'), patch.dict(os.environ, {'POSTGRES_PASSWORD':'unused','POSTGRES_DB':'unused'}):
            from app.core.database import Base
            from app.models import Order, Role, User
        self.Order = Order
        raw = sa.create_engine(url, connect_args={'options':'-c statement_timeout=10000 -c lock_timeout=5000'})
        self.addCleanup(raw.dispose)
        schema = 'loyalty_test_' + uuid4().hex
        with raw.begin() as conn:
            actual, version = conn.execute(sa.text('SELECT current_database(), current_setting(\'server_version_num\')::int')).one()
            if actual != url.database or not actual.endswith('_test') or version // 10000 != 17:
                raise RuntimeError('Verified PostgreSQL 17 test database required before fixture writes')
            conn.execute(sa.schema.CreateSchema(schema))
        # Retain QA evidence. Never drop test schemas/databases automatically.
        self.schema = schema
        self.engine = raw.execution_options(schema_translate_map={None:schema})
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db, db.begin():
            db.add(Role(id=1,name='customer')); db.flush()
            db.add(User(id=1,role_id=1,full_name='Test',email='test@example.com',password_hash='unused',is_active=True)); db.flush()
            for ident in (1,2):
                db.add(Order(id=ident,code=f'TEST-{ident}',user_id=1,recipient_name='Test',phone='0912345678',address='Test address',
                    status='delivered',payment_status='paid',payment_method='cod',stock_restored=False,
                    subtotal_vnd=Decimal('5000000'),discount_vnd=Decimal('500000'),shipping_vnd=Decimal('30000'),total_vnd=Decimal('4530000')))
        with raw.begin() as conn:
            if conn.scalar(sa.text('SELECT current_database()')) != url.database:
                raise RuntimeError('Database identity changed; refusing fixture sequence update')
            conn.execute(sa.text("SELECT setval(pg_get_serial_sequence(:table_name, 'id'), 2, true)"),
                         {'table_name': schema + '.orders'})

    def assert_ledger(self, expected):
        from app.services.loyalty import balance
        from app.models import LoyaltyTransaction
        with Session(self.engine) as db:
            ledger = int(db.scalar(sa.select(sa.func.coalesce(sa.func.sum(LoyaltyTransaction.points_delta), 0))))
            self.assertEqual(balance(db,1), expected)
            self.assertEqual(ledger, expected)

    def race(self, ids):
        from app.services.loyalty import reconcile_order, balance
        gate = Barrier(2)
        def earn(ident):
            with Session(self.engine) as db, db.begin():
                pid = db.scalar(sa.text('SELECT pg_backend_pid()'))
                gate.wait(timeout=5)
                order = db.scalar(sa.select(self.Order).where(self.Order.id==ident).with_for_update())
                reconcile_order(db,order)
                return pid
        with ThreadPoolExecutor(max_workers=2) as pool:
            pids = list(pool.map(earn,ids))
        self.assertEqual(len(set(pids)), 2)
        self.assert_ledger(450*len(set(ids)))

    def test_same_order_once(self):
        self.race([1,1])

    def test_two_orders_no_lost_update(self):
        self.race([1,2])

    def test_two_orders_with_existing_account(self):
        from app.models import LoyaltyAccount
        with Session(self.engine) as db, db.begin():
            db.add(LoyaltyAccount(user_id=1, total_points=0))
        self.race([1,2])

    def test_backfill_concurrent_with_order_processing(self):
        from app.services.loyalty import backfill, reconcile_order
        gate = Barrier(2)
        def work(is_backfill):
            with Session(self.engine) as db:
                pid = db.scalar(sa.text('SELECT pg_backend_pid()'))
                gate.wait(timeout=5)
                if is_backfill:
                    backfill(db, apply=True)
                else:
                    order = db.scalar(sa.select(self.Order).where(self.Order.id==1).with_for_update())
                    reconcile_order(db, order)
                    db.commit()
                return pid
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(len(set(pool.map(work, (True,False)))), 2)
        self.assert_ledger(900)
        with Session(self.engine) as db:
            self.assertEqual(backfill(db,apply=True)['eligible_orders'],0)

    def test_first_account_foreign_key_vs_customer_order_lock(self):
        # First account INSERT implicitly takes KEY SHARE on users via its FK.
        # Exercise the existing customer -> order locking path against backfill.
        from app.services.loyalty import reconcile_order
        from app.services.orders import lock_user
        user_locked, order_locked = Event(), Event()
        def customer_path():
            with Session(self.engine) as db, db.begin():
                lock_user(db,1,'customer')
                user_locked.set()
                if not order_locked.wait(5): raise RuntimeError('Order worker did not start')
                db.scalar(sa.select(self.Order).where(self.Order.id==1).with_for_update())
        def backfill_path():
            if not user_locked.wait(5): raise RuntimeError('Customer worker did not start')
            with Session(self.engine) as db, db.begin():
                order=db.scalar(sa.select(self.Order).where(self.Order.id==1).with_for_update())
                order_locked.set()
                reconcile_order(db,order)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(customer_path), pool.submit(backfill_path)]
            for future in futures: future.result(timeout=15)
        self.assert_ledger(450)

    def test_tier_coupon_checkout_rechecked(self):
        from datetime import datetime, timedelta, timezone
        from fastapi import HTTPException
        from app.import_catalog import load_sources, load_models, insert_plan
        from app.models import Cart, CartItem, Coupon
        from app.schemas.order import CheckoutRequest
        from app.services.orders import checkout
        sources = load_sources()
        sources['products'] = sources['products'][:1]
        sources['products'][0]['stock'] = 5
        with Session(self.engine) as db, db.begin():
            insert_plan(db, {n:(rows,0) for n,rows in sources.items()}, load_models())
            cart=Cart(user_id=1); db.add(cart); db.flush()
            db.add(CartItem(cart_id=cart.id, product_id=1, quantity=1))
            db.add(Coupon(code='VIPTEST',target_tier='vip',discount_type='percent',discount_value=10,
                min_order_vnd=0,used_count=0,is_active=True,starts_at=datetime.now(timezone.utc)-timedelta(days=1),
                ends_at=datetime.now(timezone.utc)+timedelta(days=1)))
        payload=CheckoutRequest(recipient_name='Test',phone='0912345678',address='Test address',coupon_code='VIPTEST')
        with Session(self.engine) as db:
            with self.assertRaises(HTTPException) as error:
                checkout(db,1,payload)
            self.assertEqual(error.exception.status_code,409)
        self.race([1,2])
        with Session(self.engine) as db:
            result=checkout(db,1,payload)
            self.assertEqual(result['coupon_code'],'VIPTEST')
        self.assert_ledger(900)

    def test_rollback_removes_account_and_ledger(self):
        from app.services.loyalty import reconcile_order, balance
        from app.models import LoyaltyTransaction
        with Session(self.engine) as db:
            order=db.scalar(sa.select(self.Order).where(self.Order.id==1).with_for_update())
            reconcile_order(db,order); db.rollback()
            self.assertEqual(balance(db,1),0)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(LoyaltyTransaction)),0)


if __name__ == '__main__':
    unittest.main()
