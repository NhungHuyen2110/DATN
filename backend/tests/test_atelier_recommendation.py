"""Focused ranking/authorization/filter/revalidation tests, SQLite only."""
import math
from unittest.mock import patch
import unittest
from sqlalchemy.orm import Session
import test_design_brief as briefs
from shared.atelier_ranking import fuse, weights, behavioral_score, kg_score, content_scores, deduplicate_evidence


class ScoringTests(unittest.TestCase):
    def test_formula_and_missing_component_reweight(self):
        result = fuse(dict(content=1., semantic=.8, kg=.5, behavior=.2))
        self.assertAlmostEqual(result['score'], .73)
        result = fuse(dict(content=.8, semantic=None, kg=None, behavior=.4))
        self.assertAlmostEqual(result['effective_weights']['content'], .4 / .55)
        self.assertIsNone(result['components']['semantic']['score'])
        self.assertAlmostEqual(result['score'], (.4 * .8 + .15 * .4) / .55)
        for config in ({}, dict(content=0, semantic=0, kg=0, behavior=0), dict(content=1, semantic=0, kg=0, behavior=float('nan'))):
            with self.assertRaises(ValueError): weights(config)

    def test_components_independent_content_and_kg_popularity(self):
        candidates = [{'id': 1, 'text': 'Nhẫn vàng Ruby'}, {'id': 2, 'text': 'Nhẫn bạc Diamond'}]
        result = content_scores(candidates, 'Nhẫn vàng Ruby')
        self.assertGreater(result[1], result[2])
        rare = {'evidence_key': 'a', 'dimension': 'material', 'value': 2, 'degree': 2}
        common = dict(rare, degree=100)
        self.assertGreater(kg_score([rare], 1), kg_score([common], 1))
        self.assertEqual(kg_score([rare, rare], 1), kg_score([rare], 1))
        self.assertEqual(fuse({'content': 1, 'semantic': .2}, enabled=['semantic'])['score'], .2)

    def test_behavior_current_priority_deduplication_and_no_shared_kg_tokens(self):
        e = {'key': 'p', 'source': 'delivered_paid', 'product_id': 1, 'preferences': {'material': 2, 'gemstone': 1}}
        duplicate = dict(e, key='w', source='wishlist')
        self.assertEqual(len(deduplicate_evidence([e, duplicate])), 1)
        p = {'attributes': {'material': 2, 'gemstone': 2}}
        score, trace = behavioral_score(p, [e, duplicate], suppressed=['gemstone'])
        self.assertEqual(score, 1)
        self.assertEqual(len(trace), 1)
        score, trace = behavioral_score(p, [e], suppressed=['gemstone'], consumed=['p:material'])
        self.assertIsNone(score)
        self.assertFalse(trace)


class AtelierRecommendationTests(briefs.DesignBriefTests):
    def recommend(self, token='test-token', saved=None, components=None):
        current = saved or self.get_intent(token)[1]
        body = {'expected_revision': current['revision'], 'session_binding': current['session_binding']}
        if components is not None: body['components'] = components
        return self.api('POST', '/atelier/recommendations', body, token=token)

    def test_auth_scope_and_revision(self):
        saved = self.put_intent({'category': '1'})[1]
        for token, code in [(None, 401), ('staff', 403), ('admin', 403), ('bad', 401)]:
            self.assertEqual(self.recommend(token, saved)[0], code)
        self.assertEqual(self.recommend('other', saved)[0], 409)
        self.put_intent({'category': '1', 'notes': 'changed'})
        self.assertEqual(self.recommend(saved=saved)[0], 409)

    def test_cold_start_content_fallback_and_business_constraints(self):
        self.put_intent({'category': '1', 'budget': '13'})
        missing = {'semantic': {}, 'kg': {}, 'status': {'semantic': 'timeout', 'kg': 'stale'}}
        with patch('app.services.atelier_recommendation.fetch_signals', return_value=missing):
            code, result = self.recommend()
        self.assertEqual(code, 200)
        self.assertEqual(result['returned'], 2)
        self.assertTrue(result['cold_start'] and result['degraded'])
        self.assertTrue(all(r['components']['content']['weight'] == 1 for r in result['items']))
        self.put_intent({'category': '1', 'budget': '0'})
        self.assertEqual(self.recommend(components=['content'])[1]['returned'], 0)
        self.assertFalse(self.recommend(components=['content'])[1]['constraints_relaxed'])

    def test_missing_verified_style_and_stone_free_are_not_mismatches(self):
        self.put_intent({'category': '1', 'style': 'elegant'})
        result = self.recommend(components=['content'])[1]
        self.assertEqual(result['returned'], 0)
        self.assertIn('style', result['unverified_constraints'])
        self.assertNotIn('known_review_mismatch', result['exclusions'])
        self.put_intent({'category': '1', 'ring-shape': 'Trơn'})
        result = self.recommend(components=['content'])[1]
        self.assertIn('stone_policy', result['unverified_constraints'])
        self.assertEqual(result['returned'], 0)

    def test_verified_style_evidence_included_only_when_review_enabled(self):
        self.put_intent({'category': '1', 'style': 'elegant'})
        with Session(self.engine) as db, db.begin():
            db.add(self.models.ProductAttributeReview(product_id=1, label='Style', canonical_id='elegant',
                source_reference='Isolated approval', reviewed_by=4, active=True, version=1, review_log=[]))
        with patch.dict('os.environ', {'LUMIERE_ATTRIBUTE_REVIEWS_ENABLED': 'true'}):
            result = self.recommend(components=['content'])[1]
        self.assertEqual([r['product_id'] for r in result['items']], [1])

    def test_final_revalidation_discards_newly_hidden_and_price_changed(self):
        self.put_intent({'category': '1', 'budget': '13'})
        def changed(payload):
            with Session(self.engine) as other, other.begin():
                other.get(self.models.Product, 1).is_visible = False
                other.get(self.models.Product, 2).sale_price = 20
            return {'semantic': {'1': 1., '2': 1.}, 'kg': {}, 'status': {'semantic': 'available', 'kg': 'unavailable'}}
        with patch('app.services.atelier_recommendation.fetch_signals', side_effect=changed):
            result = self.recommend()[1]
        self.assertEqual(result['returned'], 0)
        self.assertEqual(result['exclusions']['not_sellable'], 1)
        self.assertEqual(result['exclusions']['over_budget'], 1)

    def test_changed_brief_during_retrieval_and_ablations(self):
        self.put_intent({'category': '1'})
        def changed(payload):
            self.put_intent({'category': '1', 'notes': 'newer'})
            return {'semantic': {}, 'kg': {}, 'status': {}}
        with patch('app.services.atelier_recommendation.fetch_signals', side_effect=changed):
            self.assertEqual(self.recommend()[0], 409)
        self.assertEqual(self.recommend(components=['content'])[0], 200)
        self.assertEqual(self.recommend(components=['content', 'content'])[0], 422)
        self.assertEqual(self.recommend(components=['invented'])[0], 422)

    def test_behavioral_ordering_and_cold_source_missing_is_not_zero(self):
        with Session(self.engine) as db, db.begin():
            db.add(self.models.Material(id=2, name='Vàng 10K'))
            db.flush()
            db.get(self.models.Product, 2).material_id = 2
        self.add_favorite(2)
        self.put_intent({'category': '1'})
        result = self.recommend(components=['behavior'])[1]
        self.assertEqual(len(result['items']), 2)
        self.assertTrue(all(r['components']['kg']['score'] is None for r in result['items']))
        self.assertTrue(all(r['behavioral_evidence'] for r in result['items']))
        self.assertEqual(result['items'][0]['product_id'], 2)
        self.put_intent({'category': '1', 'material': '1'})
        result = self.recommend(components=['content', 'behavior'])[1]
        self.assertEqual([r['product_id'] for r in result['items']], [1])

    def test_limit_five_and_each_component_ablation(self):
        from decimal import Decimal
        with Session(self.engine) as db, db.begin():
            for ident in range(3, 9):
                db.add(self.models.Product(id=ident, sku=f'S-{ident}', barcode=f'B-{ident}', name=f'Nhẫn {ident}',
                    category_id=1, brand_id=1, material_id=1, gemstone_id=1, collection_id=1, weight=1,
                    sale_price=Decimal('12.34'), wholesale_price=10, cost_price=8, stock=5))
        self.put_intent({'category': '1'})
        self.assertEqual(self.recommend(components=['content'])[1]['returned'], 5)
        remote = {'semantic': {str(i): i / 10 for i in range(1, 9)},
                  'kg': {str(i): {'score': .5, 'paths': [], 'consumed_tokens': []} for i in range(1, 9)},
                  'status': {'semantic': 'available', 'kg': 'available'}}
        for component in ('semantic', 'kg'):
            with self.subTest(component=component), patch('app.services.atelier_recommendation.fetch_signals', return_value=remote):
                result = self.recommend(components=[component])[1]
            self.assertEqual(result['returned'], 5)
            self.assertTrue(all(row['components'][component]['weight'] == 1 for row in result['items']))
            self.assertTrue(all(0 <= row['score'] <= 1 for row in result['items']))
