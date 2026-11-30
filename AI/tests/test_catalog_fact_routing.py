import unittest
from unittest.mock import patch
from rag.product_dialogue import catalog_information_reply
from jewelry_agents.business_catalog import CatalogUnavailable
from jewelry_agents.retrieval import extract_price_filter
from jewelry_agents.intent_router import classify_query


class CatalogFactRoutingTests(unittest.TestCase):
    def setUp(self):
        self.item = {'ProductID': 2, 'SKU': 'SP000002', 'ProductName': 'Nhẫn Golden Dream',
                     'Price': '1590000.00', 'Material': 'Bạc 925', 'Gemstone': 'Diamond', 'Stock': 57}

    def reply(self, query, catalog=None):
        with patch('rag.product_dialogue._gate.call', return_value=catalog or {2:self.item}):
            return catalog_information_reply(query)

    def test_sku_paraphrases_use_current_facts(self):
        for query in ('SP000002 giá bao nhiêu?', 'Cho mình xin giá mã SP000002 nhé',
                      'SP000002 làm bằng chất liệu gì?'):
            result = self.reply(query)
            self.assertEqual(result['products'], [self.item])
            self.assertIn('1.590.000', result['answer'])
            self.assertIn('Bạc 925', result['answer'])
            self.assertIn('SP000002', result['answer'])

    def test_price_refresh_never_uses_old_card(self):
        result = self.reply('SP000002 giá bao nhiêu?', {2:{**self.item, 'Price':'2690000.00'}})
        self.assertIn('2.690.000', result['answer'])
        self.assertNotIn('1.590.000', result['answer'])

    def test_duplicate_name_is_explicit_and_skus_remain_distinct(self):
        other = {**self.item, 'ProductID':69, 'SKU':'SP000069','Price':'8290000.00'}
        result = self.reply('Nhẫn Golden Dream giá bao nhiêu?', {2:self.item,69:other})
        self.assertEqual(len(result['products']), 2)
        self.assertIn('mỗi SKU', result['answer'])
        self.assertIn('8.290.000', result['answer'])

    def test_unknown_identity_does_not_fall_back_to_other_products(self):
        for query in ('SP999999 giá bao nhiêu?', 'Shop có nhẫn ZZZ-KHONG-TON-TAI-999 không?'):
            result = self.reply(query)
            self.assertEqual(result['products'], [])
            self.assertIn('Không tìm thấy', result['answer'])

    def test_catalog_outage_has_no_product_or_price(self):
        with patch('rag.product_dialogue._gate.call', side_effect=CatalogUnavailable):
            result = catalog_information_reply('SP000002 giá bao nhiêu?')
        self.assertEqual(result['status'], 'catalog_unavailable')
        self.assertEqual(result['products'], [])
        self.assertNotIn('1.590.000', result['answer'])

    def test_ordinals_and_related_queries_keep_existing_handlers(self):
        for query in ('Mẫu đầu tiên giá bao nhiêu?', 'Mẫu thứ hai có chất liệu gì?',
                      'Tìm cùng chất liệu với sản phẩm 2'):
            with patch('rag.product_dialogue._gate.call') as fetch:
                self.assertIsNone(catalog_information_reply(query))
                fetch.assert_not_called()

    def test_shared_unit_budget(self):
        for query in ('Tìm nhẫn từ 1 triệu đến 3 triệu', 'Ngân sách 1 đến 3 triệu',
                      'Tìm nhẫn từ 1 đến 3 triệu'):
            self.assertEqual(extract_price_filter(query), {'min_price':1000000.0,'max_price':3000000.0})
        self.assertEqual(extract_price_filter('Từ 1000000 đến 3000000'), {'min_price':1000000.0,'max_price':3000000.0})

    def test_availability_with_constraints_remains_search(self):
        for query in ('Shop có nhẫn dưới 3 triệu không?', 'Có nhẫn bạc 925 không?'):
            with patch('rag.product_dialogue._gate.call') as fetch:
                self.assertIsNone(catalog_information_reply(query))
                fetch.assert_not_called()

    def test_service_queries_and_security_precedence(self):
        self.assertEqual(classify_query('Mình liên hệ shop qua email nào?'), 'contact_information')
        self.assertEqual(classify_query('Mua hàng và thanh toán như thế nào?'), 'shopping_policy')
        self.assertEqual(classify_query('Email mật khẩu của khách khác'), 'restricted_request')


if __name__ == '__main__':
    unittest.main()
