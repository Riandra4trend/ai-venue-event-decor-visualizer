"""Area names, unit labels and other display helpers shared by BOMs, quotes, proposals and setup guides.

BOM lines and checklist items store a raw ``area_label`` (a ShotType / ZoneLabel value such as ``"aisle"``,
an area name such as ``"tables"``, or free text typed for a photo such as ``"Pelaminan utama"``).
:func:`area_name` turns it into a localized display name; :func:`area_key` normalises it so that lines,
photos and placements of the same area can be matched (``"Meja tamu"``, ``"tables"``, ``"guest_tables"``
→ ``"guest_tables"``).
"""

from __future__ import annotations

import re
import unicodedata

from app.core.enums import ENUM_LABELS, enum_label
from app.core.i18n import t

#: Area names that are neither ShotType nor ZoneLabel values.
_EXTRA_AREAS = {
    "tables": "quotes.area.tables",
    "general": "quotes.area.general",
    "manual": "quotes.area.manual",
    "venue3d": "quotes.area.venue3d",
}

#: Normalised aliases → canonical area key.
_AREA_ALIASES = {
    "table": "guest_tables",
    "tables": "guest_tables",
    "guest_table": "guest_tables",
    "guest_tables": "guest_tables",
    "meja": "guest_tables",
    "meja_tamu": "guest_tables",
    "chair": "seating",
    "chairs": "seating",
    "kursi": "seating",
    "seating": "seating",
    "door": "entrance",
    "gate": "entrance",
    "pintu": "entrance",
    "pintu_masuk": "entrance",
    "entrance": "entrance",
    "plafon": "ceiling",
    "langit_langit": "ceiling",
    "panggung": "stage",
    "lorong": "aisle",
    "photobooth": "photo_booth",
    "registrasi": "registration",
    "meja_penerima_tamu": "registration",
    "umum": "general",
    "": "general",
}

_NON_WORD = re.compile(r"[^a-z0-9]+")


def _slug(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return _NON_WORD.sub("_", folded).strip("_")


def area_key(label: str | None) -> str:
    """Canonical matching key of an area label (``None``/empty → ``"general"``)."""
    slug = _slug(label or "")
    return _AREA_ALIASES.get(slug, slug or "general")


def area_name(label: str | None, locale: str) -> str:
    """Localized display name of an area label (free text is returned unchanged)."""
    raw = (label or "").strip()
    if not raw:
        return t("quotes.area.general", locale)
    if raw in ENUM_LABELS["ShotType"]:
        return enum_label("ShotType", raw, locale)
    if raw in ENUM_LABELS["ZoneLabel"]:
        return enum_label("ZoneLabel", raw, locale)
    if raw in _EXTRA_AREAS:
        return t(_EXTRA_AREAS[raw], locale)
    return raw


def zone_name(label: str | None, locale: str) -> str:
    """Lower-case zone name for inline phrases ("near the aisle" / "dekat aisle")."""
    raw = (label or "").strip()
    if raw in ENUM_LABELS["ZoneLabel"]:
        name = enum_label("ZoneLabel", raw, locale)
    else:
        name = area_name(raw, locale)
    return name[:1].lower() + name[1:] if name and not name[:2].isupper() else name


def unit_label(unit: str | None, locale: str) -> str:
    """``"stem"`` → ``"tangkai"`` (id) / ``"stem"`` (en)."""
    if unit and unit in ENUM_LABELS["Unit"]:
        return enum_label("Unit", unit, locale)
    return unit or ""


def density_label(density: str, locale: str) -> str:
    key = f"bom.density.{density}"
    text = t(key, locale)
    return density if text == key else text


def join_names(names: list[str], locale: str, *, limit: int = 6) -> str:
    """``["a", "b", "c"]`` → ``"a, b and c"`` / ``"a, b dan c"`` (at most *limit* names)."""
    items = [n for n in dict.fromkeys(n.strip() for n in names if n and n.strip())][:limit]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} {t('proposal.and', locale)} {items[-1]}"


__all__ = ["area_key", "area_name", "density_label", "join_names", "unit_label", "zone_name"]
