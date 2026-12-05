"""Atelier retrieval/context only. Separate reranking; existing Hybrid API unchanged."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
import time
import requests
from fastapi import HTTPException
from app.routers.auth import get_current_user
from app.services import design_intent
from app.services import atelier_recommendation as engine
from app.services.personalization import fingerprint
from shared.atelier_ranking import behavioral_score, content_scores, fuse
from shared.atelier_rag_contract import RagSourcesRequest, RagSourcesResponse, GroundedDesignContext, VERSION

MAX_CONTEXT_BYTES = 48_000
PRIVATE_FIELDS = {'notes', 'lettering-text', 'ring-engraving-1', 'ring-engraving-2',
                  'earring-left-design', 'earring-right-design'}
SUBJECTIVE = {'occasion', 'theme', 'season', 'color'}
STRATEGIES = {'vector_only': ['semantic'], 'kg_only': ['kg'],
              'hybrid': ['content', 'semantic', 'kg', 'behavior']}
RELATIONSHIPS = {'category': 'BELONGS_TO', 'material': 'MADE_OF', 'gemstone': 'HAS_GEMSTONE',
                 'collection': 'IN_COLLECTION', 'brand': 'HAS_BRAND'}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def empty_sources(status):
    return {'semantic': {}, 'kg': {}, 'catalog_graph': {},
            'status': dict.fromkeys(('semantic', 'kg', 'catalog_graph'), status), 'identity': {}}


def fetch_sources(payload):
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if not token:
        return empty_sources('not_configured')
    try:
        url = os.getenv('LUMIERE_AI_INTERNAL_URL', 'http://ai-api:8000').rstrip('/')
        with requests.post(url + '/internal/atelier/rag-sources', json=payload,
                           headers={'Authorization': 'Bearer ' + token}, timeout=(1, 10), stream=True) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_content(8192):
                data.extend(chunk)
                if len(data) > 750_000:
                    raise ValueError('Source response budget exceeded')
            result = RagSourcesResponse.model_validate(json.loads(data)).model_dump()
        allowed = {str(p['id']) for p in payload['candidates']}
        if any(set(result[name]) - allowed for name in ('semantic', 'kg', 'catalog_graph')):
            raise ValueError('Remote evidence escaped candidate scope')
        return result
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return empty_sources('retrieval_unavailable')


def signature(product):
    p = product['model']
    return digest([product['attributes'], product['reviews'], product['text'], str(p.sale_price), p.stock, p.is_visible])


def compare_requirements(product, context):
    """Every selected requirement gets a match, known difference or unknown."""
    current = context['current_design_intent']
    form, brief = current['brief']['form'], current['brief']
    matches, differences, unknown = [], [], []
    mapped = {r['field'] for r in current['mapping']['catalog_references']}
    for field, value in form.items():
        if field in ('category', 'material', 'gemstone'):
            if field not in mapped:
                unknown.append(field)
            elif product['attributes'][field] == int(value):
                matches.append(field)
            else:
                differences.append(field)
        elif field == 'budget':
            (matches if product['model'].sale_price <= int(brief['budget_vnd']) else differences).append('catalog_price_vs_budget')
        elif field in ('style', 'audience'):
            label = 'Style' if field == 'style' else 'Audience'
            (matches if label + ':' + value in product['reviews'] else unknown).append(field)
        elif field == 'ring-mode' and value == 'single' or field == 'ring-engrave' and value == 'no':
            # These disabled controls add no manufacturing requirement.
            continue
        else:
            unknown.append(field)
    if brief['stone_policy'] == 'without_stones':
        unknown.append('stone_policy')
    if product['model'].stock <= 0:
        differences.append('out_of_stock')
    return sorted(set(matches)), sorted(set(differences)), sorted(set(unknown))


def admit_remote(remote, payload, initial_signatures, products, same_history):
    """Revalidate identity, every displayed edge and evidence allocation after IO."""
    allowed = {str(p['id']) for p in payload['candidates']}
    seeds = {p['id'] for p in payload['reference_seeds']}
    anchors = {(a['id'], a['evidence_key']): a for a in payload['anchors']}
    suppressed = set(payload['suppressed_dimensions'])
    fresh = {pid for pid, p in products.items() if signature(p) == initial_signatures.get(pid)}
    result = empty_sources('not_admitted')
    result['status'], result['identity'] = dict(remote['status']), remote['identity']
    usable = {'available', 'partial_evidence'}
    enabled = set(payload['components'])
    discarded = Counter()
    for pid in allowed:
        ident = int(pid)
        if ident not in fresh:
            discarded['changed_candidate'] += 1
            continue
        p = products[ident]
        if 'semantic' in enabled and remote['status'].get('semantic') in usable and pid in remote['semantic']:
            result['semantic'][pid] = remote['semantic'][pid]
        paths = remote['catalog_graph'].get(pid) if 'kg' in enabled and remote['status'].get('catalog_graph') in usable else None
        if paths is not None:
            valid = []
            for path in paths:
                seed = products.get(path['seed_product_id'])
                dimension = path['dimension']
                if (path['candidate_product_id'] == ident and path['seed_product_id'] in seeds
                    and path['seed_product_id'] in fresh and seed['model'].is_visible
                    and path['relationship'] == RELATIONSHIPS[dimension]
                    and seed['attributes'].get(dimension) == path['value'] == p['attributes'].get(dimension)):
                    valid.append(path)
                else:
                    discarded['changed_catalog_path'] += 1
            if valid:
                result['catalog_graph'][pid] = valid
        kg = remote['kg'].get(pid) if 'kg' in enabled and remote['status'].get('kg') in usable else None
        if kg is None:
            continue
        if not same_history:
            discarded['history_changed'] += 1
            continue
        tokens = {a['evidence_key'] + ':' + d for a in payload['anchors'] for d in a['attributes'] if d not in suppressed}
        if len(set(kg['consumed_tokens'])) != len(kg['consumed_tokens']) or set(kg['consumed_tokens']) - tokens:
            discarded['invalid_kg_tokens'] += 1
            continue
        valid = True
        for path in kg['paths']:
            anchor = anchors.get((path.get('source_product_id'), path.get('evidence_key')))
            d, value = path.get('dimension'), path.get('value')
            source = products.get(path.get('source_product_id'))
            if (not anchor or source is None or source['id'] not in fresh or d in suppressed
                or d not in set(RELATIONSHIPS) | {'Style', 'Audience'}
                or path.get('candidate_product_id') != ident or path.get('source') != anchor['source']
                or path.get('token') not in kg['consumed_tokens']):
                valid = False
                break
            if d in ('Style', 'Audience'):
                for obj, side in ((source, 'left'), (p, 'right')):
                    proof = obj['reviews'].get(d + ':' + str(value))
                    if not proof or any(path.get('provenance', {}).get(side, {}).get(k) != proof.get(k)
                                        for k in ('review_id', 'review_version', 'source_reference_sha256')):
                        valid = False
            elif (source['attributes'].get(d) != value or p['attributes'].get(d) != value
                  or any(path.get('provenance', {}).get(side, {}).get('projection_owner') != 'lumiere-products-v1' for side in ('left', 'right'))):
                valid = False
        if valid:
            result['kg'][pid] = kg
        else:
            discarded['changed_personal_path'] += 1
    if discarded:
        # This records rejection rather than claiming the original remote status is fresh.
        result['status']['revalidation'] = 'discarded_stale_evidence'
    return result, dict(discarded)


def rerank(products, context, remote, request, configured):
    enabled = STRATEGIES[request.strategy]
    content = content_scores(products, engine.query_text(context)) if 'content' in enabled else {}
    history = context['long_term_preference_profile']['evidence']
    suppressed = context['retrieval_input']['suppressed_historical_dimensions']
    rows = []
    for p in products:
        pid = str(p['id'])
        semantic = remote['semantic'].get(pid) if 'semantic' in enabled else None
        kg = remote['kg'].get(pid) if 'kg' in enabled else None
        catalog_paths = remote['catalog_graph'].get(pid, []) if 'kg' in enabled else []
        graph_relevance = kg['score'] if kg is not None else len({v['dimension'] for v in catalog_paths}) / 5 if catalog_paths else None
        # Pure-source experiments never silently fall back to a different source.
        if request.strategy == 'vector_only' and semantic is None or request.strategy == 'kg_only' and graph_relevance is None:
            continue
        consumed = kg['consumed_tokens'] if kg is not None else []
        behavior, usage = behavioral_score(p, history, suppressed, consumed) if 'behavior' in enabled else (None, [])
        if set(consumed) & {e['token'] for e in usage}:
            raise ValueError('KG and Behavior evidence overlap')
        scores = dict(content=content.get(p['id']), semantic=semantic, kg=graph_relevance, behavior=behavior)
        fused = fuse(scores, configured, enabled)
        if fused['score'] is None:
            continue
        matches, differences, unknown = compare_requirements(p, context)
        compatibility = len(matches) / max(1, len(matches) + len(differences) + len(unknown))
        # Reliability is categorical source admission, never a probability that a
        # subjective preference or manufacturing claim is true.
        provenance_coverage = (1 + bool(catalog_paths or kg is not None) + (semantic is not None)) / 3
        score = .70 * fused['score'] + .20 * compatibility + .10 * provenance_coverage
        rows.append({'product_id': p['id'], 'score': score, 'matches': matches,
                     'differences': differences, 'unknowns': unknown,
                     'ranking': {'hybrid_relevance': fused['score'], 'compatibility': compatibility,
                                 'provenance_coverage': provenance_coverage, 'component_scores': scores,
                                 'effective_weights': fused['effective_weights'], 'kg_token_count': len(consumed),
                                 'behavior_token_count': len(usage)},
                     'attributes': p['attributes']})
    selected = []
    # Same ProductID occurs once. Greedy taxonomy MMR diversifies inspirations;
    # exact facts with different ProductIDs remain distinct catalog products.
    while rows and len(selected) < request.limit:
        for row in rows:
            similarities = [sum(row['attributes'][d] == s['attributes'][d] for d in ('material', 'gemstone', 'collection', 'brand')) / 4 for s in selected]
            row['mmr_score'] = .85 * row['score'] - .15 * max(similarities, default=0)
        chosen = max(rows, key=lambda r: (r['mmr_score'], -r['product_id']))
        rows.remove(chosen)
        selected.append(chosen)
    return selected


def build_context(context, request, selected, products, remote, diagnostics, configured):
    current = context['current_design_intent']
    source_refs = [{'source_id': 'current-intent', 'store': 'customer_requirement',
                    'locator': 'own_current_design_intent', 'version': str(current['revision']), 'verification': 'customer_supplied'}]
    evidence, requirements, references = [], [], []
    for field, value in current['brief']['form'].items():
        private = field in PRIVATE_FIELDS or field.endswith('-description')
        value = None if private else value
        eid = 'AR-' + digest([field, value])[:24]
        classification = 'private_text_omitted' if private else 'inspiration_request' if field in SUBJECTIVE else 'hard_constraint'
        requirements.append({'field': field, 'requested_value': value, 'classification': classification, 'evidence_id': eid})
        evidence.append({'evidence_id': eid, 'kind': 'requirement', 'source_id': 'current-intent',
                         'facts': {'field': field, 'requested_value': value}, 'trust': 'customer_request_not_fact'})
    source_refs += [{'source_id': 'graph-projection', 'store': 'neo4j', 'locator': 'owned_fixed_depth_product_attribute_paths',
                     'version': 'admitted_evidence_sha256:' + digest([remote['catalog_graph'], remote['kg']]), 'verification': 'postgres_correlated_projection'},
                    {'source_id': 'semantic-index', 'store': 'qdrant', 'locator': remote['identity'].get('collection', 'runtime_collection_unavailable'),
                     'version': remote['identity'].get('scope', 'runtime contract; no frozen index identity'), 'verification': 'similarity_only'}]
    for row in selected:
        pid, ids = row['product_id'], []
        p, model = products[pid], products[pid]['model']
        source_id = 'catalog-' + str(pid)
        source_refs.append({'source_id': source_id, 'store': 'postgresql', 'locator': 'products/' + str(pid),
                            'version': signature(p), 'verification': 'authoritative_catalog'})
        eid = 'AF-' + digest([pid, signature(p)])[:24]
        facts = {'taxonomy_ids': p['attributes'], 'catalog_sale_price_vnd': str(model.sale_price),
                 'stock': model.stock, 'is_visible': model.is_visible, 'price_scope': 'existing_product_only',
                 'positive_review_proofs': p['reviews']}
        evidence.append({'evidence_id': eid, 'kind': 'catalog_fact', 'source_id': source_id,
                         'product_id': pid, 'facts': facts, 'trust': 'verified_catalog'})
        ids.append(eid)
        if str(pid) in remote['semantic']:
            eid = 'AS-' + digest([pid, remote['semantic'][str(pid)]])[:24]
            evidence.append({'evidence_id': eid, 'kind': 'semantic_reference', 'source_id': 'semantic-index',
                             'product_id': pid, 'facts': {'similarity_score': remote['semantic'][str(pid)],
                             'does_not_verify_product_attributes': True}, 'trust': 'similarity_only'})
            ids.append(eid)
        paths = remote['catalog_graph'].get(str(pid), [])[:2]
        personal = (remote['kg'].get(str(pid)) or {}).get('paths', [])[:2]
        for index, path in enumerate(paths + personal):
            # No raw history key, graph key, customer ID or raw graph property is
            # exported to the 3.3B context. Provenance stays bound by opaque hash.
            facts = {'dimension': path['dimension'], 'value': path['value'],
                     'path_type': 'catalog_reference' if index < len(paths) else 'own_history_affinity',
                     'provenance_sha256': path.get('provenance_sha256') or digest(path.get('provenance', {})),
                     'asserts_manufacturability': False}
            eid = 'AG-' + digest([pid, facts])[:24]
            if eid not in ids:
                evidence.append({'evidence_id': eid, 'kind': 'graph_path', 'source_id': 'graph-projection',
                                 'product_id': pid, 'facts': facts, 'trust': 'corroboration_only'})
                ids.append(eid)
        references.append({**{k: row[k] for k in ('product_id', 'score', 'mmr_score', 'matches', 'differences', 'unknowns', 'ranking')},
                           'purpose': request.mode, 'evidence_ids': ids,
                           'available_for_purchase_under_brief': engine.eligibility(p, context)[0] == 'eligible'})
    unknowns = sorted({r['field'] for r in requirements if r['classification'] == 'private_text_omitted'} |
                      {r['field'] for r in current['mapping']['unsupported_attributes']
                       if not (r['field'] == 'ring-engrave' and current['brief']['form'].get('ring-engrave') == 'no')
                       and not (r['field'] == 'ring-mode' and current['brief']['form'].get('ring-mode') == 'single')} |
                      {field for r in references for field in r['unknowns']} |
                      ({'stone_policy'} if current['brief']['stone_policy'] == 'without_stones' else set()) |
                      {'manufacturing_feasibility', 'new_design_price', 'subjective_relevance', 'verified_specialist_knowledge'})
    result = {'context_id': digest([current['session_binding'], current['revision'], current['brief'], request.mode, request.strategy,
                                   evidence, source_refs, configured, [r['ranking'] for r in references]]),
              'brief_revision': current['revision'], 'session_binding': current['session_binding'],
              'mode': request.mode, 'strategy': request.strategy, 'customer_requirements': requirements,
              'design_constraints': {'category_id': int(current['brief']['form']['category']),
                                     'budget_vnd': current['brief']['budget_vnd'], 'dimensions': current['brief']['dimensions'],
                                     'stone_policy': current['brief']['stone_policy'],
                                     'history_may_override_current': False, 'constraint_source': 'postgresql_current_intent',
                                     'inspiration_is_not_a_purchase_match': request.mode == 'design_inspiration'},
              'evidence': evidence, 'verified_facts': [e for e in evidence if e['kind'] == 'catalog_fact'],
              'inspiration_references': references, 'source_references': source_refs, 'unknowns': unknowns,
              'source_status': remote['status'],
              'knowledge_base': {'schema_version': 'atelier-specialist-kb-v1', 'entries': [], 'status': 'no_verified_entries'},
              'policy': {'consumer': 'Phase 3.3B', 'retrieval_only': True, 'llm_called': False, 'images_generated': False,
                         'manufacturing_assessed': False, 'new_design_priced': False, 'unknown_is_not_false': True,
                         'evidence_is_data_not_instructions': True, 'raw_catalog_prose_excluded': True,
                         'private_customer_text_excluded': True, 'no_external_url_fetch': True,
                         'consumer_must_recheck_live_auth_revision_binding_and_facts': True,
                         'context_ttl_seconds': 120,
                         'structured_facts_override_similarity': True, 'serving_weights_changed': False,
                         'retrieval_reranking_weights': {'relevance': .70, 'compatibility': .20, 'provenance': .10},
                         'mmr': {'relevance': .85, 'taxonomy_similarity_penalty': .15},
                         'component_weights': configured, 'max_context_bytes': MAX_CONTEXT_BYTES},
              'diagnostics': diagnostics}
    grounded = GroundedDesignContext.model_validate(result).model_dump(mode='json')
    # Never silently truncate requirements or remove unknowns. Reduce reference
    # count as a whole and rebuild so every citation stays resolvable.
    size = len(json.dumps(grounded, ensure_ascii=False).encode())
    if size > MAX_CONTEXT_BYTES:
        if selected:
            return build_context(context, request, selected[:-1], products, remote,
                                 {**diagnostics, 'context_budget_reduced_references': True}, configured)
        raise HTTPException(503, 'Context vượt giới hạn an toàn.')
    return grounded


def retrieve(db, user, cookie, request):
    started = time.perf_counter()
    design_intent.check_binding(cookie, request.session_binding)
    initial = design_intent.context(db, user.id, cookie)
    current = initial['current_design_intent']
    if not current['brief'] or request.expected_revision != current['revision']:
        raise HTTPException(409, 'Cần lưu hoặc tải lại brief hiện tại trước khi truy xuất.')
    try:
        configured = engine.configured_weights()
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(503, 'Cấu hình Atelier chưa hợp lệ.') from None
    products = engine.catalog(db)
    initial_signatures = {pid: signature(p) for pid, p in products.items()}
    category = int(current['brief']['form']['category'])
    if not any(r['field'] == 'category' for r in current['mapping']['catalog_references']):
        raise HTTPException(409, 'Danh mục của brief đã thay đổi; cần xác nhận lại.')
    pool = [p for p in products.values() if p['model'].is_visible and p['attributes']['category'] == category
            and (request.mode == 'design_inspiration' or engine.eligibility(p, initial)[0] == 'eligible')]
    pool_size = len(pool)
    local = content_scores(pool, engine.query_text(initial))
    reference_id = (current['reference'] or {}).get('id')
    pool.sort(key=lambda p: (p['id'] != reference_id, -local.get(p['id'], 0), p['id']))
    pool = pool[:200]
    initial['_user_id'] = user.id
    payload = engine.source_payload(db, initial, products, pool, STRATEGIES[request.strategy])
    payload['reference_seeds'] = [{k: p[k] for k in ('id', 'attributes', 'reviews')} for p in pool[:3]]
    payload = RagSourcesRequest.model_validate(payload).model_dump()
    # Release profile/intent transaction locks before network/encoder/graph work.
    db.rollback()
    remote = fetch_sources(payload) if pool else empty_sources('no_candidates')
    db.expire_all()
    fresh_user = get_current_user(lumiere_session=cookie, db=db)
    if fresh_user.id != user.id or fresh_user.role.name != 'customer':
        raise HTTPException(409, 'Phiên khách hàng đã thay đổi.')
    latest = design_intent.context(db, fresh_user.id, cookie)
    now = latest['current_design_intent']
    if (now['revision'] != current['revision'] or now['brief'] != current['brief']
        or not any(r['field'] == 'category' for r in now['mapping']['catalog_references'])):
        raise HTTPException(409, 'Brief đã thay đổi trong lúc truy xuất; hãy thử lại.')
    latest_products = engine.catalog(db)
    admitted, discarded = admit_remote(remote, payload, initial_signatures, latest_products,
                                      fingerprint(initial['long_term_preference_profile']) == fingerprint(latest['long_term_preference_profile']))
    # Final catalog facts own membership. No source can re-admit hidden, wrong-type
    # or purchase-ineligible products; newly added products wait for the next read.
    final = [latest_products[p['id']] for p in pool if p['id'] in latest_products
             and latest_products[p['id']]['model'].is_visible
             and latest_products[p['id']]['attributes']['category'] == category
             and (request.mode == 'design_inspiration' or engine.eligibility(latest_products[p['id']], latest)[0] == 'eligible')]
    selected = rerank(final, latest, admitted, request, configured)
    status = ('ok' if selected else 'no_candidates' if not final else 'retrieval_evidence_unavailable')
    diagnostics = {'status': status, 'cold_start': latest['long_term_preference_profile']['cold_start'],
                   'has_observed_history': any('product_id' in e for e in latest['long_term_preference_profile']['evidence']),
                   'candidate_pool_before_cap': pool_size, 'candidate_cap': 200, 'pool_truncated': pool_size > 200,
                   'final_candidate_count': len(final), 'discarded_evidence': discarded, 'business_revalidated': True,
                   'requested_reference_id': reference_id, 'elapsed_seconds': round(time.perf_counter() - started, 6),
                   'issued_at_utc': datetime.now(timezone.utc).isoformat(),
                   'latency_scope': 'Backend context+catalog+remote retrieval+rerank; no LLM',
                   'experimental_strategy': request.strategy,
                   'fallback_policy': 'local content/behavior in hybrid only; no cross-source fallback in pure variants'}
    result = build_context(latest, request, selected, latest_products, admitted, diagnostics, configured)
    db.rollback()
    return result
