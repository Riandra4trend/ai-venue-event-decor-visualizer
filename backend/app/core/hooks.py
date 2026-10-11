"""Startup hooks (ARCHITECTURE §2.14).

Register idempotent start-up work (e.g. seeding theme presets) with ``@on_startup``::

    from app.core.hooks import on_startup

    @on_startup
    def seed_theme_presets(db: Session) -> None:   # upsert, must be idempotent
        ...

The application lifespan runs every hook after ``init_db()``, each in its own session (committed on
success, rolled back on failure). Failures are logged and never abort start-up. Hooks run in
registration order unless ``@on_startup(order=…)`` (lower first) is given. A hook may also take no
arguments. Hooks only run if their module was imported (routers and the services they import are
imported by ``create_app``).
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, overload

log = logging.getLogger(__name__)

HookFn = Callable[..., Any]


@dataclass
class _Hook:
    fn: HookFn
    order: int
    seq: int

    @property
    def name(self) -> str:
        return f"{getattr(self.fn, '__module__', '?')}.{getattr(self.fn, '__qualname__', repr(self.fn))}"


_hooks: dict[str, _Hook] = {}
_lock = threading.Lock()
_seq = 0


@overload
def on_startup(fn: HookFn, /) -> HookFn: ...
@overload
def on_startup(*, order: int = 100) -> Callable[[HookFn], HookFn]: ...


def on_startup(fn: HookFn | None = None, /, *, order: int = 100) -> Any:
    """Register *fn* as a start-up hook (usable as ``@on_startup`` or ``@on_startup(order=10)``).

    Re-registering the same function (same module + qualified name, e.g. after a module reload)
    replaces the previous registration instead of running it twice.
    """

    def register(func: HookFn) -> HookFn:
        global _seq
        with _lock:
            _seq += 1
            hook = _Hook(fn=func, order=order, seq=_seq)
            existing = _hooks.get(hook.name)
            if existing is not None:
                hook.seq = existing.seq
            _hooks[hook.name] = hook
        return func

    if fn is not None:
        return register(fn)
    return register


def registered_hooks() -> list[str]:
    """Names of registered hooks in execution order."""
    with _lock:
        hooks = sorted(_hooks.values(), key=lambda h: (h.order, h.seq))
    return [h.name for h in hooks]


def unregister_hook(fn: HookFn) -> None:
    """Remove a hook (tests)."""
    name = f"{getattr(fn, '__module__', '?')}.{getattr(fn, '__qualname__', repr(fn))}"
    with _lock:
        _hooks.pop(name, None)


def _accepts_session(fn: HookFn) -> bool:
    try:
        params = [
            p
            for p in inspect.signature(fn).parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty
        ]
    except (TypeError, ValueError):  # pragma: no cover - builtins
        return True
    return len(params) >= 1


def run_startup_hooks() -> dict[str, str]:
    """Run all hooks; returns ``{hook_name: "ok" | "error: …"}``. Never raises."""
    from app.db.session import session_scope

    with _lock:
        hooks = sorted(_hooks.values(), key=lambda h: (h.order, h.seq))
    results: dict[str, str] = {}
    for hook in hooks:
        started = time.perf_counter()
        try:
            if _accepts_session(hook.fn):
                with session_scope() as db:
                    hook.fn(db)
            else:
                hook.fn()
            results[hook.name] = "ok"
            log.debug("startup hook %s finished in %.1f ms", hook.name, (time.perf_counter() - started) * 1000)
        except Exception as exc:
            results[hook.name] = f"error: {exc}"
            log.exception("startup hook %s failed", hook.name)
    return results


__all__ = ["on_startup", "registered_hooks", "run_startup_hooks", "unregister_hook"]
