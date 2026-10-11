"""Brief builders (DV-FR-20/21/22/26/27).

* :func:`theme_to_structured` – a theme (preset or organization theme) as a structured brief in a locale
  (localized palette names and element notes; ``corporate_brand`` takes the organization's brand colors);
* :func:`select_base_key` – which preset a free-text brief builds on (adat > explicit theme names > event type >
  style words > color heuristics);
* :func:`build_rules_structured` – merge the :class:`~app.services.themes.rules_parser.ParsedText` overrides
  (colors, flowers, density, styles, adat, mood, lighting, zones, elements, negations, cultural cues) and the
  optional reference-image hints onto the base theme.

All functions are pure (no database); they return plain dicts in the §4.8 shape plus localized warnings.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.i18n import t
from app.i18n import themes as _themes_messages  # noqa: F401  (registers warning texts)
from app.services.themes.colors import NEGATION_DELTA, SAME_COLOR_DELTA, distance, safe_hex
from app.services.themes.element_schema import ELEMENTS, LIGHTING_KEYS, ZONE_MAIN_ELEMENT, default_lighting
from app.services.themes.presets import CORPORATE_KEY, PRESETS, PresetDef
from app.services.themes.rules_parser import ColorUse, ParsedText
from app.services.themes.vocab import (
    ADAT,
    COLORS,
    FILL_COLORS,
    MAIN_STAGE_ZONES,
    STYLE_TAGS,
    color_display_name,
    color_kind,
    normalize_zone_key,
)

FLOWER_FOCUS_ZONES: tuple[str, ...] = ("pelaminan", "stage", "backdrop", "aisle", "entrance", "tables")
MAX_PALETTE = 7


def _n(en: str, id_: str) -> dict[str, str]:
    return {"en": en, "id": id_}


#: Flowers whose color is natural: the theme color never recolors them (jasmine stays white, pampas beige).
NATURAL_FLOWER_COLORS: dict[str, str] = {
    "jasmine": "#FFFFFF", "baby_breath": "#FFFFFF", "frangipani": "#FFFFFF", "eucalyptus": "#9CAF88",
    "mixed_greenery": "#5E7F4F", "pampas": "#E8D9C0", "dried": "#C19A6B", "sunflower": "#F2C94C",
}

#: Cultural cues mentioned in a brief → zone notes (and an element where one fits).
CUES: dict[str, dict[str, Any]] = {
    "kembar_mayang": {
        "zone": "pelaminan",
        "zones": ("pelaminan", "stage"),
        "element": ("flowers", {"type": "mixed_greenery", "density": "medium"}),
        "notes": _n("A pair of kembar mayang (janur and leaf arrangements) flanking the pelaminan.",
                    "Sepasang kembar mayang (rangkaian janur dan dedaunan) di kiri-kanan pelaminan."),
    },
    "tuwuhan": {
        "zone": "entrance",
        "zones": ("entrance",),
        "notes": _n("Tuwuhan (pisang raja, cengkir gading, padi and tebu) on both sides of the gate.",
                    "Tuwuhan (pisang raja, cengkir gading, padi, dan tebu) di kedua sisi gerbang."),
    },
    "penjor": {
        "zone": "entrance",
        "zones": ("entrance", "aisle"),
        "notes": _n("A pair of penjor (tall curved bamboo poles decorated with janur) at the gate.",
                    "Sepasang penjor (bambu tinggi melengkung berhias janur) di gerbang."),
    },
    "carano": {
        "zone": "pelaminan",
        "zones": ("pelaminan", "tables", "entrance"),
        "notes": _n("Carano (brass betel tray) in front of the pelaminan.",
                    "Carano (wadah sirih kuningan) di depan pelaminan."),
    },
    "seserahan": {
        "zone": "tables",
        "zones": ("tables", "pelaminan", "stage"),
        "notes": _n("A table for the seserahan trays and gift boxes.", "Meja untuk nampan dan kotak seserahan."),
    },
    "ondel_ondel": {
        "zone": "entrance",
        "zones": ("entrance", "aisle", "pelaminan"),
        "notes": _n("A pair of ondel-ondel welcoming the guests.", "Sepasang ondel-ondel penyambut tamu."),
    },
    "kembang_kelapa": {
        "zone": "aisle",
        "zones": ("aisle", "entrance", "pelaminan"),
        "notes": _n("Kembang kelapa (colourful paper flowers on bamboo sticks) along the way.",
                    "Kembang kelapa (rangkaian kertas warna-warni pada batang bambu) di sepanjang jalur."),
    },
    "tedung": {
        "zone": "aisle",
        "zones": ("aisle", "entrance", "pelaminan"),
        "notes": _n("Tedung (ceremonial umbrellas) along the way.", "Tedung (payung upacara) di sepanjang jalur."),
    },
    "double_happiness": {
        "zone": "pelaminan",
        "zones": ("pelaminan", "stage", "backdrop", "entrance", "photo_booth"),
        "notes": _n("Gold double-happiness (囍) sign on the backdrop.", "Aksara double-happiness (囍) emas pada backdrop."),
    },
    "poleng": {
        "zone": "pillar",
        "zones": ("pillar", "entrance"),
        "element": ("pillar_wrap", {"style": "fabric", "color_hex": "#111111"}),
        "notes": _n("Kain poleng (black-and-white checked cloth) wraps.", "Balutan kain poleng (kotak hitam-putih)."),
    },
    "lanterns": {
        "zone": "ceiling",
        "zones": ("ceiling", "entrance", "aisle", "tables"),
        "notes": _n("Hanging paper lanterns.", "Lampion kertas bergantung."),
    },
}


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def localized(value: Any, locale: str) -> str:
    """``{en, id}`` → text in *locale* (falls back to the other language); strings pass through."""
    if isinstance(value, Mapping):
        primary = value.get(locale)
        if isinstance(primary, str) and primary:
            return primary
        for other in ("en", "id"):
            text = value.get(other)
            if isinstance(text, str) and text:
                return text
        return ""
    return value if isinstance(value, str) else ""


def theme_payload(theme: Any) -> dict[str, Any]:
    """A theme row, a :class:`PresetDef` or a mapping → plain dict of the theme fields."""
    if isinstance(theme, Mapping):
        return dict(theme)
    if isinstance(theme, PresetDef):
        return {"id": None, "key": theme.key, **theme.row_values()}
    fields = ("id", "key", "name", "description", "palette", "elements", "mood", "materials", "flowers",
              "style_tags", "adat")
    return {f: getattr(theme, f, None) for f in fields}


def _palette_name(entry: Mapping[str, Any], locale: str) -> str:
    name = localized(entry.get("name_i18n"), locale) if entry.get("name_i18n") else ""
    if not name and isinstance(entry.get("name"), str):
        name = entry["name"]
    return name or color_display_name(str(entry.get("hex")), locale)


def brand_palette(brand_colors: Sequence[Any], locale: str) -> list[dict[str, Any]] | None:
    """Organization brand colors → palette (primary, secondary, accents + white/silver); ``None`` if none."""
    hexes: list[str] = []
    for value in brand_colors or []:
        hex_value = safe_hex(value)
        if hex_value and hex_value not in hexes:
            hexes.append(hex_value)
    if not hexes:
        return None
    roles = ("primary", "secondary", "accent", "accent", "accent")
    palette = [{"hex": h, "role": roles[i], "name": color_display_name(h, locale)} for i, h in enumerate(hexes[:5])]
    for hex_value, role in (("#FFFFFF", "neutral"), ("#C0C0C0", "metallic")):
        if len(palette) < MAX_PALETTE and all(distance(hex_value, p["hex"]) >= SAME_COLOR_DELTA for p in palette):
            palette.append({"hex": hex_value, "role": role, "name": color_display_name(hex_value, locale)})
    return palette


def _recolor(value: Any, mapping: Mapping[str, str]) -> Any:
    if isinstance(value, str) and value in mapping:
        return mapping[value]
    return value


def _element_color_keys(element: str) -> list[str]:
    definition = ELEMENTS.get(element)
    return [p.key for p in definition.params if p.type == "color"] if definition else []


# ---------------------------------------------------------------------------------------------
# theme → brief
# ---------------------------------------------------------------------------------------------
def theme_to_structured(theme: Any, *, locale: str, brand_colors: Sequence[Any] = (),
                        source: str = "preset") -> tuple[dict[str, Any], list[str]]:
    """Structured brief (§4.8 dict, not yet validated) of *theme* in *locale*; returns ``(brief, warnings)``."""
    data = theme_payload(theme)
    warnings: list[str] = []
    palette = [
        {"hex": safe_hex(p.get("hex")), "role": p.get("role") or "accent", "name": _palette_name(p, locale)}
        for p in data.get("palette") or [] if isinstance(p, Mapping) and safe_hex(p.get("hex"))
    ]
    color_map: dict[str, str] = {}
    if data.get("key") == CORPORATE_KEY:
        brand = brand_palette(brand_colors, locale)
        if brand:
            for entry in palette:
                target = next((b for b in brand if b["role"] == entry["role"]), None)
                if target is not None:
                    color_map[entry["hex"]] = target["hex"]
            palette = brand
        else:
            warnings.append(t("themes.warning.brand_colors_missing", locale))
    zones: dict[str, dict[str, Any]] = {}
    lighting_source: dict[str, Any] | None = None
    for raw_zone, elements in (data.get("elements") or {}).items():
        zone = normalize_zone_key(raw_zone)
        if zone is None or not isinstance(elements, list):
            continue
        out = zones.setdefault(zone, {"elements": [], "notes": ""})
        for element in elements:
            if not isinstance(element, Mapping) or element.get("element") not in ELEMENTS:
                continue
            params = {k: _recolor(v, color_map) for k, v in dict(element.get("params") or {}).items()}
            notes = localized(element.get("notes_i18n"), locale) if element.get("notes_i18n") else ""
            out["elements"].append({
                "element": element["element"],
                "params": params,
                "catalog_item_ids": list(element.get("catalog_item_ids") or []),
                "notes": notes or (element.get("notes") or ""),
            })
            if element["element"] == "lighting" and (lighting_source is None or zone == "ceiling"):
                lighting_source = params
    mood = data.get("mood") if data.get("mood") in ("day", "evening") else "evening"
    lighting = default_lighting(mood)
    if lighting_source:
        lighting.update({k: v for k, v in lighting_source.items() if k in LIGHTING_KEYS})
    flowers = [
        {**f, "color_hex": _recolor(f.get("color_hex"), color_map)}
        for f in copy.deepcopy(data.get("flowers") or []) if isinstance(f, Mapping)
    ]
    style_tags = list(data.get("style_tags") or [])
    adat = data.get("adat")
    if adat in ADAT and ADAT[adat].style_tag not in style_tags:
        style_tags.append(ADAT[adat].style_tag)
    brief = {
        "version": 1,
        "title": localized(data.get("name"), locale),
        "locale": locale,
        "theme_key": data.get("key"),
        "style_tags": style_tags,
        "adat": adat,
        "mood": mood,
        "palette": palette,
        "flowers": flowers,
        "materials": list(data.get("materials") or []),
        "lighting": lighting,
        "zones": zones,
        "catalog_matches": [],
        "notes": "",
        "source": source,
        "warnings": list(warnings),
    }
    return brief, warnings


# ---------------------------------------------------------------------------------------------
# base selection
# ---------------------------------------------------------------------------------------------
_COLOR_PRESET: dict[str, str] = {
    **dict.fromkeys(("red", "dark_red", "maroon", "burgundy", "pink", "fuchsia", "coral", "salmon"), "red_romance"),
    **dict.fromkeys(("green", "dark_green", "sage", "olive", "emerald"), "rustic_greenery"),
    **dict.fromkeys(("terracotta", "dusty_pink", "tan", "mocha", "brown", "dark_brown", "nude", "mustard", "orange"),
                    "boho"),
    **dict.fromkeys(("blush", "lilac", "lavender", "mint", "peach", "light_blue", "sky_blue", "light_green",
                     "yellow", "turquoise"), "garden_party"),
    **dict.fromkeys(("black", "charcoal", "gray", "navy", "teal", "royal_blue", "blue", "purple"),
                    "modern_minimalist"),
}


def select_base_key(parsed: ParsedText, *, event_type: str | None = None) -> str:
    """Preset key a free-text brief builds on (see module docstring)."""
    for adat in parsed.adat:
        if adat in ADAT:
            return ADAT[adat].preset_key
    blocked = set(parsed.negated_presets)
    candidates = sorted(
        (p for p in parsed.presets if p[0] not in blocked and p[0] in PRESETS),
        key=lambda p: (-p[1], p[2]),
    )
    if candidates and candidates[0][1] >= 3:
        return candidates[0][0]
    if event_type == "sangjit":
        return "sangjit_red_gold"
    if event_type in ("corporate", "product_launch", "exhibition"):
        return CORPORATE_KEY
    if candidates:
        return candidates[0][0]
    themed = [c for c in parsed.colors if c.attached_to is None] + [
        c for c in parsed.colors if c.attached_to == "flower"]  # "red roses everywhere" → red romance
    for color in themed:
        if color_kind(color.hex) == "chromatic" and color.key in _COLOR_PRESET and color.role_hint != "accent":
            return _COLOR_PRESET[color.key]
    return "white_gold_classic"


# ---------------------------------------------------------------------------------------------
# palette merge
# ---------------------------------------------------------------------------------------------
def _color_name(use: ColorUse, locale: str) -> str:
    known = COLORS.get(use.key)
    if known is not None and known.hex == use.hex:
        return known.name(locale)
    return color_display_name(use.hex, locale)


def merge_palette(text_colors: Sequence[ColorUse], *, base: Sequence[Mapping[str, Any]],
                  reference: Sequence[Mapping[str, Any]] = (), negated: Sequence[str] = (),
                  locale: str) -> list[dict[str, Any]]:
    """Text colors first, then reference hints, then the base palette; negated colors removed; 2–7 colors.

    Primary: an explicit "dominan/utama" color, else the first non-metallic global color ("putih emas" → white),
    else the color of the flowers ("red roses everywhere"), else a global metallic ("tema emas"); without any of
    them the base theme keeps its primary. Other text colors are metallic/neutral by kind, ``accent`` when hinted
    ("aksen emas"), secondary/accent otherwise. Base colors keep their role unless it is taken (primary →
    secondary → accent). A base color duplicating a text color is skipped but hands its primary/secondary role to
    that text color when the role is still free (the base white primary stays primary when the text only said
    "white orchids").
    """
    out: list[dict[str, Any]] = []

    def taken(role: str) -> bool:
        return any(e["role"] == role for e in out)

    def blocked(hex_value: str) -> bool:
        return any(distance(hex_value, n) < NEGATION_DELTA for n in negated)

    def add(hex_color: Any, role: str, name: str, *, pool: int | None = None) -> bool:
        hex_value = safe_hex(hex_color)
        if hex_value is None or len(out) >= MAX_PALETTE or blocked(hex_value):
            return False
        candidates = out if pool is None else out[:pool]
        if any(distance(hex_value, e["hex"]) < SAME_COLOR_DELTA for e in candidates) or any(
                e["hex"] == hex_value for e in out):
            return False
        out.append({"hex": hex_value, "role": role, "name": name or color_display_name(hex_value, locale)})
        return True

    def demote(role: str) -> str:
        if role == "primary" and taken("primary"):
            role = "secondary"
        if role == "secondary" and taken("secondary"):
            role = "accent"
        return role

    ordered = [c for c in text_colors if c.attached_to is None] + [c for c in text_colors if c.attached_to is not None]
    globals_ = [c for c in ordered if c.attached_to is None]
    primary = (
        next((c for c in ordered if c.role_hint == "primary"), None)
        or next((c for c in globals_ if color_kind(c.hex) != "metallic" and c.role_hint != "accent"), None)
        or next((c for c in ordered if c.attached_to == "flower" and color_kind(c.hex) == "chromatic"
                 and c.role_hint != "accent"), None)
        or next((c for c in globals_ if c.role_hint != "accent"), None)
    )
    for use in ordered:
        kind = color_kind(use.hex)
        if use is primary:
            role = "primary"
        elif use.role_hint == "accent":
            role = "metallic" if kind == "metallic" else "accent"
        elif kind == "metallic":
            role = "metallic"
        elif kind == "neutral":
            role = "neutral"
        elif use.attached_to is None and not taken("secondary"):
            role = "secondary"
        else:
            role = "accent"
        add(use.hex, role, _color_name(use, locale))
    for entry in reference:
        add(entry.get("hex"), demote(str(entry.get("role") or "accent")), str(entry.get("name") or ""))
    own = len(out)
    for entry in base:
        hex_value = safe_hex(entry.get("hex"))
        if hex_value is None or blocked(hex_value):
            continue
        role = str(entry.get("role") or "accent")
        twin = next((e for e in out[:own] if distance(hex_value, e["hex"]) < SAME_COLOR_DELTA), None)
        if twin is not None:
            if role in ("primary", "secondary") and not taken(role) and twin["role"] in ("neutral", "accent"):
                twin["role"] = role
            continue
        add(hex_value, demote(role), str(entry.get("name") or ""), pool=own)
    if out and not taken("primary"):
        target = next((e for e in out if color_kind(e["hex"]) == "chromatic"), out[0])
        target["role"] = "primary"
    for key, role in FILL_COLORS:
        if len(out) >= 2:
            break
        add(COLORS[key].hex, role, COLORS[key].name(locale))
    return out


# ---------------------------------------------------------------------------------------------
# zones
# ---------------------------------------------------------------------------------------------
def _palette_color(palette: Sequence[Mapping[str, Any]], role: str | None) -> str | None:
    for wanted in (role, "primary"):
        for entry in palette:
            if entry["role"] == wanted:
                return entry["hex"]
    return palette[0]["hex"] if palette else None


def _default_zone(element: str, zones: Mapping[str, Any]) -> str:
    if element == "backdrop":
        return next((z for z in MAIN_STAGE_ZONES if z in zones), "pelaminan")
    if element == "carpet":
        return next((z for z in ("pelaminan", "stage") if z in zones), "pelaminan")
    return ELEMENTS[element].default_zone


def _new_element(element: str, params: Mapping[str, Any], palette: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    clean = dict(params)
    definition = ELEMENTS[element]
    main_color = next((p for p in definition.params if p.type == "color" and p.key in ("color_hex",)), None)
    if main_color is not None and clean.get("color_hex") is None:
        clean["color_hex"] = _palette_color(palette, main_color.palette_role)
    return {"element": element, "params": clean, "catalog_item_ids": [], "notes": ""}


def _upsert_element(zones: dict[str, Any], zone: str, element: str, params: Mapping[str, Any],
                    palette: Sequence[Mapping[str, Any]], *, match_param: str | None = None) -> None:
    target = zones.setdefault(zone, {"elements": [], "notes": ""})
    for existing in target["elements"]:
        if existing["element"] != element:
            continue
        if match_param is not None and existing["params"].get(match_param) != params.get(match_param):
            continue
        existing["params"] = {**existing["params"], **params}
        return
    if len(target["elements"]) < 30:
        target["elements"].append(_new_element(element, params, palette))


def _upsert_flower(zones: dict[str, Any], zone: str, flower: Mapping[str, Any]) -> None:
    target = zones.setdefault(zone, {"elements": [], "notes": ""})
    for existing in target["elements"]:
        if existing["element"] == "flowers" and existing["params"].get("type") == flower["type"]:
            params = dict(existing["params"])
            if flower.get("color_hex"):
                params["color_hex"] = flower["color_hex"]
            if flower.get("density"):
                params["density"] = flower["density"]
            existing["params"] = params
            return
    element = {"element": "flowers", "params": {k: v for k, v in flower.items() if v is not None},
               "catalog_item_ids": [], "notes": ""}
    first = next((i for i, e in enumerate(target["elements"]) if e["element"] == "flowers"), None)
    if len(target["elements"]) >= 30:
        return
    if first is None:
        target["elements"].append(element)
    else:
        target["elements"].insert(first, element)


def _append_note(zones: dict[str, Any], zone: str, note: str) -> None:
    target = zones.setdefault(zone, {"elements": [], "notes": ""})
    if note and note not in target["notes"]:
        target["notes"] = (target["notes"] + " " + note).strip()[:1000]


def _replace_negated_colors(brief: dict[str, Any], negated: Sequence[str]) -> None:
    if not negated:
        return
    palette = brief["palette"]

    def bad(value: Any) -> bool:
        return isinstance(value, str) and any(distance(value, n) < NEGATION_DELTA for n in negated)

    for zone in brief["zones"].values():
        for element in zone["elements"]:
            definition = ELEMENTS[element["element"]]
            params = dict(element["params"])
            for param in definition.params:
                if param.type == "color" and bad(params.get(param.key)):
                    params[param.key] = None if param.key == "uplight_hex" else _palette_color(palette, param.palette_role)
            element["params"] = params
    for flower in brief["flowers"]:
        if bad(flower.get("color_hex")):
            flower["color_hex"] = _palette_color(palette, "primary")
    if bad(brief["lighting"].get("uplight_hex")):
        brief["lighting"]["uplight_hex"] = None


# ---------------------------------------------------------------------------------------------
# rules merge
# ---------------------------------------------------------------------------------------------
def _empty_brief(locale: str) -> dict[str, Any]:
    return {
        "version": 1, "title": "", "locale": locale, "theme_key": None, "style_tags": [], "adat": None,
        "mood": "evening", "palette": [], "flowers": [], "materials": [], "lighting": default_lighting("evening"),
        "zones": {}, "catalog_matches": [], "notes": "", "source": "rules", "warnings": [],
    }


def build_rules_structured(parsed: ParsedText, *, base: Any | None, locale: str, brand_colors: Sequence[Any] = (),
                           reference: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """Merge *parsed* (and reference hints) onto *base*; returns ``(brief dict, warnings)``."""
    if base is not None:
        brief, warnings = theme_to_structured(base, locale=locale, brand_colors=brand_colors, source="rules")
        base_payload = theme_payload(base)
    else:
        brief, warnings, base_payload = _empty_brief(locale), [], {}
    base_palette = list(brief["palette"])
    base_mood = brief["mood"]
    ref_palette = list((reference or {}).get("palette") or [])
    cues = dict((reference or {}).get("cues") or {})

    # styles & adat --------------------------------------------------------------------------
    adat = next((a for a in parsed.adat if a in ADAT), None) or brief.get("adat")
    styles: list[str] = list(parsed.styles)
    for a in parsed.adat:
        if a in ADAT:
            styles.append(ADAT[a].style_tag)
    styles += [s for s in cues.get("style_tags") or [] if isinstance(s, str)]
    styles += list(brief["style_tags"])
    negated_styles = set(parsed.negated_styles) | {ADAT[a].style_tag for a in parsed.negated_adat if a in ADAT}
    brief["style_tags"] = [s for s in dict.fromkeys(styles) if s not in negated_styles][:12]
    if adat in parsed.negated_adat:
        adat = None
    brief["adat"] = adat

    # mood & lighting ------------------------------------------------------------------------
    cue_mood = cues.get("mood") if cues.get("mood") in ("day", "evening") else None
    mood = parsed.mood or cue_mood or base_mood
    if mood != base_mood:
        brief["lighting"] = default_lighting(mood)
        for zone in brief["zones"].values():  # the base theme's lighting belongs to its own mood
            zone["elements"] = [e for e in zone["elements"] if e["element"] != "lighting"]
    brief["mood"] = mood
    overrides = {k: v for k, v in parsed.lighting.items() if k in LIGHTING_KEYS}
    brief["lighting"] = {**brief["lighting"], **overrides}
    negative_lights = {k: v for k, v in overrides.items() if v is False}
    for zone_key, zone in brief["zones"].items():
        for element in zone["elements"]:
            if element["element"] == "lighting" and zone_key == "ceiling" and overrides:
                element["params"] = {**element["params"], **overrides}  # the main (ceiling) lighting follows the text
            elif element["element"] == "lighting" and negative_lights:
                element["params"] = {**element["params"], **negative_lights}
            if element["element"] == "centerpiece" and negative_lights.get("candles") is False \
                    and element["params"].get("style") == "candles":
                element["params"] = {**element["params"], "style": "low"}

    # palette ----------------------------------------------------------------------------------
    brief["palette"] = merge_palette(parsed.colors, base=base_palette, reference=ref_palette,
                                     negated=parsed.negated_colors, locale=locale)
    palette = brief["palette"]

    # zones: removals -------------------------------------------------------------------------
    zones: dict[str, Any] = brief["zones"]
    for zone in parsed.negated_zones:
        zones.pop(zone, None)
    for element, zone in parsed.negated_elements:
        for key, value in zones.items():
            if zone is None or key == zone:
                value["elements"] = [e for e in value["elements"] if e["element"] != element]
    negated_flowers = set(parsed.negated_flowers)
    for value in zones.values():
        value["elements"] = [
            e for e in value["elements"]
            if not (e["element"] == "flowers" and (parsed.no_flowers or e["params"].get("type") in negated_flowers))
        ]

    # flowers -----------------------------------------------------------------------------------
    globals_ = [c for c in parsed.colors if c.attached_to is None]
    text_flower_color = parsed.flower_color or next(
        (c.hex for c in globals_ if color_kind(c.hex) != "metallic"), None)
    base_flower_colors = {f.get("type"): f.get("color_hex") for f in brief["flowers"] if isinstance(f, Mapping)}
    base_flower_density = {f.get("type"): f.get("density") for f in brief["flowers"] if isinstance(f, Mapping)}
    text_flowers: list[dict[str, Any]] = []
    for use in parsed.flowers:
        color = (use.hex or NATURAL_FLOWER_COLORS.get(use.type) or text_flower_color
                 or base_flower_colors.get(use.type)
                 or _palette_color([p for p in palette if color_kind(p["hex"]) != "metallic"] or palette, "primary"))
        density = use.density or parsed.density or base_flower_density.get(use.type) or "medium"
        flower = {"type": use.type, "color_hex": color, "density": density}
        if not any(f["type"] == flower["type"] and f["color_hex"] == flower["color_hex"] for f in text_flowers):
            text_flowers.append(flower)
        targets = list(use.zones)
        if not targets:
            targets = [z for z in FLOWER_FOCUS_ZONES if z in zones and any(
                e["element"] == "flowers" for e in zones[z]["elements"])]
            if not targets:
                main = next((z for z in MAIN_STAGE_ZONES if z in zones), "pelaminan")
                targets = [main] + (["aisle"] if "aisle" in zones else [])
        for zone in targets:
            _upsert_flower(zones, zone, flower)
    cue_flowers = [] if (parsed.flowers or parsed.no_flowers) else [
        {"type": f, "color_hex": NATURAL_FLOWER_COLORS.get(f) or text_flower_color or _palette_color(palette, "primary"),
         "density": "medium"}
        for f in cues.get("flowers") or [] if isinstance(f, str)
    ]
    merged_flowers = list(text_flowers) + cue_flowers
    if not parsed.no_flowers:
        for flower in brief["flowers"]:
            if flower.get("type") in negated_flowers:
                continue
            if any(f["type"] == flower.get("type") for f in merged_flowers):
                continue
            flower = dict(flower)
            if parsed.flower_color and not any(f.hex for f in parsed.flowers) \
                    and flower.get("type") not in NATURAL_FLOWER_COLORS:
                flower["color_hex"] = parsed.flower_color  # "bunga putih": recolor the base flowers
            merged_flowers.append(flower)
    if parsed.density:
        explicit = {u.type for u in parsed.flowers if u.density}
        for flower in merged_flowers:
            if flower["type"] not in explicit:
                flower["density"] = parsed.density
        for value in zones.values():
            for element in value["elements"]:
                if element["element"] == "flowers" and element["params"].get("type") not in explicit:
                    element["params"] = {**element["params"], "density": parsed.density}
    if parsed.flower_color and not any(u.hex for u in parsed.flowers):
        for value in zones.values():
            for element in value["elements"]:
                if element["element"] == "flowers" and element["params"].get("type") not in NATURAL_FLOWER_COLORS:
                    element["params"] = {**element["params"], "color_hex": parsed.flower_color}
    brief["flowers"] = merged_flowers[:10]

    # elements from the text ----------------------------------------------------------------------
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for use in parsed.elements:
        zone = use.zone if use.zone else _default_zone(use.element, zones)
        key = (use.element, zone)
        grouped[key] = {**grouped.get(key, {}), **use.params}
    for (element, zone), params in grouped.items():
        _upsert_element(zones, zone, element, params, palette)
    for zone, light in parsed.lighting_zones.items():
        if zone in ELEMENTS["lighting"].zones:
            _upsert_element(zones, zone, "lighting", {k: v for k, v in light.items() if k in LIGHTING_KEYS}, palette)
    for zone in parsed.zones:  # a mentioned zone the base lacks gets its main element
        main = ZONE_MAIN_ELEMENT.get(zone)
        if zone not in zones and main:
            _upsert_element(zones, zone, main, {}, palette)
    for element in cues.get("elements") or []:
        if element in ELEMENTS and not any(e["element"] == element for v in zones.values() for e in v["elements"]):
            _upsert_element(zones, _default_zone(element, zones), element, {}, palette)
    for cue, zone in parsed.cues:
        definition = CUES.get(cue)
        if definition is None:
            continue
        target = zone if zone in definition.get("zones", (definition["zone"],)) else definition["zone"]
        if "element" in definition:
            element, params = definition["element"]
            _upsert_element(zones, target, element, params, palette,
                            match_param="type" if element == "flowers" else None)
        _append_note(zones, target, localized(definition["notes"], locale))
    zones = {k: v for k, v in zones.items() if v["elements"] or v["notes"]}
    brief["zones"] = zones
    _replace_negated_colors(brief, parsed.negated_colors)

    # materials ----------------------------------------------------------------------------------
    materials = list(parsed.materials) + [m for m in cues.get("materials") or [] if isinstance(m, str)]
    materials += list(brief["materials"])
    negated_materials = set(parsed.negated_materials)
    brief["materials"] = [m for m in dict.fromkeys(materials) if m not in negated_materials][:20]

    # title ---------------------------------------------------------------------------------------
    base_name = localized(base_payload.get("name"), locale) if base_payload else ""
    parts: list[str] = []
    primary_hex = next((p["hex"] for p in palette if p["role"] == "primary"), None)
    primary_use = next((c for c in parsed.colors if c.hex == primary_hex), None)  # only a color the text named
    if primary_use is not None:
        color_label = _color_name(primary_use, locale)
        if color_label.lower() not in base_name.lower():
            parts.append(color_label)
    adat_tags = {a.style_tag for a in ADAT.values()}
    for style in parsed.styles:
        if style in adat_tags or (style == "traditional" and brief.get("adat")):
            continue
        if style in STYLE_TAGS and len(parts) < 3:
            label = localized(STYLE_TAGS[style], locale)
            if label and label.lower() not in base_name.lower():
                parts.append(label)
    title = base_name or (localized(STYLE_TAGS.get(brief["style_tags"][0]), locale) if brief["style_tags"] else "")
    if parts:
        title = f"{title} — {' '.join(parts)}" if title else " ".join(parts)
    brief["title"] = title[:200]
    brief["source"] = "rules"
    brief["warnings"] = list(dict.fromkeys(warnings))
    return brief, warnings


__all__ = [
    "CUES",
    "FLOWER_FOCUS_ZONES",
    "brand_palette",
    "build_rules_structured",
    "localized",
    "merge_palette",
    "select_base_key",
    "theme_payload",
    "theme_to_structured",
]
