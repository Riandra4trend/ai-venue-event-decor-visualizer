from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"
EMAIL_MASK = "[EMAIL]"
PHONE_MASK = "[PHONE]"
MAX_DEPTH = 6

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy_authorization",
        "cookie",
        "set_cookie",
        "password",
        "token",
        "access_token",
        "refresh_token",
        "share_token",
        "voter_token",
        "share_session",
        "secret",
        "secret_key",
        "access_key",
        "private_key",
        "sig",
        "signature",
        "api_key",
        "apikey",
        "credentials",
    }
)
SENSITIVE_SUFFIXES: tuple[str, ...] = (
    "_password",
    "_token",
    "_secret",
    "_api_key",
    "_access_key",
    "_secret_key",
    "_private_key",
    "_credentials",
)

_KEY_NAMES = (
    r"[\w-]*?(?:token|password|passwd|secret|api[_-]?key|access[_-]?key|sig|signature|share[_-]session"
    r"|authorization|cookie|credentials)"
)
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@'\"]+(?::[^/\s@'\"]*)?@")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*")
_QUOTED_PAIR = re.compile(rf"(?i)([\"']{_KEY_NAMES}[\"']\s*:\s*)([\"'])(?:(?!\2).)*\2")
_HEADER_PAIR = re.compile(rf"(?im)\b({_KEY_NAMES}\s*:\s+)(?:(?:bearer|basic)\s+)?(?![\[\"'])[^\s,;]+")
_ASSIGNMENT = re.compile(rf"(?i)(?<![\w-])({_KEY_NAMES}=)[^&\s\"',;)\[\]}}]+")
_SHARE_SEGMENT = re.compile(r"(/share/)(?!\{)[^/?#\s\"']+")
_SQL_PARAMETERS = re.compile(r"(?m)^\[parameters: .*$")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w+.])(?:\+\d[\d\s().-]{7,18}\d|0\d{2,4}[\s.-]?\d{3,4}[\s.-]?\d{3,5})(?![\w.])")


def is_sensitive_key(key: object) -> bool:
    name = str(key).strip().lower().replace("-", "_")
    return name in SENSITIVE_KEYS or name.endswith(SENSITIVE_SUFFIXES)


def redact_url(url: str) -> str:
    return _URL_CREDENTIALS.sub(rf"\1{REDACTED}@", url)


def redact_text(text: str) -> str:
    if not text:
        return text
    out = redact_url(text)
    out = _QUOTED_PAIR.sub(rf"\1\2{REDACTED}\2", out)
    out = _HEADER_PAIR.sub(rf"\1{REDACTED}", out)
    out = _BEARER.sub(rf"\1 {REDACTED}", out)
    out = _JWT.sub(REDACTED, out)
    out = _ASSIGNMENT.sub(rf"\1{REDACTED}", out)
    out = _SHARE_SEGMENT.sub(rf"\1{REDACTED}", out)
    out = _SQL_PARAMETERS.sub(f"[parameters: {REDACTED}]", out)
    out = _EMAIL.sub(EMAIL_MASK, out)
    return _PHONE.sub(PHONE_MASK, out)


def redact_value(value: Any, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if is_sensitive_key(key) else redact_value(item, depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact_value(item, depth + 1) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(str(value))


__all__ = [
    "EMAIL_MASK",
    "PHONE_MASK",
    "REDACTED",
    "SENSITIVE_KEYS",
    "is_sensitive_key",
    "redact_text",
    "redact_url",
    "redact_value",
]
