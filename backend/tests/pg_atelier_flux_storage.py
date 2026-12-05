"""New image-only PostgreSQL tests; reuse isolated fixtures, never old test methods."""
from decimal import Decimal
from datetime import datetime, timedelta, timezone
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4, UUID

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
from pg_atelier_admission import AdmissionTests, COUNTERS, models, admission, ledger, persistence, Run, Design, Usage
from shared.atelier_dispatch import digest, canonical, METRICS
from shared.atelier_image import ImageError
from app.services import atelier_images as images, atelier_image_storage as storage
import sqlalchemy as sa
import httpx
from PIL import Image


def image_policy(**changes):
    values=dict(approved=True,atelier_allocation_with_external_headroom=True,output_bound_verified=True,
        approved_by='SYNTHETIC TEST OPERATOR',approved_at=datetime(2000,1,1,tzinfo=timezone.utc),
        valid_until=datetime(2100,1,1,tzinfo=timezone.utc),evidence_ref='synthetic://flux-fixture',
        evidence_sha256='b'*64,allocation_id='SYNTHETIC_CLOUDFLARE',provider='cloudflare',
        model='@cf/black-forest-labs/flux-1-schnell',short_window_seconds=60,
        short_window_budget={'calls':100,'neurons':Decimal('6000')},long_window_seconds=86400,
        long_window_budget={'calls':100,'neurons':Decimal('6000')},
        bound_method='approved_flux_max_dimensions_v1',bound_evidence='SYNTHETIC_MOCK_OUTPUT_ONLY_NOT_PROVIDER_EVIDENCE',
        version='SYNTHETIC_FLUX_TEST_ONLY',max_output_width=1024,max_output_height=1024,
        max_wire_bytes=12288,reservation_neurons=Decimal('60'),
        global_budget={'calls':100,'neurons':Decimal('6000')},provider_budget={'calls':100,'neurons':Decimal('6000')},
        account_budget={'calls':10,'neurons':Decimal('600')},global_concurrency=10,provider_concurrency=10,
        account_concurrency=1,rate_window_seconds=60,rate_max_requests=100,cooldown_seconds=0,
        window_seconds=86400,reservation_ttl_seconds=90,per_design_limit=10,per_user_limit=20)
    values.update(changes)
    return admission.ImagePolicy.model_validate(values)


class ImageIntegrationTests(unittest.TestCase):
    cleanup=AdmissionTests.cleanup
    requirements=AdmissionTests.requirements
    reserve=AdmissionTests.reserve
    race=AdmissionTests.race

    def setUp(self):
        AdmissionTests.setUp(self)
        self.image_policy=image_policy()
        env=patch.dict(os.environ,{'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'true',
            'LUMIERE_ATELIER_CLOUDFLARE_ALLOCATION_ID':'SYNTHETIC_CLOUDFLARE',
            'LUMIERE_ATELIER_CLOUDFLARE_EVIDENCE_SHA256':'b'*64,'LUMIERE_ATELIER_CLOUDFLARE_POLICY_REVOKED':'false',
            'LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY':self.image_policy.model_dump_json()})
        env.start();self.addCleanup(env.stop)
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        os.chmod(self.temp.name,0o700)
        self.store=storage.PrivateImages(self.temp.name,persistent=True)
        configured=patch.object(storage,'configured',return_value=self.store);configured.start();self.addCleanup(configured.stop)
        self.user=SimpleNamespace(id=1,is_active=True,role=SimpleNamespace(name='customer'))
        buffer=io.BytesIO();Image.new('RGB',(1024,1024),'silver').save(buffer,format='PNG');self.raw=buffer.getvalue()
        self.provider_calls=0

    def accepted(self,user=1):
        reserved=self.reserve(user=user)
        signed=ledger.bind_input(self.factory,reserved,{'synthetic':'bounded'})
        claimed=ledger.claim(self.factory,signed,100,self.policy)
        ledger.observe(self.factory,signed,claimed['claim_token'],{'input_tokens':20,'output_tokens':10,'total_tokens':30})
        requirements=self.requirements()
        proposal={'schema_version':'atelier-design-proposal-3.3B-v1','category_id':1,
            'material':{'id':1},'gemstone':{'id':None},'specifications':{'customer_form':requirements['intent']['form']},
            'image':{'generated':False,'status':'placeholder'},'image_generation_prompt':'not forwarded'}
        ledger.finish(self.factory,reserved['usage_id'],proposal=proposal)
        return reserved

    def transport(self,inputs,signed):
        import atelier_flux
        import atelier_persistence as ai
        def callback(path,body):
            signed_part={'invocation':body['invocation'],'signature':body['signature']}
            if path=='claim':return ledger.claim(self.factory,signed_part,body['wire_bytes'],self.image_policy)
            return ledger.observe(self.factory,signed_part,body['claim_token'],body['metrics'],body.get('provider_request_id'),body.get('latency_ms'))
        def provider(request):
            import base64
            self.provider_calls+=1
            self.assertEqual(set(__import__('json').loads(request.content)),{'prompt','steps'})
            if getattr(self,'provider_status',200)!=200:
                return httpx.Response(self.provider_status)
            return httpx.Response(200,json={'success':True,'errors':[], 'result':{'image':base64.b64encode(self.raw).decode()}})
        with patch.object(ai,'callback',side_effect=callback),patch.object(atelier_flux,'LIVE_IMAGE_GENERATION_VALIDATED',True),patch.dict(os.environ,{
                'CLOUDFLARE_ACCOUNT_ID':'a'*32,'CLOUDFLARE_API_TOKEN':'SYNTHETIC-ONLY'}):
            value=atelier_flux.generate(inputs,ai.Lifecycle(signed,inputs),transport=httpx.MockTransport(provider))
        return value['image'],value['latency_ms']

    def generate(self,content,key='image-key'):
        with patch.object(images,'request_image',side_effect=self.transport):
            return images.create(self.user,content['design_id'],content['run_id'],key,factory=self.factory)

    def image_reservation(self,content,key='reserved-image'):
        return admission.reserve_image(self.factory,self.image_policy,1,content['design_id'],content['run_id'],key)

    def test_full_image_chain_idempotency_usage_and_owner_delivery(self):
        content=self.accepted();result=self.generate(content);run_id=UUID(result['run']['id'])
        self.assertEqual(result['run']['status'],'succeeded');self.assertEqual(self.provider_calls,1)
        self.assertEqual(self.generate(content)['run']['id'],str(run_id));self.assertEqual(self.provider_calls,1)
        with self.factory() as db:
            image=db.get(Run,run_id);usage=db.scalar(sa.select(Usage).where(Usage.run_id==run_id));parent=db.get(Run,content['run_id'])
            self.assertEqual((image.parent_run_id,image.version),(parent.id,2))
            self.assertEqual((image.width,image.height,image.image_mime),(512,512,'image/webp'))
            self.assertTrue(image.image_phash);self.assertEqual(usage.neurons,Decimal('57.6'))
            self.assertEqual(usage.usage_basis['neurons'],'estimated');self.assertIsNone(usage.actual_cost)
            self.assertIsNone(usage.total_tokens);self.assertIsNone(usage.reservation_settled_at)
            self.assertEqual(usage.reservation_units,{'calls':1,'neurons':60.0})
            self.assertEqual(parent.status,'succeeded');self.assertEqual(db.get(Design,content['design_id']).status,'ready')
            delivered,mime=images.deliver(db,self.user,run_id)
            self.assertEqual(mime,'image/webp');self.assertNotEqual(delivered,self.raw)
            self.assertEqual(usage.usage_details['original_image']['width'],1024)
            self.assertEqual(db.get(Design,content['design_id']).selected_generation_id,run_id)
            other=SimpleNamespace(id=2,is_active=True,role=SimpleNamespace(name='customer'))
            with patch.object(storage,'configured',side_effect=AssertionError('FOREIGN_STORAGE_READ')),self.assertRaises(Exception) as caught:
                images.deliver(db,other,run_id)
            self.assertEqual(caught.exception.status_code,404)
            source=images.regeneration_source(db,self.user,run_id)
            self.assertEqual(source['prompt'],image.validated_prompt);self.assertEqual(self.provider_calls,1)
            self.assertEqual(images.artifact_recovery_candidates(db,self.store)[0]['classification'],'referenced_success')

    def test_durable_one_use_claim_race_and_unknown_hold(self):
        content=self.accepted();reserved=self.image_reservation(content)
        signed=ledger.bind_input(self.factory,reserved,reserved['input']);wire=len(canonical(reserved['input']).encode())
        values=self.race(lambda _:ledger.claim(self.factory,signed,wire,self.image_policy))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual([v.status_code for v in values if not isinstance(v,dict)],[409])
        ledger.finish_image(self.factory,reserved['usage_id'],safe_error_code='provider_timeout')
        with self.factory() as db:
            usage=db.get(Usage,reserved['usage_id']);run=db.get(Run,reserved['run_id'])
            self.assertEqual((usage.invocation_state,run.status),('outcome_unknown','unknown'))
            self.assertIsNone(usage.reservation_settled_at);self.assertEqual(db.get(Design,content['design_id']).status,'ready')
        with self.assertRaises(Exception):ledger.claim(self.factory,signed,wire,self.image_policy)

    def test_provider_aware_budget_and_groq_compatibility(self):
        first=self.accepted();second=self.accepted(user=2);reserved=self.image_reservation(first)
        with self.factory() as db:
            calls,tokens,active=admission.totals(db,self.policy,self.now)
            self.assertEqual((calls,tokens),(2,60));self.assertEqual(active,0)
            admission.check_capacity(db,self.policy,2,db.scalar(sa.select(sa.func.clock_timestamp())))
        p=image_policy(provider_concurrency=1)
        with patch.dict(os.environ,{'LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY':p.model_dump_json()}),self.assertRaises(Exception) as caught:
            admission.reserve_image(self.factory,p,2,second['design_id'],second['run_id'],'other')
        self.assertEqual(caught.exception.status_code,429)
        p=image_policy(account_budget={'calls':1,'neurons':Decimal('59')})
        with patch.dict(os.environ,{'LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY':p.model_dump_json()}),self.assertRaises(Exception):
            admission.reserve_image(self.factory,p,1,
                                    first['design_id'],first['run_id'],'too-many')

    def test_storage_failure_does_not_fail_content_or_refund_charge(self):
        content=self.accepted()
        with patch.object(self.store,'put',side_effect=ImageError('storage_write_failed')),self.assertRaises(Exception):self.generate(content)
        with self.factory() as db:
            run=db.scalar(sa.select(Run).where(Run.kind=='image'));usage=db.scalar(sa.select(Usage).where(Usage.run_id==run.id))
            self.assertEqual((run.status,run.safe_error_code),('failed','storage_failed'))
            self.assertEqual(usage.invocation_state,'response_received');self.assertIsNone(usage.reservation_settled_at)
            self.assertEqual(db.get(Design,content['design_id']).status,'ready');self.assertIsNone(run.image_path)

    def test_db_finalization_failure_retains_orphan_and_prevents_redispatch(self):
        content=self.accepted();finish=ledger.finish_image
        def reject(factory,usage_id,artifact=None,**kwargs):
            # Force a real existing-schema constraint failure at commit; all
            # image/estimate updates roll back, the immutable file remains.
            return finish(factory,usage_id,{**artifact,'phash':None},**kwargs)
        with patch.object(ledger,'finish_image',side_effect=reject),self.assertRaises(Exception):self.generate(content)
        with self.factory() as db:
            run=db.scalar(sa.select(Run).where(Run.kind=='image'));usage=db.scalar(sa.select(Usage).where(Usage.run_id==run.id))
            self.assertEqual((run.status,run.processing_stage),('running','storage'))
            self.assertIsNone(run.image_path);self.assertIsNone(usage.neurons);self.assertIsNone(usage.reservation_settled_at)
            candidates=images.artifact_recovery_candidates(db,self.store)
            self.assertEqual(candidates[0]['classification'],'requires_reconciliation')
            self.assertTrue((Path(self.temp.name)/usage.usage_details['artifact_key']).is_file())
        self.generate(content);self.assertEqual(self.provider_calls,1)

    def test_foreign_parent_and_forged_usage_metrics_rejected(self):
        content=self.accepted();other=self.accepted(user=2)
        with self.assertRaises(Exception) as denied:
            admission.reserve_image(self.factory,self.image_policy,1,other['design_id'],other['run_id'],'foreign')
        self.assertEqual(denied.exception.status_code,404)
        reserved=self.image_reservation(content)
        with self.assertRaises(Exception) as changed_prompt:
            ledger.bind_input(self.factory,reserved,{'prompt':'unaccepted replacement','steps':4})
        self.assertEqual(changed_prompt.exception.status_code,409)
        signed=ledger.bind_input(self.factory,reserved,reserved['input'])
        claim=ledger.claim(self.factory,signed,len(canonical(reserved['input']).encode()),self.image_policy)
        with self.assertRaises(Exception) as forged:
            ledger.observe(self.factory,signed,claim['claim_token'],{'total_tokens':50,'neurons':57})
        self.assertEqual(forged.exception.status_code,422)

    def test_provider_5xx_retains_unknown_charge_no_redispatch(self):
        content=self.accepted();self.provider_status=503
        with self.assertRaises(Exception):self.generate(content)
        with self.factory() as db:
            run=db.scalar(sa.select(Run).where(Run.kind=='image'));usage=db.scalar(sa.select(Usage).where(Usage.run_id==run.id))
            self.assertEqual((run.status,usage.invocation_state),('unknown','outcome_unknown'))
            self.assertIsNone(usage.reservation_settled_at);self.assertIsNone(usage.actual_cost)
            self.assertEqual(db.get(Design,content['design_id']).status,'ready')
        self.generate(content);self.assertEqual(self.provider_calls,1)

    def test_expired_image_recovery_preserves_successful_content(self):
        original=admission.locks
        old=datetime.now(timezone.utc)-timedelta(seconds=200)
        def past(db,provider,user_id):
            original(db,provider,user_id)
            return old
        with patch.object(admission,'locks',side_effect=past):
            content=self.accepted()
            reserved=self.image_reservation(content)
        self.assertEqual(ledger.recover(self.factory),1)
        with self.factory() as db:
            run=db.get(Run,reserved['run_id']);usage=db.get(Usage,reserved['usage_id'])
            self.assertEqual((run.status,usage.status),('cancelled','cancelled'))
            self.assertIsNotNone(usage.reservation_settled_at)
            self.assertEqual(db.get(Design,content['design_id']).status,'ready')
            self.assertEqual(db.get(Run,content['run_id']).status,'succeeded')

    def test_regenerate_frozen_prompt_versions_similarity_and_selection(self):
        content=self.accepted();first=self.generate(content);first_id=UUID(first['run']['id'])
        with patch.object(images,'request_image',side_effect=self.transport),patch.object(persistence.generation,'ai_request',side_effect=AssertionError('NO_GROQ')),patch.object(persistence.generation.rag,'retrieve',side_effect=AssertionError('NO_RETRIEVAL_KG_RECOMMENDATION')):
            second=images.regenerate(self.user,first_id,'regenerate-once',factory=self.factory)
            repeated=images.regenerate(self.user,first_id,'regenerate-once',factory=self.factory)
        self.assertEqual(second['run']['id'],repeated['run']['id']);self.assertEqual(self.provider_calls,2)
        second_id=UUID(second['run']['id'])
        with self.factory() as db:
            a=db.get(Run,first_id);b=db.get(Run,second_id)
            self.assertEqual((b.operation,b.parent_run_id,b.version),('image_regenerate',a.id,3))
            self.assertEqual((a.validated_prompt,a.prompt_sha256),(b.validated_prompt,b.prompt_sha256))
            self.assertEqual(b.compared_run_id,a.id);self.assertTrue(b.similarity_result['exact_duplicate'])
            self.assertEqual(b.similarity_result['similarity_percent'],100)
            self.assertEqual(db.get(Design,content['design_id']).selected_generation_id,a.id)
            self.assertEqual(len(persistence.detail(db,1,content['design_id'])['runs']),3)
            self.assertEqual(images.deliver(db,self.user,first_id),images.deliver(db,self.user,second_id))
        images.select_image(self.factory,self.user,content['design_id'],second_id)
        with self.factory() as db:
            self.assertEqual(db.get(Design,content['design_id']).selected_generation_id,second_id)
            self.assertEqual(db.get(Run,content['run_id']).status,'succeeded')

    def test_failed_regeneration_preserves_previous_image_selection_and_content(self):
        content=self.accepted();first=self.generate(content);first_id=UUID(first['run']['id'])
        self.provider_status=503
        with patch.object(images,'request_image',side_effect=self.transport),self.assertRaises(Exception):
            images.regenerate(self.user,first_id,'failed-regenerate',factory=self.factory)
        with self.factory() as db:
            self.assertEqual(db.get(Design,content['design_id']).selected_generation_id,first_id)
            self.assertEqual(db.get(Run,content['run_id']).status,'succeeded')
            self.assertEqual(db.get(Run,first_id).status,'succeeded');self.assertEqual(images.deliver(db,self.user,first_id)[1],'image/webp')
            failed=db.scalar(sa.select(Run).where(Run.operation=='image_regenerate'))
            self.assertEqual(failed.status,'unknown')
        with patch.object(images,'request_image',side_effect=AssertionError('NO_AUTORETRY')):
            state=images.regenerate(self.user,first_id,'failed-regenerate',factory=self.factory)
        self.assertEqual(state['run']['status'],'unknown');self.assertEqual(self.provider_calls,2)

    def test_regeneration_attempt_limits_cooldown_and_concurrency(self):
        content=self.accepted();first=self.generate(content);first_id=UUID(first['run']['id'])
        for policy in (image_policy(per_design_limit=1),image_policy(per_user_limit=1),image_policy(cooldown_seconds=300)):
            with patch.dict(os.environ,{'LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY':policy.model_dump_json()}),self.assertRaises(Exception) as denied:
                admission.reserve_image(self.factory,policy,1,content['design_id'],first_id,str(uuid4()),regenerate=True)
            self.assertEqual(denied.exception.status_code,429)
        results=self.race(lambda _:admission.reserve_image(self.factory,self.image_policy,1,content['design_id'],first_id,str(uuid4()),regenerate=True))
        self.assertEqual(sum(isinstance(v,dict) for v in results),1)
        self.assertEqual([v.status_code for v in results if not isinstance(v,dict)],[429])
        self.assertEqual(self.provider_calls,1)

    def test_regeneration_and_selection_owner_isolation(self):
        content=self.accepted();first=self.generate(content);first_id=UUID(first['run']['id'])
        other=SimpleNamespace(id=2,is_active=True,role=SimpleNamespace(name='customer'))
        with self.assertRaises(Exception) as denied:images.regenerate(other,first_id,'foreign',factory=self.factory)
        self.assertEqual(denied.exception.status_code,404)
        with self.assertRaises(Exception) as denied:images.select_image(self.factory,other,content['design_id'],first_id)
        self.assertEqual(denied.exception.status_code,404);self.assertEqual(self.provider_calls,1)

    def test_similarity_excludes_other_design_proposal(self):
        content=self.accepted();first=self.generate(content)
        another=self.accepted();second=self.generate(another,key='different-design')
        with self.factory() as db:
            run=db.get(Run,UUID(second['run']['id']))
            self.assertIsNone(run.compared_run_id);self.assertIsNone(run.similarity_result)
            self.assertNotEqual(run.design_id,content['design_id'])
        self.assertEqual(self.provider_calls,2)

    def test_actual_near_duplicate_metadata_persisted(self):
        from PIL import ImageDraw,ImageEnhance
        image=Image.new('RGB',(1024,768),(100,100,100));draw=ImageDraw.Draw(image)
        draw.ellipse((300,100,700,650),fill=(180,120,140));draw.rectangle((100,400,800,500),fill=(60,70,80))
        def raw(value):
            buffer=io.BytesIO();value.save(buffer,format='PNG');return buffer.getvalue()
        self.raw=raw(image);content=self.accepted();first=self.generate(content)
        self.raw=raw(ImageEnhance.Brightness(image).enhance(1.05))
        with patch.object(images,'request_image',side_effect=self.transport):
            second=images.regenerate(self.user,UUID(first['run']['id']),'near-image',factory=self.factory)
        with self.factory() as db:
            run=db.get(Run,UUID(second['run']['id']));usage=db.scalar(sa.select(Usage).where(Usage.run_id==run.id))
            self.assertFalse(run.similarity_result['exact_duplicate']);self.assertTrue(run.similarity_result['near_duplicate'])
            self.assertEqual(run.similarity_result['distance'],0);self.assertEqual(run.similarity_result['similarity_percent'],100)
            self.assertEqual(run.similarity_result['compared_run_id'],first['run']['id'])
            self.assertEqual((run.width,run.height),(512,384));self.assertEqual(usage.neurons,Decimal('57.6'))
            self.assertEqual(usage.usage_details['original_image']['sha256'],__import__('hashlib').sha256(self.raw).hexdigest())
        self.assertEqual(self.provider_calls,2)


if __name__=='__main__':
    if not os.getenv('ATELIER_TEST_DATABASE_URL'):
        raise SystemExit('Explicit isolated *_test database required; no DB writes performed.')
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ImageIntegrationTests))
    print(__import__('json').dumps({'new_image_pg_tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),
        'isolated_schemas_created':COUNTERS['schemas_created'],'isolated_schemas_cleaned':COUNTERS['schemas_cleaned'],
        'verified_physical_connections':COUNTERS['verified_physical_connections'],'historical_tests_rerun':0,'real_provider_calls':0}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
