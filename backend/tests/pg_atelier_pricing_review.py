"""Committed targeted schema0019 tests, guarded existing isolated test DB only."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from uuid import uuid4
from decimal import Decimal
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT)]
from pg_atelier_admission import AdmissionTests,COUNTERS,Design,Run,models
from pg_atelier_foundation import FoundationTests
from test_atelier_pricing_review import fixture as pricing_fixture
from app.services import atelier_review as review,atelier_pricing as pricing,atelier_images as images,atelier_persistence as persistence
from fastapi import HTTPException
import sqlalchemy as sa

_real_pricing_load_policy=pricing.load_policy


class PricingReviewPG(unittest.TestCase):
    cleanup=AdmissionTests.cleanup
    race=AdmissionTests.race
    requirements=AdmissionTests.requirements
    reserve=AdmissionTests.reserve

    def setUp(self):
        AdmissionTests.setUp(self)
        # Existing fixture enables only test-local admission. Never dispatch.
        self.owner=NS(id=1,is_active=True,role=NS(name='customer'))
        self.other=NS(id=2,is_active=True,role=NS(name='customer'))
        self.admin=NS(id=3,is_active=True,role=NS(name='admin'))
        with self.engine.begin() as conn:
            f=FoundationTests();f.conn=conn;f.designs=Design.__table__;f.runs=Run.__table__;f.usage=models.AtelierAIUsage.__table__
            self.design=f.design(material_id=1);f.validate(self.design);self.parent=f.create_run(self.design)
            self.image=f.image(self.design,self.parent);self.second=f.image(self.design,self.image,version=3,operation='image_regenerate')
            conn.execute(Design.__table__.update().where(Design.id==self.design).values(selected_generation_id=self.image))
            self.empty=f.design()
        with self.factory() as db:
            d=db.get(Design,self.design);_,_,raw=pricing_fixture();raw['inputs'][0].update(pricing.binding(d))
            self.quote_policy=pricing.Policy.model_validate(raw)
        p=patch.object(pricing,'load_policy',return_value=self.quote_policy);p.start();self.addCleanup(p.stop)

    def action(self,action,body=None,actor=None,design=None):
        return review.customer_action(self.factory,actor or self.owner,design or self.design,action,body)

    def estimate(self):
        return self.action('estimate')

    def submission(self,revision=0):
        with self.factory() as db:d=db.get(Design,self.design);sha=(d.pricing_snapshot or {}).get('sha256','a'*64)
        return dict(expected_submission_revision=revision,selected_generation_id=self.image,pricing_sha256=sha)

    def submitted(self):
        self.estimate();return self.action('submit',self.submission())

    def decision(self,decision='approved',revision=1,note='Manufacturing feasible',price='100'):
        return dict(submission_revision=revision,decision=decision,note=note,**({'official_price_vnd':price} if decision=='approved' else {}))

    def assert_status(self,code,fn):
        with self.assertRaises(HTTPException) as caught:fn()
        self.assertEqual(caught.exception.status_code,code)

    def test_prompt07_revoked_real_loader_null_snapshot_stays_immutable_after_reenable(self):
        with patch.object(pricing,'load_policy',_real_pricing_load_policy), \
                patch.dict(os.environ,{'LUMIERE_ATELIER_PRICING_POLICY':self.quote_policy.model_dump_json(),
                    'LUMIERE_ATELIER_PRICING_POLICY_REVOKED':'true'}):
            snapshot=self.estimate()
        self.assertEqual(snapshot['status'],'pricing_unavailable');self.assertIsNone(snapshot['total_vnd'])
        with patch.object(pricing,'load_policy',_real_pricing_load_policy), \
                patch.dict(os.environ,{'LUMIERE_ATELIER_PRICING_POLICY':self.quote_policy.model_dump_json(),
                    'LUMIERE_ATELIER_PRICING_POLICY_REVOKED':'false'}):
            self.assertEqual(self.estimate(),snapshot)
        with self.factory() as db:
            design=db.get(Design,self.design)
            self.assertIsNone(design.estimated_price_vnd);self.assertIsNone(design.confirmed_price_vnd)
            self.assertEqual(design.pricing_snapshot,snapshot)

    def test_duplicate_save_estimate_submit_no_official_price_required(self):
        self.assertEqual(self.action('save'),self.action('save'))
        quote=self.estimate();self.assertEqual(quote,self.estimate());self.assertEqual(quote['total_vnd'],'31')
        payload=self.submission();a=self.action('submit',payload);b=self.action('submit',payload)
        self.assertEqual(a,b);self.assertEqual(a['submission_revision'],1)
        with self.factory() as db:
            d=db.get(Design,self.design);self.assertIsNone(d.confirmed_price_vnd);self.assertEqual(d.submission_history,[])
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(Design)),2)
            detail=persistence.detail(db,1,self.design);self.assertEqual(detail['design']['submission_snapshot']['pricing'],quote)
            self.assertEqual(len(persistence.history(db,1)['designs']),2)

    def test_owner_isolation_roles_and_fresh_database_account(self):
        for action in ('save','estimate','submit'):
            self.assert_status(404,lambda:self.action(action,self.submission(),self.other))
        with self.factory() as db:
            self.assert_status(404,lambda:persistence.detail(db,2,self.design))
        for role in ('staff','admin'):
            actor=NS(id=1,is_active=True,role=NS(name=role))
            self.assert_status(403,lambda:self.action('save',actor=actor))
        with self.factory.begin() as db:db.get(models.User,1).is_active=False
        self.assert_status(403,lambda:self.action('save'))

    def test_incomplete_foreign_image_and_stale_submission(self):
        self.assert_status(409,lambda:self.action('save',design=self.empty))
        self.assert_status(409,lambda:self.action('estimate',design=self.empty))
        self.assert_status(409,lambda:self.action('submit',self.submission()))
        self.estimate();payload=self.submission();payload['selected_generation_id']=self.second
        self.assert_status(409,lambda:self.action('submit',payload))
        payload=self.submission();payload['expected_submission_revision']=3
        self.assert_status(409,lambda:self.action('submit',payload))
        self.assert_status(404,lambda:images.select_image(self.factory,self.owner,self.design,uuid4()))

    def test_missing_policy_manual_quote_snapshot_never_persists_fake_price(self):
        with patch.object(pricing,'load_policy',return_value=None):
            self.assertEqual(self.estimate()['status'],'pricing_unavailable')
        with self.factory() as db:
            d=db.get(Design,self.design);self.assertIsNone(d.estimated_price_vnd);self.assertIsNone(d.pricing_snapshot['total_vnd'])
        result=self.action('submit',self.submission());self.assertEqual(result['status'],'submitted')
        review.decide(self.factory,self.admin,self.design,self.decision())
        with self.factory() as db:
            d=db.get(Design,self.design);self.assertIsNone(d.estimated_price_vnd);self.assertEqual(d.confirmed_price_vnd,Decimal('100'))

    def test_frozen_selection_estimate_and_actual_db_guards(self):
        quote=self.estimate()
        self.assert_status(409,lambda:images.select_image(self.factory,self.owner,self.design,self.second))
        with patch.object(pricing,'load_policy',return_value=None):self.assertEqual(self.estimate(),quote)
        self.action('submit',self.submission())
        self.assert_status(409,lambda:images.select_image(self.factory,self.owner,self.design,self.image))
        for changes in (dict(pricing_snapshot={'tampered':True}),dict(selected_generation_id=self.second),dict(submission_history=[{}])):
            with self.assertRaises(sa.exc.IntegrityError),self.factory.begin() as db:
                db.execute(sa.update(Design).where(Design.id==self.design).values(**changes))

    def test_rejected_resubmit_preserves_history_and_stale_review_conflicts(self):
        self.submitted();body=self.decision('rejected',note='Need manufacturing verification')
        review.decide(self.factory,self.admin,self.design,body)
        # A late repeat of the ORIGINAL submit must not resubmit a rejected design.
        self.assertEqual(self.action('submit',self.submission())['status'],'rejected')
        result=self.action('submit',self.submission(1));self.assertEqual(result['submission_revision'],2)
        self.assertEqual(self.action('submit',self.submission(1)),result)
        with self.factory() as db:
            d=db.get(Design,self.design);self.assertEqual(len(d.submission_history),1)
            self.assertEqual(d.submission_history[0]['review_note'],body['note']);self.assertIsNone(d.reviewed_by)
            self.assertIsNone(d.confirmed_price_vnd);self.assertEqual(d.submission_history[0]['submission_snapshot']['revision'],1)
        self.assert_status(409,lambda:review.decide(self.factory,self.admin,self.design,body))
        review.decide(self.factory,self.admin,self.design,self.decision(revision=2))

    def test_concurrent_duplicate_submit_and_conflicting_reviews(self):
        self.estimate();payload=self.submission()
        results=self.race(lambda _:self.action('submit',payload));self.assertEqual(results[0],results[1])
        values=self.race(lambda i:review.decide(self.factory,self.admin,self.design,self.decision('approved' if i==0 else 'rejected')))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual([v.status_code for v in values if isinstance(v,HTTPException)],[409])

    def test_same_approval_replay_immutable_price_and_customer_self_review_denial(self):
        self.submitted();body=self.decision()
        values=self.race(lambda _:review.decide(self.factory,self.admin,self.design,body));self.assertEqual(values[0],values[1])
        self.assert_status(409,lambda:review.decide(self.factory,self.admin,self.design,self.decision(price='101')))
        self.assert_status(403,lambda:review.decide(self.factory,self.owner,self.design,body))
        with self.assertRaises(sa.exc.IntegrityError),self.factory.begin() as db:
            db.execute(sa.update(Design).where(Design.id==self.design).values(confirmed_price_vnd=Decimal('101')))
        with self.factory() as db:
            d=db.get(Design,self.design);self.assertEqual(d.confirmed_price_vnd,Decimal('100'))
            self.assertEqual(d.reviewed_by,3);self.assertEqual(d.confirmed_pricing_snapshot['currency'],'VND')

    def test_selection_submit_race_and_active_generation_conflict(self):
        self.estimate();payload=self.submission()
        values=self.race(lambda i:self.action('submit',payload) if i==0 else images.select_image(self.factory,self.owner,self.design,self.second))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual([v.status_code for v in values if isinstance(v,HTTPException)],[409])
        with self.factory.begin() as db:
            # Active operation fixture, committed on a separate real connection.
            db.add(Run(id=uuid4(),design_id=self.empty,user_id=1,kind='content',operation='content_generate',version=1,
                idempotency_key=uuid4().hex,request_sha256='a'*64,status='queued',processing_stage='queued'))
        self.assert_status(409,lambda:review.decide(self.factory,self.admin,self.design,self.decision()))

    def test_admin_bounded_filters_and_review_scoped_image_authorization(self):
        with self.factory() as db:self.assert_status(404,lambda:review.deliver(db,self.admin,self.design,self.image))
        self.submitted()
        with self.factory() as db,patch.object(images,'read_asset',return_value=(b'SYNTHETIC','image/webp')) as read:
            self.assertEqual(review.deliver(db,self.admin,self.design,self.image)[0],b'SYNTHETIC')
            self.assert_status(404,lambda:review.deliver(db,self.admin,self.design,self.second))
            self.assert_status(403,lambda:review.deliver(db,self.owner,self.design,self.image));self.assertEqual(read.call_count,1)
            detail=review.detail(db,self.admin,self.design);self.assertEqual(len(detail['review_images']),1)
            self.assertNotIn('image_path',str(detail));self.assertEqual(detail['runs'],[])
            self.assertEqual(len(review.queue(db,self.admin,review.Filters(status='submitted',page_size=1))['designs']),1)
            self.assertEqual(review.queue(db,self.admin,review.Filters(category=2))['designs'],[])
            self.assertEqual(review.queue(db,self.admin,review.Filters(start=datetime.now(timezone.utc)))['designs'],[])

    def test_actual_regeneration_reservation_races_submit_without_dispatch(self):
        from pg_atelier_flux_storage import ImageIntegrationTests,image_policy
        from app.services import atelier_admission as admission
        from shared.atelier_image_prompt import build
        import hashlib
        content=ImageIntegrationTests.accepted(self)
        with self.engine.begin() as conn:
            f=FoundationTests();f.conn=conn;f.runs=Run.__table__
            with self.factory() as db:
                d=db.get(Design,content['design_id']);prompt=build(d.validated_proposal,d.requirements_snapshot,d.proposal_sha256);sha=d.proposal_sha256
            image=f.image(content['design_id'],content['run_id'],proposal_sha256=sha,
                validated_prompt=prompt,prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
            conn.execute(sa.update(Design).where(Design.id==content['design_id']).values(selected_generation_id=image))
        self.design,self.image=content['design_id'],image
        with self.factory() as db:
            d=db.get(Design,self.design);_,_,raw=pricing_fixture();raw['inputs'][0].update(pricing.binding(d))
            policy=pricing.Policy.model_validate(raw)
        with patch.object(pricing,'load_policy',return_value=policy):self.estimate()
        payload=self.submission()
        # reserve_image revalidates the current policy under its locks. Supply
        # the same synthetic image policy in this isolated fixture, otherwise
        # the disabled production gate returns 503 before this race is tested.
        image_config=image_policy()
        with patch.dict(os.environ,{
                'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'true',
                'LUMIERE_ATELIER_CLOUDFLARE_ALLOCATION_ID':'SYNTHETIC_CLOUDFLARE',
                'LUMIERE_ATELIER_CLOUDFLARE_EVIDENCE_SHA256':'b'*64,
                'LUMIERE_ATELIER_CLOUDFLARE_POLICY_REVOKED':'false',
                'LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY':image_config.model_dump_json()}):
            values=self.race(lambda i:self.action('submit',payload) if i==0 else admission.reserve_image(
                self.factory,image_config,1,self.design,self.image,'SYNTHETIC_RACE_ONLY',regenerate=True))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual([v.status_code for v in values if isinstance(v,HTTPException)],[409])
        with self.factory() as db:
            d=db.get(Design,self.design);active=db.scalar(sa.select(sa.func.count()).select_from(Run).where(Run.user_id==1,Run.status.in_(review.ACTIVE)))
            self.assertEqual(active,0 if d.status=='submitted' else 1)

    def test_actual_private_storage_admin_and_owner_delivery(self):
        import io,tempfile
        from PIL import Image
        from app.services import atelier_image_storage as storage
        from shared.atelier_image import inspect_image
        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory,0o700);store=storage.PrivateImages(directory,persistent=True)
            buf=io.BytesIO();Image.new('RGB',(64,64),'silver').save(buf,format='WEBP');raw=buf.getvalue();meta=inspect_image(raw);key=storage.new_key()
            with self.engine.begin() as conn:
                f=FoundationTests();f.conn=conn;f.runs=Run.__table__
                image=f.image(self.design,self.image,version=4,operation='image_regenerate',image_path=key,
                    image_sha256=meta['sha256'],image_bytes=meta['bytes'],width=64,height=64,image_mime=meta['mime'],
                    image_phash=meta['phash'],phash_version=meta['phash_version'])
                conn.execute(sa.update(Design).where(Design.id==self.design).values(selected_generation_id=image))
            store.put(key,raw,image,metadata=meta)
            self.image=image
            with self.factory() as db:
                d=db.get(Design,self.design);_,_,policy=pricing_fixture();policy['inputs'][0].update(pricing.binding(d))
                quote_policy=pricing.Policy.model_validate(policy)
            with patch.object(pricing,'load_policy',return_value=quote_policy):self.submitted()
            with self.factory() as db,patch.object(storage,'configured',return_value=store):
                self.assertEqual(review.deliver(db,self.admin,self.design,image),(raw,'image/webp'))
                self.assertEqual(images.deliver(db,self.owner,image),(raw,'image/webp'))
                self.assert_status(404,lambda:images.deliver(db,self.other,image))


if __name__=='__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PricingReviewPG))
    print({'pricing_review_pg':COUNTERS});sys.exit(not result.wasSuccessful())
