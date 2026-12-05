"""Offline request/policy/auth tests; no PostgreSQL, provider or LLM access."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused',POSTGRES_PASSWORD='unused')
from app.services import atelier_orders as custom
from app.routers import atelier_orders as routes,customer_atelier_chat as chat_routes
from app.routers.auth import get_current_user
from app.core.database import get_db
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError


def body():
    return dict(recipient_name='Test Customer',phone='0912345678',address='Test address',payment_method='cod',
        expected_submission_revision=1,official_quote_sha256='a'*64,expected_total_vnd='100',policy_sha256='b'*64)


class CustomOrderUnit(unittest.TestCase):
    def test_frozen_policy_expiry_revocation_and_method_gate(self):
        now = datetime.now(timezone.utc)
        frozen = dict(version='ISOLATED', approved=True, approved_by='Synthetic operator',
            evidence='SYNTHETIC_ONLY', valid_until=(now+timedelta(minutes=1)).isoformat(),
            payment_methods=['cod'], shipping_vnd='0', tax_mode='no_additional_tax_verified',
            fulfillment_enabled=True, fulfillment_evidence='ISOLATED_NO_REAL_CAPACITY')
        order = NS(payment_status='unpaid', payment_method='cod', custom_snapshot={'policy':frozen})
        env = {'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'true', 'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'false'}
        with patch.dict(os.environ, env):
            custom.transition(order, 'confirmed')
            for flag, value in (('LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED','true'),
                                ('LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED','False'),
                                ('LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED','false')):
                with patch.dict(os.environ, {flag:value}):
                    with self.assertRaises(HTTPException):custom.transition(order, 'confirmed')
                    with self.assertRaises(HTTPException):custom.policy()
                    custom.transition(order, 'cancelled')
            with patch.object(custom, 'datetime', wraps=datetime) as clock:
                clock.now.return_value = now+timedelta(minutes=2)
                with self.assertRaises(HTTPException):custom.transition(order, 'confirmed')
                custom.transition(order, 'cancelled')
            order.payment_method='sepay'
            with self.assertRaises(HTTPException):custom.active_order_policy(order)

    def test_strict_purchase_rejects_client_price_owner_approval_and_catalog_scope(self):
        self.assertEqual(custom.Purchase.model_validate(body()).recipient_name,'Test Customer')
        for fields in ({'price':1},{'user_id':2},{'official_quote':{}},{'approval_status':'approved'},
                {'coupon_code':'TEST'},{'redeemed_points':1},{'buy_now':{'product_id':1,'quantity':1}},
                {'cart_item_ids':[1]},{'expected_submission_revision':True}):
            with self.subTest(fields=fields),self.assertRaises(ValidationError):custom.Purchase.model_validate({**body(),**fields})

    def test_checkout_shipping_validation_reused(self):
        for values in ({'recipient_name':' '},{'phone':'000'},{'address':'x'},{'recipient_name':'a\x00b'},
                {'phone':123},{'payment_method':'cash'},{'official_quote_sha256':'invalid'}):
            with self.subTest(values=values),self.assertRaises(ValidationError):custom.Purchase.model_validate({**body(),**values})
        result=custom.Purchase.model_validate({**body(),'recipient_name':'  Test   Customer '})
        self.assertEqual(result.recipient_name,'Test Customer')

    def test_policy_disabled_absent_invalid_and_expired(self):
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'false'}):
            with self.assertRaises(HTTPException) as error:custom.policy()
            self.assertEqual(error.exception.status_code,503)
        for raw in ('{}','null','[]','bad'):
            with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'true','LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':raw}):
                with self.assertRaises(HTTPException):custom.policy()

    def test_policy_approval_expiry_methods_and_shipping_are_validated(self):
        fixture=dict(version='SYNTHETIC',approved=True,approved_by='Synthetic operator',evidence='Test only',
            valid_until=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),payment_methods=['sepay'],
            shipping_vnd='0',tax_mode='no_additional_tax_verified',fulfillment_enabled=False,fulfillment_evidence='Held in fixture')
        values=[{'approved':1},{'approved':False},{'payment_methods':[]},{'payment_methods':['cod','cod']},
            {'shipping_vnd':'-1'},{'shipping_vnd':0},{'fulfillment_enabled':'true'},{'evidence':' '},
            {'valid_until':(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()}]
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'true'}):
            for changes in values:
                with self.subTest(changes=changes),patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps({**fixture,**changes})}):
                    with self.assertRaises(HTTPException):custom.policy()
            with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(fixture)}):
                self.assertEqual(custom.policy().payment_methods,['sepay'])

    def test_custom_paid_cancel_and_manufacturing_fail_closed(self):
        for payment,state in (('paid','cancelled'),('unpaid','confirmed')):
            with self.assertRaises(HTTPException):custom.transition(NS(payment_status=payment,payment_method='cod',custom_snapshot={}),state)
        custom.transition(NS(payment_status='unpaid',payment_method='cod',custom_snapshot={}), 'cancelled')

    def client(self):
        app=FastAPI();app.include_router(routes.router);app.include_router(chat_routes.router)
        self.actor=NS(id=1,is_active=True,role=NS(name='customer'))
        app.dependency_overrides[get_db]=lambda:None
        return app,TestClient(app)

    def test_checkout_and_chat_routes_auth_roles_private_cache(self):
        app,client=self.client();path=f'/atelier/v1/designs/{uuid4()}/checkout'
        self.assertEqual(client.get(path).status_code,401)
        self.assertEqual(client.post('/customer/ai/atelier/query',json={'query':'Thiết kế của tôi'}).status_code,401)
        app.dependency_overrides[get_current_user]=lambda:self.actor
        for role in ('staff','admin'):
            self.actor.role.name=role
            for response in (client.get(path),client.post('/customer/ai/atelier/query',json={'query':'Thiết kế'})):
                self.assertEqual(response.status_code,403);self.assertIn('no-store',response.headers['cache-control'])

    def test_route_price_tampering_and_chat_owner_mutation_tools_rejected(self):
        app,client=self.client();app.dependency_overrides[get_current_user]=lambda:self.actor
        with patch.object(custom,'checkout') as action:
            response=client.post(f'/atelier/v1/designs/{uuid4()}/orders',json={**body(),'price':1})
            self.assertEqual(response.status_code,422);action.assert_not_called()
        for fields in ({'user_id':2},{'order_owner':2},{'tool':'approve'},{'sql':'select * from orders'}):
            self.assertEqual(client.post('/customer/ai/atelier/query',json={'query':'Thiết kế',**fields}).status_code,422)

    def test_safe_database_failure_does_not_expose_sql(self):
        from sqlalchemy.exc import OperationalError
        app,client=self.client();app.dependency_overrides[get_current_user]=lambda:self.actor
        with patch.object(custom,'checkout',side_effect=OperationalError('PRIVATE_SQL',{},Exception('SECRET'))):
            response=client.get(f'/atelier/v1/designs/{uuid4()}/checkout')
            self.assertEqual(response.status_code,503);self.assertNotIn('PRIVATE_SQL',response.text)
            self.assertIn('private',response.headers['cache-control'])

    def test_chat_uses_authenticated_scope_and_only_read_service(self):
        app,client=self.client();app.dependency_overrides[get_current_user]=lambda:self.actor
        with patch.object(chat_routes.service,'answer',return_value={'handled':True,'answer':'Verified'}) as tool:
            response=client.post('/customer/ai/atelier/query',json={'query':'Thiết kế của tôi','conversation_id':'untrusted'})
            self.assertEqual(response.status_code,200)
            self.assertIs(tool.call_args.args[1],self.actor);self.assertEqual(tool.call_args.args[3],'untrusted')
        paths=app.openapi()['paths']
        self.assertEqual(set(paths['/customer/ai/atelier/query']),{'post'})


if __name__=='__main__':
    import sqlalchemy as sa
    with patch.object(sa.engine.Engine,'connect',side_effect=AssertionError('Offline unit tests forbid DB access')):
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CustomOrderUnit))
    (ROOT/'.local-tmp/atelier-custom-order/unit-result.json').write_text(json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors))))
    sys.exit(not result.wasSuccessful())
