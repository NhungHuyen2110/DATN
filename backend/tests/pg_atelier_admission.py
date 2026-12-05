"""Committed PostgreSQL tests for persistence/admission; all transports are synthetic.

Each test owns one random schema on the designated restored *_test database.
Every physical connection verifies database, separate role, PostgreSQL17, schema
and schema owner before writes. No serving credentials/session/public schema.
No historical AI tests are discovered. Cleanup drops only the exact owned schema.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from threading import Barrier, Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'backend'), str(ROOT/'AI'), str(ROOT/'backend/tests'), str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false', POSTGRES_DB='unused', POSTGRES_PASSWORD='unused')
from app.core.database import Base, get_db
import app.models as models
from app.models import AtelierDesign as Design, AtelierGenerationRun as Run, AtelierAIUsage as Usage
from app.routers.password_reset import PasswordResetToken
from app.services import atelier_admission as admission, atelier_usage as ledger, atelier_persistence as persistence
from app.services import atelier_generation as generation, design_intent
from app.schemas.design_brief import normalize
from app.routers.atelier_generation import GenerateRequest
from shared.atelier_dispatch import METRICS, MODEL, canonical, digest
from pg_atelier_foundation import FoundationTests, check_expression_and_index_parity, NEW_TABLES

COUNTERS = {'verified_physical_connections':0, 'schemas_created':0, 'schemas_cleaned':0, 'simulated_provider_calls':0}
COUNT_LOCK = Lock()
RESULT = ROOT/'docs/ATELIER_DATABASE_FOUNDATION_RESULT.json'


def policy(**changes):
    values = dict(approved=True, atelier_allocation_with_external_headroom=True, version='SYNTHETIC_TEST_ONLY',
        approved_by='SYNTHETIC TEST OPERATOR', approved_at=datetime(2000,1,1,tzinfo=timezone.utc),
        valid_until=datetime(2100,1,1,tzinfo=timezone.utc), evidence_ref='synthetic://admission-fixture',
        evidence_sha256='a'*64, allocation_id='SYNTHETIC_GROQ', provider='groq', model=MODEL,
        short_window_seconds=60, short_window_budget={'calls':100,'tokens':1800000},
        long_window_seconds=86400, long_window_budget={'calls':100,'tokens':1800000},
        bound_method='approved_utf8_bytes_plus_overhead_v1', bound_evidence='synthetic-mock-transport-only',
        max_wire_bytes=16000, approved_overhead_tokens=1000, reservation_tokens=18000,
        global_budget={'calls':100,'tokens':1800000}, provider_budget={'calls':100,'tokens':1800000},
        account_budget={'calls':20,'tokens':360000}, global_concurrency=10, provider_concurrency=10, account_concurrency=1,
        rate_window_seconds=60, rate_max_requests=20, cooldown_seconds=0, window_seconds=86400, reservation_ttl_seconds=90)
    values.update(changes)
    return admission.Policy.model_validate(values)


def isolated_engine(url, schema, state):
    expected = os.environ['ATELIER_TEST_EXPECTED_DATABASE']
    expected_role = os.environ['ATELIER_TEST_EXPECTED_ROLE']
    protected = os.environ['ATELIER_PROTECTED_DATABASE']
    if (url.database != expected or not expected.endswith('_test') or expected == protected or
            url.username != expected_role or url.host != '127.0.0.1' or url.get_backend_name() != 'postgresql'):
        raise RuntimeError('Dedicated test database/credentials required')
    assert schema.startswith('atelier_admission_test_') and len(schema) == len('atelier_admission_test_')+32
    engine = sa.create_engine(url, poolclass=NullPool, connect_args={'connect_timeout':3,
        'options':'-c statement_timeout=20000 -c lock_timeout=5000'})
    @sa.event.listens_for(engine, 'connect')
    def verify_connection(dbapi, record):
        # These are identity reads and session settings, before any fixture DML/DDL.
        dbapi.autocommit = True
        with dbapi.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, current_setting('server_version_num')::int, (SELECT rolsuper FROM pg_roles WHERE rolname=current_user)")
            actual, role, version, superuser = cursor.fetchone()
            if (actual,role) != (expected,expected_role) or version//10000 != 17 or superuser:
                raise RuntimeError('Physical connection isolation check failed')
            cursor.execute("SELECT set_config('search_path', %s, false)", (schema + ', pg_catalog',))
            cursor.execute("SELECT current_schema(), (SELECT nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_namespace WHERE nspname=%s)", (schema,))
            active, owned = cursor.fetchone()
            if state['created'] and (active != schema or owned is not True):
                raise RuntimeError('Exact owned test schema required')
            if not state['created'] and (active != 'pg_catalog' or owned is not None):
                raise RuntimeError('Fresh schema required')
        dbapi.autocommit = False
        with COUNT_LOCK:
            COUNTERS['verified_physical_connections'] += 1
    return engine


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.schema = 'atelier_admission_test_' + uuid4().hex
        self.state = {'created':False}
        self.engine = isolated_engine(sa.engine.make_url(os.environ['ATELIER_TEST_DATABASE_URL']), self.schema, self.state)
        self.factory = sessionmaker(self.engine, expire_on_commit=False)
        self.addCleanup(self.cleanup)
        self.policy = policy()
        self.now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            conn.execute(sa.schema.CreateSchema(self.schema))
            # Existing model conventions supply dependency fixtures; only 0019 is migrated.
            Base.metadata.create_all(conn, tables=[t for t in Base.metadata.tables.values() if t.name not in NEW_TABLES])
            spec = importlib.util.spec_from_file_location('atelier_test_revision', ROOT/'backend/alembic/versions/20261203_0019_atelier_foundation.py')
            migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            self.migration = migration
        self.state['created'] = True
        self.engine.dialect.default_schema_name = self.schema
        COUNTERS['schemas_created'] += 1
        with self.factory.begin() as db:
            db.add_all([models.Role(id=1,name='customer'), models.Role(id=2,name='admin')]); db.flush()
            for ident in (1,2,3):
                db.add(models.User(id=ident, role_id=2 if ident==3 else 1, full_name='Synthetic',
                    email=f'test{ident}@example.invalid', password_hash='unused', is_active=True))
            for _, (model, label, relationship, expected) in design_intent.TAXONOMY.items():
                db.add_all([model(id=ident,name=name) for ident,name in expected.items()])
            db.flush()
            for ident in (1,2):
                db.add(models.UserSession(user_id=ident, token_hash=digest('cookie-'+str(ident)), expires_at=self.now+timedelta(days=1)))
                # auth uses a plain SHA256 token hash, not canonical JSON.
                from app.routers.auth import hash_session_token
                db.query(models.UserSession).filter_by(user_id=ident).update({'token_hash':hash_session_token('cookie-'+str(ident))})
                db.add(models.DesignIntent(user_id=ident, document=normalize({'category':'1','material':'1','ring-shape':'Trơn'}), revision=1))
        self.env = patch.dict(os.environ, {'LUMIERE_ATELIER_PERSISTENCE_ENABLED':'true',
            'LUMIERE_ATELIER_GROQ_ALLOCATION_ID':'SYNTHETIC_GROQ', 'LUMIERE_ATELIER_GROQ_EVIDENCE_SHA256':'a'*64,
            'LUMIERE_ATELIER_GROQ_POLICY_REVOKED':'false',
            'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'true', 'LUMIERE_ATELIER_ADMISSION_POLICY':self.policy.model_dump_json(),
            'LUMIERE_ATELIER_DISPATCH_SECRET':'SYNTHETIC-ONLY-DISPATCH-SECRET-00000001', 'LUMIERE_AI_DIAGNOSTICS_TOKEN':'SYNTHETIC-ONLY',
            'GROQ_API_KEY':'SYNTHETIC-PROVIDER-KEY-NEVER-SENT', 'LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED':'true'})
        self.env.start(); self.addCleanup(self.env.stop)

    def cleanup(self):
        if self.state['created']:
            with self.engine.begin() as conn:
                # Physical connection guard verifies DB/role/schema/owner again.
                conn.execute(sa.schema.DropSchema(self.schema, cascade=True))
                assert not conn.scalar(sa.text('SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname=:name)'), {'name':self.schema})
            self.state['created'] = False
            COUNTERS['schemas_cleaned'] += 1
        self.engine.dispose()

    def requirements(self):
        return {'intent':normalize({'category':'1','material':'1','ring-shape':'Trơn'}), 'intent_revision':1,'strategy':'hybrid','variation':0}

    def reserve(self, user=1, key=None, **kwargs):
        return admission.reserve(self.factory, kwargs.pop('policy',self.policy), user, key or uuid4().hex,
                                 kwargs.pop('revision',1), self.requirements(), kwargs.pop('strategy','hybrid'), kwargs.pop('variation',0))

    def signed(self, reserved):
        return ledger.bind_input(self.factory, reserved, {'synthetic':'bounded'})

    def usage(self, reserved):
        with self.factory() as db:
            return db.get(Usage, reserved['usage_id'])

    def race(self, function):
        barrier = Barrier(2)
        def call(i):
            barrier.wait(timeout=5)
            try:
                return function(i)
            except Exception as error:
                return error
        with ThreadPoolExecutor(max_workers=2) as workers:
            return list(workers.map(call, (0,1)))

    def test_01_last_slot_independent_committed_connections(self):
        p = policy(global_budget={'calls':1,'tokens':18000})
        with patch.dict(os.environ,{'LUMIERE_ATELIER_ADMISSION_POLICY':p.model_dump_json()}):
            values = self.race(lambda i:self.reserve(user=i+1,policy=p))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual([v.status_code for v in values if not isinstance(v,dict)],[429])
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(Usage)),1)

    def test_02_idempotency_same_and_different_payload(self):
        values = self.race(lambda i:self.reserve(key='same'))
        self.assertEqual({v['run_id'] for v in values}, {values[0]['run_id']})
        self.assertEqual(sum(v['existing'] for v in values),1)
        with self.assertRaises(Exception) as caught:
            self.reserve(key='same',variation=1)
        self.assertEqual(caught.exception.status_code,409)
        reserved = next(v for v in values if not v['existing'])
        ledger.finish(self.factory,reserved['usage_id'],safe_error_code='validation_failed')
        self.assertTrue(self.reserve(key='same')['existing'])

    def test_03_one_use_claim_race(self):
        reserved = self.reserve(); signed = self.signed(reserved)
        counter = []
        def invoke(i):
            claim = ledger.claim(self.factory,signed,100,self.policy)
            counter.append('SIMULATED_PROVIDER_INVOCATION')
            return claim
        values = self.race(invoke)
        self.assertEqual(len(counter),1)
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual(self.usage(reserved).invocation_state,'dispatch_claimed')

    def test_04_committed_reservation_survives_reconnect_restart(self):
        reserved = self.reserve()
        self.engine.dispose()
        restarted_factory = sessionmaker(self.engine)
        with restarted_factory() as db:
            self.assertEqual(db.get(Usage,reserved['usage_id']).reservation_units['tokens'],18000)
        self.assertTrue(self.reserve(key=self.get_run(reserved).idempotency_key)['existing'])

    def get_run(self, reserved):
        with self.factory() as db:
            return db.get(Run,reserved['run_id'])

    def test_05_crash_recovery_before_after_dispatch(self):
        past = self.now-timedelta(hours=2)
        original = admission.locks
        def past_lock(db, provider, user):
            original(db,provider,user)
            return past
        with patch.object(admission,'locks',side_effect=past_lock):
            before = self.reserve(user=1)
            after = self.reserve(user=2)
            signed = self.signed(after)
            ledger.claim(self.factory,signed,100,self.policy)
        self.assertEqual(ledger.recover(self.factory),2)
        self.assertIsNotNone(self.usage(before).reservation_settled_at)
        self.assertEqual(self.usage(before).invocation_state,'not_attempted')
        self.assertEqual(self.usage(after).invocation_state,'outcome_unknown')
        self.assertIsNone(self.usage(after).reservation_settled_at)
        self.assertEqual(self.get_run(after).status,'unknown')
        self.assertTrue(self.reserve(user=2,key=self.get_run(after).idempotency_key)['existing'])
        with self.assertRaises(Exception):
            ledger.claim(self.factory,signed,100,self.policy)

    def test_06_day_rollover_keeps_unresolved_hold(self):
        original = admission.locks
        def yesterday(db, provider, user):
            original(db,provider,user)
            return self.now-timedelta(days=1)
        with patch.object(admission,'locks',side_effect=yesterday):
            self.reserve()
        p=policy(global_budget={'calls':1,'tokens':18000})
        with patch.dict(os.environ,{'LUMIERE_ATELIER_ADMISSION_POLICY':p.model_dump_json()}),self.assertRaises(Exception) as caught:
            self.reserve(user=2,policy=p)
        self.assertEqual(caught.exception.status_code,429)

    def test_07_semantic_rejection_keeps_observed_usage(self):
        reserved = self.reserve(); signed = self.signed(reserved)
        claim = ledger.claim(self.factory,signed,100,self.policy)
        ledger.observe(self.factory,signed,claim['claim_token'],{'input_tokens':20,'output_tokens':10,'total_tokens':30},'actual-synthetic-provider-request')
        ledger.finish(self.factory,reserved['usage_id'],safe_error_code='validation_failed')
        row = self.usage(reserved)
        self.assertEqual((row.total_tokens,row.status,row.invocation_state),(30,'failed','response_received'))
        self.assertEqual(row.provider_request_id,'actual-synthetic-provider-request')
        self.assertIsNone(row.actual_cost)
        self.assertEqual(row.usage_basis['neurons'],'unknown')

    def test_08_finalize_failure_retains_ledger_no_redispatch(self):
        reserved = self.reserve(); signed = self.signed(reserved)
        claim = ledger.claim(self.factory,signed,100,self.policy)
        ledger.observe(self.factory,signed,claim['claim_token'],{'input_tokens':20,'output_tokens':10,'total_tokens':30})
        with patch.object(ledger,'digest',side_effect=RuntimeError('synthetic finalize failure')):
            with self.assertRaises(RuntimeError):
                ledger.finish(self.factory,reserved['usage_id'],proposal={'schema_version':'test','material':{'id':1},'gemstone':{'id':None}})
        self.assertEqual(self.usage(reserved).total_tokens,30)
        self.assertIsNone(self.usage(reserved).reservation_settled_at)
        with self.assertRaises(Exception):
            ledger.claim(self.factory,signed,100,self.policy)

    def test_09_owner_scope_and_archive_preserves_quota(self):
        reserved = self.reserve(); signed = self.signed(reserved)
        claim = ledger.claim(self.factory,signed,100,self.policy)
        ledger.observe(self.factory,signed,claim['claim_token'],{'input_tokens':20,'output_tokens':10,'total_tokens':30})
        ledger.finish(self.factory,reserved['usage_id'],safe_error_code='validation_failed')
        with self.factory.begin() as db:
            for function, ident in ((persistence.detail,reserved['design_id']),(persistence.run_state,reserved['run_id'])):
                with self.assertRaises(Exception) as caught:
                    function(db,2,ident)
                self.assertEqual(caught.exception.status_code,404)
            before = admission.totals(db,self.policy,self.now)
            design = db.get(Design,reserved['design_id']); design.status='archived'; design.archived_at=self.now
        with self.factory() as db:
            self.assertEqual(admission.totals(db,self.policy,self.now),before)
            self.assertEqual(before[:2],(1,30))

    def test_10_missing_usage_bound_exceeded_and_fail_closed(self):
        reserved = self.reserve(); signed = self.signed(reserved)
        claim = ledger.claim(self.factory,signed,100,self.policy)
        ledger.observe(self.factory,signed,claim['claim_token'],{})
        ledger.finish(self.factory,reserved['usage_id'],safe_error_code='provider_error')
        self.assertIsNone(self.usage(reserved).reservation_settled_at)
        with self.factory() as db:
            self.assertEqual(admission.totals(db,self.policy,self.now)[:2],(1,18000))
        second = self.reserve(user=2); second_signed = self.signed(second)
        second_claim = ledger.claim(self.factory,second_signed,100,self.policy)
        ledger.observe(self.factory,second_signed,second_claim['claim_token'],{'input_tokens':19000,'output_tokens':1,'total_tokens':19001})
        with self.assertRaises(Exception) as caught:
            self.reserve(user=1)
        self.assertEqual(caught.exception.status_code,503)
        with patch.dict(os.environ,{'LUMIERE_ATELIER_ADMISSION_POLICY':'{}'}):
            with self.assertRaises(Exception) as caught:
                admission.load_policy()
            self.assertEqual(caught.exception.status_code,503)

    def test_11_correction_and_model_migration_delta_parity(self):
        with self.engine.connect() as conn:
            # Include only the three-table delta; no full baseline audit.
            context = MigrationContext.configure(conn,opts={'compare_type':True,'compare_server_default':True,
                'include_object':lambda obj,name,kind,reflected,other: name in NEW_TABLES if kind=='table' else True})
            self.assertEqual(compare_metadata(context,Base.metadata),[])
            check_expression_and_index_parity(conn,Base.metadata)
            conn.rollback()
            for method in ('test_immutable_requirements_proposal_and_submission','test_orm_observes_database_owned_submission_history'):
                with conn.begin():
                    test = FoundationTests(method)
                    test.conn, test.models = conn, models
                    result = unittest.TestResult(); test.run(result)
                    self.assertTrue(result.wasSuccessful(),str(result.errors)+str(result.failures))
        # Reuse the successful-image fixture to submit with no invented estimate/official price.
        with self.engine.connect() as conn, conn.begin():
            test = FoundationTests(); test.conn, test.models=conn,models; test.setUp()
            try:
                design, root, image = test.ready_image()
                conn.execute(Design.__table__.update().where(Design.id==design).values(selected_generation_id=image,status='submitted',
                    submitted_at=self.now,submission_snapshot={'image':str(image),'estimate':None}))
                with self.factory() as db:
                    pass  # Separate committed-connection tests are above; this fixture is deliberately local.
                test.reject(Design.__table__.update().where(Design.id==design).values(status='approved'))
                with sa.orm.Session(bind=conn,join_transaction_mode='create_savepoint') as db:
                    with self.assertRaises(Exception) as caught:
                        persistence.approve_official_price(db,db.get(models.User,1),design,Decimal('100'),{'formula':'synthetic'})
                    self.assertEqual(caught.exception.status_code,403)
                    persistence.approve_official_price(db,db.get(models.User,3),design,Decimal('100'),{'formula':'synthetic'})
                    self.assertEqual(db.get(Design,design).status,'approved')
                    test.reject(Design.__table__.update().where(Design.id==design).values(confirmed_price_vnd=101))
            finally:
                test.doCleanups()

    def test_12_http_persistence_real_v5_mock_transport_and_observation(self):
        import httpx
        from fastapi import FastAPI, HTTPException
        from fastapi.testclient import TestClient
        import atelier_persistence as ai
        import atelier_generation as ai_generation
        import atelier_groq as groq
        from app.routers import atelier_persistence as routes
        app = FastAPI(); app.include_router(routes.router)
        sessions = []
        def database():
            with self.factory() as db:
                sessions.append(db)
                try:
                    yield db
                finally:
                    sessions.remove(db)
        app.dependency_overrides[get_db] = database
        ai_app = FastAPI(); ai_app.include_router(ai.router)
        client, ai_client = TestClient(app), TestClient(ai_app)
        self.addCleanup(client.close); self.addCleanup(ai_client.close)
        invalid_semantics = [False]
        invocations = []
        async def respond(request):
            # A real dispatched mock request; no SQL transaction spans this I/O.
            self.assertFalse(any(db.in_transaction() for db in sessions))
            COUNTERS['simulated_provider_calls'] += 1
            value = dict(design_name='Soft curves',description='A ring with soft curves.',visual_style='Soft curves and open space.',
                personalization_reason='Based on current requirements.', image_generation_prompt='Ring concept, soft curves, neutral background.')
            if invalid_semantics[0]:
                value['description'] = 'A gold bracelet with ruby.'
            return httpx.Response(200,headers={'x-request-id':'synthetic-actual-request-'+str(COUNTERS['simulated_provider_calls'])},
                json={'model':MODEL,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}],
                      'usage':{'prompt_tokens':200,'completion_tokens':100,'total_tokens':300}})
        def callback(path,payload):
            result = client.post('/internal/atelier/v1/'+path,json=payload,
                headers={'Authorization':'Bearer '+os.environ['LUMIERE_ATELIER_DISPATCH_SECRET']})
            if result.status_code != 200:
                raise RuntimeError('Synthetic callback rejected: '+str(result.status_code))
            return result.json()
        def ai_request(path,payload=None,scope=None):
            self.assertEqual(path,'persistent-generate')
            invocations.append(payload)
            result = ai_client.post('/internal/atelier/persistent-generate',json=payload,
                                    headers={'Authorization':'Bearer SYNTHETIC-ONLY'})
            if result.status_code != 200:
                raise HTTPException(result.status_code,'Synthetic AI rejection')
            return result.json()
        idle = SimpleNamespace(availability=lambda:{'busy':False})
        stubs = {'jewelry_agents.retrieval':SimpleNamespace(_model_warming=Event()),
            'shared.local_dialogue':SimpleNamespace(_gate=idle),'rag.natural_dialogue':SimpleNamespace(_gate=idle),
            'jewelry_agents.semantic_price_intent':SimpleNamespace(_GATE=idle)}
        with patch.object(persistence,'SessionLocal',self.factory), patch.object(routes,'SessionLocal',self.factory), \
             patch.object(generation,'ai_request',side_effect=ai_request), \
             patch.object(generation.rag,'fetch_sources',return_value=generation.rag.empty_sources('timeout')) as retrieval, \
             patch.object(ai,'callback',side_effect=callback), patch.object(ai_generation,'LIVE_GENERATION_VALIDATED',True), \
             patch.object(ai_generation,'_gate',SimpleNamespace(call=lambda f:f())), patch.dict(sys.modules,stubs), \
             patch.object(groq,'_client',side_effect=lambda:httpx.AsyncClient(transport=httpx.MockTransport(respond),trust_env=False)):
            body = {'expected_revision':1,'session_binding':design_intent.binding('cookie-1')}
            headers = {'Idempotency-Key':'http-success'}
            client.cookies.set('lumiere_session','cookie-1')
            self.assertEqual(client.post('/atelier/v1/designs',json={**body,'model':'arbitrary'},headers=headers).status_code,422)
            response = client.post('/atelier/v1/designs',json=body,headers=headers)
            self.assertEqual(response.status_code,202,response.text)
            state = response.json(); self.assertEqual(state['run']['status'],'succeeded')
            self.assertEqual(response.headers['cache-control'],'no-store, private')
            run_id, design_id = state['run']['id'], state['run']['design_id']
            detail = client.get('/atelier/v1/designs/'+design_id)
            self.assertEqual(detail.status_code,200)
            proposal = detail.json()['design']['proposal']
            self.assertEqual(proposal['persistence'],'postgresql')
            self.assertNotIn('session_binding',proposal)
            self.assertEqual(proposal['specifications']['customer_form']['category'],'1')
            retrieval_count, provider_count = retrieval.call_count, COUNTERS['simulated_provider_calls']
            self.assertEqual(client.post('/atelier/v1/designs',json=body,headers=headers).json()['run']['id'],run_id)
            self.assertEqual(retrieval.call_count,retrieval_count)
            self.assertEqual(COUNTERS['simulated_provider_calls'],provider_count)
            self.assertEqual(client.post('/atelier/v1/designs',json={**body,'variation':1},headers=headers).status_code,409)
            self.assertEqual(client.post('/internal/atelier/v1/claim',json={**{k:v for k,v in invocations[0].items() if k!='input'},'wire_bytes':100}).status_code,404)
            with self.factory() as db:
                row = db.scalar(sa.select(Usage).where(Usage.run_id==UUID(run_id)))
                self.assertEqual(row.total_tokens,300)
                self.assertIsNone(row.actual_cost)
                self.assertEqual(row.provider_request_id,'synthetic-actual-request-'+str(provider_count))
            client.cookies.set('lumiere_session','cookie-2')
            for path in ('/atelier/v1/designs/'+design_id,'/atelier/v1/runs/'+run_id):
                denied = client.get(path); self.assertEqual(denied.status_code,404)
                self.assertEqual(denied.headers['cache-control'],'no-store, private')
            client.cookies.set('lumiere_session','cookie-1')
            invalid_semantics[0] = True
            rejected = client.post('/atelier/v1/designs',json=body,headers={'Idempotency-Key':'http-semantic-rejection'})
            self.assertEqual(rejected.status_code,503)
            with self.factory() as db:
                failed = db.scalar(sa.select(Run).where(Run.idempotency_key=='http-semantic-rejection'))
                row = db.scalar(sa.select(Usage).where(Usage.run_id==failed.id))
                self.assertEqual((failed.status,row.total_tokens,row.invocation_state),('failed',300,'response_received'))
            count = COUNTERS['simulated_provider_calls']
            repeated = client.post('/atelier/v1/designs',json=body,headers={'Idempotency-Key':'http-semantic-rejection'})
            self.assertEqual(repeated.json()['run']['status'],'failed')
            self.assertEqual(COUNTERS['simulated_provider_calls'],count)
            invalid_semantics[0] = False
            original_finish, attempts = ledger.finish, []
            def fail_once(*args,**kwargs):
                attempts.append(1)
                if len(attempts)==1:
                    raise RuntimeError('Synthetic post-dispatch finalize failure')
                return original_finish(*args,**kwargs)
            with patch.object(ledger,'finish',side_effect=fail_once):
                failed_commit = client.post('/atelier/v1/designs',json=body,headers={'Idempotency-Key':'http-finalize-failure'})
            self.assertEqual(failed_commit.status_code,503)
            self.assertEqual(len(attempts),1)
            with self.factory() as db:
                pending = db.scalar(sa.select(Run).where(Run.idempotency_key=='http-finalize-failure'))
                held = db.scalar(sa.select(Usage).where(Usage.run_id==pending.id))
                self.assertEqual((pending.status,held.total_tokens),('running',300))
                self.assertIsNone(held.reservation_settled_at)
            count = COUNTERS['simulated_provider_calls']
            repeated = client.post('/atelier/v1/designs',json=body,headers={'Idempotency-Key':'http-finalize-failure'})
            self.assertEqual(repeated.json()['run']['status'],'running')
            self.assertEqual(COUNTERS['simulated_provider_calls'],count)

    def test_13_recover_observed_response_after_finalize_crash(self):
        original = admission.locks
        def past(db, provider, user):
            original(db,provider,user)
            return self.now-timedelta(hours=2)
        with patch.object(admission,'locks',side_effect=past):
            known = self.reserve(user=1); known_signed = self.signed(known)
            known_claim = ledger.claim(self.factory,known_signed,100,self.policy)
            missing = self.reserve(user=2); missing_signed = self.signed(missing)
            missing_claim = ledger.claim(self.factory,missing_signed,100,self.policy)
        ledger.observe(self.factory,known_signed,known_claim['claim_token'],{'input_tokens':5,'output_tokens':5,'total_tokens':10})
        ledger.observe(self.factory,missing_signed,missing_claim['claim_token'],{})
        self.assertEqual(ledger.recover(self.factory),2)
        self.assertEqual(self.get_run(known).safe_error_code,'storage_failed')
        self.assertIsNotNone(self.usage(known).reservation_settled_at)
        self.assertIsNone(self.usage(missing).reservation_settled_at)
        self.assertEqual(self.usage(missing).invocation_state,'response_received')

    def test_14_rate_cooldown_provider_capacity_and_ticket_authentication(self):
        reserved = self.reserve()
        signed = self.signed(reserved)
        forged = {**signed,'signature':'0'*64}
        with self.assertRaises(ValueError):
            ledger.claim(self.factory,forged,100,self.policy)
        p=policy(provider_concurrency=1)
        with patch.dict(os.environ,{'LUMIERE_ATELIER_ADMISSION_POLICY':p.model_dump_json()}),self.assertRaises(Exception) as caught:
            self.reserve(user=2,policy=p)
        self.assertEqual(caught.exception.status_code,429)
        ledger.finish(self.factory,reserved['usage_id'],safe_error_code='validation_failed')
        for p in (policy(cooldown_seconds=10),policy(rate_max_requests=1)):
            with patch.dict(os.environ,{'LUMIERE_ATELIER_ADMISSION_POLICY':p.model_dump_json()}),self.assertRaises(Exception) as caught:
                self.reserve(policy=p)
            self.assertEqual(caught.exception.status_code,429)
        with self.factory() as db:
            self.assertEqual(admission.totals(db,self.policy,self.now)[:2],(0,0))


def main():
    if not os.getenv('ATELIER_TEST_DATABASE_URL') or not os.getenv('ATELIER_TEST_EXPECTED_ROLE'):
        print('BLOCKED: explicitly verified test database/role required; no DB writes.')
        return 2
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(AdmissionTests))
    report = json.loads(RESULT.read_text(encoding='utf-8'))
    report['persistence_admission_checkpoint'] = {'tests_run':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),
        **COUNTERS, 'committed_fixtures':COUNTERS['schemas_created']>0,'independent_connections':result.wasSuccessful(),'database':os.environ['ATELIER_TEST_EXPECTED_DATABASE'],
        'provider_calls':0,'production_migration':'applied' if report.get('controlled_production_migration',{}).get('applied') else 'not_applied',
        'schema_cleanup_complete':COUNTERS['schemas_created']==COUNTERS['schemas_cleaned'],
        'source_sha256':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in (
            'backend/app/models/atelier.py','backend/alembic/versions/20261203_0019_atelier_foundation.py',
            'backend/app/services/atelier_admission.py','backend/app/services/atelier_usage.py','backend/app/services/atelier_persistence.py',
            'backend/app/routers/atelier_persistence.py','backend/app/main.py','shared/atelier_dispatch.py',
            'AI/atelier_persistence.py','AI/atelier_generation.py','AI/atelier_groq.py','AI/api.py')}}
    RESULT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report['persistence_admission_checkpoint']))
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__':
    sys.exit(main())
