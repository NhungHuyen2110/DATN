"""Approved shipping policy on memory fixtures and synthetic payments only."""
from decimal import Decimal as D
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy.orm import Session
from test_loyalty_rewards import RewardTests


class ShippingConfigTests(unittest.TestCase):
    def test_defaults_fallback_precedence_and_invalid_values(self):
        from app.services.shipping import shipping_policy, calculate_shipping
        with TemporaryDirectory() as folder:
            config = Path(folder) / 'shipping.env'
            with patch.dict(os.environ, {'SHIPPING_CONFIG_FILE':str(config)}, clear=True):
                self.assertEqual(shipping_policy(), (D(30000), D(2000000)))
                config.write_text('SHIPPING_FLAT_VND=45000\nSHIPPING_FREE_FROM_VND=3000000\n')
                self.assertEqual(shipping_policy(), (D(45000), D(3000000)))
                with patch.dict(os.environ, {'SHIPPING_FLAT_VND':'30000','SHIPPING_FREE_FROM_VND':'2000000'}):
                    self.assertEqual(shipping_policy(), (D(30000), D(2000000)))
                    for value in ('NaN', '-1', '1.5', '1000001', 'invalid'):
                        with patch.dict(os.environ, {'SHIPPING_FLAT_VND':value}), self.assertRaises(ValueError):
                            calculate_shipping(D(1000000))


class ShippingFeeTests(RewardTests):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {'POSTGRES_DB':'shipping_memory_only'}):
            super().setUpClass()
        from app.core.database import engine
        from sqlalchemy import event
        def deny_live_connection(*args):
            raise AssertionError('Live database access forbidden in shipping tests')
        event.listen(engine, 'connect', deny_live_connection)
        cls.addClassCleanup(event.remove, engine, 'connect', deny_live_connection)

    def setUp(self):
        super().setUp()
        policy = patch.dict(os.environ, {'SHIPPING_FLAT_VND':'30000','SHIPPING_FREE_FROM_VND':'2000000'})
        policy.start(); self.addCleanup(policy.stop)

    def quote(self, **payload):
        status, result, _ = self.cart_call('POST', '/checkout/quote', payload)
        self.assertEqual(status, 200, result)
        return result

    def test_shipping_boundaries_coupon_and_points(self):
        self.earn(5000)
        self.create_coupon(discount_type='percent', discount_value='10', max_discount_vnd=None, min_order_vnd='0')
        self.coupon_cart(price='1000000')
        for subtotal, fee in ((1000000,30000),(1999999,30000),(2000000,0),(2000001,0),(3000000,0)):
            with Session(self.engine) as db, db.begin():
                db.get(self.Product,1).sale_price = D(subtotal)
            q = self.quote()
            self.assertEqual(D(q['shipping_vnd']), fee)
            self.assertEqual(D(q['total_vnd']), subtotal+fee)
        for subtotal in (1000000,2000000):
            with Session(self.engine) as db, db.begin():
                db.get(self.Product,1).sale_price = D(subtotal)
            for coupon, points in ((None,1000),('SAVE10',0),('SAVE10',1000)):
                q = self.quote(coupon_code=coupon,redeemed_points=points)
                fee = 30000 if subtotal < 2000000 else 0
                discount = subtotal//10 if coupon else 0
                self.assertEqual(D(q['shipping_vnd']),fee)
                self.assertEqual(D(q['total_vnd']),subtotal-discount-points*100+fee)
                self.assertEqual(q['earned_points'],(subtotal-discount-points*100)//10000)
                self.assertEqual(q['max_redeemable_points'],(subtotal-discount)//500)

    def test_shipping_quantity_selection_and_tiers(self):
        from app.models import LoyaltyAccount
        self.earn(5000); self.coupon_cart(price='1000000')
        row = self.cart_call()[1]['items'][0]
        self.assertEqual(D(self.quote()['shipping_vnd']),30000)
        self.assertEqual(self.cart_call('PATCH',f"/cart/items/{row['id']}",{'quantity':2})[0],200)
        self.assertEqual(D(self.quote()['shipping_vnd']),0)
        self.add(product_id=2)
        self.assertEqual(D(self.quote(cart_item_ids=[row['id']])['subtotal_vnd']),2000000)
        self.assertEqual(self.cart_call('PATCH',f"/cart/items/{row['id']}",{'quantity':1})[0],200)
        for qualifying in (499,500,1500):
            with Session(self.engine) as db, db.begin():
                db.get(LoyaltyAccount,1).total_points=qualifying
            self.assertEqual(D(self.quote(cart_item_ids=[row['id']])['shipping_vnd']),30000)

    def test_shipping_cod_sepay_addresses_and_stored_history(self):
        history_id = self.earn(5000)
        self.create_coupon(discount_type='percent',discount_value='10',max_discount_vnd=None,min_order_vnd='0')
        config = {'SEPAY_ENABLED':'true','SEPAY_BANK_CODE':'VietinBank','SEPAY_ACCOUNT_NUMBER':'1234567890',
            'SEPAY_ACCOUNT_NAME':'TEST ACCOUNT','SEPAY_WEBHOOK_API_KEY':'synthetic-only-key',
            'SEPAY_TRANSFER_PREFIX':'SEVQR','SEPAY_PAYMENT_TIMEOUT_MINUTES':'15'}
        with patch.dict(os.environ,config):
            for method,address in (('cod','Fixture address, Ha Noi'),('sepay','Fixture address, TP HCM')):
                self.coupon_cart(price='1000000')
                q = self.quote(coupon_code='SAVE10',redeemed_points=1000)
                status, order, _ = self.checkout(dict(self.shipping(),address=address,payment_method=method,coupon_code='SAVE10',redeemed_points=1000))
                self.assertEqual(status,201,order)
                for key in ('shipping_vnd','total_vnd','points_discount_vnd'):
                    self.assertEqual(D(order[key]),D(q[key]))
                if method=='sepay':
                    from app.models import PaymentTransaction
                    with Session(self.engine) as db:
                        payment=db.query(PaymentTransaction).filter_by(order_id=order['id'],provider='sepay').one()
                        self.assertEqual(payment.amount_vnd,D(order['total_vnd']))
                # Return coupon/points between the two memory-only cases.
                if method == 'cod':
                    self.assertEqual(self.status(order['id'],'cancelled')[0],200)
        with Session(self.engine) as db:
            self.assertEqual(db.get(self.Order,history_id).shipping_vnd,0)
        self.assertEqual(D(self.admin_call(path=f'/orders/{history_id}')[1]['shipping_vnd']),0)

    def test_shipping_forged_fees_rejected(self):
        self.coupon_cart(price='1000000')
        for field in ('shipping_vnd','shipping_fee','total_vnd','discount_vnd','points_discount_vnd'):
            self.assertEqual(self.checkout(dict(self.shipping(),**{field:0}))[0],422)
        self.assertEqual(self.order_count(),0)
