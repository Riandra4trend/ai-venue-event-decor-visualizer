"""API response builders of the quotes package (signed URLs, localized names, derived fields)."""

from __future__ import annotations

import logging
from collections import OrderedDict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.i18n import t
from app.core.timeutil import parse_iso
from app.db.models import (
    BillOfMaterials,
    BomLine,
    CatalogItem,
    CatalogVariant,
    Event,
    Job,
    Organization,
    Package,
    Quote,
    Scene,
)
from app.schemas.quotes import (
    BomAreaOut,
    BomBasisOut,
    BomInputs,
    BomLineOut,
    BomOut,
    BomSummaryOut,
    BomWarningOut,
    ProposalOut,
    ProposalText,
    QuoteDiscountOut,
    QuoteFeeOut,
    QuoteLineOut,
    QuoteOut,
    QuotePackageOut,
    QuoteSummaryOut,
)
from app.services.quotes.bom import bom_lines
from app.services.quotes.labels import area_key, area_name, unit_label
from app.services.quotes.money import format_number
from app.services.quotes.quotes import effective_status, org_today, package_terms, priced_lines
from app.storage import get_storage

log = logging.getLogger(__name__)


def _url(key: str | None, download_name: str | None = None) -> str | None:
    if not key:
        return None
    try:
        return get_storage().url(key, download_name=download_name)
    except Exception:  # noqa: BLE001 - a broken key never breaks a response
        log.warning("cannot sign URL for %s", key)
        return None


# ---------------------------------------------------------------------------------------------
# BOM
# ---------------------------------------------------------------------------------------------
def render_warning(warning: dict[str, Any], locale: str) -> BomWarningOut:
    params = dict(warning.get("params") or {})
    shown: dict[str, Any] = {}
    for key, value in params.items():
        if key == "measurement":
            shown[key] = t(f"bom.measurement.{value}", locale)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            shown[key] = format_number(value, locale)
        else:
            shown[key] = value
    code = str(warning.get("code") or "")
    return BomWarningOut(code=code, message=t(code, locale, **shown), params=params, item_id=warning.get("item_id"))


def _scene_brief(db: Session, scene_id: str) -> tuple[str | None, str | None]:
    scene = db.get(Scene, scene_id)
    return (scene.label, scene.name) if scene is not None else (None, None)


def _bom_counts(bom: BillOfMaterials, lines: list[BomLine]) -> dict[str, int]:
    return {
        "line_count": len(lines),
        "subtotal": sum(int(line.line_total) for line in lines),
        "stock_warning_count": sum(1 for line in lines if line.stock_warning),
        "warning_count": len(bom.warnings or []),
    }


def bom_summary_out(db: Session, bom: BillOfMaterials) -> BomSummaryOut:
    lines = bom_lines(db, bom)
    label, name = _scene_brief(db, bom.scene_id)
    return BomSummaryOut(
        id=bom.id, event_id=bom.event_id, scene_id=bom.scene_id, scene_label=label, scene_name=name,
        scene_version_number=bom.scene_version_number, status=bom.status, created_by=bom.created_by,
        created_at=bom.created_at, updated_at=bom.updated_at, **_bom_counts(bom, lines),
    )


def _line_images(db: Session, lines: list[BomLine]) -> dict[str, str | None]:
    item_ids = {line.catalog_item_id for line in lines if line.catalog_item_id}
    variant_ids = {line.variant_id for line in lines if line.variant_id}
    items = {i.id: i for i in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(item_ids)))} if item_ids else {}
    variants = ({v.id: v for v in db.scalars(select(CatalogVariant).where(CatalogVariant.id.in_(variant_ids)))}
                if variant_ids else {})
    out: dict[str, str | None] = {}
    for line in lines:
        variant = variants.get(line.variant_id) if line.variant_id else None
        item = items.get(line.catalog_item_id) if line.catalog_item_id else None
        key = (variant.image_key if variant is not None and variant.image_key else None) or (
            item.cover_image_key if item is not None else None)
        out[line.id] = _url(key)
    return out


def bom_line_out(line: BomLine, locale: str, image_url: str | None = None) -> BomLineOut:
    basis = dict(line.basis or {})
    formula = basis.get("formula") if isinstance(basis.get("formula"), dict) else {}
    basis["formula"] = {"en": str(formula.get("en") or ""), "id": str(formula.get("id") or "")}
    if not isinstance(basis.get("inputs"), dict):
        basis["inputs"] = {}
    if not isinstance(basis.get("placement_ids"), list):
        basis.pop("placement_ids", None)
    return BomLineOut(
        id=line.id,
        bom_id=line.bom_id,
        catalog_item_id=line.catalog_item_id,
        variant_id=line.variant_id,
        description=line.description,
        area_label=line.area_label,
        area_name=area_name(line.area_label, locale),
        unit=line.unit,
        unit_name=unit_label(line.unit, locale),
        quantity=float(line.quantity),
        computed_quantity=float(line.computed_quantity),
        is_overridden=abs(float(line.quantity) - float(line.computed_quantity)) > 1e-9,
        quantity_rule=line.quantity_rule,
        basis=BomBasisOut.model_validate(basis),
        formula=basis["formula"].get(locale) or basis["formula"].get("en") or "",
        unit_price=int(line.unit_price),
        pricing_mode=line.pricing_mode,
        line_total=int(line.line_total),
        override_reason=line.override_reason,
        is_manual=bool(line.is_manual),
        stock_qty_snapshot=line.stock_qty_snapshot,
        stock_warning=bool(line.stock_warning),
        image_url=image_url,
        sort_order=line.sort_order,
    )


def _areas(lines: list[BomLine], locale: str) -> list[BomAreaOut]:
    groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for line in lines:
        key = area_key(line.area_label)
        group = groups.setdefault(key, {"label": line.area_label, "ids": [], "subtotal": 0})
        group["ids"].append(line.id)
        group["subtotal"] += int(line.line_total)
    return [
        BomAreaOut(area_label=g["label"], area_name=area_name(g["label"], locale), line_ids=g["ids"], subtotal=g["subtotal"])
        for g in groups.values()
    ]


def bom_out(db: Session, bom: BillOfMaterials, locale: str) -> BomOut:
    lines = bom_lines(db, bom)
    images = _line_images(db, lines)
    label, name = _scene_brief(db, bom.scene_id)
    inputs = BomInputs.model_validate(bom.inputs or {})
    return BomOut(
        id=bom.id, event_id=bom.event_id, scene_id=bom.scene_id, scene_label=label, scene_name=name,
        scene_version_number=bom.scene_version_number, status=bom.status, created_by=bom.created_by,
        created_at=bom.created_at, updated_at=bom.updated_at, **_bom_counts(bom, lines),
        inputs=inputs,
        warnings=[render_warning(w, locale) for w in (bom.warnings or []) if isinstance(w, dict)],
        lines=[bom_line_out(line, locale, images.get(line.id)) for line in lines],
        areas=_areas(lines, locale),
    )


# ---------------------------------------------------------------------------------------------
# quotes
# ---------------------------------------------------------------------------------------------
def _proposal_status(quote: Quote) -> str:
    status = (quote.proposal or {}).get("status")
    return status if status in ("none", "queued", "ready", "failed") else "none"


def _summary_fields(quote: Quote, org: Organization) -> dict[str, Any]:
    status = effective_status(quote, org_today(org))
    return {
        "id": quote.id,
        "event_id": quote.event_id,
        "bom_id": quote.bom_id,
        "number": quote.number,
        "status": status,
        "stored_status": quote.status,
        "is_expired": status == "expired",
        "currency": quote.currency,
        "package_id": quote.package_id,
        "subtotal": int(quote.subtotal),
        "package_discount": int(quote.package_discount),
        "discount_total": int(quote.discount_total),
        "fees_total": int(quote.fees_total),
        "taxable_base": int(quote.taxable_base),
        "tax_rate_bp": int(quote.tax_rate_bp),
        "tax_amount": int(quote.tax_amount),
        "total": int(quote.total),
        "deposit_pct": float(quote.deposit_pct),
        "deposit_amount": int(quote.deposit_amount),
        "valid_until": quote.valid_until,
        "share_with_client": bool(quote.share_with_client),
        "proposal_status": _proposal_status(quote),
        "created_by": quote.created_by,
        "created_at": quote.created_at,
        "updated_at": quote.updated_at,
    }


def quote_summary_out(quote: Quote, org: Organization) -> QuoteSummaryOut:
    return QuoteSummaryOut(**_summary_fields(quote, org))


def quote_out(db: Session, quote: Quote, org: Organization, locale: str) -> QuoteOut:
    bom = db.get(BillOfMaterials, quote.bom_id)
    lines = bom_lines(db, bom) if bom is not None else []
    package = db.get(Package, quote.package_id) if quote.package_id else None
    if package is not None and package.org_id != org.id:
        package = None
    terms = package_terms(db, package)
    matched = {line.id for line in priced_lines(lines) if terms is not None and terms.matches(line)}
    event = db.get(Event, quote.event_id)
    package_out = None
    if package is not None:
        package_out = QuotePackageOut(
            id=package.id, name=package.name,
            price=int(package.price) if package.price is not None else None,
            discount_pct=float(package.discount_pct) if package.discount_pct is not None else None,
            matched_total=sum(int(line.line_total) for line in lines if line.id in matched),
            matched_line_ids=[line.id for line in lines if line.id in matched],
        )
    discounts = []
    for d in quote.discounts or []:
        if isinstance(d, dict):
            discounts.append(QuoteDiscountOut(label=str(d.get("label") or ""),
                                              type="pct" if d.get("type") == "pct" else "fixed",
                                              value=float(d.get("value") or 0), amount=int(d.get("amount") or 0)))
    fees = [QuoteFeeOut(label=str(f.get("label") or ""), amount=int(f.get("amount") or 0))
            for f in quote.fees or [] if isinstance(f, dict)]
    return QuoteOut(
        **_summary_fields(quote, org),
        discounts=discounts,
        fees=fees,
        notes=quote.notes,
        package=package_out,
        bom_status=bom.status if bom is not None else "draft",
        event_status=event.status if event is not None else "",
        lines=[
            QuoteLineOut(
                bom_line_id=line.id, catalog_item_id=line.catalog_item_id, variant_id=line.variant_id,
                description=line.description, area_label=line.area_label, area_name=area_name(line.area_label, locale),
                unit=line.unit, unit_name=unit_label(line.unit, locale), quantity=float(line.quantity),
                unit_price=int(line.unit_price), line_total=int(line.line_total), pricing_mode=line.pricing_mode,
                is_manual=bool(line.is_manual), in_package=line.id in matched,
            )
            for line in lines
        ],
    )


def latest_proposal_job_id(db: Session, quote_id: str) -> str | None:
    """Id of the newest ``quote.proposal`` job of *quote_id* (the job id is written into the proposal JSON
    only by the job itself, to avoid a read-modify-write race with the worker)."""
    return db.scalar(
        select(Job.id)
        .where(Job.entity_type == "quote", Job.entity_id == quote_id, Job.type == "quote.proposal")
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )


def proposal_out(quote: Quote, *, job_id: str | None = None) -> ProposalOut:
    proposal = dict(quote.proposal or {})
    text = proposal.get("text") if isinstance(proposal.get("text"), dict) else None
    pdf_key = proposal.get("pdf_key") if isinstance(proposal.get("pdf_key"), str) else None
    generated = None
    if isinstance(proposal.get("generated_at"), str):
        try:
            generated = parse_iso(proposal["generated_at"])
        except ValueError:
            generated = None
    source = proposal.get("source") if proposal.get("source") in ("gemini", "template", "mixed") else None
    return ProposalOut(
        quote_id=quote.id,
        status=_proposal_status(quote),
        locale=proposal.get("locale"),
        text=ProposalText(**{k: str(text.get(k) or "") for k in ("intro", "concept", "closing")}) if text else None,
        source=source,
        model=proposal.get("model"),
        pdf_url=_url(pdf_key),
        pdf_download_url=_url(pdf_key, download_name=f"{quote.number}-proposal.pdf") if pdf_key else None,
        generated_at=generated,
        job_id=proposal.get("job_id") or job_id,
        scene_ids=[s for s in (proposal.get("scene_ids") or []) if isinstance(s, str)],
        share_with_client=bool(quote.share_with_client),
        error=proposal.get("error") if isinstance(proposal.get("error"), dict) else None,
    )


__all__ = [
    "bom_line_out",
    "bom_out",
    "bom_summary_out",
    "latest_proposal_job_id",
    "proposal_out",
    "quote_out",
    "quote_summary_out",
    "render_warning",
]
