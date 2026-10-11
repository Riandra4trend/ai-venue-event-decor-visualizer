"""Job handler ``preview.generate`` (B5): renders the variations of a ``Generation`` (see
:mod:`app.services.previews.pipeline`)."""

from __future__ import annotations

from typing import Any

from app.jobs.queue import JobContext
from app.jobs.registry import job_handler


@job_handler("preview.generate")
def handle_preview_generate(ctx: JobContext) -> dict[str, Any]:
    from app.services.previews.pipeline import run_generation

    return run_generation(ctx)
