"""Only new classification/closure checks; all provider/private HTTP is in-process."""
import asyncio
from contextlib import contextmanager, ExitStack
import copy
import json
import logging
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
import requests
from fastapi import HTTPException
import atelier_generation as ai
import atelier_groq as groq
import test_atelier_groq_pipeline as fixture
from test_atelier_generation import synthetic_content
from shared.atelier_acceptance import Admission, PipelineLatch, PREFIX, scope_tag
from shared.atelier_generation_diagnostics import GenerationTrace, logger, CODES, STAGES
from shared.atelier_generation_json import AtelierJSONError
from shared.retrieval_limits import SourceGate, SourceUnavailable

CANARY = 'PRIVATE_DIAGNOSIS_CANARY@example.invalid'


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(); self.events = []

    def emit(self, record):
        self.events.append(json.loads(record.getMessage()))


class GenerationDiagnosisTests(unittest.TestCase):
    @contextmanager
    def case(self, behavior=None, factory_failure=None):
        # Reuse fixture setup/data only; no historical test methods are invoked.
        h = fixture.GroqPipelineTests('runTest')
        h.setUp()
        try:
            with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                root = Path(directory); now = int(time.time()); run = 'a' * 32
                seed = dict(v=1, run=run, created=now, expires=now+900, last_seen=now,
                            used=0, pending=None, closed=False)
                (root/'state.json').write_text(json.dumps(seed), encoding='utf-8')
                admission = Admission(root)
                scope = scope_tag('synthetic-internal-token', h.user.id, h.request.session_binding)
                marker = root/'business.pending'
                stack.enter_context(patch.dict(os.environ, {PREFIX+'ENABLED':'1', PREFIX+'SCOPE':scope, PREFIX+'RUN':run}))
                stack.enter_context(patch.object(ai, 'LIVE_GENERATION_VALIDATED', False))
                stack.enter_context(patch.object(ai, '_admission', admission))
                stack.enter_context(patch('shared.atelier_acceptance.PipelineLatch', side_effect=lambda: PipelineLatch(marker)))
                capture = Capture(); logger.addHandler(capture)
                stack.callback(logger.removeHandler, capture)
                h.ns.update(GenerationTrace=GenerationTrace, AtelierJSONError=AtelierJSONError)
                class Reply:
                    def __init__(self, response): self.response=response; self.status_code=response.status_code
                    def __enter__(self): return self
                    def __exit__(self, *_): pass
                    def raise_for_status(self):
                        if self.status_code >= 400:
                            raise requests.HTTPError(CANARY, response=self.response)
                    def iter_content(self, size):
                        raw=self.response.content
                        for offset in range(0,len(raw),size): yield raw[offset:offset+size]
                def private(method, url, headers, json=None, **kwargs):
                    path='/internal/atelier/'+url.split('/internal/atelier/',1)[1]
                    h.private_paths.append(path)
                    response=h.client.get(path,headers=headers) if method=='GET' else h.client.post(path,headers=headers,json=json)
                    return Reply(response)
                h.ns['requests']=SimpleNamespace(get=lambda url,**k:private('GET',url,**k),
                    post=lambda url,**k:private('POST',url,**k), RequestException=requests.RequestException, Timeout=requests.Timeout)
                h.wire=[]; h.events=capture.events; h.admission=admission; h.marker=marker
                h.state=lambda:json.loads((root/'state.json').read_text(encoding='utf-8'))
                observed=fixture.fixtures.RESULT['cases'][0]
                h.envelope={'model':groq.MODEL,'choices':[{'finish_reason':'stop','message':{
                    'content':json.dumps(synthetic_content(fixture.GenerationInput.model_validate(fixture.fixtures.MANIFEST['cases'][0]['input'])),ensure_ascii=False)}}],
                    'usage':{k:observed['usage'][k] for k in ['prompt_tokens','completion_tokens','total_tokens']} |
                    {'completion_tokens_details':{'reasoning_tokens':observed['usage']['reasoning_tokens']}}}
                async def respond(request):
                    self.assertEqual((request.method,str(request.url)),('POST',groq.ENDPOINT))
                    h.wire.append(True)
                    if h.on_provider: h.on_provider()
                    if behavior: return await behavior(h,request)
                    return httpx.Response(200,json=h.envelope)
                def factory():
                    if factory_failure: raise factory_failure
                    return httpx.AsyncClient(transport=httpx.MockTransport(respond),trust_env=False,follow_redirects=False)
                stack.enter_context(patch.object(groq,'_client',side_effect=factory))
                yield h
                serialized=json.dumps(h.events)
                for private_value in [CANARY,h.cookie,h.request.session_binding,scope,'synthetic-internal-token',fixture.PLACEHOLDER]:
                    self.assertNotIn(private_value,serialized)
                for event in h.events:
                    self.assertLessEqual(set(event),{'event','service','stage','code','elapsed_seconds','http_status','usage','field','rule','conflict_taxonomy'})
                    if 'conflict_taxonomy' in event:
                        taxonomy=event['conflict_taxonomy']
                        self.assertEqual(event['code'],'semantic_gemstone_prose_conflict')
                        self.assertEqual(set(taxonomy),{'family','expected_id','detected_ids'})
                        self.assertEqual(taxonomy['family'],'gemstone')
                        self.assertTrue(taxonomy['expected_id'] is None or type(taxonomy['expected_id']) is int and taxonomy['expected_id'] in range(1,7))
                        self.assertTrue(0<len(taxonomy['detected_ids'])<=6)
                        self.assertTrue(all(type(v) is int and v in range(1,7) for v in taxonomy['detected_ids']))
                    self.assertIn(event['stage'],STAGES); self.assertIn(event['code'],CODES)
        finally:
            h.doCleanups()

    def event(self,h,service,stage,code):
        return next(e for e in h.events if (e['service'],e['stage'],e['code'])==(service,stage,code))

    def failed(self,h,expected_wire=1,status=503):
        with self.assertRaises(HTTPException) as caught: h.create()
        self.assertEqual(caught.exception.status_code,status)
        self.assertEqual(h.state()['used'],1); self.assertTrue(h.state()['closed'])
        self.assertIsNotNone(h.state()['pending']); self.assertTrue(h.marker.exists())
        self.assertFalse(h.admission.available(scope_tag('synthetic-internal-token',h.user.id,h.request.session_binding)))
        with self.assertRaises(HTTPException): h.create()
        self.assertEqual(len(h.wire),expected_wire)

    def test_provider_http_classifications_close_and_count_once(self):
        cases={400:'schema_or_request_rejection',401:'authentication_failure',403:'permission_denied',
               422:'schema_or_request_rejection',429:'rate_limit_or_quota',500:'provider_5xx',302:'unexpected_http_status'}
        for status,code in cases.items():
            async def response(h,request): return httpx.Response(status,content=CANARY.encode())
            with self.subTest(status=status),self.case(response) as h:
                self.failed(h)
                self.assertEqual(self.event(h,'groq','provider_http','http_status')['http_status'],status)
                self.event(h,'groq','provider_http',code)
                self.event(h,'business','private_generate','private_http_rejected')

    def test_network_dns_tls_and_timeout_classifications(self):
        for kind in [httpx.ConnectError,httpx.ReadError,httpx.ConnectTimeout,httpx.ReadTimeout,httpx.WriteTimeout,httpx.PoolTimeout]:
            async def response(h,request): raise kind(CANARY,request=request)
            with self.subTest(kind=kind.__name__),self.case(response) as h:
                self.failed(h)
                code='total_deadline_or_timeout' if issubclass(kind,httpx.TimeoutException) else 'network_or_tls_failure'
                self.event(h,'groq','provider_transport',code)
                self.event(h,'groq','provider_transport','transport_attempted')

    def test_client_initialization_failure_is_not_transport_attempt(self):
        with self.case(factory_failure=OSError(CANARY)) as h:
            self.failed(h,expected_wire=0)
            self.event(h,'groq','provider_client','network_or_tls_failure')
            self.assertFalse(any(e['code']=='transport_attempted' for e in h.events))

    def test_pre_provider_secret_budget_and_serialization_fail_closed(self):
        for fault in ['secret','budget','serialization']:
            with self.subTest(fault=fault),self.case() as h,ExitStack() as stack:
                if fault=='secret': stack.enter_context(patch.dict(os.environ,{'GROQ_API_KEY':'invalid '+CANARY}))
                if fault=='budget': stack.enter_context(patch.object(ai,'SYSTEM','x'*3201))
                if fault=='serialization': stack.enter_context(patch.object(groq,'groq_schema',side_effect=ValueError(CANARY)))
                self.failed(h,expected_wire=0)
                stage,code={'secret':('secret_validation','missing_or_invalid_secret'),
                    'budget':('input_validation','input_budget_exceeded'),
                    'serialization':('request_serialization','invalid_provider_response_or_draft')}[fault]
                self.event(h,'groq',stage,code)

    def test_invalid_request_dto_is_rejected_before_reservation(self):
        with self.case() as h:
            headers={'Authorization':'Bearer synthetic-internal-token','X-Atelier-Acceptance-Scope':scope_tag(
                'synthetic-internal-token',h.user.id,h.request.session_binding)}
            response=h.client.post('/internal/atelier/generate',headers=headers,json={'category_id':99})
            self.assertEqual(response.status_code,422)
            self.assertEqual(h.state()['used'],0); self.assertEqual(h.wire,[])

    def test_duplicate_utf8_envelope_inner_json_and_size_errors(self):
        for fault,stage,code in [('duplicate','provider_envelope','duplicate_key'),
                ('utf8','provider_envelope','invalid_utf8'),('malformed','provider_envelope','malformed_json'),
                ('inner','message_content','duplicate_key'),('oversize','provider_body','response_too_large')]:
            async def response(h,request):
                raw={'duplicate':b'{"model":1,"model":2}', 'utf8':b'\xff', 'malformed':b'{',
                     'oversize':b'x'*65537}.get(fault)
                if fault=='inner':
                    h.envelope['choices'][0]['message']['content']='{"category_id":1,"category_id":1}'
                    return httpx.Response(200,json=h.envelope)
                return httpx.Response(200,content=raw)
            with self.subTest(fault=fault),self.case(response) as h:
                self.failed(h); self.event(h,'groq',stage,code)

    def test_schema_semantics_usage_and_completion_validation_still_reject(self):
        for fault,stage,code in [('schema','draft_schema','invalid_provider_response_or_draft'),
                ('semantic','draft_semantics','semantic_gemstone_prose_conflict'),
                ('citation','draft_schema','invalid_draft_schema'),
                ('usage','usage_validation','invalid_usage'),
                ('finish','provider_envelope','incomplete_completion'),
                ('model','provider_envelope','invalid_envelope_or_model_mismatch')]:
            async def response(h,request):
                envelope=copy.deepcopy(h.envelope);draft=json.loads(envelope['choices'][0]['message']['content'])
                if fault=='schema': draft.pop('description')
                if fault=='semantic': draft['description']='Emerald stone.'
                if fault=='citation': draft['evidence_citations']=['E99']
                if fault=='usage': envelope['usage']['total_tokens']+=1
                if fault=='finish': envelope['choices'][0]['finish_reason']='length'
                if fault=='model': envelope['model']='other-model'
                envelope['choices'][0]['message']['content']=json.dumps(draft)
                return httpx.Response(200,json=envelope)
            with self.subTest(fault=fault),self.case(response) as h:
                self.failed(h); self.event(h,'groq',stage,code)

    def test_provider_secret_echo_rejected_without_logging_body(self):
        async def response(h,request): return httpx.Response(200,content=fixture.PLACEHOLDER.encode())
        with self.case(response) as h:
            self.failed(h);self.event(h,'groq','provider_body','possible_secret_echo')

    def test_business_downstream_draft_assembly_and_ticket_rejections(self):
        for fault in ['draft','assembly','ticket']:
            with self.subTest(fault=fault),self.case() as h:
                if fault=='draft': h.ns['validate_draft']=lambda *_:(_ for _ in ()).throw(ValueError(CANARY))
                if fault=='assembly': h.ns['assemble_proposal']=lambda *_:(_ for _ in ()).throw(ValueError(CANARY))
                if fault=='ticket':
                    original=h.ns['ai_request']
                    def missing(path,payload=None,scope=None):
                        value=original(path,payload,scope=scope)
                        if path=='generate':value.pop('_acceptance_ticket',None)
                        return value
                    h.ns['ai_request']=missing
                self.failed(h)
                self.event(h,'business',{'draft':'downstream_draft','assembly':'proposal_assembly','ticket':'ticket_validation'}[fault],'business_rejected')

    def test_post_provider_freshness_rejection_remains_409(self):
        with self.case() as h:
            h.on_provider=lambda:h.context['long_term_preference_profile'].update(changed=True)
            self.failed(h,status=409)
            self.assertEqual(self.event(h,'business','post_freshness','business_rejected')['http_status'],409)

    def test_completion_transport_loss_closes_and_retains_pending(self):
        with self.case() as h:
            original=h.ns['requests'].post
            def lost(url,**kwargs):
                if url.endswith('/acceptance-finish') and kwargs['json']['accepted']:
                    raise requests.ConnectionError(CANARY)
                return original(url,**kwargs)
            h.ns['requests'].post=lost
            self.failed(h)
            self.event(h,'business','completion_ack','business_rejected')
            self.event(h,'business','private_finish','private_network_failure')

    def test_private_timeout_and_response_parser_failure(self):
        for fault in ['timeout','parser']:
            with self.subTest(fault=fault),self.case() as h:
                original=h.ns['requests'].post
                def damaged(url,**kwargs):
                    reply=original(url,**kwargs)
                    if url.endswith('/generate'):
                        if fault=='timeout':raise requests.ReadTimeout(CANARY)
                        reply.iter_content=lambda _:iter([b'{"draft":1,"draft":2}'])
                    return reply
                h.ns['requests'].post=damaged
                self.failed(h)
                self.event(h,'business','private_generate','private_timeout' if fault=='timeout' else 'duplicate_key')

    def test_source_gate_rejection_after_reservation_is_pre_provider(self):
        with self.case() as h,patch.object(ai._gate,'call',side_effect=SourceUnavailable(CANARY)):
            self.failed(h,expected_wire=0)
            self.event(h,'ai','source_gate','source_gate_unavailable')

    def test_source_timeout_late_success_never_reopens_lease(self):
        import threading
        release=threading.Event()
        async def response(h,request):
            while not release.is_set(): await asyncio.sleep(.005)
            return httpx.Response(200,json=h.envelope)
        with self.case(response) as h:
            gate=SourceGate('diagnosis-late-test',timeout=.2,cooldown=0)
            try:
                with patch.object(ai,'_gate',gate):
                    self.failed(h)
                    release.set();gate._future.result(timeout=3)
                    self.assertTrue(h.state()['closed']);self.assertIsNotNone(h.state()['pending'])
                    self.event(h,'ai','source_gate','source_gate_unavailable')
            finally:release.set();gate.close()

    def test_success_preserves_contract_and_logs_only_safe_usage(self):
        with self.case() as h:
            form=h.context['current_design_intent']['brief']['form'];form['notes']=CANARY
            proposal=h.create()
            self.assertFalse(proposal['policy']['private_values_sent_to_model'])
            self.assertNotIn('_acceptance_ticket',proposal)
            self.assertEqual(h.state()['used'],1);self.assertIsNone(h.state()['pending'])
            self.assertFalse(h.marker.exists());self.assertEqual(len(h.wire),1)
            event=self.event(h,'groq','provider_complete','passed')
            self.assertEqual(event['usage']['total_tokens'],h.envelope['usage']['total_tokens'])
            self.event(h,'ai','completion_lease','completion_accepted')
            self.event(h,'business','business_complete','passed')

    def test_logger_handler_failure_does_not_bypass_rejection(self):
        async def response(h,request):return httpx.Response(401,content=CANARY.encode())
        with self.case(response) as h,patch.object(logger,'warning',side_effect=RuntimeError(CANARY)):
            self.failed(h)

    def test_diagnostic_allowlist_rejects_arbitrary_strings_and_usage(self):
        capture=Capture();logger.addHandler(capture)
        try:
            trace=GenerationTrace(CANARY,CANARY)
            trace.record(CANARY,http_status=True,usage={'prompt_tokens':True,'completion_tokens':-1,
                'total_tokens':2,'reasoning_tokens':CANARY,'private':CANARY})
        finally:logger.removeHandler(capture)
        raw=json.dumps(capture.events);self.assertNotIn(CANARY,raw)
        self.assertEqual(capture.events[-1]['usage'],{'total_tokens':2})
        self.assertNotIn('http_status',capture.events[-1])
