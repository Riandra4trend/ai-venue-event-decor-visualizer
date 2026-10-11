"""Background jobs (ARCHITECTURE §2.8).

Convenience re-exports::

    from app.jobs import JobContext, JobFailure, RetryableJobError, enqueue, job_handler
"""

from app.jobs.queue import (
    JobCancelled,
    JobContext,
    JobFailure,
    RetryableJobError,
    backoff_seconds,
    cancel_job,
    enqueue,
    get_job,
    recover_stale,
)
from app.jobs.registry import get_handler, job_handler, registered_types

__all__ = [
    "JobCancelled",
    "JobContext",
    "JobFailure",
    "RetryableJobError",
    "backoff_seconds",
    "cancel_job",
    "enqueue",
    "get_handler",
    "get_job",
    "job_handler",
    "recover_stale",
    "registered_types",
]
