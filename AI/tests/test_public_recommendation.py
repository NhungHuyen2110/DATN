import importlib
import unittest
import json
from unittest.mock import patch


class PublicRecommendationTests(unittest.TestCase):
    def fixtures(self):
        return {pid: {'ProductID': pid, 'ProductName': 'Synthetic ' + str(pid), 'CategoryID': 1,
                     'Category': 'Nhẫn', 'MaterialID': 2, 'Material': 'Bạc 925', 'GemstoneID': 6,
                     'Gemstone': 'CZ', 'Price': '100', 'Stock': 1} for pid in range(1, 24)}

    def test_public_can_return_twenty_and_never_source_without_private_history(self):
        from jewelry_agents import public_recommendation as service
        with patch.object(service, 'fetch_catalog', side_effect=lambda: self.fixtures()), \
             patch.object(service.retrieval, 'search_qdrant', side_effect=ConnectionError), \
             patch.object(service.retrieval, 'graph_search_candidates', side_effect=ConnectionError):
            result, degraded = service.recommend_public(1, 20)
        self.assertEqual(len(result), 20)
        self.assertNotIn(1, [item['ProductID'] for item in result])
        self.assertEqual(len(degraded), 2)
        self.assertTrue(all(item['GraphEvidence'] == [] for item in result))

    def test_final_catalog_change_removes_stock_and_invalid_graph_paths(self):
        from jewelry_agents import public_recommendation as service
        initial, latest = self.fixtures(), self.fixtures()
        latest[2]['Stock'] = 0
        latest[3]['MaterialID'] = 99
        graph = [{'ProductID': 3, 'paths': [{'relationship': 'MADE_OF', 'target_id': 2,
                  'source_product_id': 1, 'candidate_product_id': 3}]}]
        with patch.object(service, 'fetch_catalog', side_effect=[initial, latest]), \
             patch.object(service.retrieval, 'search_qdrant', return_value=[]), \
             patch.object(service.retrieval, 'graph_search_candidates', return_value=graph):
            result, _ = service.recommend_public(1, 3)
        self.assertNotIn(2, [item['ProductID'] for item in result])
        self.assertEqual(next(item for item in result if item['ProductID'] == 3)['GraphEvidence'], [])

    def test_both_api_paths_ignore_caller_customer_identity_and_skip_legacy_imports(self):
        from fastapi.testclient import TestClient
        api = importlib.import_module('api')
        fake = [{'ProductID': 2, 'ProductName': 'Synthetic', 'SalePrice': '100', 'Stock': 1}]
        with patch.dict('os.environ', {'LUMIERE_PUBLIC_RECOMMENDATIONS_V2_ENABLED': 'true'}), \
             patch('jewelry_agents.public_recommendation.recommend_public', return_value=(fake, [])) as call, \
             patch.dict('sys.modules', {'hybrid_recommendation': None, 'hybrid_recommendation_v2': None}):
            for path in ('/recommendations', '/recommendations/v2'):
                response = TestClient(api.app).get(path, params={'customer_id': 'OTHER_CUSTOMER', 'product_id': 1, 'number': 4})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()['personalized'])
                self.assertEqual(response.json()['data'], fake)
            self.assertEqual(call.call_args.args, (1, 4))

    def test_failures_log_safe_source_diagnostics_and_preserve_fallback(self):
        from jewelry_agents import public_recommendation as service
        from shared.retrieval_limits import SourceUnavailable
        from shared import observability
        errors = [(ConnectionError('private-query-password-url'), 'exception'),
                  (TimeoutError('private-query-password-url'), 'timeout'),
                  (SourceUnavailable('Source already has a retrieval in flight'), 'in_flight'),
                  (SourceUnavailable('Source is cooling down'), 'cooldown'),
                  (SourceUnavailable('Retrieval exceeded its source time budget'), 'timeout')]
        for error, reason in errors:
            with self.subTest(reason=reason), \
                 patch.object(service, 'fetch_catalog', side_effect=lambda: self.fixtures()), \
                 patch.object(service.retrieval, 'search_qdrant', side_effect=error), \
                 patch.object(service.retrieval, 'graph_search_candidates', side_effect=error), \
                 self.assertLogs('lumiere.retrieval', level='WARNING') as logs:
                token = observability._request_id.set('9cd012d1-4ef3-457d-b6b9-8bca2fb226ac')
                try: result, degraded = service.recommend_public(1, 3)
                finally: observability._request_id.reset(token)
            self.assertEqual(len(result), 3)
            self.assertEqual(degraded, ['dense_unavailable', 'graph_unavailable'])
            events = [json.loads(record.getMessage()) for record in logs.records]
            self.assertEqual([e['source'] for e in events], ['dense', 'graph'])
            self.assertTrue(all(e['reason'] == reason for e in events))
            self.assertTrue(all(e['request_id'] == '9cd012d1-4ef3-457d-b6b9-8bca2fb226ac' for e in events))
            self.assertTrue(all(e['duration_seconds'] >= 0 for e in events))
            self.assertNotIn('private-query', str(events))
            self.assertNotIn('private-query', str(result))

    def test_public_path_records_dense_and_graph_metric_outcomes(self):
        from jewelry_agents import public_recommendation as service
        from shared import observability
        metrics = observability.Metrics('ai-api')
        token = observability._current_metrics.set(metrics)
        try:
            with patch.object(service, 'fetch_catalog', side_effect=lambda: self.fixtures()), \
                 patch.object(service.retrieval, 'search_qdrant', side_effect=TimeoutError), \
                 patch.object(service.retrieval, 'graph_search_candidates', return_value=[]):
                result, degraded = service.recommend_public(1, 3)
        finally: observability._current_metrics.reset(token)
        samples = {tuple(sorted(s.labels.items())): s.value for family in metrics.registry.collect()
                   for s in family.samples if s.name == 'lumiere_ai_stage_seconds_count'}
        self.assertEqual(samples[tuple(sorted({'service': 'ai-api', 'stage': 'dense', 'outcome': 'error'}.items()))], 1)
        self.assertEqual(samples[tuple(sorted({'service': 'ai-api', 'stage': 'graph', 'outcome': 'ok'}.items()))], 1)
        self.assertEqual(len(result), 3)
        self.assertEqual(degraded, ['dense_unavailable'])
        for stage in ('catalog', 'verification', 'fusion'):
            self.assertEqual(samples[tuple(sorted({'service': 'ai-api', 'stage': stage, 'outcome': 'ok'}.items()))], 1)

    def test_public_admission_is_opt_in_without_changing_other_retrieval_callers(self):
        from jewelry_agents import retrieval
        from shared.retrieval_limits import SourceGate
        gate = SourceGate('public-admission-contract')
        try:
            with patch.dict('os.environ', {'LUMIERE_RETRIEVAL_LIMITS_ENABLED': 'true'}), \
                 patch.object(retrieval, '_dense_gate', gate), \
                 patch.object(retrieval, '_search_qdrant', return_value=[]) as dense, \
                 patch.object(gate, 'call', wraps=gate.call) as immediate, \
                 patch.object(gate, 'call_with_admission', wraps=gate.call_with_admission) as admitted:
                retrieval.search_qdrant('query', wait_for_slot=True)
                retrieval.search_qdrant('query')
                self.assertEqual(admitted.call_count, 1)
                self.assertEqual(immediate.call_count, 1)
                self.assertEqual(dense.call_count, 2)
                self.assertNotIn('wait_for_slot', dense.call_args.kwargs)
        finally:
            gate.close()

    def test_public_graph_admission_preserves_default_path_and_reference(self):
        from jewelry_agents import retrieval
        from shared.retrieval_limits import SourceGate
        gate = SourceGate('public-graph-admission')
        reference = {'reference_product': {'ProductID': 12}, 'required_relationships': []}
        try:
            with patch.dict('os.environ', {'LUMIERE_RETRIEVAL_LIMITS_ENABLED': 'true'}), \
                 patch.object(retrieval, '_graph_gate', gate), \
                 patch.object(retrieval, '_graph_search_candidates', return_value=[]) as graph, \
                 patch.object(gate, 'call', wraps=gate.call) as immediate, \
                 patch.object(gate, 'call_with_admission', wraps=gate.call_with_admission) as admitted:
                retrieval.graph_search_candidates('', reference, wait_for_slot=True)
                retrieval.graph_search_candidates('', reference)
                self.assertEqual(admitted.call_count, 1)
                self.assertEqual(immediate.call_count, 1)
                self.assertEqual(graph.call_args.args, ('', reference))
                self.assertFalse(graph.call_args.kwargs)
        finally:
            gate.close()
