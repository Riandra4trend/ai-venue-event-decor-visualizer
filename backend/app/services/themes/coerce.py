"""Lenient conversion of untrusted brief data into :class:`~app.schemas.themes.DesignBriefStructured`.

Used for Gemini output (post-validation of ``POST /briefs/parse``), for stored/foreign JSON
(:meth:`DesignBriefStructured.from_stored`) and by the rules path. Invalid enum values are mapped through
synonyms (``"roses"`` → ``rose``, ``"night"`` → ``evening``, ``"guest tables"`` → ``tables``) or dropped; every
change is reported as a localized warning in the brief's locale. The palette is completed to at least two
colors (base theme first, then neutral defaults) and capped at seven. :func:`coerce_structured` never raises.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.enums import ElementType
from app.core.i18n import t
from app.i18n import themes as _themes_messages  # noqa: F401  (registers warning texts)
from app.schemas.themes import MAX_PALETTE, MAX_ZONE_ELEMENTS, MIN_PALETTE, DesignBriefStructured
from app.services.themes.colors import safe_hex
from app.services.themes.element_schema import default_lighting, validate_params
from app.services.themes.rules_parser import flower_from_text, lexicon_lookup
from app.services.themes.vocab import (
    ADAT,
    ADAT_BY_STYLE_TAG,
    BRIEF_SOURCES,
    COLORS,
    DENSITIES,
    FILL_COLORS,
    LIGHT_INTENSITIES,
    LIGHT_TEMPERATURES,
    MOODS,
    PALETTE_ROLES,
    color_display_name,
    color_kind,
    fold,
    normalize_zone_key,
    to_slug,
)

log = logging.getLogger(__name__)

_ROLE_SYNONYMS = {
    "main": "primary", "base": "primary", "dominant": "primary", "utama": "primary", "dominan": "primary",
    "second": "secondary", "secondary_color": "secondary", "pendukung": "secondary", "support": "secondary",
    "highlight": "accent", "accent_color": "accent", "aksen": "accent", "pop": "accent",
    "background": "neutral", "netral": "neutral", "base_neutral": "neutral",
    "metal": "metallic", "metalik": "metallic", "gold": "metallic", "silver": "metallic",
}
_DENSITY_SYNONYMS = {
    "lots": "high", "abundant": "high", "banyak": "high", "full": "high", "heavy": "high", "dense": "high",
    "lush": "high", "lebat": "high", "rich": "high", "maximal": "high",
    "few": "low", "light": "low", "sparse": "low", "minimal": "low", "sedikit": "low", "subtle": "low",
    "airy": "low", "moderate": "medium", "normal": "medium", "sedang": "medium", "balanced": "medium",
}
_MOOD_SYNONYMS = {
    "night": "evening", "malam": "evening", "reception": "evening", "resepsi": "evening", "dinner": "evening",
    "daytime": "day", "siang": "day", "pagi": "day", "morning": "day", "akad": "day", "afternoon": "day",
    "ceremony": "day",
}
_TEMPERATURE_SYNONYMS = {"hangat": "warm", "dingin": "cool", "cold": "cool", "netral": "neutral", "natural": "neutral"}
_INTENSITY_SYNONYMS = {"lembut": "soft", "dim": "soft", "low": "soft", "redup": "soft", "high": "dramatic",
                       "strong": "dramatic", "dramatis": "dramatic", "normal": "medium", "sedang": "medium"}
_ELEMENT_SYNONYMS = {
    "drapery": "ceiling_drapery", "drape": "ceiling_drapery", "drapes": "ceiling_drapery",
    "ceiling_drape": "ceiling_drapery", "ceiling_drapes": "ceiling_drapery", "draperi": "ceiling_drapery",
    "gate": "entrance_gate", "arch": "entrance_gate", "gapura": "entrance_gate", "gerbang": "entrance_gate",
    "runner": "aisle_runner", "aisle_carpet": "aisle_runner", "linen": "table_linen", "linens": "table_linen",
    "tablecloth": "table_linen", "taplak": "table_linen", "chairs": "chair", "kursi": "chair",
    "flower": "flowers", "florals": "flowers", "floral": "flowers", "bunga": "flowers",
    "light": "lighting", "lights": "lighting", "lampu": "lighting", "sign": "signage", "signs": "signage",
    "pillar": "pillar_wrap", "pillars": "pillar_wrap", "booth": "photo_booth", "photobooth": "photo_booth",
    "wall": "wall_drape", "walls": "wall_drape", "wall_drapery": "wall_drape", "centrepiece": "centerpiece",
    "centerpieces": "centerpiece", "rug": "carpet", "karpet": "carpet", "stage_carpet": "carpet",
}


class Coercer:
    """Collects localized warnings while coercing values."""

    def __init__(self, locale: str) -> None:
        self.locale = locale if locale in ("id", "en") else "id"
        self.warnings: list[str] = []

    def warn(self, key: str, **params: Any) -> None:
        message = t(key, self.locale, **{k: _short(v) for k, v in params.items()})
        if message not in self.warnings:
            self.warnings.append(message)

    # --- scalars --------------------------------------------------------------------------------
    def hex(self, value: Any, field: str) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        out = safe_hex(value)
        if out is None and isinstance(value, str):
            key = lexicon_lookup(value, "color")
            out = COLORS[key].hex if key in COLORS else None
            if out is not None:
                self.warn("themes.warning.value_changed", field=field, value=value, fixed=out)
                return out
        if out is None:
            self.warn("themes.warning.invalid_color", field=field, value=value)
        return out

    def choice(self, value: Any, allowed: Sequence[str], synonyms: Mapping[str, str], field: str,
               default: str | None) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        slug = to_slug(value, max_length=40) if isinstance(value, str) else ""
        if slug in allowed:
            return slug
        fixed = synonyms.get(slug)
        if fixed is None and isinstance(value, str):
            fixed = synonyms.get(fold(value).strip())
        if fixed in allowed:
            self.warn("themes.warning.value_changed", field=field, value=value, fixed=fixed)
            return fixed
        self.warn("themes.warning.invalid_value", field=field, value=value)
        return default

    def flower_type(self, value: Any, field: str) -> str | None:
        found = flower_from_text(value) if isinstance(value, str) else None
        if found is None:
            self.warn("themes.warning.invalid_value", field=field, value=value)
            return None
        if to_slug(value, max_length=40) != found:
            self.warn("themes.warning.value_changed", field=field, value=value, fixed=found)
        return found

    def zone(self, value: Any, field: str, *, warn: bool = True) -> str | None:
        key = normalize_zone_key(value) if isinstance(value, str) else None
        if key is None and isinstance(value, str):
            key = lexicon_lookup(value, "zone")
            if key is None:
                element = lexicon_lookup(value, "element")
                if element:
                    from app.services.themes.element_schema import ELEMENTS

                    name = element[0]
                    key = ELEMENTS[name].default_zone if name in ELEMENTS else None
            if key is not None and warn:
                self.warn("themes.warning.value_changed", field=field, value=value, fixed=key)
        if key is None and warn:
            self.warn("themes.warning.invalid_value", field=field, value=value)
        return key

    def element_type(self, value: Any, field: str) -> str | None:
        if not isinstance(value, str):
            self.warn("themes.warning.invalid_value", field=field, value=value)
            return None
        slug = to_slug(value, max_length=40)
        if ElementType.has(slug):
            return slug
        fixed = _ELEMENT_SYNONYMS.get(slug)
        if fixed is None:
            element = lexicon_lookup(value, "element")
            name = element[0] if element else None
            fixed = name if name and ElementType.has(name) else None
        if fixed is not None:
            self.warn("themes.warning.value_changed", field=field, value=value, fixed=fixed)
            return fixed
        self.warn("themes.warning.invalid_value", field=field, value=value)
        return None

    def params(self, element: str, value: Any, field: str) -> dict[str, Any]:
        if isinstance(value, list):  # Gemini draft: [{key, value}]
            pairs: dict[str, Any] = {}
            for item in value:
                if isinstance(item, Mapping) and isinstance(item.get("key"), str):
                    pairs[item["key"]] = item.get("value")
            value = pairs
        clean, problems = validate_params(element, value if isinstance(value, Mapping) else {}, strict=False)
        for problem in problems:
            label = f"{field}.{problem.key}"
            if problem.code in ("unknown_param", "invalid_value"):
                self.warn("themes.warning.invalid_value", field=label, value=problem.value)
            else:
                self.warn("themes.warning.value_changed", field=label, value=problem.value, fixed=clean.get(problem.key))
        return clean


def _short(value: Any) -> str:
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "…"


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def _line(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def coerce_palette(items: Any, c: Coercer, *, base_palette: Sequence[Mapping[str, Any]] = (),
                   locale: str) -> list[dict[str, Any]]:
    """Palette entries → valid ``{hex, role, name}`` (2–7, unique hexes, one primary)."""
    out: list[dict[str, Any]] = []
    for index, item in enumerate(items if isinstance(items, list) else []):
        if isinstance(item, str):
            item = {"hex": item}
        if not isinstance(item, Mapping):
            continue
        hex_value = c.hex(item.get("hex"), f"palette[{index}].hex")
        if hex_value is None or any(e["hex"] == hex_value for e in out):
            continue
        kind = color_kind(hex_value)
        fallback = "metallic" if kind == "metallic" else "neutral" if kind == "neutral" else "accent"
        role = c.choice(item.get("role"), PALETTE_ROLES, _ROLE_SYNONYMS, f"palette[{index}].role", fallback)
        out.append({"hex": hex_value, "role": role, "name": _line(item.get("name"), 60)})
    if len(out) > MAX_PALETTE:
        out = out[:MAX_PALETTE]
        c.warn("themes.warning.palette_trimmed", max=MAX_PALETTE)
    if len(out) < MIN_PALETTE:
        filled = False
        for entry in base_palette:
            hex_value = safe_hex(entry.get("hex")) if isinstance(entry, Mapping) else None
            if hex_value is None or any(e["hex"] == hex_value for e in out):
                continue
            role = entry.get("role") if entry.get("role") in PALETTE_ROLES else "accent"
            name = entry.get("name") if isinstance(entry.get("name"), str) else ""
            i18n = entry.get("name_i18n")
            if isinstance(i18n, Mapping) and isinstance(i18n.get(locale), str) and i18n.get(locale):
                name = i18n[locale]
            out.append({"hex": hex_value, "role": role, "name": _line(name, 60)})
            filled = True
            if len(out) >= MIN_PALETTE:
                break
        for key, role in FILL_COLORS:
            if len(out) >= MIN_PALETTE:
                break
            hex_value = COLORS[key].hex
            if any(e["hex"] == hex_value for e in out):
                continue
            out.append({"hex": hex_value, "role": role, "name": COLORS[key].name(locale)})
            filled = True
        if filled:
            c.warn("themes.warning.palette_filled")
    if out and not any(e["role"] == "primary" for e in out):
        target = next((e for e in out if color_kind(e["hex"]) == "chromatic"), out[0])
        target["role"] = "primary"
    for entry in out:
        if not entry["name"]:
            entry["name"] = color_display_name(entry["hex"], locale)
    return out


def coerce_flowers(items: Any, c: Coercer) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, item in enumerate(items if isinstance(items, list) else []):
        if isinstance(item, str):
            item = {"type": item}
        if not isinstance(item, Mapping):
            continue
        flower = c.flower_type(item.get("type"), f"flowers[{index}].type")
        if flower is None:
            continue
        out.append({
            "type": flower,
            "color_hex": c.hex(item.get("color_hex"), f"flowers[{index}].color_hex"),
            "density": c.choice(item.get("density"), DENSITIES, _DENSITY_SYNONYMS, f"flowers[{index}].density",
                                "medium"),
        })
    return out[:10]


def coerce_lighting(value: Any, c: Coercer, mood: str) -> dict[str, Any]:
    lighting = default_lighting(mood)
    if not isinstance(value, Mapping):
        return lighting
    for key in ("uplights", "chandeliers", "fairy_lights", "candles"):
        raw = value.get(key)
        if isinstance(raw, bool):
            lighting[key] = raw
        elif raw is not None:
            clean, problems = validate_params("lighting", {key: raw}, strict=False)
            if key in clean:
                lighting[key] = clean[key]
            elif problems:
                c.warn("themes.warning.invalid_value", field=f"lighting.{key}", value=raw)
    if "temperature" in value:
        lighting["temperature"] = c.choice(value.get("temperature"), LIGHT_TEMPERATURES, _TEMPERATURE_SYNONYMS,
                                           "lighting.temperature", lighting["temperature"])
    if "intensity" in value:
        lighting["intensity"] = c.choice(value.get("intensity"), LIGHT_INTENSITIES, _INTENSITY_SYNONYMS,
                                         "lighting.intensity", lighting["intensity"])
    if "uplight_hex" in value:
        lighting["uplight_hex"] = c.hex(value.get("uplight_hex"), "lighting.uplight_hex")
        if lighting["uplight_hex"] and "uplights" not in value:
            lighting["uplights"] = True
    return lighting


def coerce_zones(value: Any, c: Coercer) -> dict[str, dict[str, Any]]:
    entries: list[tuple[Any, Any]] = []
    if isinstance(value, Mapping):
        entries = list(value.items())
    elif isinstance(value, list):  # Gemini draft: [{zone, elements, notes}]
        entries = [(item.get("zone"), item) for item in value if isinstance(item, Mapping)]
    zones: dict[str, dict[str, Any]] = {}
    for raw_zone, zone_value in entries:
        zone = c.zone(raw_zone, "zones")
        if zone is None:
            continue
        if isinstance(zone_value, list):
            zone_value = {"elements": zone_value}
        if not isinstance(zone_value, Mapping):
            continue
        target = zones.setdefault(zone, {"elements": [], "notes": ""})
        notes = _text(zone_value.get("notes"), 1000)
        if notes and notes not in target["notes"]:
            target["notes"] = (target["notes"] + " " + notes).strip()[:1000]
        for index, element_value in enumerate(zone_value.get("elements") or []):
            if not isinstance(element_value, Mapping):
                continue
            field = f"zones.{zone}[{index}]"
            element = c.element_type(element_value.get("element"), f"{field}.element")
            if element is None:
                continue
            if len(target["elements"]) >= MAX_ZONE_ELEMENTS:
                c.warn("themes.warning.invalid_value", field=field, value=element)
                continue
            ids = [i.strip()[:64] for i in (element_value.get("catalog_item_ids") or []) if isinstance(i, str) and i.strip()]
            target["elements"].append({
                "element": element,
                "params": c.params(element, element_value.get("params"), f"{field}.{element}"),
                "catalog_item_ids": list(dict.fromkeys(ids))[:20],
                "notes": _text(element_value.get("notes"), 1000),
            })
    return zones


def coerce_matches(items: Any, c: Coercer) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, Mapping):
            continue
        item_id = item.get("item_id")
        if not isinstance(item_id, str) or not item_id.strip() or len(item_id.strip()) > 64:
            c.warn("themes.warning.invalid_value", field=f"catalog_matches[{index}].item_id", value=item_id)
            continue
        variant = item.get("variant_id")
        zone = item.get("zone")
        hint = item.get("quantity_hint")
        try:
            quantity = int(hint) if hint is not None and not isinstance(hint, bool) else None
        except (TypeError, ValueError):
            quantity = None
        out.append({
            "item_id": item_id.strip(),
            "variant_id": variant.strip()[:64] if isinstance(variant, str) and variant.strip() else None,
            "reason": _line(item.get("reason"), 200),
            "zone": c.zone(zone, f"catalog_matches[{index}].zone") if zone else None,
            "quantity_hint": quantity if quantity is not None and 1 <= quantity <= 100_000 else None,
        })
    return out[:50]


def coerce_adat(value: Any, c: Coercer) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    slug = to_slug(value)
    if slug in ADAT:
        return slug
    fixed = ADAT_BY_STYLE_TAG.get(slug) or lexicon_lookup(value, "adat")
    if fixed:
        if fixed != slug:
            c.warn("themes.warning.value_changed", field="adat", value=value, fixed=fixed)
        return str(fixed)
    return slug or None


def coerce_structured(data: Mapping[str, Any], *, locale: str | None = None,
                      base_palette: Sequence[Mapping[str, Any]] = (), source: str | None = None,
                      default_mood: str | None = None) -> tuple[DesignBriefStructured, list[str]]:
    """Coerce *data* into a valid brief; returns ``(brief, new_warnings)``. Never raises."""
    raw_locale = data.get("locale") if isinstance(data, Mapping) else None
    loc = raw_locale if raw_locale in ("id", "en") else (locale if locale in ("id", "en") else "id")
    c = Coercer(loc)
    data = data if isinstance(data, Mapping) else {}
    mood = c.choice(data.get("mood"), MOODS, _MOOD_SYNONYMS, "mood", default_mood or "evening") or "evening"
    styles = []
    for value in data.get("style_tags") or []:
        slug = to_slug(value) if isinstance(value, str) else ""
        if slug and slug not in styles:
            styles.append(slug)
    materials: list[str] = []
    for value in data.get("materials") or []:
        text = _line(value, 60)
        if text and text not in materials:
            materials.append(text)
    theme_key = to_slug(data.get("theme_key"), max_length=80) if isinstance(data.get("theme_key"), str) else ""
    previous = [w[:300] for w in (data.get("warnings") or []) if isinstance(w, str) and w.strip()]
    result = {
        "version": 1,
        "title": _line(data.get("title"), 200),
        "locale": loc,
        "theme_key": theme_key or None,
        "style_tags": styles[:12],
        "adat": coerce_adat(data.get("adat"), c),
        "mood": mood,
        "palette": coerce_palette(data.get("palette"), c, base_palette=base_palette, locale=loc),
        "flowers": coerce_flowers(data.get("flowers"), c),
        "materials": materials[:20],
        "lighting": coerce_lighting(data.get("lighting"), c, mood),
        "zones": coerce_zones(data.get("zones"), c),
        "catalog_matches": coerce_matches(data.get("catalog_matches"), c),
        "notes": _text(data.get("notes"), 2000),
        "source": source if source in BRIEF_SOURCES else (
            data.get("source") if data.get("source") in BRIEF_SOURCES else "manual"),
        "warnings": [],
    }
    result["warnings"] = list(dict.fromkeys(previous + c.warnings))[:50]
    try:
        return DesignBriefStructured.model_validate(result), c.warnings
    except Exception:  # pragma: no cover - defensive: coerced data should always validate
        log.exception("coerced brief failed validation; returning a minimal brief")
        minimal = {
            "version": 1, "title": result["title"], "locale": loc, "mood": mood,
            "palette": coerce_palette([], Coercer(loc), base_palette=base_palette, locale=loc),
            "lighting": default_lighting(mood), "source": result["source"], "warnings": result["warnings"],
        }
        return DesignBriefStructured.model_validate(minimal), c.warnings


__all__ = [
    "Coercer",
    "coerce_adat",
    "coerce_flowers",
    "coerce_lighting",
    "coerce_matches",
    "coerce_palette",
    "coerce_structured",
    "coerce_zones",
]
