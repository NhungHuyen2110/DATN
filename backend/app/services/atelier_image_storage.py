"""Business-only opaque immutable blobs and write-ahead artifact receipts.

Production root must be an operator-configured persistent private mount/host
directory. No runtime volume creation or container-writable-layer default.
Receipts survive DB failures; recovery reports candidates, never deletes images.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4
from shared.atelier_image import ImageError, MAX_BYTES

KEY = re.compile(r'^[0-9a-f]{32}\.image$')
WEB_ROOTS = (Path('/srv/frontend'), Path('/usr/share/nginx/html'), Path('/var/www'),
             Path(__file__).resolve().parents[3] / 'frontend')


def new_key():
    return uuid4().hex + '.image'


def _not_link(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ImageError('storage_symlink_or_reparse')
    return info


class PrivateImages:
    def __init__(self, root, *, persistent=False):
        self.root = Path(root)
        if not persistent or not self.root.is_absolute():
            raise ImageError('persistent_private_storage_required')
        self._check_root()

    def _check_root(self):
        for path in (*reversed(self.root.parents), self.root):
            _not_link(path)
        info = _not_link(self.root)
        if not stat.S_ISDIR(info.st_mode):
            raise ImageError('storage_root_not_directory')
        real = self.root.resolve(strict=True)
        if any(real == web.resolve() or web.resolve() in real.parents for web in WEB_ROOTS):
            raise ImageError('storage_inside_webroot')
        if os.name == 'posix' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
            raise ImageError('storage_root_permissions')

    def _name(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ImageError('invalid_storage_key')
        return key

    def _open(self, name, flags):
        self._check_root()
        flags |= getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        if os.open in os.supports_dir_fd:
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                return os.open(name, flags, 0o600, dir_fd=directory)
            finally:
                os.close(directory)
        # Windows: controlled root ACL is a deployment prerequisite. Reject
        # reparse points and verify the opened inode against lstat before use.
        path = self.root / name
        if path.exists() or path.is_symlink():
            _not_link(path)
        fd = os.open(path, flags, 0o600)
        try:
            info = _not_link(path)
            if not os.path.samestat(info, os.fstat(fd)):
                raise ImageError('storage_file_race')
            self._check_root()
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _sync(self):
        if os.name == 'posix':
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _atomic(self, name, data):
        # Both destination names are server-generated. link() publishes the
        # completed inode atomically and refuses any existing destination.
        temp = uuid4().hex + '.partial'
        fd = self._open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
            self._check_root()
            if os.link in os.supports_dir_fd:
                directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                    os.unlink(temp, dir_fd=directory)
                finally:
                    os.close(directory)
            else:
                os.link(self.root / temp, self.root / name)
                (self.root / temp).unlink()
            self._sync()
        except BaseException:
            # Retain partial files on uncertain write/fsync failure for recovery.
            raise

    def put(self, key, raw, run_id, *, metadata=None):
        name = self._name(key)
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
            raise ImageError('storage_size')
        # A durable receipt exists before blob publication or DB finalization.
        receipt = json.dumps({'run_id': str(run_id), 'key': key, 'bytes': len(raw),
                              'sha256': hashlib.sha256(raw).hexdigest(),
                              'metadata':metadata}, separators=(',', ':')).encode()
        try:
            self._atomic(name + '.receipt', receipt)
            self._atomic(name, raw)
        except (OSError, ImageError):
            raise ImageError('storage_write_failed') from None

    def read(self, key, expected_sha256, expected_bytes):
        name = self._name(key)
        if type(expected_bytes) is not int or not 0 < expected_bytes <= MAX_BYTES:
            raise ImageError('storage_size')
        try:
            fd = self._open(name, os.O_RDONLY)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != expected_bytes:
                    raise ImageError('storage_file_invalid')
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) != expected_bytes or hashlib.sha256(raw).hexdigest() != expected_sha256:
                raise ImageError('storage_integrity')
            return raw
        except OSError:
            raise ImageError('stored_artifact_unavailable') from None

    def recovery_candidates(self, limit=100):
        """Bounded inventory; caller reconciles with DB without delete/refund."""
        self._check_root()
        result = []
        with os.scandir(self.root) as entries:
            for entry in entries:
                if entry.name.endswith(('.receipt', '.partial')) and not entry.is_symlink():
                    result.append(entry.name)
                    if len(result) >= min(max(limit, 1), 100):
                        break
        return result


def configured():
    root = os.getenv('LUMIERE_ATELIER_IMAGE_STORAGE_ROOT')
    if not root or os.getenv('LUMIERE_ATELIER_IMAGE_STORAGE_PERSISTENT') != 'true':
        raise ImageError('persistent_private_storage_required')
    return PrivateImages(root, persistent=True)
