"""``GET /api/health`` (readiness: database round trip) and ``GET /api/healthz`` (liveness).

Both are public, so they only name the build (``version``) and never the environment, module names,
thread counts or error text; the cause of a failure goes to the log.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.log_throttle import LogThrottle, log_throttled
from app.core.timeutil import utcnow
from app.core.version import app_version
from app.db.session import ping_db
from app.schemas.common import HealthOut, LivenessOut

log = logging.getLogger(__name__)

#: Mounted at /api (not /api/v1).
API_PREFIX = "/api"
#: Monitors poll every few seconds: one error line per minute while the database stays down.
_DB_DOWN_LOG = LogThrottle(60.0)

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=LivenessOut)
def liveness() -> LivenessOut:
    """The process is up and serving requests (no dependency is checked)."""
    return LivenessOut(version=app_version())


@router.get(
    "/health",
    response_model=HealthOut,
    responses={503: {"model": HealthOut, "description": "Database unavailable"}},
)
def health(request: Request) -> JSONResponse | HealthOut:
    """Service health: ``ok`` (all good), ``degraded`` (some feature modules failed to load) or ``error``
    (database unreachable → HTTP 503)."""
    details: dict[str, object] = {}
    db_status = "ok"
    try:
        ping_db()
    except Exception as exc:
        log_throttled(log, _DB_DOWN_LOG, "db", logging.ERROR, "health check: database unavailable (%s)",
                      type(exc).__name__, exc_info=True)
        db_status = "error"
    import_errors = getattr(request.app.state, "router_import_errors", None) or {}
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        details["worker"] = {"running": bool(worker.is_running)}
    status = "error" if db_status == "error" else ("degraded" if import_errors else "ok")
    body = HealthOut(
        status=status,  # type: ignore[arg-type]
        db=db_status,  # type: ignore[arg-type]
        version=app_version(),
        time=utcnow(),
        details=details,
    )
    if status == "error":
        return JSONResponse(status_code=503, content=body.model_dump(mode="json"))
    return body
