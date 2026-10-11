"""Gemini path of ``POST /briefs/parse`` (DV-FR-21): ``gemini-3.8-flash`` ("flash") with function calling to
:func:`app.services.catalog_query.search_catalog` (≤ 3 tool rounds).

The response schema (:class:`GeminiBriefDraft`) is deliberately lenient – enum fields are plain strings with the
allowed values as JSON-schema hints – so that the deterministic post-validation in
:mod:`app.services.themes.briefs` can coerce or strip invalid values with warnings instead of losing the whole
answer. Prompts never contain personal data (no client or event names); the tool never returns prices.
:class:`~app.ai.gemini.client.LLMUnavailable` propagates to the caller, which falls back to the rules parser.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.ai.gemini.client import ToolSpec, get_gemini
from app.core.config import get_settings
from app.core.enums import ElementType, FlowerType, ItemCategory
from app.services.catalog_query import search_catalog
from app.services.themes.colors import safe_hex
from app.services.themes.element_schema import ELEMENTS
from app.services.themes.vocab import PALETTE_ROLES, ZONE_KEYS, normalize_zone_key

log = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 3
TOOL_RESULT_LIMIT = 8


def _enum(values: Sequence[str], description: str = "") -> Any:
    return Field(json_schema_extra={"enum": list(values)}, description=description or None)


class DraftColor(BaseModel):
    model_config = ConfigDict(extra="ignore")

    hex: str = Field(description="#RRGGBB")
    role: str = _enum(PALETTE_ROLES)
    name: str = Field(default="", description="Color name in the brief language")


class DraftFlower(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str = _enum(FlowerType.values())
    color_hex: str | None = Field(default=None, description="#RRGGBB or null (palette primary)")
    density: str = _enum(("low", "medium", "high"))


class DraftLighting(BaseModel):
    model_config = ConfigDict(extra="ignore")

    temperature: str | None = Field(default=None, description="warm | neutral | cool")
    uplights: bool | None = None
    uplight_hex: str | None = Field(default=None, description="#RRGGBB or null")
    chandeliers: bool | None = None
    fairy_lights: bool | None = None
    candles: bool | None = None
    intensity: str | None = Field(default=None, description="soft | medium | dramatic")


class DraftParam(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    value: str | float | bool | None = None


class DraftElement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    element: str = _enum(ElementType.values())
    params: list[DraftParam] = Field(default_factory=list, description="Element controls as key/value pairs")
    catalog_item_ids: list[str] = Field(default_factory=list, description="ids returned by search_catalog only")
    notes: str = ""


class DraftZone(BaseModel):
    model_config = ConfigDict(extra="ignore")

    zone: str = _enum(ZONE_KEYS)
    elements: list[DraftElement] = Field(default_factory=list)
    notes: str = ""


class DraftMatch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: str = Field(description="An item id returned by search_catalog")
    variant_id: str | None = None
    reason: str = ""
    zone: str | None = Field(default=None, description="Zone key")
    quantity_hint: int | None = Field(default=None, description="Number of placements (not a BOM quantity)")


class GeminiBriefDraft(BaseModel):
    """Lenient response schema of the brief parser (validated strictly afterwards)."""

    model_config = ConfigDict(extra="ignore")

    title: str = ""
    style_tags: list[str] = Field(default_factory=list)
    adat: str | None = Field(default=None, description="jawa | sunda | minang | batak | bali | betawi | bugis | "
                                                       "tionghoa | null")
    mood: str | None = Field(default=None, description="day | evening")
    palette: list[DraftColor] = Field(default_factory=list)
    flowers: list[DraftFlower] = Field(default_factory=list)
    materials: list[str] = Field(default_factory=list)
    lighting: DraftLighting | None = None
    zones: list[DraftZone] = Field(default_factory=list)
    catalog_matches: list[DraftMatch] = Field(default_factory=list)
    notes: str = ""


_TOOL_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Words describing the item (EN or ID), e.g. 'red rose arch'"},
        "category": {"type": "string", "enum": ItemCategory.values(), "description": "Optional item category"},
        "color_hex": {"type": "string", "description": "Optional #RRGGBB color the item should have"},
        "zone": {"type": "string", "description": "Optional zone key the item is used in (e.g. aisle, pelaminan)"},
    },
    "required": ["query"],
}


def catalog_tool(db: Session, org_id: str, calls: list[dict[str, Any]] | None = None) -> ToolSpec:
    """``search_catalog`` tool bound to the organization (no concept items, never prices)."""

    def run(args: Mapping[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()[:200] or None
        category = args.get("category") if ItemCategory.has(args.get("category")) else None
        color = safe_hex(args.get("color_hex")) if args.get("color_hex") else None
        zone_raw = args.get("zone")
        zone = (normalize_zone_key(zone_raw) or str(zone_raw)[:40]) if isinstance(zone_raw, str) and zone_raw else None
        hits = search_catalog(db, org_id, query=query, category=category, color_hex=color, zone=zone,
                              include_concepts=False, limit=TOOL_RESULT_LIMIT)
        if calls is not None:
            calls.append({"query": query, "category": category, "color_hex": color, "zone": zone, "hits": len(hits)})
        items = []
        for hit in hits:
            item = hit.item
            items.append({
                "id": item.id,
                "variant_id": hit.variant_id,
                "variant_name": hit.variant.name if hit.variant is not None else None,
                "name": item.name,
                "category": item.category,
                "colors": [c for c in (item.colors or []) if isinstance(c, dict)],
                "suitable_zones": list(item.suitable_zones or []),
                "dimensions": dict(item.dimensions or {}),
                "flower_types": list(item.flower_types or []),
                "style_tags": list(item.style_tags or []),
            })
        return {"items": items, "count": len(items)}

    return ToolSpec(
        name="search_catalog",
        description=(
            "Search the decorator's OWN catalog (catalog mode: previews may only use these items). Returns item id, "
            "name, category, colors, suitable zones and dimensions. Prices are never available."
        ),
        parameters=_TOOL_PARAMETERS,
        fn=run,
    )


def _element_lines() -> str:
    lines = []
    for definition in ELEMENTS.values():
        params = []
        for p in definition.params:
            if p.type == "enum":
                params.append(f"{p.key}: {'|'.join(p.option_values)}")
            elif p.type == "number":
                params.append(f"{p.key}: number {p.min}-{p.max}")
            else:
                params.append(f"{p.key}: {p.type}")
        lines.append(f"- {definition.element} (zones: {', '.join(definition.zones)}): {'; '.join(params)}")
    return "\n".join(lines)


SYSTEM_PROMPT = """You are a senior Indonesian wedding and event decor planner (dekorator pernikahan dan event).
Turn the client's free-text brief into a structured design brief that matches the JSON response schema.

Rules:
- Allowed values: palette roles {roles}; flower types {flowers}; density low|medium|high; mood day|evening;
  lighting temperature warm|neutral|cool; lighting intensity soft|medium|dramatic; zone keys {zones};
  element types {elements}.
- Element controls (params as key/value pairs; colors are #RRGGBB hex codes):
{element_lines}
- Palette: 2 to 7 colors with #RRGGBB hex codes and roles, exactly one "primary".
- Build on the base theme when one is given and apply the client's requests: colors, flowers, density, adat or
  culture, style, mood (day ceremony vs evening reception), lighting, zones, and everything the client wants to
  avoid ("tanpa", "no", "without", "jangan" = remove it).
- Regional adat styles (Jawa, Sunda, Minang, Batak, Bali, Betawi, Bugis, Tionghoa/sangjit) must be authentic and
  respectful: use each tradition's own elements, never mix traditions up, never use sacred offerings as decor.
- Catalog mode: call search_catalog to find the decorator's own items for the main elements (backdrop, flowers,
  aisle, gate, linens, chairs, lighting). Use only item ids returned by search_catalog in catalog_matches and in
  element catalog_item_ids; never invent ids. Never mention or estimate prices; quantity_hint is only a placement
  count.
- Reference-image cues are style hints only (palette and element cues); never copy another decorator's design.
- Write title, notes, element notes, match reasons and color names in {language}.
- Never include people, names or other personal data."""


def system_prompt(locale: str) -> str:
    return SYSTEM_PROMPT.format(
        roles="|".join(PALETTE_ROLES),
        flowers="|".join(FlowerType.values()),
        zones="|".join(ZONE_KEYS),
        elements="|".join(ElementType.values()),
        element_lines=_element_lines(),
        language="Indonesian (Bahasa Indonesia)" if locale == "id" else "English",
    )


def theme_summary(brief: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Compact base-theme summary for the prompt (from a structured brief dict)."""
    if not brief:
        return None
    return {
        "key": brief.get("theme_key"),
        "title": brief.get("title"),
        "mood": brief.get("mood"),
        "adat": brief.get("adat"),
        "style_tags": brief.get("style_tags"),
        "palette": [{"hex": p.get("hex"), "role": p.get("role"), "name": p.get("name")} for p in brief.get("palette", [])],
        "flowers": brief.get("flowers"),
        "materials": brief.get("materials"),
        "zones": {
            zone: [{"element": e.get("element"), "params": e.get("params"), "notes": e.get("notes")}
                   for e in value.get("elements", [])]
            for zone, value in (brief.get("zones") or {}).items()
        },
    }


def build_prompt(*, text: str, locale: str, base: Mapping[str, Any] | None, event: Mapping[str, Any] | None,
                 venue_zones: Sequence[Mapping[str, Any]], reference: Mapping[str, Any] | None,
                 brand_colors: Sequence[str]) -> str:
    sections = [
        "Client brief:\n\"\"\"\n" + text.strip() + "\n\"\"\"",
        f"Brief language: {locale}",
        "Base theme: " + (json.dumps(theme_summary(base), ensure_ascii=False) if base else "none"),
        "Event: " + (json.dumps(event, ensure_ascii=False) if event else "unknown"),
        "Venue zones seen in the event's photos: " + (json.dumps(list(venue_zones), ensure_ascii=False)
                                                      if venue_zones else "none"),
        "Reference image cues (style hints only): " + (json.dumps(reference, ensure_ascii=False) if reference else "none"),
    ]
    if brand_colors:
        sections.append("Organization brand colors (use them for corporate events): " + json.dumps(list(brand_colors)))
    return "\n\n".join(sections)


def gemini_parse(db: Session, org: Any, *, text: str, locale: str, base: Mapping[str, Any] | None,
                 event: Mapping[str, Any] | None = None, venue_zones: Sequence[Mapping[str, Any]] = (),
                 reference: Mapping[str, Any] | None = None, brand_colors: Sequence[str] = (),
                 tool_calls: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], str]:
    """Ask Gemini for a draft brief. Returns ``(draft dict, model id)``; raises ``LLMUnavailable``."""
    draft = get_gemini().generate_json(
        model="flash",
        system=system_prompt(locale),
        prompt=build_prompt(text=text, locale=locale, base=base, event=event, venue_zones=venue_zones,
                            reference=reference, brand_colors=brand_colors),
        schema=GeminiBriefDraft,
        tools=[catalog_tool(db, org.id, tool_calls)],
        max_tool_rounds=MAX_TOOL_ROUNDS,
        org=org,
        temperature=0.4,
    )
    return draft.model_dump(mode="json"), get_settings().GEMINI_MODEL_FLASH


__all__ = [
    "MAX_TOOL_ROUNDS",
    "SYSTEM_PROMPT",
    "DraftColor",
    "DraftElement",
    "DraftFlower",
    "DraftLighting",
    "DraftMatch",
    "DraftParam",
    "DraftZone",
    "GeminiBriefDraft",
    "build_prompt",
    "catalog_tool",
    "gemini_parse",
    "system_prompt",
    "theme_summary",
]
