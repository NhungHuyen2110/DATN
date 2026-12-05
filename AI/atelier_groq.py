"""Groq transport for Atelier only. No catalog probe, retry, fallback or persistence."""
import asyncio
import copy
import json
import os
import re
import time
from urllib.parse import urlsplit

import httpx

from shared.atelier_generation_contract import CreativeDraft, GenerationInput, constrained_schema, validate_draft
from shared.atelier_generation_json import AtelierJSONError, strict_json_loads
from shared.atelier_generation_diagnostics import GenerationTrace, semantic_rejection_code, semantic_rejection_details

PROVIDER = 'groq_cloud'
MODEL = 'openai/gpt-oss-120b'
ENDPOINT = 'https://api.groq.com/openai/v1/chat/completions'
HTTP_DEADLINE = 72
RESPONSE_LIMIT = 65536
OUTPUT_TOKENS = 640
GROUNDING_FIELDS = frozenset({'reference_product_ids', 'evidence_citations'})
MODEL_OUTPUT_CONTRACT = 'atelier_creative_content_v5_attributes_v1'


class AtelierGroqError(RuntimeError):
    """Only fixed codes/stages; never provider errors, headers, URLs or credentials."""
    def __init__(self, code, stage='provider', *, field=None, rule=None, expected_taxonomy_id=None, detected_taxonomy_ids=()):
        self.code, self.stage = code, stage
        self.field, self.rule = field, rule
        self.expected_taxonomy_id,self.detected_taxonomy_ids=expected_taxonomy_id,detected_taxonomy_ids
        super().__init__('Atelier Groq rejected: ' + code)


def provider_config():
    provider = os.getenv('LUMIERE_ATELIER_PROVIDER', PROVIDER)
    model = os.getenv('LUMIERE_ATELIER_MODEL', MODEL)
    endpoint = os.getenv('LUMIERE_ATELIER_GROQ_URL', ENDPOINT)
    try:
        parsed = urlsplit(endpoint)
        allowed = (parsed.scheme, parsed.hostname, parsed.port, parsed.path) == (
            'https', 'api.groq.com', None, '/openai/v1/chat/completions')
        allowed = allowed and not any((parsed.username, parsed.password, parsed.query, parsed.fragment))
    except ValueError:
        allowed = False
    if provider != PROVIDER or model != MODEL or endpoint != ENDPOINT or not allowed:
        raise AtelierGroqError('invalid_configuration', 'configuration')
    return endpoint, model


def local_status():
    """Configuration presence only. No client creation, key-value read or provider request."""
    try:
        provider_config()
        present = 'GROQ_API_KEY' in os.environ
        return {'available': present, 'provider': PROVIDER, 'model': MODEL,
                'availability_basis': 'local_configuration_only_not_provider_probe',
                'blocker': None if present else 'missing_atelier_groq_secret',
                'billing': 'free_tier_no_billing_required', 'model_download_allowed': False}
    except AtelierGroqError:
        return {'available': False, 'provider': PROVIDER, 'model': MODEL,
                'availability_basis': 'local_configuration_only_not_provider_probe',
                'blocker': 'invalid_atelier_groq_configuration',
                'billing': 'free_tier_no_billing_required', 'model_download_allowed': False}


def groq_schema(inputs):
    """Model owns creative content; server owns verified-input provenance fields."""
    result = copy.deepcopy(constrained_schema(inputs))
    for name in GROUNDING_FIELDS | physical_plan(inputs).keys():
        del result['properties'][name]
        result['required'].remove(name)
    for name, field in result['properties'].items():
        if 'const' in field:
            field['enum'] = [field.pop('const')]
        if 'enum' in field and 'type' not in field:
            field['type'] = ['integer', 'null'] if None in field['enum'] else 'integer'
    return result


def grounding_plan(inputs):
    """Select existing context before dispatch, never repair model-owned output."""
    by_alias = {c.alias: c for c in inputs.citations}
    ids = [ref.product_id for ref in inputs.references]
    aliases = [ref.citation for ref in inputs.references]
    if (not inputs.citations or inputs.citations[0].alias != 'E0' or
        by_alias['E0'].kind != 'requirement' or len(ids) != len(set(ids)) or
        len(aliases) != len(set(aliases)) or
        any(by_alias[alias].kind != 'catalog_fact' for alias in aliases)):
        raise AtelierGroqError('schema_or_request_rejection', 'input_validation')
    selected = ['E0', *aliases]  # At most three supplied verified inspiration refs.
    # Keep the bounded own-history corroboration, then other supplied context,
    # within the unchanged CreativeDraft citation limit. Never synthesize aliases.
    extra = [c for c in inputs.citations if c.alias not in selected]
    extra.sort(key=lambda c: not (c.kind == 'graph_path' and 'own history affinity' in c.summary.casefold()))
    selected.extend(c.alias for c in extra[:5-len(selected)])
    return {'reference_product_ids': ids, 'evidence_citations': selected}


def physical_plan(inputs):
    """Only attributes already fixed by validated current intent are server owned."""
    if (inputs.material_id is not None and inputs.material_id not in inputs.allowed_material_ids or
        inputs.gemstone_id is not None and inputs.gemstone_id not in inputs.allowed_gemstone_ids or
        inputs.stone_free and inputs.gemstone_id is not None):
        raise AtelierGroqError('schema_or_request_rejection','input_validation')
    result={'category_id':inputs.category_id}
    if inputs.material_id is not None:result['material_id']=inputs.material_id
    if inputs.stone_free or inputs.gemstone_id is not None:result['gemstone_id']=None if inputs.stone_free else inputs.gemstone_id
    return result


def physical_instruction(inputs):
    """Name current validated attributes; reference taxonomy remains source data."""
    categories={1:'ring',2:'necklace',3:'earrings',4:'bracelet'}
    materials={1:'925 silver',2:'10K gold',3:'14K gold',4:'18K gold',5:'18K white gold'}
    stones={1:'diamond',2:'ruby',3:'sapphire',4:'emerald',5:'moissanite',6:'CZ'}
    material=materials.get(inputs.material_id,'schema-allowed material')
    stone='no stones' if inputs.stone_free else stones.get(inputs.gemstone_id,'schema-allowed gemstone')
    return ('Current item only: '+categories[inputs.category_id]+'; '+material+'; '+stone+'. '
            'All prose must describe this item. Reference metal/gem IDs describe source products only. '
            'Omit fixed IDs. Color is palette, never a change of metal/gem identity.')


def assemble_model_draft(value, plan, physical):
    # Reject the old model contract even if its IDs/citations happen to match.
    # No provider-supplied grounding field can be discarded or overwritten.
    if type(value) is not dict or (GROUNDING_FIELDS | physical.keys()).intersection(value):
        raise AtelierGroqError('invalid_draft_schema', 'draft_schema')
    assembled = {**value, **copy.deepcopy(plan), **copy.deepcopy(physical)}
    CreativeDraft.model_validate(assembled)
    return assembled


def validated_usage(envelope):
    usage=envelope.get('usage')
    keys=('prompt_tokens','completion_tokens','total_tokens')
    if type(usage) is not dict or any(type(usage.get(k)) is not int or not 0<=usage[k]<=10**9 for k in keys):
        raise AtelierGroqError('invalid_usage','usage_validation')
    if usage['completion_tokens']>OUTPUT_TOKENS or usage['prompt_tokens']+usage['completion_tokens']!=usage['total_tokens']:
        raise AtelierGroqError('invalid_usage','usage_validation')
    details=usage.get('completion_tokens_details',{})
    reasoning=details.get('reasoning_tokens') if type(details) is dict else None
    if reasoning is not None and (type(reasoning) is not int or not 0<=reasoning<=usage['completion_tokens']):
        raise AtelierGroqError('invalid_usage','usage_validation')
    return {k:usage[k] for k in keys} | {'reasoning_tokens':reasoning}


def _client():
    transport = httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0)
    return httpx.AsyncClient(transport=transport, verify=True, trust_env=False,
                            follow_redirects=False, timeout=httpx.Timeout(HTTP_DEADLINE))


async def _post(endpoint, payload, key, trace, lifecycle=None):
    # Unlike socket timeouts, this deadline spans connect/TLS/write/read AND client close.
    # asyncio works inside the existing SourceGate worker thread; no process-wide signals.
    async with asyncio.timeout(HTTP_DEADLINE):
        trace.at('provider_client')
        async with _client() as client:
            trace.at('provider_transport')
            # Local dispatch attempted; does not assert remote receipt or billing.
            trace.record('transport_attempted')
            async with client.stream('POST', endpoint, content=payload,
                                     headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}) as response:
                trace.at('provider_http')
                trace.record('http_status', http_status=response.status_code)
                if lifecycle is not None:
                    request_id = response.headers.get('x-request-id')
                    if request_id and (not re.fullmatch(r'[A-Za-z0-9_.:-]{1,256}', request_id) or key in request_id):
                        request_id = None
                    # Record confirmed response before body/schema/semantic validation.
                    lifecycle.on_response(provider_request_id=request_id)
                if response.status_code != 200:
                    code = {400: 'schema_or_request_rejection', 401: 'authentication_failure',
                            403: 'permission_denied', 422: 'schema_or_request_rejection',
                            429: 'rate_limit_or_quota'}.get(response.status_code,
                                'provider_5xx' if response.status_code >= 500 else 'unexpected_http_status')
                    raise AtelierGroqError(code)
                trace.at('provider_body')
                raw = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    if len(raw) + len(chunk) > RESPONSE_LIMIT:
                        raise AtelierGroqError('response_too_large')
                    raw.extend(chunk)
                if key.encode('utf-8') in raw:
                    raise AtelierGroqError('possible_secret_echo')
                return bytes(raw)


def generate(inputs, system, *, lifecycle=None):
    trace = GenerationTrace('groq', 'configuration')
    key = None
    try:
        endpoint, model = provider_config()
        trace.at('input_validation')
        inputs = GenerationInput.model_validate(inputs)
        plan = grounding_plan(inputs)
        physical = physical_plan(inputs)
        system += ' Server-attached citation aliases: ' + ','.join(plan['evidence_citations']) + '.'
        system += ' '+physical_instruction(inputs)
        dto = json.dumps(inputs.model_dump(), ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        if len(dto.encode('utf-8')) > 1700 or len((system + dto).encode('utf-8')) > 3200:
            raise AtelierGroqError('input_budget_exceeded', 'input')
        trace.at('secret_validation')
        key = os.getenv('GROQ_API_KEY', '')
        if not key or not key.isascii() or any(c.isspace() for c in key):
            raise AtelierGroqError('missing_or_invalid_secret', 'configuration')
        trace.at('request_serialization')
        payload = {'model': model, 'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': dto}],
                   'response_format': {'type': 'json_schema', 'json_schema': {'name': MODEL_OUTPUT_CONTRACT,
                                       'strict': True, 'schema': groq_schema(inputs)}},
                   'reasoning_effort': 'low', 'include_reasoning': False, 'stream': False,
                   'max_completion_tokens': OUTPUT_TOKENS}
        wire = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        if lifecycle is not None:
            lifecycle.before_dispatch(wire)  # Authenticated CAS callback commits before I/O.
        start = time.monotonic()
        raw = asyncio.run(_post(endpoint, wire, key, trace) if lifecycle is None else _post(endpoint, wire, key, trace, lifecycle))
        trace.at('provider_envelope')
        envelope = strict_json_loads(raw, stage='provider_envelope')
        if key in json.dumps(envelope, ensure_ascii=False):
            raise AtelierGroqError('possible_secret_echo')
        if lifecycle is not None:
            lifecycle.on_response(envelope=envelope)
        if type(envelope) is not dict or envelope.get('model') != model:
            raise AtelierGroqError('invalid_envelope_or_model_mismatch')
        trace.at('usage_validation')
        usage=validated_usage(envelope)
        trace.record('passed',usage=usage)
        trace.at('provider_envelope')
        choices = envelope.get('choices')
        if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
            raise AtelierGroqError('invalid_choices')
        choice = choices[0]
        if choice.get('finish_reason') != 'stop':
            raise AtelierGroqError('incomplete_completion')
        message = choice.get('message')
        if type(message) is not dict or type(message.get('content')) is not str or message.get('tool_calls') or message.get('refusal'):
            raise AtelierGroqError('invalid_message')
        trace.at('message_content')
        value = strict_json_loads(message['content'], stage='message_content')
        if key in json.dumps(value, ensure_ascii=False):
            raise AtelierGroqError('possible_secret_echo')
        trace.at('draft_schema')
        value = assemble_model_draft(value, plan, physical)
        trace.at('draft_semantics')
        try:
            draft = validate_draft(value, inputs)
        except (ValueError, KeyError, TypeError) as error:
            raise AtelierGroqError(semantic_rejection_code(error),'draft_semantics',**semantic_rejection_details(error)) from None
        reasoning=usage['reasoning_tokens']
        elapsed = time.monotonic() - start
        if elapsed > HTTP_DEADLINE:
            raise AtelierGroqError('total_deadline_exceeded')
        trace.at('provider_complete')
        trace.record('passed', usage={k: usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')} |
                     {'reasoning_tokens': reasoning})
        return {'draft': draft.model_dump(), 'provider': {'provider': PROVIDER, 'model': model,
                    'billing': 'free_tier_no_billing_required', 'model_download_allowed': False},
                'generation': {'llm_generated': True, 'elapsed_seconds': round(elapsed, 3),
                    'output_tokens': usage['completion_tokens'], 'max_output_tokens': OUTPUT_TOKENS,
                    'prompt_version': 'atelier-3.3B.1R-v1',
                    'reference_and_citation_ownership': 'server_selected_input_provenance',
                    'model_output_contract': MODEL_OUTPUT_CONTRACT,
                    'usage': {k: usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')} | {'reasoning_tokens': reasoning},
                    'finish_reason': 'stop', 'json_validation': {'provider_envelope': 'unique_keys',
                        'message_content': 'unique_keys', 'encoding': 'utf8_strict', 'schema': 'constrained_draft_validated'}}}
    except AtelierGroqError as error:
        trace.record(error.code,field=error.field,rule=error.rule,
            expected_taxonomy_id=error.expected_taxonomy_id,detected_taxonomy_ids=error.detected_taxonomy_ids)
        raise
    except AtelierJSONError as error:
        trace.record(error.code)
        raise AtelierGroqError(error.code, error.stage) from None
    except (TimeoutError, httpx.TimeoutException):
        trace.record('total_deadline_or_timeout')
        raise AtelierGroqError('total_deadline_or_timeout') from None
    except (httpx.RequestError, OSError):
        trace.record('network_or_tls_failure')
        raise AtelierGroqError('network_or_tls_failure') from None
    except (ValueError, KeyError, TypeError):
        trace.record('invalid_provider_response_or_draft')
        raise AtelierGroqError('invalid_provider_response_or_draft') from None
    except BaseException:
        trace.record('unclassified_failure')
        raise
    finally:
        key = None
