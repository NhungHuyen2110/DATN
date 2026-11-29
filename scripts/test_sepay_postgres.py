"""SePay migration and concurrency tests on a NEW disposable PostgreSQL database.

Requires the dedicated synthetic container documented in docs/32-sepay-vietqr.md.
Refuses any other address or any nonempty initial database. No existing DB is changed.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from threading import Barrier
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.update(POSTGRES_DB="lumiere_test_sepay", POSTGRES_USER="sepay_test",
    POSTGRES_PASSWORD="synthetic-test-only", POSTGRES_HOST="127.0.0.1", POSTGRES_PORT="15449",
    LUMIERE_LOAD_DOTENV="false", PRODUCT_INDEX_SYNC_ENABLED="false")
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests")]


def main():
    import sqlalchemy as sa
    from sqlalchemy.orm import Session
    from alembic import command
    from alembic.config import Config
    from app.core.database import engine
    # The URL is entirely synthetic and fixed above; assert it before any schema work.
    assert engine.url.host == "127.0.0.1" and engine.url.port == 15449
    assert engine.url.database == "lumiere_test_sepay"
    assert not sa.inspect(engine).get_table_names(), "Disposable test database must start empty"
    cfg = Config(str(ROOT / "backend/alembic.ini"))
    command.upgrade(cfg, "20261122_0010")

    from test_sepay_api import SepayTests
    SepayTests.setUpClass()
    fixture = SepayTests()
    fixture.setUp()
    # Preserve actual synthetic COD and VNPAY histories across the new migration.
    fixture.add()
    cod = fixture.checkout()[1]
    for status in ("confirmed", "packing", "shipping", "delivered"):
        assert fixture.status(cod["id"], status)[0] == 200
    assert fixture.admin_call("POST", f"/admin/orders/{cod['id']}/cod/confirm",
        {"collection_reference": "SYNTHETIC-COD-RECEIPT"})[0] == 200
    fixture.add()
    from app.services.payment_providers import VNPaySandbox
    provider = VNPaySandbox("TESTONLY", "synthetic-key-not-merchant", "https://example.com/payments/vnpay/return")
    with patch("app.services.payment_providers.get_provider", return_value=provider):
        vnpay = fixture.checkout({**fixture.shipping(), "payment_method": "vnpay"})[1]
    with patch("app.services.payments.get_provider", return_value=provider):
        assert fixture.cart_call("POST", f"/orders/{vnpay['id']}/payments/vnpay")[0] == 200
    with Session(fixture.engine) as db, db.begin():
        db.get(fixture.Order, cod["id"]).code = "LM" + "A" * 32
        db.get(fixture.Order, vnpay["id"]).code = "LM" + "B" * 32
    tables = fixture.base.metadata.sorted_tables
    with Session(fixture.engine) as source, engine.begin() as target:
        for table in tables:
            if table.name in {"sepay_webhooks", "order_code_counters"}:
                continue
            rows = [dict(row) for row in source.execute(sa.select(table)).mappings()]
            if table.name == "payment_transactions":
                for row in rows:
                    row.pop("sepay_details", None)
            if rows:
                target.execute(table.insert(), rows)
    # Snapshot pre-upgrade SQL rows, independent of application ORM fields.
    with engine.connect() as db:
        before = db.execute(sa.text("SELECT id, code, payment_method, payment_status, total_vnd FROM orders ORDER BY id")).all()
        payments_before = db.execute(sa.text("SELECT * FROM payment_transactions ORDER BY id")).mappings().all()
    command.upgrade(cfg, "head")
    with engine.connect() as db:
        after = db.execute(sa.text("SELECT id, code, payment_method, payment_status, total_vnd FROM orders ORDER BY id")).all()
        payments_after = db.execute(sa.text("SELECT * FROM payment_transactions ORDER BY id")).mappings().all()
    assert before == after and len(after) == 2
    assert len(payments_after) == 2
    assert [dict(row) for row in payments_before] == [
        {key: value for key, value in row.items() if key != "sepay_details"} for row in payments_after]
    # Advance fixture sequences after explicit-ID copy.
    with engine.begin() as db:
        for table in tables:
            if "id" in table.c and isinstance(table.c.id.type, sa.Integer):
                db.execute(sa.text("SELECT setval(pg_get_serial_sequence(:table, 'id'), COALESCE((SELECT MAX(id) FROM "
                    + table.name + "), 0) + 1, false)"), {"table": table.name})
    fixture.engine = engine
    def override_db():
        with Session(engine) as db:
            yield db
    fixture.app.dependency_overrides[fixture.get_db] = override_db
    from app.services.order_codes import next_order_code
    code_barrier = Barrier(8)
    def allocate(_):
        with Session(engine) as db, db.begin():
            code_barrier.wait(timeout=15)
            return next_order_code(db)
    with ThreadPoolExecutor(max_workers=8) as executor:
        codes = list(executor.map(allocate, range(16)))
    assert len(set(codes)) == 16
    assert sorted(int(code[8:]) for code in codes) == list(range(1, 17))
    assert all(len(code) == 12 and code.startswith("LM") and code[2:].isdigit() for code in codes)
    from app.services.sepay import configuration, webhook, session
    from app.schemas.payment import SepayWebhookRequest
    config = configuration()
    order, payment = fixture.online()
    payload = SepayWebhookRequest(**fixture.event(payment))
    barrier = Barrier(8)
    def delivery(_):
        with Session(engine) as db:
            barrier.wait(timeout=15)
            return webhook(db, payload, config)
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(delivery, range(8)))
    assert all(result == {"success": True} for result in results)
    assert fixture.row(payment)["status"] == "succeeded"
    assert fixture.stock() == 2
    with Session(engine) as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(fixture.Event)) == 1
    # Two different incoming transactions racing for a single order must only pay once.
    order2, payment2 = fixture.online()
    barrier = Barrier(2)
    def distinct(ident):
        with Session(engine) as db:
            barrier.wait(timeout=15)
            return webhook(db, SepayWebhookRequest(**fixture.event(payment2, id=ident)), config)
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(distinct, [20001, 20002]))
    assert fixture.row(payment2)["status"] == "succeeded"
    assert not fixture.row(payment2)["review_required"]
    assert {fixture.outcome(20001), fixture.outcome(20002)} == {"paid", "ineligible_order"}
    # Customer cancellation and a valid webhook use the same order row lock.
    order3, payment3 = fixture.online()
    barrier = Barrier(2)
    def cancel_race(action):
        with Session(engine) as db:
            barrier.wait(timeout=15)
            if action == "webhook":
                return webhook(db, SepayWebhookRequest(**fixture.event(payment3, id=30001)), config)
            try:
                return session(db, 1, order3["id"], "cancel")
            except Exception as error:
                assert getattr(error, "status_code", None) == 409
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(cancel_race, ["webhook", "cancel"]))
    row = fixture.row(payment3)
    with Session(engine) as db:
        order_row = db.get(fixture.Order, order3["id"])
        assert (row["status"], order_row.payment_status) in {("failed", "unpaid"), ("succeeded", "paid")}
    assert fixture.stock() == 0
    print(json.dumps({"passed": True, "checks": ["online migrations 0011/0012", "legacy order codes and COD/VNPAY history preserved", "16 concurrent daily code allocations", "8 simultaneous duplicates", "2 distinct transfers", "cancel/webhook race", "inventory unchanged by webhooks"], "existing_database_accessed": False}))
    fixture.doCleanups()
    SepayTests.tearDownClass()
    engine.dispose()


if __name__ == "__main__":
    main()
