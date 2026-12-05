"""AI provider registry (ARCHITECTURE §2.9).

* ``@register_provider`` registers a :class:`~app.ai.base.Provider` subclass under ``(kind, name)``.
* ``get_provider(kind)`` returns the provider configured by ``AI_<KIND>``:
  ``auto`` → the highest-priority *available* provider; a named provider that is unavailable (or unknown)
  falls back to the best available one, logs a warning and is flagged ``degraded`` for the calling
  thread/context (callers put ``provider.result_meta()``, i.e. ``{"provider", "degraded"}``, into result
  metadata). No available provider → ``ProviderUnavailable("ai.provider_unavailable")``.
* ``select_provider(kind)`` returns the same choice as a :class:`ProviderSelection` with the reason.
* ``providers_status()`` describes every provider for ``GET /api/v1/ai/status``.
* Provider reasons are operator text (setting names, model files, exception types): they go to the log.
  Clients only receive provider names with a stable reason code (:func:`reason_code`, ``REASON_*``).
* Every module under ``app/ai/**`` is imported on first registry use (import errors are logged and
  reported in ``discovery_errors()``, never raised). Do not call ``get_provider`` at import time.

Provider instances are created lazily, once per class, and shared by all threads.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
import re
import threading
from dataclasses import dataclass
from typing import Any

from app.ai.base import PROVIDER_KINDS, Provider
from app.ai.licenses import model_license_summary
from app.core.config import get_settings
from app.core.errors import ProviderUnavailable
from app.core.i18n import register_messages
from app.core.log_throttle import LogThrottle, log_throttled

log = logging.getLogger(__name__)

REASON_OK = "ok"
REASON_NOT_CONFIGURED = "not_configured"
REASON_MODEL_MISSING = "model_missing"
REASON_LICENSE_RESTRICTED = "license_restricted"
REASON_INIT_FAILED = "init_failed"
REASON_CHECK_FAILED = "check_failed"
REASON_UNKNOWN_PROVIDER = "unknown_provider"
REASON_NO_PROVIDER = "no_provider"
REASON_UNAVAILABLE = "unavailable"
INIT_FAILED_PREFIX = "initialisation failed"
CHECK_FAILED_PREFIX = "availability check failed"
UNKNOWN_PROVIDER_REASON = "unknown provider"
_NOT_CONFIGURED_HINTS = ("is not set", "not configured")
_LICENSE_HINTS = ("license", "licensed")
_MODEL_MISSING_HINTS = ("models_dir", "download_models", "failed to load", "cascade")
#: Selection runs on every request/job: repeated warnings about the same provider are throttled.
_REPEATED = LogThrottle(300.0)

__all__ = [
    "ProviderSelection",
    "discover_providers",
    "discovery_errors",
    "get_provider",
    "kinds_status",
    "list_providers",
    "providers_status",
    "reason_code",
    "register_provider",
    "requested_provider",
    "reset_instances",
    "select_provider",
    "unregister_provider",
]

register_messages(
    {
        "ai.provider_unavailable": {
            "en": "No AI provider is available for {kind} right now. Please try again later.",
            "id": "Belum ada penyedia AI yang tersedia untuk {kind}. Silakan coba lagi nanti.",
        },
    }
)

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")
#: Guards ``_classes`` / ``_instances`` / ``_import_errors``; only ever held briefly and never while a
#: module is being imported (``register_provider`` runs inside other threads' imports).
_lock = threading.RLock()
#: Serialises discovery. Held while importing provider modules, so it is never taken by
#: ``register_provider`` (otherwise: thread A discovers → waits for the import lock of a module that
#: thread B is importing → B's ``@register_provider`` waits for A's lock → deadlock).
_discovery_lock = threading.RLock()
_discovery_state = threading.local()
_classes: dict[str, dict[str, type[Provider]]] = {}
_instances: dict[type[Provider], Provider] = {}
_discovered = False
_import_errors: dict[str, str] = {}


@dataclass(frozen=True)
class ProviderSelection:
    provider: Provider
    requested: str  # "auto" or the configured name
    degraded: bool  # True when the configured provider was unavailable and a fallback was chosen
    reason: str | None = None  # why the configured provider was not used


# ---------------------------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------------------------
def register_provider(cls: type[Provider]) -> type[Provider]:
    """Class decorator: register a provider class (validated). Returns the class unchanged."""
    if not isinstance(cls, type) or not issubclass(cls, Provider):
        raise TypeError("register_provider expects a Provider subclass")
    kind = getattr(cls, "kind", None)
    name = getattr(cls, "name", None)
    priority = getattr(cls, "priority", None)
    if not isinstance(kind, str) or not _NAME_RE.match(kind):
        raise ValueError(f"{cls.__qualname__}: invalid provider kind {kind!r}")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise ValueError(f"{cls.__qualname__}: invalid provider name {name!r} (lower-case, [a-z0-9_-])")
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise ValueError(f"{cls.__qualname__}: priority must be an int")
    if inspect.isabstract(cls):
        missing = ", ".join(sorted(getattr(cls, "__abstractmethods__", ())))
        raise TypeError(f"{cls.__qualname__} does not implement: {missing}")
    if kind not in PROVIDER_KINDS:
        log.debug("registering provider of non-standard kind %r", kind)
    with _lock:
        bucket = _classes.setdefault(kind, {})
        existing = bucket.get(name)
        if existing is not None and existing is not cls:
            same_origin = (existing.__module__, existing.__qualname__) == (cls.__module__, cls.__qualname__)
            if not same_origin:
                raise ValueError(
                    f"duplicate provider {kind}/{name}: {existing.__module__}.{existing.__qualname__} "
                    f"and {cls.__module__}.{cls.__qualname__}"
                )
            _instances.pop(existing, None)  # module reloaded
        bucket[name] = cls
    return cls


def unregister_provider(kind: str, name: str) -> None:
    """Remove a provider (tests). Unknown names are ignored."""
    with _lock:
        cls = _classes.get(kind, {}).pop(name, None)
        if cls is not None:
            _instances.pop(cls, None)


def reset_instances() -> None:
    """Drop cached provider instances (they are re-created on next use, e.g. after settings changes)."""
    with _lock:
        _instances.clear()


def discover_providers(force: bool = False) -> list[str]:
    """Import every module under ``app.ai`` once (thread-safe). Returns the newly imported module names.

    Concurrent callers wait until the first discovery has finished (they never see a half-populated
    registry). A call made from inside a module that discovery is importing returns immediately.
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
            import app.ai as pkg

            imported: list[str] = []

            def _onerror(name: str) -> None:
                with _lock:
                    _import_errors[name] = "package import failed"
                log.warning("AI provider discovery: cannot import package %s", name, exc_info=True)

            for info in pkgutil.walk_packages(pkg.__path__, prefix="app.ai.", onerror=_onerror):
                mod_name = info.name
                if mod_name == __name__ or mod_name.rsplit(".", 1)[-1].startswith("_"):
                    continue
                try:
                    importlib.import_module(mod_name)
                except Exception as exc:  # noqa: BLE001 - one broken feature module must not disable AI
                    with _lock:
                        _import_errors[mod_name] = type(exc).__name__
                    log.warning("AI provider discovery: failed to import %s (%s)", mod_name, type(exc).__name__,
                                exc_info=log.isEnabledFor(logging.DEBUG))
                    continue
                with _lock:
                    _import_errors.pop(mod_name, None)
                imported.append(mod_name)
            _discovered = True
            return imported
        finally:
            _discovery_state.active = False


def discovery_errors() -> dict[str, str]:
    """Modules under ``app.ai`` that failed to import during discovery (module → error)."""
    with _lock:
        return dict(_import_errors)


# ---------------------------------------------------------------------------------------------
# selection
# ---------------------------------------------------------------------------------------------
def requested_provider(kind: str) -> str:
    """The configured provider name for ``kind`` (``AI_<KIND>``), ``"auto"`` by default."""
    settings = get_settings()
    value = getattr(settings, f"AI_{kind.strip().upper()}", "auto")
    value = str(value or "auto").strip().lower()
    return value or "auto"


_ctor_locks: dict[type[Provider], threading.Lock] = {}


def _instance(cls: type[Provider]) -> tuple[Provider | None, str | None]:
    """The shared instance of *cls* (created once). The constructor runs outside the registry lock (it may
    import modules) under a per-class lock, so a class is never instantiated twice concurrently."""
    with _lock:
        inst = _instances.get(cls)
        if inst is not None:
            return inst, None
        ctor_lock = _ctor_locks.setdefault(cls, threading.Lock())
    with ctor_lock:
        with _lock:
            inst = _instances.get(cls)
        if inst is not None:
            return inst, None
        try:
            inst = cls()
        except Exception as exc:  # noqa: BLE001
            log_throttled(log, _REPEATED, f"init:{cls.kind}/{cls.name}", logging.WARNING,
                          "cannot initialise provider %s/%s (%s)", cls.kind, cls.name, type(exc).__name__,
                          exc_info=log.isEnabledFor(logging.DEBUG))
            return None, f"{INIT_FAILED_PREFIX}: {type(exc).__name__}"
        with _lock:
            _instances[cls] = inst
        return inst, None


def _availability(inst: Provider) -> tuple[bool, str]:
    try:
        result = inst.is_available()
    except Exception as exc:  # noqa: BLE001 - is_available must never break selection
        log_throttled(log, _REPEATED, f"check:{inst.kind}/{inst.name}", logging.WARNING,
                      "availability check of provider %s/%s failed (%s)", inst.kind, inst.name, type(exc).__name__,
                      exc_info=log.isEnabledFor(logging.DEBUG))
        return False, f"{CHECK_FAILED_PREFIX}: {type(exc).__name__}"
    if isinstance(result, tuple) and len(result) == 2:
        return bool(result[0]), str(result[1] or "")
    return bool(result), "ok" if result else "unavailable"


def _sorted_classes(kind: str) -> list[type[Provider]]:
    with _lock:
        classes = list(_classes.get(kind, {}).values())
    return sorted(classes, key=lambda c: (-int(c.priority), c.name))


def _evaluate(kind: str) -> list[tuple[type[Provider], Provider | None, bool, str]]:
    rows = []
    for cls in _sorted_classes(kind):
        inst, err = _instance(cls)
        if inst is None:
            rows.append((cls, None, False, err or "unavailable"))
            continue
        ok, reason = _availability(inst)
        rows.append((cls, inst, ok, reason))
    return rows


def reason_code(available: bool, reason: str | None) -> str:
    """Stable, client-safe code for a provider availability *reason* (the text itself stays in the log)."""
    if available:
        return REASON_OK
    text = (reason or "").strip().lower()
    if text.startswith(INIT_FAILED_PREFIX):
        return REASON_INIT_FAILED
    if text.startswith(CHECK_FAILED_PREFIX):
        return REASON_CHECK_FAILED
    if text.startswith(UNKNOWN_PROVIDER_REASON):
        return REASON_UNKNOWN_PROVIDER
    if any(hint in text for hint in _NOT_CONFIGURED_HINTS):
        return REASON_NOT_CONFIGURED
    if any(hint in text for hint in _LICENSE_HINTS):
        return REASON_LICENSE_RESTRICTED
    if any(hint in text for hint in _MODEL_MISSING_HINTS):
        return REASON_MODEL_MISSING
    return REASON_UNAVAILABLE


def _unavailable(kind: str, rows: list[tuple[type[Provider], Provider | None, bool, str]]) -> ProviderUnavailable:
    log_throttled(log, _REPEATED, f"none:{kind}", logging.WARNING, "no AI provider of kind %s is available (%s)",
                  kind, "; ".join(f"{c.name}: {r}" for c, _, _, r in rows) or "none registered")
    return ProviderUnavailable(
        "ai.provider_unavailable",
        params={"kind": kind},
        details={"kind": kind, "providers": [{"name": c.name, "reason": reason_code(ok, r)} for c, _, ok, r in rows]},
    )


def select_provider(kind: str, name: str | None = None) -> ProviderSelection:
    """Choose the provider for ``kind`` (``name`` overrides the ``AI_<KIND>`` setting).

    :raises ProviderUnavailable: when no registered provider of ``kind`` is available.
    """
    discover_providers()
    kind = str(kind).strip().lower()
    requested = (name or requested_provider(kind)).strip().lower() or "auto"
    rows = _evaluate(kind)
    available = [(cls, inst) for cls, inst, ok, _ in rows if ok and inst is not None]
    if requested != "auto":
        match = next((row for row in rows if row[0].name == requested), None)
        if match is not None and match[2] and match[1] is not None:
            return ProviderSelection(match[1], requested, False, None)
        reason = match[3] if match is not None else UNKNOWN_PROVIDER_REASON
        if available:
            fallback = available[0][1]
            log_throttled(log, _REPEATED, f"fallback:{kind}/{requested}/{fallback.name}", logging.WARNING,
                          "AI provider %s/%s is unavailable (%s); falling back to %s (degraded)",
                          kind, requested, reason, fallback.name)
            return ProviderSelection(fallback, requested, True, f"{requested}: {reason}")
        raise _unavailable(kind, rows)
    if available:
        return ProviderSelection(available[0][1], "auto", False, None)
    raise _unavailable(kind, rows)


def get_provider(kind: str, name: str | None = None) -> Provider:
    """The selected provider instance for ``kind`` (see :func:`select_provider`).

    The instance's ``degraded`` property reflects this selection **in the calling thread/context** (the
    instance itself is shared); merge ``provider.result_meta()`` into result metadata.
    :raises ProviderUnavailable: no provider of ``kind`` is available.
    """
    sel = select_provider(kind, name)
    sel.provider.degraded = sel.degraded
    return sel.provider


def list_providers(kind: str, *, available_only: bool = False) -> list[Provider]:
    """Provider instances of ``kind`` ordered by priority (highest first); optionally only available ones."""
    discover_providers()
    rows = _evaluate(str(kind).strip().lower())
    return [inst for _, inst, ok, _ in rows if inst is not None and (ok or not available_only)]


# ---------------------------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------------------------
def _all_kinds() -> list[str]:
    with _lock:
        registered = set(_classes)
    return sorted(registered | set(PROVIDER_KINDS))


def _selection_reason_code(sel: ProviderSelection) -> str | None:
    if not sel.degraded:
        return None
    return reason_code(False, (sel.reason or "").split(": ", 1)[-1])


def kinds_status() -> dict[str, dict[str, Any]]:
    """Per kind: ``{requested, selected, degraded, available, reason}`` (``reason``: ``REASON_*`` or ``None``)."""
    discover_providers()
    out: dict[str, dict[str, Any]] = {}
    for kind in _all_kinds():
        requested = requested_provider(kind)
        try:
            sel = select_provider(kind)
            out[kind] = {
                "requested": requested,
                "selected": sel.provider.name,
                "degraded": sel.degraded,
                "available": True,
                "reason": _selection_reason_code(sel),
            }
        except ProviderUnavailable:
            out[kind] = {"requested": requested, "selected": None, "degraded": False, "available": False,
                         "reason": REASON_NO_PROVIDER}
    return out


def providers_status() -> list[dict[str, Any]]:
    """Every registered provider: ``{kind, name, priority, available, reason, selected, requested, degraded,
    models: [{id, license, commercial_ok}]}`` sorted by kind then priority (highest first). ``reason`` is a
    ``REASON_*`` code; the provider's own text is logged (one line per call, for the operator)."""
    discover_providers()
    out: list[dict[str, Any]] = []
    unavailable: list[str] = []
    for kind in _all_kinds():
        requested = requested_provider(kind)
        try:
            sel = select_provider(kind)
            selected_name, degraded = sel.provider.name, sel.degraded
        except ProviderUnavailable:
            selected_name, degraded = None, False
        for cls, _inst, ok, reason in _evaluate(kind):
            if not ok:
                unavailable.append(f"{kind}/{cls.name}: {reason}")
            out.append(
                {
                    "kind": kind,
                    "name": cls.name,
                    "priority": int(cls.priority),
                    "available": bool(ok),
                    "reason": reason_code(ok, reason),
                    "selected": cls.name == selected_name,
                    "requested": requested,
                    "degraded": bool(degraded and cls.name == selected_name),
                    "models": [model_license_summary(m) for m in (cls.models or [])],
                }
            )
    if unavailable:
        log.info("AI providers not available: %s", "; ".join(unavailable))
    return out
