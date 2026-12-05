import unittest
from unittest.mock import patch
from shared.atelier_contract import SignalsRequest
from shared.atelier_ranking import kg_score
from atelier_retrieval import valid_path, GraphStale, signals, PATH_QUERY, graph_coverage


class AtelierGraphTests(unittest.TestCase):
    def request(self):
        return SignalsRequest(query='Nhẫn', candidates=[{'id': 2, 'attributes': {'material': 1}, 'reviews': {}}],
            anchors=[{'id': 1, 'attributes': {'material': 1}, 'reviews': {}, 'evidence_key': 'a' * 64, 'source': 'wishlist'}],
            graph_key='00000000-0000-0000-0000-000000000001', profile_fingerprint='b' * 64)

    def test_actual_path_shape_provenance_and_stale_taxonomy(self):
        request = self.request()
        a = request.anchors[0]
        row = dict(candidate_id=2, seed_id=1, evidence_key=a.evidence_key, source='wishlist',
                   history_relationship='FAVORITED', relationship='MADE_OF', attribute={'material_id': 1},
                   left_evidence={'projection_owner': 'lumiere-products-v1', 'source_sha256': 'real-source-sha'},
                   right_evidence={'projection_owner': 'lumiere-products-v1'}, degree=30)
        path = valid_path(row, {(1, a.evidence_key): a}, {2: request.candidates[0]}, [])
        self.assertEqual(path['path'], ['Customer', 'FAVORITED', 'Product', 'MADE_OF', 'Material', 'MADE_OF (inverse)', 'Product'])
        self.assertIn('source_sha256', path['provenance']['left'])
        row['attribute']['material_id'] = 9
        with self.assertRaises(GraphStale): valid_path(row, {(1, a.evidence_key): a}, {2: request.candidates[0]}, [])

    def test_source_timeout_isolated_and_no_unbounded_traversal(self):
        with patch('atelier_retrieval._semantic.call', side_effect=TimeoutError), \
             patch('atelier_retrieval._graph.call', return_value={'2': {'score': .5, 'paths': [], 'consumed_tokens': []}}):
            result = signals(self.request())
        self.assertEqual(result['status']['semantic'], 'unavailable_TimeoutError')
        self.assertEqual(result['status']['kg'], 'available')
        self.assertNotIn('*', PATH_QUERY)
        self.assertIn('LIMIT 4001', PATH_QUERY)

    def test_cold_start_does_not_invent_graph_history(self):
        request = self.request().model_copy(update={'anchors': [], 'graph_key': None})
        with patch('atelier_retrieval._semantic.call', return_value={'2': .8}), patch('atelier_retrieval._graph.call') as graph:
            result = signals(request)
        self.assertEqual(result['status']['kg'], 'no_fresh_graph_evidence')
        graph.assert_not_called()

    def test_review_path_requires_both_current_postgres_proofs(self):
        request = self.request()
        a = request.anchors[0]
        row = dict(candidate_id=2, seed_id=1, evidence_key=a.evidence_key, source='wishlist',
                   history_relationship='FAVORITED', relationship='HAS_STYLE', attribute={'canonical_id': 'elegant'},
                   left_evidence={}, right_evidence={}, degree=4)
        with self.assertRaises(GraphStale): valid_path(row, {(1, a.evidence_key): a}, {2: request.candidates[0]}, [])

    def test_internal_route_requires_backend_secret(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from atelier_retrieval import router
        app = FastAPI(); app.include_router(router)
        client = TestClient(app)
        payload = self.request().model_dump()
        with patch.dict('os.environ', {'LUMIERE_AI_DIAGNOSTICS_TOKEN': 'test-private-secret'}):
            self.assertEqual(client.post('/internal/atelier/signals', json=payload).status_code, 404)
            with patch('atelier_retrieval.signals', return_value={'semantic': {}, 'kg': {}, 'status': {}}):
                response = client.post('/internal/atelier/signals', json=payload, headers={'Authorization': 'Bearer test-private-secret'})
                self.assertEqual(response.status_code, 200)

    def test_missing_or_stale_projection_is_missing_score_not_zero_similarity(self):
        objects = self.request().candidates
        self.assertEqual(graph_coverage(objects, []), set())
        self.assertEqual(graph_coverage(objects, [{'id': 2, 'facts': []}]), set())
        rows = [{'id': 2, 'facts': [{'relationship': 'MADE_OF', 'attribute': {'material_id': 1}}]}]
        self.assertEqual(graph_coverage(objects, rows), {2})
        rows[0]['facts'][0]['attribute']['material_id'] = 3
        self.assertEqual(graph_coverage(objects, rows), set())
