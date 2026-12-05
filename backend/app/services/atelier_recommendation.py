"""Session-authenticated Atelier engine. PostgreSQL owns eligibility and final truth."""
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import requests
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.models import Product
from app.models.design_intent import DesignIntent
from app.models.personalization import PreferenceProfile
from app.routers.auth import get_current_user
from app.services import design_intent
from app.services.personalization import fingerprint
from app.services.product_attributes import active_reviews, public_products
from shared.atelier_contract import SignalsRequest
from shared.atelier_ranking import COMPONENTS, DEFAULT_WEIGHTS, weights, content_scores, behavioral_score, deduplicate_evidence, fuse, unit

# These selected controls express structural/measurable requirements, not mere inspiration.
STRUCTURAL = {'ring-size-1', 'ring-size-2', 'ring-width', 'necklace-length', 'wrist-size',
              'ring-shape', 'ring-stone-shape', 'necklace-chain', 'pendant', 'necklace-stones', 'bracelet-style',
              'charm', 'charm-count', 'earring-type', 'earring-shape', 'earring-size', 'earring-lock',
              'earring-symmetry', 'earring-left-design', 'earring-right-design', 'zodiac-sign',
              'lettering-text', 'lettering-font', 'lettering-heart'}


def configured_weights():
    path = Path(__file__).resolve().parents[2] / '.atelier-recommendation.json'
    raw = os.getenv('ATELIER_RECOMMENDATION_WEIGHTS')
    if raw:
        return weights(json.loads(raw))
    if path.exists():
        return weights(json.loads(path.read_text(encoding='utf-8'))['weights'])
    return weights()


def catalog(db):
    products = db.scalars(select(Product).options(*(selectinload(getattr(Product, n)) for n in
                         ('category', 'material', 'gemstone', 'brand', 'collection'))).order_by(Product.id).limit(1001)).all()
    if len(products) > 1000:
        raise HTTPException(503, 'Catalog vượt giới hạn an toàn của Atelier; cần cấu hình lại giới hạn.')
    reviews = active_reviews(db, [p.id for p in products])
    result = {}
    for p in products:
        facts = {r.label + ':' + r.canonical_id: {'review_id': r.id, 'review_version': r.version,
                 'source_reference_sha256': r.source_reference_sha256} for r in reviews.get(p.id, [])}
        result[p.id] = {'id': p.id, 'attributes': {d: getattr(p, d + '_id') for d in ('category', 'material', 'gemstone', 'collection', 'brand')},
                        'reviews': facts, 'text': ' '.join(filter(None, [p.name, p.description,
                         p.category.name, p.material.name, p.gemstone.name, p.brand.name, p.collection.name])),
                        'model': p}
    return result


def eligibility(product, context):
    current = context['current_design_intent']
    form, p = current['brief']['form'], product['model']
    if not p.is_visible or p.stock <= 0:
        return 'not_sellable', []
    for dimension in ('category', 'material', 'gemstone'):
        if dimension in form and product['attributes'][dimension] != int(form[dimension]):
            return 'known_taxonomy_mismatch', [dimension]
        if dimension in form and not any(r['field'] == dimension for r in current['mapping']['catalog_references']):
            return 'unverified_constraint', [dimension]
    budget = current['brief']['budget_vnd']
    if budget is not None and p.sale_price > Decimal(budget):
        return 'over_budget', ['budget']
    # Catalog gemstone IDs are all actual stones; they do not prove a stone-free design.
    # Never infer no-stone suitability from a product name or an absent graph edge.
    if current['brief']['stone_policy'] == 'without_stones':
        return 'unverified_constraint', ['stone_policy']
    unknown = sorted(k for k in STRUCTURAL if form.get(k))
    if form.get('ring-engrave') == 'yes':
        unknown.append('ring-engrave')
    if form.get('ring-mode') == 'pair':
        unknown.append('ring-mode')
    if unknown:
        return 'unverified_constraint', unknown
    for field, label in [('style', 'Style'), ('audience', 'Audience')]:
        if not form.get(field):
            continue
        if label + ':' + form[field] not in product['reviews']:
            # Reviews are positive facts, not exhaustive/negative classifications.
            return 'unverified_constraint', [field]
    return 'eligible', []


def query_text(context):
    """Controlled vocabulary only. No names, engraving, Other text or raw notes leave Backend."""
    mapping = context['current_design_intent']['mapping']
    labels = [r['name'] for r in mapping['catalog_references']] + [r['name'] for r in mapping['reviewed_attribute_requests']]
    form = context['current_design_intent']['brief']['form']
    labels += [form[n] for n in ('occasion', 'theme', 'season', 'color') if form.get(n) and form[n] != 'other']
    return ' '.join(labels)[:1200]


def fetch_signals(payload):
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if not token:
        return {'semantic': {}, 'kg': {}, 'status': {'semantic': 'not_configured', 'kg': 'not_configured'}}
    try:
        url = os.getenv('LUMIERE_AI_INTERNAL_URL', 'http://ai-api:8000').rstrip('/')
        response = requests.post(url + '/internal/atelier/signals', json=payload,
                                 headers={'Authorization': 'Bearer ' + token}, timeout=(1, 10))
        response.raise_for_status()
        result = response.json()
        if set(result) != {'semantic', 'kg', 'status'} or not all(isinstance(result[k], dict) for k in result):
            raise ValueError('Invalid source response')
        # Strictly bound source outputs before using any scores or evidence.
        allowed = {str(c['id']) for c in payload['candidates']}
        if set(result['semantic']) - allowed or set(result['kg']) - allowed:
            raise ValueError('Signals escaped candidate scope')
        for value in result['semantic'].values():
            unit(value)
        for value in result['kg'].values():
            unit(value['score'])
            if len(value['paths']) > 6 or len(value['consumed_tokens']) > 140:
                raise ValueError('Unbounded graph evidence')
        return result
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return {'semantic': {}, 'kg': {}, 'status': {'semantic': 'retrieval_unavailable', 'kg': 'retrieval_unavailable'}}


def source_payload(db, context, all_products, eligible, components):
    history = context['long_term_preference_profile']
    profile = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id == context['_user_id']))
    fresh = bool(profile and profile.fingerprint == fingerprint(history) and profile.synced_fingerprint == profile.fingerprint)
    anchors = []
    for e in sorted(deduplicate_evidence(history['evidence']), key=lambda x: (x['source'] != 'delivered_paid', x['key'])):
        if 'product_id' not in e or e['product_id'] not in all_products:
            continue
        p = all_products[e['product_id']]
        anchors.append({'id': p['id'], 'attributes': p['attributes'], 'reviews': p['reviews'],
                        'evidence_key': e['key'], 'source': e['source']})
        if len(anchors) == 20:
            break
    payload = {'candidates': [{'id': p['id'], 'attributes': p['attributes'], 'reviews': p['reviews']} for p in eligible],
               'query': query_text(context), 'anchors': anchors,
               'graph_key': profile.graph_key if fresh else None, 'profile_fingerprint': profile.fingerprint if fresh else None,
               'suppressed_dimensions': context['retrieval_input']['suppressed_historical_dimensions'], 'components': list(components)}
    return SignalsRequest.model_validate(payload).model_dump()


def recommend(db, user, cookie, request):
    design_intent.check_binding(cookie, request.session_binding)
    try:
        configured = configured_weights()
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(503, 'Cấu hình gợi ý Atelier chưa hợp lệ.') from None
    initial = design_intent.context(db, user.id, cookie)
    if not initial['current_design_intent']['brief']:
        raise HTTPException(409, 'Vui lòng lưu brief thiết kế trước khi tìm mẫu phù hợp.')
    revision = initial['current_design_intent']['revision']
    if request.expected_revision != revision:
        raise HTTPException(409, 'Brief đã thay đổi. Vui lòng tìm lại theo brief mới nhất.')
    initial['_user_id'] = user.id
    products = catalog(db)
    eligible = [p for p in products.values() if eligibility(p, initial)[0] == 'eligible']
    payload = source_payload(db, initial, products, eligible, request.components)
    # Never hold the Phase 3.1 global write lock over network/model work.
    db.rollback()
    remote = fetch_signals(payload) if eligible and any(n in request.components for n in ('semantic', 'kg')) else {
        'semantic': {}, 'kg': {}, 'status': {'semantic': 'disabled_or_no_candidates', 'kg': 'disabled_or_no_candidates'}}
    # Re-read auth/session, intent and the entire catalog after retrieval, not just the top five.
    db.expire_all()
    current_user = get_current_user(lumiere_session=cookie, db=db)
    if current_user.id != user.id or current_user.role.name != 'customer':
        raise HTTPException(409, 'Phiên khách hàng đã thay đổi.')
    latest = design_intent.context(db, current_user.id, cookie)
    if latest['current_design_intent']['revision'] != revision or not latest['current_design_intent']['brief']:
        raise HTTPException(409, 'Brief đã thay đổi trong lúc tìm mẫu. Vui lòng thử lại.')
    fresh_products = catalog(db)
    exclusions, missing, final = Counter(), set(), []
    for p in fresh_products.values():
        decision, unknown = eligibility(p, latest)
        if decision == 'eligible':
            final.append(p)
        else:
            exclusions[decision] += 1
            if decision == 'unverified_constraint':
                missing.update(unknown)
    content = content_scores(final, query_text(latest)) if 'content' in request.components else {}
    ranked, history = [], latest['long_term_preference_profile']['evidence']
    graph_history_unchanged = fingerprint(latest['long_term_preference_profile']) == fingerprint(initial['long_term_preference_profile'])
    for p in final:
        old = products.get(p['id'])
        stable = bool(old and old['attributes'] == p['attributes'] and old['reviews'] == p['reviews'])
        graph_data = remote['kg'].get(str(p['id'])) if stable and graph_history_unchanged else None
        # Graph has consumed source/dimension tokens; behavioral evidence must be disjoint.
        behavior, usage = behavioral_score(p, history, latest['retrieval_input']['suppressed_historical_dimensions'],
                                           graph_data['consumed_tokens'] if graph_data and 'kg' in request.components else ())
        scores = {'content': content.get(p['id']),
                  'semantic': remote['semantic'].get(str(p['id'])) if stable else None,
                  'kg': graph_data['score'] if graph_data else None, 'behavior': behavior}
        breakdown = fuse(scores, configured, request.components)
        if breakdown['score'] is None:
            continue
        paths = graph_data['paths'] if graph_data and 'kg' in request.components else []
        reasons = ['Đúng các ràng buộc đã xác thực và còn hàng.' +
                   (' Giá không vượt ngân sách đã nhập.' if latest['current_design_intent']['brief']['budget_vnd'] is not None else '')]
        if paths:
            reasons.append('Có liên kết nhiều bước từ sản phẩm bạn đã mua hoặc yêu thích qua thuộc tính đã xác thực.')
        if usage and 'behavior' in request.components and any(e['matched'] for e in usage):
            reasons.append('Có thuộc tính phù hợp với bằng chứng sở thích của bạn, tách khỏi bằng chứng KG đã dùng.')
        ranked.append({'product_id': p['id'], **breakdown, 'evidence_paths': paths,
                       'behavioral_evidence': usage if 'behavior' in request.components else [], 'reasons': reasons,
                       'unverified_attributes': latest['current_design_intent']['mapping']['unsupported_attributes'],
                       'validated_constraints': [r['field'] for r in latest['current_design_intent']['mapping']['catalog_references']]})
    ranked.sort(key=lambda r: (-r['score'], r['product_id']))
    top = ranked[:request.limit]
    models = [fresh_products[r['product_id']]['model'] for r in top]
    public = public_products(db, models)
    for row, product in zip(top, public):
        row['product'] = product.model_dump(mode='json')
    component_status = {'content': 'available' if content else 'no_content_evidence', **remote['status'],
                        'behavior': 'available' if history else 'cold_start'}
    for name in COMPONENTS:
        if name not in request.components:
            component_status[name] = 'disabled'
    unavailable = [n for n in request.components if configured[n] > 0 and (not top or any(r['components'][n]['score'] is None for r in top))]
    return {'engine': 'atelier-hybrid-3.2B', 'brief_revision': revision,
            'session_binding': design_intent.binding(cookie), 'items': top, 'returned': len(top),
            'eligible_count': len(final), 'cold_start': latest['long_term_preference_profile']['cold_start'],
            'degraded': bool(unavailable), 'unavailable_components': unavailable, 'component_status': component_status,
            'configured_weights': configured, 'enabled_components': request.components,
            'exclusions': dict(exclusions), 'unverified_constraints': sorted(missing),
            'constraints_relaxed': False, 'business_revalidated': True,
            'empty_reason': ('scoring_unavailable' if final else 'unverified_constraints' if missing else 'no_eligible_products') if not top else None}
