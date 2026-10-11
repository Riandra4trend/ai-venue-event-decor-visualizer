"""Design briefs (DV-FR-21/22): parse free text, build from a theme, read and edit.

``parse_brief`` (``POST /briefs/parse``):

1. resolve the context – base theme (``theme_id``, else the preset chosen from the text: adat > explicit theme
   names > event type > style words > colors), event (type, guest count), zone labels/display names of the
   event venue's photos, reference-image cues;
2. **Path A** (Gemini available for the organization): ``flash`` + ``search_catalog`` tool (≤ 3 rounds), then a
   deterministic post-validation – invalid enums coerced/stripped with warnings, catalog ids not in the
   organization dropped, palette filled to ≥ 2 from the base theme, missing zones/title/matches taken from the
   base theme and the deterministic catalog mapping;
3. **Path B** (always available): the Indonesian + English rules parser merged onto the base theme, elements
   mapped to catalog items via ``search_catalog``;
4. persist the :class:`~app.db.models.theme.DesignBrief` (``source`` gemini|rules, ``model``); with ``scene_id``
   the scene's ``brief_id`` (and ``theme_id``) is set and its revision bumped.

Other packages may call :func:`create_brief_from_theme` (e.g. B6 when an option is created from a theme) and
:func:`get_brief_or_404`.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.gemini.client import LLMUnavailable, get_gemini
from app.core.deps import OrgContext
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.event import Event, Scene
from app.db.models.theme import DesignBrief, ReferenceImage, Theme
from app.db.models.venue import Venue, Zone
from app.schemas.common import OrgSettings
from app.schemas.themes import BriefFromThemeIn, BriefParseIn, BriefUpdateIn, DesignBriefOut, DesignBriefStructured
from app.services.access import get_event_or_404, get_scene_or_404, venue_access_level, visible_photos_query
from app.services.themes.builder import build_rules_structured, select_base_key, theme_to_structured
from app.services.themes.catalog_match import map_catalog, validate_catalog_refs
from app.services.themes.coerce import Coercer, coerce_structured
from app.services.themes.element_schema import ELEMENTS
from app.services.themes.gemini_brief import gemini_parse
from app.services.themes.presets import PresetDef
from app.services.themes.references import reference_hints
from app.services.themes.rules_parser import parse_text
from app.services.themes.themes import get_reference_or_404, get_theme_or_404, preset_theme
from app.services.versioning import bump_revision

log = logging.getLogger(__name__)

RULES_MODEL = "rules-v1"
MAX_VENUE_ZONES = 40


@dataclass
class BriefContext:
    theme: Theme | None
    event: Event | None
    scene: Scene | None
    reference: ReferenceImage | None


# ---------------------------------------------------------------------------------------------
# lookups & output
# ---------------------------------------------------------------------------------------------
def get_brief_or_404(db: Session, ctx: OrgContext, brief_id: Any) -> DesignBrief:
    brief = db.get(DesignBrief, brief_id) if isinstance(brief_id, str) and brief_id else None
    if brief is None or brief.org_id != ctx.org.id:
        raise NotFound("themes.brief_not_found")
    return brief


def brief_out(brief: DesignBrief, *, scene_revision: int | None = None) -> DesignBriefOut:
    structured = DesignBriefStructured.from_stored(brief.structured, locale=brief.locale)
    source = brief.source if brief.source in ("gemini", "rules", "preset", "manual") else "manual"
    return DesignBriefOut(
        id=brief.id,
        org_id=brief.org_id,
        event_id=brief.event_id,
        scene_id=brief.scene_id,
        theme_id=brief.theme_id,
        source_text=brief.source_text or "",
        locale=brief.locale,
        structured=structured,
        source=source,
        model=brief.model,
        created_by=brief.created_by,
        created_at=brief.created_at,
        updated_at=brief.updated_at,
        scene_revision=scene_revision,
    )


def _scene_summary(scene: Scene) -> dict[str, Any]:
    return {
        "id": scene.id, "event_id": scene.event_id, "label": scene.label, "name": scene.name,
        "status": scene.status, "revision": scene.revision, "theme_id": scene.theme_id, "brief_id": scene.brief_id,
        "current_version_number": scene.current_version_number,
        "updated_at": scene.updated_at.isoformat() if scene.updated_at else None,
    }


def _check_revision(scene: Scene, base_revision: int | None) -> None:
    if base_revision is not None and int(scene.revision or 0) != int(base_revision):
        raise Conflict("scene.revision_conflict", details={"scene": _scene_summary(scene)})


def _resolve(db: Session, ctx: OrgContext, *, theme_id: str | None, event_id: str | None, scene_id: str | None,
             reference_image_id: str | None = None) -> BriefContext:
    theme = get_theme_or_404(db, ctx, theme_id) if theme_id else None
    scene = get_scene_or_404(db, ctx, scene_id) if scene_id else None
    event = get_event_or_404(db, ctx, event_id) if event_id else None
    if scene is not None:
        if event is not None and scene.event_id != event.id:
            raise ValidationFailed("themes.scene_event_mismatch", details={"scene_id": scene.id, "event_id": event.id})
        event = event or db.get(Event, scene.event_id)
    reference = get_reference_or_404(db, ctx, reference_image_id) if reference_image_id else None
    return BriefContext(theme=theme, event=event, scene=scene, reference=reference)


def _venue_zones(db: Session, ctx: OrgContext, event: Event | None) -> list[dict[str, Any]]:
    """Zone labels / display names of the event venue's photos visible to the organization."""
    if event is None:
        return []
    venue = db.get(Venue, event.venue_id)
    if venue is None or venue_access_level(db, ctx.org.id, venue) is None:
        return []
    photos = {p.id: p for p in db.scalars(visible_photos_query(ctx.org.id, venue)).all()}
    if not photos:
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for zone in db.scalars(select(Zone).where(Zone.photo_id.in_(list(photos))).order_by(Zone.created_at)).all():
        key = (zone.label, zone.display_name or "")
        if key in seen:
            continue
        seen.add(key)
        out.append({"label": zone.label, "name": zone.display_name, "shot_type": photos[zone.photo_id].shot_type})
        if len(out) >= MAX_VENUE_ZONES:
            break
    return out


def _event_context(event: Event | None) -> dict[str, Any] | None:
    if event is None:
        return None
    return {"type": event.event_type, "guest_count": event.guest_count, "seats_per_table": event.seats_per_table}


def _seats_per_table(ctx: OrgContext, event: Event | None) -> int:
    if event is not None and event.seats_per_table:
        return int(event.seats_per_table)
    return int(OrgSettings.from_stored(ctx.org.settings).seats_per_table_default)


def _validated(data: dict[str, Any], *, locale: str, source: str) -> DesignBriefStructured:
    try:
        return DesignBriefStructured.model_validate(data)
    except ValidationError:  # pragma: no cover - builders produce valid data; never fail the request
        log.exception("built brief failed strict validation; coercing")
        structured, _ = coerce_structured(data, locale=locale, source=source)
        return structured


def _link_scene(scene: Scene | None, brief: DesignBrief) -> int | None:
    if scene is None:
        return None
    scene.brief_id = brief.id
    if brief.theme_id:
        scene.theme_id = brief.theme_id
    return bump_revision(scene)


# ---------------------------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------------------------
def _post_validate_gemini(db: Session, ctx: OrgContext, draft: dict[str, Any], *, base_brief: dict[str, Any],
                          locale: str, guest_count: int | None, seats: int) -> DesignBriefStructured:
    draft = {**draft, "locale": locale, "theme_key": base_brief.get("theme_key"), "warnings": []}
    structured, _ = coerce_structured(draft, locale=locale, base_palette=base_brief.get("palette") or [],
                                      source="gemini", default_mood=base_brief.get("mood"))
    data = structured.model_dump(mode="json")
    coercer = Coercer(locale)
    data = validate_catalog_refs(db, ctx.org.id, data, coercer.warn)
    if not data["zones"]:
        data["zones"] = copy.deepcopy(base_brief.get("zones") or {})
    if not data["title"]:
        data["title"] = base_brief.get("title") or ""
    if not data["style_tags"]:
        data["style_tags"] = list(base_brief.get("style_tags") or [])
    if not data["catalog_matches"]:
        data = map_catalog(db, ctx.org.id, data, locale=locale, guest_count=guest_count, seats_per_table=seats)
    data["warnings"] = list(dict.fromkeys((data.get("warnings") or []) + coercer.warnings))[:50]
    return _validated(data, locale=locale, source="gemini")


def parse_brief(db: Session, ctx: OrgContext, body: BriefParseIn) -> tuple[DesignBrief, int | None]:
    """``POST /briefs/parse`` – see the module docstring. Commits."""
    bc = _resolve(db, ctx, theme_id=body.theme_id, event_id=body.event_id, scene_id=body.scene_id,
                  reference_image_id=body.reference_image_id)
    if bc.scene is not None:
        _check_revision(bc.scene, body.base_revision)
    parsed = parse_text(body.text, locale=body.locale)
    locale = body.locale or parsed.locale
    event_type = bc.event.event_type if bc.event is not None else None
    base: Theme | PresetDef | None = bc.theme or preset_theme(db, select_base_key(parsed, event_type=event_type))
    brand_colors = list(ctx.org.brand_colors or [])
    reference = reference_hints(bc.reference, locale)
    guest_count = bc.event.guest_count if bc.event is not None and bc.event.guest_count else parsed.guest_count
    seats = _seats_per_table(ctx, bc.event)

    structured: DesignBriefStructured | None = None
    source, model = "rules", RULES_MODEL
    gemini = get_gemini()
    if gemini.available(ctx.org):
        base_brief = theme_to_structured(base, locale=locale, brand_colors=brand_colors)[0] if base else {}
        try:
            draft, model_id = gemini_parse(
                db, ctx.org, text=body.text, locale=locale, base=base_brief or None, event=_event_context(bc.event),
                venue_zones=_venue_zones(db, ctx, bc.event), reference=reference, brand_colors=brand_colors,
            )
            structured = _post_validate_gemini(db, ctx, draft, base_brief=base_brief, locale=locale,
                                               guest_count=guest_count, seats=seats)
            source, model = "gemini", model_id
        except LLMUnavailable as exc:
            log.info("Gemini unavailable for brief parsing (%s); using the rules parser", exc.reason)
    if structured is None:
        data, _ = build_rules_structured(parsed, base=base, locale=locale, brand_colors=brand_colors,
                                         reference=reference)
        data = map_catalog(db, ctx.org.id, data, locale=locale, guest_count=guest_count, seats_per_table=seats)
        structured = _validated(data, locale=locale, source="rules")

    row = DesignBrief(
        org_id=ctx.org.id,
        event_id=bc.event.id if bc.event is not None else None,
        scene_id=bc.scene.id if bc.scene is not None else None,
        theme_id=base.id if isinstance(base, Theme) else None,
        source_text=body.text,
        locale=locale,
        structured=structured.model_dump(mode="json"),
        source=source,
        model=model,
        created_by=ctx.user.id,
    )
    db.add(row)
    db.flush()
    revision = _link_scene(bc.scene, row)
    db.commit()
    db.refresh(row)
    return row, revision


# ---------------------------------------------------------------------------------------------
# from theme
# ---------------------------------------------------------------------------------------------
def create_brief_from_theme(db: Session, ctx: OrgContext, theme: Theme, *, locale: str | None = None,
                            event: Event | None = None, scene: Scene | None = None) -> DesignBrief:
    """Build and add (not commit) a ``source="preset"`` brief from *theme*; links *scene* when given."""
    loc = locale or ctx.locale
    data, _ = theme_to_structured(theme, locale=loc, brand_colors=list(ctx.org.brand_colors or []), source="preset")
    seats = _seats_per_table(ctx, event)
    data = map_catalog(db, ctx.org.id, data, locale=loc, guest_count=event.guest_count if event else None,
                       seats_per_table=seats)
    structured = _validated(data, locale=loc, source="preset")
    row = DesignBrief(
        org_id=ctx.org.id,
        event_id=event.id if event is not None else (scene.event_id if scene is not None else None),
        scene_id=scene.id if scene is not None else None,
        theme_id=theme.id,
        source_text="",
        locale=loc,
        structured=structured.model_dump(mode="json"),
        source="preset",
        model=None,
        created_by=ctx.user.id,
    )
    db.add(row)
    db.flush()
    return row


def brief_from_theme(db: Session, ctx: OrgContext, body: BriefFromThemeIn) -> tuple[DesignBrief, int | None]:
    """``POST /briefs/from-theme``. Commits."""
    bc = _resolve(db, ctx, theme_id=body.theme_id, event_id=body.event_id, scene_id=body.scene_id)
    if bc.scene is not None:
        _check_revision(bc.scene, body.base_revision)
    assert bc.theme is not None
    row = create_brief_from_theme(db, ctx, bc.theme, locale=body.locale, event=bc.event, scene=bc.scene)
    revision = _link_scene(bc.scene, row)
    db.commit()
    db.refresh(row)
    return row, revision


# ---------------------------------------------------------------------------------------------
# update (DV-FR-22 palette picker)
# ---------------------------------------------------------------------------------------------
def propagate_palette(old: DesignBriefStructured, new: dict[str, Any]) -> dict[str, Any]:
    """Replace colors whose palette entry changed hex (same position) in flowers, element color params and the
    uplight color. Colors still present in the new palette are left alone (re-ordered palettes)."""
    new_palette = new.get("palette") or []
    new_hexes = {p["hex"] for p in new_palette}
    mapping = {
        before.hex: after["hex"]
        for before, after in zip(old.palette, new_palette, strict=False)
        if before.hex != after["hex"] and before.hex not in new_hexes
    }
    if not mapping:
        return new
    out = copy.deepcopy(new)
    for flower in out.get("flowers") or []:
        if flower.get("color_hex") in mapping:
            flower["color_hex"] = mapping[flower["color_hex"]]
    lighting = out.get("lighting") or {}
    if lighting.get("uplight_hex") in mapping:
        lighting["uplight_hex"] = mapping[lighting["uplight_hex"]]
    for zone in (out.get("zones") or {}).values():
        for element in zone.get("elements") or []:
            definition = ELEMENTS.get(element.get("element"))
            if definition is None:
                continue
            params = element.get("params") or {}
            for param in definition.params:
                if param.type == "color" and params.get(param.key) in mapping:
                    params[param.key] = mapping[params[param.key]]
    return out


def update_brief(db: Session, ctx: OrgContext, brief: DesignBrief, body: BriefUpdateIn) -> tuple[DesignBrief, int | None]:
    """``PATCH /briefs/{id}``: store the validated full brief (``source`` becomes ``manual``). Commits."""
    scenes = [
        s for s in db.scalars(
            select(Scene).join(Event, Event.id == Scene.event_id).where(
                Scene.brief_id == brief.id, Scene.deleted_at.is_(None), Event.org_id == ctx.org.id,
                Event.deleted_at.is_(None),
            )
        ).all()
    ]
    primary_scene = next((s for s in scenes if s.id == brief.scene_id), scenes[0] if scenes else None)
    if primary_scene is not None:
        _check_revision(primary_scene, body.base_revision)
    old = DesignBriefStructured.from_stored(brief.structured, locale=brief.locale)
    data = body.structured.model_dump(mode="json")
    if body.propagate_palette:
        data = propagate_palette(old, data)
    coercer = Coercer(data.get("locale") or brief.locale)
    data = validate_catalog_refs(db, ctx.org.id, data, coercer.warn)
    data["source"] = "manual"
    data["warnings"] = list(dict.fromkeys((data.get("warnings") or []) + coercer.warnings))[:50]
    structured = _validated(data, locale=data.get("locale") or brief.locale, source="manual")
    brief.structured = structured.model_dump(mode="json")
    brief.locale = structured.locale
    brief.source = "manual"
    if body.source_text is not None:
        brief.source_text = body.source_text
    revision = None
    for scene in scenes:
        new_revision = bump_revision(scene)
        if scene is primary_scene:
            revision = new_revision
    db.commit()
    db.refresh(brief)
    return brief, revision


__all__ = [
    "RULES_MODEL",
    "brief_from_theme",
    "brief_out",
    "create_brief_from_theme",
    "get_brief_or_404",
    "parse_brief",
    "propagate_palette",
    "update_brief",
]
