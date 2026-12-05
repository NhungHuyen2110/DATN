"""Targeted offline API/validation/CSV tests. No DB connection or provider I/O."""
import csv
import io
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'backend'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false', POSTGRES_DB='unused_synthetic', POSTGRES_PASSWORD='unused')
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.services import atelier_feedback as feedback, atelier_research as research
from app.routers import atelier_persistence as customer_routes, atelier_research as admin_routes
from app.routers.auth import get_current_user
from app.core.database import get_db


class RatingResearchTests(unittest.TestCase):
    def test_strict_boundaries_and_comments(self):
        for rating in (1,5):
            self.assertEqual(feedback.Feedback(rating=rating,comment='ệ'*2000).rating,rating)
        for payload in ({'rating':0},{'rating':6},{'rating':True},{'rating':'5'},{'rating':2.5},
                        {'rating':1,'comment':'a'*2001},{'rating':1,'comment':3},
                        {'rating':1,'comment':'a\x00b'},{'rating':1,'user_id':4}):
            with self.subTest(payload=str(payload)[:80]),self.assertRaises(ValidationError):
                feedback.Feedback.model_validate(payload)

    def test_roles_reject_before_database(self):
        for role in ('staff','admin'):
            with self.assertRaises(HTTPException) as caught:
                feedback.submit(None,NS(is_active=True,role=NS(name=role)),uuid4(),{'rating':5})
            self.assertEqual(caught.exception.status_code,403)
        for role in ('staff','customer'):
            with self.assertRaises(HTTPException):
                research.snapshot(None,NS(is_active=True,role=NS(name=role)),research.Filters())

    def test_usage_basis_null_zero_and_deduplication(self):
        usage=NS(id='one',provider='groq',model='synthetic',usage_basis={'input_tokens':'provider_reported',
            'output_tokens':'unknown','total_tokens':'unknown','reasoning_tokens':'unknown','neurons':'estimated'},
            input_tokens=0,output_tokens=None,total_tokens=None,reasoning_tokens=None,neurons=57.6,
            estimated_cost=0.1,actual_cost=None,cost_currency='USD')
        groups=research.aggregate_usage([('content_ancestor',usage),('content_ancestor',usage)])
        metrics={r['metric']:r for r in groups}
        self.assertEqual(metrics['input_tokens']['sum'],0)
        self.assertEqual(metrics['input_tokens']['samples'],1)
        self.assertIsNone(metrics['actual_cost']['sum'])
        self.assertEqual(metrics['actual_cost']['missing'],1)
        self.assertEqual(metrics['neurons']['basis'],'estimated')

    def test_csv_allowlist_formula_unicode_and_empty(self):
        raw=research.export_csv([dict(run_id='anon',category='  =cmd("x")',model='@SUM(A1)',
            status='Tiếng Việt',comment='PRIVATE COMMENT',email='private@example.invalid',
            prompt='PRIVATE PROMPT',user_id=12,image_path='/private/path')])
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        rows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        self.assertTrue(rows[0]['category'].startswith("'"));self.assertTrue(rows[0]['model'].startswith("'"))
        self.assertEqual(rows[0]['status'],'Tiếng Việt')
        for private in (b'PRIVATE',b'example.invalid',b'/private/path',b'user_id'):
            self.assertNotIn(private,raw)
        self.assertEqual(len(list(csv.reader(io.StringIO(research.export_csv([]).decode('utf-8-sig'))))),1)
        stats=research.statistics([],[],[])
        self.assertTrue(stats['empty']);self.assertIsNone(stats['average_rating']);self.assertIsNone(stats['average_latency_ms'])
        self.assertEqual(stats['resources'],[])

    def test_filter_validation(self):
        for values in ({'start':'2026-12-01'},{'status':'nonsense'},{'category':0},
            {'start':'2026-12-03T00:00:00Z','end':'2026-12-01T00:00:00Z'}):
            with self.assertRaises(ValidationError):research.Filters.model_validate(values)

    def test_statistics_samples_similarity_and_real_zero_latency(self):
        base=dict(operation='image_regenerate',status='succeeded',category='Nhẫn',exact_duplicate=False,
            near_duplicate=True,similarity_percent=92,similarity_algorithm='phash',similarity_version='v1',similarity_threshold=90)
        rows=[dict(base,rating=1,latency_ms=0),dict(base,rating=5,latency_ms=100),dict(base,rating=None,latency_ms=None)]
        result=research.statistics(rows,[],[])
        self.assertEqual((result['average_rating'],result['rated']),(3,2))
        self.assertEqual((result['average_latency_ms'],result['latency_samples']),(50,2))
        self.assertEqual(result['rating_distribution'],{'1':1,'2':0,'3':0,'4':0,'5':1})
        self.assertEqual(result['similarity_groups'][0]['average_similarity_percent'],92)
        self.assertEqual(result['similarity_groups'][0]['samples'],3)

    def test_api_authorization_private_validation_and_export(self):
        app=FastAPI();app.include_router(customer_routes.router);app.include_router(admin_routes.router)
        actor=NS(id=1,is_active=True,role=NS(name='customer'))
        app.dependency_overrides[get_current_user]=lambda:actor
        app.dependency_overrides[get_db]=lambda:None
        client=TestClient(app)
        path=f'/atelier/v1/runs/{uuid4()}/feedback'
        for role in ('customer','staff','admin'):
            actor.role.name=role
            with patch.object(customer_routes,'submit_feedback',return_value={'rating':5}) as submit:
                response=client.post(path,json={'rating':5})
                # Route customer dependency forbids staff/admin before service dispatch.
                self.assertEqual(response.status_code,200 if role=='customer' else 403)
                self.assertIn('no-store',response.headers['cache-control'])
                if role!='customer':submit.assert_not_called()
        actor.role.name='customer'
        response=client.post(path,json={'rating':True})
        self.assertEqual(response.status_code,422);self.assertIn('private',response.headers['cache-control'])
        from sqlalchemy.exc import OperationalError
        with patch.object(customer_routes,'submit_feedback',side_effect=OperationalError('PRIVATE_SQL',{},Exception('PRIVATE_DB'))):
            response=client.post(path,json={'rating':5})
            self.assertEqual(response.status_code,503);self.assertIn('no-store',response.headers['cache-control'])
            self.assertNotIn('PRIVATE',response.text)
        for role in ('customer','staff'):
            actor.role.name=role
            for url in ('/admin/atelier/research','/admin/atelier/research/export.csv'):
                response=client.get(url);self.assertEqual(response.status_code,403)
                self.assertIn('no-store',response.headers['cache-control'])
        actor.role.name='admin'
        with patch.object(research,'snapshot',return_value=([],[],[])):
            response=client.get('/admin/atelier/research/export.csv')
            self.assertEqual(response.status_code,200);self.assertIn('no-store',response.headers['cache-control'])
            self.assertIn('attachment',response.headers['content-disposition'])
        response=client.get('/admin/atelier/research?status=evil')
        self.assertEqual(response.status_code,422);self.assertIn('no-store',response.headers['cache-control'])
        for query in ('start=2026-12-01','start=2026-12-03T00:00:00Z&end=2026-12-01T00:00:00Z'):
            response=client.get('/admin/atelier/research?'+query)
            self.assertEqual(response.status_code,422);self.assertIn('private',response.headers['cache-control'])


if __name__=='__main__':unittest.main(verbosity=2)
