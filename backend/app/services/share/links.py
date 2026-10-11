"""Vendor share-link management (DV-FR-51): create, list, update, revoke, QR code.

* The token is ``new_token(32)`` (43 url-safe characters); the URL is ``FRONTEND_BASE_URL + "/s/" + token``.
* The PIN (4–8 digits) is stored as an argon2 hash; setting, changing or clearing it ends every unlock
  session (the session fingerprint covers the hash) and resets the PIN lockout.
* Revocation is permanent and idempotent. Create / revoke are audited (``share_link.create`` /
  ``share_link.revoke``), other changes as ``share_link.update`` (field names only, never secrets).
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from typing import Any

import qrcode
from qrcode.constants import ERROR_CORRECT_M
from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.config import get_settings
from app.core.deps import OrgContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.i18n import normalize_locale
from app.core.ids import new_token
from app.core.security import hash_password
from app.core.timeutil import ensure_utc, utcnow
from app.db.models.event import Event, Scene
from app.db.models.share import SHARE_PERMISSION_KEYS, ShareLink, Voter
from app.schemas.share import ShareLinkCreate, ShareLinkOut, ShareLinkUpdate, SharePermissions
from app.services.share.common import DEFAULT_LINK_DAYS, MAX_LINK_DAYS, string_ids

#: Tolerance for ``expires_at`` picked in a client time zone ("365 days from today, end of day").
_EXPIRY_TOLERANCE = timedelta(days=1)


# ---------------------------------------------------------------------------------------------
# read helpers
# ---------------------------------------------------------------------------------------------
def link_status(link: ShareLink, now: datetime | None = None) -> str:
    """``revoked`` | ``expired`` | ``active``."""
    if link.revoked_at is not None:
        return "revoked"
    current = now or utcnow()
    if link.expires_at is not None and ensure_utc(link.expires_at) <= current:  # type: ignore[operator]
        return "expired"
    return "active"


def link_url(link: ShareLink) -> str:
    """Public URL of the share page (``FRONTEND_BASE_URL/s/<token>``)."""
    return f"{get_settings().FRONTEND_BASE_URL}/s/{link.token}"


def link_permissions(link: ShareLink) -> SharePermissions:
    return SharePermissions(**{key: link.allows(key) for key in SHARE_PERMISSION_KEYS})


def link_scene_ids(link: ShareLink) -> list[str] | None:
    """``None`` = every client-visible option; else the listed scene ids (strings only)."""
    if link.scene_ids is None:
        return None
    return string_ids(link.scene_ids)


def voter_counts(db: Session, link_ids: list[str]) -> dict[str, int]:
    if not link_ids:
        return {}
    rows = db.execute(
        select(Voter.share_link_id, func.count(Voter.id)).where(Voter.share_link_id.in_(link_ids)).group_by(
            Voter.share_link_id
        )
    ).all()
    return {link_id: int(count) for link_id, count in rows}


def link_out(link: ShareLink, voter_count: int = 0, *, now: datetime | None = None) -> ShareLinkOut:
    current = now or utcnow()
    locked_until = ensure_utc(link.pin_locked_until)
    return ShareLinkOut(
        id=link.id,
        event_id=link.event_id,
        token=link.token,
        url=link_url(link),
        label=link.label,
        status=link_status(link, current),  # type: ignore[arg-type]
        expires_at=link.expires_at,
        revoked_at=link.revoked_at,
        pin_set=bool(link.pin_hash),
        pin_locked_until=locked_until if locked_until and locked_until > current and link.pin_hash else None,
        permissions=link_permissions(link),
        scene_ids=link_scene_ids(link),
        default_locale=link.default_locale,
        created_by=link.created_by,
        created_at=link.created_at,
        updated_at=link.updated_at,
        last_accessed_at=link.last_accessed_at,
        access_count=int(link.access_count or 0),
        voter_count=voter_count,
    )


def links_out(db: Session, links: list[ShareLink]) -> list[ShareLinkOut]:
    counts = voter_counts(db, [link.id for link in links])
    now = utcnow()
    return [link_out(link, counts.get(link.id, 0), now=now) for link in links]


def get_link_or_404(db: Session, ctx: OrgContext, link_id: str) -> ShareLink:
    """A share link of the context organization whose event is not deleted (404 ``share.link_not_found``)."""
    row = db.execute(
        select(ShareLink, Event.deleted_at).join(Event, Event.id == ShareLink.event_id).where(ShareLink.id == link_id)
    ).first()
    if row is None:
        raise NotFound("share.link_not_found")
    link, event_deleted_at = row
    if link.org_id != ctx.org.id or event_deleted_at is not None:
        raise NotFound("share.link_not_found")
    return link


def event_links_query(event_id: str, status: str | None = None, now: datetime | None = None) -> Select[Any]:
    stmt = select(ShareLink).where(ShareLink.event_id == event_id)
    current = now or utcnow()
    if status == "revoked":
        stmt = stmt.where(ShareLink.revoked_at.is_not(None))
    elif status == "expired":
        stmt = stmt.where(ShareLink.revoked_at.is_(None), ShareLink.expires_at.is_not(None),
                          ShareLink.expires_at <= current)
    elif status == "active":
        stmt = stmt.where(
            ShareLink.revoked_at.is_(None), or_(ShareLink.expires_at.is_(None), ShareLink.expires_at > current)
        )
    return stmt


# ---------------------------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------------------------
def resolve_expiry(expires_in_days: int | None, expires_at: datetime | None, *, now: datetime) -> datetime | None:
    """Absolute expiry from ``expires_in_days`` or ``expires_at`` (``None`` when neither is given).

    ``expires_at`` must be in the future and at most 365 days (+1 day tolerance) ahead → 422
    ``share.invalid_expiry``.
    """
    if expires_in_days is not None:
        return now + timedelta(days=int(expires_in_days))
    if expires_at is None:
        return None
    value = ensure_utc(expires_at)
    assert value is not None
    if value <= now or value > now + timedelta(days=MAX_LINK_DAYS) + _EXPIRY_TOLERANCE:
        raise ValidationFailed("share.invalid_expiry", params={"max_days": MAX_LINK_DAYS},
                               details={"max_days": MAX_LINK_DAYS})
    return value


def validate_scene_ids(db: Session, event: Event, scene_ids: list[str]) -> list[str]:
    """Distinct ids of non-deleted scenes of *event* (any status); unknown ones → 422 ``share.invalid_scene``."""
    wanted = string_ids(scene_ids)
    found = set(
        db.scalars(
            select(Scene.id).where(Scene.event_id == event.id, Scene.deleted_at.is_(None), Scene.id.in_(wanted))
        ).all()
    ) if wanted else set()
    missing = [sid for sid in wanted if sid not in found]
    if missing or not wanted:
        raise ValidationFailed("share.invalid_scene", details={"scene_ids": missing})
    return wanted


# ---------------------------------------------------------------------------------------------
# mutations
# ---------------------------------------------------------------------------------------------
def create_link(db: Session, ctx: OrgContext, event: Event, body: ShareLinkCreate) -> ShareLink:
    """Create (and audit) a share link of *event*. Commits."""
    now = utcnow()
    expires_at = resolve_expiry(body.expires_in_days, body.expires_at, now=now)
    if expires_at is None:
        expires_at = now + timedelta(days=DEFAULT_LINK_DAYS)
    scene_ids = validate_scene_ids(db, event, body.scene_ids) if body.scene_ids is not None else None
    link = ShareLink(
        event_id=event.id,
        org_id=event.org_id,
        token=new_token(32),
        label=body.label,
        expires_at=expires_at,
        pin_hash=hash_password(body.pin) if body.pin else None,
        permissions=body.permissions.model_dump(),
        scene_ids=scene_ids,
        default_locale=normalize_locale(body.default_locale or event.locale),
        created_by=ctx.user.id,
        access_count=0,
        failed_pin_attempts=0,
    )
    db.add(link)
    db.flush()
    audit_ctx(
        db,
        ctx,
        action="share_link.create",
        entity_type="share_link",
        entity_id=link.id,
        data={
            "event_id": event.id,
            "label": link.label,
            "expires_at": expires_at,
            "pin_set": bool(link.pin_hash),
            "permissions": link.permissions,
            "scene_ids": scene_ids,
            "default_locale": link.default_locale,
        },
    )
    db.commit()
    return link


def _revoke(db: Session, ctx: OrgContext, link: ShareLink, now: datetime) -> None:
    link.revoked_at = now
    audit_ctx(
        db,
        ctx,
        action="share_link.revoke",
        entity_type="share_link",
        entity_id=link.id,
        data={"event_id": link.event_id, "label": link.label},
    )


def revoke_link(db: Session, ctx: OrgContext, link: ShareLink) -> ShareLink:
    """Revoke *link* (idempotent; audited once). Commits."""
    if link.revoked_at is None:
        _revoke(db, ctx, link, utcnow())
        db.commit()
    return link


def update_link(db: Session, ctx: OrgContext, event: Event, link: ShareLink, body: ShareLinkUpdate) -> ShareLink:
    """Apply a partial update (see :class:`ShareLinkUpdate`). Revoked links only accept ``revoked: true``.

    Commits.
    """
    given = set(body.model_fields_set)
    if link.revoked_at is not None:
        if given - {"revoked"} or body.revoked is False:
            raise Conflict("share.link_revoked")
        return link
    now = utcnow()
    changed: list[str] = []
    pin_change: str | None = None

    if "label" in given and body.label != link.label:
        link.label = body.label
        changed.append("label")
    if "expires_in_days" in given or "expires_at" in given:
        if body.expires_in_days is None and body.expires_at is None:
            raise ValidationFailed("share.invalid_expiry", params={"max_days": MAX_LINK_DAYS},
                                   details={"max_days": MAX_LINK_DAYS})
        new_expiry = resolve_expiry(body.expires_in_days, body.expires_at, now=now)
        if new_expiry != ensure_utc(link.expires_at):
            link.expires_at = new_expiry
            changed.append("expires_at")
    if "permissions" in given and body.permissions is not None:
        patch = body.permissions.model_dump(exclude_none=True)
        current = link_permissions(link).model_dump()
        merged = {**current, **patch}
        if merged != (link.permissions or {}):
            link.permissions = merged
            changed.append("permissions")
    if "scene_ids" in given:
        new_ids = validate_scene_ids(db, event, body.scene_ids) if body.scene_ids is not None else None
        if new_ids != link_scene_ids(link):
            link.scene_ids = new_ids
            changed.append("scene_ids")
    if "default_locale" in given and body.default_locale is not None and body.default_locale != link.default_locale:
        link.default_locale = body.default_locale
        changed.append("default_locale")
    if "pin" in given:
        if body.pin is None:
            if link.pin_hash:
                link.pin_hash = None
                pin_change = "cleared"
        else:
            link.pin_hash = hash_password(body.pin)
            pin_change = "set"
        if pin_change:
            link.failed_pin_attempts = 0
            link.pin_locked_until = None
            changed.append("pin")

    if changed:
        data: dict[str, Any] = {"event_id": link.event_id, "fields": changed}
        if pin_change:
            data["pin"] = pin_change
        if "expires_at" in changed:
            data["expires_at"] = link.expires_at
        if "permissions" in changed:
            data["permissions"] = link.permissions
        if "scene_ids" in changed:
            data["scene_ids"] = link.scene_ids
        audit_ctx(db, ctx, action="share_link.update", entity_type="share_link", entity_id=link.id, data=data)
    if body.revoked:
        _revoke(db, ctx, link, now)
    if changed or body.revoked:
        db.commit()
    return link


# ---------------------------------------------------------------------------------------------
# QR code
# ---------------------------------------------------------------------------------------------
def qr_png(data: str, size: int = 512, *, border: int = 4) -> bytes:
    """PNG QR code (error correction M) of *data*, as close to *size* px as whole modules allow (≤ *size*)."""
    qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=1, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    total_modules = qr.modules_count + 2 * border
    qr.box_size = max(1, int(size) // total_modules)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue()


__all__ = [
    "create_link",
    "event_links_query",
    "get_link_or_404",
    "link_out",
    "link_permissions",
    "link_scene_ids",
    "link_status",
    "link_url",
    "links_out",
    "qr_png",
    "resolve_expiry",
    "revoke_link",
    "update_link",
    "validate_scene_ids",
    "voter_counts",
]
