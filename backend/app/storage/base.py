"""Storage protocol, key validation and content-type helpers (ARCHITECTURE §2.7).

Keys match ``^[A-Za-z0-9][A-Za-z0-9/_\\-.]*$``, contain no ``..`` and no ``//``, do not end with ``/`` and
are at most 512 characters. Segments must not start or end with ``.`` (no hidden files; the local
backend uses ``.tmp-*`` names for atomic writes) or be Windows device names (``CON``, ``NUL``, ``COM1`` …)
so that local storage behaves identically on every OS.

Key layout::

    orgs/{org_id}/venues/{venue_id}/photos/{photo_id}/{name}
    orgs/{org_id}/venues/{venue_id}/photos/{photo_id}/zones/{zone_id}.png
    orgs/{org_id}/assets/{asset_id}/...
    orgs/{org_id}/previews/{image_id}/...
    orgs/{org_id}/events/{event_id}/...
    orgs/{org_id}/quotes/{quote_id}/...

API responses expose signed URLs (``storage.url(key)``), never raw keys.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.core.errors import BadRequest

KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_\-.]*$")
MAX_KEY_LENGTH = 512
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

_EXTRA_TYPES = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".usdz": "model/vnd.usdz+zip",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".avif": "image/avif",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    ".json": "application/json",
    ".npy": "application/octet-stream",
    ".bin": "application/octet-stream",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}


class InvalidStorageKey(BadRequest):
    """Raised for keys that violate the key rules (renders as 400 ``files.invalid_key``)."""

    def __init__(self, key: object) -> None:
        super().__init__("files.invalid_key", details={"key": str(key)[:200]})


def is_valid_key(key: object) -> bool:
    """True when *key* satisfies every key rule."""
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_LENGTH:
        return False
    if not KEY_RE.match(key) or ".." in key or "//" in key or key.endswith("/"):
        return False
    for segment in key.split("/"):
        if not segment or segment.startswith(".") or segment.endswith("."):
            return False
        if segment.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
            return False
    return True


def validate_key(key: object) -> str:
    """Return *key* unchanged or raise :class:`InvalidStorageKey`."""
    if not is_valid_key(key):
        raise InvalidStorageKey(key)
    return key  # type: ignore[return-value]


def join_key(*parts: str) -> str:
    """Join key segments with ``/`` and validate (``join_key("orgs", org_id, "assets", name)``)."""
    key = "/".join(str(p).strip("/") for p in parts if p is not None and str(p).strip("/"))
    return validate_key(key)


def guess_content_type(key: str, head: bytes | None = None) -> str:
    """Content type from the key's extension, else sniffed from the first bytes, else octet-stream."""
    suffix = Path(key).suffix.lower()
    if suffix in _EXTRA_TYPES:
        return _EXTRA_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(key)
    if guessed:
        return guessed
    if head:
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if head.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
        if head.startswith(b"glTF"):
            return "model/gltf-binary"
        if head.startswith(b"%PDF"):
            return "application/pdf"
    return "application/octet-stream"


@runtime_checkable
class Storage(Protocol):
    """Blob storage used for every binary artefact."""

    def put(self, key: str, data: bytes, content_type: str) -> None:
        """Store *data* under *key* (atomic replace)."""
        ...

    def get(self, key: str) -> bytes:
        """Return the bytes of *key*; raises ``NotFound("files.not_found")`` when missing."""
        ...

    def exists(self, key: str) -> bool:
        ...

    def delete(self, key: str) -> None:
        """Delete *key* (idempotent)."""
        ...

    def local_path(self, key: str) -> Path | None:
        """Filesystem path of an existing object (local backend), else ``None``."""
        ...

    def url(self, key: str, ttl: int | None = None, download_name: str | None = None) -> str:
        """Signed relative URL ``/files/{key}?exp=…&sig=…[&dl=…]``."""
        ...


__all__ = [
    "KEY_RE",
    "MAX_KEY_LENGTH",
    "InvalidStorageKey",
    "Storage",
    "guess_content_type",
    "is_valid_key",
    "join_key",
    "validate_key",
]
