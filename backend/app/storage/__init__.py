"""Blob storage (ARCHITECTURE §2.7).

``get_storage()`` returns the backend configured by ``STORAGE_BACKEND`` (``local`` → :class:`LocalStorage`
under ``STORAGE_DIR``; ``s3`` → :class:`S3Storage`). Instances are cached per configuration, so tests that
change ``STORAGE_DIR`` + ``reset_settings()`` automatically get a fresh backend.

    storage = get_storage()
    storage.put(key, png_bytes, "image/png")
    url = storage.url(key)                       # signed relative URL for API responses
"""

from __future__ import annotations

import threading

from app.core.config import get_settings
from app.storage.base import (
    InvalidStorageKey,
    Storage,
    guess_content_type,
    is_valid_key,
    join_key,
    validate_key,
)
from app.storage.local import LocalStorage

_cache: dict[tuple[object, ...], Storage] = {}
_lock = threading.Lock()


def get_storage() -> Storage:
    """The configured storage backend (cached per configuration)."""
    settings = get_settings()
    if settings.STORAGE_BACKEND == "s3":
        cache_key: tuple[object, ...] = (
            "s3",
            settings.S3_BUCKET,
            settings.S3_REGION,
            settings.S3_ENDPOINT_URL,
            settings.S3_ACCESS_KEY,
        )
    else:
        cache_key = ("local", str(settings.STORAGE_DIR))
    storage = _cache.get(cache_key)
    if storage is not None:
        return storage
    with _lock:
        storage = _cache.get(cache_key)
        if storage is None:
            if cache_key[0] == "s3":
                from app.storage.s3 import S3Storage

                storage = S3Storage(
                    settings.S3_BUCKET,
                    region=settings.S3_REGION,
                    endpoint_url=settings.S3_ENDPOINT_URL,
                    access_key=settings.S3_ACCESS_KEY,
                    secret_key=settings.S3_SECRET_KEY,
                )
            else:
                storage = LocalStorage(settings.STORAGE_DIR)
            _cache[cache_key] = storage
    return storage


def reset_storage() -> None:
    """Forget cached backends (tests)."""
    with _lock:
        _cache.clear()


__all__ = [
    "InvalidStorageKey",
    "LocalStorage",
    "Storage",
    "get_storage",
    "guess_content_type",
    "is_valid_key",
    "join_key",
    "reset_storage",
    "validate_key",
]
