"""Affected regressions with existing dependencies and guarded schema-only clones."""
from datetime import datetime, timezone
import inspect
import json
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.local-tmp/atelier-continuation-20261204/tests'
if '--http' in sys.argv:OUT=OUT/'http'
if '--run' in sys.argv:
    name=sys.argv[sys.argv.index('--run')+1]
    assert name.replace('-','').isalnum() and len(name)<80
    OUT=OUT/name
OUT.mkdir(exist_ok=True,parents=True)
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT/'scripts'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused',POSTGRES_PASSWORD='unused')


def main():
    if '--pg' in sys.argv or '--http' in sys.argv:
        import verify_atelier_business_pg as existing
        existing.OUT=OUT
        # Keep the previously accepted physical connection/schema guards and
        # schema-only clone. Rating/research is unaffected by this delta.
        source=inspect.getsource(existing.execute)
        source=source.replace('    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(RatingResearchPG))\n','')
        if '--filter' in sys.argv:
            patterns=sys.argv[sys.argv.index('--filter')+1].split(',')
            def select_suite(suite):
                def flatten(tests):
                    for case in tests:
                        if isinstance(case,unittest.TestSuite):yield from flatten(case)
                        else:yield case
                cases=[case for case in flatten(suite) if any(pattern in case.id() for pattern in patterns)]
                assert cases,'No affected tests selected'
                return unittest.TestSuite(cases)
            existing.select_suite=select_suite
            source=source.replace('    ids=[]\n','    suite=select_suite(suite)\n    ids=[]\n')
        exec(compile(source,'<continuation-affected-pg-suite>','exec'),existing.__dict__)
        return existing.main()
    import sqlalchemy as sa
    original_connect=socket.socket.connect
    def loopback_only(sock,address):
        if isinstance(address,tuple) and address[0] in ('127.0.0.1','::1'):
            return original_connect(sock,address)
        raise AssertionError('Provider/payment network forbidden')
    names=['test_atelier_custom_orders','test_atelier_pricing_review',
           'test_atelier_policy_readiness','test_atelier_quota_recovery']
    with patch.object(socket.socket,'connect',loopback_only), \
            patch.object(sa.engine.Engine,'connect',side_effect=AssertionError('Offline test cannot connect to a database')):
        suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in names)
        with (OUT/'offline-output.txt').open('x',encoding='utf-8') as stream:
            result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    report={'at':datetime.now(timezone.utc).isoformat(),'tests':result.testsRun,
            'failures':len(result.failures),'errors':len(result.errors),
            'failed_cases':[case.id() for case,_ in result.failures+result.errors],
            'database_access_denied':True,'external_network_denied':True,'modules':names}
    with (OUT/'offline-result.json').open('x',encoding='utf-8') as stream:json.dump(report,stream,indent=2)
    print(json.dumps(report))
    return not result.wasSuccessful()


if __name__=='__main__':sys.exit(main())
