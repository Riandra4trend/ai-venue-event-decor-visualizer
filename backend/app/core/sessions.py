"""Sign-in sessions: refresh-token issuance, rotation with reuse detection, revocation (ARCHITECTURE §2.6).

* A login creates a *session family* (``RefreshToken.family_id``) with one live refresh token.
* ``/auth/refresh`` rotates: the presented token is revoked (``replaced_by_id`` set) and a new token of the
  same family is issued (sliding expiry of ``REFRESH_TOKEN_TTL_DAYS``).
* Presenting an already rotated/revoked token is treated as theft: **all** of the user's refresh tokens
  are revoked (``auth.refresh_reused``). Two concurrent refreshes with the same token therefore log the
  user out – clients must serialise refreshes.
* Access tokens carry ``sid`` = refresh-token id and are accepted only while their family still has a live
  token, so logout / reuse detection / password change invalidate access tokens immediately.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Unauthorized
from app.core.ids import new_id, new_token
from app.core.security import create_access_token, hash_token
from app.core.timeutil import ensure_utc, utcnow
from app.db.models.core import RefreshToken, User

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    access_expires_at: datetime
    refresh_expires_at: datetime
    session_id: str
    family_id: str

    def as_token_pair(self) -> dict[str, object]:
        """Fields of the ``TokenPair`` schema."""
        now = utcnow()
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "token_type": "bearer",
            "expires_in": max(0, int((self.access_expires_at - now).total_seconds())),
            "access_expires_at": self.access_expires_at,
            "refresh_expires_at": self.refresh_expires_at,
        }


def issue_session(
    db: Session, user: User, *, user_agent: str | None = None, family_id: str | None = None
) -> IssuedTokens:
    """Create a refresh token (new family unless *family_id*) and a matching access token. Caller commits."""
    settings = get_settings()
    now = utcnow()
    raw = new_token(32)
    row_id = new_id()
    row = RefreshToken(
        id=row_id,
        user_id=user.id,
        token_hash=hash_token(raw),
        family_id=family_id or row_id,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
        user_agent=(user_agent or "")[:512] or None,
    )
    db.add(row)
    access, access_exp = create_access_token(user.id, row_id, now=now)
    return IssuedTokens(
        access_token=access,
        refresh_token=raw,
        access_expires_at=access_exp,
        refresh_expires_at=row.expires_at,
        session_id=row_id,
        family_id=row.family_id,
    )


def find_refresh_token(db: Session, raw: str) -> RefreshToken | None:
    """The row of a presented refresh token (by sha256 hash)."""
    if not raw or len(raw) > 512:
        return None
    return db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)))


def revoke_family(db: Session, family_id: str) -> int:
    """Revoke every live token of a session family (logout). Caller commits."""
    result = db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


def revoke_all_user_sessions(db: Session, user_id: str, *, except_family: str | None = None) -> int:
    """Revoke all live refresh tokens of *user_id* (optionally keeping one session). Caller commits."""
    stmt = update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    if except_family:
        stmt = stmt.where(RefreshToken.family_id != except_family)
    result = db.execute(stmt.values(revoked_at=utcnow()).execution_options(synchronize_session=False))
    return int(result.rowcount or 0)


def rotate_refresh_token(db: Session, raw: str, *, user_agent: str | None = None) -> tuple[User, IssuedTokens]:
    """Exchange a refresh token for a new pair. **Commits** (also when reuse is detected).

    Raises ``Unauthorized``: ``auth.invalid_refresh`` (unknown), ``auth.refresh_reused`` (already rotated or
    revoked → every session of the user is revoked), ``auth.refresh_expired``, ``auth.inactive``.
    """
    row = find_refresh_token(db, raw)
    if row is None:
        raise Unauthorized("auth.invalid_refresh")
    now = utcnow()
    if row.revoked_at is not None:
        revoked = revoke_all_user_sessions(db, row.user_id)
        db.commit()
        log.warning("refresh token reuse detected for user %s; revoked %s token(s)", row.user_id, revoked)
        raise Unauthorized("auth.refresh_reused")
    if ensure_utc(row.expires_at) <= now:  # type: ignore[operator]
        raise Unauthorized("auth.refresh_expired")
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("auth.inactive")
    issued = issue_session(db, user, user_agent=user_agent or row.user_agent, family_id=row.family_id)
    db.flush()
    result = db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == row.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now, replaced_by_id=issued.session_id)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        # A concurrent request rotated the same token first → same treatment as reuse.
        db.rollback()
        revoke_all_user_sessions(db, row.user_id)
        db.commit()
        log.warning("concurrent refresh of one token for user %s; all sessions revoked", row.user_id)
        raise Unauthorized("auth.refresh_reused")
    db.commit()
    return user, issued


__all__ = [
    "IssuedTokens",
    "find_refresh_token",
    "issue_session",
    "revoke_all_user_sessions",
    "revoke_family",
    "rotate_refresh_token",
]
