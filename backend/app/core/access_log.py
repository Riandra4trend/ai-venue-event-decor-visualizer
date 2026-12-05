from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from app.core.format import NOT_SET
from app.core.log_redact import redact_text

ACCESS_LOGGER = "app.access"
EVENT_HTTP_REQUEST = "http.request"
EVENT_WS_SESSION = "ws.session"
METHOD_WEBSOCKET = "WS"
SCOPE_WEBSOCKET = "websocket"
STATUS_WS_ACCEPTED = 101
STATUS_WS_DENIED = 403
QUIET_ROUTES: frozenset[str] = frozenset({"/api/health", "/api/healthz"})

access_log = logging.getLogger(ACCESS_LOGGER)


def _fill(template: str, params: Mapping[str, Any]) -> str | None:
    try:
        return template.format_map({str(key): str(value) for key, value in params.items()})
    except (KeyError, IndexError, ValueError):
        return None


def route_template(scope: Mapping[str, Any]) -> str:
    path = str(scope.get("path") or "")
    template = getattr(scope.get("route"), "path_format", None)
    if isinstance(template, str) and template:
        filled = _fill(template, scope.get("path_params") or {})
        if filled is not None and path.endswith(filled):
            return path[: len(path) - len(filled)] + template
    return redact_text(path)


def access_level(route: str, status: int) -> int:
    if route in QUIET_ROUTES:
        return logging.DEBUG
    return logging.WARNING if status >= 500 else logging.INFO


def log_access(scope: Mapping[str, Any], status: int, duration_ms: float) -> None:
    websocket = scope.get("type") == SCOPE_WEBSOCKET
    method = METHOD_WEBSOCKET if websocket else str(scope.get("method") or NOT_SET)
    route = route_template(scope)
    level = access_level(route, status)
    if not access_log.isEnabledFor(level):
        return
    access_log.log(
        level,
        "%s %s %s %.1fms",
        method,
        route,
        status,
        duration_ms,
        extra={
            "event": EVENT_WS_SESSION if websocket else EVENT_HTTP_REQUEST,
            "method": method,
            "route": route,
            "status": status,
            "duration_ms": round(duration_ms, 1),
        },
    )


__all__ = ["ACCESS_LOGGER", "QUIET_ROUTES", "access_level", "log_access", "route_template"]
