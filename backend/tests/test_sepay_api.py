"""Synthetic bank events on isolated databases; never calls SePay or moves money."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import os
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import sqlalchemy as sa
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_orders_api as orders_tests


class SepayTests(orders_tests.OrderTests):
    def setUp(self):
        super().setUp()
        config = patch.dict(os.environ, {
            "SEPAY_ENABLED": "true", "SEPAY_BANK_CODE": "VietinBank",
            "SEPAY_ACCOUNT_NUMBER": "1234567890", "SEPAY_ACCOUNT_NAME": "TEST ACCOUNT",
            "SEPAY_WEBHOOK_API_KEY": "synthetic-webhook-key-only", "SEPAY_TRANSFER_PREFIX": "SEVQR",
            "SEPAY_PAYMENT_TIMEOUT_MINUTES": "15"})
        config.start()
        self.addCleanup(config.stop)
        from app.models import PaymentTransaction, SepayWebhook
        self.Payment, self.Event = PaymentTransaction, SepayWebhook

    def online(self):
        self.add()
        status, order, _ = self.checkout({**self.shipping(), "payment_method": "sepay"})
        self.assertEqual(status, 201)
        status, payment, _ = self.cart_call(path=self.path(order))
        self.assertEqual(status, 200)
        return order, payment

    def path(self, order, suffix=""):
        return f"/orders/{order['id']}/payments/sepay" + suffix

    def event(self, payment, **changes):
        return {"id": 10001, "gateway": "VietinBank", "accountNumber": "1234567890",
                "transactionDate": "2026-11-29 12:00:00", "transferType": "in",
                "transferAmount": int(Decimal(payment["transaction"]["amount_vnd"])),
                "content": payment["transfer_content"], "referenceCode": "TEST-BANK-REF", **changes}

    def webhook(self, payload, key="Apikey synthetic-webhook-key-only"):
        async def wrapped(scope, receive, send):
            if key is not None:
                scope["headers"].append((b"authorization", key.encode()))
            await self.app(scope, receive, send)
        return asyncio.run(orders_tests.cart_tests.profile.request(wrapped, "POST", "/payments/sepay/webhook", payload))

    def row(self, payment):
        with Session(self.engine) as db:
            return dict(db.execute(sa.select(self.Payment.__table__).where(
                self.Payment.id == payment["transaction"]["id"])).mappings().one())

    def outcome(self, ident=10001):
        with Session(self.engine) as db:
            return db.get(self.Event, str(ident)).outcome

    def expire(self, payment):
        with Session(self.engine) as db, db.begin():
            db.get(self.Payment, payment["transaction"]["id"]).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    def test_sepay_checkout_qr_and_server_amount(self):
        order, payment = self.online()
        self.assertRegex(order["code"], r"^LM[0-9]{10}$")
        self.assertEqual(payment["order_code"], order["code"])
        self.assertNotEqual(payment["transaction"]["reference"], order["code"])
        query = parse_qs(urlsplit(payment["qr_url"]).query)
        self.assertEqual(urlsplit(payment["qr_url"]).netloc, "vietqr.app")
        self.assertEqual(query["amount"], [str(int(Decimal(order["total_vnd"])))])
        self.assertEqual(query["des"], [payment["transfer_content"]])
        self.assertTrue(payment["transfer_content"].startswith("SEVQR LM"))
        self.assertLessEqual(len(payment["transfer_content"]), 29)
        self.assertEqual(query["acc"], ["1234567890"])
        self.assertEqual(query["bank"], ["VietinBank"])
        self.assertEqual(self.stock(), 4)
        self.assertEqual(self.cart_call("POST", self.path(order, "/retry"))[1]["transaction"], payment["transaction"])
        self.assertNotIn("synthetic-webhook-key", str(payment))
        self.assertEqual(self.checkout({**self.shipping(), "payment_method": "sepay", "total_vnd": 1})[0], 422)

    def test_valid_event_duplicate_and_staff_fulfilment(self):
        order, payment = self.online()
        self.assertEqual(self.status(order["id"], "confirmed")[0], 409)
        for _ in range(2):
            self.assertEqual(self.webhook(self.event(payment))[:2], (200, {"success": True}))
        result = self.cart_call(path=self.path(order))[1]
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["payment_status"], "paid")
        self.assertIsNone(result["qr_url"])
        self.assertEqual(self.status(order["id"], "confirmed")[0], 200)
        self.assertEqual(self.stock(), 4)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(self.Event)), 1)
            self.assertEqual(db.get(self.Order, order["id"]).status, "confirmed")

    def test_authorization_and_invalid_payload(self):
        _, payment = self.online()
        for key in (None, "Apikey wrong", "Bearer synthetic-webhook-key-only"):
            self.assertEqual(self.webhook(self.event(payment), key)[0], 401)
        for changes in ({"id": True}, {"id": 0}, {"transferAmount": -1}, {"transferType": "unknown"}):
            self.assertEqual(self.webhook(self.event(payment, **changes))[0], 422)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(self.Event)), 0)

    def test_underpayment_and_overpayment_require_review(self):
        for amount in (1, 99999999):
            order, payment = self.online()
            self.webhook(self.event(payment, id=amount, transferAmount=amount))
            self.assertEqual(self.outcome(amount), "amount_mismatch")
            self.assertEqual(self.cart_call(path=self.path(order))[1]["state"], "review")
            self.assertEqual(self.cart_call("POST", self.path(order, "/retry"))[0], 409)
            self.assertEqual(self.cart_call(path=f"/orders/{order['id']}")[1]["payment_status"], "unpaid")

    def test_wrong_bank_and_outgoing_never_pay(self):
        for ident, changes, outcome in ((1, {"accountNumber": "9999999"}, "wrong_account"),
                (2, {"gateway": "OtherBank"}, "wrong_account"), (3, {"transferType": "out"}, "outgoing")):
            order, payment = self.online()
            self.webhook(self.event(payment, id=ident, **changes))
            self.assertEqual(self.outcome(ident), outcome)
            self.assertEqual(self.row(payment)["status"], "pending")

    def test_unknown_missing_and_ambiguous_reference_retained(self):
        _, payment = self.online()
        for ident, content, outcome in ((1, "SEVQR LM7FFFFFFFX123456789ABC", "unknown_order"),
                (2, "wrong content", "unmatched_reference"),
                (3, payment["transfer_content"] + " LM7FFFFFFFX123456789ABC", "unmatched_reference")):
            self.webhook(self.event(payment, id=ident, content=content))
            self.assertEqual(self.outcome(ident), outcome)
        self.assertFalse(self.row(payment)["review_required"])

    def test_expired_cancelled_and_rotated_reference(self):
        order, payment = self.online()
        self.expire(payment)
        self.assertEqual(self.cart_call(path=self.path(order))[1]["state"], "expired")
        status, retry, _ = self.cart_call("POST", self.path(order, "/retry"))
        self.assertEqual(status, 200)
        self.assertNotEqual(retry["transfer_content"], payment["transfer_content"])
        self.webhook(self.event(payment))
        self.assertEqual(self.outcome(), "stale_reference")
        self.assertEqual(self.row(payment)["status"], "pending")
        order2, payment2 = self.online()
        self.expire(payment2)
        self.webhook(self.event(payment2, id=2))
        self.assertEqual(self.outcome(2), "expired")
        order3, payment3 = self.online()
        self.assertEqual(self.cart_call("POST", self.path(order3, "/cancel"))[1]["state"], "cancelled")
        self.assertEqual(self.status(order3["id"], "cancelled")[0], 200)
        before = self.stock()
        self.webhook(self.event(payment3, id=3))
        self.assertEqual(self.outcome(3), "ineligible_order")
        self.assertEqual(self.stock(), before)
        self.assertEqual(self.row(payment3)["status"], "failed")

    def test_session_cancellation_and_retry(self):
        order, payment = self.online()
        self.assertEqual(self.cart_call("POST", self.path(order, "/cancel"))[0], 200)
        self.assertEqual(self.row(payment)["status"], "failed")
        self.assertEqual(self.stock(), 4)
        retry = self.cart_call("POST", self.path(order, "/retry"))[1]
        self.assertNotEqual(payment["transfer_content"], retry["transfer_content"])
        self.webhook(self.event(retry))
        self.assertEqual(self.row(payment)["status"], "succeeded")

    def test_expired_staff_cancellation_restores_stock_once_and_late_event_is_reviewed(self):
        order, payment = self.online()
        self.expire(payment)
        for _ in range(2):
            self.assertEqual(self.status(order["id"], "cancelled")[0], 200)
            self.assertEqual(self.stock(), 5)
        self.webhook(self.event(payment))
        self.assertEqual(self.row(payment)["status"], "failed")
        self.assertTrue(self.row(payment)["review_required"])
        self.assertEqual(self.stock(), 5)

    def test_second_transfer_does_not_remove_confirmed_revenue(self):
        order, payment = self.online()
        self.webhook(self.event(payment))
        before = self.row(payment)
        self.webhook(self.event(payment, id=2))
        self.assertEqual(self.outcome(2), "ineligible_order")
        self.assertEqual(self.row(payment), before)
        from app.services.dashboard import payment_summary_query, classify
        with Session(self.engine) as db:
            row = db.execute(payment_summary_query().where(self.Order.id == order["id"])).mappings().one()
            self.assertEqual(classify(row), (True, []))

    def test_ownership_all_actions_and_staff(self):
        order, _ = self.online()
        for method, suffix in (("GET", ""), ("POST", "/retry"), ("POST", "/cancel")):
            path = self.path(order, suffix)
            self.assertEqual(self.cart_call(method, path, other=True)[0], 404)
            self.assertEqual(self.cart_call(method, path, anonymous=True)[0], 401)
            self.assertEqual(self.admin_call(method, path, staff=True)[0], 403)
        self.assertEqual(self.cart_call(path="/orders/999/payments/sepay")[0], 404)

    def test_missing_configuration_and_commit_failure_are_atomic(self):
        self.add()
        with patch.dict(os.environ, {"SEPAY_WEBHOOK_API_KEY": ""}):
            self.assertEqual(self.checkout({**self.shipping(), "payment_method": "sepay"})[0], 503)
        self.assertEqual(self.stock(), 5)
        self.assertEqual(self.order_count(), 0)
        order = self.checkout({**self.shipping(), "payment_method": "sepay"})[1]
        payment = self.cart_call(path=self.path(order))[1]
        with patch.object(Session, "commit", side_effect=sa.exc.SQLAlchemyError("private error")):
            self.assertEqual(self.webhook(self.event(payment))[0], 500)
        self.assertEqual(self.row(payment)["status"], "pending")
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(self.Event)), 0)
        self.assertEqual(self.webhook(self.event(payment))[0], 200)

    def test_additive_migration_offline(self):
        from alembic import command
        from alembic.config import Config
        output = io.StringIO()
        command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"),
            output_buffer=output), "20261122_0010:20261129_0011", sql=True)
        sql = output.getvalue()
        self.assertIn("CREATE TABLE sepay_webhooks", sql)
        self.assertIn("ADD COLUMN sepay_details", sql)
        for destructive in ("DROP TABLE", "DELETE FROM", "TRUNCATE"):
            self.assertNotIn(destructive, sql)
