"""Editing prompts for a preview (used by the GPU editors; the CPU compositor renders the plan directly).

* global prompt — style tags / adat, palette names + hex, mood, lighting; catalog mode adds "use only the
  provided reference decor items"; region edits are driven by the instruction;
* per-zone prompts — one phrase per element (colors, flower types, density, style);
* negative prompt — ``with_people_negative("distorted architecture, changed windows, extra doors, text,
  watermark")``.

When Gemini is available (``lite`` model, text only — no image is sent) the zone prompts are polished into
fluent English; any failure or a prompt that mentions people keeps the deterministic template.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

from app.ai.edit.common import DecorPalette, element_colors, element_density, element_flower_types
from app.imaging.color import color_name

log = logging.getLogger(__name__)

__all__ = ["BASE_NEGATIVE", "build_prompts", "polish_prompts"]

BASE_NEGATIVE = "distorted architecture, changed windows, extra doors, text, watermark"
_DENSITY_WORDS = {"low": "delicate", "medium": "full", "high": "lush, abundant"}
_LABEL_WORDS = {
    "aisle": "aisle", "stage": "stage", "pelaminan": "pelaminan (bridal stage)", "backdrop": "backdrop",
    "ceiling": "ceiling", "wall": "walls", "table": "guest tables", "chair": "chairs", "entrance": "entrance",
    "pillar": "pillars", "carpet": "carpet", "floor": "floor", "window": "windows", "door": "doors",
    "other": "area", "region": "masked area",
}


def _names(hexes: Sequence[str]) -> str:
    seen: list[str] = []
    for h in hexes:
        try:
            name = color_name(h, "en")
        except ValueError:
            continue
        if name not in seen:
            seen.append(name)
    if not seen:
        return ""
    return " and ".join(seen[:3]) if len(seen) <= 2 else ", ".join(seen[:2]) + " and " + seen[2]


def _flower_words(types: Sequence[str]) -> str:
    words = [t.replace("_", " ").replace("baby breath", "baby's breath") for t in types][:3]
    if not words:
        return "flower"
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _element_phrase(el: Mapping[str, Any], pal: DecorPalette, brief: Mapping[str, Any]) -> str:
    kind = el.get("element")
    params = el.get("params") or {}
    colors = element_colors(el)
    style = str(params.get("style") or "").replace("_", " ").strip()
    if kind == "flowers":
        types = element_flower_types(el) or [f.type for f in pal.flowers]
        hexes = colors or [f.hex for f in pal.flowers]
        phrase = f"{_DENSITY_WORDS.get(element_density(el), 'full')} {_names(hexes)} {_flower_words(types)} arrangements"
    elif kind == "ceiling_drapery":
        phrase = f"{_names(colors or [pal.fabric])} fabric ceiling drapery swags with fairy lights"
    elif kind == "lighting":
        lighting = {**(brief.get("lighting") or {}), **params}
        bits = [f"{lighting.get('temperature', 'warm')} {lighting.get('intensity', 'medium')} lighting"]
        if lighting.get("uplight_hex"):
            bits.append(f"{_names([lighting['uplight_hex']])} uplights")
        for flag, words in (("chandeliers", "crystal chandeliers"), ("fairy_lights", "fairy lights"), ("candles", "candles")):
            if lighting.get(flag):
                bits.append(words)
        phrase = ", ".join(bits)
    elif kind == "backdrop":
        phrase = f"{style or 'elegant draped'} backdrop in {_names(colors or [pal.fabric, pal.fabric2])}"
    elif kind == "aisle_runner":
        material = str(params.get("material") or "").lower()
        phrase = f"{_names(colors or [pal.runner])} aisle runner" + (" covered with rose petals" if "petal" in material else "")
    elif kind == "table_linen":
        phrase = f"{_names(colors or [pal.linen])} floor-length table linens"
    elif kind == "centerpiece":
        phrase = f"{_names(colors or [f.hex for f in pal.flowers])} floral centerpieces"
    elif kind == "chair":
        phrase = f"{_names(colors or [pal.metal])} chairs with covers or sashes"
    elif kind == "entrance_gate":
        phrase = f"floral entrance arch with {_names(colors or [f.hex for f in pal.flowers])} flowers"
    elif kind == "signage":
        phrase = "an elegant welcome sign on an easel"
    elif kind == "pillar_wrap":
        phrase = f"{_names(colors or [pal.fabric])} fabric pillar wraps with flowers"
    elif kind == "carpet":
        phrase = f"{_names(colors or [pal.fabric2])} carpet"
    elif kind == "photo_booth":
        phrase = f"a {_names(colors or [f.hex for f in pal.flowers])} flower wall photo booth"
    elif kind == "wall_drape":
        phrase = f"{_names(colors or [pal.fabric])} fabric drapes on the walls"
    else:
        phrase = str(kind or "decor").replace("_", " ")
    notes = str(el.get("notes") or "").strip()
    return f"{phrase} ({notes})" if notes else phrase


def build_prompts(
    brief: Mapping[str, Any],
    plan: Mapping[str, Mapping[str, Any]],
    *,
    mode: str,
    reference_names: Sequence[str] = (),
    instruction: str | None = None,
) -> dict[str, Any]:
    """Template prompts ``{global_prompt, zone_prompts, negative_prompt, source: "template"}``."""
    from app.services.privacy import with_people_negative

    pal = DecorPalette.build(brief, 0)
    style = " ".join([*(brief.get("style_tags") or [])[:3], str(brief.get("adat") or "")]).strip()
    mood = "evening reception" if brief.get("mood") == "evening" else "daytime ceremony"
    palette = ", ".join(f"{color_name(h, 'en')} ({h})" for h in pal.all_hex[:6])
    lighting = brief.get("lighting") or {}
    if mode == "region_edit":
        global_prompt = (f"Edit only inside the masked area: {instruction or 'decorate'}. Keep everything outside the "
                         f"mask exactly unchanged, photorealistic, matching the room's light and perspective.")
    else:
        global_prompt = (
            f"Photorealistic {style + ' ' if style else ''}wedding and event decoration of this venue photo for a {mood}. "
            f"Color palette: {palette}. Lighting: {lighting.get('temperature', 'warm')}"
            f"{', uplights' if lighting.get('uplight_hex') else ''}{', chandeliers' if lighting.get('chandeliers') else ''}"
            f"{', fairy lights' if lighting.get('fairy_lights') else ''}{', candles' if lighting.get('candles') else ''}. "
            "Keep the room's architecture, walls, windows, ceiling and perspective exactly as in the photo; only "
            "decorate the masked areas."
        )
        if mode == "catalog":
            names = ", ".join(dict.fromkeys(n for n in reference_names if n))[:400]
            global_prompt += (" Use only the provided reference decor items" + (f" ({names})" if names else "")
                              + "; do not invent any other decor.")
        else:
            global_prompt += " Inspiration concept: free creative interpretation, not limited to the catalog."
    zone_prompts: dict[str, str] = {}
    for zone_id, entry in plan.items():
        elements = entry.get("elements") or []
        label = _LABEL_WORDS.get(str(entry.get("label") or "other"), str(entry.get("label") or "area"))
        if elements:
            zone_prompts[zone_id] = f"{label}: " + "; ".join(_element_phrase(e, pal, brief) for e in elements)
        elif mode != "catalog":
            zone_prompts[zone_id] = f"{label}: elegant decor in the palette"
    return {
        "global_prompt": global_prompt[:2000],
        "zone_prompts": {k: v[:600] for k, v in zone_prompts.items()},
        "negative_prompt": with_people_negative(BASE_NEGATIVE),
        "source": "template",
    }


class _Polished(BaseModel):
    global_prompt: str = Field(max_length=1500)
    zone_prompts: dict[str, str] = Field(default_factory=dict)


_SYSTEM = (
    "You write concise prompts for a photo-editing model that decorates real venue photos for weddings and events. "
    "Rewrite the given prompts as fluent, concrete English image-editing instructions. Keep every color, flower "
    "type and catalog item name; do not add decor that is not mentioned; never mention people, guests, faces or "
    "persons; keep each zone prompt under 60 words and the global prompt under 120 words. Answer with JSON "
    "{\"global_prompt\": str, \"zone_prompts\": {zone_id: str}} using exactly the given zone ids."
)


def polish_prompts(prompts: dict[str, Any], *, org: Any = None) -> dict[str, Any]:
    """Polish template prompts with Gemini ``lite``; returns the input unchanged when unavailable."""
    from app.ai.gemini.client import LLMUnavailable, get_gemini
    from app.services.privacy import find_people_edit

    gemini = get_gemini()
    if not gemini.available(org):
        return prompts
    payload = {"global_prompt": prompts["global_prompt"], "zone_prompts": prompts["zone_prompts"]}
    try:
        result = gemini.generate_json(model="lite", system=_SYSTEM, prompt=json.dumps(payload, ensure_ascii=False),
                                      schema=_Polished, org=org, temperature=0.4, timeout=20)
    except LLMUnavailable as exc:
        log.info("prompt polishing unavailable (%s); using templates", exc.reason)
        return prompts
    except Exception:  # noqa: BLE001 - polishing is optional
        log.warning("prompt polishing failed; using templates", exc_info=True)
        return prompts
    zones = {k: v.strip()[:600] for k, v in result.zone_prompts.items() if k in prompts["zone_prompts"] and v.strip()}
    texts = [result.global_prompt, *zones.values()]
    if not result.global_prompt.strip() or any(find_people_edit(t) for t in texts):
        return prompts
    merged = {**prompts["zone_prompts"], **zones}
    return {**prompts, "global_prompt": result.global_prompt.strip()[:2000], "zone_prompts": merged, "source": "gemini"}
