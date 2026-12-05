"""New admission and integrated compatibility checks. Mock HTTP, no serving DB."""
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from shared.atelier_acceptance import Admission, AdmissionDenied, PipelineLatch, PREFIX, scope_tag
import atelier_generation as ai
import atelier_groq as groq
from shared.retrieval_limits import SourceGate
import test_atelier_groq_pipeline as pipeline

RUN = 'a' * 32
SCOPE = 'b' * 64


def seed(directory, now=1000):
    state = dict(v=1, run=RUN, created=now, expires=now + 900,
                 last_seen=now, used=0, pending=None, closed=False)
    (Path(directory) / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    return state


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = 1000
        self.state = seed(self.root)
        self.admission = Admission(self.root, clock=lambda: self.now)
        p = patch.dict(os.environ, {PREFIX + 'ENABLED': '1', PREFIX + 'SCOPE': SCOPE, PREFIX + 'RUN': RUN}, clear=True)
        p.start(); self.addCleanup(p.stop)

    def read(self):
        return json.loads((self.root / 'state.json').read_text())

    def test_default_deny_wrong_customer_session_and_run(self):
        for scope in [None, '', 'c' * 64, SCOPE[:-1], '\u2022' * 64]:
            self.assertFalse(self.admission.available(scope))
            with self.assertRaises(AdmissionDenied): self.admission.begin(scope)
        for key, value in [(PREFIX + 'ENABLED', '0'), (PREFIX + 'RUN', 'c' * 32)]:
            with patch.dict(os.environ, {key: value}):
                self.assertFalse(self.admission.available(SCOPE))
        self.assertEqual(self.read()['used'], 0)

    def test_exact_four_attempts_and_completed_restart_retains_spent_budget(self):
        for used in range(1, 5):
            # New object simulates a fresh worker process between COMPLETED trials.
            gate = Admission(self.root, clock=lambda: self.now)
            ticket = gate.begin(SCOPE)
            self.assertEqual(self.read()['used'], used)
            gate.finish(SCOPE, ticket, True)
        restarted = Admission(self.root, clock=lambda: self.now)
        self.assertFalse(restarted.available(SCOPE))
        with self.assertRaises(AdmissionDenied): restarted.begin(SCOPE)
        self.assertTrue(self.read()['closed'])

    def test_multiple_allowlisted_sessions_share_one_total_budget(self):
        tags = [str(index) * 64 for index in range(1, 5)]
        with patch.dict(os.environ, {PREFIX + 'SCOPE': ','.join(tags)}):
            for tag in tags:
                ticket = self.admission.begin(tag)
                self.admission.finish(tag, ticket, True)
            for tag in tags:
                self.assertFalse(self.admission.available(tag))
                with self.assertRaises(AdmissionDenied): self.admission.begin(tag)
        self.assertEqual(self.read()['used'], 4)

    def test_pending_restart_never_releases_lease_or_replenishes(self):
        ticket = self.admission.begin(SCOPE)
        restarted = Admission(self.root, clock=lambda: self.now)
        self.assertFalse(restarted.available(SCOPE))
        with self.assertRaises(AdmissionDenied): restarted.finish(SCOPE, ticket, True)
        with self.assertRaises(AdmissionDenied): restarted.begin(SCOPE)
        self.assertEqual(self.read()['used'], 1)

    def test_concurrent_and_cross_instance_admission_is_nonblocking(self):
        ready = threading.Barrier(3)
        results = []
        def attempt():
            ready.wait()
            try: results.append(Admission(self.root, clock=lambda: self.now).begin(SCOPE))
            except AdmissionDenied: results.append(None)
        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads: thread.start()
        ready.wait()
        for thread in threads: thread.join(2); self.assertFalse(thread.is_alive())
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(self.read()['used'], 1)

    def test_expiry_kill_and_clock_rollback_are_permanent(self):
        for fault in ['expiry', 'kill', 'rollback']:
            with self.subTest(fault=fault):
                seed(self.root); self.now = 1000
                if fault == 'expiry': self.now = 1900
                if fault == 'rollback': self.now = 999
                if fault == 'kill': (self.root / 'KILL').touch()
                self.assertFalse(self.admission.available(SCOPE))
                self.now = 1000
                (self.root / 'KILL').unlink(missing_ok=True)
                self.assertFalse(self.admission.available(SCOPE))
                self.assertTrue(self.read()['closed'])

    def test_failure_is_counted_and_closes_even_after_late_success(self):
        ticket = self.admission.begin(SCOPE)
        self.admission.finish(SCOPE, ticket, False)
        with self.assertRaises(AdmissionDenied): self.admission.finish(SCOPE, ticket, True)
        self.assertEqual(self.read()['used'], 1)
        self.assertFalse(self.admission.available(SCOPE))

    def test_missing_corrupt_oversized_and_interrupted_state_fail_closed(self):
        for data in [None, b'{', b'x' * 513, b'{"v":1,"v":1}', b'[]']:
            with self.subTest(data=data):
                path = self.root / 'state.json'
                if data is None: path.unlink(missing_ok=True)
                else: path.write_bytes(data)
                self.assertFalse(self.admission.available(SCOPE))
                with self.assertRaises(AdmissionDenied): self.admission.begin(SCOPE)
        seed(self.root); (self.root / 'state.next').write_bytes(b'incomplete')
        self.assertFalse(self.admission.available(SCOPE))

    def test_disk_write_failure_prevents_provider_admission(self):
        with patch.object(self.admission, '_write', side_effect=OSError('synthetic disk full')):
            with self.assertRaises(AdmissionDenied): self.admission.begin(SCOPE)
        self.assertEqual(self.read()['used'], 0)

    def test_state_has_only_bounded_operational_metadata(self):
        ticket = self.admission.begin(SCOPE)
        self.admission.finish(SCOPE, ticket, True)
        raw = (self.root / 'state.json').read_bytes()
        self.assertLessEqual(len(raw), 512)
        self.assertEqual(set(self.read()), set(self.state))
        self.assertNotIn(SCOPE.encode(), raw)

    def test_attestation_changes_for_customer_session_or_key(self):
        tag = scope_tag('synthetic-service-key', 11, 'c' * 64)
        for args in [('synthetic-service-key', 12, 'c' * 64),
                     ('synthetic-service-key', 11, 'd' * 64), ('other-key', 11, 'c' * 64)]:
            self.assertNotEqual(tag, scope_tag(*args))
        self.assertEqual(scope_tag('', 11, 'c' * 64), '')

    def test_business_pending_marker_survives_restart_and_failure(self):
        path = self.root / 'business.pending'
        latch = PipelineLatch(path); latch.begin()
        with self.assertRaises(AdmissionDenied): PipelineLatch(path).begin()
        latch.complete(); PipelineLatch(path).begin()
        self.assertLess(path.stat().st_size, 64)


class AcceptancePipelineTests(pipeline.GroqPipelineTests):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        seed(self.root)
        self.scope = scope_tag('synthetic-internal-token', self.user.id, self.request.session_binding)
        self.admission = Admission(self.root, clock=lambda: 1000)
        self.business_pending = self.root / 'business.pending'
        for item in [patch.dict(os.environ, {PREFIX + 'ENABLED': '1', PREFIX + 'SCOPE': self.scope, PREFIX + 'RUN': RUN}),
                     patch.object(ai, 'LIVE_GENERATION_VALIDATED', False),
                     patch.object(ai, '_admission', self.admission),
                     patch('shared.atelier_acceptance.PipelineLatch', side_effect=lambda: PipelineLatch(self.business_pending))]:
            item.start(); self.addCleanup(item.stop)

    def state(self):
        return json.loads((self.root / 'state.json').read_text())

    def test_controlled_four_categories_final_proposals_and_cap(self):
        # Reuse recorded drafts only offline; no live evidence or preferences are fabricated.
        for category, index in enumerate([0, 1, 3, 2], 1):
            self.use_case(index)
            proposal = self.create()
            self.assertEqual(proposal['category_id'], category)
            self.assertEqual(proposal['personalization']['classification'], 'grounded_requirements_not_human_relevance')
            self.assertNotIn('_acceptance_ticket', json.dumps(proposal))
            self.assertFalse(self.business_pending.exists())
        self.assertEqual(len(self.payloads), 4)
        self.assertTrue(self.state()['closed'])
        with self.assertRaises(HTTPException): self.create()
        self.assertEqual(len(self.payloads), 4)

    def test_private_authorization_and_wrong_authenticated_customer_session_denied(self):
        body = pipeline.fixtures.MANIFEST['cases'][0]['input']
        for headers in [{}, {'Authorization': 'Bearer wrong'}, {'X-Atelier-Acceptance-Scope': self.scope}]:
            self.assertEqual(self.client.post('/internal/atelier/generate', json=body, headers=headers).status_code, 404)
            self.assertEqual(self.client.post('/internal/atelier/acceptance-finish', json={'accepted': False}, headers=headers).status_code, 404)
        for fault in ['customer', 'session']:
            with self.subTest(fault=fault):
                self.user.id = 12 if fault == 'customer' else 11
                self.cookie = 'other-synthetic-cookie' if fault == 'session' else 'synthetic-private-cookie'
                self.request.session_binding = self.ns['design_intent'].binding(self.cookie)
                with self.assertRaises(HTTPException): self.create()
        self.assertEqual(self.state()['used'], 0); self.assertEqual(self.payloads, [])

    def test_unscoped_schema_stays_disabled_while_synthetic_request_allowed(self):
        headers = {'Authorization': 'Bearer synthetic-internal-token'}
        self.assertFalse(self.client.get('/internal/atelier/generation-status', headers=headers).json()['generation_enabled'])
        self.assertEqual(self.payloads, [])
        self.assertTrue(self.admission.available(self.scope))

    def test_failed_provider_counts_once_closes_and_never_retries(self):
        self.status = 429
        with self.assertRaises(HTTPException): self.create()
        self.assertEqual(self.state()['used'], 1); self.assertTrue(self.state()['closed'])
        self.assertTrue(self.business_pending.exists())
        with self.assertRaises(HTTPException): self.create()
        self.assertEqual(len(self.payloads), 1)

    def test_total_timeout_counts_and_late_result_cannot_reopen(self):
        with patch.object(groq, '_post', side_effect=TimeoutError('synthetic timeout')) as post:
            with self.assertRaises(HTTPException): self.create()
            self.assertEqual(post.call_count, 1)
        self.assertEqual(self.state()['used'], 1); self.assertTrue(self.state()['closed'])
        self.assertFalse(self.admission.available(self.scope))

    def test_source_timeout_discards_late_success_and_remains_closed(self):
        short = SourceGate('acceptance-short-timeout', timeout=.03, cooldown=0)
        entered, release = threading.Event(), threading.Event()
        self.hold = release; self.on_provider = entered.set
        try:
            with patch.object(ai, '_gate', short):
                with self.assertRaises(HTTPException): self.create()
                self.assertTrue(entered.is_set()); self.assertEqual(len(self.payloads), 1)
                self.assertTrue(self.state()['closed']); self.assertEqual(self.state()['used'], 1)
                release.set(); short._future.result(timeout=2)
                self.assertFalse(self.admission.available(self.scope))
                with self.assertRaises(HTTPException): self.create()
                self.assertEqual(len(self.payloads), 1)
        finally:
            release.set(); short.close()

    def test_backend_freshness_failure_closes_after_one_provider_attempt(self):
        self.on_provider = lambda: self.context['long_term_preference_profile'].update(changed=True)
        with self.assertRaises(HTTPException) as caught: self.create()
        self.assertEqual(caught.exception.status_code, 409)
        self.assertTrue(self.state()['closed']); self.assertEqual(self.state()['used'], 1)

    def test_existing_late_session_brief_profile_catalog_taxonomy_and_ttl_checks(self):
        for fault in ['brief', 'profile', 'session', 'catalog', 'taxonomy', 'ttl']:
            with self.subTest(fault=fault):
                seed(self.root); self.business_pending.unlink(missing_ok=True)
                self.use_case(0); self.server_user = self.user
                self.ns['taxonomy'].side_effect = None
                if fault == 'taxonomy': self.ns['taxonomy'].side_effect = [(pipeline.fixtures.NAMES, 'old'), (pipeline.fixtures.NAMES, 'changed')]
                def change():
                    if fault == 'brief': self.context['current_design_intent']['brief']['form']['style'] = 'elegant'
                    if fault == 'profile': self.context['long_term_preference_profile']['changed'] = True
                    if fault == 'session': self.server_user = pipeline.SimpleNamespace(id=12, role=self.user.role)
                    if fault == 'catalog': next(iter(self.products.values()))['signature'] = 'changed'
                    if fault == 'ttl': self.grounded['diagnostics']['issued_at_utc'] = (datetime.now(timezone.utc) - timedelta(seconds=200)).isoformat()
                self.on_provider = change
                with self.assertRaises(HTTPException) as caught: self.create()
                self.assertEqual(caught.exception.status_code, 409)
                self.assertTrue(self.state()['closed']); self.assertEqual(self.state()['used'], 1)

    def test_concurrent_private_generate_denied_before_second_provider_attempt(self):
        entered, release = threading.Event(), threading.Event()
        self.hold = release
        self.on_provider = entered.set
        results = []
        worker = threading.Thread(target=lambda: results.append(self.create()))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            headers = {'Authorization': 'Bearer synthetic-internal-token', 'X-Atelier-Acceptance-Scope': self.scope}
            response = self.client.post('/internal/atelier/generate', json=pipeline.fixtures.MANIFEST['cases'][0]['input'], headers=headers)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(len(self.payloads), 1); self.assertEqual(self.state()['used'], 1)
        finally:
            release.set(); worker.join(3)
        self.assertFalse(worker.is_alive()); self.assertEqual(len(results), 1)

    def test_business_network_failure_after_ai_ack_retains_durable_block(self):
        original = self.ns['ai_request']
        def fail_after_ack(path, payload=None, scope=None):
            result = original(path, payload, scope=scope)
            if path == 'acceptance-finish': raise HTTPException(503, 'synthetic response loss')
            return result
        self.ns['ai_request'] = fail_after_ack
        with self.assertRaises(HTTPException): self.create()
        self.assertTrue(self.business_pending.exists())
        self.ns['ai_request'] = original
        with self.assertRaises(HTTPException): self.create()
        self.assertEqual(len(self.payloads), 1)

    def test_raw_private_text_attestation_and_credentials_absent_from_provider_payload(self):
        form = self.context['current_design_intent']['brief']['form']
        form.update(notes='synthetic-private-identity@example.invalid', **{'ring-engraving-1': 'PRIVATE_ENGRAVING'})
        proposal = self.create()
        sent = json.dumps(self.payloads)
        for private in [self.cookie, self.request.session_binding, self.scope,
                        'synthetic-internal-token', pipeline.PLACEHOLDER, form['notes'], 'PRIVATE_ENGRAVING']:
            self.assertNotIn(private, sent)
            self.assertNotIn(private, (self.root / 'state.json').read_text())
        self.assertEqual(proposal['specifications']['customer_form']['notes'], form['notes'])

    def test_malformed_draft_and_assembly_failure_close(self):
        for stage in ['draft', 'assembly']:
            with self.subTest(stage=stage):
                seed(self.root); self.business_pending.unlink(missing_ok=True)
                if stage == 'draft':
                    context = patch.object(groq, 'generate', return_value={'draft': {'category_id': 99}})
                else:
                    context = patch.dict(self.ns, {'assemble_proposal': lambda *_: (_ for _ in ()).throw(ValueError('synthetic schema rejection'))})
                with context, self.assertRaises(HTTPException): self.create()
                self.assertTrue(self.state()['closed']); self.assertEqual(self.state()['used'], 1)


if __name__ == '__main__':
    unittest.main()
