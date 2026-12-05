"""Real Atelier functions across a mocked private HTTP hop and Groq transport; no DB."""
import ast
import asyncio
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
import requests
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import atelier_generation as ai
import atelier_groq as groq
from shared.atelier_generation_contract import DesignProposal, GenerationInput
from shared.atelier_generation_json import strict_json_loads,AtelierJSONError
from shared.atelier_generation_diagnostics import GenerationTrace,semantic_rejection_code,semantic_rejection_details
from shared.retrieval_limits import SourceGate, SourceUnavailable
import test_atelier_grounded_explanation as fixtures
from test_atelier_generation import idle_modules, PLACEHOLDER,synthetic_content

ROOT = Path(__file__).resolve().parents[2]


def backend_functions():
    namespace = dict(fixtures.ASSEMBLY_NAMESPACE)
    namespace['GenerationInput'] = GenerationInput
    namespace.update(GenerationTrace=GenerationTrace,AtelierJSONError=AtelierJSONError,
                     semantic_rejection_code=semantic_rejection_code,semantic_rejection_details=semantic_rejection_details)
    source = ast.parse((ROOT / 'backend/app/services/atelier_generation.py').read_text(encoding='utf-8'))
    names = {'ai_request', 'provider_status', 'current_snapshot', 'make_model_input', 'check_ttl', 'verify_fresh',
             'create', 'assemble_proposal', 'private_field'}
    nodes = [n for n in source.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<actual-backend-integration-functions>', 'exec'), namespace)
    # Preserve actual binding/constant-time validation without importing DB models.
    tree = ast.parse((ROOT / 'backend/app/services/design_intent.py').read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in {'binding', 'check_binding'}]
    binding = {'hashlib': hashlib, 'hmac': hmac, 'HTTPException': HTTPException}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<actual-session-binding>', 'exec'), binding)
    return namespace, binding


class GroqPipelineTests(unittest.TestCase):
    def setUp(self):
        self.ns, binding = backend_functions()
        self.cookie = 'synthetic-private-cookie'
        self.user = SimpleNamespace(id=11, role=SimpleNamespace(name='customer'))
        self.server_user = self.user
        self.db = SimpleNamespace(rollback=Mock(), expire_all=Mock())
        self.request = SimpleNamespace(expected_revision=1, session_binding=binding['binding'](self.cookie), strategy='hybrid', variation=0)
        self.payloads, self.private_paths = [], []
        self.index, self.on_provider, self.hold = 0, None, None
        self.status = 200
        self.app = FastAPI(); self.app.include_router(ai.router)
        self.client = TestClient(self.app); self.addCleanup(self.client.close)
        self.gate = SourceGate('atelier-integration-test', timeout=75, cooldown=0)
        self.addCleanup(self.gate.close)
        for item in [patch.dict('os.environ', {'GROQ_API_KEY': PLACEHOLDER, 'LUMIERE_AI_DIAGNOSTICS_TOKEN': 'synthetic-internal-token'}, clear=True),
                     patch.dict('sys.modules', idle_modules()), patch.object(ai, 'LIVE_GENERATION_VALIDATED', True),
                     patch.object(ai, '_gate', self.gate), patch.object(groq, '_client', side_effect=self.http_client)]:
            item.start(); self.addCleanup(item.stop)
        class Reply:
            def __init__(inner, response): inner.response = response;inner.status_code=response.status_code
            def __enter__(inner): return inner
            def __exit__(inner, *_): pass
            def raise_for_status(inner):
                if inner.response.status_code >= 400: raise requests.HTTPError('synthetic private HTTP rejected')
            def iter_content(inner, size):
                raw = inner.response.content
                for offset in range(0, len(raw), size): yield raw[offset:offset + size]
        def private(method, url, headers, json=None, **kwargs):
            path = '/internal/atelier/' + url.split('/internal/atelier/', 1)[1]
            self.private_paths.append(path)
            self.assertEqual(kwargs['timeout'], (1, 80 if json is not None else 5))
            response = self.client.get(path, headers=headers) if method == 'GET' else self.client.post(path, headers=headers, json=json)
            return Reply(response)
        self.ns.update(os=__import__('os'), strict_json_loads=strict_json_loads, time=time,
                       _request_lock=threading.Lock(),
                       requests=SimpleNamespace(get=lambda url, **k: private('GET', url, **k),
                                                post=lambda url, **k: private('POST', url, **k), RequestException=requests.RequestException,Timeout=requests.Timeout),
                       get_current_user=Mock(side_effect=lambda **_: self.server_user),
                       design_intent=SimpleNamespace(binding=binding['binding'], check_binding=binding['check_binding'],
                                                     context=lambda *_: copy.deepcopy(self.context)),
                       RetrievalRequest=SimpleNamespace,
                       fingerprint=lambda profile: json.dumps(profile, sort_keys=True))
        self.use_case(0)

    def use_case(self, index):
        self.index = index
        data = fixtures.MANIFEST['cases'][index]['input']
        inputs, aliases, grounded, latest = fixtures.context_for(data)
        brief = latest['current_design_intent']['brief']
        brief['stone_policy'] = 'without_stones' if inputs.stone_free else 'with_stones'
        latest['current_design_intent'].update(revision=1, mapping={'catalog_references': [
            {'field': field} for field in ['category', 'material', 'gemstone'] if field in brief['form']]})
        latest['long_term_preference_profile'] = {'evidence': []}
        self.context, self.grounded = latest, grounded
        grounded['source_references'].append({'source_id': 'current-intent', 'store': 'customer_requirement',
            'locator': 'synthetic/current-brief', 'version': '1', 'verification': 'customer_supplied'})
        self.products = {}
        for source in grounded['source_references']:
            if source['store'] == 'postgresql':
                reference = next(e for e in grounded['evidence'] if e['source_id'] == source['source_id'])
                source['locator'] = 'synthetic/product/' + str(reference['product_id'])
                self.products[reference['product_id']] = {'signature': source['version']}
        self.ns.update(rag=SimpleNamespace(PRIVATE_FIELDS={'notes', 'ring-engraving-1', 'lettering-text'},
            digest=lambda value: hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest(),
            retrieve=Mock(side_effect=lambda *_: self.grounded), signature=lambda product: product['signature']),
            ranking=SimpleNamespace(catalog=Mock(side_effect=lambda _: self.products)),
            taxonomy=Mock(return_value=(fixtures.NAMES, 'synthetic-taxonomy-hash')))

    def http_client(self):
        async def respond(request):
            self.assertEqual(str(request.url), groq.ENDPOINT)
            self.assertEqual(request.headers['authorization'], 'Bearer ' + PLACEHOLDER)
            self.payloads.append(json.loads(request.content))
            if self.on_provider: self.on_provider()
            while self.hold is not None and not self.hold.is_set(): await asyncio.sleep(.001)
            observed = fixtures.RESULT['cases'][self.index]
            data=GenerationInput.model_validate(json.loads(self.payloads[-1]['messages'][1]['content']))
            usage = observed['usage']
            envelope = {'model': groq.MODEL, 'choices': [{'finish_reason': 'stop', 'message': {
                'content': json.dumps(synthetic_content(data), ensure_ascii=False), 'reasoning': 'synthetic-private-reasoning-not-returned'}}],
                'usage': {k: usage[k] for k in ['prompt_tokens', 'completion_tokens', 'total_tokens']} |
                         {'completion_tokens_details': {'reasoning_tokens': usage['reasoning_tokens']}}}
            return httpx.Response(self.status, json=envelope)
        return httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False, follow_redirects=False, timeout=72)

    def create(self):
        return self.ns['create'](self.db, self.user, self.cookie, self.request)

    def test_six_fixture_contexts_through_current_model_contract_and_assembly(self):
        for index in range(6):
            with self.subTest(case=index + 1):
                self.use_case(index)
                data=GenerationInput.model_validate(fixtures.MANIFEST['cases'][index]['input'])
                raw=synthetic_content(data) | groq.physical_plan(data)
                proposal = self.create(); DesignProposal.model_validate(proposal)
                self.assertEqual(proposal['category_id'], raw['category_id'])
                self.assertEqual(proposal['design_name'], raw['design_name'])
                self.assertEqual(proposal['description'], raw['description'])
                self.assertEqual(proposal['visual_style']['text'], raw['visual_style'])
                self.assertEqual(proposal['material']['id'], raw['material_id'])
                self.assertEqual(proposal['gemstone']['id'], raw['gemstone_id'])
                self.assertEqual(proposal['image_generation_prompt'], raw['image_generation_prompt'])
                reason = proposal['personalization']['reason']
                self.assertEqual(proposal['personalization']['classification'], 'grounded_requirements_not_human_relevance')
                self.assertNotIn('synthetic-private-reasoning', json.dumps(proposal))
                if index == 0: self.assertIn('Diamond', reason); self.assertNotIn('Emerald', reason)
                if index == 1: self.assertNotIn('thiên nhiên', reason); self.assertNotIn('xanh', reason)
                if index == 4: self.assertIsNone(proposal['gemstone']['id']); self.assertIn('không đá', reason)
                if index == 5: self.assertEqual(proposal['reference_products'], [])
                sent = json.loads(self.payloads[-1]['messages'][1]['content'])
                GenerationInput.model_validate(sent)
                self.assertNotIn(self.cookie, json.dumps(self.payloads[-1]))
                self.assertNotIn(self.request.session_binding, json.dumps(self.payloads[-1]))
        self.assertEqual(len(self.payloads), 6)

    def test_gate_disabled_before_retrieval_or_provider_and_status_does_not_probe(self):
        with patch.object(ai, 'LIVE_GENERATION_VALIDATED', False), self.assertRaises(HTTPException) as caught: self.create()
        self.assertEqual(caught.exception.status_code, 503)
        self.ns['rag'].retrieve.assert_not_called(); self.assertEqual(self.payloads, [])
        self.assertEqual(self.private_paths, ['/internal/atelier/generation-status'])

    def test_auth_ownership_binding_revision_and_taxonomy_checks_before_generation(self):
        for fault in ['auth', 'owner', 'role', 'binding', 'revision', 'taxonomy']:
            with self.subTest(fault=fault):
                self.use_case(0); self.server_user = self.user
                self.request.session_binding = self.ns['design_intent'].binding(self.cookie)
                self.ns['get_current_user'].side_effect = lambda **_: self.server_user
                if fault == 'auth': self.ns['get_current_user'].side_effect = HTTPException(401, 'synthetic expired session')
                if fault == 'owner': self.server_user = SimpleNamespace(id=12, role=self.user.role)
                if fault == 'role': self.server_user = SimpleNamespace(id=11, role=SimpleNamespace(name='staff'))
                if fault == 'binding': self.request.session_binding = '0' * 64
                if fault == 'revision': self.context['current_design_intent']['revision'] = 2
                if fault == 'taxonomy': self.context['current_design_intent']['mapping']['catalog_references'] = []
                with self.assertRaises(HTTPException) as caught: self.create()
                self.assertIn(caught.exception.status_code, {401, 409}); self.assertEqual(self.payloads, [])

    def test_late_changes_rejected_after_generation_not_returned_as_proposal(self):
        for fault in ['brief', 'profile', 'session', 'catalog', 'taxonomy', 'ttl']:
            with self.subTest(fault=fault):
                self.use_case(0); self.server_user = self.user
                if fault == 'taxonomy': self.ns['taxonomy'].side_effect = [(fixtures.NAMES, 'old'), (fixtures.NAMES, 'changed')]
                def change():
                    if fault == 'brief': self.context['current_design_intent']['brief']['form']['style'] = 'elegant'
                    if fault == 'profile': self.context['long_term_preference_profile']['changed'] = True
                    if fault == 'session': self.server_user = SimpleNamespace(id=12, role=self.user.role)
                    if fault == 'catalog': next(iter(self.products.values()))['signature'] = 'changed'
                    if fault == 'ttl': self.grounded['diagnostics']['issued_at_utc'] = (datetime.now(timezone.utc) - timedelta(seconds=200)).isoformat()
                self.on_provider = change
                with self.assertRaises(HTTPException) as caught: self.create()
                self.assertEqual(caught.exception.status_code, 409)

    def test_private_text_not_sent_but_retained_in_current_customer_response(self):
        form = self.context['current_design_intent']['brief']['form']
        form.update(notes='synthetic-private-note@example.invalid', **{'ring-engraving-1': 'PRIVATE_ENGRAVING'})
        proposal = self.create(); sent = json.dumps(self.payloads)
        self.assertNotIn(form['notes'], sent); self.assertNotIn('PRIVATE_ENGRAVING', sent)
        self.assertEqual(proposal['specifications']['customer_form']['notes'], form['notes'])
        self.assertIn('notes', json.loads(self.payloads[0]['messages'][1]['content'])['private_fields_retained_locally'])

    def test_provider_failure_yields_existing_safe_error_no_fallback(self):
        self.status = 429
        with self.assertRaises(HTTPException) as caught: self.create()
        self.assertEqual(caught.exception.status_code, 503)
        self.assertNotIn(PLACEHOLDER, str(caught.exception.detail)); self.assertEqual(len(self.payloads), 1)

    def test_backend_request_lock_rejects_concurrent_request_before_private_http(self):
        lock = self.ns['_request_lock']; lock.acquire()
        try:
            with self.assertRaises(HTTPException) as caught: self.create()
            self.assertEqual(caught.exception.status_code, 503); self.assertEqual(self.private_paths, [])
        finally: lock.release()

    def test_source_single_flight_and_discard_late_output_without_queue(self):
        short = SourceGate('test-short-atelier-budget', timeout=.025, cooldown=0)
        self.hold = threading.Event()
        try:
            with patch.object(ai, '_gate', short):
                inputs = GenerationInput.model_validate(fixtures.MANIFEST['cases'][0]['input'])
                with self.assertRaises(SourceUnavailable): ai.generate(inputs)
                with self.assertRaises(SourceUnavailable): ai.generate(inputs)
                self.assertEqual(len(self.payloads), 1)
                self.hold.set()
                expires = time.monotonic() + 1
                while not short._future.done() and time.monotonic() < expires: time.sleep(.002)
                self.assertTrue(short._future.done())
        finally:
            self.hold.set(); short.close()

    def test_existing_client_does_not_branch_on_personalization_classification(self):
        text = (ROOT / 'frontend/assets/js/design-atelier-exclusive.js').read_text(encoding='utf-8')
        self.assertIn('data.personalization.reason', text)
        self.assertNotIn('personalization.classification', text)
        self.assertNotIn('creative_rationale_not_human_relevance', text)
        self.assertIn('100000', text)


if __name__ == '__main__': unittest.main()
