"""``GET /api/health`` – liveness/readiness including a database round trip."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.db.session import ping_db
from app.schemas.common import HealthOut

log = logging.getLogger(__name__)

#: Mounted at /api (not /api/v1).
API_PREFIX = "/api"

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthOut,
    responses={503: {"model": HealthOut, "description": "Database unavailable"}},
)
def health(request: Request) -> JSONResponse | HealthOut:
    """Service health: ``ok`` (all good), ``degraded`` (some feature modules failed to load) or ``error``
    (database unreachable → HTTP 503)."""
    settings = get_settings()
    details: dict[str, object] = {}
    db_status = "ok"
    try:
        ping_db()
    except Exception as exc:
        log.error("health check: database unavailable: %s", type(exc).__name__)
        db_status = "error"
    import_errors = getattr(request.app.state, "router_import_errors", None) or {}
    if import_errors:
        details["router_import_errors"] = sorted(import_errors)
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        details["worker"] = {"running": bool(worker.is_running), "threads": worker.concurrency}
    status = "error" if db_status == "error" else ("degraded" if import_errors else "ok")
    body = HealthOut(
        status=status,  # type: ignore[arg-type]
        db=db_status,  # type: ignore[arg-type]
        version=__version__,
        env=settings.ENV,
        time=utcnow(),
        details=details,
    )
    if status == "error":
        return JSONResponse(status_code=503, content=body.model_dump(mode="json"))
    return body
