"""Generate transient proposals from server-owned RAG; never trust client context."""
from datetime import datetime, timedelta, timezone
import json
import os
import time
import uuid
import requests
from fastapi import HTTPException
from sqlalchemy import select
from app.models import Material, Gemstone
from app.routers.auth import get_current_user
from app.routers.atelier_rag import RetrievalRequest
from app.services import atelier_rag as rag, atelier_recommendation as ranking, design_intent
from app.services.personalization import fingerprint
from shared.atelier_generation_contract import GenerationInput, DesignProposal, validate_draft, GEN_VERSION
from shared.atelier_generation_json import AtelierJSONError, strict_json_loads
from shared.atelier_generation_diagnostics import GenerationTrace, semantic_rejection_code, semantic_rejection_details
from app.services.atelier_explanation import grounded_explanation

TTL_SECONDS = 120
IMAGES = {1: '../assets/images/atelier-inspiration.jpg', 2: '../assets/images/products/SP000011.webp',
          3: '../assets/images/products/SP000003.webp', 4: '../assets/images/products/SP000006.webp'}


def ai_request(path, payload=None, scope=None):
    trace = GenerationTrace('business', {'generation-status': 'private_status', 'generate': 'private_generate',
                                       'acceptance-finish': 'private_finish'}.get(path, 'unknown'))
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if not token:
        trace.record('private_configuration_missing')
        raise HTTPException(503, 'Chưa có provider Atelier được phép sử dụng.')
    url = os.getenv('LUMIERE_AI_INTERNAL_URL', 'http://ai-api:8000').rstrip('/') + '/internal/atelier/' + path
    remote_status = None
    try:
        from contextlib import ExitStack
        with ExitStack() as resources:
            method = requests.get if payload is None else requests.post
            kwargs = {'json': payload} if payload is not None else {}
            if path == 'persistent-generate':
                from urllib.parse import urlsplit
                parsed = urlsplit(os.getenv('LUMIERE_AI_INTERNAL_URL', 'http://ai-api:8000'))
                if parsed.scheme not in ('http','https') or not parsed.hostname or any((parsed.username,parsed.password,parsed.query,parsed.fragment)) or parsed.path not in ('','/'):
                    raise ValueError('Invalid private AI destination')
                session = resources.enter_context(requests.Session())
                session.trust_env = False
                method, kwargs['allow_redirects'] = session.post, False
            headers = {'Authorization': 'Bearer ' + token}
            if scope:
                headers['X-Atelier-Acceptance-Scope'] = scope
            with method(url, headers=headers, timeout=(1, 80 if payload is not None else 5),
                        stream=True, **kwargs) as response:
                remote_status = response.status_code
                trace.record('http_status', http_status=remote_status)
                if path == 'persistent-generate' and remote_status != 200:
                    raise ValueError('Private generation response rejected')
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_content(8192):
                    raw.extend(chunk)
                    if len(raw) > 65536:
                        raise ValueError('Unbounded generation response')
                value = strict_json_loads(bytes(raw), stage='ai_envelope')
                trace.record('passed', http_status=remote_status)
                return value
    except (requests.RequestException, ValueError, TypeError) as error:
        code = (error.code if isinstance(error, AtelierJSONError) else
                'private_timeout' if isinstance(error, getattr(requests, 'Timeout', ())) else
                'private_http_rejected' if type(remote_status) is int and remote_status >= 400 else
                'private_network_failure' if isinstance(error, requests.RequestException) else 'private_response_rejected')
        trace.record(code, http_status=remote_status)
        raise HTTPException(503, 'AI chưa tạo được phương án hợp lệ. Brief được giữ nguyên; vui lòng thử lại sau.') from None


def provider_status(scope=None):
    try:
        return ai_request('generation-status', scope=scope)
    except HTTPException:
        return {'available': False, 'provider': 'groq_cloud', 'model': 'openai/gpt-oss-120b',
                'generation_enabled': False, 'blocker': 'atelier_private_ai_or_groq_configuration_unavailable',
                'billing': 'free_tier_no_billing_required', 'model_download_allowed': False}


def private_field(field):
    return field in rag.PRIVATE_FIELDS or field.endswith('-description')


def make_model_input(grounded, initial, variation, allowed):
    brief = initial['current_design_intent']['brief']
    form = brief['form']
    bundle = {'category': form['category'], 'material': form.get('material'), 'gemstone': form.get('gemstone'),
              'stone_policy': brief['stone_policy'], 'dimensions': brief['dimensions'],
              'public_requirements': {k: v for k, v in form.items() if not private_field(k)}}
    category_eid = 'GB-' + rag.digest(bundle)[:24]
    grounded['evidence'].append({'evidence_id': category_eid, 'kind': 'requirement', 'source_id': 'current-intent',
        'product_id': None, 'facts': bundle, 'trust': 'customer_request_not_fact', 'usable_as_instruction': False})
    aliases = {'E0': category_eid}
    citations = [{'alias': 'E0', 'kind': 'requirement', 'summary': 'current intent takes priority'}]
    refs = []
    facts_by_pid = {e['product_id']: e for e in grounded['verified_facts']}
    for ref in grounded['inspiration_references'][:3]:
        fact = facts_by_pid[ref['product_id']]
        alias = 'E' + str(len(aliases))
        aliases[alias] = fact['evidence_id']
        citations.append({'alias': alias, 'kind': 'catalog_fact', 'summary': 'inspiration only; not full brief match'})
        attrs = fact['facts']['taxonomy_ids']
        refs.append({'product_id': ref['product_id'], 'material_id': attrs['material'],
                     'gemstone_id': attrs['gemstone'], 'citation': alias})
    # One bounded preference corroboration can inform the explanation without
    # exposing owners, raw history identifiers or a fabricated customer persona.
    affinity = next((e for e in grounded['evidence'] if e['kind'] == 'graph_path'
                     and e['facts'].get('path_type') == 'own_history_affinity'), None)
    if affinity:
        alias = 'E' + str(len(aliases)); aliases[alias] = affinity['evidence_id']
        citations.append({'alias': alias, 'kind': 'graph_path', 'summary': 'own history affinity ' + affinity['facts']['dimension']})
    visual = {'occasion', 'audience', 'theme', 'season', 'style', 'color', 'ring-shape', 'ring-stone-shape',
              'necklace-chain', 'pendant', 'necklace-stones', 'bracelet-style', 'charm', 'earring-type',
              'earring-shape', 'earring-lock', 'earring-symmetry', 'ring-mode', 'ring-engrave'}
    inputs = GenerationInput(category_id=int(form['category']), material_id=int(form['material']) if form.get('material') else None,
        gemstone_id=int(form['gemstone']) if form.get('gemstone') else None, stone_free=brief['stone_policy'] == 'without_stones',
        controls={k: v for k, v in form.items() if k in visual},
        private_fields_retained_locally=[k for k in form if private_field(k)], references=refs, citations=citations,
        allowed_material_ids=allowed['material'], allowed_gemstone_ids=allowed['gemstone'], variation=variation)
    # Never truncate private requirements or numeric constraints. The model gets
    # a compact visual task; the complete exact brief is retained in the response.
    if len(json.dumps(inputs.model_dump(), ensure_ascii=False, separators=(',', ':')).encode()) > 1700:
        raise HTTPException(422, 'Brief vượt giới hạn context generation an toàn; hãy giảm các lựa chọn cảm hứng hoặc chia nhỏ yêu cầu.')
    return inputs, aliases


def current_snapshot(db, user, cookie, request):
    current_user = get_current_user(lumiere_session=cookie, db=db)
    if current_user.id != user.id or current_user.role.name != 'customer':
        raise HTTPException(409, 'Phiên tài khoản đã thay đổi.')
    context = design_intent.context(db, user.id, cookie)
    current = context['current_design_intent']
    design_intent.check_binding(cookie, request.session_binding)
    if not current['brief'] or current['revision'] != request.expected_revision:
        raise HTTPException(409, 'Brief đã thay đổi; vui lòng dùng bản mới nhất.')
    form = current['brief']['form']
    mapped = {r['field'] for r in current['mapping']['catalog_references']}
    if any(field in form and field not in mapped for field in ('category', 'material', 'gemstone')):
        raise HTTPException(409, 'Taxonomy đã thay đổi; cần xác nhận lại brief.')
    return context


def check_ttl(grounded, start):
    issued = datetime.fromisoformat(grounded['diagnostics']['issued_at_utc'])
    age = (datetime.now(timezone.utc) - issued).total_seconds()
    if not 0 <= age <= TTL_SECONDS or time.monotonic() - start > TTL_SECONDS:
        raise HTTPException(409, 'Context đã hết hạn; vui lòng tạo lại.')


def verify_fresh(db, user, cookie, request, initial, grounded, start):
    check_ttl(grounded, start)
    db.expire_all()
    latest = current_snapshot(db, user, cookie, request)
    if (latest['current_design_intent']['brief'] != initial['current_design_intent']['brief'] or
        fingerprint(latest['long_term_preference_profile']) != fingerprint(initial['long_term_preference_profile'])):
        raise HTTPException(409, 'Brief hoặc bằng chứng sở thích đã thay đổi; hãy tạo lại.')
    products = ranking.catalog(db)
    for source in grounded['source_references']:
        if source['store'] == 'postgresql':
            pid = int(source['locator'].split('/')[-1])
            if pid not in products or rag.signature(products[pid]) != source['version']:
                raise HTTPException(409, 'Mẫu tham khảo đã thay đổi; hãy tạo lại với dữ liệu mới.')
    return latest


def taxonomy(db):
    values, signature = {}, {}
    for name, model in [('material', Material), ('gemstone', Gemstone)]:
        expected = design_intent.TAXONOMY[name][3]
        values[name] = {p.id: p.name for p in db.scalars(select(model)).all() if expected.get(p.id) == p.name}
        signature[name] = values[name]
    return values, rag.digest(signature)


def assemble_proposal(inputs, aliases, grounded, latest, fresh_names, request, generated, cookie):
    # Preserve every raw draft check, including its rationale, before final assembly.
    draft = validate_draft(generated['draft'], inputs)
    reason, reason_aliases = grounded_explanation(inputs, aliases, grounded['evidence'], fresh_names)
    form = latest['current_design_intent']['brief']['form']
    citations = {e['evidence_id']: e for e in grounded['evidence']}
    # One shared citation list: retain valid creative citations and add only used rationale aliases.
    selected_aliases = list(dict.fromkeys([*draft.evidence_citations, *reason_aliases]))
    selected_evidence = [citations[aliases[a]] for a in selected_aliases]
    private = [{'field': k, 'value': v, 'handling': 'verbatim_retained_locally_not_sent_to_model',
                'interpretation': 'not_interpreted_by_model; requires_review'} for k, v in form.items() if private_field(k)]
    proposal = {'schema_version': GEN_VERSION, 'proposal_id': str(uuid.uuid4()), 'persistence': 'transient_response_only',
        'brief_revision': request.expected_revision, 'session_binding': design_intent.binding(cookie),
        'context_id': grounded['context_id'], 'strategy': request.strategy,
        'issued_at_utc': datetime.now(timezone.utc).isoformat(),
        'expires_at_utc': (datetime.fromisoformat(grounded['diagnostics']['issued_at_utc']) + timedelta(seconds=TTL_SECONDS)).isoformat(),
        'design_name': draft.design_name, 'description': draft.description, 'category_id': inputs.category_id,
        'visual_style': {'text': draft.visual_style, 'classification': 'creative_design_proposal'},
        'specifications': {'customer_form': form, 'dimensions': latest['current_design_intent']['brief']['dimensions'],
                           'classification': 'customer_requirements_not_verified_product_specs'},
        'material': {'id': draft.material_id, 'name': fresh_names['material'].get(draft.material_id),
                     'classification': 'customer_requirement' if inputs.material_id is not None else 'creative_proposal'},
        'gemstone': {'id': draft.gemstone_id, 'name': fresh_names['gemstone'].get(draft.gemstone_id),
                     'stone_free_requested': inputs.stone_free,
                     'classification': 'customer_requirement' if inputs.gemstone_id is not None or inputs.stone_free else 'creative_proposal'},
        'personalization': {'reason': reason, 'classification': 'grounded_requirements_not_human_relevance',
                            'current_intent_fields': sorted(form),
                            'grounded_history_affinity': [e['facts'] for e in grounded['evidence'] if e['kind'] == 'graph_path' and e['facts'].get('path_type') == 'own_history_affinity'],
                            'history_may_override_current': False},
        'evidence': grounded['evidence'], 'evidence_citations': selected_evidence,
        'verified_facts': grounded['verified_facts'], 'source_references': grounded['source_references'],
        'reference_products': [r for r in grounded['inspiration_references'] if r['product_id'] in draft.reference_product_ids],
        'unknowns': sorted(set(grounded['unknowns']) | {p['field'] for p in private}),
        'private_requirements': private, 'image_generation_prompt': draft.image_generation_prompt,
        'image': {'url': IMAGES[inputs.category_id], 'status': 'placeholder', 'generated': False},
        'manufacturing_price': {'status': 'undetermined', 'amount_vnd': None}, 'manufacturing_feasibility': 'not_assessed',
        'provider': generated['provider'], 'generation': generated['generation'], 'source_status': grounded['source_status'],
        'policy': {'private_values_sent_to_model': False, 'client_context_accepted': False,
                   'images_generated': False, 'official_design_persisted': False, 'custom_checkout_enabled': False,
                   'raw_private_requests_require_review': bool(private)}}
    proposal = DesignProposal.model_validate(proposal).model_dump(mode='json')
    if len(json.dumps(proposal, ensure_ascii=False).encode()) > 65536:
        raise HTTPException(503, 'Phương án vượt giới hạn response an toàn.')
    return proposal


def create(db, user, cookie, request):
    trace = GenerationTrace('business', 'request_lock')
    # A nonblocking lock around the WHOLE request: do not move SQLAlchemy sessions
    # into SourceGate workers and do not queue duplicate expensive retrievals.
    if not _request_lock.acquire(blocking=False):
        trace.record('request_busy')
        raise HTTPException(503, 'Atelier đang tạo một phương án; vui lòng thử lại sau.')
    controlled, ticket, scope = False, None, None
    try:
        from shared.atelier_acceptance import scope_tag, PipelineLatch
        latch = PipelineLatch()
        start = time.monotonic()
        trace.at('initial_snapshot')
        initial = current_snapshot(db, user, cookie, request)
        db.rollback()
        scope = scope_tag(os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', ''), user.id, design_intent.binding(cookie))
        trace.at('private_status')
        status = provider_status(scope)
        if status.get('generation_enabled') is not True:
            raise HTTPException(503, 'Tính năng tạo thiết kế AI hiện chưa được mở. Brief của bạn được giữ nguyên.')
        controlled = status.get('controlled_acceptance') is True
        if controlled:
            trace.at('latch_begin')
            try:
                latch.begin()
            except RuntimeError:
                raise HTTPException(503, 'Phiên nghiệm thu đã đóng hoặc đang xử lý.') from None
        trace.at('retrieval')
        grounded = rag.retrieve(db, user, cookie, RetrievalRequest(expected_revision=request.expected_revision,
            session_binding=request.session_binding, mode='design_inspiration', strategy=request.strategy, limit=3))
        trace.at('pre_freshness')
        verify_fresh(db, user, cookie, request, initial, grounded, start)
        trace.at('taxonomy_before')
        names, taxonomy_hash = taxonomy(db)
        trace.at('dto_assembly')
        inputs, aliases = make_model_input(grounded, initial, request.variation, {k: sorted(v) for k, v in names.items()})
        trace.at('ttl_before')
        check_ttl(grounded, start)
        db.rollback()
        trace.at('private_generate')
        generated = ai_request('generate', inputs.model_dump(), scope=scope)
        if controlled:
            trace.at('ticket_validation')
            ticket = generated.pop('_acceptance_ticket', None)
            if not isinstance(ticket, str) or len(ticket) != 32:
                raise HTTPException(503, 'Phiên nghiệm thu không có xác nhận hợp lệ.')
        trace.at('downstream_draft')
        try:
            if generated['generation']['llm_generated'] is not True:
                raise ValueError('Not a model generation')
            validate_draft(generated['draft'], inputs)
        except (ValueError, KeyError, TypeError) as error:
            trace.record(semantic_rejection_code(error),**semantic_rejection_details(error))
            raise HTTPException(503, 'Kết quả AI không đạt kiểm tra grounding; chưa có phương án hợp lệ.') from None
        trace.at('post_freshness')
        latest = verify_fresh(db, user, cookie, request, initial, grounded, start)
        trace.at('taxonomy_after')
        fresh_names, fresh_hash = taxonomy(db)
        if fresh_hash != taxonomy_hash:
            raise HTTPException(409, 'Danh mục vật liệu/đá đã thay đổi; hãy tạo lại.')
        trace.at('proposal_assembly')
        try:
            proposal = assemble_proposal(inputs, aliases, grounded, latest, fresh_names, request, generated, cookie)
        except (ValueError, KeyError, TypeError):
            raise HTTPException(503, 'Bằng chứng hiện tại chưa đủ để tạo phương án có căn cứ.') from None
        db.rollback()
        if controlled:
            trace.at('completion_ack')
            if ai_request('acceptance-finish', {'ticket': ticket, 'accepted': True}, scope=scope) != {'completed': True}:
                raise HTTPException(503, 'Phiên nghiệm thu chưa hoàn tất.')
            trace.at('latch_complete')
            latch.complete()
        trace.at('business_complete')
        trace.record('passed')
        return proposal
    except BaseException as error:
        trace.record('business_rejected' if isinstance(error, HTTPException) else 'business_internal_failure',
                     http_status=error.status_code if isinstance(error, HTTPException) else None)
        if controlled:
            try:
                ai_request('acceptance-finish', {'ticket': ticket, 'accepted': False}, scope=scope)
            except Exception:
                pass  # Durable Business pending marker prevents another scoped attempt.
        raise
    finally:
        _request_lock.release()


import threading
_request_lock = threading.Lock()
