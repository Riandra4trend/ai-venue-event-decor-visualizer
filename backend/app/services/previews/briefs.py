"""Effective design brief and target zones of a preview request.

Brief precedence (each layer overrides the previous one, ARCHITECTURE §4.8 / §4.13):

1. ``body.brief_id`` or ``scene.brief_id`` (a ``DesignBrief`` of the organization), else the scene's theme
   (global preset or organization theme) as a brief, else an empty brief;
2. the scene's ``data.palette`` / ``data.elements`` / ``data.lighting_preset``;
3. the request's ``palette`` / ``elements``.

Target zones: ``zone_ids`` when given (must belong to the photo), else every photo zone named by a brief zone
key (label, alias such as ``tables`` → ``table`` or display name). Region edits only target their region
(plus explicit ``zone_ids``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.edit.common import apply_overrides, normalize_brief, zone_match_rank
from app.core.errors import NotFound, ValidationFailed
from app.db.models.event import Scene
from app.db.models.theme import DesignBrief, Theme
from app.db.models.venue import VenuePhoto, Zone

__all__ = ["Target", "effective_brief", "photo_zones", "resolve_targets", "zone_plan"]


@dataclass
class Target:
    zone: Zone
    key: str
    elements: list[dict[str, Any]] = field(default_factory=list)


def photo_zones(db: Session, photo: VenuePhoto) -> list[Zone]:
    return list(db.scalars(select(Zone).where(Zone.photo_id == photo.id).order_by(Zone.created_at, Zone.id)).all())


def _theme_as_brief(theme: Theme, locale: str) -> dict[str, Any]:
    name = theme.name if isinstance(theme.name, dict) else {}
    return {
        "title": name.get(locale) or name.get("en") or theme.key,
        "theme_key": theme.key,
        "style_tags": theme.style_tags or [],
        "adat": theme.adat,
        "mood": theme.mood,
        "palette": theme.palette or [],
        "flowers": theme.flowers or [],
        "materials": theme.materials or [],
        "zones": {str(k): {"elements": v} for k, v in (theme.elements or {}).items()},
    }


def effective_brief(
    db: Session,
    org_id: str,
    *,
    brief_id: str | None,
    scene: Scene | None,
    palette: Sequence[str] | None = None,
    elements: Mapping[str, Any] | None = None,
    locale: str = "id",
) -> tuple[dict[str, Any], str | None]:
    """``(brief, brief_id_used)``; 404 ``previews.brief_not_found`` for an explicit brief of another org."""
    raw: Any = None
    used: str | None = None
    if brief_id:
        row = db.get(DesignBrief, brief_id)
        if row is None or row.org_id != org_id:
            raise NotFound("previews.brief_not_found")
        raw, used = row.structured, row.id
    elif scene is not None and scene.brief_id:
        row = db.get(DesignBrief, scene.brief_id)
        if row is not None and row.org_id == org_id:
            raw, used = row.structured, row.id
    if raw is None and scene is not None and scene.theme_id:
        theme = db.get(Theme, scene.theme_id)
        if theme is not None and (theme.org_id is None or theme.org_id == org_id):
            raw = _theme_as_brief(theme, locale)
    brief = normalize_brief(raw)
    if scene is not None:
        data = scene.data if isinstance(scene.data, dict) else {}
        palette_data = data.get("palette") if isinstance(data.get("palette"), list) else None
        elements_data = data.get("elements") if isinstance(data.get("elements"), dict) else None
        mood = data.get("lighting_preset") if data.get("lighting_preset") in ("day", "evening") else None
        brief = apply_overrides(brief, palette=palette_data or None, elements=elements_data or None, mood=mood)
    brief = apply_overrides(brief, palette=list(palette) if palette else None, elements=elements or None)
    return brief, used


def _zone_keys(brief: Mapping[str, Any]) -> list[str]:
    keys = [k for k, v in (brief.get("zones") or {}).items() if v.get("elements")]
    for match in brief.get("catalog_matches") or []:
        if match.get("zone"):
            keys.append(str(match["zone"]))
    return list(dict.fromkeys(keys))


def _elements_for(zone: Zone, brief: Mapping[str, Any]) -> tuple[int, list[dict[str, Any]], str]:
    best, elements, best_key = 0, [], zone.label
    for key in _zone_keys(brief):
        rank = zone_match_rank(key, zone.label, zone.display_name)
        if not rank or rank < best:
            continue
        entry = (brief.get("zones") or {}).get(key) or {}
        if rank > best:
            best, elements, best_key = rank, [], key
        elements += list(entry.get("elements") or [])
    return best, elements, best_key


def resolve_targets(zones: Sequence[Zone], brief: Mapping[str, Any], zone_ids: Sequence[str] | None, *,
                    mode: str) -> list[Target]:
    """Zones the request decorates with the brief elements for each (see the module docstring)."""
    by_id = {z.id: z for z in zones}
    targets: list[Target] = []
    if zone_ids is not None:
        for zid in zone_ids:
            zone = by_id.get(zid)
            if zone is None:
                raise ValidationFailed("previews.zone_not_in_photo", params={"zone_id": zid}, details={"zone_id": zid})
            _, elements, key = _elements_for(zone, brief)
            targets.append(Target(zone, key, elements))
        return targets
    if mode == "region_edit":
        return []
    for zone in zones:
        rank, elements, key = _elements_for(zone, brief)
        if rank:
            targets.append(Target(zone, key, elements))
    return targets


def zone_plan(targets: Sequence[Target]) -> dict[str, dict[str, Any]]:
    """``{zone_id: {key, label, elements}}`` (stored on the generation; editors read it from the brief)."""
    return {t.zone.id: {"key": t.key, "label": t.zone.label, "elements": list(t.elements)} for t in targets}
