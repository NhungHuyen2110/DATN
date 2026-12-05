"""Historical recommendation failure propagation and recovery, synthetic dependencies only."""
import importlib
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from jewelry_agents import public_recommendation as service
from jewelry_agents.business_catalog import CatalogUnavailable


class Prompt08RecommendationFailures(unittest.TestCase):
    def setUp(self):
        self.api=importlib.import_module('api')
        self.catalog={pid:{'ProductID':pid,'ProductName':'Synthetic '+str(pid),'Price':'100.25','Stock':2,
            'CategoryID':1,'Category':'Nhẫn','MaterialID':1,'Material':'Bạc 925','GemstoneID':6,'Gemstone':'CZ'} for pid in (1,2,3)}
        self.env=patch.dict('os.environ',{'LUMIERE_PUBLIC_RECOMMENDATIONS_V2_ENABLED':'true'});self.env.start();self.addCleanup(self.env.stop)

    def get(self,product=1,number=4):
        return TestClient(self.api.app).get('/recommendations/v2',params={'customer_id':'UNTRUSTED_OTHER_CUSTOMER','product_id':product,'number':number})

    def test_historical_graph_timeout_then_final_catalog_readtimeout_returns503_without_stale_prices(self):
        from shared.retrieval_limits import SourceUnavailable
        with patch.object(service,'fetch_catalog',side_effect=[self.catalog,CatalogUnavailable('Current catalog source unavailable within deadline')]), \
                patch.object(service.retrieval,'search_qdrant',return_value=[]), \
                patch.object(service.retrieval,'graph_search_candidates',side_effect=SourceUnavailable('Retrieval exceeded its source time budget')):
            response=self.get()
        self.assertEqual(response.status_code,503)
        self.assertNotIn('data',response.json());self.assertNotIn('100.25',response.text)

    def test_catalog_read_recovers_on_fresh_request_and_uses_current_price_stock(self):
        current={pid:{**row,'Price':'250.75','Stock':0 if pid==2 else 3} for pid,row in self.catalog.items()}
        with patch.object(service,'fetch_catalog',side_effect=[CatalogUnavailable('Timeout'),self.catalog,current]), \
                patch.object(service.retrieval,'search_qdrant',return_value=[]),patch.object(service.retrieval,'graph_search_candidates',return_value=[]):
            unavailable=self.get();recovered=self.get()
        self.assertEqual(unavailable.status_code,503);self.assertEqual(recovered.status_code,200)
        self.assertEqual([row['ProductID'] for row in recovered.json()['data']],[3])
        self.assertEqual(recovered.json()['data'][0]['SalePrice'],'250.75')

    def test_empty_eligible_results_are200_and_missing_anchor_is404(self):
        with patch.object(service,'fetch_catalog',return_value={1:self.catalog[1]}), \
                patch.object(service.retrieval,'search_qdrant',return_value=[]),patch.object(service.retrieval,'graph_search_candidates',return_value=[]):
            empty=self.get();missing=self.get(product=999)
        self.assertEqual(empty.status_code,200);self.assertEqual(empty.json()['data'],[])
        self.assertEqual(missing.status_code,404)

    def test_invalid_number_never_enters_retrieval(self):
        with patch.object(service,'recommend_public',side_effect=AssertionError('Retrieval must not run')):
            self.assertEqual(self.get(number=0).status_code,422)

    def test_graph_evidence_survives_dense_timeout_and_duplicate_sources_do_not_duplicate_products(self):
        graph=[{'ProductID':2,'paths':[{'relationship':'MADE_OF','target_id':1,'source_product_id':1,'candidate_product_id':2}]}]*2
        with patch.object(service,'fetch_catalog',return_value=self.catalog), \
                patch.object(service.retrieval,'search_qdrant',side_effect=TimeoutError),patch.object(service.retrieval,'graph_search_candidates',return_value=graph):
            response=self.get()
        self.assertEqual(response.status_code,200);self.assertEqual(response.json()['status'],'degraded')
        ids=[row['ProductID'] for row in response.json()['data']];self.assertEqual(len(ids),len(set(ids)));self.assertNotIn(1,ids)
        self.assertTrue(next(row for row in response.json()['data'] if row['ProductID']==2)['GraphEvidence'])

    def test_invalid_internal_credential_is404_before_dependency_access(self):
        with patch.dict('os.environ',{'LUMIERE_AI_DIAGNOSTICS_TOKEN':'synthetic-test-only'}), \
                patch.object(service,'fetch_catalog',side_effect=AssertionError('No retrieval')):
            response=TestClient(self.api.app).post('/internal/retrieval-diagnostics',json={'query':'nhẫn'},headers={'Authorization':'Bearer wrong-fixture'})
        self.assertEqual(response.status_code,404)


if __name__=='__main__':unittest.main()
