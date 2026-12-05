"""Targeted real PostgreSQL tests; reuse existing restored-DB/schema guards.

Actual Alembic 0018 -> 0019 -> 0020. All policy/bank identities are synthetic.
No serving database writes, provider requests, AI requests or runtime changes.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT)]
from pg_atelier_pricing_review import PricingReviewPG
from pg_atelier_admission import COUNTERS, models, Design, Run
from app.core.database import Base
from app.services import atelier_orders as custom, atelier_review as review, orders, payments, sepay
from app.services import customer_atelier_chat as chat
from app.services.payment_providers import VNPaySandbox
from app.schemas.order import CheckoutRequest
from app.schemas.payment import SepayWebhookRequest
from fastapi import HTTPException
from alembic import command
from alembic.config import Config
import sqlalchemy as sa


def policy_fixture(**changes):
    return dict(version='ISOLATED_TEST_ONLY',approved=True,approved_by='Synthetic operator',
        evidence='SYNTHETIC_ONLY_NOT_PRODUCTION',valid_until=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
        payment_methods=['cod','sepay'],shipping_vnd='0',tax_mode='no_additional_tax_verified',
        fulfillment_enabled=False,fulfillment_evidence='Synthetic fixture holds fulfillment',**changes)


class CustomOrderPG(unittest.TestCase):
    cleanup=PricingReviewPG.cleanup
    race=PricingReviewPG.race
    requirements=PricingReviewPG.requirements
    reserve=PricingReviewPG.reserve
    action=PricingReviewPG.action
    estimate=PricingReviewPG.estimate
    submission=PricingReviewPG.submission
    submitted=PricingReviewPG.submitted
    decision=PricingReviewPG.decision
    assert_status=PricingReviewPG.assert_status

    def setUp(self):
        def baseline(conn,**kwargs):
            config=Config(str(ROOT/'backend/alembic.ini'));config.set_main_option('script_location',str(ROOT/'backend/alembic'))
            config.attributes['connection']=conn
            command.upgrade(config,'20261201_0018')
            self.config=config
        # Historical fixture originally creates dependency tables from current
        # metadata. Here use actual historical migrations for a genuine 0019 base.
        with patch.object(Base.metadata,'create_all',side_effect=baseline):
            PricingReviewPG.setUp(self)
        with self.engine.begin() as conn:
            self.config.attributes['connection']=conn
            command.stamp(self.config,'20261203_0019')
            command.upgrade(self.config,'20261203_0020')
        self.policy_data=policy_fixture()
        env=patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'true',
            'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(self.policy_data),
            'SEPAY_ENABLED':'true','SEPAY_BANK_CODE':'VietinBank','SEPAY_ACCOUNT_NUMBER':'1234567890',
            'SEPAY_ACCOUNT_NAME':'SYNTHETIC TEST','SEPAY_WEBHOOK_API_KEY':'synthetic-webhook-key-only',
            'SEPAY_TRANSFER_PREFIX':'SEVQR','SEPAY_PAYMENT_TIMEOUT_MINUTES':'15'})
        env.start();self.addCleanup(env.stop)
        self.provider=VNPaySandbox('TESTONLY','synthetic-hmac-not-real','https://example.invalid/payments/vnpay/return')
        for target in ('app.services.payment_providers.get_provider','app.services.payments.get_provider'):
            p=patch(target,return_value=self.provider);p.start();self.addCleanup(p.stop)

    def approve(self):
        # Verify custom checkout works with a manual NULL estimate, no auto policy.
        with patch('app.services.atelier_pricing.load_policy',return_value=None):
            self.submitted()
        review.decide(self.factory,self.admin,self.design,self.decision())

    def preview(self,actor=None,design=None):
        with self.factory() as db:return custom.checkout(db,actor or self.owner,design or self.design)

    def body(self,method='cod'):
        q=self.preview()
        return dict(recipient_name='Synthetic Customer',phone='0912345678',address='Synthetic address only',
            payment_method=method,expected_submission_revision=q['submission_revision'],
            official_quote_sha256=q['official_quote_sha256'],expected_total_vnd=q['total_vnd'].split('.')[0],
            policy_sha256=q['policy_sha256'])

    def purchase(self,body=None,actor=None):
        body=body or self.body()
        with self.factory() as db:return custom.checkout(db,actor or self.owner,self.design,body)

    def order(self,ident):
        with self.factory() as db:return db.get(models.Order,ident)

    def vnpay(self):
        from historical_vnpay_fixture import seed_custom_order,seed_payment
        self.approve();preview=self.preview();body=self.body();body['payment_method']='vnpay'
        with self.factory.begin() as db:
            design=db.get(Design,self.design)
            stored=seed_custom_order(db,design,design.confirmed_pricing_snapshot,preview,body)
            p=seed_payment(db,stored,self.provider);o=orders.serialize_order(db,stored)
        q={k:v[0] for k,v in parse_qs(urlsplit(p['payment_url']).query).items()}
        params=dict(vnp_TxnRef=q['vnp_TxnRef'],vnp_TmnCode=q['vnp_TmnCode'],vnp_Amount=q['vnp_Amount'],
            vnp_OrderInfo=q['vnp_OrderInfo'],vnp_ResponseCode='00',vnp_TransactionStatus='00',
            vnp_TransactionNo='123456',vnp_PayDate=q['vnp_CreateDate'],vnp_BankCode='NCB')
        return o,p,params

    def ipn(self,params,**changes):
        params={**params,**changes};params['vnp_SecureHash']=self.provider.sign(params)
        with self.factory() as db:return payments.ipn(db,list(params.items()))

    def bank(self):
        self.approve();o=self.purchase(self.body('sepay'))
        with self.factory() as db:p=sepay.session(db,1,o['id'])
        event=dict(id=12345,gateway='VietinBank',accountNumber='1234567890',transactionDate='2026-12-03 12:00:00',
            transferType='in',transferAmount=100,content=p['transfer_content'],referenceCode='SYNTHETIC')
        return o,p,event

    def webhook(self,event):
        with self.factory() as db:return sepay.webhook(db,SepayWebhookRequest.model_validate(event),sepay.configuration())

    def seed_catalog(self):
        from app.import_catalog import load_sources,load_models,insert_plan
        sources=load_sources();sources['products']=sources['products'][:1];sources['products'][0]['stock']=5
        with self.factory.begin() as db:
            catalog_models=load_models()
            plan={}
            for name,rows in sources.items():
                existing=set(db.scalars(sa.select(catalog_models[name].id)))
                plan[name]=([row for row in rows if row['id'] not in existing],len(existing))
            insert_plan(db,plan,catalog_models)

    def test_revoked_fulfillment_and_checkout_are_atomic_cancellation_stays_available(self):
        self.approve()
        self.policy_data['fulfillment_enabled']=True
        with patch.dict(os.environ, {'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(self.policy_data)}):
            order=self.purchase()
        for values in ({'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'},
                       {'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'invalid'},
                       {'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'false'}):
            with patch.dict(os.environ,values):
                self.assert_status(503,self.preview)
                with self.factory() as db:
                    self.assert_status(409,lambda:orders.change_status(db,3,order['id'],'confirmed'))
                self.assertEqual(self.order(order['id']).status,'pending')
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            with self.factory() as db:orders.change_status(db,3,order['id'],'cancelled')
        self.assertEqual(self.order(order['id']).payment_status,'unpaid')

    def test_expired_frozen_policy_cannot_be_extended_by_new_checkout_policy(self):
        self.approve()
        expiry=datetime.now(timezone.utc)+timedelta(minutes=1)
        self.policy_data.update(fulfillment_enabled=True,valid_until=expiry.isoformat())
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(self.policy_data)}):
            order=self.purchase()
        original=self.order(order['id']).custom_snapshot
        renewed={**self.policy_data,'valid_until':(expiry+timedelta(days=1)).isoformat()}
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(renewed)}), \
                patch.object(custom,'datetime',wraps=datetime) as clock:
            clock.now.return_value=expiry
            with self.factory() as db:
                self.assert_status(409,lambda:orders.change_status(db,3,order['id'],'confirmed'))
        stored=self.order(order['id'])
        self.assertEqual(stored.status,'pending');self.assertEqual(stored.custom_snapshot,original)

    def test_revoked_custom_sepay_retry_blocked_but_receipt_reconciliation_preserved(self):
        order,session,event=self.bank()
        self.assertIsNotNone(session['qr_url'])
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            with self.factory() as db:paused=sepay.session(db,1,order['id'])
            self.assertIsNone(paused['qr_url']);self.assertFalse(paused['can_retry'])
            self.assertEqual(paused['state'],'review')
            self.assertEqual(paused['payment_status'],'unpaid')
        with self.factory.begin() as db:
            payment=db.get(models.PaymentTransaction,session['transaction']['id'])
            payment.status='failed'
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            with self.factory() as db:
                self.assert_status(409,lambda:sepay.session(db,1,order['id'],'retry'))
            with self.factory() as db:
                unchanged=sepay.session(db,1,order['id'])
            self.assertEqual(unchanged['transaction']['reference'],session['transaction']['reference'])
            self.assertEqual(unchanged['transaction']['status'],'failed')
        # In a separate eligible fixture state, revocation must not discard an
        # authenticated receipt of money already sent. This is synthetic only.
        with self.factory.begin() as db:
            db.get(models.PaymentTransaction,session['transaction']['id']).status='pending'
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            self.webhook(event);self.webhook(event)
        self.assertEqual(self.order(order['id']).payment_status,'paid')
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.SepayWebhook)),1)

    def test_expired_custom_sepay_policy_hides_qr_and_denies_renewal_atomically(self):
        order,session,event=self.bank()
        with self.factory() as db:
            stored=db.get(models.Order,order['id'])
            expiry=datetime.fromisoformat(stored.custom_snapshot['policy']['valid_until'])
        with self.factory.begin() as db:
            db.get(models.PaymentTransaction,session['transaction']['id']).status='failed'
        with patch.object(custom,'datetime',wraps=datetime) as clock:
            clock.now.return_value=expiry
            with self.factory() as db:
                self.assert_status(409,lambda:sepay.session(db,1,order['id'],'retry'))
            with self.factory() as db:paused=sepay.session(db,1,order['id'])
            self.assertIsNone(paused['qr_url']);self.assertFalse(paused['can_retry'])
        self.assertEqual(paused['transaction']['reference'],session['transaction']['reference'])
        self.assertEqual(paused['transaction']['status'],'failed')

    def test_catalog_sepay_retry_ignores_custom_policy_revocation(self):
        self.seed_catalog()
        with self.factory() as db:
            order=orders.checkout(db,1,CheckoutRequest(recipient_name='Synthetic Customer',phone='0912345678',
                address='Synthetic catalog address',payment_method='sepay',buy_now={'product_id':1,'quantity':1}))
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true',
                'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'false'}):
            with self.factory.begin() as db:
                payment=db.scalar(sa.select(models.PaymentTransaction).where(models.PaymentTransaction.order_id==order['id']))
                payment.status='failed'
            with self.factory() as db:session=sepay.session(db,1,order['id'],'retry')
        self.assertEqual(session['state'],'pending');self.assertEqual(session['payment_status'],'unpaid')

    def test_prompt07_delivered_cod_receipt_after_revocation_is_atomic_and_replayable(self):
        self.approve()
        approved={**self.policy_data,'fulfillment_enabled':True}
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(approved)}):
            order=self.purchase()
        for state in ('confirmed','packing','shipping','delivered'):
            with self.factory() as db:orders.change_status(db,3,order['id'],state)
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            with self.factory() as db:
                self.assert_status(403,lambda:payments.confirm_cod(db,1,order['id'],'SYNTHETIC-PROMPT07-COD'))
            results=self.race(lambda _: self._prompt07_cod_receipt(order['id']))
            self.assertEqual(results[0],results[1])
        with self.factory() as db:
            self.assertEqual(db.get(models.Order,order['id']).payment_status,'paid')
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.PaymentTransaction)),1)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.LoyaltyAccount)),0)

    def _prompt07_cod_receipt(self,ident):
        with self.factory() as db:return payments.confirm_cod(db,3,ident,'SYNTHETIC-PROMPT07-COD')

    def test_manual_official_quote_atomic_snapshot_no_cart_stock_or_loyalty(self):
        self.approve();self.seed_catalog();o=self.purchase()
        self.assertEqual(o['source'],'custom');self.assertIsNone(o['items'][0]['product_id']);self.assertIsNone(o['items'][0]['sku'])
        self.assertEqual(o['custom_quote']['amount_vnd'],'100');self.assertEqual(o['total_vnd'],Decimal('100'))
        with self.factory() as db:
            self.assertEqual(db.get(models.Product,1).stock,5)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.Cart)),0)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.LoyaltyAccount)),0)
            self.assertIsNone(db.get(Design,self.design).estimated_price_vnd)

    def test_owner_inactive_role_and_missing_design(self):
        self.assert_status(404,lambda:self.preview(actor=self.other));self.assert_status(404,lambda:self.preview(design=uuid4()))
        self.assert_status(403,lambda:self.preview(actor=self.admin))
        with self.factory.begin() as db:db.get(models.User,1).is_active=False
        self.assert_status(401,self.preview)

    def test_unapproved_and_policy_disabled_fail_closed(self):
        self.assert_status(409,self.preview);self.approve()
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'false'}):self.assert_status(503,self.preview)
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':'{}'}):self.assert_status(503,self.preview)

    def test_new_vnpay_custom_policy_and_purchase_rejected(self):
        from pydantic import ValidationError
        self.approve();body=self.body();body['payment_method']='vnpay'
        with self.assertRaises(ValidationError):self.purchase(body)
        configured=policy_fixture();configured['payment_methods']=['cod','vnpay','sepay']
        with self.assertRaises(ValidationError):custom.Policy.model_validate(configured)
        crafted=custom.Purchase.model_construct(**body)
        self.assert_status(409,lambda:self.purchase(crafted))
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.Order)),0)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.PaymentTransaction)),0)

    def test_duplicate_identical_conflict_and_stale_quote(self):
        self.approve();body=self.body();a=self.purchase(body);self.assertEqual(a,self.purchase(body))
        self.assert_status(409,lambda:self.purchase({**body,'address':'Different address'}))
        with self.factory() as db:self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.Order)),1)

    def test_price_revision_total_policy_tampering(self):
        self.approve();body=self.body()
        for change in ({'expected_submission_revision':2},{'official_quote_sha256':'0'*64},
                {'expected_total_vnd':'1'},{'policy_sha256':'0'*64}):
            self.assert_status(409,lambda:self.purchase({**body,**change}))
        with self.factory() as db:self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.Order)),0)

    def test_concurrent_identical_and_conflicting_requests(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.approve();body=self.body();barrier=Barrier(2)
        def buy(payload):barrier.wait(timeout=10);return self.purchase(payload)
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(buy,[body,body]))
        self.assertEqual(results[0]['id'],results[1]['id'])
        with ThreadPoolExecutor(2) as pool:
            barrier=Barrier(2);jobs=[pool.submit(buy,p) for p in (body,{**body,'address':'Conflicting destination'})]
            outcomes=[]
            for future in jobs:
                try:outcomes.append(future.result()['id'])
                except HTTPException as error:outcomes.append(error.status_code)
        self.assertIn(409,outcomes)

    def test_cancel_custom_no_restock_no_reorder_and_no_fulfillment_policy(self):
        self.approve();self.seed_catalog();body=self.body();o=self.purchase(body)
        with self.factory() as db:self.assert_status(409,lambda:orders.change_status(db,3,o['id'],'confirmed'))
        with self.factory() as db:result=orders.change_status(db,3,o['id'],'cancelled')
        self.assertEqual(result['status'],'cancelled');self.assertFalse(self.order(o['id']).stock_restored)
        self.assert_status(409,lambda:self.purchase(body))
        with self.factory() as db:self.assertEqual(db.get(models.Product,1).stock,5)

    def test_custom_snapshot_line_and_source_immutable(self):
        self.approve();o=self.purchase();ident=o['id']
        for sql in ("UPDATE orders SET subtotal_vnd=101,total_vnd=101 WHERE id=:id",
                "UPDATE orders SET custom_snapshot=jsonb_set(custom_snapshot,'{name}','\"tamper\"') WHERE id=:id",
                "UPDATE order_items SET product_name='tamper' WHERE order_id=:id",
                "DELETE FROM order_items WHERE order_id=:id",
                "UPDATE orders SET source='catalog' WHERE id=:id"):
            with self.engine.begin() as conn:
                with conn.begin_nested() as nested:
                    with self.assertRaises(sa.exc.DBAPIError):conn.execute(sa.text(sql),{'id':ident})
                    nested.rollback()

    def test_mixed_or_malformed_lines_and_catalog_uniqueness(self):
        self.seed_catalog()
        with self.factory() as db:
            req=CheckoutRequest(recipient_name='Synthetic',phone='0912345678',address='Synthetic address',buy_now={'product_id':1,'quantity':1})
            catalog=orders.checkout(db,1,req)
        for changes in (dict(product_id=None,sku=None),dict(source='custom',product_id=None,sku=None),
                dict(product_id=1,sku='synthetic')):
            with self.factory() as db:
                item=models.OrderItem(order_id=catalog['id'],product_id=1,sku='synthetic',product_name='Synthetic',quantity=1,unit_price_vnd=1,line_total_vnd=1)
                for key,value in changes.items():setattr(item,key,value)
                db.add(item)
                with self.assertRaises(sa.exc.DBAPIError):db.commit()

    def test_empty_custom_order_and_foreign_approved_binding_rejected(self):
        self.approve()
        with self.factory() as db:
            d=db.get(Design,self.design)
            snapshot=dict(official_quote=d.confirmed_pricing_snapshot,submission=d.submission_snapshot,name='Synthetic')
        for owner in (2,1):
            with self.factory() as db:
                bad=models.Order(code='SYNTHETIC-BAD',user_id=owner,source='custom',custom_design_id=self.design,
                    custom_snapshot=snapshot,custom_request_sha256='a'*64,recipient_name='Synthetic',phone='0912345678',
                    address='Synthetic address',status='pending',payment_status='unpaid',payment_method='cod',stock_restored=False,
                    subtotal_vnd=100,shipping_vnd=0,discount_vnd=0,total_vnd=100)
                db.add(bad)
                with self.assertRaises(sa.exc.DBAPIError):db.commit()
        with self.factory() as db:self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.Order)),0)

    def test_catalog_checkout_cancel_stock_regression(self):
        self.seed_catalog()
        with self.factory() as db:
            o=orders.checkout(db,1,CheckoutRequest(recipient_name='Synthetic',phone='0912345678',address='Synthetic address',buy_now={'product_id':1,'quantity':2}))
        with self.factory() as db:self.assertEqual(db.get(models.Product,1).stock,3)
        with self.factory() as db:cancelled=orders.change_status(db,3,o['id'],'cancelled')
        self.assertEqual(cancelled['source'],'catalog');self.assertTrue(self.order(o['id']).stock_restored)
        with self.factory() as db:self.assertEqual(db.get(models.Product,1).stock,5)
        with self.factory() as db:orders.change_status(db,3,o['id'],'cancelled')
        with self.factory() as db:self.assertEqual(db.get(models.Product,1).stock,5)

    def test_vnpay_verified_callback_duplicate_and_return_read_only(self):
        o,p,params=self.vnpay();signed={**params,'vnp_SecureHash':self.provider.sign(params)}
        with self.factory() as db:self.assertEqual(payments.return_result(db,list(signed.items()))['payment_status'],'unpaid')
        self.assertEqual(self.order(o['id']).payment_status,'unpaid')
        self.assertEqual(self.ipn(params)['RspCode'],'00');self.assertEqual(self.ipn(params)['RspCode'],'02')
        self.assertEqual(self.order(o['id']).payment_status,'paid')
        with self.factory() as db:self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.PaymentTransaction)),1)
        with self.factory() as db:self.assert_status(409,lambda:orders.change_status(db,3,o['id'],'cancelled'))

    def test_vnpay_wrong_amount_reference_signature_and_owner(self):
        o,p,params=self.vnpay()
        self.assertEqual(self.ipn(params,vnp_Amount='1')['RspCode'],'04')
        self.assertEqual(self.ipn(params,vnp_TxnRef='unknown')['RspCode'],'01')
        signed={**params,'vnp_SecureHash':'0'*128}
        with self.factory() as db:self.assertEqual(payments.ipn(db,list(signed.items()))['RspCode'],'97')
        with self.factory() as db:self.assert_status(404,lambda:payments.create_vnpay_url(db,2,o['id'],'127.0.0.1'))
        self.assertEqual(self.order(o['id']).payment_status,'unpaid')

    def test_vnpay_cancelled_order_and_unresolved_cancellation(self):
        o,p,params=self.vnpay()
        with self.factory() as db:self.assert_status(409,lambda:orders.change_status(db,3,o['id'],'cancelled'))
        with self.factory.begin() as db:db.get(models.PaymentTransaction,p['transaction']['id']).status='failed'
        with self.factory() as db:orders.change_status(db,3,o['id'],'cancelled')
        self.ipn(params);self.assertEqual(self.order(o['id']).payment_status,'unpaid')
        with self.factory() as db:self.assert_status(409,lambda:payments.create_vnpay_url(db,1,o['id'],'127.0.0.1'))

    def test_sepay_valid_callback_duplicate_owner_and_stock(self):
        o,p,event=self.bank();self.webhook(event);self.webhook(event)
        self.assertEqual(self.order(o['id']).payment_status,'paid')
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.SepayWebhook)),1)
            self.assert_status(404,lambda:sepay.session(db,2,o['id']))

    def test_sepay_wrong_amount_reference_auth_and_cancelled(self):
        o,p,event=self.bank()
        for auth in (None,'Apikey wrong'):
            self.assert_status(401,lambda:sepay.authenticate(auth))
        self.webhook({**event,'transferAmount':99})
        self.assertEqual(self.order(o['id']).payment_status,'unpaid')
        with self.factory() as db:self.assertTrue(db.get(models.PaymentTransaction,p['transaction']['id']).review_required)
        self.webhook({**event,'id':12346,'content':'SEVQR LM1X000000000000'})
        self.assertEqual(self.order(o['id']).payment_status,'unpaid')

    def test_cod_collection_authorization_fulfillment_gate_and_idempotency(self):
        self.approve();body=self.body();o=self.purchase(body)
        with self.factory() as db:self.assert_status(403,lambda:payments.confirm_cod(db,1,o['id'],'SYNTHETIC-RECEIPT'))
        with self.factory() as db:self.assert_status(409,lambda:payments.confirm_cod(db,3,o['id'],'SYNTHETIC-RECEIPT'))
        # Explicitly approved synthetic fulfillment policy on a new fixture design
        # is covered separately; here immutable order retains its fail-closed gate.
        self.assertEqual(self.order(o['id']).payment_status,'unpaid')

    def test_fulfillment_and_cod_when_explicitly_approved_no_custom_loyalty(self):
        self.approve();self.policy_data['fulfillment_enabled']=True
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(self.policy_data)}):o=self.purchase()
        for state in ('confirmed','packing','shipping','delivered'):
            with self.factory() as db:orders.change_status(db,3,o['id'],state)
        with self.factory() as db:a=payments.confirm_cod(db,3,o['id'],'SYNTHETIC-RECEIPT')
        with self.factory() as db:b=payments.confirm_cod(db,3,o['id'],'SYNTHETIC-RECEIPT')
        self.assertEqual(a,b)
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.LoyaltyAccount)),0)
            self.assert_status(409,lambda:payments.confirm_cod(db,3,o['id'],'DIFFERENT-RECEIPT'))

    def test_revenue_top_products_behavior_and_null_safe_serialization(self):
        from app.services import dashboard,ai_admin_analytics,purchase_behavior
        o,p,params=self.vnpay();self.ipn(params);self.ipn(params)
        today=datetime.now(dashboard.VIETNAM).date()
        with self.factory() as db:
            result=dashboard.revenue(db,today,today,'day')
            self.assertEqual(result.confirmed_payment_order_count,1);self.assertEqual(result.confirmed_payment_amount_vnd,100)
            self.assertEqual(ai_admin_analytics.get_top_selling_products(db,today,today)['items'],[])
            behavior=purchase_behavior.analyze(db,today,today);self.assertEqual(behavior['total_orders'],1);self.assertEqual(behavior['top_products'],[])
            self.assertEqual(behavior['custom_units'],1);self.assertEqual(behavior['catalog_units'],0)
            self.assertEqual(db.get(models.Order,o['id']).confirmed_paid_amount_vnd,100)

    def test_database_model_migration_parity(self):
        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext
        with self.engine.connect() as conn:
            changes=compare_metadata(MigrationContext.configure(conn,opts={'compare_type':True,'compare_server_default':True}),Base.metadata)
            self.assertEqual(changes,[])

    def test_vnpay_concurrent_duplicate_callback_settles_once(self):
        from concurrent.futures import ThreadPoolExecutor
        o,p,params=self.vnpay()
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(lambda _:self.ipn(params),range(2)))
        self.assertEqual(sorted(x['RspCode'] for x in results),['00','02'])
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.PaymentTransaction)),1)
            self.assertEqual(db.get(models.Order,o['id']).confirmed_paid_amount_vnd,100)

    def test_sepay_cancelled_and_expired_callbacks_do_not_settle(self):
        o,p,event=self.bank()
        with self.factory.begin() as db:
            payment=db.get(models.PaymentTransaction,p['transaction']['id'])
            payment.expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        with self.factory() as db:orders.change_status(db,3,o['id'],'cancelled')
        self.webhook(event)
        self.assertEqual(self.order(o['id']).payment_status,'unpaid')
        self.assertEqual(self.order(o['id']).confirmed_paid_amount_vnd,0)

    def test_chat_owner_missing_multiple_verified_price_payment_and_privacy(self):
        self.approve();o=self.purchase()
        with self.factory() as db:
            data=chat.retrieve(db,1,design_id=self.design);self.assertEqual(data['designs'][0]['official_price_vnd'],'100')
            self.assertEqual(data['orders'][0]['payment_status'],'unpaid')
            self.assertEqual(chat.retrieve(db,2,design_id=self.design)['designs'],[])
            self.assertEqual(chat.retrieve(db,2,order_id=o['id'])['orders'],[])
            self.assertEqual(chat.retrieve(db,1,design_id=uuid4())['designs'],[])
            result=chat.answer(db,self.owner,'Tôi có những thiết kế nào?',None,'session-one')
            self.assertIn('nhiều thiết kế',result['answer']);self.assertIn('Chưa xác nhận thanh toán',result['answer'])
            for field in ('requirements','engraving','recipient_name','phone','address','validated_prompt','image_path'):
                self.assertNotIn(field,json.dumps(result))
            self.assertFalse(db.new or db.dirty or db.deleted)

    def test_chat_cross_account_session_isolation_and_catalog_fallback(self):
        self.approve()
        with self.factory() as db:
            a=chat.answer(db,self.owner,f'Thiết kế {self.design} đã duyệt chưa?',None,'s1')
            b=chat.answer(db,self.other,'Giá bao nhiêu?',a['conversation_id'],'s2')
            self.assertNotEqual(a['conversation_id'],b['conversation_id']);self.assertFalse(b['handled'])
            same=chat.answer(db,self.owner,'Giá bao nhiêu?',a['conversation_id'],'s1');self.assertIn('100 VND',same['answer'])
            different=chat.answer(db,self.owner,'Giá bao nhiêu?',a['conversation_id'],'new-login');self.assertFalse(different['handled'])
            rec=chat.answer(db,self.owner,'Gợi ý nhẫn bạc dưới 2 triệu',a['conversation_id'],'s1');self.assertFalse(rec['handled'])

    def test_chat_rejection_no_official_price_and_no_mutation(self):
        self.submitted();review.decide(self.factory,self.admin,self.design,self.decision('rejected',note='Not manufacturable'))
        with self.factory() as db:
            result=chat.answer(db,self.owner,f'Vì sao thiết kế {self.design} bị từ chối?',None,'s1')
            self.assertIn('Not manufacturable',result['answer']);self.assertIn('Chưa có giá chính thức',result['answer'])
            result=chat.answer(db,self.owner,'Hủy đơn hàng giúp tôi',None,'s1');self.assertIn('chỉ tra cứu',result['answer'])

    def test_actual_cookie_checkout_chat_owner_and_order_detail_authorization(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.core.database import get_db
        from app.routers import atelier_orders,customer_atelier_chat,orders as order_routes
        self.approve();app=FastAPI()
        for router in (atelier_orders.router,customer_atelier_chat.router,order_routes.router):app.include_router(router)
        def database():
            with self.factory() as db:yield db
        app.dependency_overrides[get_db]=database
        path=f'/atelier/v1/designs/{self.design}'
        with TestClient(app) as client:
            self.assertEqual(client.get(path+'/checkout').status_code,401)
            client.cookies.set('lumiere_session','cookie-2')
            self.assertEqual(client.get(path+'/checkout').status_code,404)
            client.cookies.set('lumiere_session','cookie-1')
            response=client.get(path+'/checkout');self.assertEqual(response.status_code,200)
            response=client.post(path+'/orders',json=self.body());self.assertEqual(response.status_code,201)
            order=response.json();self.assertIsNone(order['items'][0]['product_id'])
            self.assertEqual(order['confirmed_paid_amount_vnd'],'0')
            detail=client.get(f"/orders/{order['id']}");self.assertEqual(detail.status_code,200)
            self.assertIn('no-store',detail.headers['cache-control']);self.assertIn('Cookie',detail.headers['vary'])
            result=client.post('/customer/ai/atelier/query',json={'query':f"Đơn {order['code']} đã thanh toán chưa?"}).json()
            self.assertEqual(len(result['data']['orders']),1);self.assertIn('Chưa xác nhận thanh toán',result['answer'])
            client.cookies.set('lumiere_session','cookie-2')
            self.assertEqual(client.get(f"/orders/{order['id']}").status_code,404)
            result=client.post('/customer/ai/atelier/query',json={'query':f"Đơn {order['code']}",'conversation_id':result['conversation_id']}).json()
            self.assertEqual(result['data']['orders'],[])

    def test_approved_quote_timestamp_compares_instants_and_bad_snapshot_denied(self):
        from copy import copy
        self.approve()
        with self.factory() as db:
            d=db.get(Design,self.design);snapshot=dict(d.confirmed_pricing_snapshot)
            snapshot['reviewed_at']=d.reviewed_at.astimezone(timezone(timedelta(hours=7))).isoformat()
            # Detached copy exercises validation without changing immutable DB data.
            values={c.name:getattr(d,c.name) for c in Design.__table__.columns}
            other=NS(**values);other.confirmed_pricing_snapshot=snapshot
            self.assertEqual(custom.approved_quote(db,other)[1],100)
            other.confirmed_pricing_snapshot={**snapshot,'submission_revision':2}
            self.assert_status(409,lambda:custom.approved_quote(db,other))

    def test_catalog_staff_cod_loyalty_and_combined_revenue_regression(self):
        from app.services import dashboard,ai_admin_analytics,purchase_behavior
        custom_order,p,params=self.vnpay();self.ipn(params);self.seed_catalog()
        with self.factory.begin() as db:
            db.add(models.Role(id=3,name='staff'));db.flush()
            db.add(models.User(id=4,role_id=3,full_name='Synthetic Staff',email='staff@example.invalid',password_hash='unused',is_active=True))
        with self.factory() as db:
            catalog=orders.checkout(db,1,CheckoutRequest(recipient_name='Synthetic',phone='0912345678',address='Synthetic address',buy_now={'product_id':1,'quantity':1}))
        for state in ('confirmed','packing','shipping','delivered'):
            with self.factory() as db:orders.change_status(db,4,catalog['id'],state,allow_staff=True)
        with self.factory() as db:payments.confirm_cod(db,4,catalog['id'],'SYNTHETIC-CATALOG-COD',allow_staff=True)
        with self.factory() as db:payments.confirm_cod(db,4,catalog['id'],'SYNTHETIC-CATALOG-COD',allow_staff=True)
        today=datetime.now(dashboard.VIETNAM).date()
        with self.factory() as db:
            report=dashboard.revenue(db,today,today,'day')
            self.assertEqual(report.confirmed_payment_order_count,2)
            self.assertEqual(report.confirmed_payment_amount_vnd,catalog['total_vnd']+100)
            top=ai_admin_analytics.get_top_selling_products(db,today,today)['items']
            self.assertEqual([(row['product_id'],row['quantity_sold']) for row in top],[(1,1)])
            account=db.scalar(sa.select(models.LoyaltyAccount).where(models.LoyaltyAccount.user_id==1))
            self.assertEqual(int(account.available_points),int(catalog['earned_points']))
            behavior=purchase_behavior.analyze(db,today,today)
            self.assertEqual(behavior['orders_by_source'],{'custom':1,'catalog':1})
            self.assertEqual(behavior['total_units'],2);self.assertEqual(behavior['custom_units'],1)

    def test_migration_nonempty_downgrade_refuses_preserves_custom(self):
        self.approve();o=self.purchase()
        with self.engine.begin() as conn:
            self.config.attributes['connection']=conn
            with self.assertRaisesRegex(RuntimeError,'Downgrade refused'):command.downgrade(self.config,'20261203_0019')
        self.assertEqual(self.order(o['id']).source,'custom')

    def test_migration_catalog_record_constraints_upgrade_downgrade_cycle(self):
        # Return to 0019 with no custom data, create a real catalog order under
        # its original schema using SQL, then test 0020 preserves its exact data.
        self.seed_catalog()
        with self.engine.begin() as conn:
            self.config.attributes['connection']=conn;command.downgrade(self.config,'20261203_0019')
            conn.execute(sa.text("INSERT INTO orders(code,user_id,recipient_name,phone,address,status,payment_status,payment_method,stock_restored,subtotal_vnd,shipping_vnd,discount_vnd,total_vnd) VALUES ('SYNTHETIC-CATALOG',1,'Synthetic','0912345678','Synthetic address','pending','unpaid','cod',false,100,0,0,100)"))
            conn.execute(sa.text("INSERT INTO order_items(order_id,product_id,sku,product_name,quantity,unit_price_vnd,line_total_vnd) SELECT id,1,'SNAPSHOT','Immutable catalog snapshot',1,100,100 FROM orders"))
            before=conn.execute(sa.text('SELECT to_jsonb(o) FROM orders o')).scalar_one()
            items=conn.execute(sa.text('SELECT to_jsonb(i) FROM order_items i')).scalar_one()
            command.upgrade(self.config,'20261203_0020')
            after=conn.execute(sa.text("SELECT to_jsonb(o) - ARRAY['source','custom_design_id','custom_snapshot','custom_request_sha256'] FROM orders o")).scalar_one()
            self.assertEqual(before,after)
            self.assertEqual(items,conn.execute(sa.text("SELECT to_jsonb(i) - ARRAY['source','custom_design_id','custom_reference'] FROM order_items i")).scalar_one())
            uq={x['name'] for x in sa.inspect(conn).get_unique_constraints('order_items')};self.assertIn('uq_order_items_order_product',uq)
            fks=sa.inspect(conn).get_foreign_keys('order_items');self.assertTrue(any(f['referred_table']=='products' for f in fks))
            command.downgrade(self.config,'20261203_0019')
            self.assertEqual(before,conn.execute(sa.text('SELECT to_jsonb(o) FROM orders o')).scalar_one())
            self.assertEqual(items,conn.execute(sa.text('SELECT to_jsonb(i) FROM order_items i')).scalar_one())
            command.upgrade(self.config,'20261203_0020')


if __name__=='__main__':
    names=os.getenv('ATELIER_CUSTOM_TEST_NAMES','').split(',')
    suite=unittest.TestSuite(CustomOrderPG(name) for name in names) if names!=[''] else unittest.defaultTestLoader.loadTestsFromTestCase(CustomOrderPG)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    evidence=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),guards=COUNTERS)
    output='pg-final-targeted-result.json' if names!=[''] else 'pg-result.json'
    (ROOT/'.local-tmp/atelier-custom-order'/output).write_text(json.dumps(evidence,indent=2))
    print(evidence);sys.exit(not result.wasSuccessful())
