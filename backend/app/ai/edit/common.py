"""Shared decor vocabulary for photo previews (B5): briefs, zones, elements, palettes, colors, instructions.

Everything here is deterministic, dependency-light (numpy only) and used by the preview pipeline
(``app.services.previews``) as well as by every edit provider:

* :func:`normalize_brief` parses a design brief (ARCHITECTURE §4.8) **defensively** — unknown keys are
  dropped, invalid values replaced by defaults — and :func:`apply_overrides` layers scene data /
  request overrides (palette, elements, lighting preset) on top.
* :func:`zone_match_rank` / :func:`labels_for_key` map brief zone keys (``ZoneLabel`` values or area names
  such as ``tables``, ``photo_booth``, Indonesian ``meja``/``plafon``…) to photo zones.
* :data:`DEFAULT_ELEMENTS` lists the elements a selected zone receives when nothing more specific is known.
* :class:`DecorPalette` assigns palette colors to decor roles (fabric, flowers, metal, linen, …) per
  variation, so several variations differ in a controlled, deterministic way.
* :func:`find_colors` / :func:`parse_instruction` understand region-edit instructions in English and
  Indonesian ("make the carpet white", "tambahkan gapura bunga mawar merah di sini").
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import numpy as np

from app.core.enums import ElementType, FlowerType, ZoneLabel

__all__ = [
    "VARIATION_SEED_STRIDE",
    "DEFAULT_ELEMENTS",
    "DEFAULT_PALETTE",
    "ELEMENT_TYPES",
    "DecorPalette",
    "FlowerSpec",
    "RegionAction",
    "apply_overrides",
    "element_color",
    "element_colors",
    "element_density",
    "element_flower_types",
    "empty_brief",
    "find_colors",
    "find_flower_types",
    "hex_to_rgb01",
    "labels_for_key",
    "mix_rgb",
    "normalize_brief",
    "normalize_key",
    "parse_element",
    "parse_instruction",
    "zone_match_rank",
]

#: Seed of variation ``i`` = ``(seed + i · VARIATION_SEED_STRIDE) mod 2**31`` (shared by every edit provider).
VARIATION_SEED_STRIDE = 1_000_003
#: Retry ``k`` of a variation that failed the structure check uses ``seed + k · RETRY_SEED_STRIDE``.
RETRY_SEED_STRIDE = 7_919_003

ELEMENT_TYPES: frozenset[str] = frozenset(ElementType.values())
ZONE_LABELS: frozenset[str] = frozenset(ZoneLabel.values())
FLOWER_TYPES: frozenset[str] = frozenset(FlowerType.values())
PALETTE_ROLES = ("primary", "secondary", "accent", "neutral", "metallic")
DENSITIES = ("low", "medium", "high")
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")

#: Classic white & gold, used when a brief has no palette at all.
DEFAULT_PALETTE: tuple[dict[str, str], ...] = (
    {"hex": "#F6F1E7", "role": "primary", "name": "Ivory"},
    {"hex": "#D4AF37", "role": "metallic", "name": "Gold"},
    {"hex": "#E9C8C3", "role": "secondary", "name": "Blush"},
    {"hex": "#FFFFFF", "role": "neutral", "name": "White"},
    {"hex": "#7A9A6E", "role": "accent", "name": "Sage"},
)

#: Elements a selected zone receives when the brief names none for it.
DEFAULT_ELEMENTS: dict[str, tuple[str, ...]] = {
    "aisle": ("aisle_runner", "flowers"),
    "carpet": ("carpet",),
    "floor": ("carpet",),
    "stage": ("flowers",),
    "backdrop": ("backdrop", "flowers"),
    "pelaminan": ("flowers",),
    "table": ("table_linen", "centerpiece"),
    "chair": ("chair",),
    "ceiling": ("ceiling_drapery", "lighting"),
    "wall": ("wall_drape", "lighting"),
    "pillar": ("pillar_wrap",),
    "entrance": ("entrance_gate",),
    "window": ("flowers",),
    "door": ("flowers",),
    "other": ("flowers",),
    "region": ("flowers",),
}


# ---------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------
def _norm_hex(value: Any) -> str | None:
    if isinstance(value, Mapping):
        value = value.get("hex") or value.get("color_hex")
    if not isinstance(value, str):
        return None
    match = _HEX_RE.match(value.strip())
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return "#" + digits.upper()


def hex_to_rgb01(hex_color: str) -> np.ndarray:
    """``"#B3001B"`` → float32 sRGB ``[r, g, b]`` in 0..1 (invalid input → mid gray)."""
    norm = _norm_hex(hex_color)
    if norm is None:
        return np.array([0.5, 0.5, 0.5], dtype=np.float32)
    return np.array([int(norm[i : i + 2], 16) / 255.0 for i in (1, 3, 5)], dtype=np.float32)


def mix_rgb(a: Any, b: Any, t: float) -> np.ndarray:
    """Linear mix of two sRGB colors (0..1)."""
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    return (a * (1.0 - t) + b * t).astype(np.float32)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return text.lower()


def normalize_key(value: Any) -> str:
    """Zone key / display name → comparable token: lower-case ASCII, ``_``/``-`` → space, single spaces."""
    text = _fold(str(value or ""))
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"[^a-z0-9 ]+", "", text)
    return " ".join(text.split())


def _singular(token: str) -> str:
    if len(token) > 3 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


# ---------------------------------------------------------------------------------------------
# zone keys
# ---------------------------------------------------------------------------------------------
#: Area names (EN/ID) → zone labels whose zones a brief key also decorates.
_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "table": ("table",),
    "guest table": ("table",),
    "meja": ("table",),
    "meja tamu": ("table",),
    "chair": ("chair",),
    "kursi": ("chair",),
    "pelaminan": ("pelaminan", "backdrop", "stage"),
    "stage": ("stage", "backdrop"),
    "panggung": ("stage", "backdrop"),
    "backdrop": ("backdrop",),
    "dekor belakang": ("backdrop",),
    "aisle": ("aisle",),
    "lorong": ("aisle",),
    "jalan pengantin": ("aisle",),
    "entrance": ("entrance",),
    "gate": ("entrance",),
    "entrance gate": ("entrance",),
    "gapura": ("entrance",),
    "pintu masuk": ("entrance",),
    "ceiling": ("ceiling",),
    "plafon": ("ceiling",),
    "langit langit": ("ceiling",),
    "wall": ("wall",),
    "dinding": ("wall",),
    "floor": ("floor",),
    "lantai": ("floor",),
    "carpet": ("carpet",),
    "karpet": ("carpet",),
    "pillar": ("pillar",),
    "pilar": ("pillar",),
    "tiang": ("pillar",),
    "column": ("pillar",),
    "window": ("window",),
    "jendela": ("window",),
    "door": ("door",),
    "pintu": ("door",),
}


def _key_variants(key: Any) -> set[str]:
    norm = normalize_key(key)
    if not norm:
        return set()
    words = norm.split()
    singular = " ".join(_singular(w) for w in words)
    out = {norm, singular, norm.replace(" ", ""), singular.replace(" ", "")}
    return {v for v in out if v}


def labels_for_key(key: Any) -> tuple[str, ...]:
    """Zone labels decorated by a brief zone key (exact label first, then aliases)."""
    out: list[str] = []
    for variant in sorted(_key_variants(key)):
        if variant.replace(" ", "_") in ZONE_LABELS:
            out.append(variant.replace(" ", "_"))
        for label in _KEY_ALIASES.get(variant, ()):
            out.append(label)
    return tuple(dict.fromkeys(out))


def zone_match_rank(key: Any, label: str | None, display_name: str | None) -> int:
    """How well brief zone ``key`` names a zone: 3 display-name match, 2 exact label, 1 alias, 0 none."""
    variants = _key_variants(key)
    if not variants:
        return 0
    if display_name and variants & _key_variants(display_name):
        return 3
    label_norm = (label or "").strip().lower()
    if label_norm and label_norm in {v.replace(" ", "_") for v in variants}:
        return 2
    if label_norm and label_norm in labels_for_key(key):
        return 1
    return 0


# ---------------------------------------------------------------------------------------------
# brief parsing (§4.8, defensive)
# ---------------------------------------------------------------------------------------------
def _str(value: Any, limit: int = 500) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def _str_list(value: Any, limit: int = 30, item_limit: int = 80) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value[:limit]:
        text = _str(item, item_limit)
        if text:
            out.append(text)
    return out


def _clean_params(params: Any, depth: int = 0) -> dict[str, Any]:
    if not isinstance(params, Mapping) or depth > 3:
        return {}
    out: dict[str, Any] = {}
    for key, value in list(params.items())[:40]:
        if not isinstance(key, str) or not key:
            continue
        if isinstance(value, (bool, int, float)) or value is None:
            if isinstance(value, float) and not math.isfinite(value):
                continue
            out[key[:60]] = value
        elif isinstance(value, str):
            out[key[:60]] = value[:300]
        elif isinstance(value, Mapping):
            out[key[:60]] = _clean_params(value, depth + 1)
        elif isinstance(value, (list, tuple)):
            items: list[Any] = []
            for item in value[:30]:
                if isinstance(item, (bool, int, float, str)) or item is None:
                    items.append(item[:300] if isinstance(item, str) else item)
                elif isinstance(item, Mapping):
                    items.append(_clean_params(item, depth + 1))
            out[key[:60]] = items
    return out


def parse_element(value: Any) -> dict[str, Any] | None:
    """One element object ``{element, params, catalog_item_ids, notes}`` (``None`` when unusable).

    Accepts the canonical dict, a bare element-type string, or ``{"type": ...}``.
    """
    if isinstance(value, str):
        value = {"element": value}
    if not isinstance(value, Mapping):
        return None
    element = _str(value.get("element") or value.get("type"), 40).lower()
    if element not in ELEMENT_TYPES:
        return None
    ids = [i for i in _str_list(value.get("catalog_item_ids"), 20, 64) if re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", i)]
    return {
        "element": element,
        "params": _clean_params(value.get("params")),
        "catalog_item_ids": ids,
        "notes": _str(value.get("notes"), 1000),
    }


def _parse_elements(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping) and "elements" in value:
        value = value.get("elements")
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value[:30]:
        parsed = parse_element(item)
        if parsed is not None:
            out.append(parsed)
    return out


def _parse_palette(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, item in enumerate(value[:12]):
        hexv = _norm_hex(item)
        if hexv is None or hexv in seen:
            continue
        seen.add(hexv)
        role = ""
        name = ""
        if isinstance(item, Mapping):
            role = _str(item.get("role"), 20).lower()
            name = _str(item.get("name"), 60)
        if role not in PALETTE_ROLES:
            role = PALETTE_ROLES[min(i, len(PALETTE_ROLES) - 1)] if i < 3 else ""
        out.append({"hex": hexv, "role": role, "name": name})
    return out


def _parse_flowers(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for item in value[:12]:
        if isinstance(item, str):
            item = {"type": item}
        if not isinstance(item, Mapping):
            continue
        ftype = _str(item.get("type"), 40).lower().replace(" ", "_")
        if ftype not in FLOWER_TYPES:
            found = find_flower_types(ftype)
            ftype = found[0] if found else "rose"
        density = _str(item.get("density"), 10).lower()
        out.append({
            "type": ftype,
            "color_hex": _norm_hex(item.get("color_hex") or item.get("hex") or item.get("color")),
            "density": density if density in DENSITIES else "medium",
        })
    return out


def _parse_lighting(value: Any) -> dict[str, Any]:
    data = value if isinstance(value, Mapping) else {}
    temp = _str(data.get("temperature"), 10).lower()
    intensity = _str(data.get("intensity"), 10).lower()
    return {
        "temperature": temp if temp in ("warm", "cool", "neutral") else "warm",
        "uplight_hex": _norm_hex(data.get("uplight_hex")),
        "chandeliers": bool(data.get("chandeliers", False)),
        "fairy_lights": bool(data.get("fairy_lights", False)),
        "candles": bool(data.get("candles", False)),
        "intensity": intensity if intensity in ("low", "medium", "high") else "medium",
    }


def empty_brief() -> dict[str, Any]:
    """A brief with every key present and nothing chosen."""
    return {
        "version": 1,
        "title": "",
        "locale": "id",
        "theme_key": None,
        "style_tags": [],
        "adat": None,
        "mood": "evening",
        "palette": [],
        "flowers": [],
        "materials": [],
        "lighting": _parse_lighting({}),
        "zones": {},
        "catalog_matches": [],
        "notes": "",
    }


def normalize_brief(raw: Any) -> dict[str, Any]:
    """Parse a §4.8 design brief defensively (never raises; unknown/invalid parts are dropped)."""
    brief = empty_brief()
    if not isinstance(raw, Mapping):
        return brief
    brief["title"] = _str(raw.get("title"), 200)
    locale = _str(raw.get("locale"), 5).lower()
    brief["locale"] = locale if locale in ("id", "en") else "id"
    brief["theme_key"] = _str(raw.get("theme_key"), 80) or None
    brief["style_tags"] = _str_list(raw.get("style_tags"), 12, 40)
    brief["adat"] = _str(raw.get("adat"), 32) or None
    mood = _str(raw.get("mood"), 10).lower()
    brief["mood"] = mood if mood in ("day", "evening") else "evening"
    brief["palette"] = _parse_palette(raw.get("palette"))
    brief["flowers"] = _parse_flowers(raw.get("flowers"))
    brief["materials"] = _str_list(raw.get("materials"), 12, 60)
    brief["lighting"] = _parse_lighting(raw.get("lighting"))
    zones: dict[str, dict[str, Any]] = {}
    raw_zones = raw.get("zones")
    if isinstance(raw_zones, Mapping):
        for key, value in list(raw_zones.items())[:30]:
            if not isinstance(key, str) or not normalize_key(key):
                continue
            notes = _str(value.get("notes"), 1000) if isinstance(value, Mapping) else ""
            zones[key[:60]] = {"elements": _parse_elements(value), "notes": notes}
    brief["zones"] = zones
    matches: list[dict[str, Any]] = []
    raw_matches = raw.get("catalog_matches")
    if isinstance(raw_matches, (list, tuple)):
        for item in raw_matches[:40]:
            if not isinstance(item, Mapping):
                continue
            item_id = _str(item.get("item_id"), 64)
            if not item_id or not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", item_id):
                continue
            qty = item.get("quantity_hint")
            try:
                qty_i = max(1, min(24, int(qty))) if qty is not None and not isinstance(qty, bool) else 1
            except (TypeError, ValueError):
                qty_i = 1
            variant = _str(item.get("variant_id"), 64) or None
            matches.append({
                "item_id": item_id,
                "variant_id": variant,
                "reason": _str(item.get("reason"), 200),
                "zone": _str(item.get("zone"), 60) or None,
                "quantity_hint": qty_i,
            })
    brief["catalog_matches"] = matches
    brief["notes"] = _str(raw.get("notes"), 2000)
    return brief


def apply_overrides(
    brief: dict[str, Any],
    *,
    palette: Sequence[Any] | None = None,
    elements: Mapping[str, Any] | None = None,
    mood: str | None = None,
) -> dict[str, Any]:
    """Return a copy of ``brief`` with a palette (list of hex / palette entries), per-zone element lists
    (``{zone_key: [Element]}``, replacing that zone's elements) and/or a mood (``day``/``evening``)."""
    out = {**brief, "zones": {k: {**v, "elements": list(v.get("elements", []))} for k, v in brief.get("zones", {}).items()}}
    if palette:
        parsed = _parse_palette(list(palette))
        if parsed:
            out["palette"] = parsed
    if elements and isinstance(elements, Mapping):
        for key, value in list(elements.items())[:30]:
            if not isinstance(key, str) or not normalize_key(key):
                continue
            current = out["zones"].get(key[:60], {"elements": [], "notes": ""})
            out["zones"][key[:60]] = {**current, "elements": _parse_elements(value)}
    if mood in ("day", "evening"):
        out["mood"] = mood
    return out


# ---------------------------------------------------------------------------------------------
# element params
# ---------------------------------------------------------------------------------------------
def element_colors(element: Mapping[str, Any] | None) -> list[str]:
    """Hex colors named in an element's params (``color_hex``, ``color``, ``colors``, ``secondary_hex`` …)."""
    if not element:
        return []
    params = element.get("params") or {}
    out: list[str] = []
    for key in ("color_hex", "color", "hex", "primary_hex", "fabric_hex"):
        h = _norm_hex(params.get(key))
        if h:
            out.append(h)
    colors = params.get("colors")
    if isinstance(colors, (list, tuple)):
        for c in colors[:8]:
            h = _norm_hex(c)
            if h:
                out.append(h)
    for key in ("secondary_hex", "accent_hex", "trim_hex"):
        h = _norm_hex(params.get(key))
        if h:
            out.append(h)
    return list(dict.fromkeys(out))


def element_color(element: Mapping[str, Any] | None, default: str) -> str:
    colors = element_colors(element)
    return colors[0] if colors else default


def element_density(element: Mapping[str, Any] | None, default: str = "medium") -> str:
    params = (element or {}).get("params") or {}
    value = str(params.get("density") or "").strip().lower()
    return value if value in DENSITIES else default


def element_flower_types(element: Mapping[str, Any] | None) -> list[str]:
    params = (element or {}).get("params") or {}
    raw: list[Any] = []
    for key in ("flower_type", "flower_types", "flowers", "type"):
        value = params.get(key)
        if isinstance(value, str):
            raw.append(value)
        elif isinstance(value, (list, tuple)):
            raw.extend(v if isinstance(v, str) else (v.get("type") if isinstance(v, Mapping) else None) for v in value)
    out: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            continue
        token = value.strip().lower().replace(" ", "_")
        if token in FLOWER_TYPES:
            out.append(token)
        else:
            out.extend(find_flower_types(value))
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------------------------
# palettes
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FlowerSpec:
    """One flower ingredient of an arrangement: type, color and relative weight."""

    type: str
    hex: str
    weight: float = 1.0


def _lab(hex_color: str) -> np.ndarray:
    from app.imaging.color import hex_to_oklab

    return np.asarray(hex_to_oklab(hex_color), dtype=np.float64)


def _lightness(hex_color: str) -> float:
    return float(_lab(hex_color)[0])


def _chroma(hex_color: str) -> float:
    lab = _lab(hex_color)
    return float(math.hypot(lab[1], lab[2]))


def _is_metallic(hex_color: str) -> bool:
    lab = _lab(hex_color)
    hue = math.degrees(math.atan2(lab[2], lab[1])) % 360
    return 0.55 <= lab[0] <= 0.85 and 0.05 <= math.hypot(lab[1], lab[2]) <= 0.16 and 60 <= hue <= 110


@dataclass
class DecorPalette:
    """Palette colors assigned to decor roles for one variation."""

    fabric: str
    fabric2: str
    accent: str
    metal: str
    linen: str
    runner: str
    uplight: str
    flowers: list[FlowerSpec] = field(default_factory=list)
    greenery: str = "#4E7A45"
    all_hex: list[str] = field(default_factory=list)

    @classmethod
    def build(cls, brief: Mapping[str, Any], style_index: int = 0) -> DecorPalette:
        entries = list(brief.get("palette") or []) or [dict(e) for e in DEFAULT_PALETTE]
        by_role: dict[str, list[str]] = {r: [] for r in PALETTE_ROLES}
        unassigned: list[str] = []
        for entry in entries:
            hexv = _norm_hex(entry.get("hex") if isinstance(entry, Mapping) else entry)
            if hexv is None:
                continue
            role = entry.get("role") if isinstance(entry, Mapping) else ""
            if role in by_role:
                by_role[role].append(hexv)
            else:
                unassigned.append(hexv)
        for hexv in unassigned:
            if _is_metallic(hexv) and not by_role["metallic"]:
                by_role["metallic"].append(hexv)
            elif _lightness(hexv) > 0.9 and _chroma(hexv) < 0.04 and not by_role["neutral"]:
                by_role["neutral"].append(hexv)
            elif not by_role["primary"]:
                by_role["primary"].append(hexv)
            elif not by_role["secondary"]:
                by_role["secondary"].append(hexv)
            else:
                by_role["accent"].append(hexv)
        all_hex = [h for r in PALETTE_ROLES for h in by_role[r]]
        primary = (by_role["primary"] or by_role["secondary"] or by_role["accent"] or all_hex or ["#F6F1E7"])[0]
        secondary = (by_role["secondary"] or by_role["accent"] or [primary])[0]
        accent = (by_role["accent"] or by_role["secondary"] or [primary])[0]
        neutral = (by_role["neutral"] or ["#FBF8F2"])[0]
        metal = (by_role["metallic"] or ["#D4AF37"])[0]
        light_primary = _lightness(primary) > 0.88

        style = int(style_index) % 4
        # Variation styles: which color dresses the fabric vs the flowers, so variations differ visibly.
        if style == 0:
            fabric, fabric2, linen, runner = neutral, primary, neutral, neutral
        elif style == 1:
            fabric, fabric2, linen, runner = primary, neutral, neutral, (neutral if light_primary else primary)
        elif style == 2:
            fabric, fabric2, linen, runner = neutral, secondary, secondary if _lightness(secondary) > 0.7 else neutral, neutral
        else:
            fabric, fabric2, linen, runner = secondary if _lightness(secondary) > 0.55 else neutral, primary, neutral, primary
        if fabric == fabric2:
            fabric2 = accent if accent != fabric else metal

        lighting = brief.get("lighting") or {}
        uplight = _norm_hex(lighting.get("uplight_hex")) or (accent if _chroma(accent) > 0.06 else primary)
        if _chroma(uplight) < 0.04:
            uplight = "#FFB347" if lighting.get("temperature") != "cool" else "#8FB8FF"

        flowers: list[FlowerSpec] = []
        for spec in brief.get("flowers") or []:
            hexv = _norm_hex(spec.get("color_hex")) or primary
            ftype = spec.get("type") or "rose"
            if ftype in ("eucalyptus", "mixed_greenery"):
                continue
            weight = {"low": 0.7, "medium": 1.0, "high": 1.4}.get(spec.get("density"), 1.0)
            flowers.append(FlowerSpec(ftype, hexv, weight))
        if not flowers:
            base_types = ("rose", "peony", "rose", "hydrangea")
            order = [primary, secondary, accent, neutral]
            shift = style % len(order)
            order = order[shift:] + order[:shift]
            weights = (1.0, 0.6, 0.4, 0.45)
            for i, hexv in enumerate(order):
                if _is_metallic(hexv):
                    continue
                flowers.append(FlowerSpec(base_types[(i + style) % len(base_types)], hexv, weights[i]))
            if not any(_lightness(f.hex) > 0.9 for f in flowers):
                flowers.append(FlowerSpec("rose", "#F8F5EF", 0.35))
        greenery = "#4E7A45"
        for spec in brief.get("flowers") or []:
            if spec.get("type") in ("eucalyptus", "mixed_greenery") and spec.get("color_hex"):
                greenery = spec["color_hex"]
        return cls(fabric=fabric, fabric2=fabric2, accent=accent, metal=metal, linen=linen, runner=runner,
                   uplight=uplight, flowers=flowers, greenery=greenery, all_hex=all_hex or [primary])

    def flower_mix(self, override_hex: Sequence[str] = (), types: Sequence[str] = ()) -> list[FlowerSpec]:
        """Flower specs, optionally restricted to colors/types named by an element or instruction."""
        if override_hex:
            ts = list(types) or [f.type for f in self.flowers] or ["rose"]
            out = [FlowerSpec(ts[i % len(ts)], h, 1.0 if i == 0 else 0.6) for i, h in enumerate(override_hex)]
            if all(_lightness(h) < 0.9 for h in override_hex):
                out.append(FlowerSpec("baby_breath" if "baby_breath" in ts else ts[0], "#F8F5EF", 0.25))
            return out
        if types:
            return [FlowerSpec(types[i % len(types)], f.hex, f.weight) for i, f in enumerate(self.flowers)]
        return list(self.flowers)


# ---------------------------------------------------------------------------------------------
# color & flower words (EN / ID)
# ---------------------------------------------------------------------------------------------
#: Decor-friendly values for the most common color words (plain "red" is a rose red, "white" an off-white).
_PREFERRED_COLORS: dict[str, str] = {
    "red": "#B3001B", "merah": "#B3001B", "white": "#F4F1EA", "putih": "#F4F1EA", "ivory": "#F6F1E1",
    "gading": "#F6F1E1", "cream": "#F3E9D2", "krem": "#F3E9D2", "gold": "#D4AF37", "golden": "#D4AF37",
    "emas": "#D4AF37", "keemasan": "#D4AF37", "silver": "#C0C0C0", "perak": "#C0C0C0", "pink": "#F2A7B8",
    "merah muda": "#F2A7B8", "blush": "#EBC4C0", "maroon": "#7B1E2B", "marun": "#7B1E2B",
    "merah marun": "#7B1E2B", "burgundy": "#800020", "burgundi": "#800020", "green": "#3E7B4A",
    "hijau": "#3E7B4A", "sage": "#9CAF88", "blue": "#2F5DA8", "biru": "#2F5DA8", "navy": "#1F2F5C",
    "biru dongker": "#1F2F5C", "purple": "#6A2C8F", "ungu": "#6A2C8F", "lilac": "#C8A2C8", "lavender": "#C9B6E4",
    "yellow": "#F2C230", "kuning": "#F2C230", "orange": "#E8812F", "oranye": "#E8812F", "jingga": "#E8812F",
    "peach": "#F6C2A0", "persik": "#F6C2A0", "black": "#1B1B1B", "hitam": "#1B1B1B", "brown": "#7A5230",
    "cokelat": "#7A5230", "coklat": "#7A5230", "grey": "#9A9A9A", "gray": "#9A9A9A", "abu abu": "#9A9A9A",
    "abu": "#9A9A9A", "champagne": "#F1DDB7", "sampanye": "#F1DDB7", "rose gold": "#B76E79", "teal": "#1F7A7A",
    "toska": "#3FB5AC", "emerald": "#2E8B57", "dusty pink": "#D8A7A0", "terracotta": "#C8673F",
    "terakota": "#C8673F", "magenta": "#C2186F", "fuchsia": "#C2186F", "coral": "#F07F5E", "koral": "#F07F5E",
}


@lru_cache(maxsize=1)
def _color_lexicon() -> tuple[tuple[str, str], ...]:
    """(normalized phrase, hex) sorted longest phrase first."""
    from app.imaging.color import NAMED_COLORS

    words: dict[str, str] = {}
    for hexv, en, id_ in NAMED_COLORS:
        for name in (en, id_):
            key = normalize_key(name)
            if key and key not in words:
                words[key] = hexv
    for name, hexv in _PREFERRED_COLORS.items():
        words[normalize_key(name)] = hexv
    return tuple(sorted(words.items(), key=lambda kv: (-len(kv[0]), kv[0])))


def find_colors(text: Any) -> list[str]:
    """Hex colors mentioned in free text (``#RRGGBB`` codes and EN/ID color words), in order of appearance."""
    raw = str(text or "")
    found: list[tuple[int, str]] = []
    for match in re.finditer(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", raw):
        norm = _norm_hex(match.group(0))
        if norm:
            found.append((match.start(), norm))
    norm_text = " " + normalize_key(raw) + " "
    taken = [False] * len(norm_text)
    for phrase, hexv in _color_lexicon():
        start = 0
        needle = f" {phrase} "
        while True:
            idx = norm_text.find(needle, start)
            if idx < 0:
                break
            span = range(idx + 1, idx + 1 + len(phrase))
            if not any(taken[i] for i in span):
                for i in span:
                    taken[i] = True
                found.append((idx * 1000, hexv))  # after explicit hex codes of the same position
            start = idx + 1
    found.sort(key=lambda t: t[0])
    return list(dict.fromkeys(h for _, h in found))


_FLOWER_WORDS: dict[str, str] = {
    "rose": "rose", "roses": "rose", "mawar": "rose", "peony": "peony", "peonies": "peony", "peoni": "peony",
    "hydrangea": "hydrangea", "hydrangeas": "hydrangea", "hortensia": "hydrangea", "orchid": "orchid",
    "orchids": "orchid", "anggrek": "orchid", "jasmine": "jasmine", "melati": "jasmine",
    "baby breath": "baby_breath", "babys breath": "baby_breath", "baby's breath": "baby_breath",
    "carnation": "carnation", "carnations": "carnation", "anyelir": "carnation", "lily": "lily", "lilies": "lily",
    "lili": "lily", "tulip": "tulip", "tulips": "tulip", "chrysanthemum": "chrysanthemum", "krisan": "chrysanthemum",
    "frangipani": "frangipani", "kamboja": "frangipani", "sunflower": "sunflower", "sunflowers": "sunflower",
    "bunga matahari": "sunflower", "eucalyptus": "eucalyptus", "eukaliptus": "eucalyptus", "pampas": "pampas",
    "gerbera": "gerbera", "calla": "calla_lily", "calla lily": "calla_lily", "lisianthus": "lisianthus",
    "ranunculus": "ranunculus", "dried": "dried", "kering": "dried", "greenery": "mixed_greenery",
    "daun": "mixed_greenery", "dedaunan": "mixed_greenery",
}


def find_flower_types(text: Any) -> list[str]:
    """Flower types (``FlowerType`` values) named in free text (EN/ID)."""
    norm = " " + normalize_key(str(text or "").replace("'", "")) + " "
    out: list[tuple[int, str]] = []
    for word, ftype in sorted(_FLOWER_WORDS.items(), key=lambda kv: -len(kv[0])):
        idx = norm.find(" " + normalize_key(word.replace("'", "")) + " ")
        if idx >= 0:
            out.append((idx, ftype))
    out.sort()
    return list(dict.fromkeys(t for _, t in out))


# ---------------------------------------------------------------------------------------------
# region instructions (EN / ID)
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RegionAction:
    """What a region-edit instruction asks for (rule-based interpretation)."""

    kind: str  # recolor | arch | flowers | remove | drape | lights | stand
    colors: tuple[str, ...] = ()
    flower_types: tuple[str, ...] = ()
    dense: bool = False


_REMOVE = ("remove", "erase", "delete", "take away", "take out", "get rid of", "clear", "hapus", "hapuskan", "buang",
           "hilangkan", "singkirkan", "bersihkan", "hilang")
_ADD = ("add", "put", "place", "insert", "include", "more", "extra", "tambah", "tambahkan", "pasang", "pasangkan",
        "taruh", "letakkan", "beri", "berikan", "kasih", "lebih banyak", "perbanyak", "banyakin", "isi")
_RECOLOR = ("make", "change", "turn", "paint", "recolor", "recolour", "color", "colour", "jadikan", "ubah", "ganti",
            "warnai", "cat", "warna", "buat", "bikin", "jadi")
_ARCH = ("arch", "archway", "arches", "gate", "gapura", "lengkungan", "lengkung", "gerbang")
_DRAPE = ("drape", "drapes", "drapery", "curtain", "curtains", "fabric", "tirai", "kain", "gorden", "korden", "draperi",
          "selendang", "tulle", "chiffon", "sifon")
_LIGHTS = ("light", "lights", "lighting", "lamp", "lamps", "lampu", "fairy", "uplight", "uplights", "chandelier",
           "lampion", "lilin", "candle", "candles", "spotlight")
_STAND = ("flower stand", "flower stands", "stand", "stands", "standing bunga", "standing flower", "pedestal")
_FLOWERS = ("flower", "flowers", "floral", "florals", "bunga", "rangkaian", "bouquet", "buket")
_MORE = ("more", "lebih banyak", "perbanyak", "banyakin", "dense", "lebat", "penuh", "full")


def _has_any(norm: str, words: Iterable[str]) -> bool:
    padded = f" {norm} "
    return any(f" {normalize_key(w)} " in padded for w in words)


def parse_instruction(text: Any) -> RegionAction:
    """Interpret a region-edit instruction with keyword rules (EN + ID).

    Precedence: remove → add/more (arch, drape, lights, flower stand, flowers) → recolor (a recolor verb or
    a bare color) → flowers. Colors (``#hex`` or words) and flower types are extracted for every action.
    """
    norm = normalize_key(text)
    colors = tuple(find_colors(text))
    ftypes = tuple(t for t in find_flower_types(text) if t not in ("mixed_greenery",))
    dense = _has_any(norm, _MORE)
    if _has_any(norm, _REMOVE):
        return RegionAction("remove", colors, ftypes)
    noun_arch = _has_any(norm, _ARCH)
    noun_drape = _has_any(norm, _DRAPE)
    noun_lights = _has_any(norm, _LIGHTS)
    noun_stand = _has_any(norm, _STAND)
    noun_flowers = _has_any(norm, _FLOWERS) or bool(ftypes)
    adding = _has_any(norm, _ADD)
    recolor_verb = _has_any(norm, _RECOLOR)
    if adding or not (recolor_verb and colors):
        if noun_arch:
            return RegionAction("arch", colors, ftypes, dense)
        if noun_stand:
            return RegionAction("stand", colors, ftypes, dense)
        if noun_drape and not (recolor_verb and colors and not adding):
            return RegionAction("drape", colors, ftypes, dense)
        if noun_lights:
            return RegionAction("lights", colors, ftypes, dense)
        if noun_flowers or adding:
            return RegionAction("flowers", colors, ftypes, dense or adding)
    if colors:
        return RegionAction("recolor", colors, ftypes)
    return RegionAction("flowers", colors, ftypes, dense)
