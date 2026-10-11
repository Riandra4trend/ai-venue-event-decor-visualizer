"""Options A–F of an event (DV-FR-50/92): labels, creation, duplication, Scene.data merge, revision checks.

* :func:`assign_label` – first free label A..F among the event's non-deleted options (409
  ``events.too_many_options`` beyond 6, 409 ``events.label_taken`` for a used requested label); concurrent
  creations are serialized per event (:func:`lock_event`).
* :func:`create_blank_scene`, :func:`create_scene_from_theme` (palette / elements / mood copied into ``data``),
  :func:`duplicate_scene` (data, brief copy and placed items); templates live in :mod:`.templates`.
* :func:`merge_scene_data` – deep merge of a §4.13 patch with validation of recolors and area previews.
* :func:`lock_revision` – optimistic concurrency: 409 ``scene.revision_conflict`` (details: current scene) when
  ``base_revision`` is stale; the conditional UPDATE also serializes concurrent writers of the scene.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import VersionSource
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.i18n import t
from app.core.timeutil import to_iso, utcnow
from app.db.models.event import Event, PlacedItem, Scene, SceneVersion, default_scene_data
from app.db.models.preview import GeneratedImage
from app.db.models.theme import DesignBrief, Theme
from app.db.models.venue import Venue, VenuePhoto, Zone
from app.imaging.color import normalize_hex
from app.services.access import photo_access_level
from app.services.events.areas import PREVIEW_KINDS, preview_entries
from app.services.versioning import RESTORABLE_ITEM_FIELDS, create_version

MAX_OPTIONS = 6
LABELS: tuple[str, ...] = ("A", "B", "C", "D", "E", "F")
SCENE_DATA_KEYS: tuple[str, ...] = (
    "palette", "elements", "lighting_preset", "recolors", "area_previews", "measurements", "notes",
)
_MEASUREMENT_DEFAULTS: dict[str, Any] = {"aisle_length_m": None, "ceiling_area_m2": None, "density": "medium"}
_MAX_ZONE_KEY_LENGTH = 64


# ---------------------------------------------------------------------------------------------
# lookups
# ---------------------------------------------------------------------------------------------
def get_theme_or_404(db: Session, ctx: OrgContext, theme_id: str) -> Theme:
    """A global preset or one of the organization's themes (404 ``events.theme_not_found``)."""
    theme = db.get(Theme, theme_id) if isinstance(theme_id, str) and theme_id else None
    if theme is None or (theme.org_id is not None and theme.org_id != ctx.org.id):
        raise NotFound("events.theme_not_found")
    return theme


def theme_visible(db: Session, org_id: str, theme_id: str | None) -> Theme | None:
    """The theme when it still exists and is visible to *org_id*, else ``None``."""
    if not theme_id:
        return None
    theme = db.get(Theme, theme_id)
    if theme is None or (theme.org_id is not None and theme.org_id != org_id):
        return None
    return theme


def theme_name(theme: Theme | None, locale: str) -> str | None:
    """Localized theme name (falls back to the other language, then the key)."""
    if theme is None:
        return None
    names = theme.name if isinstance(theme.name, dict) else {}
    other = "en" if locale == "id" else "id"
    return str(names.get(locale) or names.get(other) or theme.key)


def get_brief_or_404(db: Session, ctx: OrgContext, brief_id: str) -> DesignBrief:
    brief = db.get(DesignBrief, brief_id) if isinstance(brief_id, str) and brief_id else None
    if brief is None or brief.org_id != ctx.org.id:
        raise NotFound("events.brief_not_found")
    return brief


def active_scenes(db: Session, event_id: str) -> list[Scene]:
    """Non-deleted options of an event ordered by label."""
    return list(
        db.scalars(
            select(Scene)
            .where(Scene.event_id == event_id, Scene.deleted_at.is_(None))
            .order_by(Scene.label, Scene.created_at)
        ).all()
    )


# ---------------------------------------------------------------------------------------------
# locking & labels
# ---------------------------------------------------------------------------------------------
def lock_event(db: Session, event: Event) -> None:
    """Serialize writers of *event* (row lock on PostgreSQL; the write lock on SQLite)."""
    db.execute(
        update(Event)
        .where(Event.id == event.id)
        .values(updated_at=Event.updated_at)
        .execution_options(synchronize_session=False)
    )


def assign_label(db: Session, event: Event, requested: str | None) -> str:
    """Label for a new option of *event* (call after :func:`lock_event`)."""
    used = {s.label for s in active_scenes(db, event.id)}
    if len(used) >= MAX_OPTIONS:
        raise Conflict("events.too_many_options", params={"max_options": MAX_OPTIONS})
    if requested:
        label = requested.strip().upper()
        if label not in LABELS:  # pragma: no cover - the schema validates A–F
            raise ValidationFailed("events.invalid_scene_data", params={"field": "label"}, details={"field": "label"})
        if label in used:
            raise Conflict("events.label_taken", params={"label": label}, details={"label": label})
        return label
    for label in LABELS:
        if label not in used:
            return label
    raise Conflict("events.too_many_options", params={"max_options": MAX_OPTIONS})  # pragma: no cover


def lock_revision(
    db: Session, scene: Scene, base_revision: int, conflict_details: Callable[[Scene], dict[str, Any]]
) -> None:
    """409 ``scene.revision_conflict`` unless the scene is still at *base_revision*.

    The conditional UPDATE locks the scene row (PostgreSQL) / takes the write lock (SQLite) until the caller
    commits, so two writers with the same base revision cannot both succeed.
    """
    scene_id = scene.id
    result = db.execute(
        update(Scene)
        .where(Scene.id == scene_id, Scene.revision == int(base_revision))
        .values(revision=Scene.revision, updated_at=Scene.updated_at)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:
        return
    db.rollback()
    current = db.get(Scene, scene_id, populate_existing=True)
    if current is None or current.deleted_at is not None:
        raise NotFound("scene.not_found")
    raise Conflict(
        "scene.revision_conflict",
        details={"revision": current.revision, "base_revision": int(base_revision), **conflict_details(current)},
    )


# ---------------------------------------------------------------------------------------------
# scene data
# ---------------------------------------------------------------------------------------------
def normalized_scene_data(data: Any) -> dict[str, Any]:
    """A complete §4.13 dict (missing keys filled with defaults); deep copy of *data*."""
    base = default_scene_data()
    if isinstance(data, dict):
        for key, value in data.items():
            base[key] = copy.deepcopy(value)
    measurements = base.get("measurements")
    base["measurements"] = {**_MEASUREMENT_DEFAULTS, **(measurements if isinstance(measurements, dict) else {})}
    for key in ("elements", "recolors", "area_previews"):
        if not isinstance(base.get(key), dict):
            base[key] = {}
    if not isinstance(base.get("palette"), list):
        base["palette"] = []
    return base


def palette_from_theme(theme: Theme) -> list[str]:
    out: list[str] = []
    for entry in theme.palette or []:
        raw = entry.get("hex") if isinstance(entry, dict) else entry
        try:
            color = normalize_hex(raw)
        except (TypeError, ValueError):
            continue
        if color not in out:
            out.append(color)
    return out


def elements_from_theme(theme: Theme, locale: str) -> dict[str, list[dict[str, Any]]]:
    """Theme elements (zone → list[Element]) as §4.8 element objects; ``notes_i18n`` becomes localized ``notes``."""
    out: dict[str, list[dict[str, Any]]] = {}
    raw = theme.elements if isinstance(theme.elements, dict) else {}
    for zone, entries in raw.items():
        if not isinstance(entries, list):
            continue
        elements = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("element"), str):
                continue
            notes = entry.get("notes") if isinstance(entry.get("notes"), str) else ""
            translations = entry.get("notes_i18n")
            if not notes and isinstance(translations, dict):
                notes = str(translations.get(locale) or translations.get("en") or translations.get("id") or "")
            elements.append(
                {
                    "element": entry["element"],
                    "params": copy.deepcopy(entry["params"]) if isinstance(entry.get("params"), dict) else {},
                    "catalog_item_ids": [i for i in (entry.get("catalog_item_ids") or []) if isinstance(i, str)],
                    "notes": notes,
                }
            )
        if elements:
            out[str(zone)] = elements
    return out


def _photo_of_event(db: Session, event: Event, photo_id: str) -> VenuePhoto | None:
    photo = db.get(VenuePhoto, photo_id) if isinstance(photo_id, str) else None
    venue = db.get(Venue, event.venue_id)
    if (
        photo is None
        or venue is None
        or photo.deleted_at is not None
        or photo.venue_id != event.venue_id
        or photo_access_level(db, event.org_id, photo, venue) is None
    ):
        return None
    return photo


def _invalid_data(field: str, **details: Any) -> ValidationFailed:
    return ValidationFailed("events.invalid_scene_data", params={"field": field}, details={"field": field, **details})


def _preview_error(reason: str, photo_id: str, **details: Any) -> ValidationFailed:
    return ValidationFailed(
        "events.preview_invalid", params={"reason": reason}, details={"photo_id": photo_id, "reason": reason, **details}
    )


def merge_scene_data(
    db: Session, ctx: OrgContext, scene: Scene, event: Event, patch: dict[str, Any]
) -> dict[str, Any]:
    """Return a new ``Scene.data`` with *patch* (``SceneDataPatch.model_dump(exclude_unset=True)``) merged in."""
    data = normalized_scene_data(scene.data)
    if "palette" in patch and patch["palette"] is not None:
        palette: list[str] = []
        for color in patch["palette"]:
            if color not in palette:
                palette.append(color)
        data["palette"] = palette
    if "lighting_preset" in patch and patch["lighting_preset"] is not None:
        data["lighting_preset"] = patch["lighting_preset"]
    if "notes" in patch and patch["notes"] is not None:
        data["notes"] = patch["notes"]
    if "elements" in patch and patch["elements"] is not None:
        elements = dict(data["elements"])
        for zone, value in patch["elements"].items():
            key = str(zone).strip()
            if not key or len(key) > _MAX_ZONE_KEY_LENGTH:
                raise _invalid_data("elements", zone=str(zone)[:80])
            if value is None:
                elements.pop(key, None)
            else:
                elements[key] = [
                    {
                        "element": str(el["element"]),
                        "params": copy.deepcopy(el.get("params") or {}),
                        "catalog_item_ids": list(el.get("catalog_item_ids") or []),
                        "notes": el.get("notes") or "",
                    }
                    for el in value
                ]
        data["elements"] = elements
    if "recolors" in patch and patch["recolors"] is not None:
        recolors = dict(data["recolors"])
        for photo_id, value in patch["recolors"].items():
            if value is None:
                recolors.pop(photo_id, None)
                continue
            photo = _photo_of_event(db, event, photo_id)
            if photo is None:
                raise _invalid_data("recolors", photo_id=photo_id, reason="photo_not_in_venue")
            zone_ids = {z for z in db.scalars(select(Zone.id).where(Zone.photo_id == photo.id)).all()}
            entries = []
            for entry in value:
                if entry["zone_id"] not in zone_ids:
                    raise _invalid_data(
                        "recolors", photo_id=photo_id, zone_id=entry["zone_id"], reason="zone_not_in_photo"
                    )
                entries.append({"zone_id": entry["zone_id"], "hex": entry["hex"],
                                "strength": float(entry.get("strength", 1.0))})
            recolors[photo_id] = entries
        data["recolors"] = recolors
    if "area_previews" in patch and patch["area_previews"] is not None:
        previews = dict(data["area_previews"])
        for photo_id, value in patch["area_previews"].items():
            if value is None:
                previews.pop(photo_id, None)
                continue
            image_id = value if isinstance(value, str) else value.get("image_id")
            if not isinstance(image_id, str) or not image_id:
                raise _preview_error("image", photo_id)
            if _photo_of_event(db, event, photo_id) is None:
                raise _preview_error("photo", photo_id)
            image = db.get(GeneratedImage, image_id)
            if image is None or image.org_id != ctx.org.id or image.deleted_at is not None:
                raise _preview_error("image", photo_id, image_id=image_id)
            if image.photo_id != photo_id:
                raise _preview_error("photo_mismatch", photo_id, image_id=image_id)
            if image.kind not in PREVIEW_KINDS:
                raise _preview_error("kind", photo_id, image_id=image_id)
            previous = preview_entries({photo_id: previews.get(photo_id)}).get(photo_id)
            if previous is not None and previous["image_id"] == image_id:
                previews[photo_id] = previous  # unchanged selection keeps its set_at / set_by
                continue
            previews[photo_id] = {"image_id": image_id, "set_at": to_iso(utcnow()), "set_by": ctx.user.id}
        data["area_previews"] = previews
    if "measurements" in patch and patch["measurements"] is not None:
        measurements = dict(data["measurements"])
        for key, value in patch["measurements"].items():
            if key == "density" and value is None:
                continue
            measurements[key] = value
        data["measurements"] = measurements
    return data


# ---------------------------------------------------------------------------------------------
# creation
# ---------------------------------------------------------------------------------------------
def _new_scene(
    ctx: OrgContext, event: Event, label: str, name: str | None, data: dict[str, Any] | None = None
) -> Scene:
    return Scene(
        event_id=event.id,
        label=label,
        name=(name or t("events.default_option_name", ctx.locale, label=label))[:200],
        status="draft",
        revision=0,
        data=data if data is not None else default_scene_data(),
        created_by=ctx.user.id,
    )


def create_blank_scene(db: Session, ctx: OrgContext, event: Event, *, name: str | None, label: str | None) -> Scene:
    lock_event(db, event)
    scene = _new_scene(ctx, event, assign_label(db, event, label), name)
    db.add(scene)
    db.flush()
    return scene


def create_scene_from_theme(
    db: Session, ctx: OrgContext, event: Event, theme: Theme, *, name: str | None, label: str | None
) -> tuple[Scene, SceneVersion]:
    """New option with the theme's palette, elements and mood (``lighting_preset``) and ``theme_id``."""
    lock_event(db, event)
    data = default_scene_data()
    data["palette"] = palette_from_theme(theme)
    data["elements"] = elements_from_theme(theme, ctx.locale)
    if theme.mood in ("day", "evening"):
        data["lighting_preset"] = theme.mood
    label = assign_label(db, event, label)
    scene = _new_scene(ctx, event, label, name or theme_name(theme, ctx.locale), data)
    scene.theme_id = theme.id
    db.add(scene)
    db.flush()
    version = create_version(
        db,
        scene,
        message=t("events.version_from_theme", ctx.locale, name=theme_name(theme, ctx.locale) or theme.key),
        source=VersionSource.auto,
        user_id=ctx.user.id,
    )
    return scene, version


def clone_brief(
    db: Session, brief_id: str | None, *, org_id: str, event_id: str, scene_id: str, user_id: str
) -> str | None:
    """Copy a design brief for a new option (briefs are never shared between options)."""
    if not brief_id:
        return None
    brief = db.get(DesignBrief, brief_id)
    if brief is None or brief.org_id != org_id:
        return None
    copy_row = DesignBrief(
        org_id=org_id,
        event_id=event_id,
        scene_id=scene_id,
        theme_id=brief.theme_id,
        source_text=brief.source_text or "",
        locale=brief.locale,
        structured=copy.deepcopy(brief.structured or {}),
        source=brief.source,
        model=brief.model,
        created_by=user_id,
    )
    db.add(copy_row)
    db.flush()
    return copy_row.id


def duplicate_scene(
    db: Session, ctx: OrgContext, source: Scene, *, name: str | None, label: str | None
) -> tuple[Scene, SceneVersion]:
    """Copy *source* (data, theme, brief copy, placed items) into a new draft option of the same event."""
    event = db.get(Event, source.event_id)
    if event is None:  # pragma: no cover - FK guarantees existence
        raise NotFound("event.not_found")
    lock_event(db, event)
    new_label = assign_label(db, event, label)
    scene = _new_scene(
        ctx, event, new_label, name or t("events.copy_name", ctx.locale, name=source.name or source.label),
        normalized_scene_data(source.data),
    )
    scene.theme_id = source.theme_id
    db.add(scene)
    db.flush()
    scene.brief_id = clone_brief(
        db, source.brief_id, org_id=ctx.org.id, event_id=event.id, scene_id=scene.id, user_id=ctx.user.id
    )
    items = db.scalars(
        select(PlacedItem)
        .where(PlacedItem.scene_id == source.id)
        .order_by(PlacedItem.sort_order, PlacedItem.created_at)
    ).all()
    for item in items:
        db.add(
            PlacedItem(
                scene_id=scene.id,
                updated_by=ctx.user.id,
                **{field: copy.deepcopy(getattr(item, field)) for field in RESTORABLE_ITEM_FIELDS},
            )
        )
    db.flush()
    version = create_version(
        db,
        scene,
        message=t("events.version_duplicated", ctx.locale, label=source.label),
        source=VersionSource.auto,
        user_id=ctx.user.id,
    )
    return scene, version


def scene_uses_venue_photos(db: Session, event: Event) -> bool:
    """True when a non-deleted option of *event* has photo placements, area previews or recolors."""
    scenes = active_scenes(db, event.id)
    if not scenes:
        return False
    for scene in scenes:
        data = scene.data or {}
        if (data.get("area_previews") or {}) or (data.get("recolors") or {}):
            return True
    found = db.scalar(
        select(PlacedItem.id)
        .where(
            PlacedItem.scene_id.in_([s.id for s in scenes]),
            or_(PlacedItem.space == "photo", PlacedItem.photo_id.is_not(None)),
        )
        .limit(1)
    )
    return found is not None


__all__ = [
    "LABELS",
    "MAX_OPTIONS",
    "SCENE_DATA_KEYS",
    "active_scenes",
    "assign_label",
    "clone_brief",
    "create_blank_scene",
    "create_scene_from_theme",
    "duplicate_scene",
    "elements_from_theme",
    "get_brief_or_404",
    "get_theme_or_404",
    "lock_event",
    "lock_revision",
    "merge_scene_data",
    "normalized_scene_data",
    "palette_from_theme",
    "scene_uses_venue_photos",
    "theme_name",
    "theme_visible",
]
