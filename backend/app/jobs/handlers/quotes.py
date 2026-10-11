"""Job ``quote.proposal`` (B8, DV-FR-61): proposal text (Gemini lite, template fallback) + PDF.

Payload: ``{"quote_id", "request_id"}``. Only the latest request of a quote writes its result (an older job
that finishes later is discarded as ``superseded``). On a permanent failure, or when the last attempt fails,
``Quote.proposal.status`` becomes ``failed``.
"""

from __future__ import annotations

from typing import Any

from app.core.errors import AppError
from app.jobs import JobContext, JobFailure, job_handler
from app.services.quotes.proposal import cleanup_previous_pdf, mark_failed, run_proposal_job


@job_handler("quote.proposal")
def generate_quote_proposal(ctx: JobContext) -> dict[str, Any]:
    quote_id = str(ctx.payload.get("quote_id") or "")
    request_id = str(ctx.payload.get("request_id") or "")
    if not quote_id or not request_id:
        raise JobFailure("quote.not_found", details={"payload": "quote_id and request_id are required"})
    ctx.progress(0.1, "proposal")
    try:
        with ctx.session() as db:
            result = run_proposal_job(db, quote_id=quote_id, request_id=request_id, job_id=ctx.job_id)
    except Exception as exc:
        permanent = isinstance(exc, JobFailure) or (
            isinstance(exc, AppError) and exc.status < 500 and exc.status != 429
        )
        if permanent or ctx.is_last_attempt:
            code = getattr(exc, "code", None) or "quote.proposal_failed"
            with ctx.session() as db:
                mark_failed(db, quote_id=quote_id, request_id=request_id, job_id=ctx.job_id, code=str(code))
        raise
    if not result.get("superseded"):
        with ctx.session() as db:
            cleanup_previous_pdf(db, quote_id)
    ctx.progress(1.0, "done")
    return result
