"""The proposal shared with the client (``GET /public/share/{token}/proposal``).

Available when a quote of the link's event has ``share_with_client = true`` and ``proposal.status = "ready"``
with a PDF (§4.16; produced by B8 – while a regeneration is queued the status is ``queued`` and the proposal is
hidden). The most recently updated such quote wins. Only the quote number, total, currency, validity date and
a signed PDF URL are exposed (never the BOM, line prices or the draft text).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.core.timeutil import ensure_utc, parse_iso
from app.db.models.quote import Quote
from app.db.models.share import ShareLink
from app.schemas.share import ShareProposalOut
from app.services.share.common import UrlSigner


def find_shared_proposal(db: Session, link: ShareLink) -> Quote | None:
    quotes = db.scalars(
        select(Quote)
        .where(Quote.event_id == link.event_id, Quote.org_id == link.org_id, Quote.share_with_client.is_(True))
        .order_by(Quote.updated_at.desc(), Quote.created_at.desc(), Quote.id.desc())
    ).all()
    for quote in quotes:
        proposal = quote.proposal if isinstance(quote.proposal, dict) else {}
        pdf_key = proposal.get("pdf_key")
        if proposal.get("status") == "ready" and isinstance(pdf_key, str) and pdf_key:
            return quote
    return None


def _generated_at(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return ensure_utc(value)
    if isinstance(value, str):
        try:
            return parse_iso(value)
        except ValueError:
            return None
    return None


def shared_proposal(db: Session, link: ShareLink) -> ShareProposalOut:
    """404 ``share.no_proposal`` unless a ready proposal is shared with the client."""
    quote = find_shared_proposal(db, link)
    if quote is None:
        raise NotFound("share.no_proposal")
    proposal = quote.proposal if isinstance(quote.proposal, dict) else {}
    pdf_key = proposal.get("pdf_key")
    return ShareProposalOut(
        quote_number=quote.number,
        total=int(quote.total or 0),
        currency=quote.currency or "IDR",
        valid_until=quote.valid_until,
        pdf_url=UrlSigner()(pdf_key) if isinstance(pdf_key, str) else None,
        generated_at=_generated_at(proposal.get("generated_at")),
    )


__all__ = ["find_shared_proposal", "shared_proposal"]
