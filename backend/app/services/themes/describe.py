"""Natural-language phrases of briefs and elements (English for image-model prompts, Indonesian for UI/proposals).

Helpers for consumers of :class:`~app.schemas.themes.DesignBriefStructured` (B5 prompt building, B8 proposal
text)::

    element_phrase({"element": "backdrop", "params": {"style": "carved_gebyok", "color_hex": "#5C3A1E"}})
    # 'backdrop: carved teak gebyok (javanese), dark brown (#5C3A1E)'
    zone_phrases(brief)        # {"pelaminan": "...", "aisle": "..."}
    brief_summary(brief)       # one paragraph (style, palette, flowers, lighting, mood)
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.enums import ENUM_LABELS
from app.schemas.themes import DesignBriefStructured
from app.services.themes.element_schema import ELEMENTS
from app.services.themes.vocab import ADAT, ZONE_BY_KEY, color_display_name


def _label(group: str, value: Any, locale: str) -> str:
    return (ENUM_LABELS.get(group, {}).get(str(value), {}) or {}).get(locale) or str(value).replace("_", " ")


def element_phrase(element: Mapping[str, Any], locale: str = "en", *, with_notes: bool = True) -> str:
    """``"<element>: <option labels>, <color names (#hex)>[ — notes]"`` (lower-case labels)."""
    name = str(element.get("element"))
    definition = ELEMENTS.get(name)
    params = dict(element.get("params") or {})
    parts: list[str] = []
    if definition is not None:
        for param in definition.params:
            value = params.get(param.key)
            if value is None or value == "" or value is False:
                continue
            if param.type == "enum":
                label = param.option_label(value, locale)
                if name == "flowers" and param.key == "density":
                    label = f"{label} {'density' if locale == 'en' else 'kepadatan'}".lower()
                parts.append((label or str(value)).lower())
            elif param.type == "color":
                parts.append(f"{param.label.get(locale, param.key).lower()} {color_display_name(value, locale).lower()} "
                             f"({value})" if param.key != "color_hex" else
                             f"{color_display_name(value, locale).lower()} ({value})")
            elif param.type == "bool":
                parts.append(param.label.get(locale, param.key).lower())
            elif param.type == "number":
                parts.append(f"{param.label.get(locale, param.key).lower()} {value}{param.unit or ''}")
            elif param.type == "text" and value:
                parts.append(f'"{value}"')
    text = f"{_label('ElementType', name, locale).lower()}: {', '.join(parts)}" if parts else \
        _label("ElementType", name, locale).lower()
    notes = element.get("notes")
    if with_notes and isinstance(notes, str) and notes.strip():
        text += f" — {notes.strip()}"
    return text


def zone_phrases(brief: DesignBriefStructured | Mapping[str, Any], locale: str = "en") -> dict[str, str]:
    """``{zone_key: "<zone label>: <element phrases>; …"}``."""
    structured = brief if isinstance(brief, DesignBriefStructured) else DesignBriefStructured.from_stored(brief)
    out: dict[str, str] = {}
    for zone, value in structured.zones.items():
        zone_def = ZONE_BY_KEY.get(zone)
        label = zone_def.label.get(locale, zone) if zone_def else zone
        phrases = [element_phrase(e.model_dump(mode="json"), locale) for e in value.elements]
        if value.notes:
            phrases.append(value.notes)
        out[zone] = f"{label}: " + "; ".join(phrases) if phrases else label
    return out


def brief_summary(brief: DesignBriefStructured | Mapping[str, Any], locale: str = "en") -> str:
    """One-paragraph summary: style & adat, palette, flowers, materials, lighting, mood."""
    s = brief if isinstance(brief, DesignBriefStructured) else DesignBriefStructured.from_stored(brief)
    en = locale == "en"
    parts: list[str] = []
    if s.title:
        parts.append(s.title)
    if s.adat in ADAT:
        parts.append((f"{ADAT[s.adat].label['en']} traditional decor" if en else f"dekorasi adat {ADAT[s.adat].label['id']}"))
    if s.style_tags:
        parts.append(("style: " if en else "gaya: ") + ", ".join(t.replace("_", " ") for t in s.style_tags))
    parts.append(("palette: " if en else "palet: ") + ", ".join(
        f"{color_display_name(c.hex, locale).lower()} {c.hex} ({c.role})" for c in s.palette))
    if s.flowers:
        parts.append(("flowers: " if en else "bunga: ") + ", ".join(
            f"{_label('FlowerType', f.type, locale).lower()}"
            + (f" {color_display_name(f.color_hex, locale).lower()}" if f.color_hex else "")
            + f" ({f.density})" for f in s.flowers))
    if s.materials:
        parts.append(("materials: " if en else "bahan: ") + ", ".join(s.materials))
    light = s.lighting
    lights = [light.temperature, light.intensity]
    lights += [k.replace("_", " ") for k in ("uplights", "chandeliers", "fairy_lights", "candles") if getattr(light, k)]
    parts.append(("lighting: " if en else "pencahayaan: ") + ", ".join(lights))
    if en:
        parts.append("mood: " + ("day ceremony" if s.mood == "day" else "evening reception"))
    else:
        parts.append("suasana: " + ("acara siang" if s.mood == "day" else "resepsi malam"))
    return ". ".join(p for p in parts if p) + "."


__all__ = ["brief_summary", "element_phrase", "zone_phrases"]
