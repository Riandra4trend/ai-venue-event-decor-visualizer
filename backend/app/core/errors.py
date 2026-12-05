"""Application errors and their JSON rendering (ARCHITECTURE §2.5).

Raise :class:`AppError` (or a subclass) anywhere in request handling::

    raise NotFound("venue.not_found")
    raise Conflict("scene.revision_conflict", details={"scene": scene_out.model_dump(mode="json")})
    raise PayloadTooLarge("payload_too_large", params={"max_mb": 25})

Every error response has the body ``{"error": {"code", "message", "details", "request_id"}}`` where
``message`` is ``t(message_key or code, request_locale, **params)`` and ``request_id`` matches the
``X-Request-ID`` response header. Request validation errors become 422 ``validation_error`` with
``details=[{loc, msg, type}]`` (``msg`` localized from the Pydantic ``type``); anything unhandled becomes a
500 ``internal_error`` whose details are logged (with the request id) but never returned. For 5xx
application errors only :data:`PUBLIC_5XX_DETAIL_KEYS` reach the client (see :func:`public_details`); the
full details are logged.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError, WebSocketRequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.access_log import route_template
from app.core.i18n import has_message, match_locale, normalize_locale, parse_accept_language, t
from app.core.logging import get_request_id
from app.core.validation_messages import localized_details

log = logging.getLogger("app.errors")

EVENT_APP_ERROR = "http.app_error"
EVENT_UNHANDLED_ERROR = "http.unhandled_error"
#: Detail keys of 5xx errors that are safe for clients (provider names with reason codes, the AI
#: capability, the model id). Everything else (internal paths, provider bodies, exception text, setting
#: names) is logged only.
PUBLIC_5XX_DETAIL_KEYS: frozenset[str] = frozenset({"kind", "providers", "model"})


class AppError(Exception):
    """Base application error rendered as ``{"error": {...}}``.

    :param code: stable machine-readable code (``"venue.not_found"``); also the default message key.
    :param message_key: i18n key when it differs from *code*.
    :param status: HTTP status (defaults to the subclass' status, 400 for ``AppError``).
    :param params: ``str.format`` parameters for the message.
    :param details: JSON-serialisable extra data for clients (never secrets).
    :param headers: extra response headers (e.g. ``Retry-After``).
    """

    status: int = 400

    def __init__(
        self,
        code: str,
        message_key: str | None = None,
        status: int | None = None,
        params: dict[str, Any] | None = None,
        details: Any = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.code = code
        self.message_key = message_key or code
        if status is not None:
            self.status = int(status)
        self.params = dict(params or {})
        self.details = details
        self.headers = dict(headers or {})
        super().__init__(code)

    def message(self, locale: str | None = None) -> str:
        """Localized message for *locale*."""
        return t(self.message_key, locale, **self.params)

    def to_dict(self, locale: str | None = None) -> dict[str, Any]:
        """``{"code", "message", "details"}`` (the value of the top-level ``error`` key)."""
        return {"code": self.code, "message": self.message(locale), "details": self.details}

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"{type(self).__name__}(code={self.code!r}, status={self.status})"


class BadRequest(AppError):
    status = 400


class Unauthorized(AppError):
    status = 401

    def __init__(self, code: str = "auth.unauthorized", *args: Any, **kwargs: Any) -> None:
        super().__init__(code, *args, **kwargs)
        self.headers.setdefault("WWW-Authenticate", "Bearer")


class Forbidden(AppError):
    status = 403


class NotFound(AppError):
    status = 404


class Conflict(AppError):
    status = 409


class Gone(AppError):
    status = 410


class ValidationFailed(AppError):
    status = 422


class PayloadTooLarge(AppError):
    status = 413


class UnsupportedMedia(AppError):
    status = 415


class RateLimited(AppError):
    status = 429

    def __init__(self, code: str = "rate_limited", *args: Any, retry_after: int | None = None, **kwargs: Any) -> None:
        super().__init__(code, *args, **kwargs)
        if retry_after is not None:
            retry_after = max(1, int(retry_after))
            self.headers.setdefault("Retry-After", str(retry_after))
            self.params.setdefault("retry_after", retry_after)
        self.params.setdefault("retry_after", self.headers.get("Retry-After", "60"))


class ProviderUnavailable(AppError):
    status = 503


# ---------------------------------------------------------------------------------------------
# locale resolution for error rendering
# ---------------------------------------------------------------------------------------------
def request_locale(request: Request) -> str:
    """Best locale for *request*: resolved by dependencies, else ``?lang``, ``Accept-Language``, default."""
    state_locale = getattr(request.state, "locale", None)
    if state_locale:
        return normalize_locale(state_locale)
    loc = match_locale(request.query_params.get("lang"))
    if loc:
        return loc
    loc = parse_accept_language(request.headers.get("accept-language"))
    return loc or normalize_locale(None)


def error_body(code: str, message: str, details: Any = None, request_id: str | None = None) -> dict[str, Any]:
    """The standard error envelope."""
    return {"error": {"code": code, "message": message, "details": details, "request_id": request_id}}


def public_details(exc: AppError) -> Any:
    """``exc.details`` as clients may see them: unchanged below 500, reduced to the allowed keys above."""
    if exc.status < 500 or exc.details is None:
        return exc.details
    if not isinstance(exc.details, dict):
        return None
    allowed = {key: value for key, value in exc.details.items() if key in PUBLIC_5XX_DETAIL_KEYS}
    return allowed or None


def error_response(
    request: Request, code: str, status: int, *, details: Any = None, params: dict[str, Any] | None = None,
    message_key: str | None = None, headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build a localized error ``JSONResponse`` outside of exception flow."""
    message = t(message_key or code, request_locale(request), **(params or {}))
    return JSONResponse(
        status_code=status,
        content=jsonable_encoder(error_body(code, message, details, get_request_id())),
        headers=headers,
    )


_HTTP_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    413: "payload_too_large",
    415: "unsupported_media",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "provider_unavailable",
}


def log_server_error(exc: AppError, method: str, route: str) -> None:
    """One warning per 5xx application error with its full (redacted) details."""
    log.warning(
        "AppError %s (%s) on %s %s details=%s",
        exc.code,
        exc.status,
        method,
        route,
        exc.details,
        extra={"event": EVENT_APP_ERROR, "code": exc.code, "status": exc.status},
    )


async def _app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    locale = request_locale(request)
    if exc.status >= 500:
        log_server_error(exc, request.method, route_template(request.scope))
    return JSONResponse(
        status_code=exc.status,
        content=jsonable_encoder(error_body(exc.code, exc.message(locale), public_details(exc), get_request_id())),
        headers=exc.headers or None,
    )


async def _validation_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    locale = request_locale(request)
    details = localized_details(list(exc.errors()), locale)
    body = error_body("validation_error", t("validation_error", locale), details, get_request_id())
    return JSONResponse(status_code=422, content=jsonable_encoder(body))


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    locale = request_locale(request)
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    detail = exc.detail
    # FastAPI's HTTPException(detail="some.code") → use it as code when it is a registered message key.
    if isinstance(detail, str) and has_message(detail):
        code, details = detail, None
    else:
        details = detail if (detail is not None and not isinstance(detail, str)) else None
    if exc.status_code >= 500 and detail is not None:
        log.warning("HTTP %s on %s %s detail=%s", exc.status_code, request.method, route_template(request.scope),
                    detail, extra={"event": EVENT_APP_ERROR, "code": code, "status": exc.status_code})
        details = None
    params: dict[str, Any] = {"status": exc.status_code}
    if exc.status_code == 413:
        from app.core.config import get_settings

        params["max_mb"] = get_settings().MAX_UPLOAD_MB
    message = t(code, locale, **params)
    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(error_body(code, message, details, get_request_id())),
        headers=getattr(exc, "headers", None),
    )


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    # Normally the request-context middleware renders 500s; this is the safety net for apps without it.
    log.error(
        "Unhandled error on %s %s",
        request.method,
        route_template(request.scope),
        exc_info=exc,
        extra={"event": EVENT_UNHANDLED_ERROR},
    )
    return JSONResponse(
        status_code=500,
        content=error_body("internal_error", t("internal_error", request_locale(request)), None, get_request_id()),
    )


def install_error_handlers(app: FastAPI) -> None:
    """Register all exception handlers on *app*."""
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(Exception, _unhandled_handler)


__all__ = [
    "AppError",
    "BadRequest",
    "Conflict",
    "Forbidden",
    "Gone",
    "NotFound",
    "PayloadTooLarge",
    "ProviderUnavailable",
    "RateLimited",
    "Unauthorized",
    "UnsupportedMedia",
    "ValidationFailed",
    "WebSocketRequestValidationError",
    "error_body",
    "error_response",
    "install_error_handlers",
    "log_server_error",
    "public_details",
    "request_locale",
]
