"""Placement assist: a typed or spoken request → **proposed** item operations (not applied).

``POST /scenes/{id}/assist {text, locale}`` maps requests such as "two flower stands at the start of the aisle",
"dua standing flower di awal aisle", "move the arch 1 meter left", "geser gapura 1 meter ke kiri", "remove the
chandelier" or "switch to evening lighting" to ops the client can review and then send over the live-sync
socket (``item.add`` / ``item.update`` / ``item.remove``) or apply locally (``lighting.set``).

Two interpreters share one :class:`AssistSession` (the "editor functions"):

* **Gemini** (``flash``) with function calling – ``add_items(query|category, count, anchor, offset_m)``,
  ``move_item(item_ref, dx, dz, rotate_deg)``, ``remove_item(item_ref)``, ``set_lighting(preset)``; the model
  only chooses calls, the session resolves catalog items, positions and validation;
* a deterministic **rules** parser for English and Indonesian (used without a Gemini key, when Gemini is
  unavailable or when it proposes nothing).

Venue frame conventions (§5.1, +Y up, meters): the aisle runs from its **start** (entrance side) to its
**end** (stage / pelaminan side). It is taken from alignment points / markers whose labels name those places
("Aisle start", "Awal aisle", "Pelaminan", "Entrance" …), else from the room box (twin bounds, else the venue
dimensions centred on the frame origin: entrance at +Z, stage at −Z, aisle along the Z centre line), else a
default 10 m aisle through the origin (``ar.assist.assumed_layout`` warning). "Left"/"right" are as seen from
the entrance looking toward the stage; "forward" moves toward the stage. Items face the entrance by default.

Catalog items are found with :func:`app.services.catalog_query.search_catalog` (never concept items); every
proposed add/move is validated with :func:`app.services.events.placements.normalize_placement` before it is
returned. Prices and quantities are never produced by the LLM.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.gemini.client import LLMUnavailable, ToolSpec, get_gemini
from app.core.config import get_settings
from app.core.enums import ENUM_LABELS, ItemCategory
from app.core.errors import AppError
from app.core.i18n import normalize_locale, t
from app.core.ids import new_id
from app.db.models.core import Organization
from app.db.models.event import Event, PlacedItem, Scene
from app.db.models.venue import Twin, Venue
from app.imaging.color import color_name
from app.services.ar.common import first_color_hex, load_bundle, resolve_real_size, safe_hex, vec, venue3d_items
from app.services.ar.package import accessible_venue, latest_ready_twin, venue_alignment_points, venue_markers
from app.services.catalog_query import CatalogHit, search_catalog
from app.services.events.placements import normalize_placement

log = logging.getLogger(__name__)

MAX_ADD_COUNT = 20
MAX_OPS = 40
MAX_TEXT_LENGTH = 500
AISLE_WIDTH_M = 1.5
DEFAULT_AISLE_LENGTH_M = 10.0
ENTRANCE_MARGIN_M = 1.0
STAGE_DEPTH_M = 3.0
DEFAULT_MOVE_M = 0.5
DEFAULT_CEILING_M = 4.0
ANCHOR_KEYS: tuple[str, ...] = ("aisle_start", "aisle_end", "aisle", "stage", "entrance", "center")
AISLE_KEYS = frozenset({"aisle_start", "aisle_end", "aisle"})
#: Items laid across the aisle centre line instead of on both sides.
SPANNING = frozenset({"arch", "gate", "aisle_runner", "carpet", "backdrop", "pelaminan", "stage"})
#: Items hung from the ceiling (placed below it instead of on the floor).
HANGING = frozenset({"chandelier", "ceiling_drape"})
STAGE_LIKE = frozenset({"pelaminan", "stage", "backdrop"})
DEFAULT_ANCHOR: dict[str, str] = {
    "arch": "aisle_start",
    "gate": "entrance",
    "flower_stand": "aisle",
    "florals": "aisle",
    "aisle_runner": "aisle",
    "carpet": "aisle",
    "backdrop": "stage",
    "pelaminan": "stage",
    "stage": "stage",
    "signage": "entrance",
}

# ---------------------------------------------------------------------------------------------
# vocabulary (folded: lower-case ASCII)
# ---------------------------------------------------------------------------------------------
#: Category terms, longest first when matching (EN + ID).
CATEGORY_TERMS: dict[str, tuple[str, ...]] = {
    "flower_stand": ("flower stand", "flower stands", "standing flower", "standing flowers", "standing bunga",
                     "stand bunga", "bunga standing", "flower pillar", "flower column", "pedestal", "standing"),
    "aisle_runner": ("aisle runner", "carpet runner", "runner", "karpet aisle", "karpet jalan"),
    "table_linen": ("table linen", "table cloth", "tablecloth", "taplak meja", "taplak"),
    "chair_cover": ("chair cover", "chair covers", "sarung kursi", "cover kursi"),
    "ceiling_drape": ("ceiling drape", "ceiling drapes", "drapery", "drapes", "drape", "draperi", "tirai plafon",
                      "kain plafon", "tirai"),
    "chandelier": ("chandelier", "chandeliers", "lampu gantung", "lampu kristal", "kandelir"),
    "centerpiece": ("centerpiece", "centerpieces", "centrepiece", "hiasan meja", "rangkaian meja"),
    "signage": ("welcome sign", "signage", "sign", "papan selamat datang", "papan nama", "papan"),
    "gate": ("entrance gate", "gate", "gates", "gerbang", "gapura masuk"),
    "arch": ("archway", "arches", "arch", "gapura", "lengkungan", "lengkung"),
    "backdrop": ("backdrop", "backdrops", "dinding dekor", "latar"),
    "pelaminan": ("pelaminan", "singgasana", "dais"),
    "stage": ("stage", "panggung", "platform"),
    "lighting": ("fairy lights", "uplights", "uplight", "spotlight", "spot light", "lampu sorot", "lights", "light",
                 "lamps", "lamp", "lighting", "lampu", "candles", "candle", "lilin"),
    "chair": ("chairs", "chair", "kursi", "seats", "seat"),
    "table": ("tables", "table", "meja"),
    "carpet": ("carpet", "rug", "karpet", "permadani"),
    "florals": ("floral arrangement", "flower arrangement", "rangkaian bunga", "florals", "flowers", "flower",
                "bouquet", "buket", "bunga"),
    "props": ("lantern", "lentera", "vase", "vas", "props", "prop", "properti"),
    "furniture": ("furniture", "furnitur", "sofa", "couch", "bench", "bangku"),
}
_CATEGORY_PHRASES: list[tuple[str, str]] = sorted(
    ((term, cat) for cat, terms in CATEGORY_TERMS.items() for term in terms), key=lambda tc: -len(tc[0])
)

_NUMBER_WORDS: dict[str, float] = {
    "a": 1, "an": 1, "one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "couple": 2,
    "pair": 2, "both": 2, "few": 3, "several": 3, "dozen": 12, "half": 0.5,
    "satu": 1, "sebuah": 1, "seunit": 1, "sebatang": 1, "setangkai": 1, "seset": 1, "dua": 2, "tiga": 3,
    "empat": 4, "lima": 5, "enam": 6, "tujuh": 7, "delapan": 8, "sembilan": 9, "sepuluh": 10, "sebelas": 11,
    "sepasang": 2, "beberapa": 3, "selusin": 12, "setengah": 0.5,
}
_COUNT_WORD_RE = "|".join(sorted((re.escape(w) for w in _NUMBER_WORDS if w not in ("half", "setengah")), key=len,
                                 reverse=True))
_VERBS = (
    r"add|place|put|insert|install|include|set\s+up|remove|delete|clear|move|shift|push|slide|nudge|bring|drag|rotate|"
    r"turn|spin|face|switch|make|tambah\w*|taruh\w*|letak\w*|pasang\w*|tempatkan|beri\w*|kasih|sediakan|hapus\w*|"
    r"hilangkan|buang|singkirkan|copot|lepas\w*|geser\w*|pindah\w*|majukan|mundurkan|dorong|putar\w*|balik\w*|"
    r"hadapkan|ganti|ubah|jadikan"
)

_SPLIT_STRONG = re.compile(
    r"\s*(?:[;\n!?]+|\.\s+|,?\s*\b(?:and then|then|after that|afterwards|lalu|kemudian|setelah itu|habis itu|"
    r"terus)\b)\s*"
)
_SPLIT_AND = re.compile(
    rf"\s*(?:,|\band\b|\bdan\b|\bplus\b|&|\bserta\b)\s*(?=(?:also\s+|juga\s+)?(?:{_VERBS}|{_COUNT_WORD_RE}|\d+)\b)"
)
_REF_SPLIT = re.compile(r"\s*(?:,|\band\b|\bdan\b|&|\bserta\b)\s*")

_REMOVE_RE = re.compile(
    r"\b(remove|delete|take (?:away|out|down)|get rid of|clear|hapus(?:kan)?|hilangkan|buang|singkirkan|copot|"
    r"lepas(?:kan)?)\b"
)
_MOVE_RE = re.compile(
    r"\b(move|shift|push|slide|nudge|bring|drag|geser(?:kan)?|pindah(?:kan)?|majukan|mundurkan|dorong|tarik)\b"
)
_ROTATE_RE = re.compile(r"\b(rotate|turn|spin|twist|putar(?:kan)?|balik(?:kan)?)\b")
_FACE_RE = re.compile(r"\b(?:face|faces|facing|menghadap|hadapkan|hadap)\b")
_ADD_WORDS = (
    r"add|place|put|insert|install|include|set up|setup|tambah(?:kan)?|taruh(?:kan)?|letakkan|letak|"
    r"pasang(?:kan)?|tempatkan|beri(?:kan)?|kasih|sediakan"
)
_ADD_RE = re.compile(rf"\b({_ADD_WORDS})\b")
_DAY_RE = re.compile(r"\b(day|daytime|daylight|siang|pagi)\b")
_EVENING_RE = re.compile(r"\b(evening|night|nighttime|malam|sore)\b")
_LIGHT_CONTEXT_RE = re.compile(
    r"\b(light|lights|lighting|mode|preset|mood|ambience|ambiance|look|suasana|pencahayaan|cahaya|lampu|tampilan|"
    r"switch|set|make|ganti|ubah|jadikan|buat|nuansa)\b"
)
_DEGREES_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)\s*(?:deg|degree|degrees|derajat)\b")
_DISTANCE_RE = re.compile(
    r"(?:(\d+(?:[.,]\d+)?)|\b(a|an|one|two|three|four|five|half(?: a)?|satu|dua|tiga|empat|lima|setengah))\s*"
    r"(cm|centimeters?|centimetres?|sentimeter|senti|m|meters?|metres?|meter|mtr)\b"
)
_FORWARD_RE = re.compile(
    r"\b(?:forward|forwards|ahead|to the front|towards? the (?:stage|pelaminan|front)|closer to the "
    r"(?:stage|pelaminan)|ke depan|maju|majukan|mendekati (?:pelaminan|panggung)|ke arah (?:pelaminan|panggung))\b"
)
_BACK_RE = re.compile(
    r"\b(?:back|backward|backwards|to the back|towards? the (?:entrance|door|back)|closer to the entrance|"
    r"ke belakang|mundur|mundurkan|ke arah pintu|mendekati pintu)\b"
)
_CLOCKWISE_RE = re.compile(r"\b(clockwise|searah jarum jam)\b")
_COUNTER_RE = re.compile(r"\b(counter ?clockwise|anti ?clockwise|berlawanan(?: arah)?(?: jarum jam)?)\b")
_AROUND_RE = re.compile(r"\b(turn around|around|180|balik|putar balik)\b")
_QUARTER_RE = re.compile(r"\b(quarter turn|quarter)\b")
_ALL_RE = re.compile(r"\b(all|every|each|semua|seluruh|semuanya)\b")
_FIRST_RE = re.compile(r"\b(first|pertama)\b")
_LAST_RE = re.compile(r"\b(last|terakhir)\b")
_PREPOSITION_RE = re.compile(
    r"\b(at|on|near|by|beside|besides|next to|in front of|behind|along|around|between|toward|towards|in|"
    r"di|ke|dekat|samping|sebelah|depan|belakang|sepanjang|sekitar|pada)\b"
)
_PRONOUN_RE = re.compile(r"\b(it|them|they|those|these|nya|itu|ini|tersebut)\b")
_ITEM_ANCHOR_PREP_RE = re.compile(
    r"\b(next to|beside|besides|near|by|around|samping|sebelah|dekat|sekitar)\b"
)

#: Anchor phrases → anchor keys (order matters: specific before generic).
ANCHOR_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aisle_start", re.compile(
        r"\b(?:(?:start|beginning|head|entrance|mouth|begin) of (?:the )?aisle|aisle (?:start|entrance|beginning|"
        r"begin)|awal (?:aisle|lorong|jalur|jalan)|pangkal (?:aisle|lorong)|mulut (?:aisle|lorong)|ujung awal "
        r"(?:aisle|lorong))\b")),
    ("aisle_end", re.compile(
        r"\b(?:(?:end|top|far end) of (?:the )?aisle|aisle end|akhir (?:aisle|lorong|jalur|jalan)|ujung akhir "
        r"(?:aisle|lorong)|ujung (?:aisle|lorong|jalur))\b")),
    ("aisle", re.compile(r"\b(?:aisle|aisles|lorong|jalur pengantin|catwalk|walkway|jalur)\b")),
    ("stage", re.compile(r"\b(?:stage|pelaminan|panggung|altar|backdrop|dais|singgasana)\b")),
    ("entrance", re.compile(
        r"\b(?:entrance|entry|front door|doorway|doors|door|pintu masuk|pintu|gerbang masuk|lobby|lobi)\b")),
    ("center", re.compile(r"\b(?:center|centre|middle|tengah)\b")),
]

_STOPWORDS = frozenset({
    "the", "a", "an", "this", "that", "these", "those", "it", "its", "my", "our", "one", "ones", "some", "item",
    "items", "please", "can", "could", "would", "you", "kindly", "just", "also", "to", "from", "of", "with", "for",
    "and", "or", "by", "about", "around", "approximately", "roughly", "bit", "little", "slightly", "more", "again",
    "yang", "itu", "ini", "nya", "sang", "si", "buah", "unit", "pcs", "piece", "pieces", "dari", "di", "ke", "dengan",
    "untuk", "dan", "atau", "tolong", "coba", "bisa", "mohon", "sedikit", "lagi", "juga", "sekitar", "sejauh",
    "kira", "kurang", "lebih", "arah", "sebesar", "sebanyak", "mau", "ingin", "saya", "kita", "we", "i", "let",
    "lets", "need", "want", "pasang", "set", "make", "them", "they", "tersebut", "side", "sisi",
})
_QUALIFIER_WORDS = frozenset({"left", "right", "kiri", "kanan", "leftmost", "rightmost", "first", "last", "pertama",
                              "terakhir", "all", "every", "each", "semua", "seluruh", "semuanya", "sebelah"})


def fold(text: str) -> str:
    """Lower-case ASCII text with punctuation spacing normalised (EN/ID matching)."""
    text = str(text or "").replace("°", " deg ").replace("’", "'").replace("‘", "'")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[\"“”()\[\]{}]", " ", text)
    text = text.replace("-", " ")
    return " ".join(text.split())


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _strip_nya(word: str) -> str:
    return word[:-3] if word.endswith("nya") and len(word) > 5 else word


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("es") and word[:-2].endswith(("sh", "ch", "x", "s")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _number(token: str | None) -> float | None:
    if token is None:
        return None
    token = token.strip()
    if token in _NUMBER_WORDS:
        return float(_NUMBER_WORDS[token])
    if token.startswith("half"):
        return 0.5
    try:
        return float(token.replace(",", "."))
    except ValueError:
        return None


def fmt_num(value: float, locale: str | None) -> str:
    """``1`` / ``0.5`` (EN) / ``0,5`` (ID)."""
    text = f"{round(float(value), 2):.2f}".rstrip("0").rstrip(".")
    text = "0" if text in ("-0", "") else text
    return text.replace(".", ",") if normalize_locale(locale) == "id" else text


# ---------------------------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------------------------
def yaw_quat(degrees: float) -> list[float]:
    """Unit quaternion ``[x, y, z, w]`` of a rotation of *degrees* about +Y (counter-clockwise from above)."""
    half = math.radians(degrees) / 2.0
    return [0.0, round(math.sin(half), 6), 0.0, round(math.cos(half), 6)]


def quat_mul(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """Hamilton product ``a ⊗ b`` of ``[x, y, z, w]`` quaternions."""
    x1, y1, z1, w1 = a
    x2, y2, z2, w2 = b
    out = [
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
    ]
    norm = math.sqrt(sum(c * c for c in out)) or 1.0
    return [round(c / norm, 6) for c in out]


def facing_yaw(dx: float, dz: float) -> float:
    """Yaw (degrees) that turns the item front (+Z) toward the direction ``(dx, dz)``."""
    return math.degrees(math.atan2(dx, dz))


@dataclass
class RoomBox:
    min_x: float
    max_x: float
    min_z: float
    max_z: float

    @property
    def center(self) -> tuple[float, float]:
        return ((self.min_x + self.max_x) / 2.0, (self.min_z + self.max_z) / 2.0)

    def clamp(self, x: float, z: float, half_w: float, half_d: float) -> tuple[float, float]:
        def fit(value: float, low: float, high: float, half: float) -> float:
            lo, hi = low + half + 0.1, high - half - 0.1
            return (low + high) / 2.0 if lo > hi else min(max(value, lo), hi)

        return fit(x, self.min_x, self.max_x, half_w), fit(z, self.min_z, self.max_z, half_d)


def _matrix(values: Any) -> list[list[float]] | None:
    if not isinstance(values, list) or len(values) != 16:
        return None
    try:
        flat = [float(v) for v in values]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in flat):
        return None
    return [flat[0:4], flat[4:8], flat[8:12], flat[12:16]]


def _bounds(meta: Mapping[str, Any]) -> tuple[list[float], list[float]] | None:
    bounds = meta.get("bounds")
    lo = hi = None
    if isinstance(bounds, Mapping):
        lo, hi = bounds.get("min"), bounds.get("max")
    elif isinstance(bounds, list) and len(bounds) == 2:
        lo, hi = bounds
    elif isinstance(bounds, list) and len(bounds) == 6:
        lo, hi = bounds[:3], bounds[3:]
    try:
        low = [float(v) for v in lo]  # type: ignore[union-attr]
        high = [float(v) for v in hi]  # type: ignore[union-attr]
    except (TypeError, ValueError):
        return None
    if len(low) != 3 or len(high) != 3 or not all(math.isfinite(v) for v in low + high):
        return None
    return low, high


def room_from_twin(meta: Any) -> tuple[RoomBox | None, float | None]:
    """XZ room box (venue frame) and ceiling height from twin metadata ``bounds`` (+ ``to_venue``)."""
    if not isinstance(meta, Mapping):
        return None, None
    found = _bounds(meta)
    if found is None:
        return None, None
    low, high = found
    matrix = _matrix(meta.get("to_venue"))
    corners = [[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    if matrix is not None:
        corners = [[sum(matrix[r][c] * (p + [1.0])[c] for c in range(4)) for r in range(3)] for p in corners]
    xs, ys, zs = [c[0] for c in corners], [c[1] for c in corners], [c[2] for c in corners]
    if max(xs) - min(xs) < 0.5 or max(zs) - min(zs) < 0.5:
        return None, None
    ceiling = max(ys) if max(ys) > 1.0 else None
    return RoomBox(min(xs), max(xs), min(zs), max(zs)), ceiling


@dataclass
class NamedPoint:
    label: str
    x: float
    y: float
    z: float
    key: str | None
    words: frozenset[str]


@dataclass
class Layout:
    """Aisle frame + room of a scene's venue (see module docs)."""

    start: tuple[float, float]
    end: tuple[float, float]
    room: RoomBox | None
    ceiling_m: float | None
    source: str
    assumed: bool = False

    @property
    def direction(self) -> tuple[float, float]:
        dx, dz = self.end[0] - self.start[0], self.end[1] - self.start[1]
        length = math.hypot(dx, dz)
        return (0.0, -1.0) if length < 1e-6 else (dx / length, dz / length)

    @property
    def right(self) -> tuple[float, float]:
        dx, dz = self.direction
        return (-dz, dx)

    @property
    def length(self) -> float:
        return math.hypot(self.end[0] - self.start[0], self.end[1] - self.start[1])

    @property
    def center(self) -> tuple[float, float]:
        if self.room is not None:
            return self.room.center
        return ((self.start[0] + self.end[0]) / 2.0, (self.start[1] + self.end[1]) / 2.0)

    def along(self, origin: tuple[float, float], forward: float, lateral: float = 0.0) -> tuple[float, float]:
        (dx, dz), (rx, rz) = self.direction, self.right
        return (origin[0] + dx * forward + rx * lateral, origin[1] + dz * forward + rz * lateral)


def classify_anchor(text: str) -> str | None:
    """Anchor key named by *text* (``None`` when it names no standard place)."""
    folded = fold(text)
    for key, pattern in ANCHOR_PATTERNS:
        if pattern.search(folded):
            return key
    return None


def build_layout(points: list[NamedPoint], room: RoomBox | None, ceiling: float | None) -> Layout:
    """Aisle start/end from labelled points, the room box or defaults (see module docs)."""
    start_pt = next((p for p in points if p.key == "aisle_start"), None) or next(
        (p for p in points if p.key == "entrance"), None)
    end_pt = next((p for p in points if p.key == "aisle_end"), None) or next(
        (p for p in points if p.key == "stage"), None)
    if start_pt is not None and end_pt is not None and math.hypot(start_pt.x - end_pt.x, start_pt.z - end_pt.z) > 0.5:
        return Layout((start_pt.x, start_pt.z), (end_pt.x, end_pt.z), room, ceiling, "points")
    if room is not None:
        cx = (room.min_x + room.max_x) / 2.0
        depth = room.max_z - room.min_z
        start = (cx, room.max_z - min(ENTRANCE_MARGIN_M, 0.2 * depth))
        end = (cx, room.min_z + min(STAGE_DEPTH_M, 0.3 * depth))
        if start_pt is not None:
            start = (start_pt.x, start_pt.z)
        if end_pt is not None:
            end = (end_pt.x, end_pt.z)
        if math.hypot(start[0] - end[0], start[1] - end[1]) < 0.5:
            end = (start[0], start[1] - DEFAULT_AISLE_LENGTH_M)
        return Layout(start, end, room, ceiling, "room")
    if start_pt is not None:
        return Layout((start_pt.x, start_pt.z), (start_pt.x, start_pt.z - DEFAULT_AISLE_LENGTH_M), None, ceiling,
                      "points")
    if end_pt is not None:
        return Layout((end_pt.x, end_pt.z + DEFAULT_AISLE_LENGTH_M), (end_pt.x, end_pt.z), None, ceiling, "points")
    half = DEFAULT_AISLE_LENGTH_M / 2.0
    return Layout((0.0, half), (0.0, -half), None, ceiling, "default", assumed=True)


# ---------------------------------------------------------------------------------------------
# session
# ---------------------------------------------------------------------------------------------
@dataclass
class SceneItem:
    item: PlacedItem
    name: str
    category: str
    position: list[float]
    rotation: list[float]
    size: dict[str, Any]
    vocab: frozenset[str]
    name_words: frozenset[str]


@dataclass
class Anchor:
    key: str  # aisle_start | aisle_end | aisle | stage | entrance | center | point | item
    point: tuple[float, float]
    label: str
    clearance: float = 0.0
    y: float = 0.0


@dataclass
class AssistSession:
    """Context of one request + the proposed ops (the "editor functions" used by both interpreters)."""

    db: Session
    scene: Scene
    event: Event
    org: Organization | None
    locale: str
    ops: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    items: list[SceneItem] = field(default_factory=list)
    points: list[NamedPoint] = field(default_factory=list)
    layout: Layout | None = None
    _warned: set[str] = field(default_factory=set)
    _poses: dict[str, tuple[list[float], list[float]]] = field(default_factory=dict)
    _removed: set[str] = field(default_factory=set)
    _last_targets: list[SceneItem] = field(default_factory=list)

    @classmethod
    def create(cls, db: Session, scene: Scene, event: Event, org: Organization | None, locale: str) -> AssistSession:
        session = cls(db=db, scene=scene, event=event, org=org, locale=normalize_locale(locale))
        venue, visible = accessible_venue(db, event, event.org_id)
        session.items = session._load_items()
        room, ceiling = session._load_room(venue if visible else None)
        session.points = session._load_points(venue if visible else None)
        session.layout = build_layout(session.points, room, ceiling)
        if session.layout.assumed:
            session.warn("ar.assist.assumed_layout")
        return session

    # -- loading -------------------------------------------------------------------------------
    def _load_items(self) -> list[SceneItem]:
        placed = venue3d_items(self.db, self.scene.id)
        bundle = load_bundle(self.db, placed)
        out = []
        for item in placed:
            catalog = bundle.items.get(item.catalog_item_id)
            if catalog is None:
                continue
            asset = bundle.assets.get(catalog.asset_id) if catalog.asset_id else None
            variant = bundle.variants.get(item.variant_id) if item.variant_id else None
            vocab: set[str] = set()
            name_words = {_singular(w) for w in words(catalog.name)}
            vocab |= name_words
            vocab |= {_singular(w) for w in words(catalog.category)}
            for label in ENUM_LABELS.get("ItemCategory", {}).get(catalog.category, {}).values():
                vocab |= {_singular(w) for w in words(label)}
            for term in CATEGORY_TERMS.get(catalog.category, ()):
                vocab |= {_singular(w) for w in words(term)}
            if variant is not None and variant.name:
                vocab |= {_singular(w) for w in words(variant.name)}
            color = safe_hex(variant.color_hex) if variant is not None else None
            color = color or first_color_hex(catalog.colors)
            if color:
                for loc in ("en", "id"):
                    try:
                        vocab |= set(words(color_name(color, loc)))
                    except Exception:  # pragma: no cover - colour naming is best effort
                        pass
            vocab -= _STOPWORDS
            out.append(
                SceneItem(
                    item=item,
                    name=catalog.name,
                    category=catalog.category,
                    position=vec(item.position, 3, (0.0, 0.0, 0.0)),
                    rotation=vec(item.rotation, 4, (0.0, 0.0, 0.0, 1.0)),
                    size=resolve_real_size(catalog.category, asset, catalog),
                    vocab=frozenset(vocab),
                    name_words=frozenset(name_words - _STOPWORDS),
                )
            )
        return out

    def _load_room(self, venue: Venue | None) -> tuple[RoomBox | None, float | None]:
        if venue is None:
            return None, None
        dims = venue.dimensions if isinstance(venue.dimensions, dict) else {}
        raw_ceiling = dims.get("ceiling_height_m")
        valid = isinstance(raw_ceiling, (int, float)) and not isinstance(raw_ceiling, bool) and raw_ceiling > 0
        ceiling = float(raw_ceiling) if valid else None
        twin: Twin | None = latest_ready_twin(self.db, venue.id)
        if twin is not None:
            room, twin_ceiling = room_from_twin(twin.meta)
            if room is not None:
                return room, ceiling or twin_ceiling
        width, length = dims.get("width_m"), dims.get("length_m")
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0.5 for v in (width, length)):
            return RoomBox(-float(width) / 2, float(width) / 2, -float(length) / 2, float(length) / 2), ceiling
        return None, ceiling

    def _load_points(self, venue: Venue | None) -> list[NamedPoint]:
        if venue is None:
            return []
        points: list[NamedPoint] = []
        for row in venue_alignment_points(self.db, venue.id):
            x, y, z = vec(row.position, 3, (0.0, 0.0, 0.0))
            points.append(NamedPoint(row.label, x, y, z, classify_anchor(row.label),
                                     frozenset(w for w in words(row.label) if w not in _STOPWORDS)))
        for marker in venue_markers(self.db, venue.id):
            if not marker.label:
                continue
            x, _y, z = vec(marker.position, 3, (0.0, 0.0, 0.0))
            points.append(NamedPoint(marker.label, x, 0.0, z, classify_anchor(marker.label),
                                     frozenset(w for w in words(marker.label) if w not in _STOPWORDS)))
        return points

    # -- messages ------------------------------------------------------------------------------
    def warn(self, code: str, **params: Any) -> None:
        key = code + json.dumps(params, sort_keys=True, default=str)
        if key in self._warned:
            return
        self._warned.add(key)
        self.warnings.append({"code": code, "message": t(code, self.locale, **params)})

    def _where(self, anchor: Anchor) -> str:
        if anchor.key in ANCHOR_KEYS:
            return t(f"ar.assist.where.{anchor.key}", self.locale)
        return t("ar.assist.where.near", self.locale, label=anchor.label)

    def _room_left(self) -> int:
        return MAX_OPS - len(self.ops)

    # -- catalog -------------------------------------------------------------------------------
    def find_catalog(self, query: str | None, category: str | None) -> CatalogHit | None:
        org_id = self.event.org_id
        query = (query or "").strip() or None
        category = category if ItemCategory.has(category) else None
        attempts: list[dict[str, Any]] = []
        if query and category:
            attempts.append({"query": query, "category": category})
        if category:
            attempts.append({"category": category})
        if query:
            attempts.append({"query": query})
        for kwargs in attempts:
            try:
                hits = search_catalog(self.db, org_id, limit=5, **kwargs)
            except ValueError:
                continue
            if hits:
                return hits[0]
        return None

    # -- anchors -------------------------------------------------------------------------------
    def _point_anchor(self, key: str) -> NamedPoint | None:
        return next((p for p in self.points if p.key == key), None)

    def _stage_anchor(self) -> Anchor:
        point = self._point_anchor("stage")
        if point is not None:
            return Anchor("stage", (point.x, point.z), point.label)
        stage_items = [s for s in self.items if s.category in STAGE_LIKE and s.item.id not in self._removed]
        if stage_items:
            target = stage_items[0]
            return Anchor("stage", (target.position[0], target.position[2]), target.name,
                          clearance=float(target.size["depth_m"]) / 2.0)
        assert self.layout is not None
        return Anchor("stage", self.layout.along(self.layout.end, 1.5), "stage")

    def anchor_for(self, key: str) -> Anchor:
        layout = self.layout
        assert layout is not None
        if key == "aisle_start":
            return Anchor(key, layout.start, key)
        if key == "aisle_end":
            return Anchor(key, layout.end, key)
        if key == "aisle":
            return Anchor(key, layout.start, key)
        if key == "stage":
            return self._stage_anchor()
        if key == "entrance":
            point = self._point_anchor("entrance")
            if point is not None:
                return Anchor(key, (point.x, point.z), point.label)
            return Anchor(key, layout.along(layout.start, -0.5), key)
        return Anchor("center", layout.center, "center")

    def match_point(self, text: str) -> NamedPoint | None:
        wanted = {w for w in words(text) if w not in _STOPWORDS}
        best, best_score = None, 0.0
        for point in self.points:
            if not point.words:
                continue
            common = len(point.words & wanted)
            score = common / len(point.words) if common else 0.0
            if score > best_score:
                best, best_score = point, score
        return best if best_score >= 0.5 else None

    def resolve_anchor(self, text: str | None, category: str | None) -> Anchor:
        """Anchor named by *text* (key, label, item) or the default anchor of *category*."""
        raw = (text or "").strip()
        if raw:
            key = raw.lower() if raw.lower() in ANCHOR_KEYS else None
            point = self.match_point(raw) if key is None else None
            if point is not None and point.key is None:
                return Anchor("point", (point.x, point.z), point.label)
            if point is not None:
                key = point.key
            if key is None:
                key = classify_anchor(raw)
            if key is None:
                targets, _ = self.resolve_items(raw)
                if targets:
                    target = targets[0]
                    pose = self.pose_of(target)[0]
                    return Anchor("item", (pose[0], pose[2]), target.name,
                                  clearance=max(float(target.size["width_m"]), float(target.size["depth_m"])) / 2.0)
                self.warn("ar.assist.anchor_unknown", anchor=raw[:60])
            if key is not None:
                return self.anchor_for(key)
        return self.anchor_for(DEFAULT_ANCHOR.get(str(category), "center"))

    # -- placement -----------------------------------------------------------------------------
    def positions(self, anchor: Anchor, count: int, size: Mapping[str, Any], category: str,
                  offset_m: float | None) -> list[tuple[float, float, float]]:
        """Floor positions ``(x, y, z)`` for *count* items at *anchor* (see module docs)."""
        layout = self.layout
        assert layout is not None
        width, depth, height = float(size["width_m"]), float(size["depth_m"]), float(size["height_m"])
        offset = float(offset_m) if offset_m is not None else None
        spots: list[tuple[float, float]] = []
        if anchor.key in AISLE_KEYS:
            spanning = category in SPANNING
            per_row = 1 if spanning else 2
            rows = math.ceil(count / per_row)
            step = max(depth + 1.0, 2.0) if spanning else max(depth + 0.8, 1.5)
            for k in range(count):
                row, side = divmod(k, per_row)
                lateral = 0.0 if spanning else (-1.0 if side == 0 else 1.0) * (AISLE_WIDTH_M / 2 + width / 2 + 0.15)
                if anchor.key == "aisle":
                    frac = (row + 1) / (rows + 1)
                    origin = layout.along(layout.start, layout.length * frac)
                    spots.append(layout.along(origin, 0.0, lateral))
                elif anchor.key == "aisle_start":
                    spots.append(layout.along(layout.start, (offset or 0.0) + row * step, lateral))
                else:
                    spots.append(layout.along(layout.end, -((offset or 0.0) + row * step), lateral))
        else:
            base = anchor.point
            if anchor.key == "stage" and category not in STAGE_LIKE:
                base = layout.along(base, -((offset if offset is not None else 1.5) + anchor.clearance + depth / 2))
            elif anchor.key == "entrance" and category != "gate":
                base = layout.along(base, offset if offset is not None else 1.0)
            elif offset is not None and anchor.key not in ("stage", "entrance"):
                base = layout.along(base, offset)
            if anchor.key == "item":
                for k in range(count):
                    ring, side = divmod(k, 2)
                    lateral = (-1.0 if side == 0 else 1.0) * (anchor.clearance + width / 2 + 0.2 + ring * (width + 0.3))
                    spots.append(layout.along(base, 0.0, lateral))
            else:
                spacing = max(width + 0.3, 0.6)
                for k in range(count):
                    spots.append(layout.along(base, 0.0, (k - (count - 1) / 2.0) * spacing))
        y = 0.0
        if category in HANGING:
            ceiling = layout.ceiling_m or DEFAULT_CEILING_M
            y = max(0.0, ceiling - height - 0.3)
        out = []
        for x, z in spots:
            if layout.room is not None:
                x, z = layout.room.clamp(x, z, width / 2, depth / 2)
            out.append((round(x, 3), round(y, 3), round(z, 3)))
        return out

    def default_rotation(self) -> list[float]:
        assert self.layout is not None
        dx, dz = self.layout.direction
        return yaw_quat(facing_yaw(-dx, -dz))

    # -- scene items ---------------------------------------------------------------------------
    def pose_of(self, target: SceneItem) -> tuple[list[float], list[float]]:
        return self._poses.get(target.item.id, (list(target.position), list(target.rotation)))

    def resolve_items(self, ref: str | None) -> tuple[list[SceneItem], bool]:
        """Scene items named by *ref* → ``(targets, ambiguous)``; plural / "all" selects every match."""
        text = fold(ref or "")
        live = [s for s in self.items if s.item.id not in self._removed]
        if not text or not live:
            return [], False
        exact = [s for s in live if s.item.id == text.strip()]
        if exact:
            return exact, False
        raw_words = [_strip_nya(w) for w in re.findall(r"[a-z0-9]+", text)]
        tokens = [w for w in raw_words if w not in _STOPWORDS and w not in _QUALIFIER_WORDS]
        if not tokens:
            if _PRONOUN_RE.search(text):  # "rotate it 90 degrees" after "move the arch …"
                return [s for s in self._last_targets if s.item.id not in self._removed], False
            return [], False
        scored: list[tuple[float, SceneItem]] = []
        for scene_item in live:
            score = 0.0
            for token in tokens:
                single = _singular(token)
                if single in scene_item.name_words or token in scene_item.name_words:
                    score += 2.0
                elif single in scene_item.vocab or token in scene_item.vocab:
                    score += 1.0
                elif len(single) >= 4 and any(v.startswith(single) for v in scene_item.vocab):
                    score += 0.5
            if score > 0:
                scored.append((score, scene_item))
        if not scored:
            return [], False
        best = max(score for score, _ in scored)
        matches = [s for score, s in scored if score == best]
        plural = bool(_ALL_RE.search(text)) or any(
            w.endswith("s") and not w.endswith("ss") and len(w) > 3 and _singular(w) != w
            and any(_singular(w) in m.vocab for m in matches)
            for w in tokens
        )
        if plural or len(matches) == 1:
            return matches, False
        assert self.layout is not None
        rx, rz = self.layout.right
        lateral = {id(m): self.pose_of(m)[0][0] * rx + self.pose_of(m)[0][2] * rz for m in matches}
        if re.search(r"\b(left|kiri|leftmost)\b", text):
            return [min(matches, key=lambda m: lateral[id(m)])], False
        if re.search(r"\b(right|kanan|rightmost)\b", text):
            return [max(matches, key=lambda m: lateral[id(m)])], False
        if _LAST_RE.search(text):
            return [matches[-1]], False
        if _FIRST_RE.search(text):
            return [matches[0]], False
        return [matches[-1]], True

    # -- editor functions ----------------------------------------------------------------------
    def add_items(self, *, query: str | None = None, category: str | None = None, count: Any = 1,
                  anchor: str | None = None, offset_m: Any = None) -> dict[str, Any]:
        try:
            number = int(round(float(count)))
        except (TypeError, ValueError):
            number = 1
        if number > MAX_ADD_COUNT:
            self.warn("ar.assist.count_limited", max=MAX_ADD_COUNT)
        number = max(1, min(number, MAX_ADD_COUNT, self._room_left()))
        if number <= 0 or self._room_left() <= 0:
            self.warn("ar.assist.too_many_ops", max=MAX_OPS)
            return {"ok": False, "error": "too_many_ops"}
        hit = self.find_catalog(query, category)
        if hit is None:
            self.warn("ar.assist.no_catalog_match", query=(query or category or "")[:60])
            return {"ok": False, "error": "no_catalog_match"}
        offset = None
        if isinstance(offset_m, (int, float)) and not isinstance(offset_m, bool) and math.isfinite(offset_m):
            offset = max(-50.0, min(50.0, float(offset_m)))
        item = hit.item
        asset = item.asset if item.asset_id else None
        size = resolve_real_size(item.category, asset if asset is not None and asset.deleted_at is None else None,
                                 item)
        target = self.resolve_anchor(anchor, item.category)
        rotation = self.default_rotation()
        added: list[list[float]] = []
        for x, y, z in self.positions(target, number, size, item.category, offset):
            data = {
                "catalog_item_id": item.id,
                "variant_id": hit.variant_id,
                "space": "venue3d",
                "position": [x, y, z],
                "rotation": rotation,
                "scale": [1.0, 1.0, 1.0],
                "anchor": target.key if target.key in ANCHOR_KEYS else None,
                "quantity": 1,
            }
            try:
                values = normalize_placement(self.db, self.scene, data)
            except AppError as exc:
                self.warn("ar.assist.invalid_placement", name=item.name, reason=exc.message(self.locale))
                continue
            proposed = {key: values.get(key) for key in ("catalog_item_id", "variant_id", "space", "position",
                                                            "rotation", "scale", "anchor", "quantity", "locked",
                                                            "notes")}
            proposed["id"] = new_id()
            added.append(proposed["position"])
            self.ops.append({"op": "item.add", "item": proposed, "name": item.name, "category": item.category,
                             "_where": self._where(target)})
        if added:
            self._merge_add_summary(len(added), item.name, self._where(target))
        return {"ok": bool(added), "item": item.name, "category": item.category, "count": len(added),
                "anchor": target.key, "positions": added}

    def _merge_add_summary(self, count: int, name: str, where: str) -> None:
        summary = t("ar.assist.add", self.locale, count=count, name=name, where=where)
        for op in self.ops[-count:]:
            op["summary"] = summary

    def move_item(self, *, item_ref: str | None, dx: Any = 0.0, dz: Any = 0.0, rotate_deg: Any = None,
                  face: str | None = None) -> dict[str, Any]:
        def num(value: Any) -> float:
            return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
                and math.isfinite(value) else 0.0

        right_m, forward_m = max(-100.0, min(100.0, num(dx))), max(-100.0, min(100.0, num(dz)))
        degrees = num(rotate_deg) if rotate_deg is not None else 0.0
        targets, ambiguous = self.resolve_items(item_ref)
        if not targets:
            self.warn("ar.assist.item_not_found", ref=(item_ref or "")[:60])
            return {"ok": False, "error": "item_not_found"}
        if ambiguous:
            self.warn("ar.assist.ambiguous", ref=(item_ref or "")[:60], name=targets[0].name)
        self._last_targets = list(targets)
        face_anchor = self.resolve_anchor(face, None) if face else None
        assert self.layout is not None
        moved = []
        for target in targets:
            if self._room_left() <= 0:
                self.warn("ar.assist.too_many_ops", max=MAX_OPS)
                break
            position, rotation = self.pose_of(target)
            patch: dict[str, Any] = {}
            parts: list[str] = []
            if right_m or forward_m:
                x, z = self.layout.along((position[0], position[2]), forward_m, right_m)
                patch["position"] = [round(x, 3), position[1], round(z, 3)]
                if right_m:
                    parts.append(t("ar.assist.dir.right" if right_m > 0 else "ar.assist.dir.left", self.locale,
                                   distance=fmt_num(abs(right_m), self.locale)))
                if forward_m:
                    parts.append(t("ar.assist.dir.forward" if forward_m > 0 else "ar.assist.dir.back", self.locale,
                                   distance=fmt_num(abs(forward_m), self.locale)))
            if face_anchor is not None:
                yaw = facing_yaw(face_anchor.point[0] - position[0], face_anchor.point[1] - position[2])
                patch["rotation"] = yaw_quat(yaw)
            elif degrees:
                patch["rotation"] = quat_mul(yaw_quat(degrees), rotation)
            if not patch:
                self.warn("ar.assist.move_unclear", name=target.name)
                continue
            try:
                normalize_placement(self.db, self.scene, patch, existing=target.item)
            except AppError as exc:
                code = "ar.assist.item_locked" if exc.code == "scene.item_locked" else "ar.assist.invalid_placement"
                self.warn(code, name=target.name, reason=exc.message(self.locale))
                continue
            summaries = []
            if parts:
                summaries.append(t("ar.assist.move", self.locale, name=target.name, movement=", ".join(parts)))
            if face_anchor is not None:
                summaries.append(t("ar.assist.face", self.locale, name=target.name, where=self._where(face_anchor)))
            elif degrees:
                summaries.append(t("ar.assist.rotate", self.locale, name=target.name,
                                   degrees=fmt_num(degrees, self.locale)))
            self._poses[target.item.id] = (patch.get("position", position), patch.get("rotation", rotation))
            self.ops.append({"op": "item.update", "item_id": target.item.id, "patch": patch, "name": target.name,
                             "category": target.category, "summary": "; ".join(summaries)})
            moved.append(target.item.id)
        return {"ok": bool(moved), "item_ids": moved}

    def remove_item(self, *, item_ref: str | None) -> dict[str, Any]:
        targets, ambiguous = self.resolve_items(item_ref)
        if not targets:
            self.warn("ar.assist.item_not_found", ref=(item_ref or "")[:60])
            return {"ok": False, "error": "item_not_found"}
        if ambiguous:
            self.warn("ar.assist.ambiguous", ref=(item_ref or "")[:60], name=targets[0].name)
        removed = []
        for target in targets:
            if self._room_left() <= 0:
                self.warn("ar.assist.too_many_ops", max=MAX_OPS)
                break
            if target.item.locked:
                self.warn("ar.assist.item_locked", name=target.name,
                          reason=t("scene.item_locked", self.locale))
                continue
            self._removed.add(target.item.id)
            self.ops.append({"op": "item.remove", "item_id": target.item.id, "name": target.name,
                             "category": target.category,
                             "summary": t("ar.assist.remove", self.locale, name=target.name)})
            removed.append(target.item.id)
        return {"ok": bool(removed), "item_ids": removed}

    def set_lighting(self, *, preset: Any) -> dict[str, Any]:
        if preset not in ("day", "evening"):
            return {"ok": False, "error": "unknown_preset"}
        self.ops = [op for op in self.ops if op["op"] != "lighting.set"]
        self.ops.append({"op": "lighting.set", "preset": preset,
                         "summary": t("ar.assist.lighting", self.locale,
                                      preset=t(f"ar.assist.preset.{preset}", self.locale))})
        return {"ok": True, "preset": preset}

    # -- output --------------------------------------------------------------------------------
    def result_ops(self) -> list[dict[str, Any]]:
        out = []
        for op in self.ops:
            clean = {k: v for k, v in op.items() if not k.startswith("_")}
            clean["op_id"] = new_id()
            out.append(clean)
        return out

    def explanation(self) -> str:
        summaries = list(dict.fromkeys(op["summary"] for op in self.ops if op.get("summary")))
        if not summaries:
            return t("ar.assist.not_understood", self.locale)
        return t("ar.assist.explanation", self.locale, changes="; ".join(summaries))


# ---------------------------------------------------------------------------------------------
# rules (EN / ID)
# ---------------------------------------------------------------------------------------------
@dataclass
class Clause:
    text: str
    intent: str | None = None
    anchor_text: str | None = None
    item_text: str = ""


def split_clauses(text: str) -> list[str]:
    out: list[str] = []
    for part in _SPLIT_STRONG.split(fold(text)):
        part = part.strip(" ,.")
        if not part:
            continue
        out.extend(p.strip(" ,.") for p in _SPLIT_AND.split(part) if p.strip(" ,."))
    return out


def detect_intent(clause: str) -> str | None:
    has_preset = bool(_DAY_RE.search(clause) or _EVENING_RE.search(clause))
    if _REMOVE_RE.search(clause):
        return "remove"
    if _MOVE_RE.search(clause):
        return "move"
    if _FACE_RE.search(clause):
        return "face"
    if has_preset and not _ADD_RE.search(clause) and not _DEGREES_RE.search(clause) and (
        _LIGHT_CONTEXT_RE.search(clause) or len(clause.split()) <= 3
    ):
        return "lighting"
    if _ROTATE_RE.search(clause):
        return "rotate"
    if _ADD_RE.search(clause):
        return "add"
    if re.search(rf"\b(?:{_COUNT_WORD_RE}|\d+)\b", clause) or category_of(clause):
        return "add"
    return None


def category_of(text: str) -> str | None:
    folded = f" {fold(text)} "
    for term, category in _CATEGORY_PHRASES:
        if f" {term} " in folded:
            return category
    return None


def _remove_spans(text: str, *patterns: re.Pattern[str]) -> str:
    for pattern in patterns:
        text = pattern.sub(" ", text)
    return " ".join(text.split())


def parse_count(text: str) -> tuple[int | None, str]:
    """``(count, rest)`` from the first number / number word (``pairs``/``pasang`` double it)."""
    match = re.search(rf"\b(\d+|{_COUNT_WORD_RE})\b(\s+(?:pairs?\s+of|pasang)\b)?", text)
    if match is None:
        return None, text
    value = _number(match.group(1))
    if value is None:
        return None, text
    count = int(round(value)) * (2 if match.group(2) else 1)
    if match.group(1) in ("pair", "sepasang", "couple", "both"):
        count = 2
    rest = (text[: match.start()] + " " + text[match.end():]).strip()
    rest = re.sub(r"^\s*(?:of)\b", " ", rest)
    return max(1, count), " ".join(rest.split())


def parse_distance(text: str) -> tuple[float | None, str]:
    match = _DISTANCE_RE.search(text)
    if match is None:
        return None, text
    value = _number(match.group(1) or match.group(2))
    if value is None:
        return None, text
    unit = match.group(3)
    meters = value / 100.0 if unit.startswith(("c", "s")) else value
    return meters, (text[: match.start()] + " " + text[match.end():]).strip()


def _split_anchor(session: AssistSession, text: str) -> tuple[str, str | None]:
    """``(item phrase, anchor phrase)``: the anchor starts at the first place preposition whose following
    words name a place (standard anchor, labelled point or – after "next to"/"near"… – a scene item)."""
    for match in _PREPOSITION_RE.finditer(text):
        rest = text[match.end():].strip()
        if not rest:
            continue
        head = " ".join(rest.split()[:6])
        resolvable = classify_anchor(head) is not None or session.match_point(rest) is not None
        if not resolvable and _ITEM_ANCHOR_PREP_RE.fullmatch(match.group(0)):
            resolvable = bool(session.resolve_items(rest)[0])
        if resolvable:
            return text[: match.start()].strip(), text[match.start():].strip()
    return text, None


_ADD_FILLER_RE = re.compile(
    rf"\b(?:{_ADD_WORDS}|please|tolong|coba|can you|could you|i want|we need|let s|lets|saya mau|"
    r"mau|ingin|kita|we|also|juga|buah|unit|pcs|pieces?|set of|of)\b"
)


def run_rules(session: AssistSession, text: str) -> None:
    """Deterministic EN/ID interpretation of *text* into the session's editor functions."""
    clauses = [Clause(c, detect_intent(c)) for c in split_clauses(text)]
    previous: str | None = None
    for clause in clauses:
        if clause.intent is None and previous == "add" and category_of(clause.text):
            clause.intent = "add"
        previous = clause.intent or previous
    for clause in clauses:
        if clause.intent == "add":
            clause.item_text, clause.anchor_text = _split_anchor(session, clause.text)
    add_clauses = [c for c in clauses if c.intent == "add"]
    for index, clause in enumerate(add_clauses):
        if clause.anchor_text is None:
            following = next((c.anchor_text for c in add_clauses[index + 1:] if c.anchor_text), None)
            clause.anchor_text = following
    for clause in clauses:
        if clause.intent == "add":
            _rule_add(session, clause)
        elif clause.intent == "remove":
            _rule_remove(session, clause.text)
        elif clause.intent in ("move", "rotate", "face"):
            _rule_move(session, clause.text, clause.intent)
        elif clause.intent == "lighting":
            session.set_lighting(preset="evening" if _EVENING_RE.search(clause.text) else "day")


def _rule_add(session: AssistSession, clause: Clause) -> None:
    item_text = clause.item_text or clause.text
    offset, item_text = parse_distance(item_text)
    anchor_text = clause.anchor_text
    if anchor_text:
        anchor_offset, anchor_text = parse_distance(anchor_text)
        offset = offset if offset is not None else anchor_offset
    count, item_text = parse_count(item_text)
    category = category_of(item_text)
    query = " ".join(w for w in _ADD_FILLER_RE.sub(" ", item_text).split() if w not in _STOPWORDS)
    if not query and category is None:
        return
    if count is None:
        plural = any(w.endswith("s") and _singular(w) != w for w in query.split()) and normalize_locale(
            session.locale) == "en"
        count = 2 if plural else 1
    anchor_arg = None
    if anchor_text:
        if _ITEM_ANCHOR_PREP_RE.search(anchor_text) and not classify_anchor(anchor_text):
            anchor_arg = _ITEM_ANCHOR_PREP_RE.sub(" ", anchor_text)
        else:
            anchor_arg = anchor_text
    session.add_items(query=query or None, category=category, count=count, anchor=anchor_arg, offset_m=offset)


_SIDE_RE = re.compile(r"(?:\b(to the|towards? the|ke arah|ke)\s+)?\b(left|kiri|right|kanan)\b")


def side_direction(text: str) -> tuple[float, str]:
    """``(-1 | 0 | 1, text without the direction words)``.

    A side word is a *direction* after "to the" / "ke" / "towards the" or at the end of the clause ("move the
    arch left"); otherwise it qualifies the item ("the left flower stand", "standing bunga kiri") and stays.
    """
    stripped = " ".join(text.split())
    direction = 0.0
    spans: list[tuple[int, int]] = []
    for match in _SIDE_RE.finditer(stripped):
        if match.group(1) or match.end() == len(stripped):
            direction = -1.0 if match.group(2) in ("left", "kiri") else 1.0
            spans.append((match.start(), match.end()))
    for start, end in reversed(spans):
        stripped = stripped[:start] + " " + stripped[end:]
    return direction, " ".join(stripped.split())


def _strip_verbs(text: str) -> str:
    return _remove_spans(text, _REMOVE_RE, _MOVE_RE, _ROTATE_RE, _FACE_RE, _ADD_RE)


def _rule_remove(session: AssistSession, text: str) -> None:
    rest = _strip_verbs(text)
    for ref in _REF_SPLIT.split(rest):
        if ref.strip():
            session.remove_item(item_ref=ref)


def _rule_move(session: AssistSession, text: str, intent: str) -> None:
    face_text = None
    parts = _FACE_RE.split(text, maxsplit=1)
    if len(parts) == 2:
        text, tail = parts
        face_text = re.sub(r"^\s*(?:(?:to|towards?|the|ke|arah)\s+)+", " ", tail).strip() or None
    degrees = None
    match = _DEGREES_RE.search(text)
    if match:
        degrees = float(match.group(1).replace(",", "."))
        text = (text[: match.start()] + " " + text[match.end():]).strip()
    elif intent == "rotate" or _ROTATE_RE.search(text):
        degrees = 180.0 if _AROUND_RE.search(text) else 90.0
    if degrees is not None and _CLOCKWISE_RE.search(text) and not _COUNTER_RE.search(text):
        degrees = -abs(degrees)
    distance, text = parse_distance(text)
    side, text = side_direction(text)
    right = forward = 0.0
    moving = intent == "move"
    if moving:
        step = distance if distance is not None else DEFAULT_MOVE_M
        right = side * step
        if _FORWARD_RE.search(text):
            forward = step
        elif _BACK_RE.search(text):
            forward = -step
    elif degrees is not None and side and not (_CLOCKWISE_RE.search(text) or _COUNTER_RE.search(text)):
        degrees = abs(degrees) if side < 0 else -abs(degrees)  # turn left = counter-clockwise
    ref = _strip_verbs(text)
    ref = _remove_spans(ref, _FORWARD_RE, _BACK_RE, _CLOCKWISE_RE, _COUNTER_RE, _AROUND_RE, _QUARTER_RE)
    for single_ref in _REF_SPLIT.split(ref):
        if not single_ref.strip():
            continue
        if moving and not (right or forward) and degrees is None and face_text is None:
            session.warn("ar.assist.move_unclear", name=single_ref.strip()[:60])
            continue
        session.move_item(item_ref=single_ref, dx=right, dz=forward, rotate_deg=degrees, face=face_text)


# ---------------------------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------------------------
class AssistAnswer(BaseModel):
    """Final JSON answer of the model (the ops come from its function calls)."""

    explanation: str = Field(default="", max_length=2000)


_SYSTEM_PROMPT = (
    "You turn a decorator's placement request for an AR scene of an event venue into function calls.\n"
    "- Use only the functions. Never invent prices, availability or catalog items: describe the wanted item in "
    "add_items.query (any language) and/or add_items.category, the system finds it in the vendor catalog.\n"
    "- add_items.anchor: one of aisle_start, aisle_end, aisle, stage, entrance, center, the label of a named point "
    "or the name of an existing item. offset_m: optional distance in meters from the anchor.\n"
    "- move_item: item_ref = id, name or category of an existing item; dx = meters to the right (+) or left (-), "
    "dz = meters forward toward the stage (+) or back toward the entrance (-), as seen from the entrance looking "
    "at the stage; rotate_deg = counter-clockwise turn seen from above.\n"
    "- remove_item: item_ref of an existing item. set_lighting: preset day or evening.\n"
    "- Call one function per distinct change. Requests about people, faces or anything that is not decor "
    "placement get no function call.\n"
    "Finally answer with JSON {\"explanation\": \"...\"}: one or two short sentences in {language} that describe "
    "the proposed changes (they are proposals the user still has to apply)."
)


def _tools(session: AssistSession) -> list[ToolSpec]:
    categories = [c.value for c in ItemCategory]

    def add(args: dict[str, Any]) -> Any:
        query = args.get("query") if isinstance(args.get("query"), str) else None
        category = args.get("category") if isinstance(args.get("category"), str) else None
        anchor = args.get("anchor") if isinstance(args.get("anchor"), str) else None
        return session.add_items(query=query, category=category, count=args.get("count", 1), anchor=anchor,
                                 offset_m=args.get("offset_m"))

    def move(args: dict[str, Any]) -> Any:
        ref = args.get("item_ref") if isinstance(args.get("item_ref"), str) else None
        return session.move_item(item_ref=ref, dx=args.get("dx", 0.0), dz=args.get("dz", 0.0),
                                 rotate_deg=args.get("rotate_deg"))

    def remove(args: dict[str, Any]) -> Any:
        ref = args.get("item_ref") if isinstance(args.get("item_ref"), str) else None
        return session.remove_item(item_ref=ref)

    def lighting(args: dict[str, Any]) -> Any:
        return session.set_lighting(preset=args.get("preset"))

    return [
        ToolSpec(
            name="add_items",
            description="Propose adding catalog decor items at an anchor of the venue.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Words describing the item, e.g. 'white flower stand'"},
                    "category": {"type": "string", "enum": categories},
                    "count": {"type": "integer", "minimum": 1, "maximum": MAX_ADD_COUNT},
                    "anchor": {"type": "string"},
                    "offset_m": {"type": "number"},
                },
                "required": ["count", "anchor"],
            },
            fn=add,
        ),
        ToolSpec(
            name="move_item",
            description="Propose moving and/or rotating an existing item.",
            parameters={
                "type": "object",
                "properties": {
                    "item_ref": {"type": "string"},
                    "dx": {"type": "number"},
                    "dz": {"type": "number"},
                    "rotate_deg": {"type": "number"},
                },
                "required": ["item_ref"],
            },
            fn=move,
        ),
        ToolSpec(
            name="remove_item",
            description="Propose removing an existing item.",
            parameters={"type": "object", "properties": {"item_ref": {"type": "string"}}, "required": ["item_ref"]},
            fn=remove,
        ),
        ToolSpec(
            name="set_lighting",
            description="Propose switching the AR lighting preset.",
            parameters={"type": "object", "properties": {"preset": {"type": "string", "enum": ["day", "evening"]}},
                        "required": ["preset"]},
            fn=lighting,
        ),
    ]


def run_gemini(session: AssistSession, text: str) -> str:
    """Ask Gemini (function calling) → explanation; ops land in *session*. Raises ``LLMUnavailable``."""
    layout = session.layout
    assert layout is not None
    context = {
        "request": text,
        "items": [
            {"id": s.item.id, "name": s.name, "category": s.category, "position": s.position, "locked": s.item.locked}
            for s in session.items[:60]
        ],
        "named_points": [p.label for p in session.points][:30],
        "aisle": {"start": layout.start, "end": layout.end, "source": layout.source},
    }
    language = "Indonesian" if session.locale == "id" else "English"
    answer = get_gemini().generate_json(
        model="flash",
        system=_SYSTEM_PROMPT.replace("{language}", language),
        prompt=json.dumps(context, ensure_ascii=False),
        schema=AssistAnswer,
        tools=_tools(session),
        max_tool_rounds=4,
        org=session.org,
        temperature=0.1,
    )
    return answer.explanation.strip()


# ---------------------------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------------------------
def assist(db: Session, *, scene: Scene, event: Event, org: Organization | None, text: str,
           locale: str | None) -> dict[str, Any]:
    """Interpret *text* for *scene* → ``{ops, explanation, source, model, warnings, scene_id, revision}``."""
    loc = normalize_locale(locale)
    text = " ".join(str(text or "").split())[:MAX_TEXT_LENGTH]
    source, model, explanation = "rules", None, ""
    session: AssistSession | None = None
    if get_gemini().available(org):
        session = AssistSession.create(db, scene, event, org, loc)
        try:
            explanation = run_gemini(session, text)
            source, model = "gemini", get_settings().GEMINI_MODEL_FLASH
        except LLMUnavailable as exc:
            log.info("assist: Gemini unavailable (%s); using rules", exc.reason)
            session = None
        if session is not None and not session.ops:
            rules_session = AssistSession.create(db, scene, event, org, loc)
            run_rules(rules_session, text)
            if rules_session.ops:
                session, source, model, explanation = rules_session, "rules", None, ""
    if session is None:
        session = AssistSession.create(db, scene, event, org, loc)
        run_rules(session, text)
    if not explanation or (source == "gemini" and not session.ops and not explanation):
        explanation = session.explanation()
    return {
        "scene_id": scene.id,
        "revision": int(scene.revision or 0),
        "ops": session.result_ops(),
        "explanation": explanation,
        "source": source,
        "model": model,
        "warnings": session.warnings,
    }


__all__ = [
    "ANCHOR_KEYS",
    "CATEGORY_TERMS",
    "MAX_ADD_COUNT",
    "AssistSession",
    "Layout",
    "RoomBox",
    "assist",
    "build_layout",
    "category_of",
    "classify_anchor",
    "detect_intent",
    "facing_yaw",
    "fold",
    "parse_count",
    "parse_distance",
    "quat_mul",
    "room_from_twin",
    "run_gemini",
    "run_rules",
    "split_clauses",
    "yaw_quat",
]
