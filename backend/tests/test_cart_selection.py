"""Selective checkout regression with memory-only data and synthetic payments."""
from decimal import Decimal
import os
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_sepay_api as sepay_tests


class SelectionTests(sepay_tests.SepayTests):
    def two_items(self):
        self.add(2)
        self.add(product_id=2)
        return self.cart_call()[1]["items"]

    def selected_order(self, ids, **changes):
        return self.checkout({**self.shipping(), "cart_item_ids": ids, **changes})

    def test_selection_first_second_all_and_duplicate_submit(self):
        rows = self.two_items()
        first, second = [r["id"] for r in rows]
        status, order, _ = self.selected_order([second])
        self.assertEqual(status, 201)
        self.assertEqual([i["product_id"] for i in order["items"]], [2])
        self.assertEqual(self.stock(), 5)
        self.assertEqual(self.stock(2), 2)
        self.assertEqual(self.cart_call()[1]["items"], [rows[0]])
        self.assertEqual(self.selected_order([second])[0], 409)
        self.assertEqual(self.order_count(), 1)
        self.assertEqual(self.selected_order([first])[0], 201)
        self.assertEqual(self.cart_call()[1]["items"], [])
        rows = self.two_items()
        self.assertEqual(self.selected_order([r["id"] for r in rows])[0], 201)
        self.assertEqual(self.cart_call()[1]["items"], [])

    def test_selection_invalid_empty_duplicate_foreign_missing_and_prices(self):
        rows = self.two_items()
        foreign = self.add(other=True)[1]["items"][0]["id"]
        for ids in ([], [rows[0]["id"], rows[0]["id"]], [True], ["1"], [0], [-1]):
            self.assertEqual(self.selected_order(ids)[0], 422, ids)
        for ids in ([foreign], [rows[0]["id"], foreign], [99999]):
            self.assertEqual(self.selected_order(ids)[0], 409, ids)
        for field in ("total_vnd", "unit_price_vnd", "price", "user_id"):
            self.assertEqual(self.selected_order([rows[0]["id"]], **{field: 1})[0], 422)
        self.assertEqual(self.checkout({**self.shipping(), "cart_item_ids": [rows[0]["id"]]}, anonymous=True)[0], 401)
        self.assertEqual(self.order_count(), 0)
        self.assertEqual(self.cart_call()[1]["items"], rows)

    def test_selection_stock_and_commit_failure_preserve_whole_cart(self):
        rows = self.two_items()
        with Session(self.engine) as db, db.begin():
            db.get(self.Product, 1).stock = 1
        self.assertEqual(self.selected_order([rows[0]["id"]])[0], 409)
        self.assertEqual(len(self.cart_call()[1]["items"]), 2)
        with patch.object(Session, "commit", side_effect=SQLAlchemyError("test only")):
            self.assertEqual(self.selected_order([rows[1]["id"]])[0], 500)
        self.assertEqual(self.stock(2), 3)
        self.assertEqual(self.order_count(), 0)
        self.assertEqual(len(self.cart_call()[1]["items"]), 2)
        # An unavailable unselected row must not block a valid selected row.
        self.assertEqual(self.selected_order([rows[1]["id"]])[0], 201)
        self.assertEqual(self.cart_call()[1]["items"][0]["id"], rows[0]["id"])

    def test_selection_coupon_and_shipping_use_selected_database_prices(self):
        rows = self.two_items()
        coupon = dict(code="SELECT10", discount_type="percent", discount_value="10",
                      starts_at="2020-01-01T00:00:00Z", ends_at="2099-01-01T00:00:00Z")
        self.assertEqual(self.admin_call("POST", "/admin/coupons", coupon)[0], 201)
        ids = [rows[1]["id"]]
        with patch.dict(os.environ, {"SHIPPING_FLAT_VND": "30000", "SHIPPING_FREE_FROM_VND": "99999999999"}):
            status, quote, _ = self.cart_call("POST", "/checkout/coupon/validate",
                                             {"coupon_code": "SELECT10", "cart_item_ids": ids})
            self.assertEqual(status, 200)
            self.assertEqual(Decimal(quote["subtotal_vnd"]), Decimal(rows[1]["line_total_vnd"]))
            status, order, _ = self.selected_order(ids, coupon_code="SELECT10")
            self.assertEqual(status, 201)
            for field in ("subtotal_vnd", "discount_vnd", "total_vnd"):
                self.assertEqual(Decimal(order[field]), Decimal(quote[field]))
            self.assertEqual(Decimal(order["shipping_vnd"]), Decimal("30000"))
        self.assertEqual(self.cart_call()[1]["items"], [rows[0]])

    def test_selection_sepay_amount_cancel_expire_and_stock_once(self):
        rows = self.two_items()
        status, order, _ = self.selected_order([rows[0]["id"]], payment_method="sepay")
        self.assertEqual(status, 201)
        payment = self.cart_call(path=self.path(order))[1]
        self.assertEqual(Decimal(payment["transaction"]["amount_vnd"]), Decimal(order["total_vnd"]))
        self.assertEqual(parse_qs(urlsplit(payment["qr_url"]).query)["amount"],
                         [str(int(Decimal(order["total_vnd"])))])
        self.assertEqual(self.cart_call()[1]["items"], [rows[1]])
        self.assertEqual(self.cart_call("POST", self.path(order, "/cancel"))[0], 200)
        self.assertEqual(self.stock(), 3)  # Existing session cancellation retains reservation.
        self.assertEqual(self.status(order["id"], "cancelled")[0], 200)
        self.assertEqual(self.status(order["id"], "cancelled")[0], 200)
        self.assertEqual(self.stock(), 5)
        self.assertEqual(self.stock(2), 3)
        status, order, _ = self.selected_order([rows[1]["id"]], payment_method="sepay")
        self.assertEqual(status, 201)
        payment = self.cart_call(path=self.path(order))[1]
        self.expire(payment)
        self.assertEqual(self.cart_call(path=self.path(order))[1]["state"], "expired")
        self.assertEqual(self.stock(2), 2)
        self.assertEqual(self.status(order["id"], "cancelled")[0], 200)
        self.assertEqual(self.stock(2), 3)
