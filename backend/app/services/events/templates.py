"""Scene templates (DV-FR-93; ARCHITECTURE §4.15): save an option as a template and apply it to another venue.

Template.data::

    {"schema": 1, "brief": {...structured brief...}, "palette": [...], "elements": {...}, "lighting_preset": ...,
     "theme_id": ..., "items": [{catalog_item_id, variant_id, space, anchor, zone_label, rel_position, absolute,
     rotation, scale, quantity, notes, shot_type}], "source_venue": {id, name, dimensions, room}}

Re-fit math (venue frame §5.1, +Y up, meters). The room is the rectangle ``room = (cx, cz, W, L)``: the
venue's ``frame_meta.room_bounds`` / ``frame_meta.bounds`` (``{"min": [x,y,z], "max": [x,y,z]}``) when set, else
``W = dimensions.width_m`` along X and ``L = dimensions.length_m`` along Z centered on the frame origin.

* save: venue3d ``rel_position = [(x − cx)/W, y, (z − cz)/L]`` (fractions of the source width/length);
  without source dimensions the absolute meters ``[x, y, z]`` are stored with ``absolute: true``.
  Photo placements keep the normalized ``[u, v]`` and the photo's ``shot_type``.
* apply: ``x' = cx' + fx·W'``, ``z' = cz' + fz·L'``, clamped inside the target room with a 0.3 m margin
  (``y`` kept, capped below the ceiling minus the margin when the ceiling height is known); without target
  dimensions the absolute source meters are kept (warning). Absolute template items are clamped into the target
  room when it is known. ``scale = {sx: W'/W, sz: L'/L}``. Photo placements go to the first target photo (area
  order) with the same ``shot_type`` (else skipped: ``no_matching_photo``); the zone with the same label is kept.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import VersionSource
from app.core.errors import AppError, NotFound, ValidationFailed
from app.core.format import NOT_SET
from app.core.i18n import t
from app.db.models.event import Event, PlacedItem, Scene, SceneVersion, Template, default_scene_data
from app.db.models.preview import GeneratedImage
from app.db.models.theme import DesignBrief
from app.db.models.venue import Venue, VenuePhoto, Zone
from app.services.access import venue_access_level
from app.services.events.areas import event_areas, selected_previews, usable_images
from app.services.events.placements import normalize_placement
from app.services.events.scenes import (
    _new_scene,
    assign_label,
    lock_event,
    normalized_scene_data,
    theme_visible,
)
from app.services.versioning import create_version
from app.storage.failures import log_storage_failure

TEMPLATE_SCHEMA = 1
ROOM_MARGIN_M = 0.3
_DIMENSION_KEYS = ("width_m", "length_m", "ceiling_height_m", "floor_area_m2")


# ---------------------------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Room:
    """Floor rectangle of a venue in its frame: center ``(cx, cz)``, width ``W`` (X) and length ``L`` (Z)."""

    cx: float
    cz: float
    width: float
    length: float
    ceiling: float | None = None

    def as_dict(self) -> dict[str, float | None]:
        return {"cx": self.cx, "cz": self.cz, "width_m": self.width, "length_m": self.length,
                "ceiling_height_m": self.ceiling}

    @classmethod
    def from_dict(cls, data: Any) -> Room | None:
        if not isinstance(data, dict):
            return None
        width, length = _positive(data.get("width_m")), _positive(data.get("length_m"))
        if width is None or length is None:
            return None
        return cls(_finite(data.get("cx")) or 0.0, _finite(data.get("cz")) or 0.0, width, length,
                   _positive(data.get("ceiling_height_m")))


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _positive(value: Any) -> float | None:
    number = _finite(value)
    return number if number is not None and number > 0 else None


def clean_dimensions(dimensions: Any) -> dict[str, float]:
    """Positive finite §4.2 dimensions only."""
    out: dict[str, float] = {}
    if isinstance(dimensions, dict):
        for key in _DIMENSION_KEYS:
            value = _positive(dimensions.get(key))
            if value is not None:
                out[key] = value
    return out


def _bounds(meta: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(meta, dict):
        return None
    for key in ("room_bounds", "bounds"):
        bounds = meta.get(key)
        if not isinstance(bounds, dict):
            continue
        lo, hi = bounds.get("min"), bounds.get("max")
        if not (isinstance(lo, (list, tuple)) and isinstance(hi, (list, tuple)) and len(lo) >= 3 and len(hi) >= 3):
            continue
        values = [_finite(lo[0]), _finite(lo[2]), _finite(hi[0]), _finite(hi[2])]
        if any(v is None for v in values):
            continue
        x0, z0, x1, z1 = values  # type: ignore[misc]
        if x1 > x0 and z1 > z0:  # type: ignore[operator]
            return x0, z0, x1, z1  # type: ignore[return-value]
    return None


def room_of(venue: Venue | None) -> Room | None:
    """The venue's floor rectangle (see module docs) or ``None`` when its size is unknown."""
    if venue is None:
        return None
    dims = clean_dimensions(venue.dimensions)
    ceiling = dims.get("ceiling_height_m")
    bounds = _bounds(venue.frame_meta)
    if bounds is not None:
        x0, z0, x1, z1 = bounds
        return Room((x0 + x1) / 2, (z0 + z1) / 2, x1 - x0, z1 - z0, ceiling)
    if "width_m" in dims and "length_m" in dims:
        return Room(0.0, 0.0, dims["width_m"], dims["length_m"], ceiling)
    return None


def to_fraction(position: list[float], room: Room) -> list[float]:
    """Venue-frame position → ``[fx, y, fz]`` fractions of the room width/length (relative to its center)."""
    x, y, z = (float(v) for v in position[:3])
    return [(x - room.cx) / room.width, y, (z - room.cz) / room.length]


def from_fraction(rel: list[float], room: Room) -> list[float]:
    """``[fx, y, fz]`` → venue-frame position in *room*."""
    fx, y, fz = (float(v) for v in rel[:3])
    return [room.cx + fx * room.width, y, room.cz + fz * room.length]


def _clamp_axis(value: float, center: float, extent: float, margin: float) -> float:
    lo, hi = center - extent / 2 + margin, center + extent / 2 - margin
    if lo > hi:  # room narrower than twice the margin
        return center
    return min(max(value, lo), hi)


def clamp_into_room(position: list[float], room: Room, margin: float = ROOM_MARGIN_M) -> tuple[list[float], bool]:
    """Clamp ``[x, y, z]`` inside *room* with *margin* (and below the ceiling when known)."""
    x, y, z = (float(v) for v in position[:3])
    nx = _clamp_axis(x, room.cx, room.width, margin)
    nz = _clamp_axis(z, room.cz, room.length, margin)
    ny = max(0.0, y)
    if room.ceiling is not None:
        ny = min(ny, max(0.0, room.ceiling - margin))
    out = [nx, ny, nz]
    changed = any(abs(a - b) > 1e-9 for a, b in zip(out, (x, y, z), strict=True))
    return out, changed


def refit_position(
    entry: dict[str, Any], source_room: Room | None, target_room: Room | None
) -> tuple[list[float], str, bool]:
    """Re-fit a venue3d template item. Returns ``(position, mode, clamped)``.

    ``mode``: ``fraction`` (scaled into the target room), ``absolute_kept`` (target size unknown: source meters
    kept), ``absolute`` (template stored meters; clamped into the target room when known).
    """
    raw = entry.get("rel_position")
    rel = [_finite(v) or 0.0 for v in list(raw)[:3]] if isinstance(raw, (list, tuple)) else []
    while len(rel) < 3:
        rel.append(0.0)
    absolute = bool(entry.get("absolute")) or source_room is None
    if absolute:
        position, mode = rel, "absolute"
    elif target_room is not None:
        position, mode = from_fraction(rel, target_room), "fraction"
    else:
        position, mode = from_fraction(rel, source_room), "absolute_kept"  # type: ignore[arg-type]
    clamped = False
    if target_room is not None:
        position, clamped = clamp_into_room(position, target_room)
    return position, mode, clamped


# ---------------------------------------------------------------------------------------------
# save as template
# ---------------------------------------------------------------------------------------------
def _floats(values: Any) -> list[float]:
    """Finite numbers of a stored JSON vector (anything else becomes 0.0)."""
    if not isinstance(values, (list, tuple)):
        return []
    return [_finite(v) or 0.0 for v in values]


def _template_item(
    item: PlacedItem, room: Room | None, photos: dict[str, VenuePhoto], zones: dict[str, Zone]
) -> dict[str, Any]:
    zone = zones.get(item.zone_id or "")
    photo = photos.get(item.photo_id or "")
    entry: dict[str, Any] = {
        "catalog_item_id": item.catalog_item_id,
        "variant_id": item.variant_id,
        "space": item.space,
        "anchor": item.anchor,
        "zone_label": zone.label if zone is not None else None,
        "rotation": _floats(item.rotation),
        "scale": _floats(item.scale),
        "quantity": int(item.quantity or 1),
        "notes": item.notes,
        "shot_type": photo.shot_type if photo is not None else None,
    }
    position = _floats(item.position)
    if item.space == "venue3d":
        if room is not None and len(position) >= 3:
            entry["rel_position"] = to_fraction(position, room)
            entry["absolute"] = False
        else:
            entry["rel_position"] = (position + [0.0, 0.0, 0.0])[:3]
            entry["absolute"] = True
    else:
        entry["rel_position"] = (position + [0.5, 0.5])[:2]
        entry["absolute"] = False
    return entry


def _copy_thumbnail(db: Session, ctx: OrgContext, scene: Scene, event: Event, template: Template) -> str | None:
    """Copy the thumbnail of the first valid area preview (area order) into the template's storage folder."""
    from app.storage import get_storage, join_key

    selections = selected_previews(scene)
    if not selections:
        return None
    areas = event_areas(db, ctx.org.id, event)
    order = {p.id: i for i, p in enumerate(areas)}
    images = usable_images(db, ctx.org.id, [e["image_id"] for e in selections.values()])
    for photo_id in sorted(selections, key=lambda pid: (order.get(pid, len(order)), pid)):
        image: GeneratedImage | None = images.get(selections[photo_id]["image_id"])
        if image is None or image.photo_id != photo_id:
            continue
        storage = get_storage()
        for key in (image.thumb_key, image.image_key):
            if not key:
                continue
            try:
                data = storage.get(key)
            except Exception as exc:
                log_storage_failure("read", exc)
                continue
            ext = key.rsplit(".", 1)[-1].lower() if "." in key.rsplit("/", 1)[-1] else "jpg"
            if ext not in ("jpg", "jpeg", "png", "webp"):
                ext = "jpg"
            content_type = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[ext]
            new_key = join_key("orgs", ctx.org.id, "templates", template.id, f"thumb.{ext}")
            storage.put(new_key, data, content_type)
            return new_key
    return None


def save_as_template(
    db: Session, ctx: OrgContext, scene: Scene, *, name: str, description: str | None, tags: list[str]
) -> Template:
    """Create a template from *scene* (the caller commits)."""
    event = db.get(Event, scene.event_id)
    if event is None:  # pragma: no cover - FK guarantees existence
        raise NotFound("event.not_found")
    venue = db.get(Venue, event.venue_id)
    room = room_of(venue)
    items = db.scalars(
        select(PlacedItem).where(PlacedItem.scene_id == scene.id).order_by(PlacedItem.sort_order, PlacedItem.created_at)
    ).all()
    photo_ids = {i.photo_id for i in items if i.photo_id}
    zone_ids = {i.zone_id for i in items if i.zone_id}
    photos = (
        {p.id: p for p in db.scalars(select(VenuePhoto).where(VenuePhoto.id.in_(photo_ids))).all()}
        if photo_ids
        else {}
    )
    zones = {z.id: z for z in db.scalars(select(Zone).where(Zone.id.in_(zone_ids))).all()} if zone_ids else {}
    brief = db.get(DesignBrief, scene.brief_id) if scene.brief_id else None
    data = normalized_scene_data(scene.data)
    template_data = {
        "schema": TEMPLATE_SCHEMA,
        "brief": copy.deepcopy(brief.structured or {}) if brief is not None and brief.org_id == ctx.org.id else {},
        "palette": list(data.get("palette") or []),
        "elements": copy.deepcopy(data.get("elements") or {}),
        "lighting_preset": data.get("lighting_preset"),
        "theme_id": scene.theme_id,
        "items": [_template_item(item, room, photos, zones) for item in items],
        "source_venue": {
            "id": venue.id if venue is not None else None,
            "name": venue.name if venue is not None else None,
            "dimensions": clean_dimensions(venue.dimensions if venue is not None else None),
            "room": room.as_dict() if room is not None else None,
        },
    }
    unique_tags: list[str] = []
    for tag in tags:
        if tag not in unique_tags:
            unique_tags.append(tag)
    template = Template(
        org_id=ctx.org.id,
        name=name,
        description=(description or "").strip() or None,
        source_scene_id=scene.id,
        source_venue_id=venue.id if venue is not None else None,
        data=template_data,
        tags=unique_tags,
        created_by=ctx.user.id,
    )
    db.add(template)
    db.flush()
    template.thumbnail_key = _copy_thumbnail(db, ctx, scene, event, template)
    db.flush()
    return template


# ---------------------------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------------------------
def _skip(report: dict[str, Any], entry: dict[str, Any], reason: str, locale: str, **params: Any) -> None:
    report["skipped"].append(
        {
            "catalog_item_id": entry.get("catalog_item_id"),
            "reason": reason,
            "message": t(f"events.fit.{reason}", locale, **params),
            "space": entry.get("space"),
            "shot_type": entry.get("shot_type"),
        }
    )


def _warn(report: dict[str, Any], code: str, locale: str, *, catalog_item_id: str | None = None,
          count: int | None = None, **params: Any) -> None:
    if count is not None:
        params["count"] = count
    report["warnings"].append(
        {"code": code, "message": t(f"events.fit.{code}", locale, **params), "catalog_item_id": catalog_item_id,
         "count": count}
    )


def _vector(value: Any, length: int, default: list[float]) -> list[float]:
    if isinstance(value, (list, tuple)) and len(value) >= length:
        try:
            return [float(v) for v in value[:length]]
        except (TypeError, ValueError):
            return list(default)
    return list(default)


def apply_template(
    db: Session,
    ctx: OrgContext,
    template: Template,
    event: Event,
    *,
    label: str | None = None,
    name: str | None = None,
) -> tuple[Scene, dict[str, Any], SceneVersion]:
    """Create a new option of *event* from *template*, re-fitted to the event's venue (the caller commits).

    Returns ``(scene, fit_report, version)`` with ``fit_report = {placed, skipped: [{catalog_item_id, reason,
    message, space, shot_type}], scale: {sx, sz}, warnings: [{code, message, catalog_item_id, count}]}``.
    """
    locale = ctx.locale
    data = template.data if isinstance(template.data, dict) else {}
    venue = db.get(Venue, event.venue_id)
    target_room = room_of(venue)
    source_info = data.get("source_venue") if isinstance(data.get("source_venue"), dict) else {}
    source_room = Room.from_dict(source_info.get("room")) or room_of_dimensions(source_info.get("dimensions"))
    venue_level = venue_access_level(db, ctx.org.id, venue) if venue is not None else None
    areas = event_areas(db, ctx.org.id, event) if venue_level is not None else []
    first_by_shot: dict[str, VenuePhoto] = {}
    for photo in areas:
        first_by_shot.setdefault(photo.shot_type, photo)
    zone_cache: dict[str, dict[str, str]] = {}

    def zone_for(photo: VenuePhoto, label_name: str | None) -> str | None:
        if not label_name:
            return None
        if photo.id not in zone_cache:
            mapping: dict[str, str] = {}
            for zone in db.scalars(select(Zone).where(Zone.photo_id == photo.id).order_by(Zone.created_at)).all():
                mapping.setdefault(zone.label, zone.id)
            zone_cache[photo.id] = mapping
        return zone_cache[photo.id].get(label_name)

    lock_event(db, event)
    scene_data = default_scene_data()
    scene_data["palette"] = [p for p in (data.get("palette") or []) if isinstance(p, str)]
    scene_data["elements"] = copy.deepcopy(data.get("elements")) if isinstance(data.get("elements"), dict) else {}
    if data.get("lighting_preset") in ("day", "evening"):
        scene_data["lighting_preset"] = data["lighting_preset"]
    scene = _new_scene(ctx, event, assign_label(db, event, label), name or template.name, scene_data)
    report: dict[str, Any] = {"placed": 0, "skipped": [], "scale": {"sx": None, "sz": None}, "warnings": []}
    theme = theme_visible(db, ctx.org.id, data.get("theme_id"))
    if theme is not None:
        scene.theme_id = theme.id
    elif data.get("theme_id"):
        _warn(report, "theme_unavailable", locale)
    db.add(scene)
    db.flush()

    brief = data.get("brief")
    if isinstance(brief, dict) and brief:
        brief_row = DesignBrief(
            org_id=ctx.org.id,
            event_id=event.id,
            scene_id=scene.id,
            theme_id=scene.theme_id,
            source_text="",
            locale=str(brief.get("locale") or locale) if brief.get("locale") in ("id", "en") else locale,
            structured=copy.deepcopy(brief),
            source="manual",
            created_by=ctx.user.id,
        )
        db.add(brief_row)
        db.flush()
        scene.brief_id = brief_row.id

    if source_room is not None and target_room is not None:
        report["scale"] = {"sx": target_room.width / source_room.width, "sz": target_room.length / source_room.length}

    entries = [e for e in (data.get("items") or []) if isinstance(e, dict)]
    clamped = 0
    has_venue3d = False
    photo_skipped_for_access = False
    for index, entry in enumerate(entries):
        space = entry.get("space") if entry.get("space") in ("venue3d", "photo") else "venue3d"
        was_clamped = False
        values: dict[str, Any] = {
            "catalog_item_id": entry.get("catalog_item_id"),
            "variant_id": entry.get("variant_id"),
            "space": space,
            "anchor": entry.get("anchor"),
            "quantity": entry.get("quantity") if isinstance(entry.get("quantity"), int) else 1,
            "notes": entry.get("notes"),
            "sort_order": index,
        }
        if space == "photo":
            if venue_level is None:
                photo_skipped_for_access = True
            photo = first_by_shot.get(str(entry.get("shot_type") or ""))
            if photo is None:
                _skip(report, entry, "no_matching_photo", locale, shot_type=entry.get("shot_type") or NOT_SET)
                continue
            values.update(
                photo_id=photo.id,
                zone_id=zone_for(photo, entry.get("zone_label")),
                position=_vector(entry.get("rel_position"), 2, [0.5, 0.75]),
                rotation=_vector(entry.get("rotation"), 1, [0.0]),
                scale=_vector(entry.get("scale"), 3, [1.0, 1.0, 1.0]),
            )
        else:
            has_venue3d = True
            position, _mode, was_clamped = refit_position(entry, source_room, target_room)
            values.update(
                position=position,
                rotation=_vector(entry.get("rotation"), 4, [0.0, 0.0, 0.0, 1.0]),
                scale=_vector(entry.get("scale"), 3, [1.0, 1.0, 1.0]),
            )
        try:
            try:
                normalized = normalize_placement(db, scene, values)
            except ValidationFailed as exc:
                if exc.code != "events.variant_mismatch":
                    raise
                normalized = normalize_placement(db, scene, {**values, "variant_id": None})
                _warn(report, "variant_unavailable", locale, catalog_item_id=entry.get("catalog_item_id"))
        except NotFound:
            _skip(report, entry, "item_unavailable", locale)
            continue
        except ValidationFailed as exc:
            _skip(report, entry, "item_archived" if exc.code == "events.item_archived" else "invalid_placement", locale)
            continue
        except AppError:
            _skip(report, entry, "invalid_placement", locale)
            continue
        db.add(PlacedItem(scene_id=scene.id, updated_by=ctx.user.id, **normalized))
        db.flush()
        report["placed"] += 1
        clamped += int(was_clamped)

    if has_venue3d:
        if source_room is None:
            _warn(report, "source_dimensions_missing", locale)
        elif target_room is None:
            _warn(report, "target_dimensions_missing", locale)
    if clamped:
        _warn(report, "clamped", locale, count=clamped)
    if photo_skipped_for_access:
        _warn(report, "venue_not_accessible", locale)

    version = create_version(
        db,
        scene,
        message=t("events.version_from_template", locale, name=template.name),
        source=VersionSource.template,
        user_id=ctx.user.id,
    )
    return scene, report, version


def room_of_dimensions(dimensions: Any) -> Room | None:
    """A room centered on the origin from §4.2 dimensions (``None`` without width and length)."""
    dims = clean_dimensions(dimensions)
    if "width_m" in dims and "length_m" in dims:
        return Room(0.0, 0.0, dims["width_m"], dims["length_m"], dims.get("ceiling_height_m"))
    return None


def delete_template_files(template: Template) -> None:
    """Remove the template's stored thumbnail (idempotent; storage errors are ignored)."""
    if not template.thumbnail_key:
        return
    try:
        from app.storage import get_storage

        get_storage().delete(template.thumbnail_key)
    except Exception as exc:  # pragma: no cover - best effort
        log_storage_failure("delete", exc)


def get_template_or_404(db: Session, ctx: OrgContext, template_id: str) -> Template:
    template = db.get(Template, template_id) if isinstance(template_id, str) else None
    if template is None or template.org_id != ctx.org.id:
        raise NotFound("events.template_not_found")
    return template


__all__ = [
    "ROOM_MARGIN_M",
    "TEMPLATE_SCHEMA",
    "Room",
    "apply_template",
    "clamp_into_room",
    "clean_dimensions",
    "delete_template_files",
    "from_fraction",
    "get_template_or_404",
    "refit_position",
    "room_of",
    "room_of_dimensions",
    "save_as_template",
    "to_fraction",
]
