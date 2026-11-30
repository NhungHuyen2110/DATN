"""Explicit PostgreSQL 17 migration/concurrency tests; retain all fixture schemas.

Requires verified LOYALTY_TEST_DATABASE_URL, never uses application DB settings.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
import json, os
from pathlib import Path
from threading import Barrier
from uuid import uuid4
import unittest
from unittest.mock import patch
import sqlalchemy as sa
from sqlalchemy.orm import Session
from pg_loyalty_races import LoyaltyRaces


class RewardRaces(LoyaltyRaces):
    def setup_checkout(self, points=500, benefit=False):
        from app.import_catalog import load_sources, load_models, insert_plan
        from app.models import Cart,CartItem,Product,Role,User
        from app.services.loyalty import reconcile_order
        from app.services.coupons import provision_member_benefits
        with Session(self.engine) as db,db.begin():
            order=db.get(self.Order,1)
            order.subtotal_vnd=Decimal(points)*10000; order.discount_vnd=0; order.total_vnd=order.subtotal_vnd+order.shipping_vnd
            reconcile_order(db,order,notify=False)
            sources=load_sources(); sources['products']=sources['products'][:2]
            for product in sources['products']:product['stock']=10; product['sale_price']=1000000
            insert_plan(db,{n:(rows,0) for n,rows in sources.items()},load_models())
            cart=Cart(user_id=1); db.add(cart);db.flush()
            rows=[CartItem(cart_id=cart.id,product_id=p,quantity=1) for p in (1,2)]
            db.add_all(rows);db.flush(); self.cart_ids=[r.id for r in rows]
            db.add(Role(id=2,name='admin'));db.flush()
            db.add_all([User(id=i,role_id=2,full_name='Admin',email=f'admin{i}@example.com',password_hash='unused',is_active=True) for i in (2,3)])
            if benefit:provision_member_benefits(db,apply=True,activate=True)

    def request(self,cart_id,points=0,code=None):
        from app.schemas.order import CheckoutRequest
        return CheckoutRequest(recipient_name='Fixture',phone='0912345678',address='Fixture address',
            cart_item_ids=[cart_id],redeemed_points=points,coupon_code=code)

    def concurrent(self, actions):
        gate=Barrier(len(actions))
        def run(action):
            from fastapi import HTTPException
            with Session(self.engine) as db:
                pid=db.scalar(sa.text('SELECT pg_backend_pid()'))
                gate.wait(timeout=10)
                try:return pid,True,action(db)
                except HTTPException as error:return pid,False,error.detail
        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            results=list(pool.map(run,actions))
        self.assertEqual(len({r[0] for r in results}),len(actions))
        return results

    def check_balances(self,available,qualifying):
        from app.services.loyalty import summary, checked_balances
        from app.models import LoyaltyAccount
        with Session(self.engine) as db:
            s=summary(db,1)
            self.assertEqual((s['available_points'],s['qualifying_points']),(available,qualifying))
            self.assertEqual(checked_balances(db,db.get(LoyaltyAccount,1)),(available,qualifying))

    def test_reward_two_checkouts_cannot_overspend(self):
        from app.services.orders import checkout
        self.setup_checkout(points=500)
        results=self.concurrent([lambda db:checkout(db,1,self.request(self.cart_ids[0],400)),
            lambda db:checkout(db,1,self.request(self.cart_ids[1],400))])
        self.assertEqual(sum(r[1] for r in results),1,results)
        self.check_balances(100,500)

    def test_reward_two_checkouts_daily_benefit_once(self):
        from app.services.orders import checkout
        from app.models import CouponUsage
        self.setup_checkout(points=500,benefit=True)
        results=self.concurrent([lambda db:checkout(db,1,self.request(self.cart_ids[0],10,'VIP05')),
            lambda db:checkout(db,1,self.request(self.cart_ids[1],10,'VIP05'))])
        self.assertEqual(sum(r[1] for r in results),1,results)
        self.check_balances(490,500)
        with Session(self.engine) as db:self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(CouponUsage)),1)

    def test_reward_two_cancel_requests_release_once(self):
        from app.services.orders import checkout,change_status
        self.setup_checkout(points=500,benefit=True)
        with Session(self.engine) as db:order=checkout(db,1,self.request(self.cart_ids[0],100,'VIP05'))
        results=self.concurrent([lambda db:change_status(db,2,order['id'],'cancelled'),
            lambda db:change_status(db,3,order['id'],'cancelled')])
        self.assertTrue(all(r[1] for r in results),results)
        self.check_balances(500,500)

    def test_reward_earn_and_checkout_no_deadlock(self):
        from app.services.orders import checkout
        from app.services.loyalty import reconcile_order
        self.setup_checkout(points=500)
        def earn(db):
            order=db.scalar(sa.select(self.Order).where(self.Order.id==2).with_for_update())
            reconcile_order(db,order);db.commit()
        results=self.concurrent([earn,lambda db:checkout(db,1,self.request(self.cart_ids[0],400))])
        self.assertTrue(all(r[1] for r in results),results)
        self.check_balances(550,950)

    def test_reward_checkout_and_cancel_no_deadlock(self):
        from app.services.orders import checkout,change_status
        self.setup_checkout(points=500,benefit=True)
        with Session(self.engine) as db:order=checkout(db,1,self.request(self.cart_ids[0],100,'VIP05'))
        results=self.concurrent([lambda db:change_status(db,2,order['id'],'cancelled'),
            lambda db:checkout(db,1,self.request(self.cart_ids[1],100,'VIP05'))])
        self.assertTrue(results[0][1],results)
        self.check_balances(400 if results[1][1] else 500,500)

    def test_reward_concurrent_deliveries_queue_upgrade_once(self):
        from app.models import User,CampaignRecipient,LoyaltyTierMilestone
        with Session(self.engine) as db,db.begin():
            user=db.get(User,1);user.marketing_opt_in=True;user.marketing_token='m'*43
        self.race([1,2])
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(CampaignRecipient)),1)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(LoyaltyTierMilestone)),1)


@unittest.skipUnless(os.getenv('LOYALTY_TEST_DATABASE_URL'),'Dedicated PostgreSQL test URL required')
class RewardMigration(unittest.TestCase):
    def setUp(self):
        url=sa.engine.make_url(os.environ['LOYALTY_TEST_DATABASE_URL'])
        assert url.get_backend_name()=='postgresql' and url.database.endswith('_test')
        engine=sa.create_engine(url)
        self.addCleanup(engine.dispose)
        self.schema='reward_migration_'+uuid4().hex
        with engine.begin() as c:
            actual,version=c.execute(sa.text("SELECT current_database(),current_setting('server_version_num')::int")).one()
            assert actual==url.database and version//10000==17
            c.execute(sa.schema.CreateSchema(self.schema))
        self.engine=sa.create_engine(url,connect_args={'options':f'-c search_path={self.schema} -c lock_timeout=5000 -c statement_timeout=45000'})
        self.addCleanup(self.engine.dispose)
        from alembic import command
        from alembic.config import Config
        self.config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
        with self.engine.begin() as c:
            assert c.scalar(sa.text('SELECT current_schema()'))==self.schema
            self.config.attributes['connection']=c
            command.upgrade(self.config,'20261130_0015')
            c.execute(sa.text("INSERT INTO roles(id,name) VALUES (1,'customer')"))
            c.execute(sa.text("INSERT INTO users(id,role_id,full_name,email,password_hash,is_active,created_at,marketing_opt_in,marketing_token) VALUES (1,1,'Fixture','fixture@example.com','unused',true,now(),true,:token)"),{'token':'t'*43})
            c.execute(sa.text("INSERT INTO orders(id,code,user_id,recipient_name,phone,address,status,payment_status,payment_method,stock_restored,subtotal_vnd,discount_vnd,shipping_vnd,total_vnd) VALUES (1,'PHASE1',1,'Fixture','0912345678','Test address','delivered','paid','cod',false,35580000,0,30000,35610000)"))
            c.execute(sa.text('INSERT INTO loyalty_accounts(user_id,total_points) VALUES (1,3558)'))
            c.execute(sa.text("INSERT INTO loyalty_transactions(user_id,order_id,event_type,points_delta) VALUES(1,1,'earn',3558)"))
            c.execute(sa.text("INSERT INTO coupons(id,code,discount_type,discount_value,min_order_vnd,used_count,starts_at,ends_at,is_active) VALUES(1,'LEGACY','percent',10,0,0,now(),now()+interval '1 year',true)"))
            c.execute(sa.text("INSERT INTO marketing_campaigns(id,campaign_name,target_tier,coupon_id,subject,content,created_by) VALUES(1,'Preserve','all',1,'Preserve','Preserve',1)"))
            c.execute(sa.text('INSERT INTO campaign_recipients(campaign_id,user_id) VALUES(1,1)'))

    def fingerprint(self,c,table,exclude=()):
        rows=c.execute(sa.text('SELECT to_jsonb(t) FROM '+table+' t')).scalars()
        return sorted(json.dumps({k:v for k,v in row.items() if k not in exclude},sort_keys=True) for row in rows)

    def test_reward_migration_preserves_phase1_data(self):
        from alembic import command
        excluded={'loyalty_accounts':['available_points'],'loyalty_transactions':['qualifying_delta'],
            'orders':['points_discount_vnd','redeemed_points','earned_points'],'coupons':['member_benefit'],
            'marketing_campaigns':['automatic_tier']}
        with self.engine.begin() as c:
            tables=sa.inspect(c).get_table_names()
            before={t:self.fingerprint(c,t) for t in tables if t!='alembic_version'}
            self.config.attributes['connection']=c
            command.upgrade(self.config,'20261130_0016')
            self.assertEqual(c.scalar(sa.text('SELECT version_num FROM alembic_version')),'20261130_0016')
            for t,rows in before.items():self.assertEqual(rows,self.fingerprint(c,t,excluded.get(t,())),t)
            self.assertEqual(tuple(c.execute(sa.text('SELECT total_points,available_points FROM loyalty_accounts')).one()),(3558,3558))
            self.assertEqual(c.scalar(sa.text('SELECT qualifying_delta FROM loyalty_transactions')),3558)
            self.assertEqual(c.scalar(sa.text('SELECT count(*) FROM loyalty_tier_milestones')),2)
            self.assertEqual(c.scalar(sa.text('SELECT count(*) FROM campaign_recipients')),1)
            self.assertEqual(c.scalar(sa.text("SELECT count(*) FROM coupons WHERE code IN ('VIP05','PRO10')")),0)

    def test_reward_migration_corruption_rolls_back(self):
        from alembic import command
        with self.engine.begin() as c:c.execute(sa.text('UPDATE loyalty_accounts SET total_points=3559'))
        with self.assertRaises(sa.exc.DBAPIError):
            with self.engine.begin() as c:
                self.config.attributes['connection']=c
                command.upgrade(self.config,'20261130_0016')
        with self.engine.begin() as c:
            self.assertEqual(c.scalar(sa.text('SELECT version_num FROM alembic_version')),'20261130_0015')
            self.assertNotIn('available_points',{col['name'] for col in sa.inspect(c).get_columns('loyalty_accounts')})

    def test_reward_migration_preserves_historical_highest_tier(self):
        from alembic import command
        with self.engine.begin() as c:
            c.execute(sa.text("INSERT INTO loyalty_transactions(user_id,order_id,event_type,points_delta) VALUES(1,1,'reversal',-2500)"))
            c.execute(sa.text('UPDATE loyalty_accounts SET total_points=1058'))
            self.config.attributes['connection']=c
            command.upgrade(self.config,'20261130_0016')
            self.assertEqual(c.scalar(sa.text('SELECT available_points FROM loyalty_accounts')),1058)
            self.assertEqual(c.scalar(sa.text('SELECT count(*) FROM loyalty_tier_milestones')),2)
            self.assertEqual(c.scalar(sa.text('SELECT count(*) FROM campaign_recipients')),1)


if __name__=='__main__':
    suite=unittest.TestSuite()
    for cls in (LoyaltyRaces,RewardRaces,RewardMigration):
        names=[n for n in cls.__dict__ if n.startswith('test_')]
        suite.addTests(cls(n) for n in names)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
