"""Quotes (ARCHITECTURE §5.5, DV-FR-61): numbering, creation, recomputation, status transitions.

* Number ``Q-{YYYY}-{NNNN}`` per organization from :class:`~app.db.models.core.OrgCounter` (atomic
  increment, year in the organization's time zone).
* Only **draft** quotes can be edited (409 ``quote.not_draft``); every edit recomputes every amount from the
  current BOM lines. BOM edits recompute the draft quotes built on that BOM.
* Status: ``draft → sent → accepted | rejected``. ``expired`` is derived (a sent quote whose
  ``valid_until`` is before today). Sending freezes (finalizes) the BOM and moves the event to
  ``proposal_sent``; accepting moves the event to ``booked`` (the conversion metric). Every status change is
  audited.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext
from app.core.enums import EventStatus, QuoteStatus
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.timeutil import today_in
from app.db.models import BillOfMaterials, BomLine, Event, OrgCounter, Organization, Package, PackageItem, Quote
from app.schemas.common import OrgSettings
from app.schemas.quotes import QuoteCreate, QuoteUpdate
from app.services.quotes import constants as C
from app.services.quotes.bom import bom_lines, get_bom_or_404
from app.services.quotes.quote_math import (
    Discount,
    Fee,
    PackageTerms,
    PricedLine,
    QuoteTotals,
    compute_quote,
    quote_number,
)

COUNTER_NAME = "quote"


# ---------------------------------------------------------------------------------------------
# lookups
# ---------------------------------------------------------------------------------------------
def get_quote_or_404(db: Session, ctx: OrgContext, quote_id: str) -> Quote:
    """Quote of the context organization whose event is not deleted (404 ``quote.not_found``)."""
    quote = db.get(Quote, quote_id) if isinstance(quote_id, str) else None
    if quote is None or quote.org_id != ctx.org.id:
        raise NotFound("quote.not_found")
    event = db.get(Event, quote.event_id)
    if event is None or event.org_id != ctx.org.id or event.deleted_at is not None:
        raise NotFound("quote.not_found")
    return quote


def get_package_or_404(db: Session, org_id: str, package_id: str) -> Package:
    package = db.get(Package, package_id) if isinstance(package_id, str) else None
    if package is None or package.org_id != org_id:
        raise NotFound("quote.package_not_found")
    return package


def org_today(org: Organization) -> date:
    return today_in(org.timezone)


def effective_status(quote: Quote, today: date) -> str:
    """``expired`` for a sent quote whose ``valid_until`` lies before *today*."""
    if quote.status == QuoteStatus.sent.value and quote.valid_until is not None and quote.valid_until < today:
        return QuoteStatus.expired.value
    return quote.status


# ---------------------------------------------------------------------------------------------
# numbering
# ---------------------------------------------------------------------------------------------
def allocate_quote_number(db: Session, org_id: str, year: int) -> str:
    """Next ``Q-YYYY-NNNN`` of the organization (atomic; the caller commits)."""
    try:
        value = OrgCounter.next_value(db, org_id, COUNTER_NAME, int(year))
    except RuntimeError:
        raise Conflict("quote.number_unavailable") from None
    return quote_number(year, value)


# ---------------------------------------------------------------------------------------------
# computation
# ---------------------------------------------------------------------------------------------
def package_terms(db: Session, package: Package | None) -> PackageTerms | None:
    if package is None:
        return None
    items = db.scalars(select(PackageItem).where(PackageItem.package_id == package.id)).all()
    return PackageTerms(
        price=int(package.price) if package.price is not None else None,
        discount_pct=float(package.discount_pct) if package.discount_pct is not None else None,
        items=tuple((pi.item_id, pi.variant_id) for pi in items),
    )


def priced_lines(lines: list[BomLine]) -> list[PricedLine]:
    return [PricedLine(line.id, line.catalog_item_id, line.variant_id, int(line.line_total)) for line in lines]


def _discounts(values: list[Any]) -> list[Discount]:
    out = []
    for d in values or []:
        if isinstance(d, dict):
            out.append(Discount(str(d.get("label") or ""), "pct" if d.get("type") == "pct" else "fixed",
                                float(d.get("value") or 0)))
        else:  # QuoteDiscountIn
            out.append(Discount(d.label, d.type, float(d.value)))
    return out


def _fees(values: list[Any]) -> list[Fee]:
    out = []
    for f in values or []:
        if isinstance(f, dict):
            out.append(Fee(str(f.get("label") or ""), int(f.get("amount") or 0)))
        else:  # QuoteFeeIn
            out.append(Fee(f.label, int(f.amount)))
    return out


def _apply_totals(quote: Quote, totals: QuoteTotals) -> None:
    quote.subtotal = totals.subtotal
    quote.package_discount = totals.package_discount
    quote.discounts = totals.discounts
    quote.discount_total = totals.discount_total
    quote.fees = totals.fees
    quote.fees_total = totals.fees_total
    quote.taxable_base = totals.taxable_base
    quote.tax_rate_bp = totals.tax_rate_bp
    quote.tax_amount = totals.tax_amount
    quote.total = totals.total
    quote.deposit_pct = totals.deposit_pct
    quote.deposit_amount = totals.deposit_amount


def recompute(db: Session, quote: Quote, org: Organization) -> QuoteTotals:
    """Recompute every amount of *quote* from its BOM lines and stored terms (no commit)."""
    bom = db.get(BillOfMaterials, quote.bom_id)
    lines = bom_lines(db, bom) if bom is not None else []
    package = db.get(Package, quote.package_id) if quote.package_id else None
    if package is not None and package.org_id != org.id:
        package = None
    totals = compute_quote(
        priced_lines(lines),
        package=package_terms(db, package),
        discounts=_discounts(quote.discounts),
        fees=_fees(quote.fees),
        tax_rate_bp=int(quote.tax_rate_bp or 0),
        is_pkp=bool(org.is_pkp),
        deposit_pct=float(quote.deposit_pct or 0),
    )
    _apply_totals(quote, totals)
    return totals


def recompute_draft_quotes_for_bom(db: Session, bom: BillOfMaterials) -> int:
    """Recompute the draft quotes built on *bom* after one of its lines changed. Returns the count."""
    quotes = db.scalars(select(Quote).where(Quote.bom_id == bom.id, Quote.status == QuoteStatus.draft.value)).all()
    if not quotes:
        return 0
    org = db.get(Organization, bom.org_id)
    if org is None:  # pragma: no cover - FK guarantees existence
        return 0
    db.flush()
    for quote in quotes:
        recompute(db, quote, org)
    return len(quotes)


# ---------------------------------------------------------------------------------------------
# create / update
# ---------------------------------------------------------------------------------------------
def _resolve_package(db: Session, org: Organization, package_id: str | None) -> Package | None:
    if not package_id:
        return None
    package = get_package_or_404(db, org.id, package_id)
    if not package.active:
        raise Conflict("quote.package_inactive")
    return package


def create_quote(db: Session, ctx: OrgContext, body: QuoteCreate) -> Quote:
    """Create a draft quote from a BOM (the caller commits)."""
    org = ctx.org
    settings = OrgSettings.from_stored(org.settings)
    bom = get_bom_or_404(db, ctx, body.bom_id)
    package = _resolve_package(db, org, body.package_id)
    tax_rate_bp = int(body.tax_rate_bp if body.tax_rate_bp is not None else org.tax_rate_bp)
    if not org.is_pkp:
        tax_rate_bp = 0
    deposit_pct = float(body.deposit_pct if body.deposit_pct is not None else settings.deposit_pct_default)
    valid_days = int(body.valid_days if body.valid_days is not None else settings.quote_valid_days)
    today = org_today(org)
    totals = compute_quote(
        priced_lines(bom_lines(db, bom)),
        package=package_terms(db, package),
        discounts=_discounts(body.discounts),
        fees=_fees(body.fees),
        tax_rate_bp=tax_rate_bp,
        is_pkp=bool(org.is_pkp),
        deposit_pct=deposit_pct,
    )
    quote = Quote(
        event_id=bom.event_id,
        org_id=org.id,
        bom_id=bom.id,
        number=allocate_quote_number(db, org.id, today.year),
        status=QuoteStatus.draft.value,
        currency="IDR",
        package_id=package.id if package is not None else None,
        valid_until=today + timedelta(days=valid_days),
        notes=(body.notes or "").strip() or None,
        proposal={"status": "none"},
        share_with_client=False,
        created_by=ctx.user.id,
    )
    _apply_totals(quote, totals)
    db.add(quote)
    db.flush()
    audit_ctx(db, ctx, action="quote.create", entity_type="quote", entity_id=quote.id,
              data={"number": quote.number, "bom_id": bom.id, "event_id": bom.event_id, "total": quote.total,
                    "package_id": quote.package_id, "tax_rate_bp": quote.tax_rate_bp})
    return quote


def update_quote(db: Session, ctx: OrgContext, quote: Quote, body: QuoteUpdate) -> Quote:
    """Edit a draft quote and recompute every amount (the caller commits)."""
    if quote.status != QuoteStatus.draft.value:
        raise Conflict("quote.not_draft", details={"status": quote.status})
    org = ctx.org
    provided = body.model_fields_set
    before = {"total": quote.total, "package_id": quote.package_id, "tax_rate_bp": quote.tax_rate_bp,
              "deposit_pct": quote.deposit_pct, "discount_total": quote.discount_total, "fees_total": quote.fees_total}
    if "bom_id" in provided and body.bom_id and body.bom_id != quote.bom_id:
        bom = get_bom_or_404(db, ctx, body.bom_id)
        if bom.event_id != quote.event_id:
            raise ValidationFailed("quote.bom_other_event", details={"bom_id": body.bom_id})
        quote.bom_id = bom.id
    if "package_id" in provided:
        package = _resolve_package(db, org, body.package_id)
        quote.package_id = package.id if package is not None else None
    if "discounts" in provided:
        quote.discounts = [{"label": d.label, "type": d.type, "value": d.value} for d in (body.discounts or [])]
    if "fees" in provided:
        quote.fees = [{"label": f.label, "amount": int(f.amount)} for f in (body.fees or [])]
    if "tax_rate_bp" in provided:
        quote.tax_rate_bp = int(body.tax_rate_bp if body.tax_rate_bp is not None else org.tax_rate_bp)
    if not org.is_pkp:
        quote.tax_rate_bp = 0
    if "deposit_pct" in provided:
        settings = OrgSettings.from_stored(org.settings)
        quote.deposit_pct = float(body.deposit_pct if body.deposit_pct is not None else settings.deposit_pct_default)
    if "valid_days" in provided:
        settings = OrgSettings.from_stored(org.settings)
        days = int(body.valid_days if body.valid_days is not None else settings.quote_valid_days)
        quote.valid_until = org_today(org) + timedelta(days=days)
    if "notes" in provided:
        quote.notes = (body.notes or "").strip() or None
    db.flush()
    recompute(db, quote, org)
    after = {"total": quote.total, "package_id": quote.package_id, "tax_rate_bp": quote.tax_rate_bp,
             "deposit_pct": quote.deposit_pct, "discount_total": quote.discount_total, "fees_total": quote.fees_total}
    changes = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
    audit_ctx(db, ctx, action="quote.update", entity_type="quote", entity_id=quote.id,
              data={"number": quote.number, "fields": sorted(provided), "changes": changes})
    return quote


# ---------------------------------------------------------------------------------------------
# status transitions
# ---------------------------------------------------------------------------------------------
def advance_event_status(db: Session, ctx: OrgContext, event: Event, target: str, *, reason: dict[str, Any]) -> bool:
    """Move *event* forward along the pipeline to *target* (never backwards). Returns True when changed.

    ``lead → concept → proposal_sent → approved → booked → completed``; a cancelled/lost event becomes
    ``booked`` again when the client accepts a quote. Audited.
    """
    current = event.status
    pipeline = C.EVENT_PIPELINE
    if target not in pipeline:
        return False
    path: list[str] = []
    if current in pipeline and pipeline.index(current) < pipeline.index(target):
        path = list(pipeline[pipeline.index(current) + 1 : pipeline.index(target) + 1])
    elif current in C.CLOSED_EVENT_STATUSES and target == EventStatus.booked.value:
        # reopen (closed → lead) and walk the pipeline: the client came back and accepted
        path = list(pipeline[: pipeline.index(target) + 1])
    if not path:
        return False
    event.status = target
    audit_ctx(db, ctx, action="event.status_change", entity_type="event", entity_id=event.id,
              data={"from": current, "to": target, "path": path, **reason})
    return True


def set_status(db: Session, ctx: OrgContext, quote: Quote, target: str) -> Quote:
    """Apply a status transition (see module docs). Idempotent for the current status. The caller commits."""
    org = ctx.org
    today = org_today(org)
    current = quote.status
    effective = effective_status(quote, today)
    if target == current and effective == current:
        return quote
    if target not in C.QUOTE_TRANSITIONS.get(current, ()):
        raise Conflict(
            "quote.invalid_transition",
            params={"from_status": effective, "to_status": target},
            details={"from": effective, "to": target, "allowed": list(C.QUOTE_TRANSITIONS.get(current, ()))},
        )
    if target == QuoteStatus.accepted.value and effective == QuoteStatus.expired.value:
        raise Conflict("quote.expired", params={"valid_until": quote.valid_until.isoformat() if quote.valid_until else ""},
                       details={"valid_until": quote.valid_until.isoformat() if quote.valid_until else None})
    event = db.get(Event, quote.event_id)
    bom = db.get(BillOfMaterials, quote.bom_id)
    if target in (QuoteStatus.sent.value, QuoteStatus.accepted.value) and bom is not None and bom.status != "final":
        bom.status = "final"  # a sent quote must never change under the client's eyes
        audit_ctx(db, ctx, action="bom.finalize", entity_type="bom", entity_id=bom.id,
                  data={"event_id": bom.event_id, "reason": "quote." + target, "quote_id": quote.id})
    if target == QuoteStatus.sent.value:
        # the quote was priced from the (now frozen) BOM: make sure the stored amounts match it
        recompute(db, quote, org)
    quote.status = target
    audit_ctx(db, ctx, action="quote.status_change", entity_type="quote", entity_id=quote.id,
              data={"number": quote.number, "from": effective, "to": target, "total": quote.total})
    if event is not None:
        if target == QuoteStatus.sent.value:
            advance_event_status(db, ctx, event, EventStatus.proposal_sent.value,
                                 reason={"quote_id": quote.id, "cause": "quote.sent"})
        elif target == QuoteStatus.accepted.value:
            advance_event_status(db, ctx, event, EventStatus.booked.value,
                                 reason={"quote_id": quote.id, "cause": "quote.accepted"})
    return quote


def list_event_quotes(db: Session, event_id: str, limit: int, offset: int) -> tuple[list[Quote], int]:
    base = select(Quote).where(Quote.event_id == event_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(Quote.created_at.desc(), Quote.id.desc()).limit(limit).offset(offset)).all()
    return list(rows), int(total)


__all__ = [
    "advance_event_status",
    "allocate_quote_number",
    "create_quote",
    "effective_status",
    "get_package_or_404",
    "get_quote_or_404",
    "list_event_quotes",
    "org_today",
    "package_terms",
    "priced_lines",
    "recompute",
    "recompute_draft_quotes_for_bom",
    "set_status",
    "update_quote",
]
