"""Theme studio schemas (package B3): themes, element schema, design briefs, reference images.

:class:`DesignBriefStructured` is the contract of ``DesignBrief.structured`` (ARCHITECTURE §4.8) consumed by
B5 (previews), B6 (scenes/versions/templates), B8 (BOM density, proposal) and F2 (studio UI)::

    {"version": 1, "title": "Red Romance — Jawa Modern", "locale": "id", "theme_key": "red_romance",
     "style_tags": ["modern", "javanese"], "adat": "jawa", "mood": "evening",
     "palette": [{"hex": "#B3001B", "role": "primary", "name": "Merah mawar"}, ...],          # 2–7 colors
     "flowers": [{"type": "rose", "color_hex": "#B3001B", "density": "high"}],
     "materials": ["velvet", "gold metal"],
     "lighting": {"temperature": "warm", "uplights": true, "uplight_hex": "#FFB347", "chandeliers": true,
                  "fairy_lights": false, "candles": true, "intensity": "medium"},
     "zones": {"pelaminan": {"elements": [{"element": "backdrop", "params": {"style": "carved_gebyok",
               "color_hex": "#8B5A2B"}, "catalog_item_ids": [], "notes": ""}], "notes": ""}},
     "catalog_matches": [{"item_id": "…", "variant_id": null, "reason": "red rose arch", "zone": "aisle",
                          "quantity_hint": 1}],
     "notes": "", "source": "gemini", "warnings": []}

Rules: roles ``primary|secondary|accent|neutral|metallic``; density ``low|medium|high``; mood ``day|evening``;
hex colors are normalized to ``#RRGGBB``; zone keys are ``ZoneLabel`` values or the areas ``tables`` /
``photo_booth`` (aliases such as ``chairs`` are normalized); element params are validated against
``GET /elements/schema`` (``null`` colors follow the palette color of the param's ``palette_role``).
``lighting.uplights`` is an extension of §4.8 (mirrors the lighting element control; it defaults to
``uplight_hex != null``).

Strict validation (``DesignBriefStructured.model_validate``) is used for request bodies. To read stored or
foreign data **without ever raising**, use :meth:`DesignBriefStructured.from_stored`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.enums import ElementType, FlowerType, ShotType, ZoneLabel
from app.schemas.common import APIModel, HexColor, I18nText, InputModel, LocaleStr
from app.services.themes.element_schema import validate_params
from app.services.themes.vocab import KEY_PATTERN, SLUG_PATTERN, color_display_name, normalize_zone_key, to_slug

PaletteRole = Literal["primary", "secondary", "accent", "neutral", "metallic"]
Density = Literal["low", "medium", "high"]
Mood = Literal["day", "evening"]
LightTemperature = Literal["warm", "neutral", "cool"]
LightIntensity = Literal["soft", "medium", "dramatic"]
BriefSource = Literal["gemini", "rules", "preset", "manual"]
ReviewStatus = Literal["approved", "needs_review"]

MAX_PALETTE = 7
MIN_PALETTE = 2
MAX_ZONE_ELEMENTS = 30


def _zone_key(value: Any) -> str:
    key = normalize_zone_key(value)
    if key is None:
        raise ValueError(f"unknown zone {value!r}; use a ZoneLabel value, 'tables' or 'photo_booth'")
    return key


def _slug_value(value: Any) -> Any:
    if isinstance(value, str):
        slug = to_slug(value)
        if not slug:
            raise ValueError("tag must contain letters or digits")
        return slug
    return value


def _key_value(value: Any) -> Any:
    return to_slug(value, max_length=80) if isinstance(value, str) else value


def _clean_line(value: Any) -> Any:
    return " ".join(value.split()) if isinstance(value, str) else value


def _clean_text(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


ZoneKey = Annotated[
    str,
    BeforeValidator(_zone_key),
    Field(description="ZoneLabel value or area name ('tables', 'photo_booth')", examples=["pelaminan"]),
]
Slug = Annotated[str, BeforeValidator(_slug_value), StringConstraints(pattern=SLUG_PATTERN)]
ThemeKey = Annotated[str, BeforeValidator(_key_value), StringConstraints(pattern=KEY_PATTERN)]
Ref = Annotated[str, BeforeValidator(_clean_text), StringConstraints(min_length=1, max_length=64)]
Material = Annotated[str, BeforeValidator(_clean_line), StringConstraints(min_length=1, max_length=60)]
ShortLine = Annotated[str, BeforeValidator(_clean_line), StringConstraints(max_length=200)]
ColorName = Annotated[str, BeforeValidator(_clean_line), StringConstraints(max_length=60)]
Notes = Annotated[str, BeforeValidator(_clean_text), StringConstraints(max_length=1000)]
LongNotes = Annotated[str, BeforeValidator(_clean_text), StringConstraints(max_length=2000)]


def _dedupe(values: list[Any]) -> list[Any]:
    out: list[Any] = []
    for value in values:
        if value not in out:
            out.append(value)
    return out


# ---------------------------------------------------------------------------------------------
# DesignBrief.structured (§4.8)
# ---------------------------------------------------------------------------------------------
class PaletteColor(BaseModel):
    """One palette color (DV-FR-22). ``name`` is filled from the color when empty."""

    model_config = ConfigDict(extra="forbid")

    hex: HexColor
    role: PaletteRole
    name: ColorName = ""


class FlowerSpec(BaseModel):
    """A flower used in the design (``color_hex`` ``null`` = palette primary)."""

    model_config = ConfigDict(extra="forbid")

    type: FlowerType
    color_hex: HexColor | None = None
    density: Density = "medium"


class BriefLighting(BaseModel):
    """Global lighting of the design (same keys as the ``lighting`` element control)."""

    model_config = ConfigDict(extra="forbid")

    temperature: LightTemperature = "warm"
    uplights: bool = False
    uplight_hex: HexColor | None = None
    chandeliers: bool = False
    fairy_lights: bool = False
    candles: bool = False
    intensity: LightIntensity = "medium"

    @model_validator(mode="after")
    def _uplights_follow_color(self) -> BriefLighting:
        if "uplights" not in self.model_fields_set and self.uplight_hex is not None:
            self.uplights = True
        return self


class BriefElement(BaseModel):
    """``{element, params, catalog_item_ids, notes}``; params are validated per element type."""

    model_config = ConfigDict(extra="forbid")

    element: ElementType
    params: dict[str, Any] = Field(
        default_factory=dict, description="Element controls; keys/types per GET /elements/schema"
    )
    catalog_item_ids: list[Ref] = Field(default_factory=list, max_length=20)
    notes: Notes = ""

    @model_validator(mode="after")
    def _validate_params(self) -> BriefElement:
        clean, _ = validate_params(self.element, self.params, strict=True)
        self.params = clean
        self.catalog_item_ids = _dedupe(self.catalog_item_ids)
        return self


class BriefZone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    elements: list[BriefElement] = Field(default_factory=list, max_length=MAX_ZONE_ELEMENTS)
    notes: Notes = ""


class CatalogMatch(BaseModel):
    """A catalog item proposed for the design (quantities and prices are computed by B8, never here)."""

    model_config = ConfigDict(extra="forbid")

    item_id: Ref
    variant_id: Ref | None = None
    reason: ShortLine = ""
    zone: ZoneKey | None = None
    quantity_hint: int | None = Field(default=None, ge=1, le=100_000)


class DesignBriefStructured(BaseModel):
    """``DesignBrief.structured`` (ARCHITECTURE §4.8). See the module docstring for the full contract."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    title: ShortLine = ""
    locale: LocaleStr = "id"
    theme_key: ThemeKey | None = None
    style_tags: list[Slug] = Field(default_factory=list, max_length=12)
    adat: Slug | None = None
    mood: Mood = "evening"
    palette: list[PaletteColor] = Field(min_length=MIN_PALETTE, max_length=MAX_PALETTE)
    flowers: list[FlowerSpec] = Field(default_factory=list, max_length=10)
    materials: list[Material] = Field(default_factory=list, max_length=20)
    lighting: BriefLighting = Field(default_factory=BriefLighting)
    zones: dict[ZoneKey, BriefZone] = Field(default_factory=dict)
    catalog_matches: list[CatalogMatch] = Field(default_factory=list, max_length=50)
    notes: LongNotes = ""
    source: BriefSource = "manual"
    warnings: list[Annotated[str, StringConstraints(max_length=300)]] = Field(default_factory=list, max_length=50)

    @model_validator(mode="before")
    @classmethod
    def _merge_zone_aliases(cls, data: Any) -> Any:
        """``{"chair": …, "chairs": …}`` → one ``chair`` zone (elements concatenated, notes joined)."""
        if not isinstance(data, dict) or not isinstance(data.get("zones"), dict):
            return data
        merged: dict[Any, Any] = {}
        for raw_key, zone in data["zones"].items():
            key = normalize_zone_key(raw_key) or raw_key  # unknown keys fail in field validation
            if key in merged and isinstance(merged[key], dict) and isinstance(zone, dict):
                first, second = merged[key], zone
                notes = " ".join(n for n in (first.get("notes") or "", second.get("notes") or "") if n)
                merged[key] = {
                    **first,
                    "elements": list(first.get("elements") or []) + list(second.get("elements") or []),
                    "notes": notes,
                }
            else:
                merged[key] = zone
        return {**data, "zones": merged}

    @field_validator("style_tags", "materials")
    @classmethod
    def _unique(cls, values: list[str]) -> list[str]:
        return _dedupe(values)

    @model_validator(mode="after")
    def _fill_names(self) -> DesignBriefStructured:
        for color in self.palette:
            if not color.name:
                color.name = color_display_name(color.hex, self.locale)
        return self

    # --- helpers for consumers -------------------------------------------------------------------
    @classmethod
    def from_stored(cls, data: Any, *, locale: str | None = None) -> DesignBriefStructured:
        """Lenient parse of stored/foreign data: invalid parts are coerced or dropped (with ``warnings``),
        missing parts get defaults (palette filled to 2 colors). Never raises."""
        from app.services.themes.coerce import coerce_structured

        structured, _ = coerce_structured(data if isinstance(data, dict) else {}, locale=locale)
        return structured

    def palette_hexes(self) -> list[str]:
        """Palette hex codes in order."""
        return [c.hex for c in self.palette]

    def color_for_role(self, role: str) -> str | None:
        """First palette hex with *role* (falls back to the primary, then the first color)."""
        for c in self.palette:
            if c.role == role:
                return c.hex
        for c in self.palette:
            if c.role == "primary":
                return c.hex
        return self.palette[0].hex if self.palette else None

    def density(self) -> Density:
        """Overall flower density (highest of the flowers; ``medium`` without flowers) – B8 stems rule."""
        order = {"low": 0, "medium": 1, "high": 2}
        if not self.flowers:
            return "medium"
        return max((f.density for f in self.flowers), key=lambda d: order[d])


# ---------------------------------------------------------------------------------------------
# themes
# ---------------------------------------------------------------------------------------------
class ThemeNameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    en: Annotated[str, BeforeValidator(_clean_line), StringConstraints(max_length=120)] = ""
    id: Annotated[str, BeforeValidator(_clean_line), StringConstraints(max_length=120)] = ""


class ThemeDescriptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    en: Annotated[str, BeforeValidator(_clean_text), StringConstraints(max_length=2000)] = ""
    id: Annotated[str, BeforeValidator(_clean_text), StringConstraints(max_length=2000)] = ""


class ThemePaletteColorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hex: HexColor
    role: PaletteRole
    name: ColorName = ""
    name_i18n: ThemeNameIn | None = None


class ThemeElementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    element: ElementType
    params: dict[str, Any] = Field(default_factory=dict)
    catalog_item_ids: list[Ref] = Field(default_factory=list, max_length=20)
    notes: Notes = ""
    notes_i18n: ThemeDescriptionIn | None = None

    @model_validator(mode="after")
    def _validate_params(self) -> ThemeElementIn:
        clean, _ = validate_params(self.element, self.params, strict=True)
        self.params = clean
        self.catalog_item_ids = _dedupe(self.catalog_item_ids)
        return self


class _ThemeFields(InputModel):
    key: ThemeKey | None = None
    name: ThemeNameIn | None = None
    description: ThemeDescriptionIn | None = None
    palette: list[ThemePaletteColorIn] | None = Field(default=None, min_length=MIN_PALETTE, max_length=MAX_PALETTE)
    elements: dict[ZoneKey, list[ThemeElementIn]] | None = None
    mood: Mood | None = None
    materials: list[Material] | None = Field(default=None, max_length=20)
    flowers: list[FlowerSpec] | None = Field(default=None, max_length=10)
    style_tags: list[Slug] | None = Field(default=None, max_length=12)
    adat: Slug | None = None
    reference_image_ids: list[Ref] | None = Field(
        default=None, max_length=8, description="Reference images (POST /references) attached to the theme"
    )

    @field_validator("elements")
    @classmethod
    def _zone_size(cls, value: dict[str, list[ThemeElementIn]] | None) -> dict[str, list[ThemeElementIn]] | None:
        if value is not None:
            for zone, items in value.items():
                if len(items) > MAX_ZONE_ELEMENTS:
                    raise ValueError(f"zone {zone!r} has more than {MAX_ZONE_ELEMENTS} elements")
        return value


class ThemeCreate(_ThemeFields):
    """``POST /themes``: an organization theme, optionally cloned from a preset/org theme (``source_theme_id``);
    given fields override the source. Without a source, ``name`` and ``palette`` are required."""

    source_theme_id: Ref | None = None

    @model_validator(mode="after")
    def _required_without_source(self) -> ThemeCreate:
        if self.source_theme_id is None:
            if self.name is None or not (self.name.en or self.name.id):
                raise ValueError("name is required (en and/or id) unless source_theme_id is given")
            if self.palette is None:
                raise ValueError("palette is required unless source_theme_id is given")
        if self.name is not None and self.source_theme_id is not None and not (self.name.en or self.name.id):
            raise ValueError("name must not be empty")
        return self


class ThemeUpdate(_ThemeFields):
    """``PATCH /themes/{id}``: only provided fields change (``adat: null`` clears the adat)."""

    @model_validator(mode="after")
    def _non_empty_name(self) -> ThemeUpdate:
        if self.name is not None and not (self.name.en or self.name.id):
            raise ValueError("name must not be empty")
        return self


class ThemePaletteColorOut(BaseModel):
    hex: str
    role: PaletteRole
    name: str = Field(description="Name in the request locale")
    name_i18n: I18nText | None = None


class ThemeElementOut(BaseModel):
    element: ElementType
    params: dict[str, Any] = Field(default_factory=dict)
    catalog_item_ids: list[str] = Field(default_factory=list)
    notes: str = Field(default="", description="Notes in the request locale")
    notes_i18n: I18nText | None = None


class ThemeOut(BaseModel):
    id: str
    org_id: str | None = None
    key: str
    name: I18nText
    description: I18nText
    palette: list[ThemePaletteColorOut]
    elements: dict[str, list[ThemeElementOut]]
    mood: Mood
    materials: list[str]
    flowers: list[FlowerSpec]
    style_tags: list[str]
    adat: str | None = None
    cover_url: str | None = None
    reference_image_urls: list[str] = Field(default_factory=list)
    review_status: ReviewStatus
    is_preset: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------------------------
# GET /elements/schema
# ---------------------------------------------------------------------------------------------
class ParamOptionOut(BaseModel):
    value: str
    label: I18nText


class ElementParamOut(BaseModel):
    key: str
    type: Literal["color", "enum", "number", "bool", "text"]
    label: I18nText
    options: list[ParamOptionOut] = Field(default_factory=list)
    default: Any = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None
    max_length: int | None = None
    palette_role: PaletteRole | None = Field(
        default=None, description="Color params: palette role used when the value is null"
    )


class ElementDefOut(BaseModel):
    element: ElementType
    label: I18nText
    zones: list[str]
    default_zone: str
    params: list[ElementParamOut]


class ZoneDefOut(BaseModel):
    key: str
    kind: Literal["zone", "area"]
    label: I18nText
    zone_labels: list[ZoneLabel] = Field(description="Photo zone labels this zone maps to")
    shot_types: list[ShotType] = Field(description="Shot types that usually show this zone")
    primary: bool
    elements: list[ElementType] = Field(description="Element types applicable to this zone")


class MoodOut(BaseModel):
    key: Mood
    label: I18nText
    description: I18nText
    lighting: BriefLighting
    ar: dict[str, Any] = Field(description="AR lighting preset (ARCHITECTURE §4.17)")


class VocabEntryOut(BaseModel):
    value: str
    label: I18nText


class AdatOut(VocabEntryOut):
    style_tag: str
    preset_key: str


class PaletteLimitsOut(BaseModel):
    min: int
    max: int


class ElementSchemaOut(BaseModel):
    version: int
    elements: list[ElementDefOut]
    zones: list[ZoneDefOut]
    moods: list[MoodOut]
    palette_roles: list[VocabEntryOut]
    densities: list[VocabEntryOut]
    flower_types: list[VocabEntryOut]
    adat: list[AdatOut]
    style_tags: list[VocabEntryOut]
    materials: list[VocabEntryOut]
    palette: PaletteLimitsOut


# ---------------------------------------------------------------------------------------------
# briefs
# ---------------------------------------------------------------------------------------------
BriefText = Annotated[str, BeforeValidator(_clean_text), StringConstraints(min_length=1, max_length=2000)]


class BriefParseIn(InputModel):
    """``POST /briefs/parse`` (DV-FR-21). ``locale`` is auto-detected (id/en) when omitted.
    With ``scene_id`` the scene's brief (and theme) is replaced and its revision bumped; ``base_revision``
    (optional) guards against concurrent edits (409 ``scene.revision_conflict``)."""

    text: BriefText
    locale: LocaleStr | None = None
    theme_id: Ref | None = None
    event_id: Ref | None = None
    scene_id: Ref | None = None
    reference_image_id: Ref | None = None
    base_revision: int | None = Field(default=None, ge=0)


class BriefFromThemeIn(InputModel):
    """``POST /briefs/from-theme``: a brief built from a preset or organization theme."""

    theme_id: Ref
    event_id: Ref | None = None
    scene_id: Ref | None = None
    locale: LocaleStr | None = None
    base_revision: int | None = Field(default=None, ge=0)


class BriefUpdateIn(InputModel):
    """``PATCH /briefs/{id}``: the full structured brief (validated). With ``propagate_palette`` a palette
    color whose hex changed is also replaced in flowers, element colors and the uplight color that used the
    old hex (DV-FR-22)."""

    structured: DesignBriefStructured
    source_text: Annotated[str, BeforeValidator(_clean_text), StringConstraints(max_length=2000)] | None = None
    propagate_palette: bool = True
    base_revision: int | None = Field(default=None, ge=0)


class DesignBriefOut(BaseModel):
    id: str
    org_id: str
    event_id: str | None = None
    scene_id: str | None = None
    theme_id: str | None = None
    source_text: str
    locale: str
    structured: DesignBriefStructured
    source: BriefSource
    model: str | None = None
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime
    scene_revision: int | None = Field(
        default=None, description="New revision of the scene linked by this request (parse/from-theme/patch)"
    )


# ---------------------------------------------------------------------------------------------
# reference images (DV-FR-27)
# ---------------------------------------------------------------------------------------------
class ReferencePaletteColorOut(BaseModel):
    hex: str
    fraction: float
    role: PaletteRole
    name: str
    name_i18n: I18nText


class ReferenceStatsOut(BaseModel):
    brightness: float = Field(description="Mean OKLab lightness 0..1")
    saturation: float = Field(description="Mean OKLab chroma")
    greenery_ratio: float
    wood_ratio: float
    gold_ratio: float
    warmth: float = Field(description="Share of warm hues among colored pixels")


class ReferenceCuesOut(BaseModel):
    """Palette & element cues only (never a copy of the design itself)."""

    mood: Mood | None = None
    tone: Literal["pastel", "bold", "muted", "dark", "balanced"] | None = None
    flowers: list[FlowerType] = Field(default_factory=list)
    materials: list[str] = Field(default_factory=list)
    style_tags: list[str] = Field(default_factory=list)
    elements: list[ElementType] = Field(default_factory=list)
    stats: ReferenceStatsOut
    source: Literal["rules", "gemini"] = "rules"
    model: str | None = None


class ReferencePrivacyOut(BaseModel):
    faces: int = 0
    persons: int = 0
    masked: bool = True
    method: str | None = None


class ReferenceImageOut(APIModel):
    id: str
    image_url: str
    thumb_url: str | None = None
    width: int | None = None
    height: int | None = None
    palette: list[ReferencePaletteColorOut]
    cues: ReferenceCuesOut
    privacy: ReferencePrivacyOut
    source: str | None = None
    created_at: datetime


__all__ = [
    "MAX_PALETTE",
    "MIN_PALETTE",
    "AdatOut",
    "BriefElement",
    "BriefFromThemeIn",
    "BriefLighting",
    "BriefParseIn",
    "BriefSource",
    "BriefUpdateIn",
    "BriefZone",
    "CatalogMatch",
    "Density",
    "DesignBriefOut",
    "DesignBriefStructured",
    "ElementDefOut",
    "ElementParamOut",
    "ElementSchemaOut",
    "FlowerSpec",
    "LightIntensity",
    "LightTemperature",
    "Mood",
    "MoodOut",
    "PaletteColor",
    "PaletteLimitsOut",
    "PaletteRole",
    "ParamOptionOut",
    "ReferenceCuesOut",
    "ReferenceImageOut",
    "ReferencePaletteColorOut",
    "ReferencePrivacyOut",
    "ReferenceStatsOut",
    "ReviewStatus",
    "ThemeCreate",
    "ThemeDescriptionIn",
    "ThemeElementIn",
    "ThemeElementOut",
    "ThemeNameIn",
    "ThemeOut",
    "ThemePaletteColorIn",
    "ThemePaletteColorOut",
    "ThemeUpdate",
    "VocabEntryOut",
    "ZoneDefOut",
    "ZoneKey",
]
