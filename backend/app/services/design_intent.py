"""Live PostgreSQL context for future retrieval consumers. No ranking or graph writes."""
from datetime import datetime, timezone
import hashlib
import hmac
from fastapi import HTTPException
from sqlalchemy import func, select
from app.models import Category, Material, Gemstone, Product
from app.models.product_attribute_review import ProductAttributeReview
from app.models.design_intent import DesignIntent
from app.schemas.design_brief import normalize, VERSION
from app.services.personalization import build as preference_profile, lock
from shared.verified_attributes import ATTRIBUTE_NAMES, ATTRIBUTE_RELATIONSHIPS, reviews_enabled

TAXONOMY = {
    'category': (Category, 'Category', 'BELONGS_TO', {1: 'Nhẫn', 2: 'Dây chuyền', 3: 'Bông tai', 4: 'Lắc tay'}),
    'material': (Material, 'Material', 'MADE_OF', {1: 'Bạc 925', 2: 'Vàng 10K', 3: 'Vàng 14K', 4: 'Vàng 18K', 5: 'Vàng trắng 18K'}),
    'gemstone': (Gemstone, 'Gemstone', 'HAS_GEMSTONE', {1: 'Diamond', 2: 'Ruby', 3: 'Sapphire', 4: 'Emerald', 5: 'Moissanite', 6: 'CZ'}),
}


def binding(cookie):
    return hashlib.sha256(('atelier-current-intent:' + cookie).encode()).hexdigest()


def check_binding(cookie, supplied):
    if not hmac.compare_digest(binding(cookie), supplied):
        raise HTTPException(409, 'Phiên tài khoản đã thay đổi. Vui lòng tải lại trang trước khi lưu brief.')


def mappings(db, document, strict=True):
    form = document['form']
    catalog, reviewed, subjective, unsupported = [], [], [], []
    for field, (model, label, relationship, expected) in TAXONOMY.items():
        if field not in form:
            continue
        ident = int(form[field])
        value = db.get(model, ident)
        # The approved form uses IDs; refuse stale/reassigned taxonomy identities.
        if value is None or value.name != expected.get(ident):
            if strict:
                raise HTTPException(422, f'{field}: Danh mục đã thay đổi; cần xác nhận lại lựa chọn.')
            unsupported.append({'field': field, 'reason': 'Taxonomy changed; saved request retained without a verified mapping'})
            continue
        catalog.append({'field': field, 'id': ident, 'name': value.name,
                        'classification': 'verified_taxonomy_reference', 'source': model.__tablename__,
                        'graph_target': {'label': label, 'key': field + '_id', 'value': ident, 'relationship': relationship},
                        'asserts_product_match': False})
    for field, label in [('audience', 'Audience'), ('style', 'Style')]:
        if field not in form:
            continue
        canonical = form[field]
        conditions = [ProductAttributeReview.active.is_(True), ProductAttributeReview.label == label,
                      ProductAttributeReview.canonical_id == canonical, Product.is_visible.is_(True),
                      Product.category_id == int(form['category'])]
        for dimension in ('material', 'gemstone'):
            if dimension in form:
                conditions.append(getattr(Product, dimension + '_id') == int(form[dimension]))
        count = db.scalar(select(func.count()).select_from(ProductAttributeReview).join(Product).where(*conditions)) if reviews_enabled() else 0
        fact = {'field': field, 'requested_value': canonical, 'name': ATTRIBUTE_NAMES[label][canonical],
                'classification': 'reviewed_attribute_request' if count else 'unsupported_catalog_attribute',
                'source': 'product_attribute_reviews', 'reviewed_product_count': count,
                'graph_target': {'label': label, 'key': 'canonical_id', 'value': canonical,
                                 'relationship': ATTRIBUTE_RELATIONSHIPS[label]},
                'asserts_product_match': False, 'unknown_is_not_false': True}
        reviewed.append(fact)
        if not count:
            unsupported.append({'field': field, 'reason': 'No active verified evidence in current catalog scope'})
    for field, value in form.items():
        if field in TAXONOMY or field in {'audience', 'style', 'budget'} or field.endswith('-custom'):
            continue
        subjective.append({'field': field, 'value': value, 'classification': 'customer_design_request',
                           'source': 'current_design_intent', 'asserts_catalog_fact': False})
        unsupported.append({'field': field, 'reason': 'No structured verified catalog coverage; requires design consultation'})
    return {'catalog_references': catalog, 'reviewed_attribute_requests': reviewed,
            'subjective_requirements': subjective, 'unsupported_attributes': unsupported}


def reference(db, ident, category=None):
    if ident is None:
        return None
    product = db.get(Product, ident)
    if not product or not product.is_visible or (category and product.category_id != int(category)):
        raise HTTPException(422, 'Mẫu tham khảo không khả dụng hoặc khác loại trang sức.')
    return {'id': product.id, 'name': product.name, 'categoryId': product.category_id}


def snapshot(db, row, cookie):
    current_reference = None
    if row and row.reference_product_id:
        product = db.get(Product, row.reference_product_id)
        if product and product.is_visible:
            current_reference = {'id': product.id, 'name': product.name, 'categoryId': product.category_id}
    return {'schema_version': VERSION, 'revision': row.revision if row else 0,
            'brief': row.document if row else None,
            'reference': current_reference,
            'reference_unavailable': bool(row and row.reference_product_id and not current_reference),
            'updated_at': row.updated_at if row else None, 'session_binding': binding(cookie),
            'persistence': 'postgresql', 'intent_scope': 'current_design_only',
            'mapping': mappings(db, row.document, strict=False) if row and row.document else None}


def read(db, user_id, cookie):
    return snapshot(db, db.get(DesignIntent, user_id), cookie)


def write(db, user_id, cookie, request, reset=False):
    check_binding(cookie, request.session_binding)
    document = None
    reference_id = None
    if not reset:
        try:
            document = normalize(request.brief)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        mappings(db, document)
        reference_id = request.reference_product_id
        reference(db, reference_id, document['form']['category'])
    # Use the existing Phase 3.1 transaction lock, including the absent-row case.
    lock(db)
    row = db.get(DesignIntent, user_id, populate_existing=True)
    current = row.revision if row else 0
    if request.expected_revision != current:
        raise HTTPException(409, 'Brief đã thay đổi ở tab khác. Vui lòng tải lại trang để dùng bản mới nhất.')
    # ignored_fields describes this request only; it must not cause revision churn.
    if document:
        document = {k: v for k, v in document.items() if k != 'ignored_fields'}
    if row is None:
        row = DesignIntent(user_id=user_id, document=document, reference_product_id=reference_id, revision=1,
                           updated_at=datetime.now(timezone.utc))
        db.add(row)
    elif row.document != document or row.reference_product_id != reference_id:
        row.document, row.reference_product_id = document, reference_id
        row.revision += 1
        row.updated_at = datetime.now(timezone.utc)
    db.flush()
    result = snapshot(db, row, cookie)
    result['ignored_fields'] = normalize(request.brief)['ignored_fields'] if not reset else []
    db.commit()
    return result


def context(db, user_id, cookie):
    # Serialize with intent writes; Neo4j is never the current-intent source.
    if db.bind.dialect.name == 'postgresql':
        # Auth has already queried in this transaction; serialize against intent writes.
        lock(db)
    current = read(db, user_id, cookie)
    historical = preference_profile(db, user_id)
    selected = {r['field']: r['id'] for r in (current['mapping'] or {}).get('catalog_references', [])}
    suppressed = set(selected)
    if (current['brief'] or {}).get('stone_policy') == 'without_stones':
        suppressed.add('gemstone')
    effective = []
    for item in historical['evidence']:
        item = dict(item, preferences={k: v for k, v in item['preferences'].items() if k not in suppressed})
        # Product-level history is contextual only, never a replacement for current constraints.
        effective.append(item)
    return {'schema_version': VERSION, 'current_design_intent': current,
            'long_term_preference_profile': historical, 'effective_historical_evidence': effective,
            'retrieval_input': {'current_constraints': (current['mapping'] or {}).get('catalog_references', []),
                'reviewed_attribute_requests': (current['mapping'] or {}).get('reviewed_attribute_requests', []),
                'subjective_requirements': (current['mapping'] or {}).get('subjective_requirements', []),
                'unsupported_attributes': (current['mapping'] or {}).get('unsupported_attributes', []),
                'dimensions': (current['brief'] or {}).get('dimensions', {}),
                'stone_policy': (current['brief'] or {}).get('stone_policy'),
                'budget_vnd': (current['brief'] or {}).get('budget_vnd'),
                'reference_product_id': current['reference']['id'] if current['reference'] else None,
                'intent_revision': current['revision'], 'intent_source': 'postgresql',
                'precedence': ['current_design_intent', 'explicit_long_term_preferences', 'delivered_paid', 'wishlist'],
                'history_may_override_current': False, 'free_text_is_untrusted': True,
                'suppressed_historical_dimensions': sorted(suppressed),
                'unknown_catalog_attributes_must_not_be_inferred': True,
                'consumers': ['kgrec_multihop', 'hybrid_personalized_ranking', 'knowledge_graph_rag']}}
