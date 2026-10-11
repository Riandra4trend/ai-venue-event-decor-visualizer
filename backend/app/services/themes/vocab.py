"""Theme-studio vocabulary (B3): zones, palette roles, densities, moods, lighting values, adat, style tags,
materials and the decor color table – every user-facing label in English and Indonesian.

Pure data + tiny helpers (no database, no settings), safe to import from schemas and other packages.

Zone keys of briefs and themes (ARCHITECTURE §4.8) are :class:`~app.core.enums.ZoneLabel` values or the
area names ``tables`` (the guest-table area) and ``photo_booth``. Plural/alias spellings (``chairs``,
``walls``, ``guest_tables`` …) are normalized by :func:`normalize_zone_key`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from app.core.enums import ZoneLabel


def _l(en: str, id_: str) -> dict[str, str]:
    return {"en": en, "id": id_}


def fold(text: Any) -> str:
    """Lower-case ASCII folding (accents removed, curly quotes straightened)."""
    if text is None:
        return ""
    value = str(text).replace("’", "'").replace("‘", "'").replace("`", "'")
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return value.lower()


_SLUG_RE = re.compile(r"[^a-z0-9]+")
SLUG_PATTERN = r"^[a-z0-9][a-z0-9_]{0,31}$"
KEY_PATTERN = r"^[a-z0-9][a-z0-9_]{0,79}$"


def to_slug(value: Any, *, max_length: int = 32) -> str:
    """``"Boho Chic"`` → ``"boho_chic"`` (folded, ``_`` separated, may be empty)."""
    slug = _SLUG_RE.sub("_", fold(value)).strip("_")
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("_")
    return slug


# ---------------------------------------------------------------------------------------------
# palette roles, densities, moods, lighting
# ---------------------------------------------------------------------------------------------
PALETTE_ROLES: tuple[str, ...] = ("primary", "secondary", "accent", "neutral", "metallic")
ROLE_LABELS: dict[str, dict[str, str]] = {
    "primary": _l("Primary", "Utama"),
    "secondary": _l("Secondary", "Pendukung"),
    "accent": _l("Accent", "Aksen"),
    "neutral": _l("Neutral", "Netral"),
    "metallic": _l("Metallic", "Metalik"),
}
DENSITIES: tuple[str, ...] = ("low", "medium", "high")
DENSITY_LABELS: dict[str, dict[str, str]] = {
    "low": _l("Low (airy)", "Sedikit (lapang)"),
    "medium": _l("Medium", "Sedang"),
    "high": _l("High (abundant)", "Banyak (lebat)"),
}
MOODS: tuple[str, ...] = ("day", "evening")
LIGHT_TEMPERATURES: tuple[str, ...] = ("warm", "neutral", "cool")
LIGHT_INTENSITIES: tuple[str, ...] = ("soft", "medium", "dramatic")
BRIEF_SOURCES: tuple[str, ...] = ("gemini", "rules", "preset", "manual")
REVIEW_STATUSES: tuple[str, ...] = ("approved", "needs_review")

# ---------------------------------------------------------------------------------------------
# zones
# ---------------------------------------------------------------------------------------------
AREA_ZONES: tuple[str, ...] = ("tables", "photo_booth")


@dataclass(frozen=True)
class ZoneDef:
    key: str
    kind: str  # "zone" (a ZoneLabel) | "area"
    label: dict[str, str]
    zone_labels: tuple[str, ...]  # photo zone labels this key maps to (for previews)
    shot_types: tuple[str, ...]  # photos that usually show it
    primary: bool  # main decor zones shown first in the studio


ZONES: tuple[ZoneDef, ...] = (
    ZoneDef("pelaminan", "zone", _l("Pelaminan (bridal stage)", "Pelaminan"), ("pelaminan", "stage", "backdrop"),
            ("pelaminan", "stage", "backdrop"), True),
    ZoneDef("stage", "zone", _l("Stage", "Panggung"), ("stage", "backdrop"), ("stage", "pelaminan", "backdrop"), True),
    ZoneDef("backdrop", "zone", _l("Backdrop", "Backdrop"), ("backdrop",),
            ("backdrop", "pelaminan", "stage", "photo_booth"), True),
    ZoneDef("aisle", "zone", _l("Aisle", "Aisle (jalur pengantin)"), ("aisle", "carpet", "floor"), ("aisle",), True),
    ZoneDef("entrance", "zone", _l("Entrance & gate", "Pintu masuk & gerbang"), ("entrance", "door"),
            ("entrance", "registration"), True),
    ZoneDef("ceiling", "zone", _l("Ceiling", "Plafon"), ("ceiling",), ("ceiling", "general", "room"), True),
    ZoneDef("tables", "area", _l("Guest tables", "Meja tamu"), ("table",), ("guest_tables", "seating"), True),
    ZoneDef("chair", "zone", _l("Chairs", "Kursi"), ("chair",), ("guest_tables", "seating"), True),
    ZoneDef("wall", "zone", _l("Walls", "Dinding"), ("wall", "window"), ("general", "room"), True),
    ZoneDef("pillar", "zone", _l("Pillars", "Pilar"), ("pillar",), ("general", "aisle", "entrance"), True),
    ZoneDef("photo_booth", "area", _l("Photo booth", "Photo booth"), ("backdrop", "other"), ("photo_booth",), True),
    ZoneDef("floor", "zone", _l("Floor", "Lantai"), ("floor", "carpet"), ("general", "room"), False),
    ZoneDef("carpet", "zone", _l("Carpet", "Karpet"), ("carpet",), ("aisle", "general"), False),
    ZoneDef("table", "zone", _l("Table", "Meja"), ("table",), ("guest_tables",), False),
    ZoneDef("window", "zone", _l("Windows", "Jendela"), ("window",), ("window_display", "general"), False),
    ZoneDef("door", "zone", _l("Doors", "Pintu"), ("door",), ("entrance",), False),
    ZoneDef("other", "zone", _l("Other", "Lainnya"), ("other",), ("general",), False),
)
ZONE_BY_KEY: dict[str, ZoneDef] = {z.key: z for z in ZONES}
ZONE_KEYS: tuple[str, ...] = tuple(z.key for z in ZONES)
assert set(ZoneLabel.values()) | set(AREA_ZONES) == set(ZONE_KEYS)

ZONE_ALIASES: dict[str, str] = {
    "chairs": "chair",
    "seating": "chair",
    "seats": "chair",
    "walls": "wall",
    "pillars": "pillar",
    "columns": "pillar",
    "column": "pillar",
    "guest_tables": "tables",
    "guest_table": "tables",
    "dining_tables": "tables",
    "photobooth": "photo_booth",
    "photo_spot": "photo_booth",
    "booth": "photo_booth",
    "windows": "window",
    "doors": "door",
    "ceilings": "ceiling",
    "stages": "stage",
    "aisles": "aisle",
    "walkway": "aisle",
    "entrances": "entrance",
    "gate": "entrance",
    "gates": "entrance",
    "backdrops": "backdrop",
    "floors": "floor",
    "carpets": "carpet",
    "bridal_stage": "pelaminan",
}


def normalize_zone_key(value: Any) -> str | None:
    """Canonical zone key for *value* (``"Chairs"`` → ``"chair"``) or ``None`` when unknown."""
    if not isinstance(value, str):
        return None
    key = to_slug(value, max_length=40)
    if key in ZONE_BY_KEY:
        return key
    return ZONE_ALIASES.get(key)


#: Zone where an element goes when the text does not say (first match present in a brief wins).
MAIN_STAGE_ZONES: tuple[str, ...] = ("pelaminan", "stage", "backdrop")

# ---------------------------------------------------------------------------------------------
# adat & style tags & materials
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class AdatDef:
    key: str
    label: dict[str, str]
    style_tag: str
    preset_key: str


ADAT: dict[str, AdatDef] = {
    a.key: a
    for a in (
        AdatDef("jawa", _l("Javanese", "Jawa"), "javanese", "adat_jawa"),
        AdatDef("sunda", _l("Sundanese", "Sunda"), "sundanese", "adat_sunda"),
        AdatDef("minang", _l("Minangkabau", "Minangkabau"), "minangkabau", "adat_minang"),
        AdatDef("batak", _l("Batak", "Batak"), "batak", "adat_batak"),
        AdatDef("bali", _l("Balinese", "Bali"), "balinese", "adat_bali"),
        AdatDef("betawi", _l("Betawi", "Betawi"), "betawi", "adat_betawi"),
        AdatDef("bugis", _l("Bugis-Makassar", "Bugis-Makassar"), "bugis", "adat_bugis"),
        AdatDef("tionghoa", _l("Chinese-Indonesian (Tionghoa)", "Tionghoa"), "chinese", "sangjit_red_gold"),
    )
}
ADAT_BY_STYLE_TAG: dict[str, str] = {a.style_tag: a.key for a in ADAT.values()}

STYLE_TAGS: dict[str, dict[str, str]] = {
    "modern": _l("Modern", "Modern"),
    "minimalist": _l("Minimalist", "Minimalis"),
    "rustic": _l("Rustic", "Rustik"),
    "boho": _l("Boho", "Boho"),
    "classic": _l("Classic", "Klasik"),
    "elegant": _l("Elegant", "Elegan"),
    "luxury": _l("Luxury", "Mewah"),
    "glam": _l("Glam", "Glamor"),
    "garden": _l("Garden", "Taman"),
    "traditional": _l("Traditional", "Tradisional"),
    "romantic": _l("Romantic", "Romantis"),
    "vintage": _l("Vintage", "Vintage"),
    "tropical": _l("Tropical", "Tropis"),
    "industrial": _l("Industrial", "Industrial"),
    "pastel": _l("Pastel", "Pastel"),
    "bold": _l("Bold", "Berani"),
    "monochrome": _l("Monochrome", "Monokrom"),
    "natural": _l("Natural", "Alami"),
    "greenery": _l("Greenery", "Dedaunan"),
    "festive": _l("Festive", "Meriah"),
    "corporate": _l("Corporate", "Korporat"),
    "clean": _l("Clean", "Bersih"),
    "islamic": _l("Islamic", "Islami"),
    "javanese": _l("Javanese", "Jawa"),
    "sundanese": _l("Sundanese", "Sunda"),
    "minangkabau": _l("Minangkabau", "Minangkabau"),
    "batak": _l("Batak", "Batak"),
    "balinese": _l("Balinese", "Bali"),
    "betawi": _l("Betawi", "Betawi"),
    "bugis": _l("Bugis-Makassar", "Bugis-Makassar"),
    "chinese": _l("Chinese-Indonesian", "Tionghoa"),
}

#: Material vocabulary. Briefs store the English key (language-neutral); the UI localizes known keys.
MATERIALS: dict[str, dict[str, str]] = {
    "velvet": _l("Velvet", "Beludru"),
    "satin": _l("Satin", "Satin"),
    "chiffon": _l("Chiffon", "Sifon"),
    "voile": _l("Voile", "Voile"),
    "silk": _l("Silk", "Sutra"),
    "lace": _l("Lace", "Renda"),
    "linen": _l("Linen", "Linen"),
    "burlap": _l("Burlap", "Kain goni"),
    "jute": _l("Jute", "Tali rami"),
    "wood": _l("Wood", "Kayu"),
    "teak": _l("Teak", "Kayu jati"),
    "carved teak (gebyok)": _l("Carved teak (gebyok)", "Gebyok ukir kayu jati"),
    "rattan": _l("Rattan", "Rotan"),
    "bamboo": _l("Bamboo", "Bambu"),
    "macrame": _l("Macramé", "Makrame"),
    "wicker": _l("Wicker", "Anyaman"),
    "woven pandan": _l("Woven pandan", "Anyaman pandan"),
    "acrylic": _l("Acrylic", "Akrilik"),
    "glass": _l("Glass", "Kaca"),
    "crystal": _l("Crystal", "Kristal"),
    "mirror": _l("Mirror", "Cermin"),
    "gold metal": _l("Gold metal", "Logam emas"),
    "silver metal": _l("Silver metal", "Logam perak"),
    "brass": _l("Brass", "Kuningan"),
    "copper": _l("Copper", "Tembaga"),
    "marble": _l("Marble", "Marmer"),
    "terracotta": _l("Terracotta", "Terakota"),
    "pearls": _l("Pearls", "Mutiara"),
    "sequins": _l("Sequins", "Payet"),
    "paper lanterns": _l("Paper lanterns", "Lampion kertas"),
    "janur (young coconut leaf)": _l("Janur (young coconut leaf)", "Janur (daun kelapa muda)"),
    "batik": _l("Batik", "Batik"),
    "songket": _l("Songket", "Songket"),
    "ulos": _l("Ulos", "Ulos"),
    "kain poleng": _l("Kain poleng (black-and-white checked cloth)", "Kain poleng"),
    "prada gold fabric": _l("Prada gold-leaf fabric", "Kain prada"),
    "gold-thread embroidery": _l("Gold-thread embroidery", "Sulaman benang emas"),
    "tenun": _l("Tenun (hand-woven cloth)", "Kain tenun"),
    "lacquered trays": _l("Lacquered trays", "Nampan lak"),
    "paras stone": _l("Paras stone", "Batu paras"),
    "led": _l("LED", "LED"),
    "metal truss": _l("Metal truss", "Rangka truss"),
    "stretch fabric": _l("Stretch fabric", "Kain stretch"),
    "neon": _l("Neon", "Neon"),
    "dried botanicals": _l("Dried botanicals", "Bunga & daun kering"),
    "fresh flowers": _l("Fresh flowers", "Bunga segar"),
    "candles": _l("Candles", "Lilin"),
}

# ---------------------------------------------------------------------------------------------
# decor colors (EN + ID)
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ColorDef:
    key: str
    hex: str
    en: str
    id: str
    kind: str  # chromatic | neutral | metallic

    def name(self, locale: str | None) -> str:
        return self.id if (locale or "id") == "id" else self.en


COLORS: dict[str, ColorDef] = {
    c.key: c
    for c in (
        ColorDef("red", "#B3001B", "Red", "Merah", "chromatic"),
        ColorDef("dark_red", "#8B0000", "Dark red", "Merah tua", "chromatic"),
        ColorDef("maroon", "#800000", "Maroon", "Merah marun", "chromatic"),
        ColorDef("burgundy", "#800020", "Burgundy", "Burgundi", "chromatic"),
        ColorDef("pink", "#F4A6B8", "Pink", "Merah muda", "chromatic"),
        ColorDef("dusty_pink", "#DCAE96", "Dusty pink", "Dusty pink", "chromatic"),
        ColorDef("blush", "#F4C2C2", "Blush pink", "Merah muda lembut", "chromatic"),
        ColorDef("fuchsia", "#C2185B", "Fuchsia", "Fuchsia", "chromatic"),
        ColorDef("salmon", "#FA8072", "Salmon", "Salem", "chromatic"),
        ColorDef("coral", "#FF7F50", "Coral", "Koral", "chromatic"),
        ColorDef("peach", "#FFDAB9", "Peach", "Peach", "chromatic"),
        ColorDef("orange", "#EF6C00", "Orange", "Oranye", "chromatic"),
        ColorDef("terracotta", "#E2725B", "Terracotta", "Terakota", "chromatic"),
        ColorDef("yellow", "#F2C94C", "Yellow", "Kuning", "chromatic"),
        ColorDef("mustard", "#E1AD01", "Mustard", "Kuning mustard", "chromatic"),
        ColorDef("gold", "#D4AF37", "Gold", "Emas", "metallic"),
        ColorDef("rose_gold", "#B76E79", "Rose gold", "Rose gold", "metallic"),
        ColorDef("silver", "#C0C0C0", "Silver", "Perak", "metallic"),
        ColorDef("bronze", "#CD7F32", "Bronze", "Perunggu", "metallic"),
        ColorDef("copper", "#B87333", "Copper", "Tembaga", "metallic"),
        ColorDef("champagne", "#F7E7CE", "Champagne", "Champagne", "neutral"),
        ColorDef("white", "#FFFFFF", "White", "Putih", "neutral"),
        ColorDef("off_white", "#FAF9F6", "Off-white", "Putih tulang", "neutral"),
        ColorDef("ivory", "#FFFFF0", "Ivory", "Gading", "neutral"),
        ColorDef("cream", "#FFFDD0", "Cream", "Krem", "neutral"),
        ColorDef("beige", "#F5F5DC", "Beige", "Beige", "neutral"),
        ColorDef("nude", "#E3BC9A", "Nude", "Nude", "neutral"),
        ColorDef("brown", "#6D4C41", "Brown", "Cokelat", "chromatic"),
        ColorDef("tan", "#D2B48C", "Light brown", "Cokelat muda", "chromatic"),
        ColorDef("dark_brown", "#5D3A1A", "Dark brown", "Cokelat tua", "chromatic"),
        ColorDef("mocha", "#A38068", "Mocha", "Moka", "chromatic"),
        ColorDef("black", "#111111", "Black", "Hitam", "neutral"),
        ColorDef("gray", "#9E9E9E", "Gray", "Abu-abu", "neutral"),
        ColorDef("charcoal", "#36454F", "Charcoal", "Abu-abu arang", "neutral"),
        ColorDef("green", "#2E7D32", "Green", "Hijau", "chromatic"),
        ColorDef("dark_green", "#1B4D3E", "Dark green", "Hijau tua", "chromatic"),
        ColorDef("light_green", "#A5D6A7", "Light green", "Hijau muda", "chromatic"),
        ColorDef("sage", "#9CAF88", "Sage green", "Hijau sage", "chromatic"),
        ColorDef("olive", "#808000", "Olive", "Hijau zaitun", "chromatic"),
        ColorDef("emerald", "#50C878", "Emerald", "Hijau zamrud", "chromatic"),
        ColorDef("mint", "#A8E6CF", "Mint", "Hijau mint", "chromatic"),
        ColorDef("teal", "#008080", "Teal", "Hijau kebiruan", "chromatic"),
        ColorDef("turquoise", "#40E0D0", "Turquoise", "Tosca", "chromatic"),
        ColorDef("blue", "#1565C0", "Blue", "Biru", "chromatic"),
        ColorDef("light_blue", "#ADD8E6", "Light blue", "Biru muda", "chromatic"),
        ColorDef("sky_blue", "#87CEEB", "Sky blue", "Biru langit", "chromatic"),
        ColorDef("royal_blue", "#4169E1", "Royal blue", "Biru royal", "chromatic"),
        ColorDef("navy", "#1F2A44", "Navy", "Biru dongker", "chromatic"),
        ColorDef("purple", "#6A1B9A", "Purple", "Ungu", "chromatic"),
        ColorDef("lilac", "#C8A2C8", "Lilac", "Ungu muda", "chromatic"),
        ColorDef("lavender", "#B57EDC", "Lavender", "Lavender", "chromatic"),
    )
}
COLOR_BY_HEX: dict[str, ColorDef] = {c.hex: c for c in COLORS.values()}
METALLIC_KEYS: frozenset[str] = frozenset(k for k, c in COLORS.items() if c.kind == "metallic")
NEUTRAL_KEYS: frozenset[str] = frozenset(k for k, c in COLORS.items() if c.kind == "neutral")

#: Default neutral fill colors when a palette needs at least two entries.
FILL_COLORS: tuple[tuple[str, str], ...] = (("white", "neutral"), ("gold", "metallic"), ("charcoal", "neutral"))


def color_display_name(hex_color: str, locale: str | None) -> str:
    """Curated name of an exact decor color, else the nearest named color (``app.imaging.color``)."""
    from app.imaging.color import color_name, normalize_hex

    try:
        value = normalize_hex(hex_color)
    except ValueError:
        return str(hex_color)
    known = COLOR_BY_HEX.get(value)
    if known is not None:
        return known.name(locale)
    name = color_name(value, "id" if (locale or "id") == "id" else "en")
    return name[:1].upper() + name[1:]


def color_kind(hex_color: str) -> str:
    """``metallic`` / ``neutral`` / ``chromatic`` of a hex (exact table hit, else by OKLab chroma/hue)."""
    from app.imaging.color import hex_to_oklab, normalize_hex

    try:
        value = normalize_hex(hex_color)
    except ValueError:
        return "chromatic"
    known = COLOR_BY_HEX.get(value)
    if known is not None:
        return known.kind
    lab = hex_to_oklab(value)
    chroma = float((lab[1] ** 2 + lab[2] ** 2) ** 0.5)
    if chroma < 0.035:
        return "neutral"
    gold = hex_to_oklab("#D4AF37")
    if float(((lab - gold) ** 2).sum() ** 0.5) < 0.06:
        return "metallic"
    return "chromatic"


def labeled(entries: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """``[{value, label: {en, id}}]`` for a label dictionary (stable order)."""
    return [{"value": key, "label": dict(label)} for key, label in entries.items()]


__all__ = [
    "ADAT",
    "ADAT_BY_STYLE_TAG",
    "AREA_ZONES",
    "BRIEF_SOURCES",
    "COLORS",
    "COLOR_BY_HEX",
    "DENSITIES",
    "DENSITY_LABELS",
    "FILL_COLORS",
    "KEY_PATTERN",
    "LIGHT_INTENSITIES",
    "LIGHT_TEMPERATURES",
    "MAIN_STAGE_ZONES",
    "MATERIALS",
    "METALLIC_KEYS",
    "MOODS",
    "NEUTRAL_KEYS",
    "PALETTE_ROLES",
    "REVIEW_STATUSES",
    "ROLE_LABELS",
    "SLUG_PATTERN",
    "STYLE_TAGS",
    "ZONES",
    "ZONE_ALIASES",
    "ZONE_BY_KEY",
    "ZONE_KEYS",
    "AdatDef",
    "ColorDef",
    "ZoneDef",
    "color_display_name",
    "color_kind",
    "fold",
    "labeled",
    "normalize_zone_key",
    "to_slug",
]
