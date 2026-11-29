"""Focused description tests: memory database only, never live PostgreSQL."""
import copy
import importlib.util
from pathlib import Path
import tempfile
from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy.orm import Session
from alembic.migration import MigrationContext
from alembic.operations import Operations

from test_admin_products import AdminProductTests

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('description_script', ROOT / 'scripts/enrich_product_descriptions.py')
enrich = importlib.util.module_from_spec(spec)
spec.loader.exec_module(enrich)


class ProductDescriptionTests(AdminProductTests):
    def test_description_admin_save_public_read_clear_and_preserve_fields(self):
        before = self.product_snapshot()
        prose = 'Nội dung thực tế.\n<script>alert("xss")</script>'
        status, body, _ = self.product_call('PATCH', body={'description': '  ' + prose + '  '})
        self.assertEqual(status, 200, body)
        self.assertEqual(body['description'], prose)
        public = self.cart_call(path='/products/1', anonymous=True)
        self.assertEqual(public[1]['description'], prose)
        self.assertEqual(self.product_call(ident=None)[1]['items'][0]['description'], prose)
        after = self.product_snapshot()
        self.assertEqual({k: v for k, v in before.items() if k != 'description'},
                         {k: v for k, v in after.items() if k != 'description'})
        self.assertEqual(self.product_call('PATCH', body={'name': 'New name'})[1]['description'], prose)
        self.assertEqual(self.product_call('PATCH', body={'description': '   '})[1]['description'], '')

    def test_description_permissions_and_validation(self):
        before = self.product_snapshot()
        for cookie, status in ((None, 401), ('test-token', 403), ('staff-token', 403)):
            self.assertEqual(self.product_call('PATCH', body={'description': 'Changed'}, cookie=cookie)[0], status)
        for value in (None, 123, True, [], {}, 'a' * 5001, 'a\x00b', 'a\x01b'):
            self.assertEqual(self.product_call('PATCH', body={'description': value})[0], 422)
        self.assertEqual(self.product_snapshot(), before)
        self.assertEqual(self.product_call('PATCH', body={'description': 'a' * 5000})[0], 200)

    def test_description_generation_scope_length_facts_and_rerun(self):
        # Always verify all 500 committed business identities from the reviewed plan.
        plan = enrich.load_json(ROOT / 'docs/product-description-plan-20261129.json')
        rows = [{**{key: item[key] for key in enrich.FACTS}, 'description': item['before']}
                for item in plan['changes']]
        self.assertEqual(len(rows), 500)
        self.assertEqual(enrich.make_plan(rows)['needs_update'], 500)
        for row in rows:
            text = enrich.generate(row)
            self.assertTrue(40 <= len(text.split()) <= 80)
            for key in ('name', 'brand', 'material', 'gemstone', 'collection'):
                self.assertIn(row[key], text)
            row['description'] = text
        self.assertEqual(enrich.make_plan(rows)['needs_update'], 0)
        for value in (None, '', '   ', 'Đang cập nhật.', 'PLACEHOLDER', 'Chưa có mô tả'):
            self.assertTrue(enrich.needs_description(value))
        for value in ('Nhẫn của mẹ.', 'Mô tả do Admin biên soạn.', 'Đang cập nhật nhưng đây là ghi chú riêng.'):
            self.assertFalse(enrich.needs_description(value))
        for name, sku in (('QA Ring', 'SP000001'), ('Ring', 'QAPV-abc'), ('Kiểm thử nhẫn', 'SP000001')):
            row = {**rows[0], 'name': name, 'sku': sku, 'description': None}
            self.assertEqual(enrich.make_plan([row])['needs_update'], 0)
        self.assertEqual(enrich.exclusion({'id': 501, 'sku': '111111111111'}, set()), 'confirmed_test_product')
        self.assertEqual(enrich.make_plan([{**rows[0], 'id': 9999}])['needs_update'], 0)

    def description_plan(self):
        rows = enrich.read_database(self.engine)
        # Synthetic memory fixtures explicitly supplied as the verified scope.
        identities = {(row['id'], row['sku']) for row in rows}
        return enrich.make_plan(rows, identities), identities

    def test_description_apply_idempotence_rollback_and_index_outbox(self):
        from app.models.product_index_job import ProductIndexJob
        from app.services.product_index_worker import current_product
        plan, identities = self.description_plan()
        before = self.product_snapshot()
        with Session(self.engine) as db:
            projection_before = current_product(db, 1)
        with patch.object(enrich, 'business_identities', return_value=identities), patch.dict(
                'os.environ', {'PRODUCT_INDEX_SYNC_ENABLED': 'true'}), tempfile.TemporaryDirectory() as folder:
            journal = Path(folder) / 'undo.json'
            enrich.apply_plan(self.engine, plan, journal)
            self.assertEqual(enrich.load_json(journal), plan)
            self.assertEqual(self.product_snapshot()['description'], plan['changes'][0]['after'])
            with Session(self.engine) as db:
                self.assertEqual(db.get(ProductIndexJob, 1).generation, 1)
                self.assertEqual(current_product(db, 1), projection_before)
            enrich.apply_plan(self.engine, plan)
            with Session(self.engine) as db:
                self.assertEqual(db.get(ProductIndexJob, 1).generation, 1)
            enrich.apply_plan(self.engine, plan, rollback=True)
            enrich.apply_plan(self.engine, plan, rollback=True)
            self.assertEqual(self.product_snapshot(), before)
            with Session(self.engine) as db:
                self.assertEqual(db.get(ProductIndexJob, 1).generation, 2)

    def test_description_apply_refuses_stale_human_edits_and_tampered_plan(self):
        plan, identities = self.description_plan()
        before = self.product_snapshot()
        with patch.object(enrich, 'business_identities', return_value=identities):
            bad = copy.deepcopy(plan)
            bad['changes'][-1]['after'] = 'Tampered'
            with self.assertRaises(ValueError):
                enrich.apply_plan(self.engine, bad)
            self.assertEqual(self.product_snapshot(), before)
            self.product_call('PATCH', ident=2, body={'description': 'Human text'})
            with self.assertRaises(ValueError):
                enrich.apply_plan(self.engine, plan)
            self.assertEqual(self.product_snapshot(), before)  # Earlier changes rolled back too.
            self.product_call('PATCH', ident=2, body={'description': ''})
            plan, identities = self.description_plan()
            enrich.apply_plan(self.engine, plan)
            self.product_call('PATCH', body={'description': 'New human text'})
            with self.assertRaises(ValueError):
                enrich.apply_plan(self.engine, plan, rollback=True)
            self.assertEqual(self.product_snapshot()['description'], 'New human text')

    def test_description_migration_additive_reuses_compatible_column(self):
        migration_spec = importlib.util.spec_from_file_location('description_migration', ROOT /
            'backend/alembic/versions/20261129_0014_product_description.py')
        migration = importlib.util.module_from_spec(migration_spec)
        migration_spec.loader.exec_module(migration)
        engine = sa.create_engine('sqlite:///:memory:')
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql('CREATE TABLE products (id INTEGER PRIMARY KEY, sku TEXT)')
                connection.exec_driver_sql("INSERT INTO products VALUES (1, 'ORIGINAL')")
                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade()
                    connection.exec_driver_sql("UPDATE products SET description='Existing prose'")
                    migration.upgrade()
                    self.assertEqual(connection.exec_driver_sql('SELECT * FROM products').one(),
                                     (1, 'ORIGINAL', 'Existing prose'))
                    with self.assertRaises(RuntimeError):
                        migration.downgrade()
        finally:
            engine.dispose()
