"""FastAPI application factory (ARCHITECTURE §2.15).

``create_app()`` wires settings, logging, i18n catalogues, CORS, error handlers, the request-context
middleware (request id + safe 500s), GZip (not for ``/files``), every router module of
``app/api/routers`` (sorted by module name, under ``/api/v1`` unless the module sets ``API_PREFIX``), the
signed ``/files`` router and a lifespan that runs ``init_db()`` (dev/test), the ``@on_startup`` hooks and
– with ``WORKER_IN_PROCESS`` – an in-process job worker.

Outside production a router module that fails to import is logged and skipped (listed in
``app.state.router_import_errors`` and reported by ``/api/health`` as ``degraded``); in production
start-up fails instead. The interactive docs (``/api/docs``, ``/api/openapi.json``) are only served outside
production; ``python -m app.scripts.export_openapi`` exports the schema in every environment.

Run: ``uvicorn app.main:app --no-access-log --reload`` (the request-context middleware writes the access
line; see ``backend/README.md`` for the production command behind Cloudflare).
"""

from __future__ import annotations

import importlib
import json
import logging
import pkgutil
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import anyio
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.hooks import run_startup_hooks
from app.core.i18n import load_message_modules
from app.core.logging import SERVICE_API, RequestContextMiddleware, setup_logging
from app.core.version import app_version
from app.db.session import import_models, init_db

log = logging.getLogger("app")

API_V1_PREFIX = "/api/v1"
ROUTERS_PACKAGE = "app.api.routers"
OPENAPI_URL = "/api/openapi.json"
DOCS_URL = "/api/docs"
EVENT_STARTUP = "app.startup"
EVENT_SHUTDOWN = "app.shutdown"


class GZipExceptPrefixes:
    """GZip responses except for the given path prefixes (stored media is already compressed)."""

    def __init__(self, app: ASGIApp, *, minimum_size: int = 1024, exclude_prefixes: tuple[str, ...] = ()) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)
        self.exclude_prefixes = exclude_prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not str(scope.get("path", "")).startswith(self.exclude_prefixes):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def _operation_id_generator() -> Callable[[APIRoute], str]:
    """``operation_id`` = endpoint function name; duplicates get the first tag as prefix (and a warning)."""
    used: dict[str, str] = {}

    def generate(route: APIRoute) -> str:
        identity = f"{','.join(sorted(route.methods or []))} {route.path_format}"
        name = route.name
        if name in used and used[name] != identity:
            tag = str(route.tags[0]) if route.tags else "api"
            candidate, n = f"{tag}_{name}", 2
            while candidate in used and used[candidate] != identity:
                candidate, n = f"{tag}_{name}_{n}", n + 1
            log.warning("duplicate operation id %r (%s); using %r", name, identity, candidate)
            name = candidate
        used[name] = identity
        return name

    return generate


def _install_openapi_error_schema(app: FastAPI) -> None:
    """Make the OpenAPI document describe the real error envelope.

    FastAPI documents 422 responses as ``HTTPValidationError``; our handlers return ``ErrorOut``
    (``{"error": {"code", "message", "details"}}``) for every error. This rewrites 422 responses to
    ``ErrorOut`` and adds a ``default`` ``ErrorOut`` response to every operation.
    """
    from app.schemas.common import ErrorOut

    original = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = original()
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        error_schema = ErrorOut.model_json_schema(ref_template="#/components/schemas/{model}")
        for name, definition in (error_schema.pop("$defs", {}) or {}).items():
            components.setdefault(name, definition)
        components["ErrorOut"] = error_schema
        error_response = {
            "description": "Error",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorOut"}}},
        }
        for path_item in schema.get("paths", {}).values():
            for method, operation in path_item.items():
                if method not in {"get", "put", "post", "delete", "patch", "options", "head"}:
                    continue
                responses = operation.setdefault("responses", {})
                if "422" in responses:
                    responses["422"] = {**error_response, "description": "Validation error"}
                responses.setdefault("default", error_response)
        still_used = json.dumps(schema).count("#/components/schemas/HTTPValidationError")
        if not still_used:
            components.pop("HTTPValidationError", None)
            if not json.dumps(schema).count("#/components/schemas/ValidationError"):
                components.pop("ValidationError", None)
        app.openapi_schema = schema
        return schema

    app.openapi = openapi  # type: ignore[method-assign]


def _has_absolute_paths(router: APIRouter) -> bool:
    if router.prefix.startswith("/api"):
        return True
    paths = [str(getattr(r, "path", "")) for r in router.routes]
    return bool(paths) and all(p == "/api" or p.startswith("/api/") for p in paths)


def include_routers(app: FastAPI, package: str = ROUTERS_PACKAGE, *, strict: bool = False) -> dict[str, str]:
    """Include the ``router`` of every module in *package*. Returns ``{module: error}`` for failures."""
    errors: dict[str, str] = {}
    pkg = importlib.import_module(package)
    for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        name = f"{package}.{info.name}"
        try:
            module = importlib.import_module(name)
            router = getattr(module, "router", None)
            if not isinstance(router, APIRouter):
                log.warning("router module %s has no APIRouter named 'router'; skipped", name)
                continue
            prefix = getattr(module, "API_PREFIX", None)
            if prefix is None:
                prefix = "" if _has_absolute_paths(router) else API_V1_PREFIX
            app.include_router(router, prefix=prefix)
        except Exception as exc:
            if strict:
                raise
            errors[name] = f"{type(exc).__name__}: {exc}"
            log.exception("failed to load router module %s (skipped)", name)
    return errors


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    log.info("%s %s starting (env %s)", SERVICE_API, app_version(), settings.ENV, extra={"event": EVENT_STARTUP})
    if not settings.is_production:
        await anyio.to_thread.run_sync(init_db)
    await anyio.to_thread.run_sync(run_startup_hooks)
    worker = None
    if settings.WORKER_IN_PROCESS and not settings.JOBS_EAGER:
        from app.jobs.worker import Worker

        worker = Worker(concurrency=settings.WORKER_CONCURRENCY)
        await anyio.to_thread.run_sync(worker.start)
    app.state.worker = worker
    try:
        yield
    finally:
        if worker is not None:
            await anyio.to_thread.run_sync(lambda: worker.stop(10.0))
        app.state.worker = None
        log.info("%s %s stopped", SERVICE_API, app_version(), extra={"event": EVENT_SHUTDOWN})


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application."""
    settings = settings or get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_FORMAT, env=settings.ENV)
    load_message_modules()
    import_models()

    app = FastAPI(
        title="Decor Visualizer API",
        version=app_version(),
        description=(
            "AI venue & event decor visualizer. All endpoints except /api/health, /api/healthz and /files live "
            "under /api/v1. Errors use the envelope "
            "{\"error\": {\"code\", \"message\", \"details\", \"request_id\"}}."
        ),
        lifespan=lifespan,
        openapi_url=None if settings.is_production else OPENAPI_URL,
        docs_url=None if settings.is_production else DOCS_URL,
        redoc_url=None,
        generate_unique_id_function=_operation_id_generator(),
    )
    app.state.worker = None
    install_error_handlers(app)

    # Middleware order (outermost first): CORS → GZip → request context → routes.
    # Whole-request guard: multi-file uploads (e.g. 8 asset photos) stay below 10 × MAX_UPLOAD_MB; features
    # enforce the per-file MAX_UPLOAD_MB themselves.
    app.add_middleware(
        RequestContextMiddleware,
        reraise=settings.is_test,
        max_body_bytes=max(settings.max_upload_bytes * 10, 50 * 1024 * 1024),
    )
    app.add_middleware(GZipExceptPrefixes, minimum_size=1024, exclude_prefixes=(settings.FILES_URL_PREFIX,))
    # Auth uses bearer headers, never cookies. Credentialed CORS is only enabled for an explicit origin
    # list: with "*" Starlette would reflect *any* origin for credentialed requests.
    wildcard_origin = "*" in settings.CORS_ORIGINS
    if wildcard_origin and settings.is_production:
        log.warning("CORS_ORIGINS contains '*' in production; credentialed cross-origin requests are disabled")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=not wildcard_origin,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Retry-After", "Content-Disposition"],
        max_age=600,
    )

    app.state.router_import_errors = include_routers(app, strict=settings.is_production)

    from app.files import router as files_router

    app.include_router(files_router, prefix=settings.FILES_URL_PREFIX)
    _install_openapi_error_schema(app)
    return app


app = create_app()
