"""PIN unlock of protected share links with lockout (DV-FR-51).

``POST /public/share/{token}/unlock {pin}`` → a signed ``X-Share-Session`` (12 h, bound to the link and its
current PIN). The PIN hash is compared with argon2. Five wrong PINs lock PIN entry for 15 minutes
(429 ``share.pin_locked`` + ``Retry-After``), also for a correct PIN while locked.

Brute-force safety under concurrency: every attempt is *reserved* with an atomic conditional UPDATE before
the (slow) hash check, so parallel requests can never verify more than five guesses per lock window.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.deps import SHARE_SESSION_TTL_SEC, ShareContext, issue_share_session
from app.core.errors import RateLimited, Unauthorized
from app.core.security import verify_password
from app.core.timeutil import ensure_utc, utcnow
from app.db.models.share import ShareLink
from app.services.share.common import PIN_LOCK_MINUTES, PIN_MAX_ATTEMPTS


def pin_locked_error(locked_until: datetime, now: datetime) -> RateLimited:
    """429 ``share.pin_locked`` with ``Retry-After`` and ``details={retry_after, locked_until}``."""
    seconds = max(1, math.ceil((locked_until - now).total_seconds()))
    return RateLimited(
        "share.pin_locked",
        retry_after=seconds,
        params={"minutes": max(1, math.ceil(seconds / 60))},
        details={"retry_after": seconds, "locked_until": locked_until.isoformat()},
    )


def _lock(db: Session, share: ShareContext, now: datetime, attempts: int) -> datetime:
    until = now + timedelta(minutes=PIN_LOCK_MINUTES)
    db.execute(
        update(ShareLink)
        .where(ShareLink.id == share.link.id)
        .values(pin_locked_until=until, failed_pin_attempts=0, updated_at=ShareLink.updated_at)
        .execution_options(synchronize_session=False)
    )
    audit(
        db,
        action="share_link.pin_locked",
        entity_type="share_link",
        entity_id=share.link.id,
        org_id=share.link.org_id,
        actor="system",
        data={"attempts": attempts, "locked_until": until},
        ip=share.ip,
    )
    db.commit()
    return until


def unlock(db: Session, share: ShareContext, pin: str) -> tuple[str, datetime]:
    """Verify *pin*; returns ``(share_session, expires_at)``. Links without a PIN always unlock.

    Raises 401 ``share.pin_invalid`` (``details.attempts_left``) or 429 ``share.pin_locked``.
    """
    link = share.link
    now = utcnow()
    expires_at = now + timedelta(seconds=SHARE_SESSION_TTL_SEC)
    if not link.pin_hash:
        return issue_share_session(link), expires_at

    locked_until = ensure_utc(link.pin_locked_until)
    if locked_until is not None and locked_until > now:
        raise pin_locked_error(locked_until, now)

    # Reserve this attempt atomically (an expired lock starts a fresh window).
    attempt = db.execute(
        update(ShareLink)
        .where(ShareLink.id == link.id, or_(ShareLink.pin_locked_until.is_(None), ShareLink.pin_locked_until <= now))
        .values(
            failed_pin_attempts=case(
                (ShareLink.pin_locked_until.is_not(None), 1), else_=ShareLink.failed_pin_attempts + 1
            ),
            pin_locked_until=None,
            updated_at=ShareLink.updated_at,
        )
        .returning(ShareLink.failed_pin_attempts)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    db.commit()
    if attempt is None:  # locked by a concurrent request in the meantime
        current = db.scalar(select(ShareLink.pin_locked_until).where(ShareLink.id == link.id))
        raise pin_locked_error(ensure_utc(current) or now + timedelta(minutes=PIN_LOCK_MINUTES), now)
    attempt = int(attempt)
    if attempt > PIN_MAX_ATTEMPTS:  # concurrent guesses beyond the budget are not even checked
        raise pin_locked_error(_lock(db, share, now, attempt), now)

    if verify_password(pin, link.pin_hash):
        db.execute(
            update(ShareLink)
            .where(ShareLink.id == link.id)
            .values(failed_pin_attempts=0, pin_locked_until=None, updated_at=ShareLink.updated_at)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return issue_share_session(link), expires_at

    if attempt >= PIN_MAX_ATTEMPTS:
        raise pin_locked_error(_lock(db, share, now, attempt), now)
    attempts_left = PIN_MAX_ATTEMPTS - attempt
    raise Unauthorized(
        "share.pin_invalid",
        params={"attempts_left": attempts_left},
        details={"attempts_left": attempts_left},
        headers={"WWW-Authenticate": "ShareSession"},
    )


__all__ = ["pin_locked_error", "unlock"]
