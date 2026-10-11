"""Brief elements → the organization's own catalog items (catalog mode, DV-FR-31).

:func:`map_catalog` walks the zones of a structured brief and, for every element, asks
:func:`app.services.catalog_query.search_catalog` (org-scoped, never concept items) for the best item:
flower type / style words as the query, the element's item categories, its color and the zone, relaxing color
and query step by step. Each hit becomes a ``catalog_matches`` entry (localized reason, zone, quantity hint)
and is linked in the element's ``catalog_item_ids``. Quantities are only *hints* for placement – BOM quantities
and prices are computed by B8.

:func:`validate_catalog_refs` drops catalog/variant ids that are not active, non-concept items of the
organization (Gemini output, manual edits, deleted items) and reports each removal as a warning.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.enums import ENUM_LABELS
from app.db.models.catalog import CatalogItem, CatalogVariant
from app.services.catalog_query import CatalogHit, search_catalog
from app.services.themes.element_schema import option_label
from app.services.themes.vocab import ZONE_BY_KEY

MAX_MATCHES = 30
MAX_SEARCHES = 160

FLOWER_QUERY: dict[str, str] = {
    "baby_breath": "baby breath",
    "calla_lily": "calla",
    "mixed_greenery": "greenery",
    "chrysanthemum": "chrysanthemum",
}
_STYLE_QUERY: dict[str, str] = {
    "floral_wall": "floral wall",
    "greenery_wall": "greenery wall",
    "carved_gebyok": "gebyok",
    "neon_sign": "neon",
    "siger_panel": "siger",
    "songket_tiered": "songket",
    "ulos_drape": "ulos",
    "bali_carved_prada": "bali",
    "betawi_ornament": "betawi",
    "moon_gate": "moon gate",
    "floral_arch": "floral arch",
    "rustic_wood": "wood",
    "candi_bentar": "candi bentar",
    "rumah_bolon": "bolon",
    "gigi_balang": "gigi balang",
    "floral_frame": "floral frame",
    "step_and_repeat": "logo wall",
}
#: Zone filters tried for a brief zone (catalog ``suitable_zones`` vocabulary is free-form).
_ZONE_FILTERS: dict[str, tuple[str, ...]] = {
    "pelaminan": ("pelaminan", "stage"),
    "stage": ("stage", "pelaminan"),
    "backdrop": ("backdrop", "pelaminan", "stage"),
    "entrance": ("entrance", "gate"),
}
#: Elements whose zone matters (an arch for the aisle is not a pelaminan backdrop); others match by category.
_ZONED = frozenset({"flowers", "backdrop", "entrance_gate", "photo_booth", "carpet", "aisle_runner"})


@dataclass(frozen=True)
class _Spec:
    query: str | None
    categories: tuple[str | None, ...]
    color: str | None
    zone: str | None
    require_query: bool = False
    detail_key: str | None = None  # element param used for the reason text


def _style_query(style: Any) -> str | None:
    if not isinstance(style, str) or style in ("minimal", "panel", "none", "plain", "low", "full_length"):
        return None
    return _STYLE_QUERY.get(style, style.replace("_", " "))


def _specs(element: str, params: dict[str, Any], zone: str) -> list[_Spec]:
    color = params.get("color_hex")
    zone_filter = zone if element in _ZONED else None
    if element == "flowers":
        flower = params.get("type")
        if not isinstance(flower, str):
            return []
        return [_Spec(FLOWER_QUERY.get(flower, flower), (None,), color, zone_filter, True, "type")]
    if element == "backdrop":
        cats = ("pelaminan", "backdrop") if zone == "pelaminan" else ("backdrop", "stage")
        return [_Spec(_style_query(params.get("style")), cats, color, zone_filter, False, "style")]
    if element == "ceiling_drapery":
        if params.get("style") == "none":
            return []
        return [_Spec(None, ("ceiling_drape",), color, None, False, "style")]
    if element == "lighting":
        specs = []
        if params.get("chandeliers"):
            specs.append(_Spec(None, ("chandelier",), None, None))
        if params.get("fairy_lights"):
            specs.append(_Spec("fairy", ("lighting",), None, None, True))
        if params.get("uplights"):
            specs.append(_Spec("uplight", ("lighting",), None, None, True))
        if params.get("candles"):
            specs.append(_Spec("candle", (None,), None, None, True))
        return specs
    if element == "aisle_runner":
        if params.get("material") == "petals":
            return [_Spec("petals", (None,), color, zone_filter, True, "material")]
        query = "mirror" if params.get("material") == "mirror" else None
        return [_Spec(query, ("aisle_runner", "carpet"), color, zone_filter, False, "material")]
    if element == "table_linen":
        return [_Spec(_style_query(params.get("style")), ("table_linen",), color, None, False, "style")]
    if element == "centerpiece":
        return [_Spec(_style_query(params.get("style")), ("centerpiece",), color, None, False, "style")]
    if element == "chair":
        style = params.get("style")
        specs = [_Spec(style if isinstance(style, str) else None, ("chair",), color, None, False, "style")]
        if params.get("cover"):
            specs.append(_Spec(None, ("chair_cover",), color, None))
        return specs
    if element == "entrance_gate":
        return [_Spec(_style_query(params.get("style")), ("gate", "arch"), color, zone_filter, False, "style")]
    if element == "signage":
        return [_Spec(_style_query(params.get("style")), ("signage",), color, None, False, "style")]
    if element == "pillar_wrap":
        return [_Spec("pillar", (None,), color, None, True, "style")]
    if element == "carpet":
        return [_Spec(None, ("carpet",), color, zone_filter, False, "style")]
    if element == "photo_booth":
        return [_Spec("photo booth", ("backdrop", "props", None), color, zone_filter, False, "style")]
    if element == "wall_drape":
        return [_Spec("drape", ("ceiling_drape", "backdrop"), color, None, False, "style")]
    return []


class _Searcher:
    """Memoized, bounded ``search_catalog`` calls for one brief."""

    def __init__(self, db: Session, org_id: str) -> None:
        self.db = db
        self.org_id = org_id
        self.calls = 0
        self._cache: dict[tuple[Any, ...], list[CatalogHit]] = {}

    def search(self, query: str | None, category: str | None, color: str | None, zone: str | None) -> list[CatalogHit]:
        key = (query, category, color, zone)
        if key in self._cache:
            return self._cache[key]
        if self.calls >= MAX_SEARCHES:
            return []
        self.calls += 1
        try:
            hits = search_catalog(self.db, self.org_id, query=query, category=category, color_hex=color, zone=zone,
                                  include_concepts=False, limit=3)
        except ValueError:  # invalid color: retry without it
            hits = search_catalog(self.db, self.org_id, query=query, category=category, zone=zone,
                                  include_concepts=False, limit=3)
        self._cache[key] = hits
        return hits

    def find(self, spec: _Spec) -> CatalogHit | None:
        zones: tuple[str | None, ...] = (None,)
        if spec.zone:
            zones = (*_ZONE_FILTERS.get(spec.zone, (spec.zone,)), None)
        for zone in zones:
            for category in spec.categories:
                attempts: list[tuple[str | None, str | None]] = [(spec.query, spec.color), (spec.query, None)]
                if not spec.require_query:
                    attempts += [(None, spec.color), (None, None)]
                for query, color in dict.fromkeys(attempts):
                    if query is None and category is None:
                        continue  # never "the whole catalog"
                    hits = self.search(query, category, color, zone)
                    if zone is None and spec.zone:
                        hits = [h for h in hits if not (h.item.suitable_zones or [])]  # zone-less items only
                    if hits:
                        return hits[0]
        return None


def _quantity_hint(element: str, zone: str, *, guest_count: int | None, seats_per_table: int,
                   chair_cover: bool = False) -> int:
    if guest_count and guest_count > 0:
        tables = max(1, math.ceil(guest_count / max(1, seats_per_table)))
        if element in ("table_linen", "centerpiece"):
            return tables
        if element == "chair" or chair_cover:
            return guest_count
    if element == "flowers":
        return {"aisle": 6, "entrance": 2}.get(zone, 1)
    if element == "pillar_wrap":
        return 2
    return 1


def _reason(element: str, params: dict[str, Any], zone: str, detail_key: str | None, locale: str,
            category: str | None = None) -> str:
    label = ENUM_LABELS["ElementType"][element].get(locale) or element
    detail = None
    if element == "flowers" and isinstance(params.get("type"), str):
        detail = ENUM_LABELS["FlowerType"].get(params["type"], {}).get(locale)
    elif detail_key:
        detail = option_label(element, detail_key, params.get(detail_key), locale)
    if category == "chair_cover":
        detail = ENUM_LABELS["ItemCategory"]["chair_cover"].get(locale)
    zone_def = ZONE_BY_KEY.get(zone)
    zone_label = zone_def.label.get(locale) if zone_def else zone
    text = f"{label}: {detail}" if detail else label
    return f"{text} ({zone_label})"[:200]


def org_has_catalog(db: Session, org_id: str) -> bool:
    return bool(db.scalar(
        select(func.count(CatalogItem.id)).where(
            CatalogItem.org_id == org_id, CatalogItem.deleted_at.is_(None), CatalogItem.status == "active",
            CatalogItem.is_concept.is_(False),
        )
    ))


def map_catalog(db: Session, org_id: str, brief: dict[str, Any], *, locale: str, guest_count: int | None = None,
                seats_per_table: int = 10, max_matches: int = MAX_MATCHES) -> dict[str, Any]:
    """Fill ``catalog_matches`` and element ``catalog_item_ids`` of a brief dict (returns a new dict)."""
    out = {**brief, "zones": {k: {**v, "elements": [dict(e) for e in v.get("elements", [])]}
                              for k, v in (brief.get("zones") or {}).items()}}
    matches: list[dict[str, Any]] = list(brief.get("catalog_matches") or [])
    if not org_has_catalog(db, org_id):
        out["catalog_matches"] = matches
        return out
    searcher = _Searcher(db, org_id)
    seen = {(m.get("item_id"), m.get("zone")) for m in matches}
    for zone, zone_value in out["zones"].items():
        for element in zone_value["elements"]:
            if len(matches) >= max_matches:
                break
            if element.get("catalog_item_ids"):
                continue  # already linked (by the user or Gemini)
            params = dict(element.get("params") or {})
            linked: list[str] = []
            for spec in _specs(element["element"], params, zone):
                hit = searcher.find(spec)
                if hit is None:
                    continue
                linked.append(hit.item.id)
                if (hit.item.id, zone) in seen or len(matches) >= max_matches:
                    continue
                seen.add((hit.item.id, zone))
                is_cover = hit.item.category == "chair_cover"
                matches.append({
                    "item_id": hit.item.id,
                    "variant_id": hit.variant_id,
                    "reason": _reason(element["element"], params, zone, spec.detail_key, locale, hit.item.category),
                    "zone": zone,
                    "quantity_hint": _quantity_hint(element["element"], zone, guest_count=guest_count,
                                                    seats_per_table=seats_per_table, chair_cover=is_cover),
                })
            if linked:
                element["catalog_item_ids"] = list(dict.fromkeys(linked))[:20]
    out["catalog_matches"] = matches[:max_matches]
    return out


def validate_catalog_refs(db: Session, org_id: str, brief: dict[str, Any], warn: Callable[..., None]) -> dict[str, Any]:
    """Drop catalog ids that are not active, non-concept items of *org_id* (and foreign variant ids)."""
    match_ids = {m.get("item_id") for m in brief.get("catalog_matches") or [] if isinstance(m, dict)}
    element_ids = {
        i for z in (brief.get("zones") or {}).values() for e in z.get("elements", []) for i in e.get("catalog_item_ids") or []
    }
    ids = {i for i in match_ids | element_ids if isinstance(i, str)}
    if not ids:
        return brief
    rows = db.execute(
        select(CatalogItem.id, CatalogItem.org_id, CatalogItem.deleted_at, CatalogItem.is_concept)
        .where(CatalogItem.id.in_(ids))
    ).all()
    valid = {r.id for r in rows if r.org_id == org_id and r.deleted_at is None and not r.is_concept}
    for item_id in sorted(ids - valid):
        warn("themes.warning.catalog_item_removed", item_id=item_id)
    variant_ids = {m.get("variant_id") for m in brief.get("catalog_matches") or [] if m.get("variant_id")}
    variant_owner = dict(
        db.execute(select(CatalogVariant.id, CatalogVariant.item_id).where(CatalogVariant.id.in_(variant_ids))).all()
    ) if variant_ids else {}
    matches = []
    for match in brief.get("catalog_matches") or []:
        if match.get("item_id") not in valid:
            continue
        variant = match.get("variant_id")
        if variant and variant_owner.get(variant) != match["item_id"]:
            warn("themes.warning.variant_removed", variant_id=variant, item_id=match["item_id"])
            match = {**match, "variant_id": None}
        matches.append(match)
    zones = {}
    for key, zone in (brief.get("zones") or {}).items():
        elements = []
        for element in zone.get("elements", []):
            kept = [i for i in element.get("catalog_item_ids") or [] if i in valid]
            elements.append({**element, "catalog_item_ids": kept})
        zones[key] = {**zone, "elements": elements}
    return {**brief, "catalog_matches": matches, "zones": zones}


__all__ = ["MAX_MATCHES", "map_catalog", "org_has_catalog", "validate_catalog_refs"]
