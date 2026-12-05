"""Targeted rollover/recovery cases using existing guarded random-schema fixtures."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'backend/tests'), str(ROOT/'backend'), str(ROOT/'AI'), str(ROOT)]
from pg_atelier_admission import AdmissionTests, COUNTERS, admission, ledger, Usage, Run, Design, policy
from pg_atelier_flux_storage import ImageIntegrationTests, image_policy
from app.core.database import Base
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


def historical_dependencies(conn, **kwargs):
    cfg = Config(str(ROOT/'backend/alembic.ini'))
    cfg.set_main_option('script_location', str(ROOT/'backend/alembic'))
    cfg.attributes['connection'] = conn
    command.upgrade(cfg, '20261201_0018')


def setup0019(test):
    with patch.object(Base.metadata, 'create_all', side_effect=historical_dependencies):
        AdmissionTests.setUp(test)


def upgrade0020(test):
    spec = importlib.util.spec_from_file_location('quota_test_0020', ROOT/'backend/alembic/versions/20261203_0020_atelier_custom_orders.py')
    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
    with test.engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        migration.upgrade()


class QuotaRecoveryPG(unittest.TestCase):
    cleanup = AdmissionTests.cleanup
    requirements = AdmissionTests.requirements
    reserve = AdmissionTests.reserve
    signed = AdmissionTests.signed
    usage = AdmissionTests.usage
    get_run = AdmissionTests.get_run
    race = AdmissionTests.race

    def setUp(self):
        setup0019(self)
        # Stable synthetic UTC boundary independent of wall clock/timezone.
        self.edge = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)
        self.original_locks = admission.locks

    def at(self, when):
        def locked(db, provider, user):
            self.original_locks(db, provider, user)
            return when
        return patch.object(admission, 'locks', side_effect=locked)

    def totals(self, when, p=None):
        with self.factory() as db:
            return admission.totals(db, p or self.policy, when)

    def start(self, when=None, user=1):
        with self.at(when or self.edge-timedelta(seconds=10)):
            r = self.reserve(user=user)
            return r, self.signed(r)

    def response(self, signed, claim, when, metrics=None):
        with self.at(when):
            ledger.observe(self.factory, signed, claim['claim_token'],
                           metrics if metrics is not None else {'input_tokens':20,'output_tokens':10,'total_tokens':30})

    def finish(self, r, when):
        with self.at(when):
            ledger.finish(self.factory, r['usage_id'], safe_error_code='validation_failed')

    def assert_http(self, code, fn):
        with self.assertRaises(Exception) as caught:
            fn()
        self.assertEqual(caught.exception.status_code, code)

    def test_reserved_old_claim_new_charges_invocation_window_once(self):
        r, signed = self.start()
        with self.at(self.edge+timedelta(seconds=1)):
            claim = ledger.claim(self.factory, signed, 100, self.policy)
        self.response(signed, claim, self.edge+timedelta(seconds=2))
        self.finish(r, self.edge+timedelta(days=1))
        self.assertEqual(self.totals(self.edge-timedelta(seconds=1))[:2], (0,0))
        self.assertEqual(self.totals(self.edge+timedelta(seconds=3))[:2], (1,30))
        self.assertEqual(self.totals(self.edge+timedelta(days=1))[:2], (0,0))
        self.assertIsNotNone(self.usage(r).reservation_settled_at)

    def test_dispatch_old_late_settlement_preserves_old_usage(self):
        r, signed = self.start()
        with self.at(self.edge-timedelta(seconds=9)):
            claim = ledger.claim(self.factory, signed, 100, self.policy)
        self.response(signed, claim, self.edge-timedelta(seconds=8))
        self.finish(r, self.edge+timedelta(days=2))
        self.assertEqual(self.totals(self.edge-timedelta(seconds=1))[:2], (1,30))
        self.assertEqual(self.totals(self.edge+timedelta(seconds=1))[:2], (0,0))

    def test_response_interval_crossing_window_retains_bound_multiple_windows(self):
        r, signed = self.start()
        with self.at(self.edge-timedelta(seconds=1)):
            claim = ledger.claim(self.factory, signed, 100, self.policy)
        self.response(signed, claim, self.edge+timedelta(seconds=1))
        self.finish(r, self.edge+timedelta(seconds=2))
        self.assertIsNone(self.usage(r).reservation_settled_at)
        for days in (-1,0,1,10):
            self.assertEqual(self.totals(self.edge+timedelta(days=days,seconds=2))[:2], (1,18000))
        self.assertEqual(self.usage(r).total_tokens, 30)

    def test_unknown_and_unclaimed_outstanding_survive_rollovers(self):
        before, _ = self.start(user=1)
        after, signed = self.start(user=2)
        with self.at(self.edge-timedelta(seconds=1)):
            ledger.claim(self.factory, signed, 100, self.policy)
        self.assertEqual(self.totals(self.edge+timedelta(days=20))[:2], (2,36000))
        self.assertEqual(ledger.recover(self.factory), 2)
        self.assertIsNotNone(self.usage(before).reservation_settled_at)
        self.assertIsNone(self.usage(after).reservation_settled_at)
        self.assertEqual(self.totals(self.edge+timedelta(days=20))[:2], (1,18000))

    def test_claim_budget_revalidated_in_new_window_no_provider_permission(self):
        # A settled invocation in the next window consumes capacity after reserve.
        with self.at(self.edge-timedelta(seconds=10)):
            p = policy(global_budget={'calls':1,'tokens':18000})
            os.environ['LUMIERE_ATELIER_ADMISSION_POLICY']=p.model_dump_json()
            r = self.reserve(policy=p); signed = self.signed(r)
        os.environ['LUMIERE_ATELIER_ADMISSION_POLICY']=self.policy.model_dump_json()
        other, other_signed = self.start(self.edge+timedelta(seconds=1), user=2)
        with self.at(self.edge+timedelta(seconds=2)):
            c = ledger.claim(self.factory, other_signed, 100, self.policy)
        self.response(other_signed, c, self.edge+timedelta(seconds=3))
        self.finish(other, self.edge+timedelta(seconds=4))
        os.environ['LUMIERE_ATELIER_ADMISSION_POLICY']=p.model_dump_json()
        with self.at(self.edge+timedelta(seconds=5)):
            self.assert_http(429, lambda: ledger.claim(self.factory, signed, 100, p))
        self.assertEqual(self.usage(r).invocation_state, 'not_attempted')

    def test_same_version_policy_change_rejected_without_consuming_claim(self):
        r, signed = self.start()
        with self.at(self.edge):
            self.assert_http(409, lambda: ledger.claim(self.factory, signed, 100, policy(global_concurrency=2)))
            self.assert_http(409, lambda: ledger.claim(self.factory, signed, 100, policy(version='NEW')))
        self.assertEqual(self.usage(r).invocation_state, 'not_attempted')

    def test_claim_does_not_charge_self_twice_or_repeat_cooldown(self):
        p = policy(global_budget={'calls':1,'tokens':18000}, rate_max_requests=1, cooldown_seconds=60)
        os.environ['LUMIERE_ATELIER_ADMISSION_POLICY']=p.model_dump_json()
        with self.at(self.edge-timedelta(seconds=10)):
            r=self.reserve(policy=p); signed=self.signed(r)
        with self.at(self.edge):
            self.assertTrue(ledger.claim(self.factory,signed,100,p)['claimed'])
        self.assertEqual(self.totals(self.edge,p)[:2], (1,18000))

    def test_concurrent_reserve_and_claim_boundary_last_capacity(self):
        p = policy(global_budget={'calls':1,'tokens':18000})
        os.environ['LUMIERE_ATELIER_ADMISSION_POLICY']=p.model_dump_json()
        with self.at(self.edge-timedelta(seconds=10)):
            r=self.reserve(policy=p); signed=self.signed(r)
        with self.at(self.edge):
            values=self.race(lambda i: ledger.claim(self.factory,signed,100,p) if i==0 else self.reserve(user=2,policy=p))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual(self.usage(r).invocation_state,'dispatch_claimed')
        self.assertEqual(self.totals(self.edge,p)[:2],(1,18000))

    def test_duplicate_observation_preserves_first_receipt_and_metrics(self):
        r,signed=self.start(self.edge+timedelta(seconds=1))
        with self.at(self.edge+timedelta(seconds=2)): c=ledger.claim(self.factory,signed,100,self.policy)
        self.response(signed,c,self.edge+timedelta(seconds=3))
        original=self.usage(r).usage_details['response_observed_at_us']
        self.response(signed,c,self.edge+timedelta(days=1))
        self.assertEqual(self.usage(r).usage_details['response_observed_at_us'],original)
        with self.assertRaises(Exception):
            self.response(signed,c,self.edge+timedelta(days=1),{'total_tokens':31})
        self.assertEqual(self.usage(r).total_tokens,30)

    def test_legacy_immutable_settlement_without_receipt_is_not_lost(self):
        r,signed=self.start()
        with self.at(self.edge-timedelta(seconds=9)): c=ledger.claim(self.factory,signed,100,self.policy)
        self.response(signed,c,self.edge-timedelta(seconds=8))
        # Reproduce a historical valid settlement, without forging timing data.
        with self.factory.begin() as db:
            u=db.get(Usage,r['usage_id']); details=dict(u.usage_details)
            del details['response_observed_at_us'];u.usage_details=details
            u.status='failed';u.finished_at=self.edge;u.reservation_settled_at=self.edge
        self.assertEqual(self.totals(self.edge+timedelta(days=10))[:2],(1,30))
        with self.factory.begin() as db, self.assertRaises(Exception):
            db.get(Usage,r['usage_id']).usage_details={'response_observed_at_us':1}; db.flush()

    def test_recovery_concurrent_idempotent_and_bounded(self):
        self.start(user=1)
        results=self.race(lambda _: ledger.recover(self.factory,limit=1))
        self.assertEqual(sum(results),1)
        self.start(user=1);self.start(user=2)
        self.assertEqual(ledger.recover(self.factory,limit=1),1)
        self.assertEqual(ledger.recover(self.factory,limit=1),1)
        self.assertEqual(ledger.recover(self.factory),0)

    def test_recovery_preserves_terminal_missing_usage(self):
        r,signed=self.start()
        with self.at(self.edge-timedelta(seconds=9)): c=ledger.claim(self.factory,signed,100,self.policy)
        self.response(signed,c,self.edge-timedelta(seconds=8),{})
        self.finish(r,self.edge)
        before=self.usage(r)
        self.assertEqual(ledger.recover(self.factory),0)
        after=self.usage(r)
        self.assertEqual((after.status,after.finished_at),(before.status,before.finished_at))
        self.assertIsNone(after.reservation_settled_at)
        self.assertEqual(self.totals(self.edge+timedelta(days=10))[:2],(1,18000))

    def test_recovery_durable_response_finalizes_failure_only(self):
        r,signed=self.start()
        with self.at(self.edge-timedelta(seconds=9)): c=ledger.claim(self.factory,signed,100,self.policy)
        self.response(signed,c,self.edge-timedelta(seconds=8))
        self.assertEqual(ledger.recover(self.factory),1)
        self.assertEqual(self.get_run(r).status,'failed')
        self.assertEqual(self.get_run(r).safe_error_code,'storage_failed')
        self.assertIsNotNone(self.usage(r).reservation_settled_at)
        self.assertEqual(ledger.recover(self.factory),0)

    def test_recovery_terminal_race_cannot_rewrite_success_or_failure(self):
        r,signed=self.start()
        with self.at(self.edge-timedelta(seconds=9)): c=ledger.claim(self.factory,signed,100,self.policy)
        self.response(signed,c,self.edge-timedelta(seconds=8),{})
        original=ledger.locked
        def terminal_before_lock(db, ident):
            with patch.object(ledger,'locked',side_effect=original):
                self.finish(r,self.edge)
            return original(db,ident)
        with patch.object(ledger,'locked',side_effect=terminal_before_lock):
            self.assertEqual(ledger.recover(self.factory),0)
        self.assertEqual(self.get_run(r).safe_error_code,'validation_failed')

    def test_recovery_no_mutation_when_disabled_callback(self):
        r,_=self.start()
        self.assertEqual(ledger.recover(self.factory,allowed=lambda:False),0)
        self.assertEqual(self.get_run(r).status,'reserved')

    def test_recovery_time_budget_stops_before_next_transaction(self):
        r,_=self.start()
        with patch.object(ledger.time,'monotonic',side_effect=[0,2]):
            self.assertEqual(ledger.recover(self.factory,time_budget_seconds=1),0)
        self.assertEqual(self.get_run(r).status,'reserved')

    def test_recovery_disable_while_waiting_for_locks_prevents_mutation(self):
        r,_=self.start()
        allowed=iter([True,True,False])
        self.assertEqual(ledger.recover(self.factory,allowed=lambda:next(allowed)),0)
        self.assertEqual(self.get_run(r).status,'reserved')

    def test_schema0020_compatible_and_cost_neuron_token_units_separate(self):
        upgrade0020(self)
        r,signed=self.start(self.edge+timedelta(seconds=1))
        with self.at(self.edge+timedelta(seconds=2)): c=ledger.claim(self.factory,signed,100,self.policy)
        self.response(signed,c,self.edge+timedelta(seconds=3))
        self.finish(r,self.edge+timedelta(days=1))
        self.assertEqual(self.totals(self.edge)[:2],(1,30))
        with self.factory() as db:
            u=db.get(Usage,r['usage_id'])
            self.assertIsNone(u.neurons);self.assertIsNone(u.actual_cost);self.assertIsNone(u.estimated_cost)

    def test_cost_reservation_without_currency_budget_fails_closed(self):
        # Existing schema allows cost units; current policy cannot bound them.
        # Only insert an independent valid reservation; never rewrite units.
        r,_=self.start()
        with self.factory.begin() as db:
            u=db.get(Usage,r['usage_id'])
            run=db.get(Run,r['run_id'])
            from uuid import uuid4
            second=Run(id=uuid4(),design_id=run.design_id,user_id=run.user_id,kind='content',
                operation='content_generate',version=2,idempotency_key='cost-only',
                request_sha256='a'*64,status='reserved',processing_stage='reservation',stage_updated_at=self.edge)
            # Avoid another active run on a design: cancel the first safely.
            u.status='cancelled';u.finished_at=self.edge;u.reservation_settled_at=self.edge
            run.status='cancelled';run.processing_stage='cancelled';run.finished_at=self.edge
            db.flush()
            db.add(second);db.flush()
            db.add(Usage(run_id=second.id,design_id=run.design_id,user_id=1,provider='groq',model=self.policy.model,
                reservation_units={'calls':1,'tokens':18000,'cost':1},cost_currency='USD',
                reservation_basis='SYNTHETIC_COST_BOUND',policy_version='SYNTHETIC',
                quota_window_start=self.edge,quota_window_end=self.edge+timedelta(days=1),
                reserved_at=self.edge,reservation_expires_at=self.edge+timedelta(seconds=90),
                usage_basis={k:'unknown' for k in ('input_tokens','output_tokens','total_tokens','reasoning_tokens','neurons')}))
        with self.factory() as db:
            self.assert_http(503,lambda:admission.check_capacity(db,self.policy,2,self.edge))


class AdmissionRegressions(AdmissionTests):
    def setUp(self):
        setup0019(self)
        upgrade0020(self)  # Latest source Order/OrderItem models require 0020.


class ImageRegressions(ImageIntegrationTests):
    def setUp(self):
        with patch.object(Base.metadata,'create_all',side_effect=historical_dependencies):
            super().setUp()
        upgrade0020(self)


class ImageRolloverPG(ImageRegressions):
    at=QuotaRecoveryPG.at

    def setUp(self):
        super().setUp()
        self.edge=datetime(2026,12,3,0,0,tzinfo=timezone.utc)
        self.original_locks=admission.locks

    def test_image_reserve_old_claim_new_bound_not_webp_estimate(self):
        with self.at(self.edge-timedelta(seconds=20)):
            content=self.accepted()
        with self.at(self.edge-timedelta(seconds=5)):
            r=self.image_reservation(content)
            signed=ledger.bind_input(self.factory,r,{'prompt':self.prompt(r),'steps':4})
        with self.at(self.edge+timedelta(seconds=1)):
            claim=ledger.claim(self.factory,signed,100,self.image_policy)
        with self.at(self.edge+timedelta(seconds=2)):
            ledger.observe(self.factory,signed,claim['claim_token'],{})
            ledger.finish_image(self.factory,r['usage_id'],safe_error_code='storage_failed')
        with self.factory() as db:
            u=db.get(Usage,r['usage_id'])
            self.assertIsNone(u.reservation_settled_at);self.assertEqual(u.reservation_units['neurons'],60)
            self.assertIsNone(u.actual_cost)
            for days in (0,1,20):
                self.assert_http_capacity(db,self.edge+timedelta(days=days))

    def prompt(self,r):
        with self.factory() as db:return db.get(Run,r['run_id']).validated_prompt

    def assert_http_capacity(self,db,now):
        p=image_policy(global_budget={'calls':1,'neurons':Decimal('60')})
        with self.assertRaises(Exception) as caught: admission.check_image_capacity(db,p,2,now)
        self.assertEqual(caught.exception.status_code,429)

    def test_image_policy_change_claim_denied_same_version(self):
        content=self.accepted();r=self.image_reservation(content)
        signed=ledger.bind_input(self.factory,r,{'prompt':self.prompt(r),'steps':4})
        with self.assertRaises(Exception) as caught:
            ledger.claim(self.factory,signed,100,image_policy(per_design_limit=1))
        self.assertEqual(caught.exception.status_code,409)

    def test_image_claim_budget_rechecked_without_self_double_count(self):
        content=self.accepted()
        p=image_policy(global_budget={'calls':1,'neurons':Decimal('60')},rate_max_requests=2)
        os.environ['LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY']=p.model_dump_json()
        r=admission.reserve_image(self.factory,p,1,content['design_id'],content['run_id'],'one')
        signed=ledger.bind_input(self.factory,r,{'prompt':self.prompt(r),'steps':4})
        self.assertTrue(ledger.claim(self.factory,signed,100,p)['claimed'])

    def test_image_claim_new_capacity_exhausted_denied(self):
        first=self.accepted();second=self.accepted(user=2)
        p=image_policy(global_budget={'calls':1,'neurons':Decimal('60')})
        os.environ['LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY']=p.model_dump_json()
        r=admission.reserve_image(self.factory,p,1,first['design_id'],first['run_id'],'first')
        signed=ledger.bind_input(self.factory,r,{'prompt':self.prompt(r),'steps':4})
        os.environ['LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY']=self.image_policy.model_dump_json()
        other=admission.reserve_image(self.factory,self.image_policy,2,second['design_id'],second['run_id'],'second')
        other_signed=ledger.bind_input(self.factory,other,{'prompt':self.prompt(other),'steps':4})
        c=ledger.claim(self.factory,other_signed,100,self.image_policy)
        ledger.observe(self.factory,other_signed,c['claim_token'],{})
        ledger.finish_image(self.factory,other['usage_id'],safe_error_code='storage_failed')
        os.environ['LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY']=p.model_dump_json()
        with self.assertRaises(Exception) as caught:ledger.claim(self.factory,signed,100,p)
        self.assertEqual(caught.exception.status_code,429)
        with self.factory() as db:self.assertEqual(db.get(Usage,r['usage_id']).invocation_state,'not_attempted')


if __name__ == '__main__':
    suite=unittest.TestSuite()
    for cls in (QuotaRecoveryPG,AdmissionRegressions,ImageRegressions):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    suite.addTests(ImageRolloverPG(name) for name in ImageRolloverPG.__dict__ if name.startswith('test_'))
    def ids(tests):
        for t in tests:
            if isinstance(t,unittest.TestSuite): yield from ids(t)
            else: yield t.id()
    cases=list(ids(suite))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    report=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),guards=COUNTERS,
                cases=cases,failed_cases=[t.id() for t,_ in result.failures+result.errors],real_provider_calls=0)
    (ROOT/'.local-tmp/atelier-quota-recovery/pg-result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    sys.exit(not result.wasSuccessful())
