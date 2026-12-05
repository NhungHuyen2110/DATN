"""Guarded enabled execution, including the real persistent pipeline and lifespan.

Provider bytes are deterministic fixtures. The runner blocks non-loopback sockets.
No production policies, source validation flags or historical ledger are changed.
"""
import asyncio
import base64
from contextlib import ExitStack
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from uuid import UUID

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
from pg_atelier_quota_recovery import QuotaRecoveryPG,AdmissionRegressions,ImageRegressions,ImageRolloverPG
from pg_atelier_policy_readiness import PolicyApprovalPG,ImagePolicyPG
from pg_atelier_admission import AdmissionTests,COUNTERS,admission,ledger,Usage,Run,models,persistence,generation,design_intent
from app.services import atelier_local_acceptance as local,atelier_images as images,atelier_image_storage as storage,atelier_recovery as recovery
from app.schemas.design_brief import IntentWrite
from app.routers.atelier_generation import GenerateRequest
from shared.atelier_local_campaign import Campaign,PREFIX,CASES,session_hash
from shared.atelier_dispatch import digest,MODEL
import sqlalchemy as sa
import httpx
from PIL import Image
import atelier_persistence as ai
import atelier_generation as ai_generation
import atelier_groq as groq
import atelier_flux as flux


class AttemptLimitsPG(ImageRegressions):
    def setUp(self):
        super().setUp()
        from pg_atelier_flux_storage import image_policy
        self.image_policy=image_policy(per_design_limit=3,per_user_limit=12)
        os.environ['LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY']=self.image_policy.model_dump_json()

    def test_three_failed_attempts_exhaust_design_and_no_fourth_dispatch(self):
        content=self.accepted();self.provider_status=429
        for index in range(3):
            with self.assertRaises(Exception):self.generate(content,key='failed-'+str(index))
        self.assertEqual(self.provider_calls,3)
        with self.factory() as db:
            runs=db.scalars(sa.select(Run).where(Run.kind=='image')).all()
            self.assertEqual(len(runs),3);self.assertTrue(all(r.status=='failed' for r in runs))
        with self.assertRaises(Exception) as caught:self.generate(content,key='fourth')
        self.assertEqual(caught.exception.status_code,429);self.assertEqual(self.provider_calls,3)

    def test_total_three_includes_success_failure_and_unknown(self):
        content=self.accepted();first=self.generate(content);ident=UUID(first['run']['id'])
        for status,key in ((429,'failed'),(503,'unknown')):
            self.provider_status=status
            with patch.object(images,'request_image',side_effect=self.transport),self.assertRaises(Exception):
                images.regenerate(self.user,ident,key,factory=self.factory)
        with self.factory() as db:
            runs=db.scalars(sa.select(Run).where(Run.kind=='image').order_by(Run.version)).all()
            self.assertEqual([r.status for r in runs],['succeeded','failed','unknown'])
            u=db.scalar(sa.select(Usage).where(Usage.run_id==runs[-1].id));self.assertIsNone(u.reservation_settled_at)
        with self.assertRaises(Exception):self.generate(content,key='fourth')
        self.assertEqual(self.provider_calls,3)


class LocalEnabled(unittest.TestCase):
    cleanup=AdmissionTests.cleanup
    race=AdmissionTests.race
    usage=AdmissionTests.usage
    get_run=AdmissionTests.get_run

    def setUp(self):
        # Existing guarded prerequisite fixture, never serving DB/schema.
        from pg_atelier_quota_recovery import setup0019,upgrade0020
        setup0019(self)
        upgrade0020(self)
        self.clock=self.now
        self.c=Campaign(approved=True,campaign_id='local-ai-'+'c'*32,
            approved_by='SYNTHETIC OPERATOR - FIXTURE ONLY',approved_at=self.now-timedelta(seconds=300),
            valid_until=self.now+timedelta(seconds=3300),owner_id=1,session_token_sha256=session_hash('cookie-1'),
            expected_database=os.environ['ATELIER_TEST_EXPECTED_DATABASE'],expected_database_role=os.environ['ATELIER_TEST_EXPECTED_ROLE'],
            groq_credential_sha256=session_hash('SYNTHETIC-PROVIDER-KEY-NEVER-SENT'),
            cloudflare_account_sha256=session_hash('a'*32),cloudflare_credential_sha256=session_hash('SYNTHETIC-FLUX'),
            evidence_ref='synthetic://explicit-risk-fixture',evidence_sha256='d'*64,
            groq_allocation_id='SYNTHETIC_GROQ',cloudflare_allocation_id='SYNTHETIC_CLOUDFLARE',
            risk_acknowledged=True,production_bounds_verified=False)
        env={PREFIX+'ENABLED':'true',PREFIX+'REVOKED':'false',PREFIX+'POLICY':self.c.model_dump_json(),PREFIX+'SHA256':self.c.scope()['policy_sha256'],
            'LUMIERE_ATELIER_GROQ_EVIDENCE_SHA256':'d'*64,'LUMIERE_ATELIER_CLOUDFLARE_EVIDENCE_SHA256':'d'*64,
            'LUMIERE_ATELIER_CLOUDFLARE_ALLOCATION_ID':'SYNTHETIC_CLOUDFLARE','LUMIERE_ATELIER_CLOUDFLARE_POLICY_REVOKED':'false',
            'CLOUDFLARE_ACCOUNT_ID':'a'*32,'CLOUDFLARE_API_TOKEN':'SYNTHETIC-FLUX',
            'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'false','LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'false',
            'LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED':'false'}
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ,env))
        original=admission.locks
        self.stack.enter_context(patch.object(admission,'locks',side_effect=lambda db,p,u:(original(db,p,u),self.clock)[1]))
        self.user=NS(id=1,is_active=True,role=NS(name='customer'))
        self.posts=[];self.provider_status=200;self.invalid_semantics=False;self.omit_usage=False
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);os.chmod(self.temp.name,0o700)
        self.store=storage.PrivateImages(self.temp.name,persistent=True)
        self.stack.enter_context(patch.object(storage,'configured',return_value=self.store))
        idle=NS(availability=lambda:{'busy':False})
        stubs={'jewelry_agents.retrieval':NS(_model_warming=Event()),'shared.local_dialogue':NS(_gate=idle),
            'rag.natural_dialogue':NS(_gate=idle),'jewelry_agents.semantic_price_intent':NS(_GATE=idle)}
        self.stack.enter_context(patch.dict(sys.modules,stubs))
        self.stack.enter_context(patch.object(ai_generation,'_gate',NS(call=lambda f:f(),availability=lambda:{'busy':False})))
        self.stack.enter_context(patch.object(ai,'_image_gate',NS(call=lambda f:f())))
        self.stack.enter_context(patch.object(ai_generation,'LIVE_GENERATION_VALIDATED',False))
        self.stack.enter_context(patch.object(flux,'LIVE_IMAGE_GENERATION_VALIDATED',False))
        self.retrieval=self.stack.enter_context(patch.object(generation.rag,'fetch_sources',return_value=generation.rag.empty_sources('timeout')))
        self.stack.enter_context(patch.object(groq,'_client',side_effect=lambda:httpx.AsyncClient(transport=httpx.MockTransport(self.groq_reply),trust_env=False,follow_redirects=False)))
        self.stack.enter_context(patch.object(ai,'callback',side_effect=self.callback))
        self.stack.enter_context(patch.object(generation,'ai_request',side_effect=lambda path,payload:ai.generate(ai.PersistentGeneration.model_validate(payload))))
        self.stack.enter_context(patch.object(images,'request_image',side_effect=self.image_hop))
        self.flux_generate=flux.generate
        self.stack.enter_context(patch.object(flux,'generate',side_effect=lambda inp,life:self.flux_generate(inp,life,transport=httpx.MockTransport(self.flux_reply))))

    def install(self,c):
        os.environ.update({PREFIX+'POLICY':c.model_dump_json(),PREFIX+'SHA256':c.scope()['policy_sha256']})

    def callback(self,path,body):
        signed={k:body[k] for k in ('invocation','signature')}
        if path=='claim':
            p=admission.load_provider_policy(body['invocation']['provider'],signed)
            return ledger.claim(self.factory,signed,body['wire_bytes'],p)
        return ledger.observe(self.factory,signed,body['claim_token'],body['metrics'],body.get('provider_request_id'),body.get('latency_ms'))

    async def groq_reply(self,request):
        payload=json.loads(request.content);self.posts.append(('groq',request.method,len(request.content)))
        self.assertEqual(request.method,'POST');self.assertEqual(str(request.url),groq.ENDPOINT)
        self.assertEqual(payload['max_completion_tokens'],640);self.assertEqual(payload['reasoning_effort'],'low')
        value=dict(design_name='Synthetic curves',description='Soft curves.',visual_style='Soft curves and open space.',
            personalization_reason='Based on current requirements.',image_generation_prompt='Jewelry concept, soft curves, neutral background.')
        if self.invalid_semantics:value['description']='A gold bracelet with ruby.'
        envelope={'model':MODEL,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}
        if not self.omit_usage:envelope['usage']={'prompt_tokens':200,'completion_tokens':100,'total_tokens':300}
        return httpx.Response(self.provider_status,json=envelope)

    def flux_reply(self,request):
        self.posts.append(('cloudflare',request.method,len(request.content)))
        self.assertEqual(request.method,'POST');self.assertEqual(set(json.loads(request.content)),{'prompt','steps'})
        self.assertEqual(json.loads(request.content)['steps'],4)
        buf=io.BytesIO();Image.new('RGB',(1024,1024),'silver').save(buf,format='PNG')
        return httpx.Response(self.provider_status,json={'success':True,'errors':[],'result':{'image':base64.b64encode(buf.getvalue()).decode()}})

    def image_hop(self,inputs,signed):
        result=ai.generate_image(ai.PersistentImage.model_validate({'input':inputs,**signed}))
        return result['image'],result['latency_ms']

    def content(self,index=0,key=None):
        with self.factory() as db:
            saved=design_intent.read(db,1,'cookie-1')
            saved=design_intent.write(db,1,'cookie-1',IntentWrite(brief=CASES[index],expected_revision=saved['revision'],session_binding=saved['session_binding']))
            req=GenerateRequest(expected_revision=saved['revision'],session_binding=saved['session_binding'])
            return persistence.create(db,db.get(models.User,1),'cookie-1',req,key or 'content-'+str(index),factory=self.factory,acceptance=True)

    def image(self,content,key='image'):
        r=content['run']
        return images.create(self.user,UUID(r['design_id']),UUID(r['id']),key,factory=self.factory,acceptance=True)

    def next(self):self.clock+=timedelta(seconds=61)

    def reserve(self,key='one',user=1):
        p=local.provider_policy('groq',owner_id=user,cookie='cookie-1')
        req={'intent':local.normalized_case(0),'intent_revision':1,'strategy':'hybrid','variation':0}
        return admission.reserve(self.factory,p,user,key,1,req,'hybrid',0)

    def test_full_four_categories_and_regeneration_with_production_disabled(self):
        ring=None
        for index in range(4):
            content=self.content(index);self.assertEqual(content['run']['status'],'succeeded')
            with self.factory() as db:
                d=db.get(models.AtelierDesign,UUID(content['run']['design_id']))
                self.assertEqual(d.category_id,index+1);self.assertEqual(d.validated_proposal['material']['id'],int(CASES[index]['material']))
                self.assertEqual(d.validated_proposal['gemstone']['id'],int(CASES[index]['gemstone']) if CASES[index].get('gemstone') else None)
                self.assertNotIn('session_binding',d.validated_proposal)
                self.assertEqual(d.validated_proposal['provider']['billing'],'account_cost_unknown_explicit_risk_acceptance')
            self.next();image=self.image(content,'image-'+str(index));self.assertEqual(image['run']['status'],'succeeded')
            if index==0:ring=image
            self.next()
        retrieval=self.retrieval.call_count
        result=images.regenerate(self.user,UUID(ring['run']['id']),'regen',factory=self.factory,acceptance=True)
        self.assertEqual(result['run']['status'],'succeeded');self.assertEqual(self.retrieval.call_count,retrieval)
        self.assertEqual([p[0] for p in self.posts].count('groq'),4);self.assertEqual([p[0] for p in self.posts].count('cloudflare'),5)
        with self.factory() as db:
            rows=db.scalars(sa.select(Usage)).all();self.assertEqual(len(rows),9)
            self.assertEqual(sum(u.provider=='cloudflare' and u.usage_basis['neurons']=='estimated' and u.actual_cost is None and u.reservation_settled_at is None for u in rows),5)
            self.assertEqual(sum(u.provider=='groq' and u.total_tokens==300 for u in rows),4)
            raw,mime=images.deliver(db,self.user,UUID(result['run']['id']));self.assertEqual(mime,'image/webp');self.assertTrue(raw)
        self.next()
        with self.assertRaises(Exception):self.content(0,'tenth')
        self.assertEqual(len(self.posts),9)
        for fn in (admission.load_policy,admission.load_image_policy):
            with self.assertRaises(Exception):fn()

    def test_concurrent_reservation_and_duplicate_claim_one_use(self):
        values=self.race(lambda i:self.reserve('key-'+str(i)))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        r=next(v for v in values if isinstance(v,dict));signed=ledger.bind_input(self.factory,r,{'synthetic':'fixture'})
        values=self.race(lambda _:ledger.claim(self.factory,signed,100,local.provider_policy('groq')))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)

    def test_failed_semantics_stops_campaign_and_retains_actual_usage(self):
        self.invalid_semantics=True
        with self.assertRaises(Exception):self.content()
        self.next()
        with self.assertRaises(Exception):self.reserve('new-key')
        self.assertEqual(len(self.posts),1)
        with self.factory() as db:
            u=db.scalar(sa.select(Usage));self.assertEqual(u.total_tokens,300);self.assertEqual(u.status,'failed')

    def test_missing_actual_groq_usage_prevents_next_provider(self):
        self.omit_usage=True
        with self.assertRaises(Exception):self.content()
        self.next()
        with self.assertRaises(Exception):self.reserve('new-after-missing-usage')
        self.assertEqual(len(self.posts),1)

    def test_http_failure_closes_without_retry(self):
        self.provider_status=429
        with self.assertRaises(Exception):self.content()
        self.next()
        with self.assertRaises(Exception):self.reserve('no-replay')
        self.assertEqual(len(self.posts),1)

    def test_unknown_retains_allowance_after_recovery(self):
        self.clock=self.now-timedelta(seconds=181)
        r=self.reserve();signed=ledger.bind_input(self.factory,r,{'synthetic':'fixture'})
        ledger.claim(self.factory,signed,100,local.provider_policy('groq'))
        self.clock=self.now
        self.assertEqual(ledger.recover(self.factory,25,time_budget_seconds=5),1)
        self.assertEqual(ledger.recover(self.factory,25,time_budget_seconds=5),0)
        self.assertIsNone(self.usage(r).reservation_settled_at)
        with self.assertRaises(Exception):self.reserve('not-rearmed')

    def test_policy_changed_expired_revoked_or_account_changed_at_claim(self):
        r=self.reserve();signed=ledger.bind_input(self.factory,r,{'synthetic':'fixture'});p=local.provider_policy('groq')
        for env in ({PREFIX+'REVOKED':'true'},{'LUMIERE_ATELIER_GROQ_ALLOCATION_ID':'OTHER'},
                    {PREFIX+'SHA256':'f'*64}):
            with patch.dict(os.environ,env),self.assertRaises(Exception):ledger.claim(self.factory,signed,100,p)
        self.install(self.c.model_copy(update={'approved_by':'ANOTHER SYNTHETIC OPERATOR'}))
        with self.assertRaises(Exception):ledger.claim(self.factory,signed,100,p)
        self.install(self.c);self.clock=self.c.valid_until
        with self.assertRaises(Exception):ledger.claim(self.factory,signed,100,p)
        self.assertEqual(self.usage(r).invocation_state,'not_attempted')

    def test_owner_session_role_isolation_and_claim_session_recheck(self):
        for owner,cookie in ((2,'cookie-2'),(1,'cookie-2'),(3,'cookie-1')):
            with self.assertRaises(Exception):local.provider_policy('groq',owner_id=owner,cookie=cookie)
        r=self.reserve();signed=ledger.bind_input(self.factory,r,{'synthetic':'fixture'})
        with self.factory.begin() as db:db.query(models.UserSession).filter_by(user_id=1).delete()
        with self.assertRaises(Exception):ledger.claim(self.factory,signed,100,local.provider_policy('groq'))

    def test_public_endpoint_stays_disabled_with_local_allowance_present(self):
        from app.routers import atelier_persistence as routes
        from app.core.database import get_db
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app=FastAPI();app.include_router(routes.router)
        def database():
            with self.factory() as db:yield db
        app.dependency_overrides[get_db]=database
        with TestClient(app) as client:
            client.cookies.set('lumiere_session','cookie-1')
            res=client.post('/atelier/v1/designs',json={'expected_revision':1,'session_binding':design_intent.binding('cookie-1')},headers={'Idempotency-Key':'public'})
            self.assertEqual(res.status_code,503);self.assertEqual(res.headers['cache-control'],'no-store, private')
        self.assertEqual(self.posts,[])

    def test_ai_credential_scope_change_prevents_dispatch(self):
        with patch.dict(os.environ,{'GROQ_API_KEY':'CHANGED-SYNTHETIC'}),self.assertRaises(Exception):self.content()
        self.assertEqual(self.posts,[])

    def test_executable_controller_all_steps_human_pauses_and_closed_replay(self):
        from backend.scripts import run_atelier_local_acceptance as controller
        from app.core import database
        path=Path(self.temp.name)/self.c.campaign_id;path.mkdir(mode=0o700)
        controller.write_once(path/'scope.json',self.c.scope())
        with patch.object(controller,'preflight',return_value=None),patch.object(database,'SessionLocal',self.factory),patch.dict(os.environ,{
                PREFIX+'ROOT':self.temp.name,PREFIX+'SESSION_COOKIE':'cookie-1'}):
            for index in range(9):
                result=controller.execute_step(self.c,path,'cookie-1',index,self.factory)
                self.assertEqual(result['status'],'succeeded')
                if index in (1,3,5,7,8):
                    with patch('builtins.print'):
                        controller.main(['--review',result['run_id'],'--reviewer','SYNTHETIC HUMAN FIXTURE - NOT A REAL VISUAL REVIEW','--visual-result','pass'])
                self.next()
            with self.assertRaises(ValueError):controller.execute_step(self.c,path,'cookie-1',8,self.factory)
        self.assertTrue((path/'CLOSED').exists());self.assertFalse((path/'campaign.pending').exists())
        self.assertEqual(len(self.posts),9)

    def test_controller_failure_is_durable_no_replay(self):
        from backend.scripts import run_atelier_local_acceptance as controller
        path=Path(self.temp.name)/self.c.campaign_id;path.mkdir(mode=0o700);controller.write_once(path/'scope.json',self.c.scope())
        with patch.object(controller,'preflight',side_effect=RuntimeError('SYNTHETIC READINESS FAILURE')):
            with self.assertRaises(RuntimeError):controller.execute_step(self.c,path,'cookie-1',0,self.factory)
        self.assertTrue((path/'CLOSED').exists());self.assertTrue((path/'campaign.pending').exists())
        with self.assertRaises(ValueError):controller.execute_step(self.c,path,'cookie-1',0,self.factory)
        self.assertEqual(self.posts,[])

    def test_controller_pending_human_review_stops_before_next_provider(self):
        from backend.scripts import run_atelier_local_acceptance as controller
        path=Path(self.temp.name)/self.c.campaign_id;path.mkdir(mode=0o700);controller.write_once(path/'scope.json',self.c.scope())
        with patch.object(controller,'preflight',return_value=None):
            controller.execute_step(self.c,path,'cookie-1',0,self.factory);self.next()
            controller.execute_step(self.c,path,'cookie-1',1,self.factory);self.next()
            with self.assertRaises(FileNotFoundError):controller.execute_step(self.c,path,'cookie-1',2,self.factory)
        self.assertTrue((path/'CLOSED').exists());self.assertEqual(len(self.posts),2)

    def test_delayed_claim_rechecks_shared_rate_at_dispatch(self):
        original=self.callback
        def delayed(path,body):
            if path=='claim' and body['invocation']['provider']=='groq':self.clock+=timedelta(seconds=61)
            return original(path,body)
        with patch.object(ai,'callback',side_effect=delayed):content=self.content()
        self.clock+=timedelta(seconds=1)
        with self.assertRaises(Exception):self.image(content)
        self.assertEqual(len(self.posts),1)
        with self.factory() as db:
            u=db.scalar(sa.select(Usage).where(Usage.provider=='cloudflare'))
            self.assertEqual(u.invocation_state,'not_attempted');self.assertIsNotNone(u.reservation_settled_at)

    def test_real_startup_and_periodic_recovery_30_25_5(self):
        self.clock=self.now-timedelta(seconds=181)
        r=self.reserve()
        self.clock=self.now
        calls=[];actual=recovery.recover
        def execute(*args,**kwargs):
            calls.append((args[1],kwargs['time_budget_seconds']))
            return actual(*args,**kwargs)
        async def run():
            from app import main
            app=NS(state=NS())
            with patch.object(recovery,'SessionLocal',self.factory),patch.object(recovery,'recover',side_effect=execute),patch.object(main.engine,'dispose'):
                async with main.lifespan(app):
                    async with asyncio.timeout(40):
                        while len(calls)<2:await asyncio.sleep(.05)
                self.assertFalse(any(t.get_name()=='atelier-recovery' for t in asyncio.all_tasks()))
        with patch.dict(os.environ,{'LUMIERE_ATELIER_RECOVERY_ENABLED':'true','LUMIERE_ATELIER_RECOVERY_INTERVAL_SECONDS':'30',
                'LUMIERE_ATELIER_RECOVERY_BATCH_LIMIT':'25','LUMIERE_ATELIER_RECOVERY_TIME_BUDGET_SECONDS':'5',
                'LUMIERE_VERIFIED_ATTRIBUTES_ENABLED':'false'}):asyncio.run(run())
        self.assertEqual(calls,[(25,5),(25,5)]);self.assertIsNotNone(self.usage(r).reservation_settled_at)
        self.assertEqual(self.posts,[])


def main():
    if '--cleanup-only' in sys.argv:
        engine=sa.create_engine(os.environ['ATELIER_TEST_DATABASE_URL'])
        with engine.connect() as db:
            db.execute(sa.text('SET TRANSACTION READ ONLY'))
            identity=db.execute(sa.text('SELECT current_database(),current_user')).one()
            assert tuple(identity)==(os.environ['ATELIER_TEST_EXPECTED_DATABASE'],os.environ['ATELIER_TEST_EXPECTED_ROLE'])
            count=db.scalar(sa.text("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'atelier_admission_test_%' AND nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)"))
            assert count==0
        engine.dispose()
        result={'owned_test_schemas_remaining':count,'mode':'READ_ONLY','identity_verified':True}
        (ROOT/'.local-tmp/atelier-policy-readiness/enabled-cleanup-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result));return
    suite=unittest.TestSuite()
    for cls in (QuotaRecoveryPG,AdmissionRegressions,ImageRegressions,PolicyApprovalPG,ImagePolicyPG,LocalEnabled):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    suite.addTests(ImageRolloverPG(n) for n in ImageRolloverPG.__dict__ if n.startswith('test_'))
    if '--local-only' in sys.argv:suite=unittest.defaultTestLoader.loadTestsFromTestCase(LocalEnabled)
    if '--corrected-only' in sys.argv:
        suite=unittest.TestSuite()
        for cls,names in ((AdmissionRegressions,('test_01_last_slot_independent_committed_connections','test_06_day_rollover_keeps_unresolved_hold','test_14_rate_cooldown_provider_capacity_and_ticket_authentication')),
                (ImageRegressions,('test_provider_aware_budget_and_groq_compatibility','test_regeneration_attempt_limits_cooldown_and_concurrency')),
                (ImagePolicyPG,('test_provider_aware_budget_and_groq_compatibility','test_regeneration_attempt_limits_cooldown_and_concurrency')),
                (QuotaRecoveryPG,('test_claim_budget_revalidated_in_new_window_no_provider_permission','test_claim_does_not_charge_self_twice_or_repeat_cooldown','test_concurrent_reserve_and_claim_boundary_last_capacity')),
                (ImageRolloverPG,('test_image_claim_budget_rechecked_without_self_double_count','test_image_claim_new_capacity_exhausted_denied'))):
            suite.addTests(cls(n) for n in names)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(LocalEnabled))
        suite.addTests(AttemptLimitsPG(n) for n in AttemptLimitsPG.__dict__ if n.startswith('test_'))
    if '--extra-only' in sys.argv:
        suite=unittest.TestSuite(AttemptLimitsPG(n) for n in AttemptLimitsPG.__dict__ if n.startswith('test_'))
        suite.addTest(LocalEnabled('test_delayed_claim_rechecks_shared_rate_at_dispatch'))
    if '--campaign-only' in sys.argv:
        suite=unittest.TestSuite(LocalEnabled(n) for n in ('test_full_four_categories_and_regeneration_with_production_disabled',
            'test_executable_controller_all_steps_human_pauses_and_closed_replay'))
    def ids(s):
        for t in s:
            if isinstance(t,unittest.TestSuite):yield from ids(t)
            else:yield t.id()
    cases=list(ids(suite));out=ROOT/'.local-tmp/atelier-policy-readiness'
    prefix='enabled-pg-final-campaign' if '--campaign-only' in sys.argv else 'enabled-pg-extra' if '--extra-only' in sys.argv else 'enabled-pg-corrected' if '--corrected-only' in sys.argv else 'enabled-pg'
    with (out/(prefix+'-output.txt')).open('w',encoding='utf-8') as stream:
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    report=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),cases=cases,
        failed_cases=[t.id() for t,_ in result.failures+result.errors],guards=COUNTERS,real_provider_calls=0,external_socket_guard=True)
    (out/(prefix+'-result.json')).write_text(json.dumps(report,indent=2));print(json.dumps({k:v for k,v in report.items() if k!='cases'}))
    sys.exit(not result.wasSuccessful())

if __name__=='__main__':main()
