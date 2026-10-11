"""Themes: global presets (read-only) + organization themes (DV-FR-20).

* :func:`get_theme_or_404` – a preset or one of the organization's themes (other organizations' → 404
  ``themes.not_found``); :func:`get_writable_theme` additionally refuses presets (409 ``themes.preset_read_only``);
* :func:`list_themes` – presets + organization themes with ``adat`` / ``q`` / ``scope`` filters;
* :func:`create_theme` (optionally cloned from ``source_theme_id``), :func:`update_theme`, :func:`delete_theme`;
* :func:`theme_out` – API representation (localized names/notes + both languages, signed URLs, never keys);
* :func:`preset_theme` – the seeded row of a preset key (falls back to the code definition).
"""

from __future__ import annotations

import copy
import logging
from typing import Any

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext
from app.core.errors import Conflict, NotFound
from app.db.models.theme import ReferenceImage, Theme
from app.schemas.themes import (
    FlowerSpec,
    ThemeCreate,
    ThemeElementOut,
    ThemeOut,
    ThemePaletteColorOut,
    ThemeUpdate,
)
from app.services.themes.builder import localized
from app.services.themes.catalog_match import validate_catalog_refs
from app.services.themes.presets import PRESETS, PresetDef
from app.services.themes.vocab import color_display_name, fold, normalize_zone_key, to_slug
from app.storage import get_storage

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------------------------
# lookups
# ---------------------------------------------------------------------------------------------
def get_theme_or_404(db: Session, ctx: OrgContext, theme_id: Any) -> Theme:
    theme = db.get(Theme, theme_id) if isinstance(theme_id, str) and theme_id else None
    if theme is None or (theme.org_id is not None and theme.org_id != ctx.org.id):
        raise NotFound("themes.not_found")
    return theme


def get_writable_theme(db: Session, ctx: OrgContext, theme_id: Any) -> Theme:
    theme = get_theme_or_404(db, ctx, theme_id)
    if theme.org_id is None or theme.is_preset:
        raise Conflict("themes.preset_read_only", details={"theme_id": theme.id, "key": theme.key})
    return theme


def preset_theme(db: Session, key: str) -> Theme | PresetDef | None:
    """The seeded global row of preset *key* (or its code definition when the seed has not run)."""
    row = db.scalar(select(Theme).where(Theme.org_id.is_(None), Theme.key == key))
    return row if row is not None else PRESETS.get(key)


def get_reference_or_404(db: Session, ctx: OrgContext, reference_id: Any) -> ReferenceImage:
    ref = db.get(ReferenceImage, reference_id) if isinstance(reference_id, str) and reference_id else None
    if ref is None or ref.org_id != ctx.org.id:
        raise NotFound("themes.reference_not_found")
    return ref


# ---------------------------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------------------------
def _url(key: str | None) -> str | None:
    if not key:
        return None
    try:
        return get_storage().url(key)
    except Exception:  # invalid key / storage misconfigured: never break theme responses
        log.warning("cannot sign theme image URL", exc_info=True)
        return None


def _i18n(value: Any) -> dict[str, str] | None:
    if isinstance(value, dict) and any(isinstance(value.get(k), str) and value.get(k) for k in ("en", "id")):
        en, id_ = value.get("en") or "", value.get("id") or ""
        return {"en": en or id_, "id": id_ or en}
    return None


def theme_out(theme: Theme, locale: str) -> ThemeOut:
    palette = []
    for entry in theme.palette or []:
        if not isinstance(entry, dict) or not entry.get("hex"):
            continue
        names = _i18n(entry.get("name_i18n"))
        name = (names or {}).get(locale) or entry.get("name") or color_display_name(entry["hex"], locale)
        try:
            palette.append(ThemePaletteColorOut(hex=entry["hex"], role=entry.get("role") or "accent", name=name,
                                                name_i18n=names))
        except ValidationError:
            continue
    elements: dict[str, list[ThemeElementOut]] = {}
    for zone, items in (theme.elements or {}).items():
        out = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            notes_i18n = _i18n(item.get("notes_i18n"))
            try:
                out.append(ThemeElementOut(
                    element=item.get("element"),
                    params=dict(item.get("params") or {}),
                    catalog_item_ids=[i for i in item.get("catalog_item_ids") or [] if isinstance(i, str)],
                    notes=(notes_i18n or {}).get(locale) or item.get("notes") or "",
                    notes_i18n=notes_i18n,
                ))
            except ValidationError:
                continue
        elements[str(zone)] = out
    flowers = []
    for flower in theme.flowers or []:
        try:
            flowers.append(FlowerSpec.model_validate(flower))
        except ValidationError:
            continue
    name = _i18n(theme.name) or {"en": theme.key, "id": theme.key}
    description = _i18n(theme.description) or {"en": "", "id": ""}
    return ThemeOut(
        id=theme.id,
        org_id=theme.org_id,
        key=theme.key,
        name=name,
        description=description,
        palette=palette,
        elements=elements,
        mood=theme.mood if theme.mood in ("day", "evening") else "evening",
        materials=[m for m in theme.materials or [] if isinstance(m, str)],
        flowers=flowers,
        style_tags=[s for s in theme.style_tags or [] if isinstance(s, str)],
        adat=theme.adat,
        cover_url=_url(theme.cover_image_key),
        reference_image_urls=[u for u in (_url(k) for k in theme.reference_image_keys or []) if u],
        review_status=theme.review_status if theme.review_status in ("approved", "needs_review") else "approved",
        is_preset=bool(theme.is_preset),
        sort_order=int(theme.sort_order or 0),
        created_at=theme.created_at,
        updated_at=theme.updated_at,
    )


# ---------------------------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------------------------
def _matches_query(theme: Theme, q: str) -> bool:
    haystack = " ".join([
        theme.key,
        *(str(v) for v in (theme.name or {}).values()),
        *(str(v) for v in (theme.description or {}).values()),
        *(str(s) for s in theme.style_tags or []),
        str(theme.adat or ""),
    ])
    folded = fold(haystack).replace("_", " ")
    return all(word in folded for word in fold(q).split())


def list_themes(db: Session, ctx: OrgContext, *, adat: str | None = None, q: str | None = None,
                scope: str = "all") -> list[Theme]:
    stmt = select(Theme)
    if scope == "presets":
        stmt = stmt.where(Theme.org_id.is_(None))
    elif scope == "org":
        stmt = stmt.where(Theme.org_id == ctx.org.id)
    else:
        stmt = stmt.where(or_(Theme.org_id.is_(None), Theme.org_id == ctx.org.id))
    if adat:
        stmt = stmt.where(Theme.adat == to_slug(adat))
    rows = list(db.scalars(stmt).all())
    if q and q.strip():
        rows = [t for t in rows if _matches_query(t, q.strip())]
    org_rows = sorted((t for t in rows if t.org_id is not None),
                      key=lambda t: (fold(localized(t.name, ctx.locale)), t.id))
    preset_rows = sorted((t for t in rows if t.org_id is None), key=lambda t: (t.sort_order, t.key))
    return org_rows + preset_rows


# ---------------------------------------------------------------------------------------------
# create / update / delete
# ---------------------------------------------------------------------------------------------
def _name_dict(name: Any) -> dict[str, str]:
    en, id_ = (name.en, name.id) if name is not None else ("", "")
    return {"en": en or id_, "id": id_ or en}


def _palette_rows(palette: list[Any]) -> list[dict[str, Any]]:
    rows = []
    for color in palette:
        names = _name_dict(color.name_i18n) if color.name_i18n and (color.name_i18n.en or color.name_i18n.id) else None
        name = color.name or (names or {}).get("en") or color_display_name(color.hex, "en")
        row: dict[str, Any] = {"hex": color.hex, "role": color.role, "name": name}
        if names:
            row["name_i18n"] = names
        rows.append(row)
    return rows


def _element_rows(elements: dict[str, list[Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for zone, items in elements.items():
        key = normalize_zone_key(zone) or zone
        rows = out.setdefault(key, [])
        for item in items:
            row: dict[str, Any] = {
                "element": str(item.element),
                "params": dict(item.params),
                "catalog_item_ids": list(item.catalog_item_ids),
                "notes": item.notes,
            }
            if item.notes_i18n is not None and (item.notes_i18n.en or item.notes_i18n.id):
                row["notes_i18n"] = _name_dict(item.notes_i18n)
                row["notes"] = item.notes or row["notes_i18n"]["en"]
            rows.append(row)
    return out


def _clean_catalog_ids(db: Session, org_id: str, elements: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    brief = {"zones": {z: {"elements": items} for z, items in elements.items()}, "catalog_matches": []}
    cleaned = validate_catalog_refs(db, org_id, brief, lambda *a, **k: None)
    return {z: v["elements"] for z, v in cleaned["zones"].items()}


def _unique_key(db: Session, org_id: str, wanted: str, *, exclude_id: str | None = None) -> str:
    existing = set(db.scalars(select(Theme.key).where(Theme.org_id == org_id, Theme.id != (exclude_id or ""))).all())
    base = wanted[:76] or "theme"
    key, n = base, 2
    while key in existing:
        key = f"{base}_{n}"
        n += 1
    return key


def _reference_keys(db: Session, ctx: OrgContext, ids: list[str]) -> list[str]:
    keys = []
    for ref_id in dict.fromkeys(ids):
        keys.append(get_reference_or_404(db, ctx, ref_id).image_key)
    return keys


def _apply_fields(db: Session, ctx: OrgContext, theme: Theme, body: ThemeCreate | ThemeUpdate,
                  provided: set[str]) -> None:
    if "name" in provided and body.name is not None:
        theme.name = _name_dict(body.name)
    if "description" in provided:
        theme.description = _name_dict(body.description) if body.description is not None else {"en": "", "id": ""}
    if "palette" in provided and body.palette is not None:
        theme.palette = _palette_rows(body.palette)
    if "elements" in provided and body.elements is not None:
        theme.elements = _clean_catalog_ids(db, ctx.org.id, _element_rows(body.elements))
    if "mood" in provided and body.mood is not None:
        theme.mood = body.mood
    if "materials" in provided and body.materials is not None:
        theme.materials = list(dict.fromkeys(body.materials))
    if "flowers" in provided and body.flowers is not None:
        theme.flowers = [f.model_dump(mode="json") for f in body.flowers]
    if "style_tags" in provided and body.style_tags is not None:
        theme.style_tags = list(dict.fromkeys(body.style_tags))
    if "adat" in provided:
        theme.adat = body.adat
    if "reference_image_ids" in provided and body.reference_image_ids is not None:
        keys = _reference_keys(db, ctx, body.reference_image_ids)
        theme.reference_image_keys = keys
        theme.cover_image_key = keys[0] if keys else None


def create_theme(db: Session, ctx: OrgContext, body: ThemeCreate) -> Theme:
    provided = set(body.model_fields_set)
    source = get_theme_or_404(db, ctx, body.source_theme_id) if body.source_theme_id else None
    theme = Theme(org_id=ctx.org.id, review_status="approved", is_preset=False, sort_order=0)
    if source is not None:
        names = _i18n(source.name) or {"en": source.key, "id": source.key}
        theme.name = {"en": f"{names['en']} (copy)", "id": f"{names['id']} (salinan)"}
        theme.description = copy.deepcopy(source.description or {"en": "", "id": ""})
        theme.palette = copy.deepcopy(source.palette or [])
        theme.elements = _clean_catalog_ids(db, ctx.org.id, copy.deepcopy(source.elements or {}))
        theme.mood = source.mood
        theme.materials = list(source.materials or [])
        theme.flowers = copy.deepcopy(source.flowers or [])
        theme.style_tags = list(source.style_tags or [])
        theme.adat = source.adat
        theme.reference_image_keys = list(source.reference_image_keys or []) if source.org_id == ctx.org.id else []
        theme.cover_image_key = source.cover_image_key if source.org_id == ctx.org.id else None
    else:
        theme.description = {"en": "", "id": ""}
        theme.elements = {}
        theme.materials, theme.flowers, theme.style_tags, theme.reference_image_keys = [], [], [], []
        theme.mood = "evening"
    _apply_fields(db, ctx, theme, body, provided)
    if body.key:
        if db.scalar(select(Theme.id).where(Theme.org_id == ctx.org.id, Theme.key == body.key)) is not None:
            raise Conflict("themes.key_taken", params={"key": body.key})
        theme.key = body.key
    else:
        names = theme.name or {}
        wanted = to_slug(names.get("en") or names.get("id") or (source.key if source else "theme"), max_length=76)
        theme.key = _unique_key(db, ctx.org.id, wanted or "theme")
    db.add(theme)
    db.flush()
    audit_ctx(db, ctx, action="theme.create", entity_type="theme", entity_id=theme.id,
              data={"key": theme.key, "source_theme_id": source.id if source else None})
    return theme


def update_theme(db: Session, ctx: OrgContext, theme: Theme, body: ThemeUpdate) -> Theme:
    provided = set(body.model_fields_set)
    if "key" in provided and body.key and body.key != theme.key:
        taken = db.scalar(select(Theme.id).where(Theme.org_id == ctx.org.id, Theme.key == body.key, Theme.id != theme.id))
        if taken is not None:
            raise Conflict("themes.key_taken", params={"key": body.key})
        theme.key = body.key
    _apply_fields(db, ctx, theme, body, provided)
    db.flush()
    return theme


def delete_theme(db: Session, ctx: OrgContext, theme: Theme) -> None:
    audit_ctx(db, ctx, action="theme.delete", entity_type="theme", entity_id=theme.id, data={"key": theme.key})
    db.delete(theme)
    db.flush()


__all__ = [
    "create_theme",
    "delete_theme",
    "get_reference_or_404",
    "get_theme_or_404",
    "get_writable_theme",
    "list_themes",
    "preset_theme",
    "theme_out",
    "update_theme",
]
