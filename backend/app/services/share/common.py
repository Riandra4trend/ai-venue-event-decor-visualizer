"""Shared helpers of the client share package (B7): constants, text cleaning, signed URLs, small lookups.

* :data:`VISIBLE_SCENE_STATUSES` – the only scene statuses a client ever sees through a share link.
* :func:`clean_text` – strips control / bidi-override characters from client-supplied text.
* :class:`UrlSigner` – signed storage URLs whose lifetime covers a whole share session (12 h) and whose
  expiry is rounded up to the hour, so the same image keeps the same URL (browser-cacheable) for an hour.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from app.core.config import get_settings
from app.core.deps import SHARE_SESSION_TTL_SEC
from app.core.enums import SceneStatus
from app.core.errors import AppError
from app.core.timeutil import unix_now
from app.storage import get_storage

log = logging.getLogger(__name__)

#: Scene statuses exposed to clients (draft / internal_review / archived are never exposed).
VISIBLE_SCENE_STATUSES: tuple[str, ...] = (
    SceneStatus.client_visible.value,
    SceneStatus.client_selected.value,
    SceneStatus.approved.value,
)
MAX_VOTERS_PER_LINK = 50
PIN_MAX_ATTEMPTS = 5
PIN_LOCK_MINUTES = 15
#: ``last_accessed_at`` / ``access_count`` / ``Voter.last_seen_at`` are written at most this often.
ACCESS_TOUCH_INTERVAL_SEC = 60
DEFAULT_LINK_DAYS = 30
MAX_LINK_DAYS = 365
#: Signed URLs on share pages expire on a whole hour (identical URLs → browser cache hits).
URL_TTL_BUCKET_SEC = 3600
VERSION_MESSAGE_EXCERPT = 160

# Embedding / override / isolate controls and the BOM: invisible and usable for text spoofing.
_STRIPPED_CODEPOINTS = frozenset({0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, 0xFEFF})
_MAX_CLEAN_INPUT = 50_000


def clean_text(value: str, *, multiline: bool = True) -> str:
    """Normalise client text: NFC, ``\\r\\n`` → ``\\n``, control and bidi-override characters removed, trimmed.

    ``multiline=False`` (names, labels) collapses every whitespace run into one space. Multi-line text keeps
    line breaks (at most one blank line in a row) and turns tabs into spaces. Emoji joiners are kept.
    """
    if not isinstance(value, str):
        return value
    if len(value) > _MAX_CLEAN_INPUT:  # far over every limit: leave it to the length validation
        return value
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace(" ", "\n").replace(" ", "\n")
    text = unicodedata.normalize("NFC", text)
    if multiline:
        text = text.replace("\t", " ")
    else:
        text = re.sub(r"\s+", " ", text)
    kept = []
    for ch in text:
        if ch == "\n":
            kept.append(ch)
            continue
        if ord(ch) in _STRIPPED_CODEPOINTS or unicodedata.category(ch) in ("Cc", "Cs"):
            continue
        kept.append(ch)
    text = "".join(kept)
    if multiline:
        text = "\n".join(line.rstrip() for line in text.split("\n"))
        text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_single_line(value: Any) -> Any:
    """Pydantic ``BeforeValidator`` for names / labels."""
    return clean_text(value, multiline=False) if isinstance(value, str) else value


def clean_multiline(value: Any) -> Any:
    """Pydantic ``BeforeValidator`` for comment bodies / notes."""
    return clean_text(value, multiline=True) if isinstance(value, str) else value


def clean_optional_line(value: Any) -> Any:
    """Like :func:`clean_single_line`, but blank strings become ``None``."""
    if isinstance(value, str):
        cleaned = clean_text(value, multiline=False)
        return cleaned or None
    return value


def clean_optional_text(value: Any) -> Any:
    """Like :func:`clean_multiline`, but blank strings become ``None``."""
    if isinstance(value, str):
        cleaned = clean_text(value, multiline=True)
        return cleaned or None
    return value


def excerpt(text: str, limit: int = VERSION_MESSAGE_EXCERPT) -> str:
    """One-line excerpt of *text* (``…`` when shortened)."""
    line = re.sub(r"\s+", " ", text or "").strip()
    if len(line) <= limit:
        return line
    return line[: max(1, limit - 1)].rstrip() + "…"


def share_url_expiry(now: int | None = None) -> int:
    """Absolute expiry (unix seconds) for signed URLs on share pages.

    At least the share session lifetime (12 h) and ``SIGNED_URL_TTL_SEC`` from now, rounded up to a whole
    hour so every request within the same hour signs identical (browser-cacheable) URLs.
    """
    minimum = max(int(get_settings().SIGNED_URL_TTL_SEC), SHARE_SESSION_TTL_SEC)
    current = unix_now() if now is None else int(now)
    return -(-(current + minimum) // URL_TTL_BUCKET_SEC) * URL_TTL_BUCKET_SEC


def share_url_ttl(now: int | None = None) -> int:
    """Seconds from *now* until :func:`share_url_expiry`."""
    current = unix_now() if now is None else int(now)
    return share_url_expiry(current) - current


class UrlSigner:
    """Signs storage keys for one response, all expiring at the same whole hour (see :func:`share_url_expiry`).

    The storage API takes a TTL, so the TTL is derived right before each signature (the clock may tick while a
    response is built).
    """

    def __init__(self, expires_at: int | None = None) -> None:
        self._storage = get_storage()
        self.expires_at = share_url_expiry() if expires_at is None else int(expires_at)

    def __call__(self, key: str | None, download_name: str | None = None) -> str | None:
        if not key:
            return None
        try:
            ttl = max(1, self.expires_at - unix_now())
            return self._storage.url(key, ttl=ttl, download_name=download_name)
        except AppError:  # invalid stored key: never break a share page
            log.warning("cannot sign storage key for share page", exc_info=True)
            return None


def localized(value: Any, locale: str) -> str | None:
    """Text of an ``{en, id}`` JSON value in *locale* (falls back to the other language)."""
    if isinstance(value, str):
        return value or None
    if not isinstance(value, Mapping):
        return None
    primary = value.get(locale)
    other = value.get("en" if locale == "id" else "id")
    for candidate in (primary, other, *value.values()):
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return None


def string_ids(values: Iterable[Any] | None) -> list[str]:
    """Distinct string ids (order kept) from a JSON list; non-strings are dropped."""
    seen: dict[str, None] = {}
    for value in values or ():
        if isinstance(value, str) and value:
            seen.setdefault(value, None)
    return list(seen)


def area_previews(data: Any) -> dict[str, str]:
    """``{photo_id: image_id}`` from ``Scene.data.area_previews`` (§4.13); malformed entries are ignored."""
    if not isinstance(data, Mapping):
        return {}
    raw = data.get("area_previews")
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for photo_id, entry in raw.items():
        image_id = entry.get("image_id") if isinstance(entry, Mapping) else entry if isinstance(entry, str) else None
        if isinstance(photo_id, str) and isinstance(image_id, str) and image_id:
            out[photo_id] = image_id
    return out


def scene_palette(data: Any, theme_palette: Any = None) -> list[str]:
    """Scene palette hex list (``Scene.data.palette``), else the theme's palette hexes."""
    from app.imaging.color import normalize_hex

    def _hexes(items: Any) -> list[str]:
        out: list[str] = []
        for item in items or []:
            value = item.get("hex") if isinstance(item, Mapping) else item
            try:
                hex_value = normalize_hex(value)
            except (ValueError, TypeError):
                continue
            if hex_value not in out:
                out.append(hex_value)
        return out

    palette = _hexes(data.get("palette") if isinstance(data, Mapping) else None)
    return palette or _hexes(theme_palette)


__all__ = [
    "ACCESS_TOUCH_INTERVAL_SEC",
    "DEFAULT_LINK_DAYS",
    "MAX_LINK_DAYS",
    "MAX_VOTERS_PER_LINK",
    "PIN_LOCK_MINUTES",
    "PIN_MAX_ATTEMPTS",
    "URL_TTL_BUCKET_SEC",
    "VISIBLE_SCENE_STATUSES",
    "UrlSigner",
    "area_previews",
    "clean_multiline",
    "clean_optional_line",
    "clean_optional_text",
    "clean_single_line",
    "clean_text",
    "excerpt",
    "localized",
    "scene_palette",
    "share_url_expiry",
    "share_url_ttl",
    "string_ids",
]
