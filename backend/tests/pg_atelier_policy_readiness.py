"""Approval/window changes on existing guarded *_test schemas; no provider I/O."""
from datetime import timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
from pg_atelier_quota_recovery import QuotaRecoveryPG, ImageRegressions, upgrade0020
from pg_atelier_admission import policy, admission, ledger, Usage, Run, COUNTERS
from pg_atelier_flux_storage import image_policy
from test_atelier_policy_readiness import configuration
import sqlalchemy as sa


class PolicyApprovalPG(unittest.TestCase):
    setUp=QuotaRecoveryPG.setUp
    cleanup=QuotaRecoveryPG.cleanup
    requirements=QuotaRecoveryPG.requirements
    reserve=QuotaRecoveryPG.reserve
    signed=QuotaRecoveryPG.signed
    usage=QuotaRecoveryPG.usage
    get_run=QuotaRecoveryPG.get_run
    race=QuotaRecoveryPG.race
    at=QuotaRecoveryPG.at
    start=QuotaRecoveryPG.start
    response=QuotaRecoveryPG.response
    finish=QuotaRecoveryPG.finish
    totals=QuotaRecoveryPG.totals
    assert_http=QuotaRecoveryPG.assert_http

    def install(self,p): os.environ.update(configuration(p))

    def test_reservation_revalidates_current_approved_policy(self):
        self.install(policy(version='CHANGED'))
        self.assert_http(409,lambda:self.reserve())
        with self.factory() as db:self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(Usage)),0)

    def test_revoked_between_reserve_claim_never_grants_permission(self):
        r=self.reserve();signed=self.signed(r)
        os.environ['LUMIERE_ATELIER_GROQ_POLICY_REVOKED']='true'
        self.assert_http(503,lambda:ledger.claim(self.factory,signed,100,self.policy))
        self.assertEqual(self.usage(r).invocation_state,'not_attempted')

    def test_expiry_during_lock_wait_checked_using_database_clock(self):
        p=policy(valid_until=self.now+timedelta(seconds=10));self.install(p)
        r=self.reserve(policy=p);signed=self.signed(r)
        with self.at(self.now+timedelta(seconds=10)):
            self.assert_http(503,lambda:ledger.claim(self.factory,signed,100,p))
        self.assertEqual(self.usage(r).invocation_state,'not_attempted')

    def test_revocation_after_lock_acquisition_rechecked(self):
        r=self.reserve();signed=self.signed(r)
        def changed(db,provider,user):
            now=self.original_locks(db,provider,user)
            os.environ['LUMIERE_ATELIER_GROQ_POLICY_REVOKED']='true'
            return now
        with patch.object(admission,'locks',side_effect=changed):
            self.assert_http(503,lambda:ledger.claim(self.factory,signed,100,self.policy))

    def test_same_version_approval_expiry_digest_account_changes_deny_claim(self):
        r=self.reserve();signed=self.signed(r)
        for changes in ({'approved_by':'OTHER TEST OPERATOR'},{'valid_until':self.now+timedelta(days=1)},
                        {'evidence_sha256':'c'*64},{'allocation_id':'OTHER_TEST_ALLOCATION'}):
            self.install(policy(**changes))
            self.assert_http(409,lambda:ledger.claim(self.factory,signed,100,self.policy))
        self.assertEqual(self.usage(r).invocation_state,'not_attempted')

    def test_account_evidence_config_mismatch_at_reservation(self):
        for suffix in ('ALLOCATION_ID','EVIDENCE_SHA256'):
            with patch.dict(os.environ,{'LUMIERE_ATELIER_GROQ_'+suffix:'mismatched'}):
                self.assert_http(503,lambda:self.reserve())

    def test_disabled_generation_at_claim_never_grants_permission(self):
        r=self.reserve();signed=self.signed(r)
        os.environ['LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED']='false'
        self.assert_http(503,lambda:ledger.claim(self.factory,signed,100,self.policy))

    def test_policy_expired_revoked_after_dispatch_does_not_block_settlement(self):
        r=self.reserve();signed=self.signed(r);c=ledger.claim(self.factory,signed,100,self.policy)
        os.environ['LUMIERE_ATELIER_GROQ_POLICY_REVOKED']='true'
        self.install(policy(valid_until=self.now-timedelta(seconds=1)))
        os.environ['LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED']='false'
        ledger.observe(self.factory,signed,c['claim_token'],{'input_tokens':20,'output_tokens':10,'total_tokens':30})
        ledger.finish(self.factory,r['usage_id'],safe_error_code='validation_failed')
        self.assertEqual(self.usage(r).total_tokens,30)
        self.assertIsNotNone(self.usage(r).reservation_settled_at)
        self.assertEqual(self.usage(r).usage_details['approval'],admission.approval_snapshot(self.policy))

    def test_recovery_after_expired_policy_preserves_unknown_bound(self):
        r,signed=self.start(self.now-timedelta(seconds=120))
        with self.at(self.now-timedelta(seconds=119)):ledger.claim(self.factory,signed,100,self.policy)
        self.install(policy(valid_until=self.now-timedelta(seconds=1)))
        self.assertEqual(ledger.recover(self.factory),1)
        self.assertEqual(self.usage(r).invocation_state,'outcome_unknown')
        self.assertIsNone(self.usage(r).reservation_settled_at)
        self.assertEqual(self.totals(self.now+timedelta(days=10))[:2],(1,18000))

    def test_idempotent_reserved_replay_after_revocation_does_not_dispatch(self):
        r=self.reserve(key='same');os.environ['LUMIERE_ATELIER_GROQ_POLICY_REVOKED']='true'
        same=self.reserve(key='same');self.assertEqual(same['run_id'],r['run_id'])
        self.assertTrue(same['existing']);self.assertEqual(self.usage(r).invocation_state,'not_attempted')

    def test_concurrent_short_window_last_capacity_and_claim_self_exclusion(self):
        p=policy(short_window_budget={'calls':1,'tokens':18000});self.install(p)
        values=self.race(lambda i:self.reserve(user=i+1,policy=p))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        r=next(v for v in values if isinstance(v,dict));signed=self.signed(r)
        self.assertTrue(ledger.claim(self.factory,signed,100,p)['claimed'])

    def test_concurrent_claim_same_usage_remains_one_use(self):
        r=self.reserve();signed=self.signed(r)
        values=self.race(lambda _:ledger.claim(self.factory,signed,100,self.policy))
        self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.assertEqual(self.usage(r).invocation_state,'dispatch_claimed')

    def test_short_token_budget_independent_of_request_and_day_budget(self):
        p=policy(short_window_budget={'calls':10,'tokens':18000});self.install(p)
        r=self.reserve(policy=p);signed=self.signed(r);c=ledger.claim(self.factory,signed,100,p)
        ledger.observe(self.factory,signed,c['claim_token'],{'input_tokens':20,'output_tokens':10,'total_tokens':30})
        ledger.finish(self.factory,r['usage_id'],safe_error_code='validation_failed')
        self.assert_http(429,lambda:self.reserve(user=2,policy=p))

    def test_sliding_minute_guard_does_not_reset_at_epoch_boundary(self):
        p=policy(short_window_budget={'calls':1,'tokens':18000});self.install(p)
        with self.at(self.edge-timedelta(seconds=3)):
            r=self.reserve(policy=p);signed=self.signed(r);c=ledger.claim(self.factory,signed,100,p)
        self.response(signed,c,self.edge-timedelta(seconds=2));self.finish(r,self.edge-timedelta(seconds=1))
        with self.at(self.edge+timedelta(seconds=1)):
            self.assert_http(429,lambda:self.reserve(user=2,policy=p))
        with self.at(self.edge+timedelta(seconds=61)):
            self.assertFalse(self.reserve(user=2,policy=p)['existing'])

    def test_sliding_long_guard_independent_of_utc_day_reset(self):
        p=policy(long_window_budget={'calls':1,'tokens':18000});self.install(p)
        with self.at(self.edge-timedelta(seconds=3)):
            r=self.reserve(policy=p);signed=self.signed(r);c=ledger.claim(self.factory,signed,100,p)
        self.response(signed,c,self.edge-timedelta(seconds=2));self.finish(r,self.edge-timedelta(seconds=1))
        with self.at(self.edge+timedelta(seconds=100)):
            self.assert_http(429,lambda:self.reserve(user=2,policy=p))

    def test_unknown_bound_kept_in_both_windows_after_many_days(self):
        p=policy(short_window_budget={'calls':1,'tokens':18000});self.install(p)
        with self.at(self.edge-timedelta(seconds=3)):
            r=self.reserve(policy=p);signed=self.signed(r);ledger.claim(self.factory,signed,100,p)
        ledger.recover(self.factory)
        with self.at(self.edge+timedelta(days=10)):
            self.assert_http(429,lambda:self.reserve(user=2,policy=p))
        self.assertIsNone(self.usage(r).reservation_settled_at)

    def test_claim_revalidates_changed_short_window_cap(self):
        r=self.reserve();signed=self.signed(r)
        p=policy(short_window_budget={'calls':1,'tokens':18000});self.install(p)
        self.assert_http(409,lambda:ledger.claim(self.factory,signed,100,self.policy))
        self.assertEqual(self.usage(r).invocation_state,'not_attempted')

    def test_schema0020_no_new_migration_and_policy_snapshot_preserved(self):
        upgrade0020(self)
        r=self.reserve();signed=self.signed(r);ledger.claim(self.factory,signed,100,self.policy)
        row=self.usage(r)
        self.assertEqual(row.usage_details['policy_sha256'],admission.policy_fingerprint(self.policy))
        self.assertEqual(row.policy_version,self.policy.version)
        self.assertEqual(row.usage_details['approval'],admission.approval_snapshot(self.policy))


class ImagePolicyPG(ImageRegressions):
    def install(self,p):os.environ.update(configuration(p))

    def image_signed(self,r):
        with self.factory() as db:prompt=db.get(Run,r['run_id']).validated_prompt
        return ledger.bind_input(self.factory,r,{'prompt':prompt,'steps':4})

    def test_image_approval_expired_at_claim_and_neuron_hold(self):
        content=self.accepted()
        p=image_policy(valid_until=self.now+timedelta(seconds=10));self.install(p)
        r=admission.reserve_image(self.factory,p,1,content['design_id'],content['run_id'],'image')
        signed=self.image_signed(r)
        old=admission.locks
        def future(db,provider,user):old(db,provider,user);return self.now+timedelta(seconds=10)
        with patch.object(admission,'locks',side_effect=future),self.assertRaises(Exception) as caught:
            ledger.claim(self.factory,signed,100,p)
        self.assertEqual(caught.exception.status_code,503)
        with self.factory() as db:self.assertEqual(db.get(Usage,r['usage_id']).reservation_units['neurons'],60)

    def test_image_changed_allocation_evidence_denies_claim(self):
        content=self.accepted();r=self.image_reservation(content);signed=self.image_signed(r)
        for changes in ({'allocation_id':'OTHER_TEST_FLUX'},{'evidence_sha256':'c'*64}):
            self.install(image_policy(**changes))
            with self.assertRaises(Exception) as caught:ledger.claim(self.factory,signed,100,self.image_policy)
            self.assertEqual(caught.exception.status_code,409)

    def test_image_short_neuron_budget_independent_and_no_self_double_count(self):
        first=self.accepted();second=self.accepted(user=2)
        p=image_policy(short_window_budget={'calls':10,'neurons':Decimal('60')});self.install(p)
        r=admission.reserve_image(self.factory,p,1,first['design_id'],first['run_id'],'one')
        signed=self.image_signed(r);self.assertTrue(ledger.claim(self.factory,signed,100,p)['claimed'])
        with self.assertRaises(Exception) as caught:
            admission.reserve_image(self.factory,p,2,second['design_id'],second['run_id'],'two')
        self.assertEqual(caught.exception.status_code,429)

    def test_image_response_after_revocation_retains_bound_no_fake_billed_usage(self):
        content=self.accepted();r=self.image_reservation(content);signed=self.image_signed(r)
        c=ledger.claim(self.factory,signed,100,self.image_policy)
        os.environ['LUMIERE_ATELIER_CLOUDFLARE_POLICY_REVOKED']='true'
        ledger.observe(self.factory,signed,c['claim_token'],{})
        ledger.finish_image(self.factory,r['usage_id'],safe_error_code='storage_failed')
        with self.factory() as db:
            u=db.get(Usage,r['usage_id']);self.assertIsNone(u.reservation_settled_at)
            self.assertIsNone(u.actual_cost);self.assertIsNone(u.neurons)
            self.assertEqual(u.usage_details['approval'],admission.approval_snapshot(self.image_policy))


if __name__=='__main__':
    suite=unittest.TestSuite()
    focused='--claim-race-only' in sys.argv
    snapshot='--snapshot-only' in sys.argv
    if snapshot:
        suite.addTest(PolicyApprovalPG('test_schema0020_no_new_migration_and_policy_snapshot_preserved'))
        suite.addTest(PolicyApprovalPG('test_policy_expired_revoked_after_dispatch_does_not_block_settlement'))
        suite.addTest(ImagePolicyPG('test_image_response_after_revocation_retains_bound_no_fake_billed_usage'))
    elif focused:
        suite.addTest(PolicyApprovalPG('test_concurrent_claim_same_usage_remains_one_use'))
    else:
        for cls in (PolicyApprovalPG,ImagePolicyPG):
            suite.addTests(cls(name) for name in cls.__dict__ if name.startswith('test_'))
    cases=[t.id() for t in suite]
    result=unittest.TextTestRunner(stream=sys.stdout,verbosity=2).run(suite)
    report=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),cases=cases,
                failed_cases=[t.id() for t,_ in result.failures+result.errors],guards=COUNTERS,real_provider_calls=0)
    filename='pg-snapshot-result.json' if snapshot else 'pg-claim-race-result.json' if focused else 'pg-result.json'
    (ROOT/'.local-tmp/atelier-policy-readiness'/filename).write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='cases'}));sys.exit(not result.wasSuccessful())
