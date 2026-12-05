"""Targeted offline business regressions; deny network and non-memory DB access."""
import json
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'backend/tests'), str(ROOT/'backend'), str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false', POSTGRES_DB='unused', POSTGRES_PASSWORD='unused')
OUT = ROOT/'.local-tmp/atelier-business-e2e'
OUT.mkdir(exist_ok=True)


def main():
    import sqlalchemy as sa
    original = sa.engine.Engine.connect
    def memory_only(engine, *args, **kwargs):
        assert engine.dialect.name == 'sqlite' and engine.url.database == ':memory:'
        return original(engine, *args, **kwargs)
    connect = socket.socket.connect
    def local_only(sock, address):
        # Windows asyncio creates its wakeup socket pair over loopback TCP.
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External transport forbidden in business offline verification')
    names = [
        'test_atelier_pricing_review', 'test_atelier_custom_orders',
        'test_atelier_rating_research', 'test_atelier_recommendation.ScoringTests',
    ]
    with patch.object(sa.engine.Engine, 'connect', memory_only), patch.object(socket.socket, 'connect', local_only):
        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(n) for n in names)
        with (OUT/'offline-output.txt').open('w', encoding='utf-8') as stream:
            result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    report = dict(tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
        failed_cases=[t.id() for t, _ in result.failures+result.errors],
        network_denied=True, only_memory_database=True, modules=names)
    (OUT/'offline-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k != 'failed_cases'}))
    return not result.wasSuccessful()


if __name__ == '__main__':
    sys.exit(main())
