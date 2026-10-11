"""Inventory availability against other bookings on the same date (DV-FR-64). Computed by code only.

``reserved`` = Σ quantities of an item in the latest **final** (else latest) BOM of every *other* event of the
organization on the same date whose status is ``approved`` or ``booked``; ``available = stock − reserved``.

Stock pools: a variant with its own ``stock_qty`` is a pool of its own; lines of the item without a variant
or with a variant that has no own stock share the item's stock (``NULL`` stock = unlimited).
"""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import BillOfMaterials, BomLine, CatalogItem, CatalogVariant, Event
from app.schemas.quotes import (
    EventAvailabilityLineOut,
    EventAvailabilityOut,
    ItemAvailabilityOut,
    ReservationOut,
    VariantAvailabilityOut,
)
from app.services.quotes import constants as C
from app.services.quotes.bom import bom_lines, display_name, latest_bom
from app.services.quotes.money import round2, to_decimal

Pool = tuple[str, str | None]


@dataclass
class _Reservation:
    event: Event
    bom: BillOfMaterials
    line: BomLine


def _variant_map(db: Session, item_ids: set[str]) -> dict[str, CatalogVariant]:
    if not item_ids:
        return {}
    return {v.id: v for v in db.scalars(select(CatalogVariant).where(CatalogVariant.item_id.in_(item_ids)))}


def pool_of(item_id: str, variant_id: str | None, variants: dict[str, CatalogVariant]) -> Pool:
    variant = variants.get(variant_id) if variant_id else None
    if variant is not None and variant.item_id == item_id and variant.stock_qty is not None:
        return item_id, variant.id
    return item_id, None


def pool_stock(item: CatalogItem, pool: Pool, variants: dict[str, CatalogVariant]) -> int | None:
    if pool[1] is not None:
        variant = variants.get(pool[1])
        if variant is not None and variant.stock_qty is not None:
            return int(variant.stock_qty)
    return int(item.stock_qty) if item.stock_qty is not None else None


def reservations_on(
    db: Session, org_id: str, day: date, *, exclude_event_id: str | None = None, item_ids: set[str] | None = None
) -> list[_Reservation]:
    """BOM lines reserving catalog items on *day* (other approved/booked events of the organization)."""
    stmt = select(Event).where(
        Event.org_id == org_id,
        Event.event_date == day,
        Event.deleted_at.is_(None),
        Event.status.in_(C.RESERVING_EVENT_STATUSES),
    )
    if exclude_event_id:
        stmt = stmt.where(Event.id != exclude_event_id)
    out: list[_Reservation] = []
    for event in db.scalars(stmt.order_by(Event.created_at, Event.id)):
        bom = latest_bom(db, event.id)
        if bom is None:
            continue
        for line in bom_lines(db, bom):
            if not line.catalog_item_id or line.is_manual or line.quantity <= 0:
                continue
            if item_ids is not None and line.catalog_item_id not in item_ids:
                continue
            out.append(_Reservation(event, bom, line))
    return out


def _reservation_out(r: _Reservation) -> ReservationOut:
    return ReservationOut(
        event_id=r.event.id,
        event_name=r.event.name,
        event_date=r.event.event_date,
        event_status=r.event.status,
        bom_id=r.bom.id,
        bom_status=r.bom.status,
        variant_id=r.line.variant_id,
        quantity=float(r.line.quantity),
    )


def _available(stock: int | None, reserved: Decimal) -> float | None:
    return None if stock is None else round2(Decimal(stock) - reserved)


def item_availability(
    db: Session, org_id: str, item: CatalogItem, day: date, *, exclude_event_id: str | None = None
) -> ItemAvailabilityOut:
    """Availability of *item* (and of its variants with their own stock) on *day*."""
    variants = _variant_map(db, {item.id})
    reservations = reservations_on(db, org_id, day, exclude_event_id=exclude_event_id, item_ids={item.id})
    by_pool: dict[Pool, list[_Reservation]] = defaultdict(list)
    for r in reservations:
        by_pool[pool_of(item.id, r.line.variant_id, variants)].append(r)

    def reserved_of(pool: Pool) -> Decimal:
        return sum((to_decimal(r.line.quantity) for r in by_pool.get(pool, [])), Decimal(0))

    item_pool: Pool = (item.id, None)
    item_reserved = reserved_of(item_pool)
    variant_rows = []
    for variant in sorted((v for v in variants.values() if v.stock_qty is not None), key=lambda v: (v.created_at, v.id)):
        pool = (item.id, variant.id)
        reserved = reserved_of(pool)
        variant_rows.append(
            VariantAvailabilityOut(
                variant_id=variant.id,
                name=variant.name,
                stock_qty=int(variant.stock_qty),
                unlimited=False,
                reserved=round2(reserved),
                available=_available(int(variant.stock_qty), reserved),
                conflict=reserved > int(variant.stock_qty),
                reservations=[_reservation_out(r) for r in by_pool.get(pool, [])],
            )
        )
    stock = int(item.stock_qty) if item.stock_qty is not None else None
    return ItemAvailabilityOut(
        item_id=item.id,
        item_name=item.name,
        unit=item.unit,
        date=day,
        stock_qty=stock,
        unlimited=stock is None,
        reserved=round2(item_reserved),
        available=_available(stock, item_reserved),
        conflict=stock is not None and item_reserved > stock,
        reservations=[_reservation_out(r) for r in by_pool.get(item_pool, [])],
        variants=variant_rows,
    )


def event_availability(db: Session, event: Event) -> EventAvailabilityOut:
    """Per stock pool of the event's latest final (else latest) BOM: required vs available on its date."""
    bom = latest_bom(db, event.id)
    if bom is None:
        return EventAvailabilityOut(event_id=event.id, date=event.event_date, has_bom=False, conflict_count=0, lines=[])
    lines = [line for line in bom_lines(db, bom) if line.catalog_item_id and not line.is_manual]
    item_ids = {line.catalog_item_id for line in lines if line.catalog_item_id}
    items = {i.id: i for i in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(item_ids)))} if item_ids else {}
    variants = _variant_map(db, item_ids)

    demand: OrderedDict[Pool, list[BomLine]] = OrderedDict()
    for line in lines:
        if line.catalog_item_id not in items:
            continue
        demand.setdefault(pool_of(line.catalog_item_id, line.variant_id, variants), []).append(line)

    reserved_by_pool: dict[Pool, list[_Reservation]] = defaultdict(list)
    for r in reservations_on(db, event.org_id, event.event_date, exclude_event_id=event.id, item_ids=set(items)):
        reserved_by_pool[pool_of(r.line.catalog_item_id or "", r.line.variant_id, variants)].append(r)

    out_lines: list[EventAvailabilityLineOut] = []
    conflicts = 0
    for pool, pool_lines in demand.items():
        item = items[pool[0]]
        variant = variants.get(pool[1]) if pool[1] else None
        required = sum((to_decimal(line.quantity) for line in pool_lines), Decimal(0))
        reserved = sum((to_decimal(r.line.quantity) for r in reserved_by_pool.get(pool, [])), Decimal(0))
        stock = pool_stock(item, pool, variants)
        available = None if stock is None else Decimal(stock) - reserved
        shortfall = Decimal(0) if available is None else max(Decimal(0), required - available)
        conflict = shortfall > 0
        conflicts += int(conflict)
        out_lines.append(
            EventAvailabilityLineOut(
                catalog_item_id=item.id,
                variant_id=pool[1],
                name=display_name(item, variant),
                unit=pool_lines[0].unit,
                required=round2(required),
                stock_qty=stock,
                unlimited=stock is None,
                reserved=round2(reserved),
                available=None if available is None else round2(available),
                shortfall=round2(shortfall),
                conflict=conflict,
                bom_line_ids=[line.id for line in pool_lines],
                reservations=[_reservation_out(r) for r in reserved_by_pool.get(pool, [])],
            )
        )
    return EventAvailabilityOut(
        event_id=event.id,
        date=event.event_date,
        has_bom=True,
        bom_id=bom.id,
        bom_status=bom.status,
        conflict_count=conflicts,
        lines=out_lines,
    )


__all__ = ["event_availability", "item_availability", "pool_of", "pool_stock", "reservations_on"]
