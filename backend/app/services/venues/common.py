"""Shared helpers of package B1: storage keys, upload size limits, signed URLs, small JSON utilities."""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import BadRequest, PayloadTooLarge
from app.storage import get_storage, join_key

log = logging.getLogger("app.venues")

#: Multipart framing + small form fields allowed on top of the file limit before ``Content-Length`` alone
#: proves the upload is too large.
MULTIPART_SLACK_BYTES = 64 * 1024
#: Permission documents (DV-FR-74).
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
#: Venue twins (GLB).
MAX_TWIN_BYTES = 100 * 1024 * 1024
#: Short side of stored photo thumbnails.
THUMB_MAX_SIDE = 384


def max_photo_bytes() -> int:
    """Per-file photo limit (``MAX_UPLOAD_MB``)."""
    return get_settings().max_upload_bytes


def _mb(max_bytes: int) -> int | float:
    value = max_bytes / (1024 * 1024)
    return int(value) if value == int(value) else round(value, 1)


def too_large(max_bytes: int, size: int | None = None) -> PayloadTooLarge:
    """413 ``payload_too_large`` (foundation message ``{max_mb}``)."""
    details: dict[str, Any] = {"max_bytes": max_bytes}
    if size is not None:
        details["bytes"] = size
    return PayloadTooLarge("payload_too_large", params={"max_mb": _mb(max_bytes)}, details=details)


def check_content_length(header_value: str | None, max_bytes: int) -> None:
    """Reject a request early when its declared ``Content-Length`` proves the file exceeds *max_bytes*."""
    if not header_value:
        return
    value = header_value.strip()
    if not value.isdigit():
        return
    if int(value) > max_bytes + MULTIPART_SLACK_BYTES:
        raise too_large(max_bytes, int(value))


def read_upload(upload: Any, max_bytes: int) -> bytes:
    """Read an ``UploadFile`` (or file-like) completely, at most *max_bytes* (413 beyond, 400 when absent)."""
    if upload is None:
        raise BadRequest("venue.upload_missing")
    fh = getattr(upload, "file", upload)
    try:
        fh.seek(0)
    except (AttributeError, OSError):
        pass
    data = fh.read(max_bytes + 1)
    if isinstance(data, str):  # pragma: no cover - text streams are never passed by FastAPI
        data = data.encode("utf-8")
    if len(data) > max_bytes:
        raise too_large(max_bytes)
    return bytes(data)


# ---------------------------------------------------------------------------------------------
# storage keys (ARCHITECTURE §2.7)
# ---------------------------------------------------------------------------------------------
def venue_key(org_id: str, venue_id: str, *parts: str) -> str:
    """``orgs/{org_id}/venues/{venue_id}/...``."""
    return join_key("orgs", org_id, "venues", venue_id, *parts)


def photo_key(org_id: str, venue_id: str, photo_id: str, name: str) -> str:
    """``orgs/{uploader_org}/venues/{venue_id}/photos/{photo_id}/{name}``."""
    return venue_key(org_id, venue_id, "photos", photo_id, name)


def signed_url(key: str | None, *, download_name: str | None = None) -> str | None:
    """Signed relative URL for *key* (``None`` when there is no key or it cannot be signed)."""
    if not key:
        return None
    try:
        return get_storage().url(key, download_name=download_name)
    except Exception:  # an invalid legacy key must never break a response
        log.warning("cannot sign storage key %r", key, exc_info=True)
        return None


def delete_keys(keys: Iterable[str | None]) -> None:
    """Best-effort deletion of stored objects (idempotent)."""
    storage = get_storage()
    for key in keys:
        if not key:
            continue
        try:
            storage.delete(key)
        except Exception:  # noqa: BLE001 - cleanup must never mask the real outcome
            log.warning("could not delete storage key %s", key, exc_info=True)


# ---------------------------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------------------------
def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def float_list(value: Any, length: int, default: Iterable[float]) -> list[float]:
    """A stored JSON vector as ``list[float]`` of *length* (falls back to *default* when malformed)."""
    if isinstance(value, (list, tuple)) and len(value) == length:
        try:
            out = [float(v) for v in value]
        except (TypeError, ValueError):
            out = []
        if len(out) == length and all(math.isfinite(v) for v in out):
            return out
    return [float(v) for v in default]


def count(db: Session, stmt: Select[Any]) -> int:
    """``SELECT count(*)`` of an arbitrary select."""
    return int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)



__all__ = [
    "MAX_DOCUMENT_BYTES",
    "MAX_TWIN_BYTES",
    "MULTIPART_SLACK_BYTES",
    "THUMB_MAX_SIDE",
    "check_content_length",
    "count",
    "delete_keys",
    "escape_like",
    "float_list",
    "max_photo_bytes",
    "photo_key",
    "read_upload",
    "signed_url",
    "too_large",
    "venue_key",
]
