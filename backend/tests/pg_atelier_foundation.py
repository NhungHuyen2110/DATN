"""Opt-in PostgreSQL 17 integrity tests; never use application DB credentials.

Requires ATELIER_TEST_DATABASE_URL, ATELIER_TEST_EXPECTED_DATABASE and
ATELIER_PROTECTED_DATABASE. Only a named *_test DB, a separate test role and a
fresh random schema are accepted. Every write runs inside one verified outer
transaction, rolled back even on failure. No provider/app startup imports.
Run explicitly with the existing backend Python environment; no full discovery.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
NOW = datetime.now(timezone.utc)
H = 'a' * 64
NEW_TABLES = {'atelier_designs', 'atelier_generation_runs', 'atelier_ai_usage'}


def snapshot(conn, tables):
    inspector = sa.inspect(conn)
    return {
        name: {
            'columns': [dict(c, type=str(c['type'])) for c in inspector.get_columns(name)],
            'pk': inspector.get_pk_constraint(name),
            'fk': inspector.get_foreign_keys(name),
            'uq': inspector.get_unique_constraints(name),
            'ck': inspector.get_check_constraints(name),
            'ix': inspector.get_indexes(name),
        } for name in sorted(tables)
    }


def check_expression_and_index_parity(conn, metadata):
    """PostgreSQL normalizes CHECK expressions/predicates on both sides.

    Alembic autogenerate alone does not compare CHECK bodies or partial-index
    predicates. Temporary shadow tables contain only the three models' columns,
    CHECKs and independent indexes; no existing table is altered.
    """
    for name in sorted(NEW_TABLES):
        source = metadata.tables[name]
        shadow = sa.Table('parity_' + name, sa.MetaData(),
                          *[sa.Column(c.name, c.type) for c in source.columns],
                          *[sa.CheckConstraint(str(c.sqltext), name=c.name) for c in source.constraints if isinstance(c, sa.CheckConstraint)])
        for index in source.indexes:
            expressions = [shadow.c[e.name] if isinstance(e, sa.Column) else sa.text(str(e)) for e in index.expressions]
            sa.Index('parity_' + index.name, *expressions, unique=index.unique,
                     postgresql_where=index.dialect_options['postgresql'].get('where'))
        shadow.create(conn)
        inspector = sa.inspect(conn)
        actual_checks = {c['name']: c['sqltext'] for c in inspector.get_check_constraints(name)}
        model_checks = {c['name']: c['sqltext'] for c in inspector.get_check_constraints(shadow.name)}
        assert actual_checks == model_checks, (name, actual_checks, model_checks)
        actual_indexes = {i['name']: i for i in inspector.get_indexes(name) if not i.get('duplicates_constraint')}
        model_indexes = {i['name'].removeprefix('parity_'): dict(i, name=i['name'].removeprefix('parity_'))
                         for i in inspector.get_indexes(shadow.name)}
        assert actual_indexes == model_indexes, (name, actual_indexes, model_indexes)
        shadow.drop(conn)


class FoundationTests(unittest.TestCase):
    conn = None

    def setUp(self):
        self.savepoint = self.conn.begin_nested()
        self.addCleanup(self.savepoint.rollback)
        self.designs = self.models.AtelierDesign.__table__
        self.runs = self.models.AtelierGenerationRun.__table__
        self.usage = self.models.AtelierAIUsage.__table__

    def reject(self, statement, state='23514'):
        with self.conn.begin_nested() as nested:
            with self.assertRaises(sa.exc.DBAPIError) as error:
                self.conn.execute(statement)
            self.assertEqual(error.exception.orig.sqlstate, state)
            nested.rollback()

    def design(self, user_id=1, **changes):
        values = dict(id=uuid4(), user_id=user_id, intent_revision=1,
                      requirements_snapshot={'category': 1}, requirements_sha256=H,
                      category_id=1, stone_free=True)
        values.update(changes)
        self.conn.execute(self.designs.insert().values(**values))
        return values['id']

    def validate(self, design):
        self.conn.execute(self.designs.update().where(self.designs.c.id == design).values(
            validated_proposal={'evidence': ['server-validated']}, proposal_schema_version='1',
            proposal_sha256=H, validation_version='test-v1', validated_at=NOW, status='ready'))

    def run_values(self, design, user_id=1, **changes):
        values = dict(id=uuid4(), design_id=design, user_id=user_id, kind='content',
                      operation='content_generate', version=1, idempotency_key=uuid4().hex,
                      request_sha256=H, status='succeeded', processing_stage='completed', finished_at=NOW)
        values.update(changes)
        return values

    def create_run(self, design, user_id=1, **changes):
        values = self.run_values(design, user_id, **changes)
        self.conn.execute(self.runs.insert().values(**values))
        return values['id']

    def image_values(self, design, parent, **changes):
        values = self.run_values(design, kind='image', operation='image_generate',
                                 parent_run_id=parent, version=2,
                                 validated_prompt='Validated server prompt', prompt_sha256=H,
                                 proposal_sha256=H, generation_parameters={'count': 1, 'seed': 7},
                                 image_path='private/atelier/' + uuid4().hex + '.png',
                                 image_mime='image/png', image_bytes=512, width=64, height=64,
                                 image_sha256=H, image_phash='abcd1234', phash_version='test-v1')
        values.update(changes)
        return values

    def image(self, design, parent, **changes):
        values = self.image_values(design, parent, **changes)
        self.conn.execute(self.runs.insert().values(**values))
        return values['id']

    def ready_image(self):
        design = self.design()
        self.validate(design)
        root = self.create_run(design)
        return design, root, self.image(design, root)

    def usage_values(self, design, run, **changes):
        values = dict(id=uuid4(), run_id=run, design_id=design, user_id=1,
                      provider='groq', model='test-only-model',
                      usage_basis={k: 'unknown' for k in ('input_tokens', 'output_tokens', 'total_tokens', 'reasoning_tokens', 'neurons')},
                      reservation_units={'calls': 1, 'tokens': 100}, reservation_basis='synthetic-upper-bound-v1',
                      quota_window_start=NOW - timedelta(hours=1), quota_window_end=NOW + timedelta(hours=23),
                      policy_version='test-only-no-production-quota', reserved_at=NOW,
                      reservation_expires_at=NOW + timedelta(minutes=5))
        values.update(changes)
        return values

    def test_cross_owner_design_and_usage(self):
        design = self.design()
        self.reject(self.runs.insert().values(**self.run_values(design, user_id=2)), '23503')
        run = self.create_run(design)
        self.reject(self.usage.insert().values(**self.usage_values(design, run, user_id=2)), '23503')
        other = self.design()
        self.reject(self.usage.insert().values(**self.usage_values(other, run)), '23503')

    def test_selection_integrity(self):
        design, root, image = self.ready_image()
        update = self.designs.update().where(self.designs.c.id == design)
        self.reject(update.values(selected_generation_id=root))
        foreign = self.design(user_id=2)
        self.reject(self.designs.update().where(self.designs.c.id == foreign).values(selected_generation_id=image))
        other = self.design()
        self.reject(self.designs.update().where(self.designs.c.id == other).values(selected_generation_id=image))
        self.conn.execute(update.values(selected_generation_id=image))
        pending = self.image_values(design, image, operation='image_regenerate', version=3,
                                    status='queued', processing_stage='queued', finished_at=None,
                                    **{k: None for k in ('image_path','image_mime','image_bytes','width','height','image_sha256','image_phash','phash_version')})
        self.conn.execute(self.runs.insert().values(**pending))
        self.reject(update.values(selected_generation_id=pending['id']))
        self.reject(self.runs.update().where(self.runs.c.id == image).values(status='failed'))

    def test_parent_and_comparison_integrity(self):
        design, root, image = self.ready_image()
        foreign = self.design(user_id=2)
        other = self.design()
        self.validate(other)
        self.reject(self.runs.insert().values(**self.image_values(foreign, root, user_id=2)))
        self.reject(self.runs.insert().values(**self.image_values(other, root)))
        self.reject(self.runs.insert().values(**self.image_values(design, image, version=3)))
        self.reject(self.runs.insert().values(**self.image_values(design, root, version=3, operation='image_regenerate')))
        self.reject(self.runs.insert().values(**self.image_values(design, image, version=2, operation='image_regenerate')))
        self.reject(self.runs.insert().values(**self.image_values(design, image, version=3, operation='image_regenerate', compared_run_id=root, similarity_result={})))
        foreign_root = self.create_run(other)
        foreign_image = self.image(other, foreign_root)
        self.reject(self.runs.insert().values(**self.image_values(design, image, version=3, operation='image_regenerate', compared_run_id=foreign_image, similarity_result={})))
        child = self.image(design, image, version=3, operation='image_regenerate', compared_run_id=image, similarity_result={'algorithm': 'test'})
        self.reject(self.runs.update().where(self.runs.c.id == child).values(parent_run_id=root))

    def test_active_run_uniqueness(self):
        for status in ('queued','reserved','running','unknown'):
            with self.subTest(status=status), self.conn.begin_nested() as nested:
                design = self.design()
                self.create_run(design, status=status, finished_at=None)
                other = self.design()
                self.reject(self.runs.insert().values(**self.run_values(other, status='queued', finished_at=None)), '23505')
                self.create_run(self.design(user_id=2), user_id=2, status='queued', finished_at=None)
                nested.rollback()

    def test_idempotency_version_and_usage_uniqueness(self):
        design = self.design()
        run = self.create_run(design, idempotency_key='same-key')
        self.reject(self.runs.insert().values(**self.run_values(self.design(), idempotency_key='same-key')), '23505')
        self.create_run(self.design(user_id=2), user_id=2, idempotency_key='same-key')
        self.reject(self.runs.insert().values(**self.run_values(design)), '23505')
        self.conn.execute(self.usage.insert().values(**self.usage_values(design, run)))
        self.reject(self.usage.insert().values(**self.usage_values(design, run)), '23505')

    def test_immutable_requirements_proposal_and_submission(self):
        design, root, image = self.ready_image()
        update = self.designs.update().where(self.designs.c.id == design)
        for changes in ({'requirements_snapshot': {}}, {'requirements_sha256': 'b'*64}, {'intent_revision': 2},
                        {'user_id': 2}, {'category_id': 2}, {'validated_proposal': {}}, {'proposal_sha256': 'b'*64}):
            with self.subTest(changes=changes):
                self.reject(update.values(**changes))
        self.conn.execute(update.values(selected_generation_id=image, estimated_price_vnd=123,
                                        pricing_snapshot={'formula': 'test'}, status='submitted',
                                        submission_snapshot={'selected': str(image), 'proposal': H, 'quote': '123'}, submitted_at=NOW))
        for changes in ({'selected_generation_id': None}, {'confirmed_price_vnd': 124}, {'submission_snapshot': {}},
                        {'confirmed_pricing_snapshot': {}}, {'submitted_at': None}):
            with self.subTest(changes=changes):
                self.reject(update.values(**changes))
        self.conn.execute(update.values(status='rejected', reviewed_by=2, reviewed_role='admin', reviewed_at=NOW, review_note='test'))
        self.reject(update.values(confirmed_price_vnd=125))
        self.reject(update.values(review_note='changed'))
        self.reject(update.values(submission_history=[{}]))
        self.reject(update.values(submission_revision=2))
        self.conn.execute(update.values(status='submitted', estimated_price_vnd=125,
            pricing_snapshot={'formula': 'test-v2'}, submission_snapshot={'quote': '125', 'revision': 2},
            submitted_at=NOW + timedelta(seconds=1), reviewed_by=None, reviewed_role=None, reviewed_at=None, review_note=None))
        saved = self.conn.execute(sa.select(self.designs).where(self.designs.c.id == design)).mappings().one()
        self.assertEqual(saved['submission_revision'], 2)
        self.assertEqual(saved['submission_history'][0]['estimated_price_vnd'], 123)
        self.assertIsNone(saved['submission_history'][0]['confirmed_price_vnd'])
        self.assertEqual(saved['submission_history'][0]['selected_generation_id'], str(image))
        self.assertEqual(saved['submission_history'][0]['review_note'], 'test')
        self.assertEqual(saved['submission_history'][0]['submission_snapshot']['quote'], '123')
        self.conn.execute(update.values(status='archived', archived_at=NOW))
        self.reject(update.values(submission_snapshot={}))

    def test_image_metadata_and_feedback_write_once(self):
        design, root, image = self.ready_image()
        update = self.runs.update().where(self.runs.c.id == image)
        for changes in ({'image_path': 'private/other.png'}, {'image_sha256': 'b'*64}, {'image_bytes': 123},
                        {'image_phash': 'new'}, {'generation_parameters': {'count': 1}}, {'validated_prompt': 'new'},
                        {'similarity_result': {}}, {'kind': 'content'}):
            with self.subTest(changes=changes):
                self.reject(update.values(**changes))
        self.conn.execute(update.values(rating=5, feedback_comment='kept', feedback_at=NOW))
        self.conn.execute(update.values(rating=5, feedback_comment='kept', feedback_at=NOW))
        for changes in ({'rating': 4}, {'feedback_comment': 'changed'}, {'rating': None, 'feedback_comment': None, 'feedback_at': None}):
            self.reject(update.values(**changes))
        self.reject(self.runs.update().where(self.runs.c.id == root).values(rating=5, feedback_at=NOW))

    def test_orm_observes_database_owned_submission_history(self):
        design, root, image = self.ready_image()
        with Session(bind=self.conn, join_transaction_mode='create_savepoint') as session:
            saved = session.get(self.models.AtelierDesign, design)
            saved.selected_generation_id = image
            saved.estimated_price_vnd = 100
            saved.pricing_snapshot = {'version': 'test'}
            saved.submission_snapshot = {'quote': '100'}
            saved.submitted_at = NOW
            saved.status = 'submitted'
            session.flush()
            self.assertEqual(saved.submission_revision, 1)
            self.assertEqual(saved.submission_history, [])
            saved.status = 'rejected'
            saved.reviewed_by, saved.reviewed_role = 2, 'admin'
            saved.reviewed_at, saved.review_note = NOW, 'test'
            session.flush()
            saved.status = 'submitted'
            saved.submission_snapshot = {'quote': '101'}
            saved.estimated_price_vnd = 101
            saved.submitted_at = NOW + timedelta(seconds=1)
            saved.reviewed_by = saved.reviewed_role = saved.reviewed_at = saved.review_note = None
            session.flush()
            self.assertEqual(saved.submission_revision, 2)
            self.assertEqual(saved.submission_history[0]['estimated_price_vnd'], 100)
            self.assertIsNone(saved.submission_history[0]['confirmed_price_vnd'])

    def test_required_status_rating_numeric_and_assets(self):
        design = self.design()
        for changes in ({'status': 'invalid'}, {'intent_revision': 0}, {'estimated_price_vnd': -1},
                        {'confirmed_price_vnd': 'NaN'}, {'status': 'ready'}, {'gemstone_id': 1}):
            with self.subTest(changes=changes):
                values = dict(id=uuid4(), user_id=1, intent_revision=1, requirements_snapshot={},
                              requirements_sha256=H, category_id=1, stone_free=True)
                values.update(changes)
                self.reject(self.designs.insert().values(**values))
        for changes in ({'status': 'invalid'}, {'version': 0}, {'latency_ms': -1}, {'safe_error_code': 'raw-secret'}, {'idempotency_key': ''}):
            self.reject(self.runs.insert().values(**self.run_values(design, **changes)))
        self.validate(design)
        root = self.create_run(design)
        for changes in ({'rating': 0, 'feedback_at': NOW}, {'rating': 6, 'feedback_at': NOW},
                        {'rating': 3}, {'rating': 3, 'feedback_at': NOW, 'feedback_comment': 'x'*2001},
                        {'image_bytes': 0}, {'width': 0}, {'image_sha256': None}, {'image_path': 'https://public/image.png'},
                        {'image_path': '../image.png'}, {'image_path': '/public/image.png'}, {'image_mime': 'text/plain'},
                        {'generation_parameters': {'count': 2}}, {'proposal_sha256': 'b'*64}):
            with self.subTest(changes=changes):
                self.reject(self.runs.insert().values(**self.image_values(design, root, **changes)))

    def test_usage_bounds_metrics_and_unknown_hold(self):
        design = self.design()
        run = self.create_run(design)
        for changes in ({'reservation_units': {}}, {'reservation_units': {'tokens': -1}}, {'reservation_units': {'tokens': None}},
                        {'reservation_units': {'tokens': '100'}}, {'reservation_units': {'made_up': 1}},
                        {'input_tokens': -1}, {'input_tokens': 1}, {'neurons': 'NaN'}, {'actual_cost': -1},
                        {'cost_basis': 'provider_reported'}, {'quota_window_end': NOW-timedelta(days=1)},
                        {'latency_ms': -1}, {'invocation_state': 'invalid'}, {'usage_basis': {}}, {'usage_basis': {'input_tokens': None}},
                        {'invocation_state': 'dispatch_claimed', 'dispatch_claimed_at': NOW, 'dispatch_claim_token': uuid4()}):
            with self.subTest(changes=changes):
                self.reject(self.usage.insert().values(**self.usage_values(design, run, **changes)))
        usage_id = uuid4()
        self.conn.execute(self.usage.insert().values(**self.usage_values(design, run, id=usage_id)))
        update = self.usage.update().where(self.usage.c.id == usage_id)
        self.reject(update.values(reservation_units={'calls': 1}))
        self.conn.execute(update.values(invocation_state='dispatch_claimed', dispatch_claimed_at=NOW, dispatch_claim_token=uuid4()))
        self.reject(update.values(dispatch_claim_token=uuid4()))
        self.reject(update.values(invocation_state='not_attempted', dispatch_claimed_at=None, dispatch_claim_token=None))
        self.conn.execute(update.values(invocation_state='outcome_unknown', status='unknown'))
        self.reject(update.values(reservation_settled_at=NOW))
        self.reject(update.values(status='cancelled'))
        self.reject(update.values(invocation_state='dispatch_claimed'))
        basis = {k: 'unknown' for k in ('input_tokens','output_tokens','total_tokens','reasoning_tokens','neurons')}
        basis.update(input_tokens='provider_reported', output_tokens='provider_reported', total_tokens='provider_reported', reasoning_tokens='provider_reported')
        self.reject(update.values(invocation_state='response_received', status='succeeded', finished_at=NOW,
                                 input_tokens=5, output_tokens=3, total_tokens=9, reasoning_tokens=1, usage_basis=basis))
        self.reject(update.values(invocation_state='response_received', status='succeeded', finished_at=NOW,
                                 input_tokens=5, output_tokens=3, total_tokens=8, reasoning_tokens=4, usage_basis=basis))
        self.conn.execute(update.values(invocation_state='response_received', status='succeeded', finished_at=NOW,
            input_tokens=5, output_tokens=3, total_tokens=8, reasoning_tokens=1, usage_basis=basis, reservation_settled_at=NOW))
        self.reject(update.values(total_tokens=7))

    def test_restrict_deletion_and_nonempty_downgrade(self):
        design = self.design()
        run = self.create_run(design)
        self.conn.execute(self.usage.insert().values(**self.usage_values(design, run)))
        for table in (self.designs, self.runs, self.usage):
            self.reject(table.delete())
            self.reject(sa.text('TRUNCATE ' + table.name + ' CASCADE'))
        self.reject(sa.text('DELETE FROM users WHERE id = 1'), '23503')
        with self.conn.begin_nested() as nested:
            with self.assertRaises(sa.exc.DBAPIError):
                command.downgrade(self.config, '20261201_0018')
            nested.rollback()
        self.assertEqual(self.conn.scalar(sa.text('SELECT version_num FROM alembic_version')), '20261203_0019')


def main():
    if not os.getenv('ATELIER_TEST_DATABASE_URL'):
        print('BLOCKED: no explicitly isolated PostgreSQL test connection supplied; no database writes.')
        return 2
    url = sa.engine.make_url(os.environ['ATELIER_TEST_DATABASE_URL'])
    expected = os.environ['ATELIER_TEST_EXPECTED_DATABASE']
    protected = os.environ['ATELIER_PROTECTED_DATABASE']
    if (url.get_backend_name() != 'postgresql' or url.database != expected or
            not expected.endswith('_test') or expected == protected or url.host not in ('127.0.0.1', 'localhost')):
        raise RuntimeError('Explicit loopback, dedicated *_test database distinct from serving DB required')
    os.environ.update(LUMIERE_LOAD_DOTENV='false', POSTGRES_DB='unused', POSTGRES_PASSWORD='unused')
    import app.models as models
    from app.routers.password_reset import PasswordResetToken  # register baseline metadata only
    from app.core.database import Base
    engine = sa.create_engine(url, connect_args={'connect_timeout': 3, 'options': '-c statement_timeout=20000 -c lock_timeout=5000'})
    schema = 'atelier_foundation_test_' + uuid4().hex
    report = {'database': expected, 'schema': schema, 'protected_database_distinct': True,
              'provider_calls': 0, 'outer_transaction_rolled_back': False}
    try:
        with engine.connect() as conn:
            outer = conn.begin()
            try:
                actual, version, superuser, production_connect = conn.execute(sa.text(
                    "SELECT current_database(), current_setting('server_version_num')::int, "
                    "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user), has_database_privilege(current_user, :protected, 'CONNECT')"), {'protected': protected}).one()
                if actual != expected or version // 10000 != 17 or superuser:
                    raise RuntimeError('Verified PostgreSQL17 dedicated test DB and nonsuperuser role required before writes')
                if conn.scalar(sa.text('SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = :schema)'), {'schema': schema}):
                    raise RuntimeError('Test schema must not already exist')
                report.update(postgres_version=version, nonsuperuser=True, role_can_connect_protected=production_connect)
                # Identity verified in this transaction before its FIRST write.
                conn.execute(sa.schema.CreateSchema(schema))
                conn.execute(sa.text('SET LOCAL search_path TO ' + schema + ', pg_catalog'))
                config = Config(str(ROOT / 'backend/alembic.ini'))
                config.attributes['connection'] = conn
                assert ScriptDirectory.from_config(config).get_current_head() == '20261203_0019'
                command.upgrade(config, '20261201_0018')
                baseline_tables = set(sa.inspect(conn).get_table_names())
                assert len(baseline_tables) == 33
                before = snapshot(conn, baseline_tables)
                command.upgrade(config, '20261203_0019')
                assert set(sa.inspect(conn).get_table_names()) - baseline_tables == NEW_TABLES
                after_upgrade = snapshot(conn, baseline_tables)
                assert before == after_upgrade, 'Baseline changed during additive upgrade'
                command.downgrade(config, '20261201_0018')
                assert set(sa.inspect(conn).get_table_names()) == baseline_tables
                assert snapshot(conn, baseline_tables) == before
                command.upgrade(config, '20261203_0019')
                metadata = sa.MetaData()
                for table in Base.metadata.tables.values():
                    table.to_metadata(metadata)
                diffs = compare_metadata(MigrationContext.configure(conn, opts={'compare_type': True, 'compare_server_default': True}), metadata)
                assert not diffs, str(diffs)
                # Autogenerate omits PK/CHECK parity; reflect checks separately.
                inspector = sa.inspect(conn)
                for name in NEW_TABLES:
                    table = metadata.tables[name]
                    assert set(inspector.get_pk_constraint(name)['constrained_columns']) == set(table.primary_key.columns.keys())
                    assert {c['name'] for c in inspector.get_check_constraints(name)} == {c.name for c in table.constraints if isinstance(c, sa.CheckConstraint)}
                check_expression_and_index_parity(conn, metadata)
                conn.execute(sa.text("INSERT INTO roles(id,name) VALUES (1,'customer'),(2,'admin')"))
                conn.execute(sa.text("INSERT INTO users(id,role_id,full_name,email,password_hash,is_active,created_at) VALUES (1,1,'Synthetic A','a@example.invalid','unused',true,now()),(2,2,'Synthetic B','b@example.invalid','unused',true,now())"))
                conn.execute(sa.text("INSERT INTO categories(id,name) VALUES (1,'Ring'),(2,'Pendant')"))
                conn.execute(sa.text("INSERT INTO gemstones(id,name) VALUES (1,'Synthetic')"))
                FoundationTests.conn, FoundationTests.models, FoundationTests.config = conn, models, config
                result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(FoundationTests))
                assert snapshot(conn, baseline_tables) == before
                report.update(migration_cycle='upgrade/downgrade/re-upgrade PASS', metadata_parity='PASS',
                              check_expression_and_partial_index_parity='PASS',
                              baseline_tables_unchanged=33, tests_run=result.testsRun,
                              failures=len(result.failures), errors=len(result.errors))
            finally:
                outer.rollback()
                report['outer_transaction_rolled_back'] = True
                assert not conn.scalar(sa.text('SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = :schema)'), {'schema': schema})
                report['test_schema_absent_after_rollback'] = True
    finally:
        engine.dispose()
        print(json.dumps(report, sort_keys=True))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
