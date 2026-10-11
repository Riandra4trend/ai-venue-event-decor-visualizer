"""Security primitives (ARCHITECTURE §2.6/§2.7).

* Passwords / PINs: argon2id via ``argon2-cffi`` (:func:`hash_password`, :func:`verify_password`).
  ``ENV=test`` uses cheap parameters so the test-suite stays fast; production uses the library defaults
  (RFC 9106 low-memory profile).
* Access tokens: JWT HS256 ``{sub: user_id, sid: refresh_token_id, typ: "access", iat, exp}``.
* Opaque tokens (refresh, share, voter): :func:`app.core.ids.new_token`, stored as sha256 hex
  (:func:`hash_token`).
* Generic short-lived signed tokens (e.g. share PIN sessions): :func:`create_signed_token` /
  :func:`decode_signed_token` – JWTs whose ``typ`` must match on decode.
* Signed file URLs: ``/files/{key}?exp={unix}&sig={b64url(hmac_sha256(SECRET_KEY, f"{key}|{exp}|{dl or ''}"))}``
  (+ ``&dl=<name>``); verification uses ``hmac.compare_digest``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings
from app.core.errors import ValidationFailed
from app.core.ids import new_token
from app.core.timeutil import utcnow

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 256
ACCESS_TOKEN_TYPE = "access"
JWT_ALGORITHM = "HS256"
_JWT_LEEWAY_SEC = 30

_hashers: dict[bool, PasswordHasher] = {}
_hasher_lock = threading.Lock()


# ---------------------------------------------------------------------------------------------
# passwords
# ---------------------------------------------------------------------------------------------
def _hasher() -> PasswordHasher:
    cheap = get_settings().is_test
    hasher = _hashers.get(cheap)
    if hasher is None:
        with _hasher_lock:
            hasher = _hashers.get(cheap)
            if hasher is None:
                hasher = (
                    PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
                    if cheap
                    else PasswordHasher()
                )
                _hashers[cheap] = hasher
    return hasher


def validate_password(password: str) -> None:
    """Raise ``ValidationFailed`` (422) when *password* violates the policy (8–256 characters)."""
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        raise ValidationFailed("auth.password_too_short", params={"min_length": PASSWORD_MIN_LENGTH})
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValidationFailed("auth.password_too_long", params={"max_length": PASSWORD_MAX_LENGTH})


def hash_password(password: str) -> str:
    """argon2id hash of *password* (also used for share-link PINs)."""
    return _hasher().hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-time verification; ``False`` for wrong passwords and for malformed/missing hashes."""
    if not password_hash or not isinstance(password, str):
        return False
    try:
        return _hasher().verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """True when the hash was produced with outdated parameters."""
    try:
        return _hasher().check_needs_rehash(password_hash)
    except (InvalidHashError, ValueError):
        return True


_DUMMY_HASH: dict[bool, str] = {}


def dummy_verify(password: str) -> None:
    """Spend the same time as a real verification (login with an unknown email → no timing oracle)."""
    cheap = get_settings().is_test
    dummy = _DUMMY_HASH.get(cheap)
    if dummy is None:
        dummy = _DUMMY_HASH.setdefault(cheap, hash_password(secrets.token_urlsafe(16)))
    verify_password(password, dummy)


def generate_password(length: int = 14) -> str:
    """Random temporary password (letters + digits, no ambiguous characters)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    length = max(PASSWORD_MIN_LENGTH, length)
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isdigit() for c in candidate) and any(c.isalpha() for c in candidate):
            return candidate


# ---------------------------------------------------------------------------------------------
# opaque tokens
# ---------------------------------------------------------------------------------------------
def hash_token(token: str) -> str:
    """sha256 hex digest of an opaque token (refresh / voter / share tokens are stored hashed)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str | None, b: str | None) -> bool:
    """Constant-time string comparison."""
    if a is None or b is None:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# ---------------------------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------------------------
class TokenError(Exception):
    """Invalid or expired signed token (``expired`` tells which)."""

    def __init__(self, message: str, *, expired: bool = False) -> None:
        super().__init__(message)
        self.expired = expired


@dataclass(frozen=True)
class AccessClaims:
    user_id: str
    session_id: str
    issued_at: int
    expires_at: int


def _jwt_key() -> str:
    return get_settings().secret_key


def create_access_token(
    user_id: str, session_id: str, *, ttl_minutes: int | None = None, now: datetime | None = None
) -> tuple[str, datetime]:
    """Return ``(jwt, expires_at)`` for *user_id* bound to refresh-token/session *session_id*."""
    issued = now or utcnow()
    ttl = ttl_minutes if ttl_minutes is not None else get_settings().ACCESS_TOKEN_TTL_MIN
    expires = issued + timedelta(minutes=ttl)
    payload = {
        "sub": user_id,
        "sid": session_id,
        "typ": ACCESS_TOKEN_TYPE,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
    }
    return jwt.encode(payload, _jwt_key(), algorithm=JWT_ALGORITHM), expires


def _decode(token: str, typ: str) -> dict[str, Any]:
    if not token or not isinstance(token, str) or len(token) > 4096:
        raise TokenError("missing or oversized token")
    try:
        claims = jwt.decode(
            token,
            _jwt_key(),
            algorithms=[JWT_ALGORITHM],
            leeway=_JWT_LEEWAY_SEC,
            options={"require": ["exp", "iat", "typ"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token expired", expired=True) from exc
    except jwt.PyJWTError as exc:
        raise TokenError(f"invalid token: {exc}") from exc
    if claims.get("typ") != typ:
        raise TokenError("unexpected token type")
    return claims


def decode_access_token(token: str) -> AccessClaims:
    """Validate an access token; raises :class:`TokenError`."""
    claims = _decode(token, ACCESS_TOKEN_TYPE)
    sub, sid = claims.get("sub"), claims.get("sid")
    if not isinstance(sub, str) or not sub or not isinstance(sid, str) or not sid:
        raise TokenError("token is missing sub/sid")
    return AccessClaims(user_id=sub, session_id=sid, issued_at=int(claims["iat"]), expires_at=int(claims["exp"]))


def create_signed_token(payload: dict[str, Any], *, typ: str, ttl_seconds: int) -> str:
    """Short-lived HS256 token carrying *payload* (must be JSON-serialisable) with ``typ`` = *typ*."""
    if typ == ACCESS_TOKEN_TYPE:
        raise ValueError("use create_access_token for access tokens")
    now = utcnow()
    body = {
        **payload,
        "typ": typ,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=max(1, ttl_seconds))).timestamp()),
    }
    return jwt.encode(body, _jwt_key(), algorithm=JWT_ALGORITHM)


def decode_signed_token(token: str, *, typ: str) -> dict[str, Any]:
    """Validate a token from :func:`create_signed_token`; raises :class:`TokenError`."""
    return _decode(token, typ)


# ---------------------------------------------------------------------------------------------
# signed file URLs
# ---------------------------------------------------------------------------------------------
def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def sign_file(key: str, exp: int, download_name: str | None = None) -> str:
    """``b64url(hmac_sha256(SECRET_KEY, f"{key}|{exp}|{download_name or ''}"))``."""
    message = f"{key}|{int(exp)}|{download_name or ''}".encode()
    digest = hmac.new(_jwt_key().encode("utf-8"), message, hashlib.sha256).digest()
    return _b64url(digest)


def verify_file_signature(key: str, exp: int, sig: str | None, download_name: str | None = None) -> bool:
    """Constant-time check of a file URL signature (expiry is checked separately)."""
    if not sig or len(sig) > 128:
        return False
    expected = sign_file(key, exp, download_name)
    return hmac.compare_digest(expected.encode("ascii"), sig.encode("ascii", "replace"))


def build_signed_url(
    key: str, ttl: int | None = None, download_name: str | None = None, *, absolute: bool = False
) -> str:
    """Signed URL for a storage *key*: relative ``/files/...`` (or absolute with ``PUBLIC_BASE_URL``)."""
    settings = get_settings()
    lifetime = int(ttl) if ttl is not None else settings.SIGNED_URL_TTL_SEC
    exp = int(utcnow().timestamp()) + max(1, lifetime)
    params: dict[str, str] = {"exp": str(exp), "sig": sign_file(key, exp, download_name)}
    if download_name:
        params["dl"] = download_name
    url = f"{settings.FILES_URL_PREFIX}/{quote(key, safe='/')}?{urlencode(params, quote_via=quote)}"
    return f"{settings.PUBLIC_BASE_URL}{url}" if absolute else url


__all__ = [
    "ACCESS_TOKEN_TYPE",
    "PASSWORD_MAX_LENGTH",
    "PASSWORD_MIN_LENGTH",
    "AccessClaims",
    "TokenError",
    "build_signed_url",
    "create_access_token",
    "create_signed_token",
    "decode_access_token",
    "decode_signed_token",
    "dummy_verify",
    "generate_password",
    "hash_password",
    "hash_token",
    "new_token",
    "password_needs_rehash",
    "sign_file",
    "tokens_equal",
    "validate_password",
    "verify_file_signature",
    "verify_password",
]
