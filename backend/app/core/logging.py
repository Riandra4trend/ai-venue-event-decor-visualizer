"""Logging setup and the request-context middleware.

* :func:`setup_logging` installs one stdout handler on the root logger (idempotent). ``LOG_FORMAT=json``
  writes one JSON object per line (``ts``, ``level``, ``logger``, ``event``, ``msg``, ``request_id``,
  ``service``, ``version``, ``env``, ``exc`` and any ``extra`` fields); ``text`` is the readable development
  layout. Both pass every message, extra field and traceback through :mod:`app.core.log_redact`. The
  uvicorn loggers are routed through the same handler and uvicorn's own access log is switched off.
* :class:`RequestContextMiddleware` (pure ASGI) assigns a request id (incoming ``X-Request-ID`` when it is
  well-formed, else a new one), exposes it via :func:`get_request_id`, echoes it in the
  ``X-Request-ID`` response header (next to ``X-Robots-Tag: noindex``, the API is private), writes one
  access line per request (route template, status, duration; never the query string) and renders
  unhandled exceptions as the standard localized ``500 internal_error`` JSON body (logged once with
  traceback and request id, never leaked).
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.access_log import STATUS_WS_ACCEPTED, STATUS_WS_DENIED, log_access, route_template
from app.core.format import NOT_SET
from app.core.log_format import FORMAT_TEXT, build_formatter
from app.core.version import app_version

_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
_HANDLER_FLAG = "_dv_handler"
#: The API is private: no response (JSON, files, health) may end up in a search index.
ROBOTS_HEADER = (b"x-robots-tag", b"noindex, nofollow")

SERVICE_API = "decor-api"
SERVICE_WORKER = "decor-worker"
EVENT_UNHANDLED_ERROR = "http.unhandled_error"
#: uvicorn loggers that flow through the application handler (``uvicorn.access`` is replaced by
#: the middleware's access line, so it is switched off; run uvicorn with ``--no-access-log``).
SERVER_LOGGERS: tuple[str, ...] = ("uvicorn", "uvicorn.error", "uvicorn.asgi")
SERVER_ACCESS_LOGGER = "uvicorn.access"
NOISY_LOGGERS: tuple[str, ...] = (
    "httpx", "httpcore", "urllib3", "PIL", "multipart", "python_multipart", "botocore", "boto3", "s3transfer",
    "websockets", "asyncio", "watchfiles", "google_genai", "google.auth",
)

log = logging.getLogger("app.request")


def get_request_id() -> str | None:
    """Request id of the current request (``None`` outside of a request)."""
    return _request_id.get()


def set_request_id(value: str | None) -> contextvars.Token[str | None]:
    """Set the request id for the current context (also used by job workers for log correlation)."""
    return _request_id.set(value)


def reset_request_id(token: contextvars.Token[str | None]) -> None:
    """Undo :func:`set_request_id` (ignores tokens created in another context)."""
    try:
        _request_id.reset(token)
    except ValueError:
        pass


class RequestIdFilter(logging.Filter):
    """Injects ``record.request_id`` so formatters can always reference it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = _request_id.get() or NOT_SET
        return True


class _CurrentStdoutHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes to whatever ``sys.stdout`` is *now* (test runners and servers swap it at runtime)."""

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stdout
        super().emit(record)


def _route_server_loggers() -> None:
    """Send uvicorn's records through the root handler (same format, redaction and level)."""
    for name in SERVER_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
    access = logging.getLogger(SERVER_ACCESS_LOGGER)
    access.handlers.clear()
    access.propagate = False


def _settings_env() -> str:
    from app.core.config import get_settings

    return get_settings().ENV


def setup_logging(
    level: str = "INFO", fmt: str = FORMAT_TEXT, *, service: str = SERVICE_API, env: str | None = None
) -> None:
    """Configure the root logger (safe to call repeatedly; later calls update the level and the format)."""
    root = logging.getLogger()
    numeric = logging.getLevelName(str(level).upper())
    if not isinstance(numeric, int):
        numeric = logging.INFO
    root.setLevel(numeric)
    handler = next((h for h in root.handlers if getattr(h, _HANDLER_FLAG, False)), None)
    if handler is None:
        handler = _CurrentStdoutHandler(sys.stdout)
        handler.addFilter(RequestIdFilter())
        setattr(handler, _HANDLER_FLAG, True)
        root.addHandler(handler)
    handler.setFormatter(build_formatter(fmt, service=service, version=app_version(), env=env or _settings_env()))
    _route_server_loggers()
    # Noisy third-party loggers (at DEBUG, the development default, they log every frame or request).
    for noisy in NOISY_LOGGERS:
        logging.getLogger(noisy).setLevel(max(numeric, logging.WARNING))


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers") or ():
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _scope_locale(scope: Scope) -> str | None:
    state = scope.get("state")
    if isinstance(state, dict):
        loc = state.get("locale")
        if loc:
            return str(loc)
    return None


class RequestContextMiddleware:
    """Pure ASGI middleware: request id + timing + request-size guard + safe 500 rendering.

    :param reraise: re-raise unhandled exceptions after rendering the 500 (tests use this so that
        ``TestClient(raise_server_exceptions=True)`` surfaces the real traceback). Production keeps
        ``False`` so the error is logged exactly once, with the request id.
    :param max_body_bytes: requests whose body exceeds this size get 413 ``payload_too_large``
        (``Content-Length`` checked up front; chunked bodies are counted while streaming). Features still
        enforce their own per-file limits (``MAX_UPLOAD_MB``). ``None`` disables the guard.
    """

    def __init__(self, app: ASGIApp, *, reraise: bool = False, max_body_bytes: int | None = None) -> None:
        self.app = app
        self.reraise = reraise
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        incoming = None
        for name, value in scope.get("headers") or ():
            if name == b"x-request-id":
                incoming = value.decode("latin-1").strip()
                break
        request_id = incoming if incoming and _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        token = _request_id.set(request_id)
        scope.setdefault("state", {})
        if isinstance(scope["state"], dict):
            scope["state"]["request_id"] = request_id
        try:
            if scope["type"] == "websocket":
                await self._websocket(scope, receive, send)
            else:
                await self._http(scope, receive, send, request_id)
        finally:
            _request_id.reset(token)

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = time.perf_counter()
        status = STATUS_WS_DENIED

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "websocket.accept":
                status = STATUS_WS_ACCEPTED
            elif message["type"] == "websocket.http.response.start":
                status = int(message.get("status", STATUS_WS_DENIED))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log_access(scope, status, (time.perf_counter() - started) * 1000)

    async def _http(self, scope: Scope, receive: Receive, send: Send, request_id: str) -> None:
        started = time.perf_counter()
        response_started = False
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message.get("status", 500))
                headers = list(message.get("headers") or [])
                headers.append((b"x-request-id", request_id.encode("latin-1")))
                headers.append(ROBOTS_HEADER)
                message = {**message, "headers": headers}
            await send(message)

        limit = self.max_body_bytes
        too_large = {"max_mb": (limit or 0) // (1024 * 1024)}
        try:
            declared = _content_length(scope) if limit is not None else None
            if limit is not None and declared is not None and declared > limit:
                await self._send_error(scope, send_wrapper, 413, "payload_too_large", too_large)
                return
            try:
                await self.app(scope, self._limited(receive, limit), send_wrapper)
            except Exception as exc:
                if getattr(exc, "status_code", None) == 413 and not response_started:
                    await self._send_error(scope, send_wrapper, 413, "payload_too_large", too_large)
                    return
                log.error(
                    "Unhandled error on %s %s",
                    scope.get("method"),
                    route_template(scope),
                    exc_info=exc,
                    extra={"event": EVENT_UNHANDLED_ERROR},
                )
                if response_started:
                    raise
                await self._send_error(scope, send_wrapper, 500, "internal_error")
                if self.reraise:
                    raise
        finally:
            log_access(scope, status_code, (time.perf_counter() - started) * 1000)

    @staticmethod
    def _limited(receive: Receive, limit: int | None) -> Receive:
        """*receive* that raises 413 once a streamed body grows beyond *limit* bytes."""
        if limit is None:
            return receive
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    # FastAPI re-raises HTTPException from body parsing → rendered as 413 by the handlers
                    from fastapi import HTTPException

                    raise HTTPException(status_code=413, detail="payload_too_large")
            return message

        return limited_receive

    @staticmethod
    async def _send_error(
        scope: Scope, send: Send, status: int, code: str, params: dict[str, Any] | None = None
    ) -> None:
        from app.core.errors import error_body
        from app.core.i18n import match_locale, normalize_locale, parse_accept_language, t

        locale = _scope_locale(scope)
        if not locale:
            query = (scope.get("query_string") or b"").decode("latin-1")
            for part in query.split("&"):
                key, _, value = part.partition("=")
                if key == "lang":
                    locale = match_locale(value)
                    break
        if not locale:
            for name, value in scope.get("headers") or ():
                if name == b"accept-language":
                    locale = parse_accept_language(value.decode("latin-1"))
                    break
        locale = normalize_locale(locale)
        body = error_body(code, t(code, locale, **(params or {})), None, _request_id.get())
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload, "more_body": False})


__all__ = [
    "SERVICE_API",
    "SERVICE_WORKER",
    "RequestContextMiddleware",
    "RequestIdFilter",
    "get_request_id",
    "reset_request_id",
    "set_request_id",
    "setup_logging",
]
