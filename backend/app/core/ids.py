"""Identifier and token helpers.

* ``new_id()`` – primary keys: ``uuid4().hex`` (32 lower-case hex chars).
* ``new_token(n)`` – opaque URL-safe secrets (refresh tokens, share tokens, voter tokens).
* ``slugify(text)`` – ASCII slugs for organizations, theme keys, … (handles Indonesian/accents).
"""

from __future__ import annotations

import re
import secrets
import unicodedata
import uuid

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SLUG_INVALID = re.compile(r"[^a-z0-9]+")


def new_id() -> str:
    """Return a new random primary key (``uuid4().hex``)."""
    return uuid.uuid4().hex


def is_id(value: object) -> bool:
    """True when *value* looks like an id produced by :func:`new_id`."""
    return isinstance(value, str) and bool(_ID_RE.match(value))


def new_token(nbytes: int = 32) -> str:
    """Return a cryptographically secure URL-safe token.

    ``nbytes=32`` yields 43 characters (≥ 32 url-safe chars as required for share tokens).
    """
    if nbytes < 16:
        raise ValueError("tokens must carry at least 16 bytes of entropy")
    return secrets.token_urlsafe(nbytes)


def new_numeric_code(digits: int = 6) -> str:
    """Return a random zero-padded numeric code (e.g. temporary PINs)."""
    if digits < 1:
        raise ValueError("digits must be >= 1")
    return f"{secrets.randbelow(10**digits):0{digits}d}"


def slugify(text: str | None, *, max_length: int = 60, fallback: str = "item") -> str:
    """Convert *text* to a lower-case ASCII slug (``"Ballroom Melati – Jakarta"`` → ``"ballroom-melati-jakarta"``).

    Accents are folded (``"Café"`` → ``"cafe"``); characters without an ASCII equivalent are dropped.
    Returns *fallback* when nothing usable remains.
    """
    if not text:
        return fallback
    normalized = unicodedata.normalize("NFKD", str(text))
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = _SLUG_INVALID.sub("-", ascii_text).strip("-")
    if max_length > 0 and len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    return slug or fallback
