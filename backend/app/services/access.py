"""Resource access helpers (ARCHITECTURE §2.6, DV-FR-94).

Venue access levels (``venue_access_level``):

* ``owner`` – the venue's owner organization (everything, incl. delete / shares / rights);
* ``edit``  – grantee with an active ``VenueShare(permission="edit")``: use + edit zones/markers/notes;
* ``use``   – view + use in events + upload own photos + generate previews;
* ``view``  – read venue, photos, zones, markers;
* ``None``  – no access (soft-deleted venues are inaccessible to everyone).

Photos of a shared venue: the owner organization sees every photo; a grantee sees the owner's photos and
its own uploads, never another grantee's (competing decorators). The uploader organization can edit its
own photos with ``use`` access.

Every ``get_*_or_404`` helper returns 404 for missing, soft-deleted **and other organizations'**
resources (never reveals existence). Insufficient venue level on a visible venue → 403
``venue.access_denied``.

Helpers accept ``(db, ctx, id, …)``; ``(ctx, id, …)`` also works because :class:`OrgContext` carries the
request session (``ctx.db``).
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.errors import Forbidden, NotFound
from app.db.models.catalog import CatalogItem, DesignAsset
from app.db.models.event import Event, Scene
from app.db.models.venue import Venue, VenuePhoto, VenueShare

AccessLevel = Literal["owner", "edit", "use", "view"]
LEVEL_RANK: dict[str, int] = {"view": 1, "use": 2, "edit": 3, "owner": 4}
_SHARE_LEVELS = ("view", "use", "edit")


def level_at_least(level: str | None, need: str) -> bool:
    """``level_at_least("edit", "use") is True``; ``None`` never satisfies anything."""
    if level is None:
        return False
    if need not in LEVEL_RANK:
        raise ValueError(f"unknown access level {need!r}")
    return LEVEL_RANK.get(level, 0) >= LEVEL_RANK[need]


def _split(args: tuple[Any, ...]) -> tuple[Session, OrgContext, tuple[Any, ...]]:
    """Accept ``(db, ctx, *rest)`` or ``(ctx, *rest)`` (session taken from ``ctx.db``)."""
    if args and isinstance(args[0], Session):
        if len(args) < 2 or not isinstance(args[1], OrgContext):
            raise TypeError("expected (db, ctx, ...)")
        return args[0], args[1], args[2:]
    if args and isinstance(args[0], OrgContext):
        ctx = args[0]
        if ctx.db is None:
            raise TypeError("OrgContext has no session; pass db explicitly")
        return ctx.db, ctx, args[1:]
    raise TypeError("expected (db, ctx, ...) or (ctx, ...)")


def _org_id(org: Any) -> str:
    return org if isinstance(org, str) else org.id


# ---------------------------------------------------------------------------------------------
# venues
# ---------------------------------------------------------------------------------------------
def venue_access_level(db: Session, org_id: str, venue: Venue) -> AccessLevel | None:
    """Access level of organization *org_id* on *venue* (see module docs)."""
    if venue is None or venue.deleted_at is not None:
        return None
    if venue.owner_org_id == org_id:
        return "owner"
    permissions = db.scalars(
        select(VenueShare.permission).where(
            VenueShare.venue_id == venue.id,
            VenueShare.org_id == org_id,
            VenueShare.revoked_at.is_(None),
        )
    ).all()
    best: AccessLevel | None = None
    for perm in permissions:
        if perm in _SHARE_LEVELS and (best is None or LEVEL_RANK[perm] > LEVEL_RANK[best]):
            best = perm  # type: ignore[assignment]
    return best


def accessible_venue_ids_query(org_id: str, *, scope: str = "all") -> Select[tuple[str]]:
    """``SELECT venue.id`` visible to *org_id*: ``mine`` (owned), ``shared`` (active grants) or ``all``."""
    owned = select(Venue.id).where(Venue.owner_org_id == org_id, Venue.deleted_at.is_(None))
    shared = (
        select(Venue.id)
        .join(VenueShare, VenueShare.venue_id == Venue.id)
        .where(
            VenueShare.org_id == org_id,
            VenueShare.revoked_at.is_(None),
            Venue.deleted_at.is_(None),
            Venue.owner_org_id != org_id,
        )
    )
    if scope == "mine":
        return owned
    if scope == "shared":
        return shared
    return owned.union(shared)  # type: ignore[return-value]


def get_venue_or_404(*args: Any, need: str = "view", include_deleted: bool = False) -> Venue:
    """``get_venue_or_404(db, ctx, venue_id, need="view")`` → ``Venue``.

    404 ``venue.not_found`` when missing/deleted/not accessible; 403 ``venue.access_denied`` when the
    organization can see the venue but its level is below *need*.
    """
    db, ctx, rest = _split(args)
    if not rest:
        raise TypeError("venue_id is required")
    venue_id = rest[0]
    if len(rest) > 1:
        need = rest[1]
    venue = db.get(Venue, venue_id) if isinstance(venue_id, str) else None
    if venue is None or (venue.deleted_at is not None and not include_deleted):
        raise NotFound("venue.not_found")
    if venue.deleted_at is not None:
        level: str | None = "owner" if venue.owner_org_id == ctx.org.id else None
    else:
        level = venue_access_level(db, ctx.org.id, venue)
    if level is None:
        raise NotFound("venue.not_found")
    if not level_at_least(level, need):
        raise Forbidden("venue.access_denied", details={"level": level, "need": need})
    return venue


# ---------------------------------------------------------------------------------------------
# photos
# ---------------------------------------------------------------------------------------------
def photo_access_level(db: Session, org_id: str, photo: VenuePhoto, venue: Venue | None = None) -> AccessLevel | None:
    """Access level of *org_id* on *photo* (venue level, restricted by uploader visibility)."""
    if photo is None or photo.deleted_at is not None:
        return None
    venue = venue or db.get(Venue, photo.venue_id)
    if venue is None:
        return None
    level = venue_access_level(db, org_id, venue)
    if level is None:
        return None
    if level == "owner":
        return "owner"
    if photo.org_id == org_id:
        # Grantees fully manage their own uploads while their share is active.
        return "edit" if LEVEL_RANK[level] < LEVEL_RANK["edit"] else level
    if photo.org_id == venue.owner_org_id:
        return level
    return None  # another grantee's photo


def visible_photos_query(org_id: str, venue: Venue) -> Select[tuple[VenuePhoto]]:
    """Non-deleted photos of *venue* visible to *org_id* (call only after checking venue access)."""
    stmt = select(VenuePhoto).where(VenuePhoto.venue_id == venue.id, VenuePhoto.deleted_at.is_(None))
    if venue.owner_org_id != org_id:
        stmt = stmt.where(or_(VenuePhoto.org_id == org_id, VenuePhoto.org_id == venue.owner_org_id))
    return stmt.order_by(VenuePhoto.sort_order, VenuePhoto.created_at)


def get_photo_or_404(*args: Any, need: str = "view") -> VenuePhoto:
    """``get_photo_or_404(db, ctx, photo_id, need="view")`` → ``VenuePhoto`` (404 ``photo.not_found``)."""
    db, ctx, rest = _split(args)
    if not rest:
        raise TypeError("photo_id is required")
    photo_id = rest[0]
    if len(rest) > 1:
        need = rest[1]
    photo = db.get(VenuePhoto, photo_id) if isinstance(photo_id, str) else None
    if photo is None or photo.deleted_at is not None:
        raise NotFound("photo.not_found")
    venue = db.get(Venue, photo.venue_id)
    level = photo_access_level(db, ctx.org.id, photo, venue)
    if level is None:
        raise NotFound("photo.not_found")
    if not level_at_least(level, need):
        raise Forbidden("venue.access_denied", details={"level": level, "need": need})
    return photo


# ---------------------------------------------------------------------------------------------
# events & scenes
# ---------------------------------------------------------------------------------------------
def get_event_or_404(*args: Any, include_deleted: bool = False) -> Event:
    """``get_event_or_404(db, ctx, event_id)`` → ``Event`` of the context organization (404 ``event.not_found``)."""
    db, ctx, rest = _split(args)
    if not rest:
        raise TypeError("event_id is required")
    event_id = rest[0]
    event = db.get(Event, event_id) if isinstance(event_id, str) else None
    if event is None or event.org_id != ctx.org.id or (event.deleted_at is not None and not include_deleted):
        raise NotFound("event.not_found")
    return event


def get_scene_or_404(*args: Any, include_deleted: bool = False) -> Scene:
    """``get_scene_or_404(db, ctx, scene_id)`` → ``Scene`` whose event belongs to the context organization."""
    db, ctx, rest = _split(args)
    if not rest:
        raise TypeError("scene_id is required")
    scene_id = rest[0]
    row = (
        db.execute(select(Scene, Event).join(Event, Event.id == Scene.event_id).where(Scene.id == scene_id)).first()
        if isinstance(scene_id, str)
        else None
    )
    if row is None:
        raise NotFound("scene.not_found")
    scene, event = row
    if event.org_id != ctx.org.id:
        raise NotFound("scene.not_found")
    if not include_deleted and (scene.deleted_at is not None or event.deleted_at is not None):
        raise NotFound("scene.not_found")
    return scene


# ---------------------------------------------------------------------------------------------
# catalog
# ---------------------------------------------------------------------------------------------
def get_item_or_404(*args: Any, include_deleted: bool = False) -> CatalogItem:
    """``get_item_or_404(db, ctx, item_id)`` → ``CatalogItem`` of the context organization."""
    db, ctx, rest = _split(args)
    if not rest:
        raise TypeError("item_id is required")
    item_id = rest[0]
    item = db.get(CatalogItem, item_id) if isinstance(item_id, str) else None
    if item is None or item.org_id != ctx.org.id or (item.deleted_at is not None and not include_deleted):
        raise NotFound("catalog.item_not_found")
    return item


def get_asset_or_404(*args: Any, include_deleted: bool = False) -> DesignAsset:
    """``get_asset_or_404(db, ctx, asset_id)`` → ``DesignAsset`` of the context organization."""
    db, ctx, rest = _split(args)
    if not rest:
        raise TypeError("asset_id is required")
    asset_id = rest[0]
    asset = db.get(DesignAsset, asset_id) if isinstance(asset_id, str) else None
    if asset is None or asset.org_id != ctx.org.id or (asset.deleted_at is not None and not include_deleted):
        raise NotFound("asset.not_found")
    return asset


__all__ = [
    "LEVEL_RANK",
    "AccessLevel",
    "accessible_venue_ids_query",
    "get_asset_or_404",
    "get_event_or_404",
    "get_item_or_404",
    "get_photo_or_404",
    "get_scene_or_404",
    "get_venue_or_404",
    "level_at_least",
    "photo_access_level",
    "venue_access_level",
    "visible_photos_query",
]
