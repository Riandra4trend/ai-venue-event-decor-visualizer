"""Venue areas (photos) of an event and the images shown for them (DV-FR-50).

* Areas = the non-deleted photos of the event's venue visible to the organization, ordered by the shot-list order
  of the event type (DV-FR-01: B1's guided capture lists ``app.services.venues.shotlists.SHOT_LISTS`` when
  installed, then :data:`SHOT_ORDER_BY_EVENT_TYPE`, then the §2.4 enum order; e.g. wedding: entrance, aisle,
  pelaminan, ceiling, guest tables, photo booth …), then ``sort_order``, then upload time.
* Image per area and option: the selected area preview (``Scene.data.area_previews``) if it is still valid, else
  the latest succeeded :class:`GeneratedImage` for that photo and option (first variation of the newest
  generation), else the original photo (``is_original``).

URLs are signed via ``storage.url``; ``GeneratedImage.clean_key`` (unlabelled) is never used.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.enums import JobStatus, ShotType, enum_label
from app.db.models.event import Event, PlacedItem, Scene
from app.db.models.preview import GeneratedImage, Generation
from app.db.models.venue import Venue, VenuePhoto
from app.services.access import venue_access_level, visible_photos_query
from app.storage.failures import log_storage_failure

PREVIEW_KINDS: frozenset[str] = frozenset({"preview", "recolor", "region_edit"})

#: Preferred shot order per event type (DV-FR-01); the remaining shot types follow in enum order.
SHOT_ORDER_BY_EVENT_TYPE: dict[str, tuple[str, ...]] = {
    "wedding": ("entrance", "aisle", "pelaminan", "stage", "ceiling", "guest_tables", "photo_booth", "backdrop",
                "seating", "registration"),
    "engagement": ("entrance", "pelaminan", "backdrop", "stage", "seating", "ceiling", "guest_tables",
                   "photo_booth", "registration"),
    "sangjit": ("entrance", "backdrop", "seating", "guest_tables", "ceiling", "photo_booth", "registration"),
    "corporate": ("entrance", "registration", "stage", "backdrop", "seating", "guest_tables", "ceiling",
                  "photo_booth", "booth_area"),
    "product_launch": ("entrance", "registration", "stage", "backdrop", "seating", "photo_booth", "ceiling",
                       "booth_area"),
    "birthday": ("entrance", "backdrop", "stage", "guest_tables", "photo_booth", "ceiling", "seating"),
    "exhibition": ("booth_area", "entrance", "registration", "stage", "seating", "ceiling"),
    "retail": ("window_display", "entrance", "room", "ceiling"),
    "interior": ("room", "entrance", "window_display", "ceiling", "seating"),
}


@lru_cache(maxsize=32)
def capture_order(event_type: str) -> tuple[str, ...]:
    """The guided capture order of B1 (``GET /shot-lists/{event_type}``) when available, else ``()``."""
    try:
        from app.services.venues.shotlists import SHOT_LISTS
    except Exception:  # B1 not installed / renamed: fall back to SHOT_ORDER_BY_EVENT_TYPE
        return ()
    try:
        entries = SHOT_LISTS.get(event_type) or ()
        return tuple(str(entry[0] if isinstance(entry, (tuple, list)) else entry) for entry in entries)
    except Exception:
        return ()


def shot_ranks(event_type: str | None) -> dict[str, int]:
    """``shot_type -> rank`` for *event_type*: the shot-list (capture) order of the event type first, then
    :data:`SHOT_ORDER_BY_EVENT_TYPE`, then the remaining shot types in §2.4 enum order."""
    key = str(event_type or "")
    order: list[str] = []
    for shot in (*capture_order(key), *SHOT_ORDER_BY_EVENT_TYPE.get(key, ()), *ShotType.values()):
        if shot not in order:
            order.append(shot)
    return {shot: index for index, shot in enumerate(order)}


def sort_areas(photos: Iterable[VenuePhoto], event_type: str | None) -> list[VenuePhoto]:
    """Photos in shot-list order, then ``sort_order``, then upload time."""
    ranks = shot_ranks(event_type)
    fallback = len(ranks)
    return sorted(
        photos,
        key=lambda p: (ranks.get(p.shot_type, fallback), p.sort_order or 0, p.created_at, p.id),
    )


def event_areas(db: Session, org_id: str, event: Event) -> list[VenuePhoto]:
    """Areas of *event* for organization *org_id* (empty when the venue is no longer accessible)."""
    venue = db.get(Venue, event.venue_id)
    if venue is None or venue_access_level(db, org_id, venue) is None:
        return []
    return sort_areas(db.scalars(visible_photos_query(org_id, venue)).all(), event.event_type)


# ---------------------------------------------------------------------------------------------
# urls
# ---------------------------------------------------------------------------------------------
def signed_url(key: str | None) -> str | None:
    """Signed URL of *key* (``None`` for empty or invalid keys)."""
    if not key:
        return None
    try:
        from app.storage import get_storage

        return get_storage().url(key)
    except Exception as exc:  # invalid key / storage misconfigured: never break listings
        log_storage_failure("sign", exc)
        return None


def photo_urls(photo: VenuePhoto | None) -> tuple[str | None, str | None]:
    if photo is None:
        return None, None
    return signed_url(photo.image_key), signed_url(photo.thumb_key or photo.image_key)


def image_urls(image: GeneratedImage | None) -> tuple[str | None, str | None]:
    if image is None:
        return None, None
    return signed_url(image.image_key), signed_url(image.thumb_key or image.image_key)


# ---------------------------------------------------------------------------------------------
# generated images
# ---------------------------------------------------------------------------------------------
def usable_images(db: Session, org_id: str, image_ids: Iterable[str]) -> dict[str, GeneratedImage]:
    """Non-deleted generated images of the organization with a preview kind, by id."""
    ids = {i for i in image_ids if isinstance(i, str) and i}
    if not ids:
        return {}
    rows = db.scalars(
        select(GeneratedImage).where(
            GeneratedImage.id.in_(ids),
            GeneratedImage.org_id == org_id,
            GeneratedImage.deleted_at.is_(None),
        )
    ).all()
    return {img.id: img for img in rows if img.kind in PREVIEW_KINDS}


def latest_images(
    db: Session, org_id: str, scene_ids: Sequence[str], photo_ids: Sequence[str] | None = None
) -> dict[tuple[str, str], GeneratedImage]:
    """``(scene_id, photo_id) -> GeneratedImage``: the latest succeeded image of each pair.

    "Latest" = newest generation (or image, for images without a generation), first variation.
    """
    if not scene_ids:
        return {}
    stamp = func.coalesce(Generation.created_at, GeneratedImage.created_at)
    stmt = (
        select(GeneratedImage)
        .outerjoin(Generation, Generation.id == GeneratedImage.generation_id)
        .where(
            GeneratedImage.org_id == org_id,
            GeneratedImage.scene_id.in_(list(scene_ids)),
            GeneratedImage.deleted_at.is_(None),
            GeneratedImage.kind.in_(sorted(PREVIEW_KINDS)),
            or_(GeneratedImage.generation_id.is_(None), Generation.status == JobStatus.succeeded.value),
        )
        .order_by(stamp.desc(), GeneratedImage.variation_index, GeneratedImage.created_at.desc())
    )
    if photo_ids is not None:
        if not photo_ids:
            return {}
        stmt = stmt.where(GeneratedImage.photo_id.in_(list(photo_ids)))
    found: dict[tuple[str, str], GeneratedImage] = {}
    for image in db.scalars(stmt).all():
        found.setdefault((str(image.scene_id), image.photo_id), image)
    return found


def preview_entries(raw: Any) -> dict[str, dict[str, Any]]:
    """``photo_id -> {image_id, set_at, set_by}`` from a raw ``area_previews`` value.

    The canonical entry is ``{image_id, set_at, set_by}``; a plain image-id string (accepted by the share page
    too) is read as ``{image_id, set_at: None, set_by: None}``; malformed entries are ignored.
    """
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out
    for photo_id, entry in raw.items():
        if isinstance(entry, dict) and isinstance(entry.get("image_id"), str) and entry["image_id"]:
            out[str(photo_id)] = {
                "image_id": entry["image_id"],
                "set_at": entry.get("set_at") if isinstance(entry.get("set_at"), str) else None,
                "set_by": entry.get("set_by") if isinstance(entry.get("set_by"), str) else None,
            }
        elif isinstance(entry, str) and entry:
            out[str(photo_id)] = {"image_id": entry, "set_at": None, "set_by": None}
    return out


def selected_previews(scene: Scene) -> dict[str, dict[str, Any]]:
    """``photo_id -> {image_id, set_at, set_by}`` from ``Scene.data.area_previews`` (see :func:`preview_entries`)."""
    return preview_entries((scene.data or {}).get("area_previews") if isinstance(scene.data, dict) else None)


def resolve_area_previews(
    db: Session, org_id: str, scene: Scene, event: Event, areas: Sequence[VenuePhoto] | None = None
) -> list[dict[str, Any]]:
    """Selected previews of *scene* resolved to image/thumb URLs plus the original photo URLs, in area order."""
    entries = selected_previews(scene)
    if not entries:
        return []
    areas = list(areas) if areas is not None else event_areas(db, org_id, event)
    area_index = {p.id: i for i, p in enumerate(areas)}
    photos = {p.id: p for p in areas}
    missing = [pid for pid in entries if pid not in photos]
    if missing:
        for photo in db.scalars(select(VenuePhoto).where(VenuePhoto.id.in_(missing))).all():
            photos.setdefault(photo.id, photo)
    images = usable_images(db, org_id, [e["image_id"] for e in entries.values()])
    rows: list[dict[str, Any]] = []
    for photo_id, entry in entries.items():
        photo = photos.get(photo_id)
        image = images.get(entry["image_id"])
        photo_ok = (
            photo is not None
            and photo.deleted_at is None
            and photo.venue_id == event.venue_id
            and photo_id in area_index
        )
        available = bool(photo_ok and image is not None and image.photo_id == photo_id)
        image_url, thumb_url = image_urls(image if available else None)
        photo_url, photo_thumb_url = photo_urls(photo if photo_ok else None)
        rows.append(
            {
                "photo_id": photo_id,
                "image_id": entry["image_id"],
                "available": available,
                "kind": image.kind if available and image is not None else None,
                "image_url": image_url,
                "thumb_url": thumb_url,
                "width": image.width if available and image is not None else None,
                "height": image.height if available and image is not None else None,
                "set_at": entry.get("set_at") if isinstance(entry.get("set_at"), str) else None,
                "set_by": entry.get("set_by") if isinstance(entry.get("set_by"), str) else None,
                "shot_type": photo.shot_type if photo is not None else None,
                "area_label": photo.area_label if photo is not None else None,
                "photo_url": photo_url,
                "photo_thumb_url": photo_thumb_url,
            }
        )
    rows.sort(key=lambda r: (area_index.get(r["photo_id"], len(area_index)), r["photo_id"]))
    return rows


def scene_thumbnails(
    db: Session, org_id: str, event: Event, scenes: Sequence[Scene], areas: Sequence[VenuePhoto] | None = None
) -> dict[str, str | None]:
    """``scene_id -> thumbnail URL``: the first valid area preview (area order), else the scene's latest image."""
    if not scenes:
        return {}
    areas = list(areas) if areas is not None else event_areas(db, org_id, event)
    area_index = {p.id: i for i, p in enumerate(areas)}
    selections = {s.id: selected_previews(s) for s in scenes}
    images = usable_images(db, org_id, [e["image_id"] for sel in selections.values() for e in sel.values()])
    latest = latest_images(db, org_id, [s.id for s in scenes], list(area_index))
    out: dict[str, str | None] = {}
    for scene in scenes:
        thumb: str | None = None
        ordered = sorted(
            (pid for pid in selections[scene.id] if pid in area_index), key=lambda pid: area_index[pid]
        )
        for photo_id in ordered:
            image = images.get(selections[scene.id][photo_id]["image_id"])
            if image is not None and image.photo_id == photo_id:
                thumb = image_urls(image)[1]
                break
        if thumb is None:
            for photo in areas:
                image = latest.get((scene.id, photo.id))
                if image is not None:
                    thumb = image_urls(image)[1]
                    break
        out[scene.id] = thumb
    return out


# ---------------------------------------------------------------------------------------------
# compare (DV-FR-50)
# ---------------------------------------------------------------------------------------------
def _item_stats(db: Session, scene_ids: Sequence[str]) -> dict[str, dict[str, int]]:
    stats = {sid: {"item_count": 0, "total_quantity": 0, "venue3d_item_count": 0, "photo_item_count": 0}
             for sid in scene_ids}
    if not scene_ids:
        return stats
    rows = db.execute(
        select(
            PlacedItem.scene_id,
            PlacedItem.space,
            func.count(PlacedItem.id),
            func.coalesce(func.sum(PlacedItem.quantity), 0),
        )
        .where(PlacedItem.scene_id.in_(list(scene_ids)))
        .group_by(PlacedItem.scene_id, PlacedItem.space)
    ).all()
    for scene_id, space, count, quantity in rows:
        entry = stats.setdefault(scene_id, {"item_count": 0, "total_quantity": 0, "venue3d_item_count": 0,
                                            "photo_item_count": 0})
        entry["item_count"] += int(count)
        entry["total_quantity"] += int(quantity or 0)
        key = "photo_item_count" if space == "photo" else "venue3d_item_count"
        entry[key] += int(count)
    return stats


def item_stats(db: Session, scene_ids: Sequence[str]) -> dict[str, dict[str, int]]:
    """Per scene: ``item_count``, ``total_quantity``, ``venue3d_item_count``, ``photo_item_count``."""
    return _item_stats(db, scene_ids)


def build_compare(
    db: Session,
    org_id: str,
    event: Event,
    scenes: Sequence[Scene],
    *,
    photo_id: str | None,
    locale: str,
    theme_names: dict[str, str | None],
) -> dict[str, Any]:
    """Compare payload for 2–4 options of *event* (see module docs)."""
    areas = event_areas(db, org_id, event)
    if photo_id is not None:
        areas = [p for p in areas if p.id == photo_id]
    scene_ids = [s.id for s in scenes]
    selections = {s.id: selected_previews(s) for s in scenes}
    selected_images = usable_images(
        db, org_id, [e["image_id"] for sel in selections.values() for e in sel.values()]
    )
    latest = latest_images(db, org_id, scene_ids, [p.id for p in areas])
    stats = _item_stats(db, scene_ids)

    scenes_out = []
    for scene in scenes:
        data = scene.data or {}
        palette = [p for p in (data.get("palette") or []) if isinstance(p, str)]
        scenes_out.append(
            {
                "id": scene.id,
                "label": scene.label,
                "name": scene.name,
                "status": scene.status,
                "is_approved": event.approved_scene_id == scene.id,
                "theme_id": scene.theme_id,
                "theme_name": theme_names.get(scene.theme_id or ""),
                "palette": palette,
                "lighting_preset": data.get("lighting_preset"),
                **stats.get(scene.id, {}),
            }
        )

    areas_out = []
    for photo in areas:
        photo_url, photo_thumb = photo_urls(photo)
        cells = []
        for scene in scenes:
            cell: dict[str, Any] | None = None
            entry = selections[scene.id].get(photo.id)
            if entry is not None:
                image = selected_images.get(entry["image_id"])
                if image is not None and image.photo_id == photo.id:
                    cell = {"source": "selected", "image": image}
            if cell is None and (scene.id, photo.id) in latest:
                cell = {"source": "latest", "image": latest[(scene.id, photo.id)]}
            if cell is not None:
                image = cell["image"]
                url, thumb = image_urls(image)
                cells.append({"scene_id": scene.id, "source": cell["source"], "is_original": False,
                              "image_id": image.id, "kind": image.kind, "image_url": url, "thumb_url": thumb,
                              "width": image.width, "height": image.height})
            else:
                cells.append({"scene_id": scene.id, "source": "original", "is_original": True, "image_id": None,
                              "kind": None, "image_url": photo_url, "thumb_url": photo_thumb,
                              "width": photo.width, "height": photo.height})
        areas_out.append(
            {
                "photo_id": photo.id,
                "shot_type": photo.shot_type,
                "shot_label": enum_label("ShotType", photo.shot_type, locale),
                "area_label": photo.area_label,
                "photo_url": photo_url,
                "photo_thumb_url": photo_thumb,
                "width": photo.width,
                "height": photo.height,
                "cells": cells,
            }
        )
    return {"event_id": event.id, "scenes": scenes_out, "areas": areas_out}


__all__ = [
    "PREVIEW_KINDS",
    "SHOT_ORDER_BY_EVENT_TYPE",
    "build_compare",
    "event_areas",
    "image_urls",
    "item_stats",
    "latest_images",
    "photo_urls",
    "preview_entries",
    "resolve_area_previews",
    "scene_thumbnails",
    "selected_previews",
    "shot_ranks",
    "signed_url",
    "sort_areas",
    "usable_images",
]
