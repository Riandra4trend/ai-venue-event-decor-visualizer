"""Job status endpoints (ARCHITECTURE §2.8): ``GET /jobs/{id}``, ``POST /jobs/{id}/cancel``.

Jobs are organization-scoped: other organizations' jobs (and system jobs) are 404. Cancelling needs to be
the job's creator or hold ``org.manage``; finished jobs cannot be cancelled (409 ``job.not_cancellable``),
cancelling a cancelled job is idempotent.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import OrgContext, get_ctx, get_db
from app.core.enums import JobStatus
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.i18n import has_message, t
from app.db.models.core import Job
from app.jobs.queue import cancel_job
from app.schemas.common import JobOut

router = APIRouter(prefix="/jobs", tags=["jobs"])


def job_out(job: Job, locale: str | None = None) -> JobOut:
    """``JobOut`` with the error message localized when it is the default text of its code (formatted with
    the stored ``params``, if any)."""
    error: dict[str, Any] | None = dict(job.error) if isinstance(job.error, dict) else None
    if error is not None:
        code = str(error.get("code") or "job.failed")
        message = error.get("message")
        raw_params = error.get("params")
        params: dict[str, Any] = dict(raw_params) if isinstance(raw_params, dict) else {}
        if has_message(code) and (not message or message in (t(code, "en", **params), t(code, "en"))):
            error["message"] = t(code, locale, **params)
    out = JobOut.model_validate(job)
    return out.model_copy(update={"error": error})


def _get_job(db: Session, ctx: OrgContext, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.org_id is None or job.org_id != ctx.org.id:
        raise NotFound("job.not_found")
    return job


@router.get("/{job_id}", response_model=JobOut)
def get_job_status(
    job_id: str,
    ctx: Annotated[OrgContext, Depends(get_ctx)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    """Status, progress, result or error of a background job."""
    return job_out(_get_job(db, ctx, job_id), ctx.locale)


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job_endpoint(
    job_id: str,
    ctx: Annotated[OrgContext, Depends(get_ctx)],
    db: Annotated[Session, Depends(get_db)],
) -> JobOut:
    """Cancel a queued or running job (running handlers stop at their next cancellation check)."""
    job = _get_job(db, ctx, job_id)
    if job.created_by != ctx.user.id and not ctx.can("org.manage"):
        raise Forbidden("auth.forbidden", details={"missing": ["org.manage"]})
    if job.status == JobStatus.cancelled.value:
        return job_out(job, ctx.locale)
    if job.status in (JobStatus.succeeded.value, JobStatus.failed.value):
        raise Conflict("job.not_cancellable", details={"status": job.status})
    if not cancel_job(db, job):
        raise Conflict("job.not_cancellable", details={"status": job.status})
    return job_out(job, ctx.locale)
