"""Catalog search used by the brief parser (Gemini function calling), previews and the catalog UI.

``search_catalog(db, org_id, *, query=None, category=None, color_hex=None, zone=None,
include_concepts=False, limit=20)`` returns :class:`CatalogHit` objects ranked by relevance. A hit
proxies attribute access to its catalog item (``hit.id``, ``hit.name`` …) and adds ``variant`` (the best
matching color variant, if any), ``score``, ``color_distance`` and ``matched`` (the reasons).

Matching rules:

* only the organization's active, non-deleted items; concept items only with ``include_concepts``;
* ``category`` / ``zone`` are filters (zone matches ``suitable_zones``, case-insensitive, singular/plural);
* ``query`` is tokenised (accents folded, EN/ID stop-words removed, Indonesian decor words mapped to the
  English vocabulary – "mawar" → rose, "kursi" → chair …) and matched case-insensitively as word prefixes
  against name, SKU, description, style tags, materials, flower types, category (+ its labels), color
  names and variant names; color words ("merah", "gold" …) also match items whose colors are close;
  items matching no token are excluded;
* ``color_hex`` keeps items whose own colors or variant colors are within ``max_color_distance`` in OKLab
  (Euclidean ΔE, sRGB → linear → OKLab with the §2.12 constants) and ranks closer colors first.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.enums import ENUM_LABELS
from app.db.models.catalog import CatalogItem, CatalogVariant

DEFAULT_MAX_COLOR_DISTANCE = 0.16
MAX_LIMIT = 100
MAX_CANDIDATES = 5000

_WORD_RE = re.compile(r"[a-z0-9]+")
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")

_STOPWORDS = {
    # English
    "a", "an", "and", "the", "of", "with", "for", "in", "on", "at", "to", "by", "or", "some", "lots",
    "many", "much", "very", "style", "theme", "item", "items", "decor", "decoration",
    # Indonesian
    "dan", "yang", "dengan", "untuk", "di", "ke", "dari", "atau", "banyak", "sangat", "tema", "nuansa",
    "gaya", "ala", "pakai", "buat", "ada", "dekorasi", "hiasan",
}

#: Indonesian (and a few English) decor words → canonical English vocabulary used in the catalog.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "mawar": ("rose",),
    "melati": ("jasmine",),
    "anggrek": ("orchid",),
    "krisan": ("chrysanthemum",),
    "kamboja": ("frangipani",),
    "lili": ("lily",),
    "anyelir": ("carnation",),
    "hortensia": ("hydrangea",),
    "peoni": ("peony",),
    "matahari": ("sunflower",),
    "eukaliptus": ("eucalyptus",),
    "kering": ("dried",),
    "daun": ("greenery", "leaf"),
    "bunga": ("flower", "floral"),
    "flowers": ("flower", "floral"),
    "lengkung": ("arch",),
    "gapura": ("arch", "gate"),
    "gerbang": ("gate",),
    "kursi": ("chair",),
    "sarung": ("cover",),
    "meja": ("table",),
    "taplak": ("linen", "table_linen"),
    "karpet": ("carpet", "runner"),
    "lampu": ("lighting", "light", "lamp"),
    "gantung": ("chandelier", "hanging"),
    "kristal": ("crystal", "chandelier"),
    "tirai": ("drape", "curtain"),
    "draperi": ("drape", "drapery"),
    "kain": ("fabric",),
    "panggung": ("stage",),
    "papan": ("signage", "sign"),
    "lilin": ("candle",),
    "standing": ("stand", "flower_stand"),
    "beludru": ("velvet",),
    "kayu": ("wood", "wooden"),
    "rotan": ("rattan",),
    "emas": ("gold",),
    "perak": ("silver",),
    "kaca": ("glass",),
    "akrilik": ("acrylic",),
    "jawa": ("javanese", "jawa"),
    "sunda": ("sundanese", "sunda"),
}

#: Color words (EN/ID) → representative sRGB hex for color-aware text queries.
_COLOR_WORDS: dict[str, str] = {
    "red": "#C62828", "merah": "#C62828", "maroon": "#800020", "marun": "#800020", "burgundy": "#800020",
    "pink": "#F48FB1", "merah muda": "#F48FB1", "blush": "#F4C2C2",
    "white": "#FFFFFF", "putih": "#FFFFFF", "ivory": "#FFFFF0", "cream": "#FFFDD0", "krem": "#FFFDD0",
    "gold": "#D4AF37", "emas": "#D4AF37", "silver": "#C0C0C0", "perak": "#C0C0C0",
    "green": "#2E7D32", "hijau": "#2E7D32", "sage": "#9CAF88",
    "blue": "#1565C0", "biru": "#1565C0", "navy": "#1A237E",
    "yellow": "#FBC02D", "kuning": "#FBC02D", "orange": "#EF6C00", "oranye": "#EF6C00", "jingga": "#EF6C00",
    "purple": "#6A1B9A", "ungu": "#6A1B9A", "lilac": "#C8A2C8",
    "black": "#111111", "hitam": "#111111", "brown": "#6D4C41", "coklat": "#6D4C41", "cokelat": "#6D4C41",
    "grey": "#9E9E9E", "gray": "#9E9E9E", "abu": "#9E9E9E",
}

# ---------------------------------------------------------------------------------------------
# color math (ARCHITECTURE §2.12 constants)
# ---------------------------------------------------------------------------------------------
def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_rgb01(hex_color: str) -> tuple[float, float, float] | None:
    """``"#B3001B"`` → sRGB floats in 0..1 (``None`` for invalid input)."""
    if not isinstance(hex_color, str):
        return None
    match = _HEX_RE.match(hex_color.strip())
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return tuple(int(digits[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def _imaging_hex_to_oklab() -> Any:
    """``app.imaging.color.hex_to_oklab`` when the imaging package is importable, else ``None``."""
    try:
        from app.imaging.color import hex_to_oklab as imaging_hex_to_oklab
    except Exception:  # imaging package missing or broken: use the local implementation
        return None
    return imaging_hex_to_oklab


def hex_to_oklab(hex_color: Any) -> tuple[float, float, float] | None:
    """sRGB hex → OKLab ``(L, a, b)`` (``None`` for invalid input).

    Uses :func:`app.imaging.color.hex_to_oklab` (the canonical implementation) when available and the
    identical local formulas otherwise; results are cached per hex string.
    """
    if not isinstance(hex_color, str):
        return None
    return _hex_to_oklab_cached(hex_color.strip().upper())


@lru_cache(maxsize=8192)
def _hex_to_oklab_cached(hex_color: str) -> tuple[float, float, float] | None:
    rgb = hex_to_rgb01(hex_color)
    if rgb is None:
        return None
    shared = _imaging_hex_to_oklab()
    if shared is not None:
        try:
            lab = shared(hex_color.strip() if hex_color.strip().startswith("#") else "#" + hex_color.strip())
            values = [float(v) for v in list(lab)[:3]]
            if len(values) == 3 and all(math.isfinite(v) for v in values):
                return (values[0], values[1], values[2])
        except Exception:
            pass
    return _local_hex_to_oklab(rgb)


def _local_hex_to_oklab(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = (_srgb_to_linear(c) for c in rgb)
    l_ = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m_ = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s_ = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = (math.copysign(abs(v) ** (1.0 / 3.0), v) for v in (l_, m_, s_))
    return (
        0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
    )


def oklab_distance(hex_a: str, hex_b: str) -> float | None:
    """Euclidean OKLab distance between two hex colors (``None`` if either is invalid)."""
    a, b = hex_to_oklab(hex_a), hex_to_oklab(hex_b)
    if a is None or b is None:
        return None
    return math.dist(a, b)


# ---------------------------------------------------------------------------------------------
# text helpers
# ---------------------------------------------------------------------------------------------
def _fold(text: Any) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return folded.replace("_", " ")


def _words(text: Any) -> list[str]:
    return _WORD_RE.findall(_fold(text))


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("es") and word[:-2].endswith(("sh", "ch", "x", "s")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _tokens(query: str) -> list[tuple[str, tuple[str, ...]]]:
    """Query → list of ``(token, alternatives)`` with stop-words removed."""
    out: list[tuple[str, tuple[str, ...]]] = []
    seen: set[str] = set()
    folded = _fold(query)
    # two-word color phrases ("merah muda")
    for phrase in ("merah muda",):
        if phrase in folded:
            out.append((phrase, (phrase,)))
            seen.add(phrase)
            folded = folded.replace(phrase, " ")
    for word in _WORD_RE.findall(folded):
        if word in _STOPWORDS or len(word) < 2 or word in seen:
            continue
        seen.add(word)
        alternatives = {word, _singular(word)}
        for alt in _SYNONYMS.get(word, ()):
            alternatives.update(_words(alt))
        out.append((word, tuple(sorted(alternatives))))
    return out


def _list_text(values: Any) -> str:
    if not isinstance(values, list):
        return ""
    parts: list[str] = []
    for value in values:
        if isinstance(value, dict):
            parts.extend(str(v) for v in value.values() if isinstance(v, str))
        elif value is not None:
            parts.append(str(value))
    return " ".join(parts)


def _category_text(category: str) -> str:
    labels = ENUM_LABELS.get("ItemCategory", {}).get(category, {})
    return " ".join([category, *labels.values()])


def _color_hexes(item: CatalogItem) -> list[tuple[str, CatalogVariant | None]]:
    out: list[tuple[str, CatalogVariant | None]] = []
    for color in item.colors or []:
        hex_value = color.get("hex") if isinstance(color, dict) else color if isinstance(color, str) else None
        if isinstance(hex_value, str) and hex_to_rgb01(hex_value):
            out.append((hex_value, None))
    for variant in item.variants or []:
        if variant.color_hex and hex_to_rgb01(variant.color_hex):
            out.append((variant.color_hex, variant))
    return out


@dataclass
class CatalogHit:
    """A ranked search result. Unknown attributes are read from :attr:`item`."""

    item: CatalogItem
    score: float = 0.0
    variant: CatalogVariant | None = None
    color_distance: float | None = None
    matched: list[str] = field(default_factory=list)

    def __getattr__(self, name: str) -> Any:
        item = self.__dict__.get("item")
        if item is None or name.startswith("__"):
            raise AttributeError(name)
        return getattr(item, name)

    @property
    def item_id(self) -> str:
        return self.item.id

    @property
    def variant_id(self) -> str | None:
        return self.variant.id if self.variant is not None else None

    def to_dict(self) -> dict[str, Any]:
        """Compact JSON for LLM tools / APIs (no prices: prices are computed by code only)."""
        item = self.item
        return {
            "item_id": item.id,
            "variant_id": self.variant_id,
            "variant_name": self.variant.name if self.variant is not None else None,
            "name": item.name,
            "sku": item.sku,
            "category": item.category,
            "colors": [c for c in (item.colors or []) if isinstance(c, dict)],
            "flower_types": list(item.flower_types or []),
            "materials": list(item.materials or []),
            "style_tags": list(item.style_tags or []),
            "suitable_zones": list(item.suitable_zones or []),
            "dimensions": dict(item.dimensions or {}),
            "unit": item.unit,
            "is_concept": bool(item.is_concept),
            "score": round(self.score, 3),
            "color_distance": round(self.color_distance, 4) if self.color_distance is not None else None,
            "matched": list(self.matched),
        }


def _zone_matches(item: CatalogItem, zone: str) -> bool:
    wanted = {_fold(zone).strip(), _singular(_fold(zone).strip())}
    for value in item.suitable_zones or []:
        folded = _fold(value).strip()
        if folded in wanted or _singular(folded) in wanted:
            return True
    return False


def _best_color(item: CatalogItem, target: tuple[float, float, float]) -> tuple[float | None, CatalogVariant | None]:
    best: tuple[float | None, CatalogVariant | None] = (None, None)
    for hex_value, variant in _color_hexes(item):
        lab = hex_to_oklab(hex_value)
        if lab is None:
            continue
        distance = math.dist(lab, target)
        if best[0] is None or distance < best[0] - 1e-9 or (abs(distance - best[0]) <= 1e-9 and variant is None):
            best = (distance, variant)
    return best


def _word_matches(word: str, alternative: str) -> bool:
    """Word-prefix match for tokens of 3+ characters, exact (or singular) match for shorter ones."""
    if word == alternative or _singular(word) == alternative:
        return True
    return len(alternative) >= 3 and word.startswith(alternative)


def _text_score(
    item: CatalogItem, tokens: list[tuple[str, tuple[str, ...]]], max_color_distance: float
) -> tuple[float, list[str], CatalogVariant | None]:
    fields: list[tuple[float, str, set[str]]] = [
        (3.0, "name", set(_words(item.name))),
        (3.0, "sku", set(_words(item.sku))),
        (2.0, "category", set(_words(_category_text(item.category)))),
        (2.0, "flower_types", set(_words(_list_text(item.flower_types)))),
        (2.0, "style_tags", set(_words(_list_text(item.style_tags)))),
        (1.5, "materials", set(_words(_list_text(item.materials)))),
        (1.0, "colors", set(_words(_list_text(item.colors)))),
        (1.0, "variants", set(_words(" ".join(v.name for v in (item.variants or []) if v.name)))),
        (1.0, "description", set(_words(item.description))),
    ]
    score = 0.0
    matched: list[str] = []
    variant_hint: CatalogVariant | None = None
    for token, alternatives in tokens:
        best_weight = 0.0
        best_field = ""
        for weight, name, words in fields:
            if weight <= best_weight or not words:
                continue
            if any(_word_matches(word, alt) for alt in alternatives for word in words):
                best_weight, best_field = weight, name
        color_hex = _COLOR_WORDS.get(token)
        if color_hex is not None and best_weight < 1.5:
            target = hex_to_oklab(color_hex)
            if target is not None:
                distance, variant = _best_color(item, target)
                if distance is not None and distance <= max_color_distance * 1.5:
                    best_weight, best_field = 1.5, "color"
                    variant_hint = variant_hint or variant
        if best_weight > 0:
            score += best_weight
            matched.append(f"{token}:{best_field}")
    if item.sku and tokens and _fold(item.sku).strip() in {t for t, _ in tokens}:
        score += 5.0
    return score, matched, variant_hint


def search_catalog(
    db: Session,
    org_id: str,
    *,
    query: str | None = None,
    category: str | None = None,
    color_hex: str | None = None,
    zone: str | None = None,
    include_concepts: bool = False,
    limit: int = 20,
    max_color_distance: float = DEFAULT_MAX_COLOR_DISTANCE,
) -> list[CatalogHit]:
    """Search the organization's catalog (see module docs). Invalid ``color_hex`` raises ``ValueError``."""
    limit = max(1, min(int(20 if limit is None else limit), MAX_LIMIT))
    target = None
    if color_hex is not None and str(color_hex).strip():
        target = hex_to_oklab(str(color_hex))
        if target is None:
            raise ValueError(f"invalid color {color_hex!r}")

    stmt = (
        select(CatalogItem)
        .where(
            CatalogItem.org_id == org_id,
            CatalogItem.deleted_at.is_(None),
            CatalogItem.status == "active",
        )
        .options(selectinload(CatalogItem.variants))
        .order_by(CatalogItem.name, CatalogItem.id)
        .limit(MAX_CANDIDATES)
    )
    if not include_concepts:
        stmt = stmt.where(CatalogItem.is_concept.is_(False))
    if category:
        stmt = stmt.where(CatalogItem.category == str(category).strip().lower())
    candidates = db.scalars(stmt).all()

    tokens = _tokens(query) if query and query.strip() else []
    hits: list[CatalogHit] = []
    for item in candidates:
        if zone and str(zone).strip() and not _zone_matches(item, str(zone)):
            continue
        hit = CatalogHit(item=item)
        if tokens:
            score, matched, variant_hint = _text_score(item, tokens, max_color_distance)
            if score <= 0:
                continue
            hit.score, hit.matched = score, matched
            hit.variant = variant_hint
        if target is not None:
            distance, variant = _best_color(item, target)
            if distance is None or distance > max_color_distance:
                continue
            hit.color_distance = distance
            hit.variant = variant if variant is not None else hit.variant
            hit.score += max(0.0, 2.0 * (1.0 - distance / max_color_distance))
            hit.matched.append("color_hex")
        hits.append(hit)

    hits.sort(
        key=lambda h: (
            -round(h.score, 6),
            h.color_distance if h.color_distance is not None else math.inf,
            _fold(h.item.name),
            h.item.id,
        )
    )
    return hits[:limit]


__all__ = [
    "DEFAULT_MAX_COLOR_DISTANCE",
    "CatalogHit",
    "hex_to_oklab",
    "hex_to_rgb01",
    "oklab_distance",
    "search_catalog",
]
