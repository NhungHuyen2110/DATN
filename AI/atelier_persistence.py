"""Persistent dispatch adapter. AI has no database credentials or DB client."""
import os
import re
import time
from urllib.parse import urlsplit
import requests
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict
import atelier_generation as generation
import atelier_groq
from shared.atelier_dispatch import METRICS, digest, secret, verify
from shared.atelier_generation_contract import GenerationInput
from shared.atelier_image import FluxInput, ImageError
from shared.retrieval_limits import SourceGate
from shared.atelier_local_campaign import authorized_invocation
from shared.atelier_operations import authorized_invocation as operational_invocation
import atelier_flux

router = APIRouter()
_image_gate = SourceGate('atelier-image', timeout=75, cooldown=15)


@router.get('/internal/atelier/operations-status', include_in_schema=False)
def operations_status(authorization: str | None = Header(default=None)):
    from shared.atelier_operations import configured, scope
    generation.authenticate(authorization)
    try:
        config = configured()
        return {'scope':scope(config), 'providers':{p:operational_invocation(
            {'operations':scope(config),'provider':p,'user_id':1}) for p in config['providers']},
            'provider_requests':0, 'cost_basis':'operator_estimate_not_billed_usage'}
    except (ValueError,KeyError,TypeError,OSError):
        raise HTTPException(503, 'Operations configuration unavailable.') from None


@router.get('/internal/atelier/runtime-acceptance-status', include_in_schema=False)
def runtime_acceptance_status(authorization: str | None = Header(default=None)):
    from pathlib import Path
    from fastapi import Response
    import hashlib,json
    from shared.atelier_local_campaign import loaded_source_parity
    generation.authenticate(authorization)
    value={'pid':os.getpid(),'loaded_sources':loaded_source_parity([
        'atelier_persistence','atelier_flux','shared.atelier_dispatch','shared.atelier_local_campaign']),
        'production_source_flags':{'content':generation.LIVE_GENERATION_VALIDATED,'image':atelier_flux.LIVE_IMAGE_GENERATION_VALIDATED},
        'flags':{p:os.getenv('LUMIERE_ATELIER_'+p+'_ENABLED','false') for p in
            ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH','LOCAL_ACCEPTANCE')},
        'historical_state_sha256':hashlib.sha256(Path('/atelier-acceptance/state.json').read_bytes()).hexdigest()}
    return Response(content=json.dumps(value),media_type='application/json',headers={'Cache-Control':'no-store, private'})


@router.get('/internal/atelier/local-acceptance-status', include_in_schema=False)
def local_acceptance_status(authorization: str | None = Header(default=None)):
    from fastapi import Response
    from shared.atelier_local_campaign import configured
    generation.authenticate(authorization)
    try:
        c = configured()
        enabled = all(authorized_invocation({'acceptance':c.scope(),'user_id':c.owner_id,'provider':p})
                      for p in ('groq','cloudflare'))
        enabled = enabled and not generation.LIVE_GENERATION_VALIDATED and not atelier_flux.LIVE_IMAGE_GENERATION_VALIDATED
        enabled = enabled and all(os.getenv('LUMIERE_ATELIER_'+p+'_ENABLED','false')=='false'
            for p in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH'))
        secret()  # The authenticated claim callback must also be configured.
        if not enabled:
            raise ValueError('Local campaign is unavailable')
        return Response(content=__import__('json').dumps({'enabled':True,'scope':c.scope(),
            'basis':'local_configuration_only_not_provider_headroom','provider_requests':0}),media_type='application/json',
            headers={'Cache-Control':'no-store, private'})
    except (ValueError,KeyError,TypeError):
        raise HTTPException(503,'Local acceptance configuration is unavailable.') from None


def callback(path, payload):
    base = os.getenv('LUMIERE_ATELIER_BUSINESS_INTERNAL_URL', 'http://business-api:8001')
    parsed = urlsplit(base)
    if parsed.scheme not in ('http','https') or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        raise RuntimeError('Invalid Business callback destination')
    # No redirects, proxy environment, retries, raw response/error logging.
    with requests.Session() as session:
        session.trust_env = False
        response = session.post(base.rstrip('/') + '/internal/atelier/v1/' + path,
            json=payload, headers={'Authorization':'Bearer ' + secret()}, timeout=(2,10), allow_redirects=False)
        if response.status_code != 200 or len(response.content) > 4096:
            raise RuntimeError('Durable invocation callback rejected')
        return response.json()


class Lifecycle:
    def __init__(self, signed, inputs):
        self.signed, self.body = signed, verify(signed)
        if digest(inputs) != self.body['input_sha256']:
            raise ValueError('Invocation input mismatch')
        self.claim_token = None
        self.provider_request_id = None
        self.start = None

    def before_dispatch(self, wire):
        value = callback('claim', {**self.signed, 'wire_bytes':len(wire)})
        if value.get('claimed') is not True or not value.get('claim_token'):
            raise RuntimeError('Durable dispatch not claimed')
        self.claim_token, self.start = value['claim_token'], time.monotonic()

    def on_response(self, provider_request_id=None, envelope=None):
        if self.claim_token is None:
            raise RuntimeError('Response without a dispatch claim')
        if provider_request_id is not None:
            self.provider_request_id = provider_request_id
        raw = envelope.get('usage', {}) if isinstance(envelope, dict) else {}
        if not isinstance(raw, dict):
            raw = {}
        values = {key:None for key in METRICS}
        for source, target in (('prompt_tokens','input_tokens'),('completion_tokens','output_tokens'),('total_tokens','total_tokens')):
            value = raw.get(source)
            if type(value) is int and 0 <= value <= 10**9:
                values[target] = value
        if all(values[k] is not None for k in ('input_tokens','output_tokens','total_tokens')) and values['input_tokens'] + values['output_tokens'] != values['total_tokens']:
            values['total_tokens'] = None
        details = raw.get('completion_tokens_details')
        reasoning = details.get('reasoning_tokens') if isinstance(details, dict) else None
        if type(reasoning) is int and values['output_tokens'] is not None and 0 <= reasoning <= values['output_tokens']:
            values['reasoning_tokens'] = reasoning
        callback('observe', {**self.signed, 'claim_token':self.claim_token, 'metrics':values,
            'provider_request_id':self.provider_request_id,
            'latency_ms':max(0, int((time.monotonic()-self.start)*1000))})


class PersistentGeneration(BaseModel):
    model_config = ConfigDict(extra='forbid')
    input: GenerationInput
    invocation: dict
    signature: str


def generate(body):
    # Kept false in source. Activation remains a separate approved deployment.
    signed = {'invocation':body.invocation, 'signature':body.signature}
    ongoing = operational_invocation(verify(signed))
    if body.invocation.get('operations') and not ongoing:
        raise HTTPException(503, 'Operations approval is unavailable.')
    local = authorized_invocation(verify(signed)) if body.invocation.get('acceptance') else False
    if body.invocation.get('acceptance') and not local:
        raise HTTPException(503, 'Local campaign approval is unavailable.')
    if not local and not ongoing and (not generation.LIVE_GENERATION_VALIDATED or os.getenv('LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED') != 'true'):
        raise HTTPException(503, 'Persistent provider dispatch is disabled.')
    inputs = body.input.model_dump(mode='json')
    lifecycle = Lifecycle({'invocation':body.invocation, 'signature':body.signature}, inputs)
    def operation():
        from jewelry_agents.retrieval import _model_warming
        from shared.local_dialogue import _gate as existing_dialogue
        from rag.natural_dialogue import _gate as customer_dialogue
        from jewelry_agents.semantic_price_intent import _GATE as price_planner
        if _model_warming.is_set() or any(g.availability()['busy'] for g in (existing_dialogue,customer_dialogue,price_planner)):
            raise RuntimeError('Existing task has priority')
        result = atelier_groq.generate(inputs, generation.generation_system(inputs), lifecycle=lifecycle)
        if local or ongoing:
            result['provider'] = dict(result['provider'],billing='account_cost_unknown_explicit_risk_acceptance')
        result['generation']['prompt_version'] = generation.PROMPT_VERSION
        return result
    return generation._gate.call(operation)


@router.post('/internal/atelier/persistent-generate', include_in_schema=False)
def route(body: PersistentGeneration, authorization: str | None = Header(default=None)):
    generation.authenticate(authorization)
    try:
        return generate(body)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, 'Persistent invocation failed; reservation retained.') from None


class PersistentImage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    input: FluxInput
    invocation: dict
    signature: str


def generate_image(body):
    signed = {'invocation':body.invocation, 'signature':body.signature}
    ongoing = operational_invocation(verify(signed))
    if body.invocation.get('operations') and not ongoing:
        raise HTTPException(503, 'Operations approval is unavailable.')
    local = authorized_invocation(verify(signed)) if body.invocation.get('acceptance') else False
    if body.invocation.get('acceptance') and not local:
        raise HTTPException(503, 'Local campaign approval is unavailable.')
    if not local and not ongoing and (not atelier_flux.LIVE_IMAGE_GENERATION_VALIDATED or
            os.getenv('LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED') != 'true' or
            os.getenv('LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED') != 'true'):
        raise HTTPException(503, 'Persistent image dispatch is disabled.')
    inputs = body.input.model_dump(mode='json')
    lifecycle = Lifecycle({'invocation':body.invocation,'signature':body.signature}, inputs)
    if lifecycle.body['provider'] != 'cloudflare' or lifecycle.body['model'] != atelier_flux.MODEL:
        raise HTTPException(409, 'Image invocation required.')
    def operation():
        from jewelry_agents.retrieval import _model_warming
        from shared.local_dialogue import _gate as existing_dialogue
        from rag.natural_dialogue import _gate as customer_dialogue
        from jewelry_agents.semantic_price_intent import _GATE as price_planner
        if (_model_warming.is_set() or any(g.availability()['busy'] for g in
                (existing_dialogue,customer_dialogue,price_planner,generation._gate))):
            raise RuntimeError('Existing task has priority')
        return atelier_flux.generate(inputs, lifecycle)
    return _image_gate.call(operation)


@router.post('/internal/atelier/persistent-image', include_in_schema=False)
def image_route(body: PersistentImage, authorization: str | None = Header(default=None)):
    from fastapi import Response
    generation.authenticate(authorization)
    try:
        value = generate_image(body)
        return Response(content=value['image'], media_type=value['metadata']['mime'],
                        headers={'X-Atelier-Image-Latency-Ms':str(value['latency_ms']),
                                 'Cache-Control':'no-store, private','X-Content-Type-Options':'nosniff'})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, 'Image was not completed; durable usage is retained.') from None
