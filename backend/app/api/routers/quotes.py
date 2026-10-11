"""B8 — bill of materials, availability, quotes, proposal PDF, setup guide & checklist (DV-FR-60..64).

Permissions (§2.6): BOM writes and setup-guide creation need ``quote.write`` **or** ``scene.write``; BOM and
quote reads need ``quote.read``; quote writes ``quote.write``; setup guide reads ``setup.read``; checklist
updates ``setup.check``; item availability ``catalog.read``; event availability ``event.read``.
Other organizations' rows answer 404. Prices and quantities are computed by code only.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, File, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.config import get_settings
from app.core.deps import OrgContext, Pagination, get_ctx, get_db, pagination, require
from app.core.errors import Forbidden, NotFound, PayloadTooLarge, ValidationFailed
from app.core.ids import new_id
from app.core.permissions import is_known_permission
from app.db.models import BillOfMaterials
from app.jobs import enqueue
from app.schemas.common import JobOut, Page
from app.schemas.quotes import (
    BomCreate,
    BomLineUpdate,
    BomManualLineCreate,
    BomOut,
    BomSummaryOut,
    ChecklistUpdate,
    ChecklistUpdateOut,
    EventAvailabilityOut,
    ItemAvailabilityOut,
    ProposalJobOut,
    ProposalOut,
    ProposalRequest,
    QuoteCreate,
    QuoteOut,
    QuoteStatusIn,
    QuoteSummaryOut,
    QuoteUpdate,
    SetupGuideCreate,
    SetupGuideOut,
)
from app.services.access import get_event_or_404, get_item_or_404, get_scene_or_404
from app.services.quotes import availability as availability_service
from app.services.quotes import bom as bom_service
from app.services.quotes import proposal as proposal_service
from app.services.quotes import quotes as quote_service
from app.services.quotes import setup as setup_service
from app.services.quotes import views

router = APIRouter(tags=["quotes"])


def require_any(*perms: str) -> Callable[..., OrgContext]:
    """Dependency: the member needs at least one of *perms* (403 ``auth.forbidden`` otherwise)."""
    unknown = [p for p in perms if not is_known_permission(p)]
    if unknown:
        raise ValueError(f"unknown permission(s): {unknown}")

    def dependency(ctx: Annotated[OrgContext, Depends(get_ctx)]) -> OrgContext:
        if not any(ctx.can(p) for p in perms):
            raise Forbidden("auth.forbidden", details={"missing": list(perms), "any_of": True})
        return ctx

    dependency.__name__ = "require_any_" + "_".join(p.replace(".", "_") for p in perms)
    return dependency


BomWriter = Annotated[OrgContext, Depends(require_any("quote.write", "scene.write"))]
QuoteReader = Annotated[OrgContext, Depends(require("quote.read"))]
QuoteWriter = Annotated[OrgContext, Depends(require("quote.write"))]
DB = Annotated[Session, Depends(get_db)]


# ---------------------------------------------------------------------------------------------
# bill of materials
# ---------------------------------------------------------------------------------------------
@router.post("/events/{event_id}/bom", response_model=BomOut, status_code=status.HTTP_201_CREATED)
def create_event_bom(
    event_id: str,
    ctx: BomWriter,
    db: DB,
    body: Annotated[BomCreate | None, Body()] = None,
) -> BomOut:
    """Compute a new draft BOM from an option (default: the event's approved option → else 409
    ``bom.no_approved_scene``)."""
    event = get_event_or_404(db, ctx, event_id)
    scene = bom_service.resolve_scene(db, ctx, event, body.scene_id if body else None)
    bom = bom_service.create_bom(db, ctx, event, scene)
    audit_ctx(db, ctx, action="bom.create", entity_type="bom", entity_id=bom.id,
              data={"event_id": event.id, "scene_id": scene.id})
    db.commit()
    return views.bom_out(db, bom, ctx.locale)


@router.get("/events/{event_id}/boms", response_model=Page[BomSummaryOut])
def list_event_boms(
    event_id: str, ctx: QuoteReader, db: DB, page: Annotated[Pagination, Depends(pagination)]
) -> dict[str, Any]:
    """BOMs of an event, newest first."""
    event = get_event_or_404(db, ctx, event_id)
    base = select(BillOfMaterials).where(BillOfMaterials.event_id == event.id, BillOfMaterials.org_id == ctx.org.id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(
        base.order_by(BillOfMaterials.created_at.desc(), BillOfMaterials.id.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return page.page([views.bom_summary_out(db, bom) for bom in rows], total)


@router.get("/boms/{bom_id}", response_model=BomOut)
def get_bom(bom_id: str, ctx: QuoteReader, db: DB) -> BomOut:
    """A BOM with its inputs, warnings, lines (basis + formula) and per-area subtotals."""
    return views.bom_out(db, bom_service.get_bom_or_404(db, ctx, bom_id), ctx.locale)


@router.patch("/boms/{bom_id}/lines/{line_id}", response_model=BomOut)
def update_bom_line(bom_id: str, line_id: str, body: BomLineUpdate, ctx: BomWriter, db: DB) -> BomOut:
    """Override a line quantity (reason required; draft BOMs only → else 409 ``bom.final``)."""
    bom = bom_service.get_bom_or_404(db, ctx, bom_id)
    line = bom_service.get_line_or_404(db, bom, line_id)
    bom_service.update_line_quantity(db, ctx, bom, line, body.quantity, body.override_reason)
    db.commit()
    return views.bom_out(db, bom, ctx.locale)


@router.post("/boms/{bom_id}/lines", response_model=BomOut, status_code=status.HTTP_201_CREATED)
def add_bom_line(bom_id: str, body: BomManualLineCreate, ctx: BomWriter, db: DB) -> BomOut:
    """Add a manual line (transport, labour, an item outside the catalog …)."""
    bom = bom_service.get_bom_or_404(db, ctx, bom_id)
    bom_service.add_manual_line(
        db, ctx, bom, description=body.description, unit=body.unit.value, quantity=body.quantity,
        unit_price=body.unit_price, area_label=body.area_label,
        pricing_mode=body.pricing_mode.value if body.pricing_mode else None,
    )
    db.commit()
    return views.bom_out(db, bom, ctx.locale)


@router.delete("/boms/{bom_id}/lines/{line_id}", response_model=BomOut)
def delete_bom_line(bom_id: str, line_id: str, ctx: BomWriter, db: DB) -> BomOut:
    """Delete a manual line (computed lines → 409 ``bom.line_not_manual``)."""
    bom = bom_service.get_bom_or_404(db, ctx, bom_id)
    line = bom_service.get_line_or_404(db, bom, line_id)
    bom_service.delete_manual_line(db, ctx, bom, line)
    db.commit()
    return views.bom_out(db, bom, ctx.locale)


@router.post("/boms/{bom_id}/finalize", response_model=BomOut)
def finalize_bom(bom_id: str, ctx: BomWriter, db: DB) -> BomOut:
    """Freeze the BOM (idempotent). Afterwards every change answers 409 ``bom.final``."""
    bom = bom_service.get_bom_or_404(db, ctx, bom_id)
    bom_service.finalize_bom(db, ctx, bom)
    db.commit()
    return views.bom_out(db, bom, ctx.locale)


# ---------------------------------------------------------------------------------------------
# availability (DV-FR-64)
# ---------------------------------------------------------------------------------------------
@router.get("/catalog/items/{item_id}/availability", response_model=ItemAvailabilityOut)
def get_item_availability(
    item_id: str,
    ctx: Annotated[OrgContext, Depends(require("catalog.read"))],
    db: DB,
    date_: Annotated[date, Query(alias="date", description="Event date (YYYY-MM-DD)")],
    event_id: Annotated[str | None, Query(max_length=64, description="Exclude this event's own BOM")] = None,
) -> ItemAvailabilityOut:
    """Stock minus the quantities reserved by approved/booked events of the organization on that date."""
    item = get_item_or_404(db, ctx, item_id)
    if event_id:
        get_event_or_404(db, ctx, event_id)
    return availability_service.item_availability(db, ctx.org.id, item, date_, exclude_event_id=event_id)


@router.get("/events/{event_id}/availability", response_model=EventAvailabilityOut)
def get_event_availability(
    event_id: str, ctx: Annotated[OrgContext, Depends(require("event.read"))], db: DB
) -> EventAvailabilityOut:
    """For every stock pool of the event's latest final (else latest) BOM: required vs available on its date."""
    event = get_event_or_404(db, ctx, event_id)
    return availability_service.event_availability(db, event)


# ---------------------------------------------------------------------------------------------
# quotes (§5.5)
# ---------------------------------------------------------------------------------------------
@router.post("/quotes", response_model=QuoteOut, status_code=status.HTTP_201_CREATED)
def create_quote(body: QuoteCreate, ctx: QuoteWriter, db: DB) -> QuoteOut:
    """Price a BOM: package, discounts, fees, PPN, deposit; number ``Q-YYYY-NNNN``."""
    quote = quote_service.create_quote(db, ctx, body)
    db.commit()
    return views.quote_out(db, quote, ctx.org, ctx.locale)


@router.get("/events/{event_id}/quotes", response_model=Page[QuoteSummaryOut])
def list_event_quotes(
    event_id: str, ctx: QuoteReader, db: DB, page: Annotated[Pagination, Depends(pagination)]
) -> dict[str, Any]:
    """Quotes of an event, newest first (``status`` is the effective status, incl. ``expired``)."""
    event = get_event_or_404(db, ctx, event_id)
    rows, total = quote_service.list_event_quotes(db, event.id, page.limit, page.offset)
    return page.page([views.quote_summary_out(q, ctx.org) for q in rows], total)


@router.get("/quotes/{quote_id}", response_model=QuoteOut)
def get_quote(quote_id: str, ctx: QuoteReader, db: DB) -> QuoteOut:
    """A quote with its priced lines, package match, discounts, fees and totals."""
    quote = quote_service.get_quote_or_404(db, ctx, quote_id)
    return views.quote_out(db, quote, ctx.org, ctx.locale)


@router.patch("/quotes/{quote_id}", response_model=QuoteOut)
def update_quote(quote_id: str, body: QuoteUpdate, ctx: QuoteWriter, db: DB) -> QuoteOut:
    """Edit a draft quote (409 ``quote.not_draft`` otherwise); every amount is recomputed."""
    quote = quote_service.get_quote_or_404(db, ctx, quote_id)
    quote_service.update_quote(db, ctx, quote, body)
    db.commit()
    return views.quote_out(db, quote, ctx.org, ctx.locale)


@router.post("/quotes/{quote_id}/status", response_model=QuoteOut)
def set_quote_status(quote_id: str, body: QuoteStatusIn, ctx: QuoteWriter, db: DB) -> QuoteOut:
    """``draft → sent → accepted | rejected`` (audited). Sending freezes the BOM and marks the event
    ``proposal_sent``; accepting books the event."""
    quote = quote_service.get_quote_or_404(db, ctx, quote_id)
    quote_service.set_status(db, ctx, quote, body.status)
    db.commit()
    return views.quote_out(db, quote, ctx.org, ctx.locale)


@router.post("/quotes/{quote_id}/proposal", response_model=ProposalJobOut, status_code=status.HTTP_202_ACCEPTED)
def generate_quote_proposal(
    quote_id: str,
    ctx: QuoteWriter,
    db: DB,
    body: Annotated[ProposalRequest | None, Body()] = None,
) -> ProposalJobOut:
    """Queue job ``quote.proposal``: Gemini-drafted text (template fallback) + PDF with previews, BOM and
    totals. Poll ``GET /jobs/{id}``, then read ``GET /quotes/{id}/proposal``."""
    body = body or ProposalRequest()
    quote = quote_service.get_quote_or_404(db, ctx, quote_id)
    event = get_event_or_404(db, ctx, quote.event_id)
    if body.scene_ids:
        scene_ids: list[str] = []
        for scene_id in dict.fromkeys(body.scene_ids):
            scene = get_scene_or_404(db, ctx, scene_id)
            if scene.event_id != event.id:
                raise ValidationFailed("bom.scene_not_in_event", details={"scene_id": scene_id})
            scene_ids.append(scene.id)
    else:
        scene_ids = proposal_service.default_scene_ids(db, event, db.get(BillOfMaterials, quote.bom_id))
    locale = body.locale or ctx.locale
    request_id = new_id()
    proposal_service.lock_quote(db, quote)
    proposal_service.mark_requested(quote, request_id=request_id, locale=locale, scene_ids=scene_ids,
                                    user_id=ctx.user.id)
    quote.share_with_client = bool(body.share_with_client)
    audit_ctx(db, ctx, action="quote.proposal_request", entity_type="quote", entity_id=quote.id,
              data={"number": quote.number, "locale": locale, "scene_ids": scene_ids,
                    "share_with_client": quote.share_with_client})
    job = enqueue(db, "quote.proposal", {"quote_id": quote.id, "request_id": request_id}, org_id=ctx.org.id,
                  created_by=ctx.user.id, entity=("quote", quote.id))
    db.refresh(quote)
    return ProposalJobOut(job=JobOut.model_validate(job), proposal=views.proposal_out(quote, job_id=job.id))


@router.get("/quotes/{quote_id}/proposal", response_model=ProposalOut)
def get_quote_proposal(quote_id: str, ctx: QuoteReader, db: DB) -> ProposalOut:
    """``{status, text, pdf_url, generated_at, …}`` of the latest proposal of the quote."""
    quote = quote_service.get_quote_or_404(db, ctx, quote_id)
    return views.proposal_out(quote, job_id=views.latest_proposal_job_id(db, quote.id))


# ---------------------------------------------------------------------------------------------
# setup guide & checklist (DV-FR-63)
# ---------------------------------------------------------------------------------------------
@router.post("/events/{event_id}/setup-guide", response_model=SetupGuideOut, status_code=status.HTTP_201_CREATED)
def create_setup_guide(
    event_id: str,
    ctx: BomWriter,
    db: DB,
    body: Annotated[SetupGuideCreate | None, Body()] = None,
) -> SetupGuideOut:
    """Build the crew guide of an option (default: approved): areas with previews, item positions, BOM
    lines and a checklist (progress of the previous guide is carried over)."""
    event = get_event_or_404(db, ctx, event_id)
    guide = setup_service.create_setup_guide(db, ctx, event, body.scene_id if body else None)
    audit_ctx(db, ctx, action="setup_guide.create", entity_type="setup_guide", entity_id=guide.id,
              data={"event_id": event.id, "scene_id": guide.scene_id, "bom_id": guide.bom_id})
    db.commit()
    return setup_service.setup_guide_out(db, ctx, guide)


def _latest_guide_or_404(db: Session, ctx: OrgContext, event_id: str) -> Any:
    event = get_event_or_404(db, ctx, event_id)
    guide = setup_service.latest_guide(db, event.id)
    if guide is None:
        raise NotFound("setup.not_found")
    return guide


@router.get("/events/{event_id}/setup-guide", response_model=SetupGuideOut)
def get_setup_guide(
    event_id: str, ctx: Annotated[OrgContext, Depends(require("setup.read"))], db: DB
) -> SetupGuideOut:
    """The event's latest setup guide (crew-friendly: no prices)."""
    return setup_service.setup_guide_out(db, ctx, _latest_guide_or_404(db, ctx, event_id))


@router.get(
    "/events/{event_id}/setup-guide/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
                     "description": "Printable setup guide (PDF)"}},
)
def get_setup_guide_pdf(
    event_id: str, ctx: Annotated[OrgContext, Depends(require("setup.read"))], db: DB
) -> Response:
    """Printable setup guide in the request language (current checklist state)."""
    guide = _latest_guide_or_404(db, ctx, event_id)
    pdf = setup_service.setup_pdf(db, ctx, guide)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="setup-guide-{event_id[:8]}.pdf"',
                 "Cache-Control": "private, no-store"},
    )


@router.patch("/checklist-items/{item_id}", response_model=ChecklistUpdateOut)
def update_checklist_item(
    item_id: str, body: ChecklistUpdate, ctx: Annotated[OrgContext, Depends(require("setup.check"))], db: DB
) -> ChecklistUpdateOut:
    """Set ``status`` (todo|done|issue), ``quantity_actual`` and ``notes``; done/issue record who and when."""
    item, guide, _event = setup_service.get_checklist_item_or_404(db, ctx, item_id)
    fields = {key: getattr(body, key) for key in body.model_fields_set}
    setup_service.update_checklist_item(db, ctx, item, fields)
    db.commit()
    return _checklist_out(db, ctx, item, guide)


@router.post("/checklist-items/{item_id}/photo", response_model=ChecklistUpdateOut)
def upload_checklist_photo(
    item_id: str,
    ctx: Annotated[OrgContext, Depends(require("setup.check"))],
    db: DB,
    file: Annotated[UploadFile, File(description="Confirmation photo (JPEG/PNG/WebP/HEIC); people are masked")],
) -> ChecklistUpdateOut:
    """Attach a privacy-masked confirmation photo; marks the item done unless it has an issue."""
    item, guide, _event = setup_service.get_checklist_item_or_404(db, ctx, item_id)
    settings = get_settings()
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise PayloadTooLarge("payload_too_large", params={"max_mb": settings.MAX_UPLOAD_MB})
    setup_service.attach_photo(db, ctx, item, guide, data)
    db.commit()
    return _checklist_out(db, ctx, item, guide)


def _checklist_out(db: Session, ctx: OrgContext, item: Any, guide: Any) -> ChecklistUpdateOut:
    db.refresh(item)
    return setup_service.checklist_update_out(db, ctx, item, guide)


__all__ = ["router"]
