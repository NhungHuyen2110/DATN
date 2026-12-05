import unittest
from unittest.mock import patch, MagicMock
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shared.atelier_rag_contract import RagSourcesRequest
from shared.retrieval_limits import SourceUnavailable
from atelier_rag_retrieval import router, retrieve_sources, SUBGRAPH_QUERY, graph_sources, catalog_subgraph, GraphStale


class RagSourceTests(unittest.TestCase):
    def request(self, components=None):
        return RagSourcesRequest(query='Nhẫn', candidates=[{'id': 2, 'attributes': {'category': 1}, 'reviews': {}}],
            reference_seeds=[{'id': 1, 'attributes': {'category': 1}, 'reviews': {}}], components=components or ['semantic', 'kg'])

    def test_internal_auth_and_bounded_schema(self):
        app = FastAPI(); app.include_router(router)
        client = TestClient(app)
        payload = self.request().model_dump()
        with patch.dict('os.environ', {'LUMIERE_AI_DIAGNOSTICS_TOKEN': 'TEST-SECRET'}):
            self.assertEqual(client.post('/internal/atelier/rag-sources', json=payload).status_code, 404)
            with patch('atelier_rag_retrieval.retrieve_sources', return_value={}):
                self.assertEqual(client.post('/internal/atelier/rag-sources', json=payload,
                    headers={'Authorization': 'Bearer TEST-SECRET'}).status_code, 200)
        payload['customer_id'] = 123
        with self.assertRaises(ValueError): RagSourcesRequest.model_validate(payload)
        self.assertNotIn('*', SUBGRAPH_QUERY)
        self.assertIn('LIMIT 1201', SUBGRAPH_QUERY)

    def test_timeout_is_missing_not_zero_and_kg_only_skips_vector(self):
        with patch('atelier_rag_retrieval._semantic.call', side_effect=SourceUnavailable), \
             patch('atelier_rag_retrieval._graph.call', return_value={'kg': {}, 'catalog_graph': {},
                   'status': {'kg': 'stale_profile_projection', 'catalog_graph': 'missing_index_evidence'}}):
            result = retrieve_sources(self.request())
        self.assertEqual(result['semantic'], {})
        self.assertEqual(result['status']['semantic'], 'timeout_or_busy')
        with patch('atelier_rag_retrieval._semantic.call') as semantic, \
             patch('atelier_rag_retrieval._graph.call', return_value={'kg': {}, 'catalog_graph': {},
                   'status': {'kg': 'no_history', 'catalog_graph': 'available'}}):
            retrieve_sources(self.request(['kg']))
        semantic.assert_not_called()

    def test_cold_start_can_use_catalog_paths_without_fake_history(self):
        with patch('atelier_rag_retrieval.catalog_subgraph', return_value={'2': []}), patch('atelier_rag_retrieval.graph') as personal:
            result = graph_sources(self.request())
        self.assertEqual(result['status']['catalog_graph'], 'available')
        self.assertEqual(result['status']['kg'], 'no_history')
        personal.assert_not_called()

    def test_vector_only_and_no_candidates_do_not_call_graph(self):
        with patch('atelier_rag_retrieval._semantic.call', return_value={'2': .75}), patch('atelier_rag_retrieval._graph.call') as graph:
            result = retrieve_sources(self.request(['semantic']))
        graph.assert_not_called()
        self.assertEqual(result['semantic'], {'2': .75})
        with patch('atelier_rag_retrieval._semantic.call') as semantic:
            result = retrieve_sources(self.request().model_copy(update={'candidates': []}))
        semantic.assert_not_called()
        self.assertTrue(all(v == 'no_candidates' for v in result['status'].values()))

    def test_catalog_multihop_validates_both_sides_and_provenance(self):
        coverage = [{'id': i, 'facts': [{'relationship': 'BELONGS_TO', 'attribute': {'category_id': 1}}]} for i in (1, 2)]
        row = {'seed_id': 1, 'candidate_id': 2, 'relationship': 'BELONGS_TO', 'attribute': {'category_id': 1},
               'left_provenance': {'projection_owner': 'lumiere-products-v1'},
               'right_provenance': {'projection_owner': 'lumiere-products-v1'}}
        driver = MagicMock()
        session = driver.session.return_value.__enter__.return_value
        session.run.side_effect = [SimpleNamespace(data=lambda: coverage), SimpleNamespace(data=lambda: [row])]
        with patch.dict('sys.modules', {'jewelry_agents.retrieval': SimpleNamespace(get_graph_driver=lambda: driver)}):
            result = catalog_subgraph(self.request())
        self.assertEqual(result['2'][0]['dimension'], 'category')
        self.assertEqual(len(result['2'][0]['provenance_sha256']), 64)
        row['attribute']['category_id'] = 9
        session.run.side_effect = [SimpleNamespace(data=lambda: coverage), SimpleNamespace(data=lambda: [row])]
        with patch.dict('sys.modules', {'jewelry_agents.retrieval': SimpleNamespace(get_graph_driver=lambda: driver)}):
            with self.assertRaises(GraphStale): catalog_subgraph(self.request())

    def test_catalog_path_overflow_does_not_silently_truncate(self):
        driver = MagicMock()
        session = driver.session.return_value.__enter__.return_value
        session.run.side_effect = [SimpleNamespace(data=lambda: []), SimpleNamespace(data=lambda: [{}] * 1201)]
        with patch.dict('sys.modules', {'jewelry_agents.retrieval': SimpleNamespace(get_graph_driver=lambda: driver)}):
            with self.assertRaises(ValueError): catalog_subgraph(self.request())


if __name__ == '__main__': unittest.main()
