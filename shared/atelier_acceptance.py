"""Temporary single-worker acceptance, independent of the global generation gate.

No auto-initialization/reset. The operator supplies a dedicated persistent directory
and a one-time state file. Only random run/lease IDs, times and counters go on disk.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

PREFIX = 'LUMIERE_ATELIER_ACCEPTANCE_'
MAX_ATTEMPTS = 4
MAX_WINDOW = 900


class AdmissionDenied(RuntimeError):
    def __init__(self):
        super().__init__('Controlled Atelier acceptance is closed or busy')


def scope_tag(token, customer_id, session_binding):
    """Internal attestation, derived only after normal customer/session validation."""
    if not token or not re.fullmatch(r'[0-9a-f]{64}', session_binding):
        return ''
    message = f'atelier-acceptance-v1:{int(customer_id)}:{session_binding}'.encode()
    return hmac.new(token.encode(), message, hashlib.sha256).hexdigest()


class PipelineLatch:
    """Business crash/network-failure latch, retained in its writable layer.

    Created before scoped work, removed only after successful AI acknowledgement.
    Never remove on failure. A restart cannot turn an ambiguous outcome into a retry.
    """
    def __init__(self, path='/tmp/lumiere-atelier-acceptance.pending'):
        self.path = Path(path)

    def _sync_directory(self):
        if os.name != 'nt':
            fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def begin(self):
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(b'closed-until-completed\n')
                stream.flush()
                os.fsync(stream.fileno())
            self._sync_directory()
        except OSError:
            raise AdmissionDenied() from None

    def complete(self):
        self.path.unlink()
        self._sync_directory()


class Admission:
    def __init__(self, directory='/atelier-acceptance', clock=time.time):
        self.directory, self.clock = Path(directory), clock
        self._mutex = threading.Lock()
        # A lease cannot be completed by a new process after a crash/restart.
        self._issued = set()

    def _configured(self, scope):
        expected = os.getenv(PREFIX + 'SCOPE', '').split(',')
        run = os.getenv(PREFIX + 'RUN', '')
        if (os.getenv(PREFIX + 'ENABLED') != '1' or
                not 1 <= len(expected) <= 4 or len(set(expected)) != len(expected) or
                any(not re.fullmatch(r'[0-9a-f]{64}', tag) for tag in expected) or
                not re.fullmatch(r'[0-9a-f]{32}', run) or
                not isinstance(scope, str) or not re.fullmatch(r'[0-9a-f]{64}', scope) or
                not any(hmac.compare_digest(tag, scope) for tag in expected)):
            raise AdmissionDenied()
        return run

    @contextmanager
    def _locked(self):
        if not self._mutex.acquire(blocking=False):
            raise AdmissionDenied()
        fd = None
        locked = False
        try:
            if not self.directory.is_dir() or self.directory.is_symlink():
                raise AdmissionDenied()
            path = self.directory / 'state.lock'
            if path.is_symlink():
                raise AdmissionDenied()
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            if os.fstat(fd).st_size == 0:
                os.write(fd, b'0')
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
            yield
        except (OSError, ValueError, TypeError, KeyError):
            raise AdmissionDenied() from None
        finally:
            if fd is not None:
                if locked:
                    if os.name == 'nt':
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            self._mutex.release()

    def _write(self, state):
        data = json.dumps(state, separators=(',', ':'), allow_nan=False).encode()
        if len(data) > 512:
            raise AdmissionDenied()
        target = self.directory / 'state.next'
        # Exclusive creation also fails closed on a leftover interrupted write.
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(target, self.directory / 'state.json')
        if os.name != 'nt':
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _read(self, run):
        path = self.directory / 'state.json'
        if path.is_symlink() or path.stat().st_size > 512 or (self.directory / 'state.next').exists():
            raise AdmissionDenied()
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise AdmissionDenied()
                result[key] = value
            return result
        state = json.loads(path.read_bytes(), object_pairs_hook=unique)
        keys = {'v', 'run', 'created', 'expires', 'last_seen', 'used', 'pending', 'closed'}
        if (type(state) is not dict or set(state) != keys or
                state['v'] != 1 or state['run'] != run or
                any(type(state[k]) is not int for k in ('created', 'expires', 'last_seen', 'used')) or
                not 0 < state['expires'] - state['created'] <= MAX_WINDOW or
                not state['created'] <= state['last_seen'] <= state['expires'] or
                not 0 <= state['used'] <= MAX_ATTEMPTS or type(state['closed']) is not bool or
                (state['pending'] is not None and not re.fullmatch(r'[0-9a-f]{32}', state['pending'])) or
                (state['pending'] is not None and state['used'] == 0)):
            raise AdmissionDenied()
        now = int(self.clock())
        if (self.directory / 'KILL').exists() or now < state['last_seen'] or now >= state['expires']:
            state['closed'] = True
            self._write(state)
        if state['closed']:
            raise AdmissionDenied()
        state['last_seen'] = now
        return state

    def available(self, scope):
        try:
            run = self._configured(scope)
            with self._locked():
                state = self._read(run)
                self._write(state)
                return state['used'] < MAX_ATTEMPTS and state['pending'] is None
        except AdmissionDenied:
            return False

    def begin(self, scope):
        run = self._configured(scope)
        with self._locked():
            state = self._read(run)
            if state['pending'] is not None or state['used'] >= MAX_ATTEMPTS:
                raise AdmissionDenied()
            ticket = uuid.uuid4().hex
            state['used'] += 1
            state['pending'] = ticket
            self._write(state)  # Durable BEFORE any provider call, including failures.
            self._issued.add(ticket)
            return ticket

    def finish(self, scope, ticket, accepted):
        run = self._configured(scope)
        with self._locked():
            state = self._read(run)
            if accepted:
                if ticket not in self._issued or state['pending'] != ticket:
                    raise AdmissionDenied()
                state['pending'] = None
                state['closed'] = state['used'] >= MAX_ATTEMPTS
            else:
                # Failure before inference (e.g. freshness/retrieval) also closes.
                state['closed'] = True
            self._write(state)
            self._issued.discard(ticket)
