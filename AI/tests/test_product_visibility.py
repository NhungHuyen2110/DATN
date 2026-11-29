"""Hidden IDs absent from live catalog must never escape stale retrieval sources."""
import unittest
from unittest.mock import patch

from test_search_service import product, parse_price
from jewelry_agents.search_service import search


class VisibilityContracts(unittest.TestCase):
    def test_legacy_public_catalog_uses_fresh_visible_catalog_without_csv(self):
        from fastapi.testclient import TestClient
        import api
        live={1:product(1),2:product(2)}
        with patch('jewelry_agents.business_catalog.fetch_catalog',side_effect=lambda:dict(live)), \
             patch.object(api.pd,'read_csv',side_effect=AssertionError('CSV forbidden')):
            client=TestClient(api.app)
            self.assertEqual([p['ProductID'] for p in client.get('/products').json()['data']],[1,2])
            live.pop(2)
            self.assertEqual([p['ProductID'] for p in client.get('/products').json()['data']],[1])
            self.assertFalse(client.get('/products/2').json()['success'])
            live.clear()
            self.assertEqual(client.get('/products').json()['data'],[])

    def test_legacy_public_catalog_fails_closed_when_live_source_unavailable(self):
        from fastapi.testclient import TestClient
        import api
        from jewelry_agents.business_catalog import CatalogUnavailable
        with patch('jewelry_agents.business_catalog.fetch_catalog',side_effect=CatalogUnavailable):
            self.assertEqual(TestClient(api.app).get('/products').status_code,503)
            self.assertEqual(TestClient(api.app).get('/products/1').status_code,503)

    def test_chat_search_discards_stale_dense_and_graph_ids(self):
        live={1:product(1),3:product(3)}
        result=search('nhẫn bạc',3,
                      dense=lambda *a,**k:[{'ProductID':2},{'ProductID':3}],
                      graph=lambda *a,**k:[{'ProductID':2,'paths':[]}],
                      catalog=lambda:live,parse_price=parse_price)
        self.assertNotIn(2,[item['ProductID'] for item in result['products']])

    def test_recommendations_recheck_visibility_after_retrieval(self):
        from jewelry_agents import public_recommendation as service
        initial={i:product(i) for i in (1,2,3)}
        latest={i:initial[i] for i in (1,3)}
        with patch.object(service,'fetch_catalog',side_effect=[initial,latest]), \
             patch.object(service.retrieval,'search_qdrant',return_value=[{'ProductID':2},{'ProductID':3}]), \
             patch.object(service.retrieval,'graph_search_candidates',return_value=[]):
            result,_=service.recommend_public(1,3)
        self.assertEqual([p['ProductID'] for p in result],[3])

    def test_hidden_recommendation_source_is_unavailable(self):
        from jewelry_agents import public_recommendation as service
        with patch.object(service,'fetch_catalog',return_value={3:product(3)}):
            with self.assertRaises(LookupError):service.recommend_public(1,3)
