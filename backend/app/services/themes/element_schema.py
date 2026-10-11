"""Element controls per element type and zone (DV-FR-23/26) – the source of ``GET /elements/schema``.

Every :class:`~app.core.enums.ElementType` has bilingual labels, the zones it applies to and typed params::

    {key, type: color|enum|number|bool|text, label: {en, id}, options: [{value, label}], default, min, max}

Color params accept ``null`` = "follow the palette color of ``palette_role``" (DV-FR-22: palette applied to
florals, drapery, linens and lighting). :func:`validate_params` checks a params dict strictly (raises
``ValueError``; used by the request/brief models) or leniently (drops/coerces with problem reports; used for
LLM output and stored data).

The mood presets (DV-FR-26) carry the default lighting of a day ceremony and an evening reception plus the
AR lighting values of ARCHITECTURE §4.17.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from app.core.enums import ENUM_LABELS, ElementType, FlowerType
from app.schemas.common import normalize_hex
from app.services.themes.vocab import DENSITY_LABELS, ZONE_BY_KEY, fold, to_slug

COLOR, ENUM, NUMBER, BOOL, TEXT = "color", "enum", "number", "bool", "text"
PARAM_TYPES: tuple[str, ...] = (COLOR, ENUM, NUMBER, BOOL, TEXT)


def _l(en: str, id_: str) -> dict[str, str]:
    return {"en": en, "id": id_}


@dataclass(frozen=True)
class ParamDef:
    key: str
    type: str
    label: dict[str, str]
    options: tuple[tuple[str, dict[str, str]], ...] = ()
    default: Any = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None
    max_length: int | None = None
    palette_role: str | None = None  # color params: palette role used when the value is null

    @property
    def option_values(self) -> tuple[str, ...]:
        return tuple(v for v, _ in self.options)

    def option_label(self, value: Any, locale: str = "en") -> str | None:
        for v, label in self.options:
            if v == value:
                return label.get(locale) or label.get("en")
        return None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "type": self.type,
            "label": dict(self.label),
            "options": [{"value": v, "label": dict(lbl)} for v, lbl in self.options],
            "default": self.default,
            "min": self.min,
            "max": self.max,
        }
        if self.step is not None:
            out["step"] = self.step
        if self.unit is not None:
            out["unit"] = self.unit
        if self.max_length is not None:
            out["max_length"] = self.max_length
        if self.palette_role is not None:
            out["palette_role"] = self.palette_role
        return out


@dataclass(frozen=True)
class ElementDef:
    element: str
    zones: tuple[str, ...]
    params: tuple[ParamDef, ...]
    default_zone: str
    category_hints: tuple[str, ...] = field(default=())  # ItemCategory values for catalog matching

    @property
    def label(self) -> dict[str, str]:
        return dict(ENUM_LABELS["ElementType"][self.element])

    def param(self, key: str) -> ParamDef | None:
        for p in self.params:
            if p.key == key:
                return p
        return None

    def defaults(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.params}


def _opts(*items: tuple[str, str, str]) -> tuple[tuple[str, dict[str, str]], ...]:
    return tuple((value, _l(en, id_)) for value, en, id_ in items)


_DENSITY_OPTS = tuple((k, dict(v)) for k, v in DENSITY_LABELS.items())
_FLOWER_OPTS = tuple((k, dict(v)) for k, v in ENUM_LABELS["FlowerType"].items())
_FABRIC_OPTS = _opts(("chiffon", "Chiffon", "Sifon"), ("satin", "Satin", "Satin"), ("voile", "Voile", "Voile"))


def _color(key: str = "color_hex", label: dict[str, str] | None = None, role: str = "primary") -> ParamDef:
    return ParamDef(key, COLOR, label or _l("Color", "Warna"), palette_role=role)


ELEMENTS: dict[str, ElementDef] = {
    e.element: e
    for e in (
        ElementDef(
            "flowers",
            ("pelaminan", "stage", "backdrop", "aisle", "entrance", "ceiling", "tables", "table", "pillar", "wall",
             "photo_booth"),
            (
                ParamDef("type", ENUM, _l("Flower type", "Jenis bunga"), _FLOWER_OPTS, default="rose"),
                _color(role="primary"),
                ParamDef("density", ENUM, _l("Density", "Kepadatan"), _DENSITY_OPTS, default="medium"),
            ),
            "pelaminan",
            ("florals", "flower_stand", "arch", "centerpiece"),
        ),
        ElementDef(
            "ceiling_drapery",
            ("ceiling",),
            (
                ParamDef("style", ENUM, _l("Drapery style", "Gaya draperi"), _opts(
                    ("swag", "Swag (draped loops)", "Swag (lengkung menjuntai)"),
                    ("canopy", "Canopy", "Kanopi"),
                    ("straight", "Straight panels", "Lurus"),
                    ("none", "None", "Tanpa draperi"),
                ), default="swag"),
                _color(role="neutral"),
                ParamDef("fabric", ENUM, _l("Fabric", "Kain"), _FABRIC_OPTS, default="chiffon"),
            ),
            "ceiling",
            ("ceiling_drape",),
        ),
        ElementDef(
            "lighting",
            ("ceiling", "pelaminan", "stage", "backdrop", "aisle", "entrance", "tables", "wall", "pillar",
             "photo_booth"),
            (
                ParamDef("temperature", ENUM, _l("Light color", "Warna cahaya"), _opts(
                    ("warm", "Warm", "Hangat"), ("neutral", "Neutral", "Netral"), ("cool", "Cool", "Dingin"),
                ), default="warm"),
                ParamDef("uplights", BOOL, _l("Uplights", "Uplight"), default=False),
                _color("uplight_hex", _l("Uplight color", "Warna uplight"), role="accent"),
                ParamDef("chandeliers", BOOL, _l("Chandeliers", "Lampu gantung (chandelier)"), default=False),
                ParamDef("fairy_lights", BOOL, _l("Fairy lights", "Lampu tumblr (fairy lights)"), default=False),
                ParamDef("candles", BOOL, _l("Candles", "Lilin"), default=False),
                ParamDef("intensity", ENUM, _l("Intensity", "Intensitas"), _opts(
                    ("soft", "Soft", "Lembut"), ("medium", "Medium", "Sedang"), ("dramatic", "Dramatic", "Dramatis"),
                ), default="medium"),
            ),
            "ceiling",
            ("lighting", "chandelier"),
        ),
        ElementDef(
            "backdrop",
            ("pelaminan", "stage", "backdrop", "photo_booth"),
            (
                ParamDef("style", ENUM, _l("Backdrop style", "Gaya backdrop"), _opts(
                    ("floral_wall", "Floral wall", "Dinding bunga"),
                    ("drape", "Fabric drape", "Draperi kain"),
                    ("panel", "Panels", "Panel"),
                    ("carved_gebyok", "Carved teak gebyok (Javanese)", "Gebyok ukir kayu jati (Jawa)"),
                    ("arch", "Arch", "Lengkung (arch)"),
                    ("greenery_wall", "Greenery wall", "Dinding dedaunan"),
                    ("neon_sign", "Neon sign", "Neon sign"),
                    ("minimal", "Minimal", "Minimalis"),
                    ("siger_panel", "Siger crown panel (Sundanese)", "Panel siger (Sunda)"),
                    ("songket_tiered", "Tiered songket pelaminan (Minangkabau)", "Pelaminan songket bertingkat (Minang)"),
                    ("ulos_drape", "Ulos drapes with gorga carving (Batak)", "Kain ulos & ukiran gorga (Batak)"),
                    ("bali_carved_prada", "Gilded Balinese carving (prada)", "Ukiran Bali berprada emas"),
                    ("betawi_ornament", "Betawi gigi balang ornament", "Ornamen gigi balang (Betawi)"),
                    ("lamming", "Lamming pelaminan (Bugis-Makassar)", "Lamming (Bugis-Makassar)"),
                    ("moon_gate", "Round moon gate", "Gerbang bulan (moon gate)"),
                ), default="floral_wall"),
                _color(role="primary"),
            ),
            "pelaminan",
            ("backdrop", "pelaminan", "stage"),
        ),
        ElementDef(
            "aisle_runner",
            ("aisle",),
            (
                _color(role="neutral"),
                ParamDef("material", ENUM, _l("Material", "Bahan"), _opts(
                    ("carpet", "Carpet", "Karpet"),
                    ("petals", "Flower petals", "Taburan kelopak bunga"),
                    ("fabric", "Fabric", "Kain"),
                    ("mirror", "Mirror", "Cermin"),
                ), default="carpet"),
                ParamDef("width_m", NUMBER, _l("Width", "Lebar"), default=1.2, min=0.6, max=3.0, step=0.1, unit="m"),
            ),
            "aisle",
            ("aisle_runner", "carpet"),
        ),
        ElementDef(
            "table_linen",
            ("tables", "table"),
            (
                _color(role="neutral"),
                _color("overlay_hex", _l("Overlay color", "Warna overlay"), role="secondary"),
                ParamDef("style", ENUM, _l("Linen style", "Gaya taplak"), _opts(
                    ("full_length", "Full-length cloth", "Taplak panjang"),
                    ("overlay", "Cloth with overlay", "Taplak dengan overlay"),
                    ("runner", "Table runner", "Table runner"),
                    ("fitted", "Fitted (stretch)", "Taplak ketat (stretch)"),
                    ("sequin", "Sequin", "Payet"),
                ), default="full_length"),
            ),
            "tables",
            ("table_linen",),
        ),
        ElementDef(
            "centerpiece",
            ("tables", "table"),
            (
                ParamDef("style", ENUM, _l("Centerpiece style", "Gaya hiasan meja"), _opts(
                    ("low", "Low arrangement", "Rangkaian rendah"),
                    ("tall", "Tall arrangement", "Rangkaian tinggi"),
                    ("candles", "Candles", "Lilin"),
                    ("greenery", "Greenery", "Dedaunan"),
                ), default="low"),
                _color(role="primary"),
            ),
            "tables",
            ("centerpiece",),
        ),
        ElementDef(
            "chair",
            ("chair", "tables", "pelaminan"),
            (
                ParamDef("style", ENUM, _l("Chair style", "Model kursi"), _opts(
                    ("tiffany", "Tiffany (chiavari)", "Tiffany (chiavari)"),
                    ("crossback", "Cross-back", "Cross-back"),
                    ("ghost", "Ghost (clear acrylic)", "Ghost (akrilik bening)"),
                    ("banquet", "Banquet", "Banquet (futura)"),
                    ("rattan", "Rattan", "Rotan"),
                    ("sofa", "Bridal sofa / throne", "Sofa / kursi pengantin"),
                ), default="tiffany"),
                _color(role="metallic"),
                ParamDef("cover", BOOL, _l("Chair cover", "Sarung kursi"), default=False),
                _color("sash_hex", _l("Sash color", "Warna pita"), role="accent"),
            ),
            "chair",
            ("chair", "chair_cover"),
        ),
        ElementDef(
            "entrance_gate",
            ("entrance", "aisle"),
            (
                ParamDef("style", ENUM, _l("Gate style", "Gaya gerbang"), _opts(
                    ("floral_arch", "Floral arch", "Gapura bunga"),
                    ("janur", "Janur (young coconut leaf)", "Janur"),
                    ("rustic_wood", "Rustic wood", "Kayu rustik"),
                    ("balloon", "Balloons", "Balon"),
                    ("minimal", "Minimal frame", "Rangka minimalis"),
                    ("bamboo", "Bamboo", "Bambu"),
                    ("candi_bentar", "Candi bentar split gate (Balinese)", "Candi bentar (Bali)"),
                    ("gonjong", "Gonjong roof gate (Minangkabau)", "Gerbang atap gonjong (Minang)"),
                    ("rumah_bolon", "Rumah bolon roof gate (Batak)", "Gerbang atap rumah bolon (Batak)"),
                    ("walasuji", "Walasuji bamboo lattice gate (Bugis)", "Walasuji (Bugis)"),
                    ("gigi_balang", "Gigi balang gate (Betawi)", "Gerbang gigi balang (Betawi)"),
                ), default="floral_arch"),
                _color(role="primary"),
            ),
            "entrance",
            ("gate", "arch"),
        ),
        ElementDef(
            "signage",
            ("entrance", "photo_booth", "tables", "stage", "pelaminan"),
            (
                ParamDef("text", TEXT, _l("Text", "Tulisan"), default="", max_length=80),
                ParamDef("style", ENUM, _l("Sign style", "Gaya papan"), _opts(
                    ("acrylic", "Acrylic", "Akrilik"),
                    ("wooden", "Wooden", "Kayu"),
                    ("neon", "Neon", "Neon"),
                    ("floral_frame", "Floral frame", "Bingkai bunga"),
                    ("mirror", "Mirror", "Cermin"),
                    ("chalkboard", "Chalkboard", "Papan kapur"),
                ), default="acrylic"),
                _color(role="metallic"),
            ),
            "entrance",
            ("signage",),
        ),
        ElementDef(
            "pillar_wrap",
            ("pillar", "entrance", "aisle"),
            (
                ParamDef("style", ENUM, _l("Wrap style", "Gaya balutan"), _opts(
                    ("fabric", "Fabric wrap", "Balutan kain"),
                    ("floral", "Floral garland", "Rangkaian bunga"),
                    ("greenery", "Greenery", "Dedaunan"),
                    ("fairy_lights", "Fairy lights", "Lampu tumblr"),
                ), default="fabric"),
                _color(role="neutral"),
            ),
            "pillar",
            ("props", "florals"),
        ),
        ElementDef(
            "carpet",
            ("pelaminan", "stage", "floor", "carpet", "entrance", "photo_booth"),
            (
                _color(role="secondary"),
                ParamDef("style", ENUM, _l("Carpet style", "Gaya karpet"), _opts(
                    ("plain", "Plain", "Polos"),
                    ("patterned", "Patterned", "Bermotif"),
                    ("traditional", "Traditional motif", "Motif tradisional"),
                    ("grass", "Artificial grass", "Rumput sintetis"),
                ), default="plain"),
            ),
            "pelaminan",
            ("carpet",),
        ),
        ElementDef(
            "photo_booth",
            ("photo_booth",),
            (
                ParamDef("style", ENUM, _l("Booth style", "Gaya photo booth"), _opts(
                    ("floral_wall", "Floral wall", "Dinding bunga"),
                    ("greenery_wall", "Greenery wall", "Dinding dedaunan"),
                    ("neon", "Neon sign", "Neon sign"),
                    ("frame", "Frame", "Bingkai"),
                    ("balloon", "Balloons", "Balon"),
                    ("traditional", "Traditional facade", "Fasad tradisional"),
                    ("step_and_repeat", "Logo wall (step-and-repeat)", "Dinding logo (step-and-repeat)"),
                    ("swing", "Swing", "Ayunan"),
                ), default="floral_wall"),
                _color(role="primary"),
                ParamDef("width_m", NUMBER, _l("Width", "Lebar"), default=2.4, min=1.5, max=6.0, step=0.1, unit="m"),
            ),
            "photo_booth",
            ("backdrop", "props"),
        ),
        ElementDef(
            "wall_drape",
            ("wall", "backdrop", "pelaminan", "stage", "window"),
            (
                ParamDef("style", ENUM, _l("Drape style", "Gaya draperi"), _opts(
                    ("pleated", "Pleated", "Lipit"),
                    ("straight", "Straight", "Lurus"),
                    ("swag", "Swag", "Swag (menjuntai)"),
                ), default="pleated"),
                _color(role="neutral"),
                ParamDef("fabric", ENUM, _l("Fabric", "Kain"), _FABRIC_OPTS + _opts(("velvet", "Velvet", "Beludru")),
                         default="satin"),
            ),
            "wall",
            ("ceiling_drape", "backdrop"),
        ),
    )
}
assert set(ELEMENTS) == set(ElementType.values()), "every ElementType needs controls"
for _def in ELEMENTS.values():
    assert all(z in ZONE_BY_KEY for z in _def.zones) and _def.default_zone in _def.zones, _def.element

#: Main element of a zone (a color mentioned for the zone applies to it).
ZONE_MAIN_ELEMENT: dict[str, str] = {
    "pelaminan": "backdrop",
    "stage": "backdrop",
    "backdrop": "backdrop",
    "aisle": "aisle_runner",
    "entrance": "entrance_gate",
    "ceiling": "ceiling_drapery",
    "tables": "table_linen",
    "table": "table_linen",
    "chair": "chair",
    "wall": "wall_drape",
    "window": "wall_drape",
    "pillar": "pillar_wrap",
    "photo_booth": "photo_booth",
    "floor": "carpet",
    "carpet": "carpet",
}

# ---------------------------------------------------------------------------------------------
# moods (DV-FR-26)
# ---------------------------------------------------------------------------------------------
LIGHTING_KEYS: tuple[str, ...] = (
    "temperature", "uplights", "uplight_hex", "chandeliers", "fairy_lights", "candles", "intensity",
)

MOOD_PRESETS: dict[str, dict[str, Any]] = {
    "day": {
        "label": _l("Day ceremony", "Akad / acara siang"),
        "description": _l(
            "Bright, natural daylight for akad nikah, holy matrimony or a garden ceremony: soft neutral light, "
            "no added uplights or candles.",
            "Cahaya alami yang terang untuk akad nikah, pemberkatan, atau acara taman: cahaya netral yang lembut, "
            "tanpa uplight atau lilin tambahan.",
        ),
        "lighting": {
            "temperature": "neutral", "uplights": False, "uplight_hex": None, "chandeliers": False,
            "fairy_lights": False, "candles": False, "intensity": "soft",
        },
        "ar": {"ambient": 0.9, "sun": 1.0, "color": "#FFFFFF"},
    },
    "evening": {
        "label": _l("Evening reception", "Resepsi malam"),
        "description": _l(
            "Warm evening reception: chandeliers, amber uplights, fairy lights and candlelight.",
            "Resepsi malam yang hangat: lampu gantung, uplight amber, lampu tumblr, dan cahaya lilin.",
        ),
        "lighting": {
            "temperature": "warm", "uplights": True, "uplight_hex": "#FFB347", "chandeliers": True,
            "fairy_lights": True, "candles": True, "intensity": "medium",
        },
        "ar": {"ambient": 0.35, "sun": 0.2, "color": "#FFD8A8", "uplight_hex": "#FFB347"},
    },
}


def default_lighting(mood: str | None) -> dict[str, Any]:
    """Lighting defaults of a mood (``evening`` when unknown); a fresh dict."""
    return dict(MOOD_PRESETS.get(mood or "evening", MOOD_PRESETS["evening"])["lighting"])


# ---------------------------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------------------------
_TRUE = {"true", "yes", "ya", "y", "1", "on", "iya", "pakai", "ada"}
_FALSE = {"false", "no", "tidak", "n", "0", "off", "tanpa", "none", "nggak", "gak"}


class ParamProblem(NamedTuple):
    """A change made by lenient validation; ``code`` ∈ unknown_param | invalid_value | clamped | truncated."""

    code: str
    key: str
    value: Any


def _match_option(param: ParamDef, value: Any, *, lenient: bool) -> str | None:
    if not isinstance(value, str):
        return None
    slug = to_slug(value, max_length=40)
    if slug in param.option_values:
        return slug
    if not lenient:
        return None
    folded = fold(value).strip()
    for option, label in param.options:
        if folded in (fold(label.get("en", "")), fold(label.get("id", ""))):
            return option
    if param.key == "type" and param.option_values == tuple(FlowerType.values()):
        from app.services.themes.rules_parser import flower_from_text

        return flower_from_text(value)
    for option in param.option_values:  # "carved gebyok panel" → carved_gebyok
        words = option.split("_")
        if all(w in slug.split("_") for w in words):
            return option
    return None


def _check_value(param: ParamDef, value: Any, *, lenient: bool) -> tuple[Any, str | None]:
    """``(clean_value, problem_code | None)``; an ``invalid_value`` problem means the value is unusable."""
    if param.type == COLOR:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None, None
        try:
            return normalize_hex(value), None
        except ValueError:
            return None, "invalid_value"
    if param.type == ENUM:
        if value is None:
            return None, None
        option = _match_option(param, value, lenient=lenient)
        return (option, None) if option is not None else (None, "invalid_value")
    if param.type == BOOL:
        if isinstance(value, bool):
            return value, None
        if lenient:
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value), None
            if isinstance(value, str) and fold(value).strip() in _TRUE | _FALSE:
                return fold(value).strip() in _TRUE, None
        return None, "invalid_value"
    if param.type == NUMBER:
        number: float | None = None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
        elif lenient and isinstance(value, str):
            try:
                number = float(value.replace(",", ".").strip())
            except ValueError:
                number = None
        if number is None or not math.isfinite(number):
            return None, "invalid_value"
        lo = param.min if param.min is not None else -math.inf
        hi = param.max if param.max is not None else math.inf
        if number < lo or number > hi:
            if not lenient:
                return None, "invalid_value"
            return round(min(max(number, lo), hi), 3), "clamped"
        return round(number, 3), None
    # TEXT
    if value is None:
        return "", None
    if not isinstance(value, str):
        if not lenient:
            return None, "invalid_value"
        value = str(value)
    text = " ".join(value.split())
    limit = param.max_length or 200
    if len(text) > limit:
        if not lenient:
            return None, "invalid_value"
        return text[:limit], "truncated"
    return text, None


def validate_params(element: str, params: Any, *, strict: bool = True) -> tuple[dict[str, Any], list[ParamProblem]]:
    """Validate *params* of *element* against :data:`ELEMENTS`.

    Returns ``(clean_params, problems)``. Strict mode raises ``ValueError`` on the first problem (unknown
    key, wrong type, value outside the options/range, text too long). Lenient mode drops unknown keys and
    unusable values, clamps numbers and truncates text, reporting each change in ``problems``.
    Missing keys are allowed (the element default / palette applies).
    """
    definition = ELEMENTS.get(str(element))
    if definition is None:
        raise ValueError(f"unknown element type {element!r}")
    if params is None:
        return {}, []
    if not isinstance(params, Mapping):
        if strict:
            raise ValueError("params must be an object")
        return {}, [ParamProblem("invalid_value", "params", str(params)[:60])]
    clean: dict[str, Any] = {}
    problems: list[ParamProblem] = []
    for raw_key, value in params.items():
        key = str(raw_key)
        param = definition.param(key) or definition.param(to_slug(key, max_length=40))
        if param is None:
            if strict:
                raise ValueError(f"unknown param {key!r} for element {element!r}")
            problems.append(ParamProblem("unknown_param", key, value))
            continue
        checked, problem = _check_value(param, value, lenient=not strict)
        if problem == "invalid_value":
            if strict:
                raise ValueError(f"invalid value for {element}.{param.key}: {value!r}")
            problems.append(ParamProblem("invalid_value", param.key, value))
            continue
        if problem is not None:
            problems.append(ParamProblem(problem, param.key, value))
        clean[param.key] = checked
    return clean, problems


def element_schema_payload() -> dict[str, Any]:
    """Body of ``GET /elements/schema`` (labels for every value; see :mod:`app.schemas.themes`)."""
    from app.services.themes.vocab import (
        ADAT,
        MATERIALS,
        ROLE_LABELS,
        STYLE_TAGS,
        ZONES,
        labeled,
    )

    return {
        "version": 1,
        "elements": [
            {
                "element": d.element,
                "label": d.label,
                "zones": list(d.zones),
                "default_zone": d.default_zone,
                "params": [p.to_dict() for p in d.params],
            }
            for d in ELEMENTS.values()
        ],
        "zones": [
            {
                "key": z.key,
                "kind": z.kind,
                "label": dict(z.label),
                "zone_labels": list(z.zone_labels),
                "shot_types": list(z.shot_types),
                "primary": z.primary,
                "elements": [d.element for d in ELEMENTS.values() if z.key in d.zones],
            }
            for z in ZONES
        ],
        "moods": [
            {
                "key": key,
                "label": dict(m["label"]),
                "description": dict(m["description"]),
                "lighting": dict(m["lighting"]),
                "ar": dict(m["ar"]),
            }
            for key, m in MOOD_PRESETS.items()
        ],
        "palette_roles": labeled(ROLE_LABELS),
        "densities": labeled(DENSITY_LABELS),
        "flower_types": labeled(ENUM_LABELS["FlowerType"]),
        "adat": [{"value": a.key, "label": dict(a.label), "style_tag": a.style_tag, "preset_key": a.preset_key}
                 for a in ADAT.values()],
        "style_tags": labeled(STYLE_TAGS),
        "materials": labeled(MATERIALS),
        "palette": {"min": 2, "max": 7},
    }


def option_label(element: str, key: str, value: Any, locale: str = "en") -> str | None:
    """Localized label of an enum param value (``None`` for unknown)."""
    definition = ELEMENTS.get(element)
    param = definition.param(key) if definition else None
    return param.option_label(value, locale) if param else None


__all__ = [
    "BOOL",
    "COLOR",
    "ELEMENTS",
    "ENUM",
    "LIGHTING_KEYS",
    "MOOD_PRESETS",
    "NUMBER",
    "PARAM_TYPES",
    "TEXT",
    "ZONE_MAIN_ELEMENT",
    "ElementDef",
    "ParamDef",
    "ParamProblem",
    "default_lighting",
    "element_schema_payload",
    "option_label",
    "validate_params",
]
