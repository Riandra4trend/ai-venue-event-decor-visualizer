"""Database-backed job queue (ARCHITECTURE §2.8).

Producer API::

    job = enqueue(db, "photo.analyze", {"photo_id": photo.id}, org_id=ctx.org_id, created_by=ctx.user_id,
                  entity=("photo", photo.id), dedupe_key=f"photo.analyze:{photo.id}")

``enqueue`` commits the caller's session (the job row is atomic with the caller's pending changes).
When ``JOBS_EAGER`` is true (tests) the job is executed inline before ``enqueue`` returns; the returned
job is refreshed and every object of the caller's session is expired, so values changed by the handler
are reloaded on next access.

Handler API (see :mod:`app.jobs.registry`)::

    @job_handler("preview.generate")
    def handle(ctx: JobContext) -> dict:
        with ctx.session() as db: ...          # commit on success
        ctx.progress(0.5, "rendering")
        if ctx.is_cancelled(): return {"cancelled": True}
        raise RetryableJobError("GPU busy")    # retried with backoff min(5·2^attempt, 300) s
        raise JobFailure("preview.no_zones", "No editable zones")   # permanent

Handlers must be idempotent: a job can run again after a worker crash (stale recovery).

Execution semantics: claim is atomic (PostgreSQL ``FOR UPDATE SKIP LOCKED``; SQLite conditional
``UPDATE … WHERE status='queued'`` + rowcount), ``attempts`` is incremented on claim, completion and
failure are only recorded while the job is still ``running`` and locked by the same worker (a cancelled
or recovered job is never overwritten). Unexpected exceptions are treated as retryable; their details are
logged, never stored in ``job.error`` (which is shown to clients). Application errors keep only their
client-safe details (:func:`app.core.errors.public_details`); 5xx details are logged.
"""

from __future__ import annotations

import contextvars
import copy
import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import to_jsonable
from app.core.config import get_settings
from app.core.enums import JobStatus
from app.core.errors import AppError, public_details
from app.core.i18n import t
from app.core.log_throttle import LogThrottle, log_throttled
from app.core.logging import reset_request_id, set_request_id
from app.core.timeutil import ensure_utc, utcnow
from app.db.base import UTCDateTime
from app.db.models.core import Job
from app.db.session import get_engine, session_scope

log = logging.getLogger("app.jobs")

MAX_BACKOFF_SEC = 300
_ACTIVE = (JobStatus.queued.value, JobStatus.running.value)
#: Progress writes and cancellation polls repeat every fraction of a second: while the database is
#: unreachable, one warning per job type per minute is enough.
_DB_HICCUPS = LogThrottle(60.0)
_MAX_EAGER_DEPTH = 8
_eager_depth: contextvars.ContextVar[int] = contextvars.ContextVar("eager_job_depth", default=0)


# ---------------------------------------------------------------------------------------------
# exceptions
# ---------------------------------------------------------------------------------------------
class RetryableJobError(Exception):
    """Transient failure: the job is retried with exponential backoff while attempts remain.

    When attempts are exhausted the job fails with ``code`` (default ``job.retry``) and ``message``.
    """

    def __init__(
        self,
        message: str = "retryable error",
        *,
        code: str = "job.retry",
        details: Any = None,
        params: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.params = dict(params or {})


class JobFailure(Exception):
    """Permanent failure: the job fails immediately with ``code``/``message`` (shown to clients).

    ``message`` defaults to the English text of the i18n key ``code`` formatted with ``params``; the jobs
    API re-localizes such default messages into the request locale (register the key in both locales).
    """

    def __init__(
        self, code: str, message: str | None = None, details: Any = None, *, params: dict[str, Any] | None = None
    ) -> None:
        self.code = code
        self.params = dict(params or {})
        self.message = message or t(code, "en", **self.params)
        self.details = details
        super().__init__(f"{code}: {self.message}")


class JobCancelled(Exception):
    """Raised by :meth:`JobContext.check_cancelled`; the job stays ``cancelled``."""


def backoff_seconds(attempts_made: int) -> int:
    """Delay before the next attempt: ``min(5 · 2^attempt, 300)`` seconds (attempt = attempts so far)."""
    attempts_made = max(0, int(attempts_made))
    if attempts_made >= 10:
        return MAX_BACKOFF_SEC
    return min(5 * 2**attempts_made, MAX_BACKOFF_SEC)


# ---------------------------------------------------------------------------------------------
# worker wake-up (in-process enqueue → idle worker threads poll immediately)
# ---------------------------------------------------------------------------------------------
_cond = threading.Condition()
_generation = 0


def notify_workers() -> None:
    """Wake idle in-process worker threads."""
    global _generation
    with _cond:
        _generation += 1
        _cond.notify_all()


def current_generation() -> int:
    with _cond:
        return _generation


def wait_for_work(seen_generation: int, timeout: float) -> int:
    """Block until :func:`notify_workers` was called after *seen_generation* or *timeout* elapsed."""
    with _cond:
        if _generation == seen_generation:
            _cond.wait(timeout)
        return _generation


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------------------------
# context passed to handlers
# ---------------------------------------------------------------------------------------------
class JobContext:
    """Everything a handler needs: ids, payload, a session factory, progress and cancellation."""

    _PROGRESS_MIN_INTERVAL = 0.2
    _CANCEL_CHECK_INTERVAL = 0.5

    def __init__(self, job: Job, *, worker_id: str) -> None:
        self.job_id: str = job.id
        self.type: str = job.type
        self.payload: dict[str, Any] = copy.deepcopy(job.payload or {})
        self.org_id: str | None = job.org_id
        self.attempt: int = int(job.attempts or 0)
        self.max_attempts: int = int(job.max_attempts or 1)
        self.entity_type: str | None = job.entity_type
        self.entity_id: str | None = job.entity_id
        self.created_by: str | None = job.created_by
        self.worker_id = worker_id
        self.log = logging.LoggerAdapter(logging.getLogger(f"app.jobs.{job.type}"), {"job_id": job.id})
        self._last_progress_write = 0.0
        self._last_progress: tuple[float, str | None] | None = None
        self._last_cancel_check = 0.0
        self._cancelled = False

    @property
    def is_last_attempt(self) -> bool:
        return self.attempt >= self.max_attempts

    @contextmanager
    def session(self) -> Iterator[Session]:
        """``with ctx.session() as db:`` – commit on success, rollback on error."""
        with session_scope() as db:
            yield db

    def progress(self, f: float, msg: str | None = None, *, message: str | None = None) -> None:
        """Report progress ``f`` (0..1, clamped) and an optional short message (``msg`` or ``message``).

        Cheap: writes are throttled to one per 0.2 s unless the message changes or ``f`` reaches 1.
        """
        if message is not None and msg is None:
            msg = message
        message = msg
        try:
            value = float(f)
        except (TypeError, ValueError):
            return
        value = 0.0 if value != value else min(1.0, max(0.0, value))
        msg = message[:500] if isinstance(message, str) else None
        now = time.monotonic()
        last = self._last_progress
        if (
            last is not None
            and last[1] == msg
            and value < 1.0
            and now - self._last_progress_write < self._PROGRESS_MIN_INTERVAL
        ):
            return
        values: dict[str, Any] = {"progress": value}
        if msg is not None:
            values["progress_message"] = msg
        try:
            with session_scope() as db:
                db.execute(
                    update(Job)
                    .where(Job.id == self.job_id, Job.status == JobStatus.running.value)
                    .values(**values)
                    .execution_options(synchronize_session=False)
                )
        except Exception:  # progress is best effort
            log_throttled(self.log, _DB_HICCUPS, f"progress:{self.type}", logging.WARNING,
                          "failed to record progress", exc_info=True)
            return
        self._last_progress_write = now
        self._last_progress = (value, msg)

    def is_cancelled(self) -> bool:
        """True once the job was cancelled (polled from the database at most every 0.5 s)."""
        if self._cancelled:
            return True
        now = time.monotonic()
        if now - self._last_cancel_check < self._CANCEL_CHECK_INTERVAL:
            return False
        self._last_cancel_check = now
        try:
            with session_scope() as db:
                status = db.scalar(select(Job.status).where(Job.id == self.job_id))
        except Exception:
            log_throttled(self.log, _DB_HICCUPS, f"cancel:{self.type}", logging.WARNING,
                          "failed to poll cancellation", exc_info=True)
            return False
        self._cancelled = status in (None, JobStatus.cancelled.value)
        return self._cancelled

    def check_cancelled(self) -> None:
        """Raise :class:`JobCancelled` when the job was cancelled."""
        if self.is_cancelled():
            raise JobCancelled(self.job_id)


# ---------------------------------------------------------------------------------------------
# producer side
# ---------------------------------------------------------------------------------------------
def _active_by_dedupe(db: Session, dedupe_key: str) -> Job | None:
    return db.scalar(
        select(Job)
        .where(Job.dedupe_key == dedupe_key, Job.status.in_(_ACTIVE))
        .order_by(Job.created_at)
        .limit(1)
    )


def enqueue(
    db: Session,
    type: str,
    payload: dict[str, Any] | None,
    *,
    org_id: str | None,
    created_by: str | None = None,
    priority: int = 100,
    max_attempts: int | None = None,
    entity: tuple[str, str] | None = None,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
) -> Job:
    """Create (or de-duplicate) a job, commit, and – with ``JOBS_EAGER`` – run it inline.

    Never raises because of the handler: unknown types fail with ``job.no_handler``.
    """
    if not isinstance(type, str) or not type.strip() or len(type) > 64:
        raise ValueError("job type must be a non-empty string of at most 64 characters")
    data = to_jsonable(dict(payload or {}))
    settings = get_settings()
    attempts_allowed = max(1, int(max_attempts if max_attempts is not None else settings.JOB_MAX_ATTEMPTS))
    entity_type, entity_id = (entity if entity else (None, None))
    if dedupe_key is not None:
        dedupe_key = str(dedupe_key)[:200]
        existing = _active_by_dedupe(db, dedupe_key)
        if existing is not None:
            db.commit()
            return existing

    job = Job(
        org_id=org_id,
        type=type.strip(),
        status=JobStatus.queued.value,
        priority=int(priority),
        payload=data,
        attempts=0,
        max_attempts=attempts_allowed,
        run_after=ensure_utc(run_after),
        entity_type=str(entity_type)[:50] if entity_type else None,
        entity_id=str(entity_id)[:64] if entity_id else None,
        dedupe_key=dedupe_key,
        created_by=created_by,
        progress=0.0,
    )
    if dedupe_key is not None:
        try:
            with db.begin_nested():
                db.add(job)
                db.flush()
        except IntegrityError:
            existing = _active_by_dedupe(db, dedupe_key)
            if existing is None:
                raise
            db.commit()
            return existing
    else:
        db.add(job)
    db.commit()
    notify_workers()

    if settings.JOBS_EAGER:
        run_job_inline(job.id)
        db.expire_all()
        db.refresh(job)
    return job


def get_job(db: Session, job_id: str) -> Job | None:
    return db.get(Job, job_id)


def cancel_job(db: Session, job: Job) -> bool:
    """Cancel a queued or running job (running handlers notice via ``ctx.is_cancelled()``).

    Returns ``True`` when the job is cancelled afterwards (also if it already was), ``False`` when it had
    already finished. Commits.
    """
    now = utcnow()
    result = db.execute(
        update(Job)
        .where(Job.id == job.id, Job.status.in_(_ACTIVE))
        .values(status=JobStatus.cancelled.value, finished_at=now, progress_message=None)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.refresh(job)
    return result.rowcount == 1 or job.status == JobStatus.cancelled.value


# ---------------------------------------------------------------------------------------------
# consumer side
# ---------------------------------------------------------------------------------------------
def _is_postgres() -> bool:
    return get_engine().dialect.name == "postgresql"


def _ready_filter(now: datetime, ignore_run_after: bool = False) -> list[Any]:
    clauses: list[Any] = [Job.status == JobStatus.queued.value]
    if not ignore_run_after:
        clauses.append(or_(Job.run_after.is_(None), Job.run_after <= now))
    return clauses


def _claim_values(worker_id: str, now: datetime) -> dict[str, Any]:
    from sqlalchemy import func

    return {
        "status": JobStatus.running.value,
        "locked_by": worker_id,
        "locked_at": now,
        "heartbeat_at": now,
        "attempts": Job.attempts + 1,
        "started_at": func.coalesce(Job.started_at, literal(now, UTCDateTime())),
    }


def claim_next(worker_id: str, *, types: list[str] | None = None) -> str | None:
    """Atomically claim the next ready job (lowest priority value, oldest first). Returns its id."""
    now = utcnow()
    with session_scope() as db:
        filters = _ready_filter(now)
        if types:
            filters.append(Job.type.in_(list(types)))
        if _is_postgres():
            job = db.scalar(
                select(Job)
                .where(*filters)
                .order_by(Job.priority, Job.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            db.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(**_claim_values(worker_id, now))
                .execution_options(synchronize_session=False)
            )
            return job.id
        candidates = db.scalars(
            select(Job.id).where(*filters).order_by(Job.priority, Job.created_at).limit(16)
        ).all()
        for job_id in candidates:
            result = db.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == JobStatus.queued.value)
                .values(**_claim_values(worker_id, now))
                .execution_options(synchronize_session=False)
            )
            if result.rowcount == 1:
                return job_id
        return None


def claim_job(job_id: str, worker_id: str, *, ignore_run_after: bool = True) -> bool:
    """Claim one specific queued job (eager execution / tests)."""
    now = utcnow()
    with session_scope() as db:
        result = db.execute(
            update(Job)
            .where(Job.id == job_id, *_ready_filter(now, ignore_run_after=ignore_run_after))
            .values(**_claim_values(worker_id, now))
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1


def heartbeat(worker_id: str, job_ids: list[str] | set[str]) -> int:
    """Refresh ``heartbeat_at`` of running jobs owned by *worker_id*. Returns the number updated."""
    ids = list(job_ids)
    if not ids:
        return 0
    with session_scope() as db:
        result = db.execute(
            update(Job)
            .where(Job.id.in_(ids), Job.status == JobStatus.running.value, Job.locked_by == worker_id)
            .values(heartbeat_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)


def complete(job_id: str, worker_id: str, result: Any = None) -> bool:
    """Mark a running job owned by *worker_id* as succeeded with *result*. Returns ``False`` if it was
    cancelled/recovered meanwhile (the result is then discarded)."""
    if result is not None and not isinstance(result, dict):
        result = {"value": result}
    payload = to_jsonable(result) if result is not None else None
    with session_scope() as db:
        updated = db.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == JobStatus.running.value, Job.locked_by == worker_id)
            .values(
                status=JobStatus.succeeded.value,
                result=payload,
                error=None,
                progress=1.0,
                finished_at=utcnow(),
                locked_by=None,
            )
            .execution_options(synchronize_session=False)
        )
        return updated.rowcount == 1


def fail(
    job_id: str,
    worker_id: str,
    *,
    code: str,
    message: str | None = None,
    details: Any = None,
    retryable: bool = False,
    params: dict[str, Any] | None = None,
) -> str | None:
    """Record a failure. Retryable failures are re-queued with backoff while attempts remain.

    ``job.error`` = ``{code, message, details, attempt}`` (+ ``params`` when given, used by the jobs API to
    localize the message). Returns the job's new status (``None`` if the job is no longer owned by
    *worker_id*).
    """
    now = utcnow()
    with session_scope() as db:
        job = db.scalar(
            select(Job).where(Job.id == job_id).with_for_update()
            if _is_postgres()
            else select(Job).where(Job.id == job_id)
        )
        if job is None or job.status != JobStatus.running.value or job.locked_by != worker_id:
            return job.status if job is not None else None
        clean_params = to_jsonable(dict(params)) if params else None
        error: dict[str, Any] = {
            "code": code,
            "message": (message or t(code, "en", **(params or {})))[:1000],
            "details": to_jsonable(details) if details is not None else None,
            "attempt": job.attempts,
        }
        if clean_params:
            error["params"] = clean_params
        if retryable and job.attempts < job.max_attempts:
            values: dict[str, Any] = {
                "status": JobStatus.queued.value,
                "run_after": now + timedelta(seconds=backoff_seconds(job.attempts)),
                "locked_by": None,
                "locked_at": None,
                "heartbeat_at": None,
                "error": error,
            }
        else:
            values = {
                "status": JobStatus.failed.value,
                "finished_at": now,
                "locked_by": None,
                "error": error,
            }
        db.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == JobStatus.running.value, Job.locked_by == worker_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return str(values["status"])


def release(job_ids: list[str] | set[str], worker_id: str) -> int:
    """Return still-running jobs of a stopping worker to the queue without counting the attempt."""
    ids = list(job_ids)
    if not ids:
        return 0
    with session_scope() as db:
        result = db.execute(
            update(Job)
            .where(Job.id.in_(ids), Job.status == JobStatus.running.value, Job.locked_by == worker_id)
            .values(
                status=JobStatus.queued.value,
                locked_by=None,
                locked_at=None,
                heartbeat_at=None,
                run_after=None,
                attempts=Job.attempts - 1,
            )
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)


def recover_stale(stale_sec: int | None = None) -> int:
    """Re-queue (or fail, when out of attempts) running jobs whose heartbeat is older than *stale_sec*.

    Returns the number of recovered jobs. Safe to run concurrently from several workers.
    """
    seconds = int(stale_sec if stale_sec is not None else get_settings().JOB_STALE_SEC)
    now = utcnow()
    cutoff = now - timedelta(seconds=seconds)
    recovered = 0
    with session_scope() as db:
        rows = db.execute(
            select(Job.id, Job.attempts, Job.max_attempts, Job.heartbeat_at, Job.locked_at).where(
                Job.status == JobStatus.running.value,
                or_(
                    Job.heartbeat_at < cutoff,
                    (Job.heartbeat_at.is_(None) & (Job.locked_at < cutoff)),
                    (Job.heartbeat_at.is_(None) & Job.locked_at.is_(None)),
                ),
            )
        ).all()
        for job_id, attempts, max_attempts, hb, locked_at in rows:
            stale_guard = (
                Job.heartbeat_at < cutoff
                if hb is not None
                else (Job.heartbeat_at.is_(None) & or_(Job.locked_at.is_(None), Job.locked_at < cutoff))
            )
            error = {
                "code": "job.stale",
                "message": t("job.stale", "en"),
                "details": None,
                "attempt": attempts,
            }
            if attempts < max_attempts:
                values: dict[str, Any] = {
                    "status": JobStatus.queued.value,
                    "locked_by": None,
                    "locked_at": None,
                    "heartbeat_at": None,
                    "run_after": None,
                    "error": error,
                }
            else:
                values = {
                    "status": JobStatus.failed.value,
                    "locked_by": None,
                    "finished_at": now,
                    "error": error,
                }
            result = db.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == JobStatus.running.value, stale_guard)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount == 1:
                recovered += 1
                log.warning("recovered stale job %s (%s)", job_id, values["status"])
    return recovered


def execute_job(job_id: str, worker_id: str) -> str | None:
    """Run the handler of an already-claimed job and record the outcome. Returns the final status."""
    from app.jobs.registry import get_handler

    token = set_request_id(f"job-{job_id[:12]}")
    try:
        with session_scope() as db:
            job = db.get(Job, job_id)
            if job is None:
                return None
            db.expunge(job)
        if job.status != JobStatus.running.value or job.locked_by != worker_id:
            return job.status
        handler = get_handler(job.type)
        if handler is None:
            log.error("no handler registered for job type %r (job %s)", job.type, job_id)
            return fail(job_id, worker_id, code="job.no_handler", details={"type": job.type}, retryable=False)
        ctx = JobContext(job, worker_id=worker_id)
        started = time.perf_counter()
        try:
            result = handler(ctx)
        except JobCancelled:
            log.info("job %s (%s) stopped after cancellation", job_id, job.type)
            with session_scope() as db:
                status = db.scalar(select(Job.status).where(Job.id == job_id))
            return status
        except JobFailure as exc:
            log.info("job %s (%s) failed permanently: %s", job_id, job.type, exc.code)
            return fail(job_id, worker_id, code=exc.code, message=exc.message, details=exc.details, params=exc.params)
        except RetryableJobError as exc:
            log.warning("job %s (%s) attempt %s failed (retryable): %s", job_id, job.type, ctx.attempt, exc.code)
            log.debug("job %s retryable failure detail", job_id, exc_info=exc)
            return fail(
                job_id, worker_id, code=exc.code, message=exc.message, details=exc.details, params=exc.params,
                retryable=True,
            )
        except AppError as exc:
            # Errors from shared helpers (get_photo_or_404 → NotFound, BadRequest, ProviderUnavailable …):
            # client errors fail permanently with their own code; 429/5xx are transient and retried.
            transient = exc.status >= 500 or exc.status == 429
            log.log(
                logging.WARNING if transient else logging.INFO,
                "job %s (%s) attempt %s failed with %s (%s)%s", job_id, job.type, ctx.attempt, exc.code, exc.status,
                f" details={exc.details}" if exc.status >= 500 and exc.details is not None else "",
            )
            return fail(
                job_id, worker_id, code=exc.code, message=exc.message("en"), details=public_details(exc),
                params=exc.params, retryable=transient,
            )
        except Exception as exc:
            log.error("job %s (%s) attempt %s crashed (%s)", job_id, job.type, ctx.attempt, type(exc).__name__,
                      exc_info=exc)
            return fail(job_id, worker_id, code="job.failed", retryable=True)
        elapsed = time.perf_counter() - started
        if complete(job_id, worker_id, result):
            log.info("job %s (%s) succeeded in %.2fs", job_id, job.type, elapsed)
            return JobStatus.succeeded.value
        with session_scope() as db:
            return db.scalar(select(Job.status).where(Job.id == job_id))
    finally:
        reset_request_id(token)


def run_job_inline(job_id: str) -> str | None:
    """Eager mode: execute *job_id* in the calling thread, retrying immediately while attempts remain."""
    depth = _eager_depth.get()
    if depth >= _MAX_EAGER_DEPTH:
        log.warning("eager job nesting too deep; leaving job %s queued", job_id)
        return JobStatus.queued.value
    token = _eager_depth.set(depth + 1)
    worker_id = f"eager:{uuid.uuid4().hex[:8]}"
    status: str | None = None
    try:
        for _ in range(64):
            if not claim_job(job_id, worker_id, ignore_run_after=True):
                break
            status = execute_job(job_id, worker_id)
            if status != JobStatus.queued.value:
                break
    finally:
        _eager_depth.reset(token)
    return status


__all__ = [
    "JobCancelled",
    "JobContext",
    "JobFailure",
    "RetryableJobError",
    "backoff_seconds",
    "cancel_job",
    "claim_job",
    "claim_next",
    "complete",
    "default_worker_id",
    "enqueue",
    "execute_job",
    "fail",
    "get_job",
    "heartbeat",
    "notify_workers",
    "recover_stale",
    "release",
    "run_job_inline",
    "wait_for_work",
]
