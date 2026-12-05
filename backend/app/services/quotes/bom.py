"""Bill of materials (ARCHITECTURE §5.4, DV-FR-60/62). Quantities and prices are computed by code only.

Inputs (stored in ``BillOfMaterials.inputs``):

* ``guest_count``; ``tables = table_count_override ?? layout.table_count ?? ceil(guest_count / seats_per_table)``;
  ``chairs = ceil(guest_count · (1 + chair_buffer_pct / 100))`` (organization setting);
* ``aisle_length_m``: scene measurements → longest aisle zone (``length_m`` / ``depth_m``) of the venue's
  photos → documented default (warning);
* ``ceiling_area_m2``: scene measurements → largest ceiling zone ``area_m2`` → venue ``floor_area_m2`` (or
  ``width_m × length_m``) → guests × 1.5 m² estimate → documented default (warnings);
* ``density``: an explicit (non-default) scene density → the densest flower of the design brief → the scene
  value / ``medium``.

Lines:

* placed items (``PlacedItem`` rows of the scene): ``per_placement`` and ``per_arrangement_stems`` items are
  grouped by item + variant + area (the photo's area label / the 3D zone); every other rule gives one
  event-wide line per item + variant;
* items referenced by the design but not placed (catalog items of the scene's elements, of the brief's
  zone elements and of the brief's ``catalog_matches``) are computed with their own rule (``per_placement`` falls
  back to the match's ``quantity_hint``, else 1);
* concept items are excluded (not buildable); deleted items are skipped; archived and zero-price items are
  kept with a warning;
* every line stores ``basis = {inputs, formula: {en, id}, source, …}`` so quantities can be audited against
  the checklist actuals (±10 % goal); units counted in pieces are rounded up to whole units;
* ``stock_warning`` when the total quantity of a stock pool exceeds its stock (variant stock overrides item
  stock; a variant without its own stock shares the item's stock).
"""

from __future__ import annotations

import copy
import logging
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext
from app.core.enums import ENUM_LABELS, QuantityRule, SceneStatus, Unit
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.i18n import t
from app.core.timeutil import to_iso, utcnow
from app.db.models import (
    BillOfMaterials,
    BomLine,
    CatalogItem,
    CatalogVariant,
    DesignBrief,
    Event,
    Organization,
    PlacedItem,
    Scene,
    Venue,
    VenuePhoto,
    Zone,
)
from app.schemas.common import OrgSettings
from app.services.access import get_scene_or_404, venue_access_level, visible_photos_query
from app.services.quotes import constants as C
from app.services.quotes.labels import area_key, density_label, unit_label
from app.services.quotes.money import (
    ceil_int,
    ceil_to_step,
    format_number,
    line_total,
    round2,
    to_decimal,
)

log = logging.getLogger(__name__)

#: ``display_name`` is ``"<item> (<variant>)"``; lines stored by earlier versions used the legacy separator.
VARIANT_OPEN = " ("
VARIANT_CLOSE = ")"
LEGACY_VARIANT_SEPARATOR = " \u2014 "

_RULES = set(QuantityRule.values())
_UNITS = set(Unit.values())
_GROUPED_BY_AREA = {QuantityRule.per_placement.value, QuantityRule.per_arrangement_stems.value}
_GUEST_RULES = {QuantityRule.per_guest.value, QuantityRule.per_table.value, QuantityRule.per_chair.value}
_KNOWN_AREAS = set(ENUM_LABELS["ShotType"]) | set(ENUM_LABELS["ZoneLabel"]) | {"tables", "general"}
_DEFAULT_AREA_BY_RULE = {
    QuantityRule.per_table.value: "tables",
    QuantityRule.per_chair.value: "chair",
    QuantityRule.per_meter_aisle.value: "aisle",
    QuantityRule.per_m2_ceiling.value: "ceiling",
}


# ---------------------------------------------------------------------------------------------
# small parsing helpers
# ---------------------------------------------------------------------------------------------
def _num(value: Any) -> float | None:
    """Positive finite float or ``None``."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) and f > 0 else None


def _param(params: dict[str, Any], key: str, default: Any, *, allow_zero: bool = False) -> Decimal:
    """``quantity_params[key]`` as a Decimal (invalid / missing / negative → *default*)."""
    raw = params.get(key)
    if raw is None or isinstance(raw, bool):
        return to_decimal(default)
    try:
        value = to_decimal(raw)
    except ValueError:
        return to_decimal(default)
    if not value.is_finite() or value < 0 or (value == 0 and not allow_zero):
        return to_decimal(default)
    return value


def _opt_param(params: dict[str, Any], key: str) -> Decimal | None:
    raw = params.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = to_decimal(raw)
    except ValueError:
        return None
    return value if value.is_finite() and value > 0 else None


def _rule_of(item: CatalogItem) -> str:
    rule = str(item.quantity_rule or "")
    return rule if rule in _RULES else QuantityRule.per_placement.value


def _unit_of(item: CatalogItem) -> str:
    unit = str(item.unit or "")
    return unit if unit in _UNITS else Unit.pcs.value


def _params_of(item: CatalogItem) -> dict[str, Any]:
    return copy.deepcopy(item.quantity_params) if isinstance(item.quantity_params, dict) else {}


def display_name(item: CatalogItem | None, variant: CatalogVariant | None, fallback: str = "") -> str:
    """``"Red Rose Arch (Merah)"``."""
    if item is None:
        return fallback
    if variant is None or not variant.name:
        return item.name
    return f"{item.name}{VARIANT_OPEN}{variant.name}{VARIANT_CLOSE}"


def item_name_of(description: str, variant_id: str | None) -> str:
    """The item part of a :func:`display_name` (also reads lines stored with the older separator)."""
    if variant_id is None:
        return description
    if LEGACY_VARIANT_SEPARATOR in description:
        return description.split(LEGACY_VARIANT_SEPARATOR)[0]
    if description.endswith(VARIANT_CLOSE) and VARIANT_OPEN in description:
        return description.rsplit(VARIANT_OPEN, 1)[0]
    return description


def _pool_key(item_id: str | None, variant: CatalogVariant | None) -> tuple[str | None, str | None]:
    """Stock pool: a variant with its own stock is a pool of its own; others share the item's stock."""
    if variant is not None and variant.stock_qty is not None:
        return item_id, variant.id
    return item_id, None


def _pool_stock(item: CatalogItem, variant: CatalogVariant | None) -> int | None:
    if variant is not None and variant.stock_qty is not None:
        return int(variant.stock_qty)
    return int(item.stock_qty) if item.stock_qty is not None else None


def _unit_price(item: CatalogItem, variant: CatalogVariant | None) -> int:
    if variant is not None and variant.unit_price is not None:
        return max(0, int(variant.unit_price))
    return max(0, int(item.unit_price or 0))


def _warning(code: str, item_id: str | None = None, **params: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "params": params}
    if item_id:
        out["item_id"] = item_id
    return out


# ---------------------------------------------------------------------------------------------
# scene resolution
# ---------------------------------------------------------------------------------------------
def resolve_scene(
    db: Session, ctx: OrgContext, event: Event, scene_id: str | None, *, missing_code: str = "bom.no_approved_scene"
) -> Scene:
    """The given scene (must belong to *event*) or the event's approved scene (409 *missing_code*)."""
    if scene_id:
        scene = get_scene_or_404(db, ctx, scene_id)
        if scene.event_id != event.id:
            raise ValidationFailed("bom.scene_not_in_event", details={"scene_id": scene_id})
        return scene
    if event.approved_scene_id:
        scene = db.get(Scene, event.approved_scene_id)
        if scene is not None and scene.event_id == event.id and scene.deleted_at is None:
            return scene
    approved = db.scalars(
        select(Scene)
        .where(Scene.event_id == event.id, Scene.deleted_at.is_(None), Scene.status == SceneStatus.approved.value)
        .order_by(Scene.updated_at.desc(), Scene.id)
    ).all()
    if len(approved) == 1:
        return approved[0]
    raise Conflict(missing_code)


def load_brief(db: Session, org_id: str, scene: Scene) -> tuple[DesignBrief | None, dict[str, Any]]:
    """The scene's design brief (same organization) and its structured content (``{}`` when none)."""
    if not scene.brief_id:
        return None, {}
    brief = db.get(DesignBrief, scene.brief_id)
    if brief is None or brief.org_id != org_id:
        return None, {}
    structured = brief.structured if isinstance(brief.structured, dict) else {}
    return brief, structured


# ---------------------------------------------------------------------------------------------
# inputs (§5.4)
# ---------------------------------------------------------------------------------------------
def _venue_zones(db: Session, org_id: str, venue: Venue | None, labels: tuple[str, ...]) -> list[Zone]:
    if venue is None or venue_access_level(db, org_id, venue) is None:
        return []
    photo_ids = [p.id for p in db.scalars(visible_photos_query(org_id, venue))]
    if not photo_ids:
        return []
    return list(
        db.scalars(select(Zone).where(Zone.photo_id.in_(photo_ids), Zone.label.in_(labels)).order_by(Zone.created_at))
    )


def _zone_measure(zone: Zone, keys: tuple[str, ...]) -> tuple[float | None, float | None]:
    size = zone.size if isinstance(zone.size, dict) else {}
    for key in keys:
        value = _num(size.get(key))
        if value is not None:
            conf = size.get("confidence", zone.confidence)
            try:
                confidence = float(conf) if conf is not None else None
            except (TypeError, ValueError):
                confidence = None
            return value, confidence
    return None, None


def brief_density(structured: dict[str, Any]) -> str | None:
    """Densest flower density of the brief (``low`` < ``medium`` < ``high``)."""
    best: str | None = None
    for flower in structured.get("flowers") or []:
        if not isinstance(flower, dict):
            continue
        density = str(flower.get("density") or "").strip().lower()
        if density in C.DENSITY_ORDER and (best is None or C.DENSITY_ORDER.index(density) > C.DENSITY_ORDER.index(best)):
            best = density
    return best


def compute_inputs(
    db: Session,
    org: Organization,
    event: Event,
    scene: Scene,
    brief: DesignBrief | None,
    structured: dict[str, Any],
) -> dict[str, Any]:
    """Every §5.4 input with its source (``override``/``layout``/``guests``, ``scene``/``zone``/``venue``/…)."""
    settings = OrgSettings.from_stored(org.settings)
    guest_count = max(0, int(event.guest_count or 0))
    seats = int(event.seats_per_table or 0)
    if seats <= 0:
        seats = int(settings.seats_per_table_default)
    layout = event.layout if isinstance(event.layout, dict) else {}
    layout_count = layout.get("table_count")
    if event.table_count_override is not None and int(event.table_count_override) >= 0:
        tables, tables_source = int(event.table_count_override), "override"
    elif isinstance(layout_count, (int, float)) and not isinstance(layout_count, bool) and layout_count >= 0:
        tables, tables_source = int(layout_count), "layout"
    elif isinstance(layout.get("tables"), list) and layout["tables"]:
        tables, tables_source = len(layout["tables"]), "layout"
    else:
        tables, tables_source = -(-guest_count // seats), "guests"
    buffer_pct = float(settings.chair_buffer_pct)
    chairs = ceil_int(Decimal(guest_count) * (1 + to_decimal(buffer_pct) / 100))

    data = scene.data if isinstance(scene.data, dict) else {}
    measurements = data.get("measurements") if isinstance(data.get("measurements"), dict) else {}
    venue = db.get(Venue, event.venue_id)

    zones: list[Zone] | None = None

    def venue_zones() -> list[Zone]:
        nonlocal zones
        if zones is None:
            zones = _venue_zones(db, org.id, venue, ("aisle", "ceiling"))
        return zones

    # aisle length
    aisle_conf: float | None = None
    aisle = _num(measurements.get("aisle_length_m"))
    aisle_source = "scene"
    if aisle is None:
        best: tuple[float, float | None] | None = None
        for zone in venue_zones():
            if zone.label != "aisle":
                continue
            value, conf = _zone_measure(zone, ("length_m", "depth_m"))
            if value is not None and (best is None or value > best[0]):
                best = (value, conf)
        if best is not None:
            aisle, aisle_conf, aisle_source = best[0], best[1], "zone"
        else:
            aisle, aisle_source = C.DEFAULT_AISLE_LENGTH_M, "default"

    # ceiling area
    ceiling_conf: float | None = None
    ceiling = _num(measurements.get("ceiling_area_m2"))
    ceiling_source = "scene"
    if ceiling is None:
        best = None
        for zone in venue_zones():
            if zone.label != "ceiling":
                continue
            value, conf = _zone_measure(zone, ("area_m2",))
            if value is not None and (best is None or value > best[0]):
                best = (value, conf)
        dims = venue.dimensions if venue is not None and isinstance(venue.dimensions, dict) else {}
        if best is not None:
            ceiling, ceiling_conf, ceiling_source = best[0], best[1], "zone"
        elif _num(dims.get("floor_area_m2")) is not None:
            ceiling, ceiling_source = _num(dims.get("floor_area_m2")), "venue"
        elif _num(dims.get("width_m")) is not None and _num(dims.get("length_m")) is not None:
            ceiling = round2(to_decimal(_num(dims["width_m"])) * to_decimal(_num(dims["length_m"])))
            ceiling_source = "venue"
        elif guest_count > 0:
            ceiling = round2(Decimal(guest_count) * to_decimal(C.CEILING_M2_PER_GUEST))
            ceiling_source = "guests"
        else:
            ceiling, ceiling_source = C.DEFAULT_CEILING_AREA_M2, "default"

    # flower density
    scene_density = str(measurements.get("density") or "").strip().lower()
    scene_density = scene_density if scene_density in C.DENSITY_ORDER else ""
    from_brief = brief_density(structured)
    if scene_density and scene_density != C.DEFAULT_DENSITY:
        density, density_source = scene_density, "scene"
    elif from_brief:
        density, density_source = from_brief, "brief"
    elif scene_density:
        density, density_source = scene_density, "scene"
    else:
        density, density_source = C.DEFAULT_DENSITY, "default"

    return {
        "guest_count": guest_count,
        "seats_per_table": seats,
        "tables": int(tables),
        "tables_source": tables_source,
        "chair_buffer_pct": buffer_pct,
        "chairs": int(chairs),
        "aisle_length_m": round2(aisle),
        "aisle_length_source": aisle_source,
        "aisle_length_confidence": aisle_conf,
        "ceiling_area_m2": round2(ceiling),
        "ceiling_area_source": ceiling_source,
        "ceiling_area_confidence": ceiling_conf,
        "density": density,
        "density_source": density_source,
        "scene_revision": int(scene.revision or 0),
        "brief_id": brief.id if brief is not None else None,
        "theme_id": scene.theme_id,
        "computed_at": to_iso(utcnow()),
    }


# ---------------------------------------------------------------------------------------------
# lines (§5.4)
# ---------------------------------------------------------------------------------------------
@dataclass
class _Group:
    item: CatalogItem
    variant: CatalogVariant | None
    area: str
    source: str  # placement | scene_element | brief_zone | catalog_match
    order: int
    placements: list[PlacedItem] = field(default_factory=list)
    views: set[str] = field(default_factory=set)
    hint: Decimal | None = None


@dataclass
class LineSpec:
    """A computed BOM line before it is stored."""

    catalog_item_id: str
    variant_id: str | None
    description: str
    area_label: str
    unit: str
    quantity: float
    quantity_rule: str
    basis: dict[str, Any]
    unit_price: int
    pricing_mode: str | None
    line_total: int
    stock_qty_snapshot: int | None
    stock_warning: bool
    pool: tuple[str | None, str | None]
    order: tuple[int, int]


def _localize_params(params: dict[str, Any], loc: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in params.items():
        if isinstance(value, dict) and set(value) >= {"en", "id"}:
            out[key] = value[loc]
        elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            out[key] = format_number(value, loc)
        else:
            out[key] = value
    return out


def formula_text(key: str, params: dict[str, Any], result: Any, unit: str, *, rounded: bool = False) -> dict[str, str]:
    """``{"en": ..., "id": ...}`` formula of a line (numbers formatted per language)."""
    out: dict[str, str] = {}
    for loc in ("en", "id"):
        text = t(key, loc, **_localize_params(params, loc), result=format_number(result, loc), unit=unit_label(unit, loc))
        if rounded:
            text = t("bom.formula.rounded_up", loc, formula=text)
        out[loc] = text
    return out


def _both(key: str) -> dict[str, str]:
    return {"en": t(key, "en"), "id": t(key, "id")}


def _jsonable_inputs(values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, Decimal):
            out[key] = int(value) if value == value.to_integral_value() else float(value)
        else:
            out[key] = value
    return out


def _quantity_for(
    rule: str,
    group: _Group,
    inputs: dict[str, Any],
    params: dict[str, Any],
    computed_by_item: dict[str, Decimal],
) -> tuple[Decimal, dict[str, Any], str, dict[str, Any]]:
    """Raw quantity, basis inputs, formula key and formula params for one group."""
    guests = int(inputs["guest_count"])
    if rule == QuantityRule.per_placement.value:
        if group.placements:
            count = sum(max(0, int(p.quantity or 0)) for p in group.placements)
            return Decimal(count), {"placements": count}, "bom.formula.per_placement", {"count": count}
        if group.hint is not None:
            return group.hint, {"quantity_hint": group.hint}, "bom.formula.per_placement_hint", {}
        return Decimal(1), {}, "bom.formula.per_placement_default", {}
    if rule == QuantityRule.per_event.value:
        qty = _param(params, "qty", 1)
        return qty, {"qty": qty}, "bom.formula.per_event", {"qty": qty}
    if rule == QuantityRule.per_table.value:
        per = _param(params, "per_table", 1)
        tables = int(inputs["tables"])
        return (
            Decimal(tables) * per,
            {"tables": tables, "tables_source": inputs["tables_source"], "per_table": per},
            "bom.formula.per_table",
            {"tables": tables, "per_table": per},
        )
    if rule == QuantityRule.per_chair.value:
        per = _param(params, "per_chair", 1)
        chairs = int(inputs["chairs"])
        return (
            Decimal(chairs) * per,
            {"chairs": chairs, "guest_count": guests, "chair_buffer_pct": inputs["chair_buffer_pct"], "per_chair": per},
            "bom.formula.per_chair",
            {"chairs": chairs, "guests": guests, "buffer": inputs["chair_buffer_pct"], "per_chair": per},
        )
    if rule == QuantityRule.per_guest.value:
        per = _param(params, "per_guest", 1)
        return (
            Decimal(guests) * per,
            {"guest_count": guests, "per_guest": per},
            "bom.formula.per_guest",
            {"guests": guests, "per_guest": per},
        )
    if rule == QuantityRule.per_meter_aisle.value:
        allowance = _param(params, "allowance_m", C.DEFAULT_AISLE_ALLOWANCE_M, allow_zero=True)
        aisle = to_decimal(inputs["aisle_length_m"])
        qty = ceil_to_step(aisle + allowance, C.LENGTH_STEP_M)
        return (
            qty,
            {"aisle_length_m": aisle, "aisle_length_source": inputs["aisle_length_source"], "allowance_m": allowance},
            "bom.formula.per_meter_aisle",
            {"aisle": aisle, "allowance": allowance},
        )
    if rule == QuantityRule.per_m2_ceiling.value:
        factor = _param(params, "factor_m_per_m2", C.DEFAULT_CEILING_FACTOR_M_PER_M2)
        area = to_decimal(inputs["ceiling_area_m2"])
        qty = ceil_to_step(area * factor, C.LENGTH_STEP_M)
        return (
            qty,
            {"ceiling_area_m2": area, "ceiling_area_source": inputs["ceiling_area_source"], "factor_m_per_m2": factor},
            "bom.formula.per_m2_ceiling",
            {"area": area, "factor": factor},
        )
    # per_arrangement_stems
    size_raw = str(params.get("size") or C.DEFAULT_ARRANGEMENT_SIZE).strip().upper()[:1]
    size = size_raw if size_raw in C.STEMS_PER_ARRANGEMENT else C.DEFAULT_ARRANGEMENT_SIZE
    stems = _opt_param(params, "stems_per_arrangement") or Decimal(C.STEMS_PER_ARRANGEMENT[size])
    density = str(inputs["density"])
    mult = to_decimal(C.DENSITY_MULTIPLIER.get(density, "1.0"))
    explicit = _opt_param(params, "arrangements")
    linked = params.get("linked_item_ids") or params.get("linked_item_id") or []
    if isinstance(linked, str):
        linked_ids = [linked]
    elif isinstance(linked, list):
        linked_ids = [x for x in linked if isinstance(x, str)]
    else:
        linked_ids = []
    linked_total = sum((computed_by_item.get(i, Decimal(0)) for i in linked_ids), Decimal(0))
    if explicit is not None:
        arrangements, source = explicit, "explicit"
    elif linked_total > 0:
        arrangements, source = linked_total, "linked"
    elif group.placements:
        arrangements, source = Decimal(sum(max(0, int(p.quantity or 0)) for p in group.placements)), "placements"
    elif str(params.get("per") or "").strip().lower() in ("table", "tables") or area_key(group.area) == "guest_tables":
        arrangements, source = Decimal(int(inputs["tables"])), "tables"
    elif group.hint is not None:
        arrangements, source = group.hint, "hint"
    else:
        arrangements, source = Decimal(1), "default"
    qty = arrangements * stems * mult
    return (
        qty,
        {
            "arrangements": arrangements,
            "arrangements_source": source,
            "size": size,
            "stems_per_arrangement": stems,
            "density": density,
            "density_source": inputs["density_source"],
            "density_multiplier": mult,
            **({"linked_item_ids": linked_ids} if linked_ids else {}),
        },
        "bom.formula.per_arrangement_stems",
        {
            "arrangements": arrangements,
            "arrangements_source": _both(f"bom.arrangements.{source}"),
            "stems": stems,
            "size": size,
            "density": {"en": density_label(density, "en"), "id": density_label(density, "id")},
            "mult": mult,
        },
    )


def _placement_area(
    placement: PlacedItem,
    item: CatalogItem,
    photos: dict[str, VenuePhoto],
    zones: dict[str, Zone],
) -> tuple[str, str]:
    """``(area_label, view)`` of a placement; view = ``photo:<id>`` or ``venue3d``."""
    if placement.space == "photo" and placement.photo_id:
        photo = photos.get(placement.photo_id)
        if photo is not None:
            label = (photo.area_label or "").strip() or photo.shot_type or "general"
        else:
            label = "general"
        return label[:120], f"photo:{placement.photo_id}"
    zone = zones.get(placement.zone_id) if placement.zone_id else None
    if zone is not None:
        return zone.label, "venue3d"
    anchor = (placement.anchor or "").strip()
    if anchor in _KNOWN_AREAS:
        return anchor, "venue3d"
    suitable = [z for z in (item.suitable_zones or []) if isinstance(z, str) and z.strip()]
    return (suitable[0].strip()[:120] if suitable else "general"), "venue3d"


def _default_area(item: CatalogItem, rule: str, zone: Any) -> str:
    if isinstance(zone, str) and zone.strip():
        return zone.strip()[:120]
    suitable = [z for z in (item.suitable_zones or []) if isinstance(z, str) and z.strip()]
    if suitable:
        return suitable[0].strip()[:120]
    return _DEFAULT_AREA_BY_RULE.get(rule, "general")


def _design_references(scene: Scene, structured: dict[str, Any]) -> list[tuple[str, str | None, str | None, str, Decimal | None]]:
    """Catalog items referenced by the design: ``(item_id, variant_id, zone, source, quantity_hint)``."""
    refs: list[tuple[str, str | None, str | None, str, Decimal | None]] = []

    def elements_refs(elements_by_zone: Any, source: str, nested: bool) -> None:
        if not isinstance(elements_by_zone, dict):
            return
        for zone, value in elements_by_zone.items():
            elements = value.get("elements") if nested and isinstance(value, dict) else value
            if not isinstance(elements, list):
                continue
            for element in elements:
                if not isinstance(element, dict):
                    continue
                for item_id in element.get("catalog_item_ids") or []:
                    if isinstance(item_id, str) and item_id:
                        refs.append((item_id, None, str(zone), source, None))

    data = scene.data if isinstance(scene.data, dict) else {}
    elements_refs(data.get("elements"), "scene_element", False)
    elements_refs(structured.get("zones"), "brief_zone", True)
    for match in structured.get("catalog_matches") or []:
        if not isinstance(match, dict) or not isinstance(match.get("item_id"), str):
            continue
        hint = _num(match.get("quantity_hint"))
        variant_id = match.get("variant_id") if isinstance(match.get("variant_id"), str) else None
        zone = match.get("zone") if isinstance(match.get("zone"), str) else None
        refs.append((match["item_id"], variant_id, zone, "catalog_match", to_decimal(hint) if hint else None))
    return refs


def compute_lines(
    db: Session,
    org: Organization,
    scene: Scene,
    inputs: dict[str, Any],
    structured: dict[str, Any],
) -> tuple[list[LineSpec], list[dict[str, Any]]]:
    """All BOM lines of *scene* plus the BOM warnings (see module docs)."""
    warnings: list[dict[str, Any]] = []
    warned: set[tuple[str, str]] = set()

    def warn_once(code: str, item_id: str, **params: Any) -> None:
        if (code, item_id) not in warned:
            warned.add((code, item_id))
            warnings.append(_warning(code, item_id, **params))

    placements = list(
        db.scalars(
            select(PlacedItem)
            .where(PlacedItem.scene_id == scene.id)
            .order_by(PlacedItem.sort_order, PlacedItem.created_at, PlacedItem.id)
        )
    )
    refs = _design_references(scene, structured)
    item_ids = {p.catalog_item_id for p in placements} | {r[0] for r in refs}
    items = {i.id: i for i in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(item_ids)))} if item_ids else {}
    variants = (
        {v.id: v for v in db.scalars(select(CatalogVariant).where(CatalogVariant.item_id.in_(list(items))))}
        if items
        else {}
    )
    photo_ids = {p.photo_id for p in placements if p.photo_id}
    photos = {p.id: p for p in db.scalars(select(VenuePhoto).where(VenuePhoto.id.in_(photo_ids)))} if photo_ids else {}
    zone_ids = {p.zone_id for p in placements if p.zone_id}
    zones = {z.id: z for z in db.scalars(select(Zone).where(Zone.id.in_(zone_ids)))} if zone_ids else {}

    def usable(item_id: str) -> CatalogItem | None:
        item = items.get(item_id)
        if item is None or item.org_id != org.id or item.deleted_at is not None:
            name = item.name if item is not None and item.org_id == org.id else item_id[:8]
            warn_once("bom.warning.item_unavailable", item_id, name=name)
            return None
        if item.is_concept:
            warn_once("bom.warning.concept_excluded", item_id, name=item.name)
            return None
        return item

    def variant_of(item: CatalogItem, variant_id: str | None) -> CatalogVariant | None:
        variant = variants.get(variant_id) if variant_id else None
        return variant if variant is not None and variant.item_id == item.id else None

    groups: OrderedDict[tuple[Any, ...], _Group] = OrderedDict()
    views_by_item: dict[str, set[str]] = defaultdict(set)
    variants_by_item: dict[str, set[str | None]] = defaultdict(set)
    placed_ids: set[str] = set()
    for placement in placements:
        placed_ids.add(placement.catalog_item_id)
        item = usable(placement.catalog_item_id)
        if item is None:
            continue
        variant = variant_of(item, placement.variant_id)
        rule = _rule_of(item)
        area, view = _placement_area(placement, item, photos, zones)
        variant_id = variant.id if variant is not None else None
        key: tuple[Any, ...] = (
            (item.id, variant_id, area_key(area)) if rule in _GROUPED_BY_AREA else (item.id, variant_id)
        )
        group = groups.get(key)
        if group is None:
            group = groups[key] = _Group(item=item, variant=variant, area=area, source="placement", order=len(groups))
        group.placements.append(placement)
        group.views.add(view)
        views_by_item[item.id].add(view)
        variants_by_item[item.id].add(variant_id)

    for item_id, views in views_by_item.items():
        item = items[item_id]
        if len(views) > 1 and _rule_of(item) in _GROUPED_BY_AREA:
            warn_once("bom.warning.multiple_views", item_id, name=item.name, views=len(views))
    for item_id, variant_ids in variants_by_item.items():
        item = items[item_id]
        if len(variant_ids) > 1 and _rule_of(item) not in _GROUPED_BY_AREA:
            warn_once("bom.warning.multiple_variants", item_id, name=item.name, variants=len(variant_ids))

    extra: OrderedDict[str, _Group] = OrderedDict()
    for item_id, variant_id, zone, source, hint in refs:
        if item_id in placed_ids:
            continue
        existing = extra.get(item_id)
        if existing is not None:
            if existing.variant is None and variant_id:
                existing.variant = variant_of(existing.item, variant_id)
            if existing.hint is None and hint is not None:
                existing.hint = hint
            continue
        item = usable(item_id)
        if item is None:
            placed_ids.add(item_id)  # warned once; never retried
            continue
        extra[item_id] = _Group(
            item=item,
            variant=variant_of(item, variant_id),
            area=_default_area(item, _rule_of(item), zone),
            source=source,
            order=len(groups) + len(extra),
            hint=hint,
        )

    all_groups = list(groups.values()) + list(extra.values())
    # stems lines may link to other items' quantities: compute them last
    ordered = [g for g in all_groups if _rule_of(g.item) != QuantityRule.per_arrangement_stems.value] + [
        g for g in all_groups if _rule_of(g.item) == QuantityRule.per_arrangement_stems.value
    ]
    computed_by_item: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    specs: list[LineSpec] = []
    area_order: dict[str, int] = {}
    for group in all_groups:
        area_order.setdefault(area_key(group.area), len(area_order))
    used_rules: set[str] = set()
    for group in ordered:
        item, variant = group.item, group.variant
        rule = _rule_of(item)
        unit = _unit_of(item)
        params = _params_of(item)
        raw, basis_inputs, formula_key, formula_params = _quantity_for(rule, group, inputs, params, computed_by_item)
        raw = max(Decimal(0), raw)
        if unit in C.DISCRETE_UNITS:
            quantity = float(ceil_int(raw))
            rounded = Decimal(str(quantity)) != raw
        else:
            quantity = round2(raw)
            rounded = False
        computed_by_item[item.id] += to_decimal(quantity)
        used_rules.add(rule)
        price = _unit_price(item, variant)
        basis: dict[str, Any] = {
            "source": group.source,
            "rule": rule,
            "inputs": _jsonable_inputs(basis_inputs),
            "params": params,
            "formula": formula_text(formula_key, formula_params, quantity, unit, rounded=rounded),
            "stock_pool": list(_pool_key(item.id, variant)),
        }
        if group.placements:
            basis["placement_ids"] = [p.id for p in group.placements]
            basis["views"] = sorted(group.views)
        specs.append(
            LineSpec(
                catalog_item_id=item.id,
                variant_id=variant.id if variant is not None else None,
                description=display_name(item, variant),
                area_label=group.area,
                unit=unit,
                quantity=quantity,
                quantity_rule=rule,
                basis=basis,
                unit_price=price,
                pricing_mode=item.pricing_mode,
                line_total=line_total(quantity, price),
                stock_qty_snapshot=_pool_stock(item, variant),
                stock_warning=False,
                pool=_pool_key(item.id, variant),
                order=(area_order[area_key(group.area)], group.order),
            )
        )
        if item.status == "archived":
            warn_once("bom.warning.item_archived", item.id, name=item.name)
        if price == 0:
            warn_once("bom.warning.zero_price", item.id, name=display_name(item, variant))
    specs.sort(key=lambda s: s.order)

    # stock pools (variant stock overrides item stock)
    pool_totals: dict[tuple[str | None, str | None], Decimal] = defaultdict(lambda: Decimal(0))
    for spec in specs:
        pool_totals[spec.pool] += to_decimal(spec.quantity)
    for spec in specs:
        if spec.stock_qty_snapshot is not None and pool_totals[spec.pool] > spec.stock_qty_snapshot:
            spec.stock_warning = True
    warnings.extend(_stock_warnings_for(specs_as_rows=[(s.pool, s.catalog_item_id, s.variant_id, s.description,
                                                         s.quantity, s.stock_qty_snapshot) for s in specs]))

    # measurement warnings (only when a line used the measurement)
    if QuantityRule.per_meter_aisle.value in used_rules:
        if inputs["aisle_length_source"] == "default":
            warnings.append(_warning("bom.warning.aisle_default", value=inputs["aisle_length_m"]))
        elif _is_low(inputs.get("aisle_length_confidence")):
            warnings.append(_warning("bom.warning.low_confidence", measurement="aisle_length",
                                     value=inputs["aisle_length_m"], unit="m"))
    if QuantityRule.per_m2_ceiling.value in used_rules:
        if inputs["ceiling_area_source"] == "default":
            warnings.append(_warning("bom.warning.ceiling_default", value=inputs["ceiling_area_m2"]))
        elif inputs["ceiling_area_source"] == "guests":
            warnings.append(_warning("bom.warning.ceiling_estimated", value=inputs["ceiling_area_m2"],
                                     guests=inputs["guest_count"], per_guest=C.CEILING_M2_PER_GUEST))
        elif _is_low(inputs.get("ceiling_area_confidence")):
            warnings.append(_warning("bom.warning.low_confidence", measurement="ceiling_area",
                                     value=inputs["ceiling_area_m2"], unit="m²"))
    if inputs["guest_count"] == 0 and used_rules & _GUEST_RULES:
        warnings.append(_warning("bom.warning.no_guests"))
    if not specs:
        warnings.append(_warning("bom.warning.empty"))
    return specs, warnings


def _is_low(confidence: Any) -> bool:
    try:
        return confidence is not None and float(confidence) < C.LOW_CONFIDENCE
    except (TypeError, ValueError):
        return False


def _stock_warnings_for(
    specs_as_rows: list[tuple[tuple[str | None, str | None], str | None, str | None, str, float, int | None]],
) -> list[dict[str, Any]]:
    """One ``bom.warning.stock_short`` per stock pool whose total exceeds its stock."""
    totals: dict[tuple[str | None, str | None], Decimal] = defaultdict(lambda: Decimal(0))
    first: dict[tuple[str | None, str | None], tuple[str | None, str | None, str, int | None]] = {}
    for pool, item_id, variant_id, description, quantity, stock in specs_as_rows:
        if pool[0] is None:
            continue
        totals[pool] += to_decimal(quantity)
        first.setdefault(pool, (item_id, variant_id, description, stock))
    out = []
    for pool, total in totals.items():
        item_id, variant_id, description, stock = first[pool]
        if stock is not None and total > stock:
            name = item_name_of(description, variant_id) if pool[1] is None else description
            out.append(_warning("bom.warning.stock_short", item_id, name=name,
                                quantity=float(total) if total != total.to_integral_value() else int(total),
                                stock=int(stock)))
    return out


# ---------------------------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------------------------
def create_bom(db: Session, ctx: OrgContext, event: Event, scene: Scene) -> BillOfMaterials:
    """Compute and store a new draft BOM for *scene* (the caller commits)."""
    org = ctx.org
    brief, structured = load_brief(db, org.id, scene)
    inputs = compute_inputs(db, org, event, scene, brief, structured)
    specs, warnings = compute_lines(db, org, scene, inputs, structured)
    bom = BillOfMaterials(
        event_id=event.id,
        org_id=org.id,
        scene_id=scene.id,
        scene_version_number=int(scene.current_version_number or 0),
        status="draft",
        inputs=inputs,
        warnings=warnings,
        created_by=ctx.user.id,
    )
    db.add(bom)
    db.flush()
    for index, spec in enumerate(specs):
        db.add(
            BomLine(
                bom_id=bom.id,
                catalog_item_id=spec.catalog_item_id,
                variant_id=spec.variant_id,
                description=spec.description,
                area_label=spec.area_label,
                unit=spec.unit,
                quantity=spec.quantity,
                computed_quantity=spec.quantity,
                quantity_rule=spec.quantity_rule,
                basis=spec.basis,
                unit_price=spec.unit_price,
                pricing_mode=spec.pricing_mode,
                line_total=spec.line_total,
                is_manual=False,
                stock_qty_snapshot=spec.stock_qty_snapshot,
                stock_warning=spec.stock_warning,
                sort_order=(index + 1) * 10,
            )
        )
    db.flush()
    db.expire(bom, ["lines"])
    return bom


def bom_lines(db: Session, bom: BillOfMaterials) -> list[BomLine]:
    return list(
        db.scalars(
            select(BomLine).where(BomLine.bom_id == bom.id).order_by(BomLine.sort_order, BomLine.created_at, BomLine.id)
        )
    )


def get_bom_or_404(db: Session, ctx: OrgContext, bom_id: str) -> BillOfMaterials:
    """BOM of the context organization whose event is not deleted (404 ``bom.not_found``)."""
    bom = db.get(BillOfMaterials, bom_id) if isinstance(bom_id, str) else None
    if bom is None or bom.org_id != ctx.org.id:
        raise NotFound("bom.not_found")
    event = db.get(Event, bom.event_id)
    if event is None or event.org_id != ctx.org.id or event.deleted_at is not None:
        raise NotFound("bom.not_found")
    return bom


def get_line_or_404(db: Session, bom: BillOfMaterials, line_id: str) -> BomLine:
    line = db.get(BomLine, line_id) if isinstance(line_id, str) else None
    if line is None or line.bom_id != bom.id:
        raise NotFound("bom.line_not_found")
    return line


def ensure_draft(bom: BillOfMaterials) -> None:
    if bom.status == "final":
        raise Conflict("bom.final")


def refresh_stock_warnings(db: Session, bom: BillOfMaterials) -> None:
    """Recompute ``stock_warning`` of every line and the BOM's stock warnings after an edit."""
    lines = bom_lines(db, bom)
    rows = []
    totals: dict[tuple[str | None, str | None], Decimal] = defaultdict(lambda: Decimal(0))
    for line in lines:
        pool = _line_pool(line)
        if pool[0] is not None:
            totals[pool] += to_decimal(line.quantity)
        rows.append((pool, line.catalog_item_id, line.variant_id, line.description, line.quantity,
                     line.stock_qty_snapshot))
    for line in lines:
        pool = _line_pool(line)
        line.stock_warning = bool(
            pool[0] is not None and line.stock_qty_snapshot is not None and totals[pool] > line.stock_qty_snapshot
        )
    kept = [w for w in (bom.warnings or []) if isinstance(w, dict) and w.get("code") != "bom.warning.stock_short"]
    bom.warnings = kept + _stock_warnings_for(rows)


def _line_pool(line: BomLine) -> tuple[str | None, str | None]:
    if line.is_manual or not line.catalog_item_id:
        return None, None
    pool = (line.basis or {}).get("stock_pool")
    if isinstance(pool, list) and len(pool) == 2:
        return pool[0], pool[1]
    return line.catalog_item_id, None


def update_line_quantity(
    db: Session, ctx: OrgContext, bom: BillOfMaterials, line: BomLine, quantity: float, reason: str
) -> BomLine:
    """Override a line quantity (reason required; audited). The caller commits."""
    ensure_draft(bom)
    old = float(line.quantity)
    new = round2(quantity)
    line.quantity = new
    line.override_reason = reason.strip()[:1000] if new != round2(line.computed_quantity) else None
    line.line_total = line_total(new, int(line.unit_price))
    db.flush()
    refresh_stock_warnings(db, bom)
    bom.updated_at = utcnow()
    audit_ctx(db, ctx, action="bom.line_override", entity_type="bom_line", entity_id=line.id,
              data={"bom_id": bom.id, "from": old, "to": new, "computed": line.computed_quantity,
                    "reason": line.override_reason})
    _recompute_quotes(db, bom)
    return line


def add_manual_line(
    db: Session,
    ctx: OrgContext,
    bom: BillOfMaterials,
    *,
    description: str,
    unit: str,
    quantity: float,
    unit_price: int,
    area_label: str | None,
    pricing_mode: str | None,
) -> BomLine:
    """Add a manual line (the caller commits)."""
    ensure_draft(bom)
    max_order = db.scalar(select(func.max(BomLine.sort_order)).where(BomLine.bom_id == bom.id)) or 0
    qty = round2(quantity)
    line = BomLine(
        bom_id=bom.id,
        catalog_item_id=None,
        variant_id=None,
        description=description.strip(),
        area_label=(area_label or "").strip()[:120] or "manual",
        unit=unit,
        quantity=qty,
        computed_quantity=qty,
        quantity_rule=None,
        basis={"source": "manual", "inputs": {}, "formula": _both("bom.formula.manual")},
        unit_price=int(unit_price),
        pricing_mode=pricing_mode,
        line_total=line_total(qty, int(unit_price)),
        is_manual=True,
        stock_qty_snapshot=None,
        stock_warning=False,
        sort_order=int(max_order) + 10,
    )
    db.add(line)
    db.flush()
    bom.updated_at = utcnow()
    audit_ctx(db, ctx, action="bom.line_add", entity_type="bom_line", entity_id=line.id,
              data={"bom_id": bom.id, "description": line.description, "quantity": qty, "unit_price": line.unit_price})
    _recompute_quotes(db, bom)
    return line


def delete_manual_line(db: Session, ctx: OrgContext, bom: BillOfMaterials, line: BomLine) -> None:
    ensure_draft(bom)
    if not line.is_manual:
        raise Conflict("bom.line_not_manual")
    audit_ctx(db, ctx, action="bom.line_delete", entity_type="bom_line", entity_id=line.id,
              data={"bom_id": bom.id, "description": line.description})
    db.delete(line)
    db.flush()
    bom.updated_at = utcnow()
    _recompute_quotes(db, bom)


def finalize_bom(db: Session, ctx: OrgContext, bom: BillOfMaterials) -> BillOfMaterials:
    """Mark the BOM final (idempotent; immutable afterwards)."""
    if bom.status != "final":
        bom.status = "final"
        audit_ctx(db, ctx, action="bom.finalize", entity_type="bom", entity_id=bom.id, data={"event_id": bom.event_id})
    return bom


def _recompute_quotes(db: Session, bom: BillOfMaterials) -> None:
    from app.services.quotes.quotes import recompute_draft_quotes_for_bom

    recompute_draft_quotes_for_bom(db, bom)


def latest_bom(db: Session, event_id: str, *, scene_id: str | None = None, prefer_final: bool = True) -> BillOfMaterials | None:
    """The latest final BOM of an event (optionally of one scene), else its latest BOM."""
    stmt = select(BillOfMaterials).where(BillOfMaterials.event_id == event_id)
    if scene_id:
        stmt = stmt.where(BillOfMaterials.scene_id == scene_id)
    order = (BillOfMaterials.created_at.desc(), BillOfMaterials.id.desc())
    if prefer_final:
        final = db.scalar(stmt.where(BillOfMaterials.status == "final").order_by(*order).limit(1))
        if final is not None:
            return final
    return db.scalar(stmt.order_by(*order).limit(1))


__all__ = [
    "LineSpec",
    "add_manual_line",
    "bom_lines",
    "brief_density",
    "compute_inputs",
    "compute_lines",
    "create_bom",
    "delete_manual_line",
    "display_name",
    "ensure_draft",
    "finalize_bom",
    "formula_text",
    "get_bom_or_404",
    "get_line_or_404",
    "latest_bom",
    "load_brief",
    "refresh_stock_warnings",
    "resolve_scene",
    "update_line_quantity",
]
