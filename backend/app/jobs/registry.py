"""Job handler registry (ARCHITECTURE §2.8).

Handlers live in ``app/jobs/handlers/<feature>.py`` and register themselves::

    from app.jobs import JobContext, job_handler

    @job_handler("photo.analyze")
    def analyze_photo(ctx: JobContext) -> dict: ...

Every module below ``app.jobs.handlers`` is imported automatically the first time a handler is looked up
(or when a worker starts). Import errors are logged and skipped (the affected job types then fail with
``job.no_handler``); in production they are raised.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.jobs.queue import JobContext

log = logging.getLogger(__name__)

Handler = Callable[["JobContext"], Any]

_handlers: dict[str, Handler] = {}
#: Guards ``_handlers`` (held briefly; never while importing handler modules).
_lock = threading.RLock()
#: Serialises discovery: concurrent ``get_handler`` calls wait until every handler module is imported
#: instead of failing a job with ``job.no_handler`` while discovery is still running.
_discovery_lock = threading.RLock()
_discovery_state = threading.local()
_discovered = False
_import_errors: dict[str, str] = {}


def _identity(fn: Handler) -> str:
    return f"{getattr(fn, '__module__', '?')}.{getattr(fn, '__qualname__', repr(fn))}"


def register_handler(job_type: str, fn: Handler) -> Handler:
    """Register *fn* for *job_type*. Re-registering the same function is a no-op; a different function
    for an already registered type raises ``ValueError``."""
    if not job_type or not isinstance(job_type, str):
        raise ValueError("job type must be a non-empty string")
    with _lock:
        existing = _handlers.get(job_type)
        if existing is not None and _identity(existing) != _identity(fn):
            raise ValueError(
                f"job type {job_type!r} already handled by {_identity(existing)}; cannot register {_identity(fn)}"
            )
        _handlers[job_type] = fn
    return fn


def job_handler(job_type: str) -> Callable[[Handler], Handler]:
    """Decorator registering a job handler for *job_type*."""

    def decorator(fn: Handler) -> Handler:
        return register_handler(job_type, fn)

    return decorator


def unregister_handler(job_type: str) -> None:
    """Remove a handler (tests)."""
    with _lock:
        _handlers.pop(job_type, None)


def autodiscover(package: str = "app.jobs.handlers", *, force: bool = False) -> list[str]:
    """Import every module of *package* (recursively). Returns the imported module names.

    Thread-safe: concurrent callers block until the first discovery finished. A call made from a module
    that is being imported by discovery returns immediately. In production an import error is raised
    (and discovery is retried on the next call); elsewhere it is logged and the module skipped.
    """
    global _discovered
    if _discovered and not force:
        return []
    if getattr(_discovery_state, "active", False):  # re-entrant call during our own imports
        return []
    with _discovery_lock:
        if _discovered and not force:
            return []
        _discovery_state.active = True
        try:
            try:
                pkg = importlib.import_module(package)
            except ImportError:
                log.warning("job handler package %s not found", package)
                _discovered = True
                return []
            strict = False
            try:
                from app.core.config import get_settings

                strict = get_settings().is_production
            except Exception:  # pragma: no cover
                strict = False
            imported: list[str] = []
            for info in sorted(pkgutil.walk_packages(pkg.__path__, prefix=f"{package}."), key=lambda m: m.name):
                if info.name.rsplit(".", 1)[-1].startswith("_"):
                    continue
                try:
                    importlib.import_module(info.name)
                    imported.append(info.name)
                    _import_errors.pop(info.name, None)
                except Exception as exc:
                    _import_errors[info.name] = f"{type(exc).__name__}: {exc}"
                    if strict:
                        raise
                    log.exception("failed to import job handler module %s (skipped)", info.name)
            _discovered = True
            return imported
        finally:
            _discovery_state.active = False


def get_handler(job_type: str) -> Handler | None:
    """Handler for *job_type* (auto-discovers handler modules on first use)."""
    handler = _handlers.get(job_type)
    if handler is None and not _discovered:
        autodiscover()
        handler = _handlers.get(job_type)
    return handler


def registered_types() -> list[str]:
    """Sorted list of registered job types (after auto-discovery)."""
    if not _discovered:
        autodiscover()
    with _lock:
        return sorted(_handlers)


def import_errors() -> dict[str, str]:
    """Handler modules that failed to import (diagnostics)."""
    return dict(_import_errors)


__all__ = [
    "autodiscover",
    "get_handler",
    "import_errors",
    "job_handler",
    "register_handler",
    "registered_types",
    "unregister_handler",
]
