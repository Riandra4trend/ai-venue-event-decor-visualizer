"""Venue library: create, list, read, update, soft-delete and serialization (DV-FR-02/90/94/95).

Access levels come from :mod:`app.services.access`; a venue is listed for an organization when it owns it or
holds an active ``VenueShare``. Grantees see the owner's photos plus their own uploads (never another
grantee's), markers per their level, and the twin only when the venue is official (DV-FR-95).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext
from app.core.enums import FrameSource, OrgKind, VenueType
from app.core.errors import Conflict, Forbidden
from app.core.timeutil import parse_iso, today_in, utcnow
from app.db.models.core import Organization, User
from app.db.models.event import Event
from app.db.models.venue import AlignmentPoint, Twin, Venue, VenueMarker, VenuePhoto, VenueShare, default_venue_notes
from app.schemas.common import OrgBrief
from app.schemas.venues import (
    PhotoRightsOut,
    SharedAccessOut,
    VenueCreate,
    VenueDimensions,
    VenueNotes,
    VenueOut,
    VenueShareOut,
    VenueSummaryOut,
    VenueUpdate,
)
from app.services.access import LEVEL_RANK, accessible_venue_ids_query, venue_access_level
from app.services.venues.common import count, escape_like, signed_url

DIMENSION_KEYS = ("width_m", "length_m", "ceiling_height_m", "floor_area_m2")
NOTE_KEYS = ("load_in", "ceiling_hooks", "power_points", "other")
_AREA_TOLERANCE = 1e-3


# =============================================================================================
# dimensions & notes
# =============================================================================================
def clean_dimensions(stored: Any) -> dict[str, float | None]:
    """Stored ``Venue.dimensions`` as ``{width_m, length_m, ceiling_height_m, floor_area_m2}`` (bad → None)."""
    data = stored if isinstance(stored, dict) else {}
    out: dict[str, float | None] = {}
    for key in DIMENSION_KEYS:
        value = data.get(key)
        try:
            f = float(value) if value is not None and not isinstance(value, bool) else None
        except (TypeError, ValueError):
            f = None
        out[key] = f if f is not None and math.isfinite(f) and f >= 0 else None
    return out


def _auto_area(dims: dict[str, float | None]) -> float | None:
    width, length = dims.get("width_m"), dims.get("length_m")
    if width is None or length is None:
        return None
    return round(width * length, 3)


def merge_dimensions(stored: Any, patch: dict[str, Any]) -> dict[str, float | None]:
    """Merge a dimensions patch (only the given keys) into the stored value.

    ``floor_area_m2`` defaults to ``width_m × length_m`` when missing (absent or ``null``). An area that was
    derived automatically follows later width/length changes; an explicitly entered area is kept.
    """
    base = clean_dimensions(stored)
    merged = {**base, **{k: (float(v) if v is not None else None) for k, v in patch.items() if k in DIMENSION_KEYS}}
    explicit_area = patch.get("floor_area_m2") is not None
    if not explicit_area:
        old_area, old_auto = base.get("floor_area_m2"), _auto_area(base)
        was_auto = old_area is None or (old_auto is not None and abs(old_area - old_auto) <= _AREA_TOLERANCE)
        if "floor_area_m2" in patch or was_auto:
            merged["floor_area_m2"] = _auto_area(merged)
    return {key: merged.get(key) for key in DIMENSION_KEYS}


def clean_notes(stored: Any) -> dict[str, str]:
    data = stored if isinstance(stored, dict) else {}
    defaults = default_venue_notes()
    return {key: str(data.get(key) or defaults.get(key, "")) for key in NOTE_KEYS}


def merge_notes(stored: Any, patch: dict[str, Any]) -> dict[str, str]:
    notes = clean_notes(stored)
    for key, value in patch.items():
        if key in NOTE_KEYS:
            notes[key] = (value or "").strip() if isinstance(value, str) or value is None else str(value)
    return notes


# =============================================================================================
# create / update / delete
# =============================================================================================
def _require_official_allowed(ctx: OrgContext) -> None:
    if ctx.org.kind != OrgKind.venue_owner:
        raise Forbidden("venue.official_not_allowed", details={"org_kind": ctx.org.kind})


def create_venue(db: Session, ctx: OrgContext, body: VenueCreate) -> Venue:
    """Create a venue owned by the caller's organization (``venue.write``)."""
    if body.is_official:
        _require_official_allowed(ctx)
    dims_patch = body.dimensions.model_dump(exclude_unset=True) if body.dimensions else {}
    notes_patch = body.notes.model_dump(exclude_unset=True) if body.notes else {}
    venue = Venue(
        owner_org_id=ctx.org.id,
        name=body.name,
        address=body.address,
        city=body.city,
        venue_type=VenueType(body.venue_type).value,
        capacity=body.capacity,
        dimensions=merge_dimensions({}, dims_patch),
        notes=merge_notes(default_venue_notes(), notes_patch),
        photo_rights={},
        frame_source=FrameSource.none.value,
        frame_meta={},
        is_official=bool(body.is_official),
        visibility=body.visibility,
        created_by=ctx.user.id,
    )
    db.add(venue)
    db.flush()
    if venue.is_official:
        audit_ctx(db, ctx, action="venue.official", entity_type="venue", entity_id=venue.id,
                  data={"is_official": True})
    db.commit()
    db.refresh(venue)
    return venue


def update_venue(db: Session, ctx: OrgContext, venue: Venue, level: str, body: VenueUpdate) -> Venue:
    """Apply a ``VenueUpdate`` (``edit``/``owner`` level; visibility and is_official need ``owner``)."""
    data = body.model_dump(exclude_unset=True)
    is_owner = level == "owner"
    if data.get("visibility") is not None and data["visibility"] != venue.visibility and not is_owner:
        raise Forbidden("venue.owner_only", params={"field": "visibility"}, details={"field": "visibility"})
    if data.get("is_official") is not None and bool(data["is_official"]) != bool(venue.is_official):
        if not is_owner:
            raise Forbidden("venue.owner_only", params={"field": "is_official"}, details={"field": "is_official"})
        if data["is_official"]:
            _require_official_allowed(ctx)

    changed: list[str] = []
    if data.get("name") is not None and data["name"] != venue.name:
        venue.name = data["name"]
        changed.append("name")
    for field in ("address", "city"):
        if field in data and data[field] != getattr(venue, field):
            setattr(venue, field, data[field])
            changed.append(field)
    if data.get("venue_type") is not None and str(data["venue_type"]) != venue.venue_type:
        venue.venue_type = VenueType(data["venue_type"]).value
        changed.append("venue_type")
    if "capacity" in data and data["capacity"] != venue.capacity:
        venue.capacity = data["capacity"]
        changed.append("capacity")
    if "dimensions" in data:
        patch = body.dimensions.model_dump(exclude_unset=True) if body.dimensions is not None else {
            key: None for key in DIMENSION_KEYS
        }
        dims = merge_dimensions(venue.dimensions, patch)
        if dims != clean_dimensions(venue.dimensions) or not isinstance(venue.dimensions, dict):
            venue.dimensions = dims
            changed.append("dimensions")
    if "notes" in data and body.notes is not None:
        notes = merge_notes(venue.notes, body.notes.model_dump(exclude_unset=True))
        if notes != (venue.notes or {}):
            venue.notes = notes
            changed.append("notes")
    if data.get("visibility") is not None and data["visibility"] != venue.visibility:
        venue.visibility = data["visibility"]
        changed.append("visibility")
    if data.get("is_official") is not None and bool(data["is_official"]) != bool(venue.is_official):
        venue.is_official = bool(data["is_official"])
        changed.append("is_official")
        audit_ctx(db, ctx, action="venue.official", entity_type="venue", entity_id=venue.id,
                  data={"is_official": venue.is_official})
    if changed:
        db.commit()
        db.refresh(venue)
    return venue


def upcoming_event_count(db: Session, venue: Venue, tz_name: str | None) -> int:
    """Non-deleted events of any organization at *venue* dated today or later (in *tz_name*)."""
    today = today_in(tz_name)
    return int(
        db.scalar(
            select(func.count(Event.id)).where(
                Event.venue_id == venue.id, Event.deleted_at.is_(None), Event.event_date >= today
            )
        )
        or 0
    )


def delete_venue(db: Session, ctx: OrgContext, venue: Venue) -> None:
    """Soft-delete (owner level). 409 ``venue.in_use`` while upcoming events reference the venue."""
    upcoming = upcoming_event_count(db, venue, ctx.org.timezone)
    if upcoming:
        raise Conflict("venue.in_use", params={"count": upcoming}, details={"upcoming_events": upcoming})
    venue.deleted_at = utcnow()
    audit_ctx(db, ctx, action="venue.delete", entity_type="venue", entity_id=venue.id, data={"name": venue.name})
    db.commit()


# =============================================================================================
# listing
# =============================================================================================
def list_venues(
    db: Session,
    ctx: OrgContext,
    *,
    scope: str = "all",
    q: str | None = None,
    city: str | None = None,
    venue_type: str | None = None,
    sort: str = "updated_at",
    order: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Venue], int]:
    """Venues visible to the caller (``scope`` mine | shared | all) with filters, sorting and paging."""
    stmt = select(Venue).where(
        Venue.id.in_(accessible_venue_ids_query(ctx.org.id, scope=scope)), Venue.deleted_at.is_(None)
    )
    if q and q.strip():
        pattern = f"%{escape_like(q.strip().lower())}%"
        stmt = stmt.where(
            or_(
                func.lower(Venue.name).like(pattern, escape="\\"),
                func.lower(func.coalesce(Venue.address, "")).like(pattern, escape="\\"),
                func.lower(func.coalesce(Venue.city, "")).like(pattern, escape="\\"),
            )
        )
    if city and city.strip():
        stmt = stmt.where(func.lower(func.trim(func.coalesce(Venue.city, ""))) == city.strip().lower())
    if venue_type:
        stmt = stmt.where(Venue.venue_type == str(venue_type))
    total = count(db, stmt)
    direction = order or ("asc" if sort == "name" else "desc")
    key = func.lower(Venue.name) if sort == "name" else Venue.updated_at
    ordering = [key.asc() if direction == "asc" else key.desc(), Venue.id.asc()]
    rows = list(db.scalars(stmt.order_by(*ordering).limit(limit).offset(offset)).all())
    return rows, total


# =============================================================================================
# serialization
# =============================================================================================
def org_brief(org: Organization | None, fallback_id: str) -> OrgBrief:
    if org is None:  # pragma: no cover - FK guarantees existence
        return OrgBrief(id=fallback_id, name="", slug="", kind="decorator")
    return OrgBrief(id=org.id, name=org.name, slug=org.slug, kind=org.kind)


def rights_out(venue: Venue, *, full: bool) -> PhotoRightsOut:
    """``PhotoRightsOut``; notes, the document and the recorder are only shown to the owner (*full*)."""
    rights = venue.photo_rights if isinstance(venue.photo_rights, dict) else {}
    doc_key = rights.get("permission_doc_key") or None
    owner_type = rights.get("owner_type")
    license_ = rights.get("license")
    recorded_at = rights.get("recorded_at")
    try:
        recorded_dt = parse_iso(recorded_at) if isinstance(recorded_at, str) else None
    except ValueError:
        recorded_dt = None
    return PhotoRightsOut(
        recorded=bool(recorded_at),
        owner_name=(rights.get("owner_name") or None),
        owner_type=owner_type if owner_type in ("venue", "vendor", "other") else None,
        license=license_ if license_ in ("own", "permission", "unknown") else None,
        reuse_allowed=bool(rights.get("reuse_allowed")),
        permission_note=(rights.get("permission_note") or None) if full else None,
        has_document=bool(doc_key),
        permission_doc_url=signed_url(doc_key) if full and doc_key else None,
        permission_doc_type=(rights.get("permission_doc_type") or None) if full and doc_key else None,
        recorded_by_user_id=(rights.get("recorded_by_user_id") or None) if full else None,
        recorded_at=recorded_dt,
    )


def share_out(share: VenueShare, org: Organization | None, granted_by: User | None = None) -> VenueShareOut:
    return VenueShareOut(
        id=share.id,
        venue_id=share.venue_id,
        org=org_brief(org, share.org_id),
        permission=share.permission,
        active=share.revoked_at is None,
        granted_by=share.granted_by,
        granted_by_name=(granted_by.full_name or granted_by.email) if granted_by is not None else None,
        created_at=share.created_at,
        updated_at=share.updated_at,
        revoked_at=share.revoked_at,
    )


def shares_out(db: Session, shares: Sequence[VenueShare]) -> list[VenueShareOut]:
    org_ids = {s.org_id for s in shares}
    user_ids = {s.granted_by for s in shares if s.granted_by}
    orgs = {o.id: o for o in db.scalars(select(Organization).where(Organization.id.in_(org_ids)))} if org_ids else {}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
    return [share_out(s, orgs.get(s.org_id), users.get(s.granted_by or "")) for s in shares]


def _visible_photo_condition(org_id: str) -> Any:
    """SQL condition (with ``Venue`` joined) for photos an organization may see."""
    return or_(Venue.owner_org_id == org_id, VenuePhoto.org_id == org_id, VenuePhoto.org_id == Venue.owner_org_id)


def _active_shares(db: Session, org_id: str, venue_ids: Iterable[str]) -> dict[str, VenueShare]:
    """Best active share of *org_id* per venue."""
    ids = list(venue_ids)
    best: dict[str, VenueShare] = {}
    if not ids:
        return best
    rows = db.scalars(
        select(VenueShare).where(
            VenueShare.org_id == org_id, VenueShare.venue_id.in_(ids), VenueShare.revoked_at.is_(None)
        )
    ).all()
    for share in rows:
        if share.permission not in LEVEL_RANK:
            continue
        current = best.get(share.venue_id)
        if current is None or LEVEL_RANK[share.permission] > LEVEL_RANK[current.permission]:
            best[share.venue_id] = share
    return best


def summaries(db: Session, ctx: OrgContext, venues: Sequence[Venue]) -> list[VenueSummaryOut]:
    """``VenueSummaryOut`` rows for *venues* (a handful of grouped queries for the whole page)."""
    if not venues:
        return []
    org_id = ctx.org.id
    ids = [v.id for v in venues]
    owners = {o.id: o for o in db.scalars(select(Organization).where(Organization.id.in_({v.owner_org_id for v in venues})))}
    shares = _active_shares(db, org_id, [v.id for v in venues if v.owner_org_id != org_id])
    photo_counts = dict(
        db.execute(
            select(VenuePhoto.venue_id, func.count(VenuePhoto.id))
            .join(Venue, Venue.id == VenuePhoto.venue_id)
            .where(VenuePhoto.venue_id.in_(ids), VenuePhoto.deleted_at.is_(None), _visible_photo_condition(org_id))
            .group_by(VenuePhoto.venue_id)
        ).all()
    )
    rank = (
        func.row_number()
        .over(partition_by=VenuePhoto.venue_id, order_by=(VenuePhoto.sort_order, VenuePhoto.created_at, VenuePhoto.id))
        .label("rn")
    )
    first = (
        select(VenuePhoto.venue_id, VenuePhoto.thumb_key, VenuePhoto.image_key, rank)
        .join(Venue, Venue.id == VenuePhoto.venue_id)
        .where(VenuePhoto.venue_id.in_(ids), VenuePhoto.deleted_at.is_(None), _visible_photo_condition(org_id))
        .subquery()
    )
    covers = {
        vid: (thumb or image)
        for vid, thumb, image in db.execute(
            select(first.c.venue_id, first.c.thumb_key, first.c.image_key).where(first.c.rn == 1)
        ).all()
    }
    marker_counts = dict(
        db.execute(
            select(VenueMarker.venue_id, func.count(VenueMarker.id))
            .where(VenueMarker.venue_id.in_(ids))
            .group_by(VenueMarker.venue_id)
        ).all()
    )
    twin_venues = set(
        db.scalars(select(Twin.venue_id).where(Twin.venue_id.in_(ids), Twin.status == "ready").distinct()).all()
    )
    out: list[VenueSummaryOut] = []
    for venue in venues:
        owner = owners.get(venue.owner_org_id)
        is_owner = venue.owner_org_id == org_id
        share = None if is_owner else shares.get(venue.id)
        level = "owner" if is_owner else (share.permission if share is not None else "view")
        out.append(
            VenueSummaryOut(
                id=venue.id,
                name=venue.name,
                address=venue.address,
                city=venue.city,
                venue_type=venue.venue_type if VenueType.has(venue.venue_type) else VenueType.other,
                capacity=venue.capacity,
                dimensions=VenueDimensions(**clean_dimensions(venue.dimensions)),
                is_official=bool(venue.is_official),
                visibility=venue.visibility if venue.visibility in ("private", "shared") else "private",
                frame_source=venue.frame_source if FrameSource.has(venue.frame_source) else FrameSource.none,
                owner_org=org_brief(owner, venue.owner_org_id),
                owner_org_name=owner.name if owner is not None else "",
                access_level=level,
                share=SharedAccessOut(share_id=share.id, permission=share.permission, granted_at=share.created_at)
                if share is not None
                else None,
                photo_count=int(photo_counts.get(venue.id, 0)),
                cover_thumb_url=signed_url(covers.get(venue.id)),
                markers_count=int(marker_counts.get(venue.id, 0)),
                has_twin=venue.id in twin_venues and (is_owner or bool(venue.is_official)),
                created_at=venue.created_at,
                updated_at=venue.updated_at,
            )
        )
    return out


def venue_out(db: Session, ctx: OrgContext, venue: Venue, level: str | None = None) -> VenueOut:
    """Full ``VenueOut`` for the caller (shares and rights details only for the owner organization)."""
    level = level or venue_access_level(db, ctx.org.id, venue) or "view"
    summary = summaries(db, ctx, [venue])[0]
    is_owner = level == "owner"
    per_shot = dict(
        db.execute(
            select(VenuePhoto.shot_type, func.count(VenuePhoto.id))
            .join(Venue, Venue.id == VenuePhoto.venue_id)
            .where(VenuePhoto.venue_id == venue.id, VenuePhoto.deleted_at.is_(None), _visible_photo_condition(ctx.org.id))
            .group_by(VenuePhoto.shot_type)
        ).all()
    )
    primary_id = db.scalar(
        select(VenueMarker.id).where(VenueMarker.venue_id == venue.id, VenueMarker.is_primary.is_(True)).limit(1)
    )
    points = int(db.scalar(select(func.count(AlignmentPoint.id)).where(AlignmentPoint.venue_id == venue.id)) or 0)
    shares = None
    if is_owner:
        active = db.scalars(
            select(VenueShare)
            .where(VenueShare.venue_id == venue.id, VenueShare.revoked_at.is_(None))
            .order_by(VenueShare.created_at, VenueShare.id)
        ).all()
        shares = shares_out(db, active)
    return VenueOut(
        **summary.model_dump(exclude={"access_level"}),
        access_level=level,
        notes=VenueNotes(**clean_notes(venue.notes)),
        frame_meta=dict(venue.frame_meta or {}) if isinstance(venue.frame_meta, dict) else {},
        photo_counts={str(k): int(v) for k, v in per_shot.items()},
        primary_marker_id=primary_id,
        alignment_points_count=points,
        photo_rights=rights_out(venue, full=is_owner),
        shares=shares,
        created_by=venue.created_by,
    )


__all__ = [
    "DIMENSION_KEYS",
    "NOTE_KEYS",
    "clean_dimensions",
    "clean_notes",
    "create_venue",
    "delete_venue",
    "list_venues",
    "merge_dimensions",
    "merge_notes",
    "org_brief",
    "rights_out",
    "share_out",
    "shares_out",
    "summaries",
    "upcoming_event_count",
    "update_venue",
    "venue_out",
]
