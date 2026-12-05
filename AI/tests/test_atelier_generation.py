"""Atelier Groq integration: placeholder secrets, mock HTTP, no DB/network."""
import asyncio
import copy
import gzip
import json
from pathlib import Path
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
import atelier_generation as gen
import atelier_groq as groq
from shared.atelier_generation_contract import GenerationInput, constrained_schema
from shared.atelier_generation_json import strict_json_loads

PLACEHOLDER = 'synthetic-atelier-credential-placeholder'
ROOT = Path(__file__).resolve().parents[2]


def idle_modules():
    gate = SimpleNamespace(availability=lambda: {'busy': False})
    return {'jewelry_agents.retrieval': SimpleNamespace(_model_warming=SimpleNamespace(is_set=lambda: False)),
            'shared.local_dialogue': SimpleNamespace(_gate=gate), 'rag.natural_dialogue': SimpleNamespace(_gate=gate),
            'jewelry_agents.semantic_price_intent': SimpleNamespace(_GATE=gate)}


def model_content(value, inputs):
    """Encode an assembled synthetic fixture as the current model-only contract.

    Negative tests inject forbidden fields after this conversion. Never normalize
    arbitrary provider responses or mutate historical recorded fixture files.
    """
    owned = groq.GROUNDING_FIELDS | groq.physical_plan(inputs).keys()
    return {key: copy.deepcopy(item) for key, item in value.items() if key not in owned}


def synthetic_content(inputs):
    from test_atelier_semantic_contract_v3 import draft, LABELS
    value = draft(inputs)
    value['image_generation_prompt'] = LABELS[inputs.category_id] + ' với đường cong thanh lịch.'
    return model_content(value, inputs)


class GenerationProviderTests(unittest.TestCase):
    def setUp(self):
        for item in [patch.dict('os.environ', {}, clear=True),
                     patch.object(socket, 'getaddrinfo', side_effect=AssertionError('network forbidden')),
                     patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden'))]:
            item.start(); self.addCleanup(item.stop)

    def inputs(self):
        return GenerationInput(category_id=1, material_id=1, gemstone_id=None, stone_free=True,
            controls={}, private_fields_retained_locally=['notes'], references=[],
            citations=[{'alias': 'E0', 'kind': 'requirement', 'summary': 'current brief'}],
            allowed_material_ids=[1], allowed_gemstone_ids=[1], variation=0)

    def result(self):
        draft = {'category_id': 1, 'design_name': 'Curve', 'description': 'Soft curves.',
                 'visual_style': 'Minimal curves.', 'material_id': 1, 'gemstone_id': None,
                 'personalization_reason': 'Current brief.', 'evidence_citations': ['E0'],
                 'reference_product_ids': [], 'image_generation_prompt': 'A curved jewelry concept.'}
        return {'model': groq.MODEL, 'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(model_content(draft,self.inputs()))}}],
                'usage': {'prompt_tokens': 100, 'completion_tokens': 80, 'total_tokens': 180,
                          'completion_tokens_details': {'reasoning_tokens': 10}}}

    def operation(self, result):
        # Reusable by the narrowly selected parser/budget tests from hardening.
        mocked = MagicMock()
        mocked.open.return_value.__enter__.return_value.read.return_value = json.dumps(result, ensure_ascii=False).encode('utf-8')
        mocked.status_code, mocked.delay, mocked.headers, mocked.failure = 200, 0, {}, None
        async def respond(request):
            mocked.open(request)
            if mocked.delay: await asyncio.sleep(mocked.delay)
            if mocked.failure: raise mocked.failure
            return httpx.Response(mocked.status_code, content=mocked.open.return_value.__enter__.return_value.read.return_value,
                                  headers=mocked.headers)
        factory = lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False,
                                           follow_redirects=False, timeout=72)
        patches = [patch('atelier_generation._gate', SimpleNamespace(call=lambda f: f())),
                   patch('atelier_generation.LIVE_GENERATION_VALIDATED', True),
                   patch('atelier_groq._client', side_effect=factory),
                   patch.dict('os.environ', {'GROQ_API_KEY': PLACEHOLDER}, clear=True),
                   patch.dict('sys.modules', idle_modules())]
        for item in patches: item.start(); self.addCleanup(item.stop)
        return mocked

    def test_configuration_exact_allowlist_no_other_model(self):
        for name, value in [('LUMIERE_ATELIER_GROQ_URL', 'https://other.example/chat'),
                            ('LUMIERE_ATELIER_GROQ_URL', groq.ENDPOINT + '?key=placeholder'),
                            ('LUMIERE_ATELIER_GROQ_URL', 'https://api.groq.com:443/openai/v1/chat/completions'),
                            ('LUMIERE_ATELIER_MODEL', 'another-model'), ('LUMIERE_ATELIER_PROVIDER', 'ollama_local')]:
            with self.subTest(name=name), patch.dict('os.environ', {name: value}, clear=True):
                with self.assertRaises(groq.AtelierGroqError) as caught: groq.provider_config()
                self.assertEqual(caught.exception.code, 'invalid_configuration')

    def test_payload_exact_dto_system_schema_secret_only_in_header(self):
        mocked = self.operation(self.result()); result = gen.generate(self.inputs())
        request = mocked.open.call_args.args[0]; payload = json.loads(request.content)
        self.assertEqual((request.method, str(request.url)), ('POST', groq.ENDPOINT))
        self.assertEqual(request.headers['authorization'], 'Bearer ' + PLACEHOLDER)
        self.assertEqual(payload['model'], groq.MODEL)
        self.assertTrue(payload['messages'][0]['content'].startswith(gen.SYSTEM))
        self.assertIn('Server fixes category_id,material_id,gemstone_id.',payload['messages'][0]['content'])
        self.assertEqual(payload['messages'][1], {'role':'user','content':json.dumps(self.inputs().model_dump(),ensure_ascii=False,separators=(',',':'))})
        self.assertNotIn(PLACEHOLDER, request.content.decode()); self.assertNotIn(PLACEHOLDER, json.dumps(result))
        self.assertEqual(payload['max_completion_tokens'], 640); self.assertEqual(payload['reasoning_effort'], 'low')
        self.assertFalse(payload['stream']); self.assertFalse(payload['include_reasoning']); self.assertNotIn('tools', payload)
        schema = payload['response_format']['json_schema']; self.assertTrue(schema['strict'])
        self.assertTrue({'category_id','material_id','gemstone_id','reference_product_ids','evidence_citations'}.isdisjoint(schema['schema']['properties']))
        self.assertEqual(result['generation']['usage']['total_tokens'], 180)
        self.assertEqual(result['generation']['usage']['reasoning_tokens'], 10)
        self.assertEqual(result['draft'],json.loads(self.result()['choices'][0]['message']['content']) | {
            'category_id':1,'material_id':1,'gemstone_id':None,'reference_product_ids':[],'evidence_citations':['E0']})
        self.assertEqual(mocked.open.call_count, 1)

    def test_schema_representation_matches_frozen_live_cases(self):
        manifest = json.loads((ROOT / '.local-tmp/atelier-phase33b1r-live/case-manifest.json').read_text(encoding='utf-8'))
        for case in manifest['cases']:
            with self.subTest(case=case['case_id']):
                inputs = GenerationInput.model_validate(case['input']); before = constrained_schema(inputs)
                expected=copy.deepcopy(case['schema'])
                for field in groq.GROUNDING_FIELDS | groq.physical_plan(inputs).keys():
                    expected['properties'].pop(field);expected['required'].remove(field)
                self.assertEqual(groq.groq_schema(inputs),expected);self.assertEqual(constrained_schema(inputs),before)

    def test_missing_secret_invalid_config_fail_before_http(self):
        for values in [{}, {'GROQ_API_KEY': ''}, {'GROQ_API_KEY': 'invalid\nheader'},
                       {'GROQ_API_KEY': PLACEHOLDER, 'LUMIERE_ATELIER_MODEL': 'other'}]:
            with self.subTest(names=list(values)), patch.dict('os.environ', values, clear=True), patch.object(groq, '_client') as client:
                with self.assertRaises(groq.AtelierGroqError): groq.generate(self.inputs(), gen.SYSTEM)
                client.assert_not_called()

    def test_status_local_never_probes_or_reads_key_value(self):
        class PresenceOnly(dict):
            def get(self, name, default=None):
                if name == 'GROQ_API_KEY': raise AssertionError('status read key value')
                return super().get(name, default)
        for present in [False, True]:
            with self.subTest(present=present), patch.object(groq.os, 'environ', PresenceOnly({'GROQ_API_KEY': PLACEHOLDER} if present else {})), patch.object(groq, '_client') as client:
                status = gen.provider_status(); self.assertFalse(status['generation_enabled'])
                self.assertEqual(status['available'], present); self.assertNotIn(PLACEHOLDER, json.dumps(status)); client.assert_not_called()

    def test_http_errors_safe_no_retry_redirect_or_fallback(self):
        for status, code in {400: 'schema_or_request_rejection', 401: 'authentication_failure', 403: 'permission_denied',
                            429: 'rate_limit_or_quota', 500: 'provider_5xx', 503: 'provider_5xx', 302: 'unexpected_http_status'}.items():
            with self.subTest(status=status):
                mocked = self.operation(self.result()); mocked.status_code = status
                mocked.open.return_value.__enter__.return_value.read.return_value = (PLACEHOLDER + ' raw error').encode()
                mocked.headers = {'location': 'http://other.example/secret'}
                with self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
                self.assertEqual(caught.exception.code, code); self.assertNotIn(PLACEHOLDER, str(caught.exception))
                self.assertEqual(mocked.open.call_count, 1)

    def test_network_tls_timeout_failures_sanitized(self):
        for failure in [httpx.ConnectError(PLACEHOLDER), httpx.ReadError(PLACEHOLDER), httpx.ReadTimeout(PLACEHOLDER)]:
            with self.subTest(failure=type(failure).__name__):
                mocked = self.operation(self.result()); mocked.failure = failure
                with self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
                self.assertNotIn(PLACEHOLDER, str(caught.exception)); self.assertEqual(mocked.open.call_count, 1)
                self.assertIn(caught.exception.code, {'network_or_tls_failure', 'total_deadline_or_timeout'})

    def test_parser_duplicate_utf8_malformed_rejection_at_actual_boundaries(self):
        for raw, code in [(b'{"model":1,"model":2}', 'duplicate_key'), (b'\xff', 'invalid_utf8'), (b'{bad', 'malformed_json')]:
            with self.subTest(code=code):
                mocked = self.operation(self.result()); mocked.open.return_value.__enter__.return_value.read.return_value = raw
                with self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
                self.assertEqual((caught.exception.stage, caught.exception.code), ('provider_envelope', code))
        envelope = self.result(); envelope['choices'][0]['message']['content'] = '{"x":1,"x":2}'; self.operation(envelope)
        with self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
        self.assertEqual((caught.exception.stage, caught.exception.code), ('message_content', 'duplicate_key'))

    def test_parser_and_existing_validator_actually_called(self):
        self.operation(self.result())
        with patch.object(groq, 'strict_json_loads', wraps=strict_json_loads) as parser, patch.object(groq, 'validate_draft', wraps=groq.validate_draft) as validator:
            gen.generate(self.inputs())
            self.assertEqual([c.kwargs['stage'] for c in parser.call_args_list], ['provider_envelope', 'message_content']); validator.assert_called_once()

    def test_invalid_envelope_model_finish_usage_rejected(self):
        variants = [[], self.result() | {'model': 'wrong'}, self.result() | {'choices': []},
                    self.result() | {'usage': {'prompt_tokens': 1, 'completion_tokens': 641, 'total_tokens': 642}}]
        for finish in ['length', None, 'tool_calls']:
            value = self.result(); value['choices'][0]['finish_reason'] = finish; variants.append(value)
        for value in variants:
            with self.subTest(kind=type(value).__name__):
                self.operation(value)
                with self.assertRaises(groq.AtelierGroqError): gen.generate(self.inputs())

    def test_invalid_draft_schema_constraints_citations_rejected(self):
        for field, value in [('category_id', 2), ('category_id', True), ('material_id', 4), ('gemstone_id', 1),
                             ('evidence_citations', ['E99']), ('reference_product_ids', [999]),
                             ('description', 'Guaranteed price 10 VND'), ('description', 'A gold necklace'),
                             ('description', 'Diamond ring'), ('description', 'x' * 241), ('description', 10), ('unexpected', 'extra')]:
            with self.subTest(field=field):
                result = self.result(); draft = json.loads(result['choices'][0]['message']['content']); draft[field] = value
                result['choices'][0]['message']['content'] = json.dumps(draft); self.operation(result)
                with self.assertRaises(groq.AtelierGroqError): gen.generate(self.inputs())

    def test_secret_echo_raw_and_escaped_discarded(self):
        for escaped in [False, True]:
            with self.subTest(escaped=escaped):
                result = self.result(); draft = json.loads(result['choices'][0]['message']['content']); draft['description'] = PLACEHOLDER
                text = json.dumps(draft)
                if escaped: text = text.replace(PLACEHOLDER, ''.join('\\u%04x' % ord(c) for c in PLACEHOLDER))
                result['choices'][0]['message']['content'] = text; self.operation(result)
                with self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
                self.assertEqual(caught.exception.code, 'possible_secret_echo')

    def test_response_limit_including_decompressed_body(self):
        for compressed in [False, True]:
            with self.subTest(compressed=compressed):
                mocked = self.operation(self.result()); raw = b'x' * 65537
                mocked.open.return_value.__enter__.return_value.read.return_value = gzip.compress(raw) if compressed else raw
                if compressed: mocked.headers = {'Content-Encoding': 'gzip'}
                with self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
                self.assertEqual(caught.exception.code, 'response_too_large')

    def test_total_deadline_spans_headers_and_slow_body(self):
        mocked = self.operation(self.result()); mocked.delay = .06
        with patch.object(groq, 'HTTP_DEADLINE', .02), self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
        self.assertEqual(caught.exception.code, 'total_deadline_or_timeout')
        class SlowBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                for _ in range(15):
                    await asyncio.sleep(.01); yield b' '
        factory = lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=SlowBody())), trust_env=False)
        with patch.object(groq, '_client', side_effect=factory), patch.object(groq, 'HTTP_DEADLINE', .025), self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(self.inputs())
        self.assertEqual(caught.exception.code, 'total_deadline_or_timeout')

    def test_transport_security_and_resource_constants(self):
        with patch.object(httpx, 'AsyncHTTPTransport') as transport, patch.object(httpx, 'AsyncClient') as client:
            groq._client(); self.assertEqual(transport.call_args.kwargs, {'verify': True, 'trust_env': False, 'retries': 0})
            kwargs = client.call_args.kwargs
            self.assertTrue(kwargs['verify']); self.assertFalse(kwargs['trust_env']); self.assertFalse(kwargs['follow_redirects'])
            self.assertEqual(kwargs['timeout'].read, 72)
        self.assertEqual(groq.HTTP_DEADLINE, 72); self.assertEqual(groq.RESPONSE_LIMIT, 65536); self.assertEqual(gen._gate.timeout, 75)

    def test_input_budget_rejects_no_truncation_or_http(self):
        values = self.inputs().model_dump(); values['private_fields_retained_locally'] = ['x' * 40] * 60
        inputs = GenerationInput.model_validate(values); before = inputs.model_dump()
        with patch.object(groq, '_client') as client, self.assertRaises(groq.AtelierGroqError): groq.generate(inputs, gen.SYSTEM)
        self.assertEqual(inputs.model_dump(), before); client.assert_not_called()
        with patch.object(groq, '_client') as client, self.assertRaises(groq.AtelierGroqError): groq.generate(self.inputs(), 'x' * 3201)
        client.assert_not_called()

    def test_private_route_auth_disabled_gate_and_safe_errors(self):
        app = FastAPI(); app.include_router(gen.router); client = TestClient(app)
        headers = {'Authorization': 'Bearer synthetic-internal-token'}
        with patch.dict('os.environ', {'LUMIERE_AI_DIAGNOSTICS_TOKEN': 'synthetic-internal-token'}, clear=True), patch.object(groq, '_client') as http:
            self.assertEqual(client.post('/internal/atelier/generate', json=self.inputs().model_dump()).status_code, 404)
            self.assertEqual(client.post('/internal/atelier/generate', json=self.inputs().model_dump(), headers=headers).status_code, 503)
            self.assertFalse(client.get('/internal/atelier/generation-status', headers=headers).json()['generation_enabled'])
            with self.assertRaises(RuntimeError): gen.generate(self.inputs())
            http.assert_not_called()
        self.operation(self.result())
        with patch.dict('os.environ', {'LUMIERE_AI_DIAGNOSTICS_TOKEN': 'synthetic-internal-token'}), patch.object(groq, 'generate', side_effect=groq.AtelierGroqError('permission_denied')):
            response = client.post('/internal/atelier/generate', json=self.inputs().model_dump(), headers=headers)
            self.assertEqual(response.status_code, 503); self.assertNotIn('permission_denied', response.text)

    def test_existing_warmup_and_dialogue_admission_kept(self):
        self.operation(self.result())
        with patch.dict('sys.modules', {'jewelry_agents.retrieval': SimpleNamespace(_model_warming=SimpleNamespace(is_set=lambda: True))}), patch.object(groq, 'generate') as model:
            with self.assertRaises(RuntimeError): gen.generate(self.inputs())
            model.assert_not_called()
        busy = SimpleNamespace(availability=lambda: {'busy': True})
        with patch.dict('sys.modules', {'rag.natural_dialogue': SimpleNamespace(_gate=busy)}), patch.object(groq, 'generate') as model:
            with self.assertRaises(RuntimeError): gen.generate(self.inputs())
            model.assert_not_called()


if __name__ == '__main__': unittest.main()
