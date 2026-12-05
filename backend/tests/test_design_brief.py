"""Focused normalization, session ownership, current-vs-history and concurrency tests."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch
import sqlalchemy as sa
from sqlalchemy.orm import Session
import test_customer_content as fixtures
from app.schemas.design_brief import normalize, IntentWrite


class NormalizationTests(unittest.TestCase):
    def test_four_categories_and_custom_values(self):
        cases = [
            {'category': '1', 'ring-mode': 'pair', 'ring-size-1': 'custom', 'ring-size-1-custom': '12.5',
             'ring-size-2': '14', 'ring-width': 'custom', 'ring-width-custom': '2.1', 'ring-engrave': 'yes',
             'ring-engraving-1': 'Kỷ niệm', 'ring-engraving-2': '2026'},
            {'category': '2', 'necklace-length': 'custom', 'necklace-length-custom': '42.5', 'necklace-chain': 'Khác',
             'necklace-chain-description': 'Dây mong muốn', 'pendant': 'letter', 'lettering-text': 'Đ', 'lettering-font': 'classic'},
            {'category': '4', 'wrist-size': '15', 'bracelet-style': 'Dây rút', 'charm': 'name',
             'charm-count': '2', 'lettering-text': 'Ánh Mai', 'lettering-heart': 'yes'},
            {'category': '3', 'earring-symmetry': 'asymmetric', 'earring-left-design': 'Mặt trăng',
             'earring-right-design': 'Ngôi sao', 'earring-type': 'Dài', 'earring-lock': 'Móc'},
        ]
        for form in cases:
            with self.subTest(form=form):
                result = normalize(form)
                self.assertEqual(result['form'], form)
        self.assertEqual(normalize(cases[0])['dimensions']['ring-width']['unit'], 'mm')
        self.assertEqual(normalize(cases[1])['dimensions']['necklace-length']['value'], '42.5')

    def test_invalid_choices_dependencies_conflicts_and_limits(self):
        cases = [
            {'category': '5'}, {'category': '1', 'customer_id': '2'},
            {'category': '1', 'occasion': 'other'}, {'category': '1', 'theme': 'zodiac'},
            {'category': '1', 'ring-shape': 'Khác'}, {'category': '1', 'ring-engrave': 'yes'},
            {'category': '1', 'ring-mode': 'pair', 'ring-engrave': 'yes', 'ring-engraving-1': 'A'},
            {'category': '2', 'pendant': 'letter', 'lettering-text': 'AB'},
            {'category': '4', 'charm': 'name', 'lettering-text': '<script>'},
            {'category': '3', 'earring-symmetry': 'asymmetric', 'earring-left-design': 'A'},
            {'category': '1', 'ring-shape': 'Trơn', 'gemstone': '1'},
            {'category': '1', 'ring-stone-shape': 'Không đá', 'gemstone': '2'},
            {'category': '2', 'pendant': 'none', 'necklace-stones': 'Viền mặt dây'},
            {'category': '2', 'necklace-stones': 'Không đính đá', 'gemstone': '3'},
            {'category': '4', 'charm': 'name', 'lettering-text': 'A', 'gemstone': '1'},
            {'category': '1', 'ring-size-1': 'custom', 'ring-size-1-custom': '12.2'},
            {'category': '1', 'ring-width': 'custom', 'ring-width-custom': 'NaN'},
            {'category': '2', 'necklace-length': 'custom', 'necklace-length-custom': '151'},
            {'category': '4', 'charm': 'heart', 'charm-count': '21'},
            {'category': '1', 'budget': '-1'}, {'category': '1', 'budget': '1.5'},
            {'category': '1', 'budget': '1000000000000000'},
            {'category': '1', 'notes': 'x' * 2001}, {'category': '1', 'notes': '\x00'},
            {'category': '1', 'material': '99'},
        ]
        for form in cases:
            with self.subTest(form=form), self.assertRaises(ValueError):
                normalize(form)

    def test_inactive_fields_removed_other_text_unicode_and_budget(self):
        result = normalize({'category': '1', 'ring-mode': 'single', 'ring-size-2': 'custom', 'ring-size-2-custom': '14',
                            'pendant': 'name', 'lettering-text': 'Old name', 'occasion-description': 'old',
                            'budget': '005.000.000 VNĐ', 'notes': '  a\u0301\nB  '})
        self.assertEqual(result['form'], {'category': '1', 'ring-mode': 'single', 'budget': '5000000', 'notes': 'á\nB'})
        self.assertEqual(len(result['ignored_fields']), 5)
        self.assertEqual(normalize({'category': '1', 'budget': '0'})['budget_vnd'], '0')
        IntentWrite(brief={'category': '1'}, expected_revision=0, session_binding='a' * 64)
        with self.assertRaises(ValueError):
            IntentWrite(brief={'category': 1}, expected_revision=0, session_binding='a' * 64)


class DesignBriefTests(fixtures.CustomerContentTests):
    def get_intent(self, token='test-token'):
        return self.api(path='/atelier/design-brief', token=token)

    def put_intent(self, brief, token='test-token', saved=None, reference=None):
        current = saved if saved is not None else self.get_intent(token)[1]
        return self.api('PUT', '/atelier/design-brief', {'brief': brief, 'expected_revision': current['revision'],
            'session_binding': current['session_binding'], 'reference_product_id': reference}, token=token)

    def setUp(self):
        super().setUp()
        # This fixture's lookup names match the approved real form contract.
        with Session(self.engine) as db, db.begin():
            db.get(self.models.Category, 1).name = 'Nhẫn'
            db.get(self.models.Material, 1).name = 'Bạc 925'
            db.get(self.models.Gemstone, 1).name = 'Diamond'

    def test_current_intent_does_not_enter_long_term_profile_and_latest_is_immediate(self):
        before = self.api(path='/atelier/profile')[1]
        self.assertEqual(self.put_intent({'category': '1', 'material': '1', 'notes': 'Ý tưởng hôm nay'})[0], 200)
        context = self.api(path='/atelier/design-context')[1]
        self.assertEqual(context['current_design_intent']['brief']['form']['notes'], 'Ý tưởng hôm nay')
        self.assertEqual(context['retrieval_input']['intent_source'], 'postgresql')
        self.assertFalse(context['retrieval_input']['history_may_override_current'])
        self.assertEqual(self.api(path='/atelier/profile')[1], before)
        self.put_intent({'category': '1', 'notes': 'Brief mới nhất'})
        self.assertEqual(self.api(path='/atelier/design-context')[1]['current_design_intent']['brief']['form']['notes'], 'Brief mới nhất')

    def test_session_ownership_binding_and_revision_conflicts(self):
        original = self.get_intent()[1]
        self.assertEqual(self.put_intent({'category': '1'}, saved=original)[0], 200)
        self.assertEqual(self.get_intent('other')[1]['revision'], 0)
        self.assertEqual(self.put_intent({'category': '1'}, token='other', saved=original)[0], 409)
        self.assertEqual(self.put_intent({'category': '1', 'notes': 'stale'}, saved=original)[0], 409)
        for token, expected in [(None, 401), ('bad', 401), ('staff', 403), ('admin', 403)]:
            self.assertEqual(self.get_intent(token)[0], expected)
        with Session(self.engine) as db, db.begin():
            db.get(self.User, 1).is_active = False
        self.assertEqual(self.get_intent()[0], 401)

    def test_idempotent_put_reset_tombstone_and_legacy_api(self):
        first = self.put_intent({'category': '1', 'occasion': 'other', 'occasion-description': 'Ngày riêng'})[1]
        repeat = self.put_intent(first['brief']['form'])[1]
        self.assertEqual(first['revision'], repeat['revision'])
        body = {'expected_revision': first['revision'], 'session_binding': first['session_binding']}
        status, cleared = self.api('DELETE', '/atelier/design-brief', body)
        self.assertEqual(status, 200)
        self.assertIsNone(cleared['brief'])
        self.assertGreater(cleared['revision'], first['revision'])
        self.assertEqual(self.put_intent({'category': '1'}, saved=first)[0], 409)
        self.assertEqual(self.api('PUT', '/atelier/brief', {'material': [1]})[0], 200)
        self.assertEqual(self.api(path='/atelier/brief')[1]['preferences']['material'], [1])
        self.assertIsNone(self.get_intent()[1]['brief'])

    def test_taxonomy_verified_evidence_unknowns_reference_and_history_priority(self):
        self.add_favorite()
        self.api('PUT', '/atelier/brief', {'material': [1]})
        request = {'category': '1', 'material': '1', 'style': 'elegant', 'color': 'pink', 'ring-width': '2'}
        saved = self.put_intent(request, reference=1)[1]
        self.assertEqual(saved['reference']['id'], 1)
        mapping = saved['mapping']
        self.assertEqual(mapping['catalog_references'][1]['graph_target']['relationship'], 'MADE_OF')
        self.assertEqual(mapping['reviewed_attribute_requests'][0]['reviewed_product_count'], 0)
        self.assertTrue(any(v['field'] == 'color' for v in mapping['unsupported_attributes']))
        context = self.api(path='/atelier/design-context')[1]
        self.assertTrue(all('material' not in e['preferences'] for e in context['effective_historical_evidence']))
        with Session(self.engine) as db, db.begin():
            db.add(self.models.ProductAttributeReview(product_id=1, label='Style', canonical_id='elegant',
                source_reference='Isolated human approval', reviewed_by=4, active=True, version=1, review_log=[]))
        with patch.dict('os.environ', {'LUMIERE_ATTRIBUTE_REVIEWS_ENABLED': 'true'}):
            reviewed = self.get_intent()[1]['mapping']['reviewed_attribute_requests'][0]
            self.assertEqual(reviewed['classification'], 'reviewed_attribute_request')
            self.assertEqual(reviewed['reviewed_product_count'], 1)
        with Session(self.engine) as db, db.begin():
            db.get(self.models.Material, 1).name = 'Different taxonomy'
        self.assertEqual(self.get_intent()[0], 200)
        self.assertEqual(self.put_intent(request)[0], 422)

    def test_stoneless_current_intent_suppresses_historical_gemstones_and_hidden_reference(self):
        self.add_favorite()
        self.put_intent({'category': '1', 'ring-shape': 'Trơn'}, reference=1)
        context = self.api(path='/atelier/design-context')[1]
        self.assertIn('gemstone', context['retrieval_input']['suppressed_historical_dimensions'])
        self.assertTrue(all('gemstone' not in e['preferences'] for e in context['effective_historical_evidence']))
        with Session(self.engine) as db, db.begin():
            db.get(self.models.Product, 1).is_visible = False
        intent = self.get_intent()[1]
        self.assertTrue(intent['reference_unavailable'])
        self.assertIsNone(intent['reference'])
        self.assertEqual(intent['brief']['form']['ring-shape'], 'Trơn')

    def test_schema_access_and_rejected_payload_preserves_existing_brief(self):
        saved = self.put_intent({'category': '1', 'notes': 'Keep me'})[1]
        body = {'brief': {'category': '1', 'customer_id': '2'}, 'expected_revision': saved['revision'],
                'session_binding': saved['session_binding']}
        self.assertEqual(self.api('PUT', '/atelier/design-brief', body)[0], 422)
        self.assertEqual(self.get_intent()[1]['brief'], saved['brief'])
        self.assertEqual(self.api(path='/atelier/design-schema')[0], 200)
        self.assertEqual(self.api(path='/atelier/design-schema', token='staff')[0], 403)
        self.assertEqual(self.api(path='/atelier/design-context', token=None)[0], 401)
