import threading
import time
import unittest
from shared.retrieval_limits import SourceGate, SourceUnavailable, SharedReadGate
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch


class RetrievalLimitTests(unittest.TestCase):
    def test_admission_rejects_completed_work_that_finished_after_original_deadline(self):
        now = [100.]
        gate = SourceGate('admitted-deadline', timeout=3, clock=lambda: now[0])
        def expired():
            now[0] = 104.
            return 'must not escape original source deadline'
        try:
            with self.assertRaisesRegex(SourceUnavailable, 'time budget'):
                gate.call_with_admission(expired)
        finally:
            gate.close()

    def test_bounded_admission_keeps_distinct_queries_contexts_and_one_worker(self):
        from contextvars import ContextVar
        identity = ContextVar('fixture_identity')
        gate = SourceGate('admission-distinct', timeout=2)
        entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
        calls = []
        def operation(query):
            calls.append((query, identity.get()))
            if query == 'first':
                entered.set()
                release.wait(2)
            return {'query': query}
        def request(query):
            identity.set(query)
            return gate.call_with_admission(operation, query)
        original_wait = gate._changed.wait
        def wait(seconds):
            waiting.set()
            return original_wait(seconds)
        try:
            with patch.object(gate._changed, 'wait', side_effect=wait), ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(request, 'first')
                self.assertTrue(entered.wait(1))
                second = pool.submit(request, 'second')
                self.assertTrue(waiting.wait(1))
                # A third caller cannot queue or displace the waiting request.
                with self.assertRaisesRegex(SourceUnavailable, 'in flight'):
                    gate.call_with_admission(operation, 'overflow')
                self.assertEqual(calls, [('first', 'first')])
                release.set()
                self.assertEqual(first.result(1), {'query': 'first'})
                self.assertEqual(second.result(1), {'query': 'second'})
            self.assertEqual(calls, [('first', 'first'), ('second', 'second')])
            self.assertEqual(gate._waiters, 0)
            self.assertEqual(gate._pool._max_workers, 1)
        finally:
            release.set()
            gate.close()

    def test_admission_timeout_never_executes_waiting_work_or_opens_circuit(self):
        gate = SourceGate('admission-budget', timeout=.03, cooldown=10)
        entered, release = threading.Event(), threading.Event()
        def slow():
            entered.set()
            release.wait(2)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(gate.call_with_timeout, 2, slow)
                self.assertTrue(entered.wait(1))
                with self.assertRaisesRegex(SourceUnavailable, 'time budget'):
                    gate.call_with_admission(lambda: self.fail('Expired waiting task executed'))
                self.assertEqual(gate._open_until, 0)
                self.assertEqual(gate._waiters, 0)
                release.set()
                first.result(1)
            self.assertEqual(gate.call_with_admission(lambda: 'fresh'), 'fresh')
        finally:
            release.set()
            gate.close()

    def test_admission_wait_consumes_execution_budget(self):
        gate = SourceGate('admission-remaining', timeout=.2, cooldown=1)
        entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
        original_wait = gate._changed.wait
        def wait(seconds):
            waiting.set()
            return original_wait(seconds)
        def slow():
            entered.set()
            release.wait(2)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool, patch.object(gate._changed, 'wait', side_effect=wait):
                first = pool.submit(gate.call_with_timeout, 2, slow)
                self.assertTrue(entered.wait(1))
                second = pool.submit(gate.call_with_admission, lambda: 'second')
                self.assertTrue(waiting.wait(1))
                # Capture the remaining execution budget, without timing assertions.
                recorded = []
                original_submit = gate._pool.submit
                def submit(*args, **kwargs):
                    future = original_submit(*args, **kwargs)
                    original_result = future.result
                    def result(timeout):
                        recorded.append(timeout)
                        return original_result(timeout=timeout)
                    future.result = result
                    return future
                time.sleep(.02)
                with patch.object(gate._pool, 'submit', side_effect=submit):
                    release.set()
                    first.result(1)
                    self.assertEqual(second.result(1), 'second')
                self.assertTrue(0 < recorded[0] < gate.timeout)
        finally:
            release.set()
            gate.close()

    def test_admitted_execution_timeout_keeps_late_worker_bounded_then_recovers_fresh(self):
        now = [100.]
        gate = SourceGate('admitted-late', timeout=.02, cooldown=1, clock=lambda: now[0])
        release = threading.Event()
        calls = []
        def slow():
            calls.append(1)
            release.wait(2)
            return 'stale timed-out result'
        try:
            with self.assertRaisesRegex(SourceUnavailable, 'time budget'):
                gate.call_with_admission(slow)
            with self.assertRaisesRegex(SourceUnavailable, 'cooling down'):
                gate.call_with_admission(slow)
            now[0] = 102.
            with self.assertRaisesRegex(SourceUnavailable, 'in flight'):
                gate.call(slow)
            self.assertEqual(calls, [1])
            release.set()
            gate._future.result(1)
            self.assertEqual(gate.call_with_admission(lambda: 'fresh new query'), 'fresh new query')
        finally:
            release.set()
            gate.close()

    def test_shutdown_wakes_waiter_without_executing_its_operation(self):
        gate = SourceGate('admission-close', timeout=2)
        entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
        original_wait = gate._changed.wait
        def wait(seconds):
            waiting.set()
            return original_wait(seconds)
        def slow():
            entered.set()
            release.wait(2)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool, patch.object(gate._changed, 'wait', side_effect=wait):
                first = pool.submit(gate.call, slow)
                self.assertTrue(entered.wait(1))
                second = pool.submit(gate.call_with_admission, lambda: self.fail('Closed task executed'))
                self.assertTrue(waiting.wait(1))
                gate.close()
                with self.assertRaises(SourceUnavailable):
                    second.result(1)
                release.set()
                first.result(1)
                self.assertEqual(gate._waiters, 0)
        finally:
            release.set()
            gate.close()

    def test_availability_distinguishes_busy_cooldown_and_actual_admission(self):
        now=[100.]
        release,entered=threading.Event(),threading.Event()
        gate=SourceGate('admission-test',timeout=.02,cooldown=10,clock=lambda:now[0])
        def slow():entered.set();release.wait(2)
        try:
            self.assertTrue(gate.availability()['available'])
            with self.assertRaises(SourceUnavailable):gate.call(slow)
            self.assertTrue(entered.is_set())
            self.assertTrue(gate.availability()['busy'])
            release.set();gate._future.result(timeout=2)
            self.assertFalse(gate.availability()['busy'])
            self.assertFalse(gate.availability()['available'])
            now[0]=111.
            self.assertTrue(gate.availability()['available'])
        finally:release.set();gate.close()
    def test_startup_budget_does_not_change_request_budget_or_allow_queueing(self):
        release, entered = threading.Event(), threading.Event()
        gate = SourceGate('test-startup', timeout=.01, cooldown=0)
        results = []
        def startup():
            entered.set()
            release.wait(1)
            return 'ready'
        worker = threading.Thread(target=lambda: results.append(gate.call_with_timeout(1, startup)))
        try:
            worker.start()
            self.assertTrue(entered.wait(1))
            with self.assertRaises(SourceUnavailable):
                gate.call(lambda: 'must not queue')
            time.sleep(.03)  # startup may exceed the ordinary request budget
            release.set()
            worker.join(1)
            self.assertEqual(results, ['ready'])
            self.assertEqual(gate.timeout, .01)
            self.assertEqual(gate.call(lambda: 'fresh'), 'fresh')
        finally:
            release.set()
            worker.join(1)
            gate.close()

    def test_failed_source_is_not_retried_until_cooldown_then_can_recover(self):
        now, calls = [100], []
        gate = SourceGate('test-cooldown', clock=lambda: now[0], cooldown=10)
        def operation():
            calls.append(1)
            raise ConnectionError('Synthetic source failure')
        try:
            with self.assertRaises(ConnectionError):
                gate.call(operation)
            with self.assertRaises(SourceUnavailable):
                gate.call(operation)
            self.assertEqual(len(calls), 1)
            now[0] = 111
            self.assertEqual(gate.call(lambda: 'recovered'), 'recovered')
        finally:
            gate.close()

    def test_timeout_does_not_enqueue_unbounded_work_or_reuse_late_results(self):
        release, finished = threading.Event(), threading.Event()
        now, calls = [100], []
        gate = SourceGate('test-timeout', timeout=.03, cooldown=1, clock=lambda: now[0])
        def slow():
            calls.append(1)
            release.wait(2)
            finished.set()
            return 'stale previous-query result'
        try:
            with self.assertRaises(SourceUnavailable):
                gate.call(slow)
            now[0] = 102
            with self.assertRaises(SourceUnavailable):
                gate.call(slow)
            self.assertEqual(len(calls), 1)
            release.set()
            self.assertTrue(finished.wait(1))
            deadline = time.monotonic() + 1
            while True:
                try:
                    result = gate.call(lambda: 'fresh current-query result')
                    break
                except SourceUnavailable:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.001)
            self.assertEqual(result, 'fresh current-query result')
        finally:
            release.set()
            gate.close()

    def test_closed_gate_cannot_start_new_tasks(self):
        gate = SourceGate('test-shutdown')
        gate.close()
        with self.assertRaises(SourceUnavailable):
            gate.call(lambda: 'not called')


class SharedReadTests(unittest.TestCase):
    def test_overlapping_readers_share_work_but_not_mutable_results_or_completed_reads(self):
        entered, release, joined = threading.Event(), threading.Event(), threading.Event()
        gate = SharedReadGate('shared-test', timeout=2)
        calls = []
        def read():
            calls.append(1)
            entered.set()
            release.wait(2)
            return {1: {'Stock': 5, 'verified_attributes': [{'name': 'Original'}]}}
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                leader = pool.submit(gate.call, read)
                self.assertTrue(entered.wait(1))
                with gate._lock:
                    future = gate._future
                original_result = future.result
                def wait(**kwargs):
                    joined.set()
                    return original_result(**kwargs)
                with patch.object(future, 'result', side_effect=wait):
                    follower = pool.submit(gate.call, read)
                    self.assertTrue(joined.wait(1))
                    release.set()
                    first, second = leader.result(1), follower.result(1)
            self.assertEqual(len(calls), 1)
            first[1]['Stock'] = 0
            first[1]['verified_attributes'][0]['name'] = 'Changed'
            self.assertEqual(second[1]['Stock'], 5)
            self.assertEqual(second[1]['verified_attributes'][0]['name'], 'Original')
            self.assertEqual(gate.call(lambda: {1: {'Stock': 3}}), {1: {'Stock': 3}})
        finally:
            release.set()
            gate.close()

    def test_shared_deadline_bounds_all_readers_and_discards_late_work(self):
        now = [100.]
        entered, release, joined = threading.Event(), threading.Event(), threading.Event()
        gate = SharedReadGate('shared-timeout', timeout=.15, cooldown=10, clock=lambda: now[0])
        calls = []
        def slow():
            calls.append(1)
            entered.set()
            release.wait(2)
            return 'late'
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                leader = pool.submit(gate.call, slow)
                self.assertTrue(entered.wait(1))
                with gate._lock:
                    future = gate._future
                original_result = future.result
                def wait(**kwargs):
                    joined.set()
                    return original_result(**kwargs)
                with patch.object(future, 'result', side_effect=wait):
                    follower = pool.submit(gate.call, slow)
                    self.assertTrue(joined.wait(1))
                    for result in (leader, follower):
                        with self.assertRaisesRegex(SourceUnavailable, 'time budget'):
                            result.result(1)
            with self.assertRaisesRegex(SourceUnavailable, 'cooling down'):
                gate.call(slow)
            now[0] = 111.
            with self.assertRaisesRegex(SourceUnavailable, 'in flight'):
                gate.call(slow)
            self.assertEqual(len(calls), 1)
            release.set()
            future.result(1)
            self.assertEqual(gate.call(lambda: 'fresh'), 'fresh')
        finally:
            release.set()
            gate.close()

    def test_failed_read_recovers_after_cooldown_and_closed_gate_rejects_work(self):
        now = [100.]
        gate = SharedReadGate('shared-failure', cooldown=10, clock=lambda: now[0])
        try:
            def fail(): raise ConnectionError('private-canary')
            with self.assertRaises(ConnectionError): gate.call(fail)
            with self.assertRaisesRegex(SourceUnavailable, 'cooling down'): gate.call(fail)
            now[0] = 111.
            self.assertEqual(gate.call(lambda: 'recovered'), 'recovered')
        finally: gate.close()
        with self.assertRaises(SourceUnavailable): gate.call(lambda: 'closed')

    def test_result_completed_after_deadline_is_rejected_even_if_future_is_done(self):
        now = [100.]
        gate = SharedReadGate('late-completion', timeout=1, clock=lambda: now[0])
        def late():
            now[0] = 102.
            return 'expired'
        try:
            with self.assertRaisesRegex(SourceUnavailable, 'time budget'): gate.call(late)
        finally: gate.close()
