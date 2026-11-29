"""Daily display codes, transaction rollback and legacy compatibility."""
from datetime import datetime, timezone
import io
from pathlib import Path
import sys
from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_orders_api import OrderTests


class OrderCodeTests(OrderTests):
    def clock(self, value="2026-11-29T04:00:00+00:00"):
        mocked = patch("app.services.order_codes.datetime")
        clock = mocked.start()
        clock.now.return_value = datetime.fromisoformat(value)
        self.addCleanup(mocked.stop)
        return clock

    def test_format_sequence_and_legacy_identities(self):
        self.clock()
        self.add()
        legacy = self.checkout()[1]
        old_code = "LM" + "A" * 32
        with Session(self.engine) as db, db.begin():
            db.get(self.Order, legacy["id"]).code = old_code
        self.add()
        new = self.checkout()[1]
        self.assertEqual(new["code"], "LM2611290002")
        detail = self.cart_call(path=f"/orders/{legacy['id']}")[1]
        self.assertEqual(detail["code"], old_code)
        self.assertEqual(detail["id"], legacy["id"])
        self.assertEqual(detail["items"], legacy["items"])
        self.assertEqual(new["user_id"], legacy["user_id"])

    def test_vietnam_midnight_resets_counter(self):
        clock = self.clock("2026-11-28T16:59:59+00:00")
        self.add()
        self.assertEqual(self.checkout()[1]["code"], "LM2611280001")
        clock.now.return_value = datetime(2026, 11, 28, 17, tzinfo=timezone.utc)
        self.add()
        self.assertEqual(self.checkout()[1]["code"], "LM2611290001")

    def test_failed_checkout_rolls_back_counter_and_keeps_cart(self):
        self.clock()
        self.add()
        with patch.object(Session, "commit", side_effect=sa.exc.SQLAlchemyError("synthetic failure")):
            self.assertEqual(self.checkout()[0], 500)
        from app.models import OrderCodeCounter
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(OrderCodeCounter)), 0)
        self.assertEqual(self.checkout()[1]["code"], "LM2611290001")

    def test_capacity_fails_without_changing_stock_or_cart(self):
        self.clock()
        from app.models import OrderCodeCounter
        with Session(self.engine) as db, db.begin():
            db.add(OrderCodeCounter(day=datetime(2026, 11, 29).date(), last_value=9998))
        self.add()
        self.assertEqual(self.checkout()[1]["code"], "LM2611299999")
        self.add()
        self.assertEqual(self.checkout()[0], 409)
        self.assertEqual(self.order_count(), 1)
        self.assertEqual(self.stock(), 4)
        self.assertEqual(self.cart_call()[1]["total_quantity"], 1)

    def test_existing_short_codes_are_respected_without_rewriting(self):
        self.clock()
        self.add()
        old = self.checkout()[1]
        from app.models import OrderCodeCounter
        with Session(self.engine) as db, db.begin():
            db.get(self.Order, old["id"]).code = "LM2611290042"
            db.execute(sa.delete(OrderCodeCounter))
        self.add()
        self.assertEqual(self.checkout()[1]["code"], "LM2611290043")
        self.assertEqual(self.cart_call(path=f"/orders/{old['id']}")[1]["code"], "LM2611290042")

    def test_order_code_migration_is_additive(self):
        from alembic import command
        from alembic.config import Config
        output = io.StringIO()
        command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"),
            output_buffer=output), "20261129_0011:20261129_0012", sql=True)
        sql = output.getvalue()
        self.assertIn("CREATE TABLE order_code_counters", sql)
        for forbidden in ("UPDATE orders", "ALTER TABLE orders", "DROP TABLE", "DELETE FROM"):
            self.assertNotIn(forbidden, sql)
