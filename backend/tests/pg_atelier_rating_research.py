"""Only new feedback/research cases, using the existing per-connection test DB guards."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT)]
from pg_atelier_admission import AdmissionTests, COUNTERS, Run, Design, Usage
from pg_atelier_foundation import FoundationTests
from app.services import atelier_feedback as feedback, atelier_research as research
from fastapi import HTTPException
import sqlalchemy as sa


class RatingResearchPG(unittest.TestCase):
    cleanup=AdmissionTests.cleanup
    def setUp(self):
        AdmissionTests.setUp(self)
        self.owner=NS(id=1,is_active=True,role=NS(name='customer'))
        self.admin=NS(id=3,is_active=True,role=NS(name='admin'))
        with self.engine.begin() as conn:
            fixture=FoundationTests();fixture.conn=conn
            fixture.designs=Design.__table__;fixture.runs=Run.__table__;fixture.usage=Usage.__table__
            self.design,self.parent,self.image=fixture.ready_image()
            self.second=fixture.image(self.design,self.image,version=3,operation='image_regenerate')
            self.failed=fixture.image(self.design,self.second,version=4,operation='image_regenerate',status='failed',
                processing_stage='failed',image_path=None,image_mime=None,image_bytes=None,width=None,height=None,
                image_sha256=None,image_phash=None,phash_version=None)
            self.unknown=fixture.image(self.design,self.second,version=5,operation='image_regenerate',status='unknown',
                processing_stage='unknown',image_path=None,image_mime=None,image_bytes=None,width=None,height=None,
                image_sha256=None,image_phash=None,phash_version=None)
            conn.execute(Usage.__table__.insert().values(**fixture.usage_values(self.design,self.parent,
                input_tokens=20,output_tokens=10,total_tokens=30,
                usage_basis={'input_tokens':'provider_reported','output_tokens':'provider_reported',
                    'total_tokens':'provider_reported','reasoning_tokens':'unknown','neurons':'unknown'})))
            for ident,basis in ((self.image,'estimated'),(self.second,'provider_reported')):
                conn.execute(Usage.__table__.insert().values(**fixture.usage_values(self.design,ident,
                    provider='cloudflare',model='synthetic-flux',neurons=Decimal('57.6'),
                    usage_basis={'input_tokens':'unknown','output_tokens':'unknown','total_tokens':'unknown',
                        'reasoning_tokens':'unknown','neurons':basis},
                    estimated_cost=Decimal('0.001'),actual_cost=Decimal('0.002') if basis=='provider_reported' else None,
                    cost_basis=basis,cost_currency='USD',pricing_snapshot={'synthetic_evidence':True},
                    usage_details={'original_image':{'width':1024,'height':1024,'bytes':2048,'format':'PNG'},
                        'storage_pipeline':'synthetic-webp', 'billed_usage_authoritative':basis=='provider_reported'})))

    def test_concurrent_same_payload_then_conflict(self):
        barrier=Barrier(2)
        def call(_):
            barrier.wait(timeout=5)
            return feedback.submit(self.factory,self.owner,self.image,{'rating':5,'comment':'Đẹp'})
        with ThreadPoolExecutor(max_workers=2) as pool:values=list(pool.map(call,range(2)))
        self.assertEqual(values[0],values[1])
        with self.assertRaises(HTTPException) as caught:
            feedback.submit(self.factory,self.owner,self.image,{'rating':4,'comment':'Đẹp'})
        self.assertEqual(caught.exception.status_code,409)
        with self.factory() as db:
            row=db.get(Run,self.image);self.assertEqual((row.rating,row.feedback_comment),(5,'Đẹp'))

    def test_concurrent_different_payload_one_winner(self):
        barrier=Barrier(2)
        def call(i):
            barrier.wait(timeout=5)
            try:return feedback.submit(self.factory,self.owner,self.image,{'rating':i+1})
            except HTTPException as error:return error.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:values=list(pool.map(call,range(2)))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1);self.assertIn(409,values)

    def test_owner_and_success_image_only(self):
        other=NS(id=2,is_active=True,role=NS(name='customer'))
        for ident,user,status in ((self.image,other,404),(uuid4(),self.owner,404),
            (self.parent,self.owner,409),(self.failed,self.owner,409),(self.unknown,self.owner,409)):
            with self.assertRaises(HTTPException) as caught:feedback.submit(self.factory,user,ident,{'rating':1})
            self.assertEqual(caught.exception.status_code,status)

    def test_research_lineage_and_filters_and_nulls(self):
        feedback.submit(self.factory,self.owner,self.image,{'rating':4,'comment':'Private feedback'})
        with self.factory() as db:
            rows,comments,resources=research.snapshot(db,self.admin,research.Filters())
            rows.sort(key=lambda r:r['image_version'])
            self.assertEqual(len(rows),4);self.assertEqual(len({r['run_id'] for r in rows}),4)
            self.assertEqual(rows[1]['parent_run_id'],rows[0]['run_id'])
            self.assertEqual(len({r['design_id'] for r in rows}),1)
            tokens=[r for r in resources if r['metric']=='total_tokens' and r['scope']=='content_ancestor']
            self.assertEqual(tokens[0]['sum'],30);self.assertEqual(tokens[0]['samples'],1)
            self.assertEqual(tokens[0]['scope'],'content_ancestor')
            self.assertIsNone(rows[0]['total_tokens']);self.assertEqual(rows[0]['usage_scope'],'image_run_only')
            self.assertEqual(rows[0]['estimated_neurons'],Decimal('57.6'))
            self.assertIsNone(rows[0]['actual_neurons']);self.assertIsNone(rows[0]['actual_cost'])
            self.assertIsNone(rows[1]['estimated_neurons']);self.assertEqual(str(rows[1]['actual_neurons']),'57.60000000')
            self.assertEqual(rows[0]['original_width'],1024)
            self.assertEqual(rows[0]['stored_width'],64)
            self.assertEqual(len([r for r in resources if r['metric']=='neurons' and r['scope']=='image']),2)
            stats=research.statistics(rows,comments,resources)
            self.assertEqual(stats['rated'],1);self.assertEqual(stats['average_rating'],4)
            self.assertEqual(stats['statuses']['succeeded'],2)
            self.assertNotIn(b'Private feedback',research.export_csv(rows))
            self.assertEqual(comments[0]['comment'],'Private feedback')
            filtered=research.snapshot(db,self.admin,research.Filters(status='failed'))[0]
            self.assertEqual(len(filtered),1)
            self.assertEqual(research.snapshot(db,self.admin,research.Filters(model='absent'))[0],[])
            self.assertEqual(research.snapshot(db,self.admin,research.Filters(category=2))[0],[])

    def test_bound_rejection_not_truncated_statistics(self):
        from unittest.mock import patch
        with self.factory() as db,patch.object(research,'LIMIT',2),self.assertRaises(HTTPException) as caught:
            research.snapshot(db,self.admin,research.Filters())
        self.assertEqual(caught.exception.status_code,422)


if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(RatingResearchPG)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    print({'rating_research_pg':COUNTERS})
    sys.exit(not result.wasSuccessful())
