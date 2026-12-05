"""Business E2E against owned schemas cloned from current DDL; no migrations.

Serving PostgreSQL is read only (schema-only pg_dump). Fixture DML is limited by
the existing per-physical-connection database/role/schema guards. No providers.
"""
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import socket
import sys
import textwrap
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'.local-tmp/atelier-business-e2e'
OUT.mkdir(exist_ok=True)
sys.path[:0] = [str(ROOT/'backend/tests'), str(ROOT/'backend'), str(ROOT)]


def main():
    # Reuse the established relay and its private restored-test access. The
    # prefix defines the relay; its old runpy/migration-based test entry is omitted.
    runner = ROOT/'.local-tmp/atelier-custom-order/pg_runner.py'
    namespace = {'__file__':str(runner), '__name__':'business_test_relay'}
    exec(compile(runner.read_text(encoding='utf-8').split("with Server(('127.0.0.1', 0), Relay) as server:")[0], str(runner), 'exec'), namespace)
    sp = namespace['subprocess']
    schema_path = OUT/'serving-schema-only.sql'
    dump = sp.run(['docker','exec','lumiere-rebuild-test-postgres-1',
        'pg_dump','-U',namespace['protected_role'],'-d',namespace['protected'],
        '--schema-only','--schema=public','--no-owner','--no-privileges'],
        capture_output=True, check=True, timeout=30).stdout.decode('utf-8')
    assert 'CREATE TABLE public.atelier_designs' in dump
    assert 'CREATE TABLE public.orders' in dump and 'custom_request_sha256' in dump
    schema_path.write_text(dump, encoding='utf-8')
    from sqlalchemy.engine import URL
    with namespace['Server'](('127.0.0.1',0), namespace['Relay']) as server:
        namespace['threading'].Thread(target=server.serve_forever,daemon=True).start()
        access = namespace['access']
        os.environ['ATELIER_TEST_DATABASE_URL'] = URL.create('postgresql+psycopg',
            username=access['role'],password=access['password'],host='127.0.0.1',
            port=server.server_address[1],database=access['database']).render_as_string(hide_password=False)
        try:
            return execute(dump)
        finally:
            server.shutdown()


def execute(dump):
    import sqlalchemy as sa
    import pg_atelier_admission as base
    import pg_atelier_custom_orders as commerce
    from pg_atelier_pricing_review import PricingReviewPG
    from pg_atelier_rating_research import RatingResearchPG
    from alembic import command

    def clone_schema(conn, schema):
        conn.execute(sa.schema.CreateSchema(schema))
        sql = '\n'.join(line for line in dump.splitlines()
            if not line.startswith('\\') and line != 'CREATE SCHEMA public;'
            and not line.startswith('COMMENT ON SCHEMA public '))
        sql = sql.replace('public.', '"'+schema+'".')
        sql = sql.replace("SET search_path TO '$user', 'public'", "SET search_path TO '"+schema+"', 'pg_catalog'")
        assert 'CREATE SCHEMA public' not in sql and 'public.' not in sql
        conn.connection.driver_connection.execute(sql, prepare=False)
        conn.execute(sa.text("SELECT set_config('search_path', :path, false)"),{'path':schema+', pg_catalog'})

    # Keep the established fixture's data/env/connection guards verbatim; replace
    # only its migration-based DDL setup with the actual schema-only clone.
    source = textwrap.dedent(inspect.getsource(base.AdmissionTests.setUp))
    first = source.index('    with self.engine.begin() as conn:')
    last = source.index("    self.state['created'] = True")
    source = source[:first] + '    with self.engine.begin() as conn:\n        clone_schema(conn, self.schema)\n' + source[last:]
    scope = dict(vars(base), clone_schema=clone_schema)
    exec(compile(source, '<business-cloned-schema-fixture>', 'exec'), scope)
    base.AdmissionTests.setUp = scope['setUp']
    # Same commerce environment, no historical Alembic upgrade/stamp/downgrade.
    source = textwrap.dedent(inspect.getsource(commerce.CustomOrderPG.setUp))
    source = 'def setUp(self):\n    PricingReviewPG.setUp(self)\n' + source[source.index('    self.policy_data='):]
    scope = dict(vars(commerce))
    exec(compile(source, '<business-commerce-fixture>', 'exec'), scope)
    commerce.CustomOrderPG.setUp = scope['setUp']

    names = [n for n in unittest.defaultTestLoader.getTestCaseNames(commerce.CustomOrderPG)
        if (not n.startswith('test_migration_') and n != 'test_database_model_migration_parity'
            and 'vnpay_' not in n) or n == 'test_new_vnpay_custom_policy_and_purchase_rejected']
    suite = unittest.TestSuite(commerce.CustomOrderPG(n) for n in names)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(PricingReviewPG))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(RatingResearchPG))
    if '--smoke' in sys.argv:
        suite = unittest.TestSuite([commerce.CustomOrderPG('test_manual_official_quote_atomic_snapshot_no_cart_stock_or_loyalty')])
    if '--http' in sys.argv:
        from pg_atelier_business_http import BusinessHTTP
        suite = unittest.TestSuite(BusinessHTTP(n) for n in sorted(BusinessHTTP.__dict__) if n.startswith('test_'))
        if '--case' in sys.argv:
            suite=unittest.TestSuite([BusinessHTTP(sys.argv[sys.argv.index('--case')+1])])
    ids=[]
    def cases(tests):
        for t in tests:
            if isinstance(t,unittest.TestSuite):
                yield from cases(t)
            else:yield t.id()
    ids=list(cases(suite))
    connect = socket.socket.connect
    def local_only(sock, address):
        if isinstance(address,tuple) and address[0] in ('127.0.0.1','::1'):
            return connect(sock,address)
        raise AssertionError('Provider/payment network forbidden')
    def no_migration(*a,**kw):
        raise AssertionError('No migrations authorized in this verification')
    output = 'http' if '--http' in sys.argv else 'pg'
    if '--case' in sys.argv:
        output+='-'+sys.argv[sys.argv.index('--case')+1]
    with patch.object(socket.socket,'connect',local_only), patch.object(command,'upgrade',no_migration), \
            patch.object(command,'downgrade',no_migration), patch.object(command,'stamp',no_migration):
        with (OUT/(output+'-output.txt')).open('w',encoding='utf-8') as stream:
            result=unittest.TextTestRunner(stream=stream,verbosity=2,failfast=True).run(suite)
    report=dict(at=datetime.now(timezone.utc).isoformat(),tests=result.testsRun,
        failures=len(result.failures),errors=len(result.errors),cases=ids,
        failed_cases=[t.id() for t,_ in result.failures+result.errors],guards=base.COUNTERS,
        migrations_executed=0,ddl_basis='Actual serving schema-only read, cloned into owned test schemas',
        serving_schema_sha256=hashlib.sha256(dump.encode()).hexdigest(),
        evidence_scope='isolated PostgreSQL; synthetic fixtures, no actual settlement',real_provider_calls=0)
    (OUT/(output+'-result.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='cases'}))
    return not result.wasSuccessful()


if __name__=='__main__':
    sys.exit(main())
