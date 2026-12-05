"""Separate read-only Atelier RAG sources; no LLM, writes or arbitrary Cypher."""
import hashlib
import hmac
import json
import os
from fastapi import APIRouter, Header, HTTPException
from neo4j import Query
from shared.atelier_rag_contract import RagSourcesRequest, RagSourcesResponse, CatalogPath
from shared.retrieval_limits import SourceGate, SourceUnavailable
from shared.verified_attributes import CATALOG_OWNER
from atelier_retrieval import dense, graph, graph_coverage, COVERAGE_QUERY, ATTRS, GraphStale

router = APIRouter()
_semantic = SourceGate('atelier-rag-semantic', timeout=3, cooldown=5)
_graph = SourceGate('atelier-rag-graph', timeout=5, cooldown=5)

SUBGRAPH_QUERY = '''
UNWIND $seeds AS seed_id
MATCH (seed:Product {product_id:seed_id,projection_owner:$owner})-[left]->(attribute)<-[right]-(candidate:Product)
WHERE candidate.product_id IN $ids AND candidate.product_id<>seed_id
  AND candidate.projection_owner=$owner AND coalesce(candidate.is_deleted,false)=false
  AND coalesce(seed.is_deleted,false)=false
  AND type(left)=type(right) AND type(left) IN $relationships
  AND left.projection_owner=$owner AND right.projection_owner=$owner
RETURN DISTINCT seed.product_id AS seed_id,candidate.product_id AS candidate_id,
       type(left) AS relationship,properties(attribute) AS attribute,
       properties(left) AS left_provenance,properties(right) AS right_provenance
ORDER BY candidate_id,seed_id,relationship LIMIT 1201
'''


def close_rag_sources():
    _semantic.close()
    _graph.close()


def catalog_subgraph(request):
    from jewelry_agents.retrieval import get_graph_driver
    seeds = {p.id: p for p in request.reference_seeds}
    candidates = {p.id: p for p in request.candidates}
    relations = [r for r, (dim, _) in ATTRS.items() if dim not in {'Style', 'Audience'}]
    with get_graph_driver().session(default_access_mode='READ') as session:
        coverage = session.run(Query(COVERAGE_QUERY, timeout=2), ids=sorted(set(seeds) | set(candidates)),
                               catalog_owner=CATALOG_OWNER, relationships=relations).data()
        covered = graph_coverage([*request.candidates, *request.reference_seeds], coverage)
        rows = session.run(Query(SUBGRAPH_QUERY, timeout=2), seeds=sorted(set(seeds) & covered),
                           ids=sorted(set(candidates) & covered), owner=CATALOG_OWNER, relationships=relations).data()
    if len(rows) > 1200:
        raise ValueError('Catalog subgraph evidence budget exceeded')
    result = {str(pid): [] for pid in candidates if pid in covered}
    for row in rows:
        dimension, key = ATTRS[row['relationship']]
        seed, candidate = seeds[row['seed_id']], candidates[row['candidate_id']]
        value = row['attribute'].get(key)
        if seed.attributes.get(dimension) != value or candidate.attributes.get(dimension) != value:
            raise GraphStale('Catalog subgraph differs from PostgreSQL')
        if any(row[side].get('projection_owner') != CATALOG_OWNER for side in ('left_provenance', 'right_provenance')):
            raise GraphStale('Catalog edge provenance missing')
        proof_hash = hashlib.sha256(json.dumps([row['left_provenance'], row['right_provenance']], sort_keys=True).encode()).hexdigest()
        path = CatalogPath(seed_product_id=seed.id, candidate_product_id=candidate.id, dimension=dimension,
                           value=value, relationship=row['relationship'], provenance_sha256=proof_hash)
        result[str(candidate.id)].append(path.model_dump())
    # At most three seeds x five attribute types per product, bounded below at six.
    return {pid: paths[:6] for pid, paths in result.items()}


def graph_sources(request):
    result = {'catalog_graph': {}, 'kg': {}, 'status': {}}
    try:
        result['catalog_graph'] = catalog_subgraph(request)
        result['status']['catalog_graph'] = ('available' if len(result['catalog_graph']) == len(request.candidates)
                                              else 'partial_evidence' if result['catalog_graph'] else 'missing_index_evidence')
    except Exception as exc:
        result['status']['catalog_graph'] = 'stale' if isinstance(exc, GraphStale) else 'unavailable_' + type(exc).__name__
    if not request.anchors:
        result['status']['kg'] = 'no_history'
    elif not request.graph_key or not request.profile_fingerprint:
        result['status']['kg'] = 'stale_profile_projection'
    else:
        try:
            result['kg'] = graph(request)
            result['status']['kg'] = ('available' if len(result['kg']) == len(request.candidates)
                                      else 'partial_evidence' if result['kg'] else 'missing_index_evidence')
        except Exception as exc:
            result['status']['kg'] = 'stale' if isinstance(exc, GraphStale) else 'unavailable_' + type(exc).__name__
    return result


def retrieve_sources(request):
    result = {'semantic': {}, 'kg': {}, 'catalog_graph': {},
              'status': {'semantic': 'disabled', 'kg': 'disabled', 'catalog_graph': 'disabled'},
              'identity': {'scope': 'runtime contract, not frozen index snapshot',
                           'collection': os.getenv('QDRANT_COLLECTION', 'jewelry_products'),
                           'model': os.getenv('EMBEDDING_MODEL', 'paraphrase-multilingual-MiniLM-L12-v2')}}
    if not request.candidates:
        result['status'] = dict.fromkeys(result['status'], 'no_candidates')
        return result
    if 'semantic' in request.components:
        try:
            result['semantic'] = _semantic.call(dense, request)
            result['status']['semantic'] = ('available' if len(result['semantic']) == len(request.candidates)
                                             else 'partial_evidence' if result['semantic'] else 'missing_index_evidence')
        except Exception as exc:
            result['status']['semantic'] = 'timeout_or_busy' if isinstance(exc, SourceUnavailable) else 'unavailable_' + type(exc).__name__
    if 'kg' in request.components:
        try:
            value = _graph.call(graph_sources, request)
            result.update({k: value[k] for k in ('kg', 'catalog_graph')})
            result['status'].update(value['status'])
        except Exception as exc:
            state = 'timeout_or_busy' if isinstance(exc, SourceUnavailable) else 'unavailable_' + type(exc).__name__
            result['status'].update(kg=state, catalog_graph=state)
    return RagSourcesResponse.model_validate(result).model_dump()


@router.post('/internal/atelier/rag-sources', include_in_schema=False)
def rag_sources(request: RagSourcesRequest, authorization: str | None = Header(default=None)):
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if not token or not hmac.compare_digest((authorization or '').encode(), ('Bearer ' + token).encode()):
        raise HTTPException(404, 'Not found')
    return retrieve_sources(request)
