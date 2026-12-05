"""Actual isolated ASGI route, mocked DB, no lifecycle or real socket calls."""
import json
import unittest
from unittest.mock import MagicMock, patch
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, InterfaceError, TimeoutError
from app.main import app
from app.core.database import get_db
from app.routers import catalog
from shared import observability as trace


class BusinessCatalogTraceTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict('os.environ', {'LUMIERE_METRICS_ENABLED': 'true'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = MagicMock()
        self.db.scalar.return_value = 0
        self.db.scalars.return_value.all.return_value = []
        pool = self.db.get_bind.return_value.pool
        pool.size.return_value = 5
        pool.checkedout.return_value = 1
        pool.overflow.return_value = 0
        def database(): yield self.db
        self.override = patch.dict(app.dependency_overrides, {get_db: database})
        self.override.start()
        self.addCleanup(self.override.stop)
        self.client = TestClient(app, raise_server_exceptions=False)
        self.headers = {'X-Request-ID': '4155d85c-6f40-48de-a77b-95ab107958e4',
                        'X-Catalog-Read-ID': '2d3e9b0c-f395-4db1-a041-3613154aee06',
                        'X-Catalog-Parent-ID': 'c51fc54a-2efa-4e08-8fbd-f492a7d5eba1',
                        'X-Catalog-Phase': 'final', 'X-Catalog-Page': '1'}

    def test_success_times_connection_queries_dto_and_full_response(self):
        with self.assertLogs('lumiere.catalog', 'WARNING') as logs:
            response = self.client.get('/products?page_size=100&q=private-query', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'items': [], 'total': 0, 'page': 1, 'page_size': 100})
        event = json.loads(logs.records[0].getMessage())
        self.assertEqual(event['child_id'], self.headers['X-Request-ID'])
        self.assertEqual(set(event['stages']), {'connection_acquire', 'count_query', 'page_query', 'public_dto'})
        self.assertGreaterEqual(event['entry_to_headers_seconds'], event['entry_to_endpoint_seconds'])
        self.assertGreaterEqual(event['seconds'], event['entry_to_headers_seconds'])
        self.db.connection.assert_called_once()
        self.assertNotIn('private-query', str(event))
        self.assertIsNone(trace._business.get())

    def test_invalid_or_missing_correlation_does_not_force_connection_or_log(self):
        for change in ({}, {'X-Catalog-Page': '51'}, {'X-Catalog-Phase': 'secret'}, {'X-Catalog-Read-ID': 'secret'}):
            headers = {} if not change else {**self.headers, **change}
            with patch('logging.Logger.warning') as logger:
                response = self.client.get('/products', headers=headers)
            self.assertEqual(response.status_code, 200)
            self.db.connection.assert_not_called()
            logger.assert_not_called()

    def test_connection_errors_remain503_and_do_not_log_private_sql(self):
        for error in (OperationalError('privateSQL', {}, Exception('private')), InterfaceError('privateSQL', {}, Exception('private')), TimeoutError('private')):
            self.db.connection.side_effect = error
            with self.assertLogs('lumiere.catalog', 'WARNING') as logs:
                response = self.client.get('/products', headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers['retry-after'], '5')
            text = ' '.join(r.getMessage() for r in logs.records)
            self.assertNotIn('privateSQL', text)
            self.assertNotIn('private', response.text)
            self.assertIn('connection_acquire', text)

    def test_count_query_failure_and_response_validation_failure_are_not_hidden(self):
        self.db.scalar.side_effect = OperationalError('privateSQL', {}, Exception('private'))
        self.assertEqual(self.client.get('/products', headers=self.headers).status_code, 503)
        self.db.scalar.side_effect = None
        self.db.scalar.return_value = 'invalid-count'
        self.assertEqual(self.client.get('/products', headers=self.headers).status_code, 500)
        self.assertIsNone(trace._business.get())

    def test_logging_failure_keeps_http200(self):
        with patch('logging.Logger.warning', side_effect=OSError('private')):
            self.assertEqual(self.client.get('/products', headers=self.headers).status_code, 200)

    def test_concurrent_requests_keep_distinct_trace_objects_and_reset_context(self):
        second = {**self.headers, 'X-Request-ID': '0bb6af78-a5e7-41f4-bff8-32942c5f5716', 'X-Catalog-Page': '2'}
        with self.assertLogs('lumiere.catalog', 'WARNING') as logs, ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda h: self.client.get('/products', headers=h), [self.headers, second]))
        self.assertEqual([r.status_code for r in responses], [200, 200])
        events = [json.loads(r.getMessage()) for r in logs.records]
        self.assertEqual({(e['child_id'], e['page']) for e in events}, {(self.headers['X-Request-ID'], 1), (second['X-Request-ID'], 2)})
        self.assertIsNone(trace._business.get())
