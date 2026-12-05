"""Bound one read-only retrieval task per source, timeout callers, and back off failed probes.

Late results are discarded. A timed-out task may finish in its single worker;
new callers never enqueue more work while it is running. No writes or retries
are performed by this component.
"""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextvars import copy_context
from copy import deepcopy
from dataclasses import dataclass
import threading
import time


class SourceUnavailable(RuntimeError):
    pass


class SourceGate:
    def __init__(self, name, timeout=3, cooldown=15, clock=time.monotonic):
        if timeout <= 0 or cooldown < 0:
            raise ValueError('Positive timeout and nonnegative cooldown required')
        self.timeout, self.cooldown, self.clock = timeout, cooldown, clock
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._waiters = 0
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='lumiere-' + name)
        self._future, self._open_until, self._closed = None, 0, False
        self._caller_finished = True

    def call(self, function, *args, **kwargs):
        return self.call_with_timeout(self.timeout, function, *args, **kwargs)

    def availability(self):
        """Admission state only, not a claim that the remote dependency is up."""
        with self._lock:
            busy=self._future is not None and (not self._caller_finished or not self._future.done())
            remaining=max(0.,self._open_until-self.clock())
            return {'available':not self._closed and not busy and remaining==0,
                    'busy':busy,'cooldown_seconds':round(remaining,3)}

    def call_with_timeout(self, timeout, function, *args, **kwargs):
        """Use a distinct startup budget without bypassing single-flight isolation."""
        return self._call(timeout, False, function, *args, **kwargs)

    def call_with_admission(self, function, *args, **kwargs):
        """Allow one waiting caller within the unchanged source time budget.

        Inputs/results are never shared between queries. Admission time consumes
        the caller's budget; overflow fails immediately, with no executor queue.
        Other callers retain the original fail-fast behavior.
        """
        return self._call(self.timeout, True, function, *args, **kwargs)

    def _notify_finished(self, future):
        with self._changed:
            self._changed.notify_all()

    def _call(self, timeout, wait_for_slot, function, *args, **kwargs):
        if timeout <= 0:
            raise ValueError('Positive timeout required')
        deadline = self.clock() + timeout
        with self._changed:
            waiting = False
            try:
                while True:
                    if self._closed or self.clock() < self._open_until:
                        raise SourceUnavailable('Source is cooling down')
                    busy = self._future is not None and (not self._caller_finished or not self._future.done())
                    if not busy:
                        break
                    if not wait_for_slot or (not waiting and self._waiters >= 1):
                        raise SourceUnavailable('Source already has a retrieval in flight')
                    if not waiting:
                        self._waiters += 1
                        waiting = True
                    remaining = deadline - self.clock()
                    if remaining <= 0:
                        # No task started: do not open the dependency circuit.
                        raise SourceUnavailable('Retrieval exceeded its source time budget')
                    self._changed.wait(remaining)
                if wait_for_slot and self.clock() >= deadline:
                    raise SourceUnavailable('Retrieval exceeded its source time budget')
            finally:
                if waiting:
                    self._waiters -= 1
            context = copy_context()
            if wait_for_slot:
                def operation():
                    return function(*args, **kwargs), self.clock()
                future = self._pool.submit(context.run, operation)
            else:
                future = self._pool.submit(context.run, function, *args, **kwargs)
            self._future = future
            self._caller_finished = False
        # Register outside the lock: a completed Future invokes callbacks inline.
        future.add_done_callback(self._notify_finished)
        try:
            result = future.result(timeout=max(0., deadline - self.clock()) if wait_for_slot else timeout)
            if wait_for_slot:
                result, completed_at = result
                if completed_at > deadline:
                    raise FutureTimeout()
        except FutureTimeout:
            with self._lock:
                self._open_until = self.clock() + self.cooldown
            raise SourceUnavailable('Retrieval exceeded its source time budget') from None
        except Exception:
            with self._lock:
                self._open_until = self.clock() + self.cooldown
            raise
        else:
            with self._lock:
                self._open_until = 0
            return result
        finally:
            with self._changed:
                if self._future is future:
                    self._caller_finished = True
                self._changed.notify_all()

    def close(self):
        with self._changed:
            self._closed = True
            self._changed.notify_all()
        self._pool.shutdown(wait=False, cancel_futures=True)


@dataclass
class _SharedRead:
    future: object
    deadline: float
    failed: bool = False


class SharedReadGate(SourceGate):
    """Share only an unfinished, identical read; never cache completed results.

    All readers inherit the original deadline. Late work occupies the single
    worker until it finishes, but cannot be returned or spawn queued retries.
    Each caller receives its own mutable snapshot.
    """

    def __init__(self, name, timeout=3, cooldown=15, clock=time.monotonic):
        super().__init__(name, timeout, cooldown, clock)
        self._read = None

    def availability(self):
        with self._lock:
            busy = self._future is not None and not self._future.done()
            remaining = max(0., self._open_until - self.clock())
            return {'available': not self._closed and not busy and remaining == 0,
                    'busy': busy, 'cooldown_seconds': round(remaining, 3)}

    def _fail_read(self, read):
        with self._lock:
            if not read.failed:
                read.failed = True
                if self._read is read:
                    self._open_until = self.clock() + self.cooldown

    def call_with_timeout(self, timeout, function, *args, **kwargs):
        if timeout <= 0:
            raise ValueError('Positive timeout required')
        with self._lock:
            now = self.clock()
            if self._closed or now < self._open_until:
                raise SourceUnavailable('Source is cooling down')
            read = self._read
            if read is not None and not read.future.done():
                if read.failed:
                    raise SourceUnavailable('Source already has a retrieval in flight')
                if now >= read.deadline:
                    read.failed = True
                    self._open_until = now + self.cooldown
                    raise SourceUnavailable('Retrieval exceeded its source time budget')
            else:
                # A new caller may observe failure before the original waiter.
                # Apply cooldown once rather than silently starting another read.
                if read is not None and not read.failed and read.future.exception() is not None:
                    read.failed = True
                    self._open_until = now + self.cooldown
                    raise read.future.exception()
                context = copy_context()
                def read_once():
                    return function(*args, **kwargs), self.clock()
                future = self._pool.submit(context.run, read_once)
                read = self._read = _SharedRead(future, now + timeout)
                self._future = future
        try:
            result, completed_at = read.future.result(timeout=max(0., read.deadline - self.clock()))
        except FutureTimeout:
            self._fail_read(read)
            raise SourceUnavailable('Retrieval exceeded its source time budget') from None
        except Exception:
            self._fail_read(read)
            raise
        if completed_at > read.deadline:
            self._fail_read(read)
        with self._lock:
            if read.failed:
                raise SourceUnavailable('Retrieval exceeded its source time budget')
        return deepcopy(result)
