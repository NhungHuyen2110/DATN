"""Read-only Atelier sources, independent endpoint and scoring policy from Rec v2/chat."""
import hmac
import os
from fastapi import APIRouter, Header, HTTPException
from neo4j import Query
from shared.atelier_contract import SignalsRequest
from shared.atelier_ranking import kg_score, unit
from shared.retrieval_limits import SourceGate
from shared.verified_attributes import CATALOG_OWNER, REVIEW_OWNER

router = APIRouter()
_semantic = SourceGate('atelier-semantic', timeout=3, cooldown=5)
_graph = SourceGate('atelier-graph', timeout=5, cooldown=5)
ATTRS = {'BELONGS_TO': ('category', 'category_id'), 'MADE_OF': ('material', 'material_id'),
         'HAS_GEMSTONE': ('gemstone', 'gemstone_id'), 'IN_COLLECTION': ('collection', 'collection_id'),
         'HAS_BRAND': ('brand', 'brand_id'), 'HAS_STYLE': ('Style', 'canonical_id'), 'SUITABLE_FOR': ('Audience', 'canonical_id')}


class GraphStale(RuntimeError):
    pass


def close_atelier_sources():
    _semantic.close()
    _graph.close()

# Fixed-depth traversal, owned links, bounded anchor/candidate lists and output paths.
PATH_QUERY = '''
UNWIND $anchors AS anchor
MATCH (c:Customer:AtelierCustomer {graph_key:$key, projection_owner:$customer_owner})
      -[history:FAVORITED|PURCHASED]->(seed:Product {product_id:anchor.id, projection_owner:$catalog_owner})
WHERE c.active=true AND c.fingerprint=$fingerprint
  AND history.projection_owner=$customer_owner AND history.evidence_key=anchor.evidence_key
  AND history.source=anchor.source
  AND ((type(history)='PURCHASED' AND anchor.source='delivered_paid') OR (type(history)='FAVORITED' AND anchor.source='wishlist'))
WITH c,history,seed,anchor ORDER BY seed.product_id
MATCH (seed)-[left]->(attribute)<-[right]-(candidate:Product)
WHERE candidate.product_id IN $ids AND candidate.product_id <> seed.product_id
  AND candidate.projection_owner=$catalog_owner AND coalesce(candidate.is_deleted,false)=false
  AND type(left)=type(right) AND type(left) IN $relationships
  AND ((left.projection_owner=$catalog_owner AND right.projection_owner=$catalog_owner)
    OR (left.projection_owner=$review_owner AND right.projection_owner=$review_owner AND left.active=true AND right.active=true))
WITH DISTINCT anchor,history,seed,attribute,candidate,left,right
RETURN candidate.product_id AS candidate_id, seed.product_id AS seed_id,
       anchor.evidence_key AS evidence_key, history.source AS source,
       type(history) AS history_relationship, type(left) AS relationship,
       elementId(attribute) AS attribute_id, properties(attribute) AS attribute, properties(left) AS left_evidence,
       properties(right) AS right_evidence
ORDER BY candidate_id,seed_id,relationship LIMIT 4001
'''

DEGREE_QUERY = '''
MATCH (p:Product)-[edge]->(attribute)
WHERE elementId(attribute) IN $attributes AND type(edge) IN $relationships
  AND p.projection_owner=$catalog_owner AND coalesce(p.is_deleted,false)=false
  AND (edge.projection_owner=$catalog_owner OR (edge.projection_owner=$review_owner AND edge.active=true))
RETURN elementId(attribute) AS attribute_id,type(edge) AS relationship,count(DISTINCT p) AS degree
'''

COVERAGE_QUERY = '''
MATCH (p:Product) WHERE p.product_id IN $ids AND p.projection_owner=$catalog_owner
  AND coalesce(p.is_deleted,false)=false
OPTIONAL MATCH (p)-[edge]->(attribute)
WHERE edge.projection_owner=$catalog_owner AND type(edge) IN $relationships
RETURN p.product_id AS id,collect({relationship:type(edge),attribute:properties(attribute)}) AS facts
'''


def graph_coverage(objects, rows):
    result = set()
    by_id = {p.id: p for p in objects}
    for row in rows:
        obj = by_id.get(row['id'])
        if not obj:
            continue
        values = {}
        for fact in row['facts']:
            relation = ATTRS.get(fact['relationship'])
            if relation and relation[0] not in {'Style', 'Audience'}:
                dimension, key = relation
                values.setdefault(dimension, []).append(fact['attribute'].get(key))
        if all(values.get(dimension) == [value] for dimension, value in obj.attributes.items()):
            result.add(obj.id)
    return result


def dense(request):
    from jewelry_agents import retrieval
    # Reuse the embedding/collection contract and bounded dense source; never download.
    if not retrieval.semantic_model_status()['ready']:
        raise RuntimeError('Semantic model not ready')
    rows = retrieval.search_qdrant(request.query, top_k=len(request.candidates), eligible_ids=[p.id for p in request.candidates])
    allowed = {p.id for p in request.candidates}
    return {str(row['ProductID']): unit((float(row['score']) + 1) / 2)
            for row in rows if type(row.get('ProductID')) is int and row['ProductID'] in allowed}


def valid_path(row, anchors, candidates, suppressed):
    if row['relationship'] not in ATTRS:
        return None
    dimension, key = ATTRS[row['relationship']]
    if dimension in suppressed:
        return None
    anchor = anchors.get((row['seed_id'], row['evidence_key']))
    candidate = candidates.get(row['candidate_id'])
    if not anchor or not candidate or row['source'] != anchor.source:
        raise GraphStale('Graph evidence does not match current PostgreSQL source')
    value = row['attribute'].get(key)
    if dimension in {'Style', 'Audience'}:
        for obj, evidence in [(anchor, row['left_evidence']), (candidate, row['right_evidence'])]:
            fact = obj.reviews.get(dimension + ':' + str(value))
            if not fact or any(evidence.get(k) != fact.get(k) for k in ('review_id', 'review_version', 'source_reference_sha256')):
                raise GraphStale('Graph review is stale')
    elif anchor.attributes.get(dimension) != value or candidate.attributes.get(dimension) != value:
        raise GraphStale('Graph taxonomy is stale')
    return {'candidate_product_id': candidate.id, 'source_product_id': anchor.id,
            'source': anchor.source, 'evidence_key': anchor.evidence_key, 'dimension': dimension, 'value': value,
            'degree': max(1, int(row['degree'])),
            'path': ['Customer', row['history_relationship'], 'Product', row['relationship'],
                     next((label for label in ('Style', 'Audience') if label == dimension), dimension.title()),
                     row['relationship'] + ' (inverse)', 'Product'],
            'provenance': {'history_owner': 'atelier-phase31', 'left': row['left_evidence'], 'right': row['right_evidence']},
            'token': anchor.evidence_key + ':' + dimension}


def graph(request):
    from jewelry_agents.retrieval import get_graph_driver
    anchors = {(a.id, a.evidence_key): a for a in request.anchors}
    candidates = {p.id: p for p in request.candidates}
    with get_graph_driver().session() as session:
        current = session.run(Query('MATCH (c:AtelierCustomer {graph_key:$key,projection_owner:$owner}) '
                                   'RETURN c.fingerprint AS fingerprint,c.active AS active', timeout=3),
                              key=request.graph_key, owner='atelier-phase31').single()
        if not current or not current['active'] or current['fingerprint'] != request.profile_fingerprint:
            raise GraphStale('Customer graph stale or missing')
        # Check every selected history edge exists, including anchors producing no paths.
        history = session.run(Query('MATCH (c:AtelierCustomer {graph_key:$key})-[r:FAVORITED|PURCHASED]->(p:Product) '
                                    'WHERE r.projection_owner=$owner AND p.projection_owner=$catalog_owner AND coalesce(p.is_deleted,false)=false '
                                    'RETURN p.product_id AS id,r.evidence_key AS key,r.source AS source', timeout=3),
                              key=request.graph_key, owner='atelier-phase31', catalog_owner=CATALOG_OWNER).data()
        found = {(r['id'], r['key'], r['source']) for r in history}
        if any((a.id, a.evidence_key, a.source) not in found for a in request.anchors):
            raise GraphStale('Customer graph edges incomplete')
        coverage_rows = session.run(Query(COVERAGE_QUERY, timeout=3), ids=list(set(candidates) | {a.id for a in request.anchors}),
                                    catalog_owner=CATALOG_OWNER,
                                    relationships=[r for r, (dimension, _) in ATTRS.items() if dimension not in {'Style', 'Audience'}]).data()
        covered = graph_coverage([*request.candidates, *request.anchors], coverage_rows)
        if any(a.id not in covered for a in request.anchors):
            raise GraphStale('History product taxonomy projection incomplete')
        relationships = [r for r, (dimension, _) in ATTRS.items() if dimension not in request.suppressed_dimensions and
                         (dimension not in {'Style', 'Audience'} or
                          (any(any(k.startswith(dimension + ':') for k in a.reviews) for a in request.anchors) and
                           any(any(k.startswith(dimension + ':') for k in p.reviews) for p in request.candidates)))]
        rows = session.run(Query(PATH_QUERY, timeout=3), anchors=[a.model_dump() for a in request.anchors],
                           ids=[ident for ident in candidates if ident in covered], key=request.graph_key, fingerprint=request.profile_fingerprint,
                           customer_owner='atelier-phase31', catalog_owner=CATALOG_OWNER, review_owner=REVIEW_OWNER,
                           relationships=relationships).data()
        if len(rows) > 4000:
            raise ValueError('Traversal exceeds evidence budget')
        # Count once per entity/relationship, not once per expanded customer path.
        degrees = session.run(Query(DEGREE_QUERY, timeout=3), attributes=list({r['attribute_id'] for r in rows}),
                              relationships=relationships, catalog_owner=CATALOG_OWNER, review_owner=REVIEW_OWNER).data() if rows else []
        lookup = {(r['attribute_id'], r['relationship']): r['degree'] for r in degrees}
        for row in rows:
            row['degree'] = lookup[(row['attribute_id'], row['relationship'])]
    if len(rows) > 4000:
        raise ValueError('Traversal exceeds evidence budget')
    paths = {p.id: [] for p in request.candidates if p.id in covered}
    for row in rows:
        path = valid_path(row, anchors, candidates, request.suppressed_dimensions)
        if path:
            paths[row['candidate_id']].append(path)
    result = {}
    for ident, evidence in paths.items():
        score = kg_score(evidence, len(anchors))
        # All source tokens remain available for Backend deduplication; evidence path display is bounded.
        result[str(ident)] = {'score': score, 'consumed_tokens': sorted({p['token'] for p in evidence}),
                              'paths': sorted(evidence, key=lambda p: (p['degree'], p['source_product_id'], p['dimension']))[:6]}
    return result


def signals(request):
    result = {'semantic': {}, 'kg': {}, 'status': {}}
    for name, gate, operation in [('semantic', _semantic, dense), ('kg', _graph, graph)]:
        if name not in request.components:
            result['status'][name] = 'disabled'
        elif name == 'kg' and (not request.anchors or not request.graph_key or not request.profile_fingerprint):
            result['status'][name] = 'no_fresh_graph_evidence'
        elif not request.candidates:
            result['status'][name] = 'no_candidates'
        else:
            try:
                result[name] = gate.call(operation, request)
                result['status'][name] = ('partial_evidence' if len(result[name]) < len(request.candidates) else 'available') if result[name] else 'missing_index_evidence'
            except Exception as exc:
                result['status'][name] = 'unavailable_' + type(exc).__name__
    return result


@router.post('/internal/atelier/signals', include_in_schema=False)
def atelier_signals(request: SignalsRequest, authorization: str | None = Header(default=None)):
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if not token or not hmac.compare_digest((authorization or '').encode(), ('Bearer ' + token).encode()):
        raise HTTPException(404, 'Not found')
    return signals(request)
