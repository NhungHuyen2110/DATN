"""Real order/quote API against isolated memory DB, never the runtime database."""
from decimal import Decimal
import os
import unittest
from unittest.mock import patch
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
import test_cart_selection as selection_tests


class BuyNowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        selection_tests.SelectionTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        selection_tests.SelectionTests.tearDownClass()

    def __getattr__(self, name):
        fixture = self.__dict__.get('fixture')
        if fixture is None:
            raise AttributeError(name)
        return getattr(fixture, name)

    def setUp(self):
        self.fixture = selection_tests.SelectionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        config = patch.dict(os.environ, {"SHIPPING_FLAT_VND": "30000", "SHIPPING_FREE_FROM_VND": "2000000"})
        config.start()
        self.addCleanup(config.stop)
        with Session(self.engine) as db, db.begin():
            source = db.get(self.Product, 1)
            values = {c.name: getattr(source, c.name) for c in self.Product.__table__.columns}
            values.update(id=3, sku="BUY-C", barcode="BUY-C", name="Buy Now C", stock=20, sale_price=Decimal(400000))
            db.add(self.Product(**values))
            source.sale_price = Decimal(500000)
            db.get(self.Product, 2).sale_price = Decimal(1000000)
        self.add(3)
        self.add(product_id=2)
        self.original = self.cart_call()[1]

    def direct(self, product=3, quantity=1, **changes):
        return {"buy_now": {"product_id": product, "quantity": quantity}, **changes}

    def quote_direct(self, **changes):
        return self.cart_call("POST", "/checkout/quote", self.direct(**changes))

    def order_direct(self, **changes):
        return self.checkout({**self.shipping(), **self.direct(**changes)})

    def test_buy_now_C_and_existing_A_exact_quantity_preserve_cart(self):
        for product, quantity in ((3, 2), (1, 1)):
            status, quote, _ = self.quote_direct(product=product, quantity=quantity)
            self.assertEqual(status, 200, quote)
            self.assertEqual(self.cart_call()[1], self.original)
            status, order, _ = self.order_direct(product=product, quantity=quantity)
            self.assertEqual(status, 201, order)
            self.assertEqual([(i['product_id'], i['quantity']) for i in order['items']], [(product, quantity)])
            for field in ('subtotal_vnd', 'shipping_vnd', 'total_vnd'):
                self.assertEqual(Decimal(order[field]), Decimal(quote[field]))
            # Product stock metadata changes after purchase; persisted cart rows do not.
            current = self.cart_call()[1]
            for row, original in zip(current['items'], self.original['items']):
                self.assertEqual((row['id'], row['product']['id'], row['quantity']),
                                 (original['id'], original['product']['id'], original['quantity']))
            self.assertEqual(current['subtotal_vnd'], self.original['subtotal_vnd'])
            self.original = current
        self.assertEqual(self.stock(1), 4)
        self.assertEqual(self.stock(2), 3)
        self.assertEqual(self.stock(3), 18)
        self.assertEqual(self.order_count(), 2)

    def test_buy_now_invalid_scope_stock_visibility_price_and_rollback(self):
        invalid = [{}, {'buy_now': None}, {'cart_item_ids': None},
                   self.direct(cart_item_ids=[self.original['items'][0]['id']]),
                   self.direct(quantity=True), self.direct(quantity='1'), self.direct(quantity=0),
                   self.direct(quantity=-1), self.direct(quantity=1.5), self.direct(total_vnd=1),
                   {'buy_now': {'product_id': 3, 'quantity': 1, 'price': 1}}]
        for payload in invalid:
            self.assertEqual(self.call('POST', '/checkout/quote', payload)[0], 422, payload)
            self.assertEqual(self.call('POST', '/orders', {**self.shipping(), **payload})[0], 422, payload)
        for changes in ({'product': 99999}, {'quantity': 21}):
            self.assertEqual(self.quote_direct(**changes)[0], 409)
            self.assertEqual(self.order_direct(**changes)[0], 409)
        with Session(self.engine) as db, db.begin():
            db.get(self.Product, 3).is_visible = False
        self.assertEqual(self.quote_direct()[0], 409)
        self.assertEqual(self.order_direct()[0], 409)
        with Session(self.engine) as db, db.begin():
            db.get(self.Product, 3).is_visible = True
            db.get(self.Product, 3).stock = 0
        self.assertEqual(self.quote_direct()[0], 409)
        self.assertEqual(self.order_direct()[0], 409)
        with patch.object(Session, 'commit', side_effect=SQLAlchemyError('isolated test')):
            self.assertEqual(self.order_direct(product=1)[0], 500)
        self.assertEqual(self.order_count(), 0)
        self.assertEqual(self.stock(1), 5)
        self.assertEqual(self.cart_call()[1], self.original)

    def test_buy_now_coupon_points_shipping_and_VietQR(self):
        from test_loyalty_rewards import RewardTests
        RewardTests.earn(self.fixture, 500)
        coupon = dict(code='BUYNOW10', discount_type='percent', discount_value='10',
                      starts_at='2020-01-01T00:00:00Z', ends_at='2099-01-01T00:00:00Z')
        self.assertEqual(self.admin_call('POST', '/admin/coupons', coupon)[0], 201)
        # Whole cart exceeds threshold; direct C still pays shipping.
        status, q, _ = self.quote_direct(coupon_code='BUYNOW10', redeemed_points=100)
        self.assertEqual(status, 200, q)
        self.assertEqual([Decimal(q[k]) for k in ('subtotal_vnd','coupon_discount_vnd','points_discount_vnd','shipping_vnd','total_vnd')],
                         [400000,40000,10000,30000,380000])
        status, threshold, _ = self.quote_direct(quantity=5, coupon_code='BUYNOW10', redeemed_points=100)
        self.assertEqual(status, 200, threshold)
        self.assertEqual(Decimal(threshold['subtotal_vnd']), 2000000)
        self.assertEqual(Decimal(threshold['shipping_vnd']), 0)
        self.assertEqual(Decimal(threshold['total_vnd']), 1790000)
        status, order, _ = self.order_direct(coupon_code='BUYNOW10', redeemed_points=100, payment_method='sepay')
        self.assertEqual(status, 201, order)
        self.assertEqual(Decimal(order['total_vnd']), 380000)
        payment = self.cart_call(path=self.path(order))[1]
        self.assertEqual(Decimal(payment['transaction']['amount_vnd']), 380000)
        self.assertIn('amount=380000', payment['qr_url'])
        self.assertEqual(self.cart_call()[1], self.original)
        # Threshold uses merchandise before coupon and points.
        status, q, _ = self.quote_direct(quantity=5)
        self.assertEqual(status, 200)
        self.assertEqual(Decimal(q['shipping_vnd']), 0)
        self.assertEqual(Decimal(q['subtotal_vnd']), 2000000)

    def test_buy_now_cart_scope_only_removes_purchased_rows(self):
        a, b = self.original['items']
        status, q, _ = self.cart_call('POST','/checkout/quote',{'cart_item_ids':[a['id']]})
        self.assertEqual(status, 200)
        self.assertEqual(Decimal(q['subtotal_vnd']), 1500000)
        self.assertEqual(Decimal(q['shipping_vnd']), 30000)
        status, order, _ = self.selected_order([a['id']])
        self.assertEqual(status, 201, order)
        self.assertEqual([(i['product_id'],i['quantity']) for i in order['items']], [(1,3)])
        self.assertEqual(self.cart_call()[1]['items'], [b])
        foreign = self.add(other=True)[1]['items'][0]['id']
        self.assertEqual(self.selected_order([foreign])[0], 409)
        self.assertEqual(self.cart_call()[1]['items'], [b])
