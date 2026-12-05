"""Offline unit/API tests; pricing numbers exist only in these isolated fixtures."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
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
from app.services import atelier_pricing as pricing,atelier_review as review
from app.routers import atelier_review as routes
from app.routers.auth import get_current_user
from app.core.database import get_db
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

NOW=datetime.now(timezone.utc)


def fixture():
    design=NS(id=uuid4(),user_id=1,requirements_sha256='a'*64,proposal_sha256='b'*64,
        selected_generation_id=uuid4(),category_id=1,material_id=1,gemstone_id=None,stone_free=True)
    image=NS(id=design.selected_generation_id,design_id=design.id,user_id=1,kind='image',status='succeeded',
        proposal_sha256=design.proposal_sha256,image_sha256='c'*64,version=2)
    components=[dict(kind=kind,label=kind,quantity='1',unit='item',unit_price_vnd=rate,evidence='SYNTHETIC_TEST_ONLY')
        for kind,rate in [('category','0'),('material','10.50'),('labor','20.49'),('complexity','0'),('surcharge','0')]]
    raw=dict(schema_version=pricing.VERSION,version='SYNTHETIC_TEST_ONLY',approved=True,approved_by='synthetic operator',
        approval_evidence='ISOLATED_FIXTURE_NOT_PRODUCTION',approved_at=(NOW-timedelta(days=1)).isoformat(),
        valid_until=(NOW+timedelta(days=1)).isoformat(),currency='VND',rounding='component_half_up_whole_vnd',
        inputs=[dict(**pricing.binding(design),verified_by='synthetic verifier',basis='Synthetic bill of materials',
            limitations='Fixture only; no real prices',components=components)])
    return design,image,raw


class PricingReviewUnit(unittest.TestCase):
    def test_revoked_pricing_falls_back_to_null_manual_estimate(self):
        import json
        d, image, raw = fixture()
        for revoked in ('true', 'False', '', 'malformed'):
            with patch.dict(os.environ, {'LUMIERE_ATELIER_PRICING_POLICY':json.dumps(raw),
                    'LUMIERE_ATELIER_PRICING_POLICY_REVOKED':revoked}):
                self.assertIsNone(pricing.load_policy(NOW))
                snapshot=pricing.calculate(d,image,pricing.load_policy(NOW),NOW)
                self.assertEqual(snapshot['status'],'pricing_unavailable')
                self.assertIsNone(snapshot['total_vnd'])
        with patch.dict(os.environ, {'LUMIERE_ATELIER_PRICING_POLICY':json.dumps(raw),
                'LUMIERE_ATELIER_PRICING_POLICY_REVOKED':'false'}):
            self.assertIsNotNone(pricing.load_policy(NOW))

    def test_deterministic_decimal_breakdown_and_binding(self):
        d,i,raw=fixture();policy=pricing.Policy.model_validate(raw)
        a=pricing.calculate(d,i,policy,NOW);b=pricing.calculate(d,i,policy,NOW)
        self.assertEqual(a,b);self.assertEqual(a['total_vnd'],'31')
        self.assertEqual([x['amount_vnd'] for x in a['components']],['0','11','20','0','0'])
        d.pricing_snapshot=a;d.estimated_price_vnd=Decimal('31');self.assertTrue(pricing.valid_snapshot(d,i))
        d.pricing_snapshot={**a,'total_vnd':'30'};self.assertFalse(pricing.valid_snapshot(d,i))

    def test_unavailable_missing_policy_inputs_and_stale_binding(self):
        d,i,raw=fixture();self.assertEqual(pricing.calculate(d,i,None,NOW)['status'],'pricing_unavailable')
        policy=pricing.Policy.model_validate(raw);d.material_id=2
        self.assertEqual(pricing.calculate(d,i,policy,NOW)['status'],'requires_manual_quote')
        d.material_id=1;i.status='failed';self.assertEqual(pricing.calculate(d,i,policy,NOW)['status'],'requires_manual_quote')
        with patch.dict(os.environ,{'LUMIERE_ATELIER_PRICING_POLICY':'{}'}):self.assertIsNone(pricing.load_policy())
        raw['valid_until']=(NOW-timedelta(hours=1)).isoformat()
        import json
        with patch.dict(os.environ,{'LUMIERE_ATELIER_PRICING_POLICY':json.dumps(raw)}):self.assertIsNone(pricing.load_policy())

    def test_nonfinite_negative_boolean_float_and_overflow_rejected(self):
        for bad in ('NaN','Infinity','-1',True,1.2,'10000000000000000'):
            with self.subTest(value=bad),self.assertRaises(ValueError):pricing.official_amount(bad)
        for bad in ('0','1.5',None):
            with self.assertRaises(ValueError):pricing.official_amount(bad)
        for bad in ('NaN','Infinity','-1',True,1.2):
            _,_,raw=fixture();raw['inputs'][0]['components'][0]['unit_price_vnd']=bad
            with self.assertRaises(ValidationError):pricing.Policy.model_validate(raw)
        d,i,raw=fixture();raw['inputs'][0]['components'][1].update(quantity='1000000',unit_price_vnd='9999999999999999')
        with self.assertRaises(ValueError):pricing.calculate(d,i,pricing.Policy.model_validate(raw),NOW)

    def test_coverage_approval_and_strict_request_validation(self):
        _,_,raw=fixture();raw['inputs'][0]['components'].pop()
        with self.assertRaises(ValidationError):pricing.Policy.model_validate(raw)
        for approved in (1,'true',False):
            _,_,raw=fixture();raw['approved']=approved
            with self.assertRaises(ValidationError):pricing.Policy.model_validate(raw)
        for payload in ({'price':1},{'official_price_vnd':'1'},{'user_id':2}):
            with self.assertRaises(ValidationError):review.Empty.model_validate(payload)
        for amount in (True,1,1.1,'NaN','Infinity','-1','0','1.5','10000000000000000'):
            with self.assertRaises(ValidationError):review.Review(submission_revision=1,decision='approved',official_price_vnd=amount,note='Manufacturable')
        for payload in (dict(decision='rejected',official_price_vnd='1',note='Reason'),dict(decision='rejected',note=' '),dict(decision='approved',note='Valid')):
            with self.assertRaises(ValidationError):review.Review(submission_revision=1,**payload)

    def test_customer_and_admin_roles_before_database(self):
        for role in ('staff','admin'):
            with self.assertRaises(HTTPException) as caught:review.customer_action(None,NS(is_active=True,role=NS(name=role)),uuid4(),'save')
            self.assertEqual(caught.exception.status_code,403)
        for role in ('staff','customer'):
            with self.assertRaises(HTTPException) as caught:review.decide(None,NS(is_active=True,role=NS(name=role)),uuid4(),{})
            self.assertEqual(caught.exception.status_code,403)

    def test_routes_private_auth_tampering_and_safe_database_errors(self):
        app=FastAPI();app.include_router(routes.router);client=TestClient(app)
        ident=uuid4();path=f'/atelier/v1/designs/{ident}/estimate'
        self.assertEqual(client.post(path,json={}).status_code,401)
        actor=NS(id=1,is_active=True,role=NS(name='customer'))
        app.dependency_overrides[get_current_user]=lambda:actor;app.dependency_overrides[get_db]=lambda:None
        for role in ('staff','admin'):
            actor.role.name=role
            with patch.object(review,'customer_action') as action:
                response=client.post(path,json={});self.assertEqual(response.status_code,403);action.assert_not_called()
                self.assertIn('private',response.headers['cache-control']);self.assertIn('Cookie',response.headers['vary'])
        actor.role.name='customer'
        self.assertEqual(client.post(path,json={'price':10}).status_code,422)
        for role in ('customer','staff'):
            actor.role.name=role
            for suffix in ('',f'/{ident}',f'/{ident}/images/{uuid4()}'):
                response=client.get('/admin/atelier/designs'+suffix);self.assertEqual(response.status_code,403)
        actor.role.name='admin'
        from sqlalchemy.exc import OperationalError
        with patch.object(review,'queue',side_effect=OperationalError('PRIVATE_SQL',{},Exception('PRIVATE_SECRET'))):
            response=client.get('/admin/atelier/designs');self.assertEqual(response.status_code,503);self.assertNotIn('PRIVATE',response.text)
        for query in ('status=draft','page_size=51','start=2026-12-01','start=2026-12-03T00:00:00Z&end=2026-12-01T00:00:00Z'):
            response=client.get('/admin/atelier/designs?'+query);self.assertEqual(response.status_code,422)
            self.assertIn('no-store',response.headers['cache-control'])


if __name__=='__main__':unittest.main(verbosity=2)
