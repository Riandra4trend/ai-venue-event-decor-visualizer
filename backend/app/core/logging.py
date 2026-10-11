"""Logging setup and the request-context middleware.

* :func:`setup_logging` installs one stream handler on the root logger (idempotent) whose format
  includes the current request id (``%(request_id)s``, ``-`` outside requests).
* :class:`RequestContextMiddleware` (pure ASGI) assigns a request id (incoming ``X-Request-ID`` when it is
  well-formed, else a new one), exposes it via :func:`get_request_id`, echoes it in the
  ``X-Request-ID`` response header and renders unhandled exceptions as the standard localized
  ``500 internal_error`` JSON body (logged once with traceback and request id, never leaked).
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

_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
_HANDLER_FLAG = "_dv_handler"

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
            record.request_id = _request_id.get() or "-"
        return True


class _CurrentStderrHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes to whatever ``sys.stderr`` is *now* (test runners and servers swap it at runtime)."""

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


def setup_logging(level: str = "INFO") -> None:
    """Configure the root logger once (safe to call repeatedly; later calls only update the level)."""
    root = logging.getLogger()
    numeric = logging.getLevelName(str(level).upper())
    if not isinstance(numeric, int):
        numeric = logging.INFO
    root.setLevel(numeric)
    if any(getattr(h, _HANDLER_FLAG, False) for h in root.handlers):
        return
    handler = _CurrentStderrHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s")
    )
    handler.addFilter(RequestIdFilter())
    setattr(handler, _HANDLER_FLAG, True)
    root.addHandler(handler)
    # Noisy third-party loggers.
    for noisy in ("httpx", "httpcore", "urllib3", "PIL", "multipart", "python_multipart"):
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

        if scope["type"] == "websocket":
            try:
                await self.app(scope, receive, send)
            finally:
                _request_id.reset(token)
            return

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
                message = {**message, "headers": headers}
            await send(message)

        limit = self.max_body_bytes
        app_receive = receive
        if limit is not None:
            declared = _content_length(scope)
            if declared is not None and declared > limit:
                try:
                    await self._send_error(
                        scope, send_wrapper, 413, "payload_too_large", {"max_mb": limit // (1024 * 1024)}
                    )
                finally:
                    _request_id.reset(token)
                return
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

            app_receive = limited_receive

        try:
            await self.app(scope, app_receive, send_wrapper)
        except Exception as exc:
            if getattr(exc, "status_code", None) == 413 and not response_started:
                await self._send_error(
                    scope, send_wrapper, 413, "payload_too_large", {"max_mb": (limit or 0) // (1024 * 1024)}
                )
                return
            log.error(
                "Unhandled error on %s %s", scope.get("method"), scope.get("path"), exc_info=exc
            )
            if response_started:
                raise
            await self._send_error(scope, send_wrapper, 500, "internal_error")
            if self.reraise:
                raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            if log.isEnabledFor(logging.DEBUG):
                log.debug(
                    "%s %s -> %s (%.1f ms)", scope.get("method"), scope.get("path"), status_code, elapsed_ms
                )
            _request_id.reset(token)

    @staticmethod
    async def _send_error(
        scope: Scope, send: Send, status: int, code: str, params: dict[str, Any] | None = None
    ) -> None:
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
        body: dict[str, Any] = {"error": {"code": code, "message": t(code, locale, **(params or {})), "details": None}}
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
    "RequestContextMiddleware",
    "RequestIdFilter",
    "get_request_id",
    "reset_request_id",
    "set_request_id",
    "setup_logging",
]
