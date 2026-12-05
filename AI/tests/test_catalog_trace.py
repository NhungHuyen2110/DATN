"""Prompt10 telemetry fault injection; synthetic catalog only."""
import json
import threading
import unittest
from unittest.mock import MagicMock, patch
import requests
from shared import observability as trace, observability
from jewelry_agents import business_catalog as catalog, public_recommendation as public


class CatalogTraceTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict('os.environ', {'LUMIERE_METRICS_ENABLED': 'true', 'LUMIERE_RETRIEVAL_LIMITS_ENABLED': 'false'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        token = observability._request_id.set('c51fc54a-2efa-4e08-8fbd-f492a7d5eba1')
        self.addCleanup(observability._request_id.reset, token)

    def item(self, pid):
        return {'id': pid, 'name': 'Fixture', 'sku': 'FIX', 'price_vnd': '123.45', 'stock': 3,
                **{k: {'id': 1, 'name': 'Fixture'} for k in ('category', 'brand', 'material', 'gemstone', 'collection')}}

    def test_phase_page_child_correlation_and_session_cleanup_without_retry(self):
        clients, headers, active, peak = [], [], [0], [0]
        lock = threading.Lock()
        def factory():
            client = MagicMock()
            client.__enter__.return_value = client
            clients.append(client)
            def get(url, params, timeout, headers):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                try:
                    import time
                    time.sleep(.01)
                    self.assertEqual(timeout, 3)
                    self.assertEqual(params['page_size'], 100)
                    number = params['page']
                    received.append((number, headers))
                    result = MagicMock(status_code=200)
                    result.json.return_value = {'total': 499, 'items': [self.item(pid) for pid in range((number-1)*100+2, min(number*100+2, 501))]}
                    return result
                finally:
                    with lock: active[0] -= 1
            client.get.side_effect = get
            return client
        received = []
        with patch.object(catalog.requests, 'Session', side_effect=factory), trace.catalog_phase('final'), self.assertLogs('lumiere.catalog', 'WARNING') as logs:
            value = catalog._fetch_catalog()
        self.assertEqual(len(value), 499)
        self.assertEqual(received[0][0], 1)
        self.assertEqual(peak[0], 2)
        self.assertEqual(len(clients), 5)
        self.assertTrue(all(c.__exit__.call_count == 1 and c.get.call_count == 1 and not c.trust_env for c in clients))
        events = [json.loads(r.getMessage()) for r in logs.records]
        pages = [e for e in events if e['event'] == 'catalog_page']
        self.assertEqual(len(pages), 5)
        self.assertEqual(len({e['child_id'] for e in pages}), 5)
        self.assertEqual(len({e['read_id'] for e in pages}), 1)
        self.assertTrue(all(e['phase'] == 'final' and e['parent_id'] == observability._request_id.get() for e in pages))
        self.assertTrue(all(e['queue_seconds'] >= 0 and e['get_seconds'] >= 0 for e in pages))
        self.assertEqual(trace._phase.get(), 'unspecified')

    def test_page_failures_keep_exception_class_no_secret_no_partial_no_retry(self):
        failures = [requests.ReadTimeout('secret-cookie'), requests.ConnectTimeout('secret-cookie'),
                    requests.ConnectionError('secret-cookie'), requests.HTTPError('secret-cookie'),
                    ValueError('secret-cookie'), KeyError('secret-cookie')]
        for error in failures:
            with self.subTest(error=type(error).__name__):
                client = MagicMock()
                client.__enter__.return_value = client
                client.get.side_effect = error
                with patch.object(catalog.requests, 'Session', return_value=client), self.assertLogs('lumiere.catalog', 'WARNING') as logs:
                    with self.assertRaises(catalog.CatalogUnavailable): catalog._fetch_catalog()
                self.assertEqual(client.get.call_count, 1)
                self.assertEqual(client.__exit__.call_count, 1)
                events = [json.loads(r.getMessage()) for r in logs.records]
                self.assertEqual(events[0]['error_type'], type(error).__name__)
                self.assertNotIn('secret-cookie', str(events))

    def test_partial_fanout_failure_drains_workers_and_closes_every_session(self):
        clients = []
        def factory():
            client = MagicMock()
            client.__enter__.return_value = client
            clients.append(client)
            def get(url, params, **kwargs):
                n = params['page']
                if n == 3: raise requests.ReadTimeout('private')
                result = MagicMock(status_code=200)
                result.json.return_value = {'total': 500, 'items': [self.item(i) for i in range((n-1)*100+1, n*100+1)]}
                return result
            client.get.side_effect = get
            return client
        with patch.object(catalog.requests, 'Session', side_effect=factory):
            with self.assertRaises(catalog.CatalogUnavailable): catalog._fetch_catalog()
        self.assertTrue(all(c.__exit__.call_count == 1 for c in clients))
        self.assertFalse(any(t.name.startswith('lumiere-catalog-page') for t in threading.enumerate()))

    def test_initial_and_final_phase_reset_and_final_failure_remains_fail_closed(self):
        phases = []
        fixture = {2: {'ProductID': 2, 'ProductName': 'Fixture', 'Price': '100', 'Stock': 1}}
        def fetch():
            phases.append(trace._phase.get())
            if len(phases) == 2: raise catalog.CatalogUnavailable('private')
            return fixture
        with patch.object(public, 'fetch_catalog', side_effect=fetch), patch.object(public.retrieval, 'search_qdrant', return_value=[]), patch.object(public.retrieval, 'graph_search_candidates', return_value=[]):
            with self.assertRaises(catalog.CatalogUnavailable): public.recommend_public(2, 4)
        self.assertEqual(phases, ['initial', 'final'])
        self.assertEqual(trace._phase.get(), 'unspecified')

    def test_logger_failure_does_not_change_success_or_failure(self):
        with patch('logging.Logger.warning', side_effect=OSError('private')):
            trace.emit('catalog_page', outcome='ok')
        self.assertEqual(trace._business.get(), None)

    def test_disabled_trace_does_not_change_headers_or_emit_events(self):
        original = {'X-Request-ID': observability._request_id.get()}
        with patch.dict('os.environ', {'LUMIERE_METRICS_ENABLED': 'false'}), patch('logging.Logger.warning') as logger:
            headers, _ = trace.page_headers(trace.snapshot(), 1, original)
            trace.emit('catalog_page', outcome='ok')
        self.assertEqual(headers, original)
        logger.assert_not_called()

    def test_record_size_and_lifetime_budget_bound_logging(self):
        with patch.object(trace, '_event_budget', 1), patch('logging.Logger.warning') as logger:
            trace.emit('catalog_page', outcome='ok', request_body='private-canary')
            trace.emit('catalog_page', outcome='ok')
            self.assertEqual(logger.call_count, 1)
            self.assertNotIn('private-canary', logger.call_args.args[0])
        with patch.object(trace, '_event_budget', 1), patch('logging.Logger.warning') as logger:
            trace.emit('catalog_page', outcome='x'*3000)
            logger.assert_not_called()
            self.assertEqual(trace._event_budget, 1)
