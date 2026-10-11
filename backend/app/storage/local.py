"""Filesystem storage backend (default).

Writes are atomic: data goes to a temporary file in the destination directory, is fsync'ed and then
moved into place with ``os.replace``. On Windows ``os.replace``/``unlink`` can fail transiently while
another thread streams the file, so both are retried briefly.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

from app.core.errors import NotFound
from app.core.security import build_signed_url
from app.storage.base import guess_content_type, validate_key

log = logging.getLogger(__name__)

_RETRIES = 20
_RETRY_SLEEP = 0.05
_TMP_PREFIX = ".tmp-"


def _retry(fn, *args):  # type: ignore[no-untyped-def]
    for attempt in range(_RETRIES):
        try:
            return fn(*args)
        except PermissionError:
            if attempt == _RETRIES - 1:
                raise
            time.sleep(_RETRY_SLEEP * (attempt + 1))
    return None  # pragma: no cover


class LocalStorage:
    """Stores objects as files below *root* (``STORAGE_DIR``)."""

    backend = "local"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # -- helpers -------------------------------------------------------------------------------
    def _path(self, key: str) -> Path:
        validate_key(key)
        # Pure string normalisation (no filesystem access: resolve() is racy on Windows while a file is
        # being replaced). Validated keys cannot escape the root; this is defence in depth.
        root = os.path.normpath(str(self.root))
        joined = os.path.normpath(os.path.join(root, *key.split("/")))
        if os.path.commonpath([root, joined]) != root:
            from app.storage.base import InvalidStorageKey

            raise InvalidStorageKey(key)
        return Path(joined)

    # -- protocol ------------------------------------------------------------------------------
    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("storage.put expects bytes")
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=_TMP_PREFIX, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            _retry(os.replace, tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return path.read_bytes()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise NotFound("files.not_found") from None
        except PermissionError:
            if path.is_dir():
                raise NotFound("files.not_found") from None
            raise

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            _retry(path.unlink, True)
        except IsADirectoryError:  # pragma: no cover - keys never name directories
            pass

    def local_path(self, key: str) -> Path | None:
        path = self._path(key)
        return path if path.is_file() else None

    def url(self, key: str, ttl: int | None = None, download_name: str | None = None) -> str:
        validate_key(key)
        return build_signed_url(key, ttl, download_name)

    # -- extras --------------------------------------------------------------------------------
    def absolute_url(self, key: str, ttl: int | None = None, download_name: str | None = None) -> str:
        """Signed absolute URL (``PUBLIC_BASE_URL`` + ``/files/…``) for PDFs/QR codes."""
        validate_key(key)
        return build_signed_url(key, ttl, download_name, absolute=True)

    def size(self, key: str) -> int | None:
        path = self.local_path(key)
        return path.stat().st_size if path else None

    def content_type(self, key: str) -> str:
        path = self.local_path(key)
        head = None
        if path is not None:
            with path.open("rb") as fh:
                head = fh.read(16)
        return guess_content_type(key, head)

    def delete_prefix(self, prefix: str) -> int:
        """Delete every object under *prefix* (e.g. ``orgs/{org}/venues/{venue}``); returns the file count."""
        validate_key(prefix.rstrip("/"))
        base = self._path(prefix.rstrip("/"))
        if base.is_file():
            self.delete(prefix.rstrip("/"))
            return 1
        if not base.is_dir():
            return 0
        count = sum(1 for p in base.rglob("*") if p.is_file() and not p.name.startswith(_TMP_PREFIX))
        shutil.rmtree(base, ignore_errors=True)
        return count

    def list_keys(self, prefix: str = "") -> list[str]:
        """Keys below *prefix* (sorted). Intended for maintenance tasks and tests."""
        base = self._path(prefix.rstrip("/")) if prefix else self.root
        if not base.exists():
            return []
        if base.is_file():
            return [prefix.rstrip("/")]
        keys = [
            p.relative_to(self.root).as_posix()
            for p in base.rglob("*")
            if p.is_file() and not p.name.startswith(_TMP_PREFIX)
        ]
        return sorted(keys)


__all__ = ["LocalStorage"]
