"""Engine and session management (ARCHITECTURE §2.2).

* :func:`get_engine` – one engine per database URL (created lazily from ``DATABASE_URL``). SQLite engines
  use ``check_same_thread=False`` and set ``journal_mode=WAL``, ``foreign_keys=ON``,
  ``busy_timeout=30000`` and ``synchronous=NORMAL`` on every new connection. Server databases use
  ``hide_parameters=True``, so a logged database error never carries bound values (emails, names, token
  hashes).
* :data:`SessionLocal` – ``sessionmaker(expire_on_commit=False, autoflush=False)`` bound lazily to the
  engine of the *current* settings (so tests can switch databases with ``reset_settings()``).
* :func:`get_db` – FastAPI dependency: yields a session, rolls back on error, always closes.
  Routers/services call ``db.commit()`` explicitly.
* :func:`session_scope` – ``with session_scope() as db:`` for background code (commit on success,
  rollback on error).
* :func:`init_db` – ``Base.metadata.create_all()`` (dev/test; production uses Alembic).
* :func:`reset_engine` – dispose all engines (tests).

Note: FastAPI serialises an endpoint's return value *before* ``get_db`` closes the session, so ORM objects
(``from_attributes`` response models, lazy relationships) can be returned directly. Background threads
must never reuse a request session – open their own with :func:`session_scope`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings

log = logging.getLogger(__name__)

_engines: dict[str, Engine] = {}
_lock = threading.RLock()


def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


def _is_sqlite_memory(url: str) -> bool:
    parsed = make_url(url)
    database = parsed.database or ""
    return database in ("", ":memory:") or "mode=memory" in url


def create_engine_for_url(url: str) -> Engine:
    """Create a configured engine for *url* (prefer :func:`get_engine`, which caches)."""
    if url.startswith("sqlite"):
        kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        if _is_sqlite_memory(url):
            kwargs["poolclass"] = StaticPool
        else:
            database = make_url(url).database
            if database:
                Path(database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, **kwargs)
        event.listen(engine, "connect", _set_sqlite_pragmas)
        return engine
    return create_engine(
        url, pool_pre_ping=True, pool_size=10, max_overflow=20, pool_recycle=1800, hide_parameters=True
    )


def get_engine(url: str | None = None) -> Engine:
    """Engine for *url* (default: current ``DATABASE_URL``); created once per URL."""
    url = url or get_settings().DATABASE_URL
    engine = _engines.get(url)
    if engine is None:
        with _lock:
            engine = _engines.get(url)
            if engine is None:
                engine = create_engine_for_url(url)
                _engines[url] = engine
    return engine


def reset_engine() -> None:
    """Dispose and forget every engine (tests switch databases between cases)."""
    with _lock:
        engines = list(_engines.values())
        _engines.clear()
    for engine in engines:
        try:
            engine.dispose()
        except Exception:  # pragma: no cover - best effort
            log.exception("failed to dispose engine")


class _LazySessionMaker(sessionmaker):  # type: ignore[type-arg]
    """``sessionmaker`` that binds each new session to the engine of the current settings."""

    def __call__(self, **local_kw: Any) -> Session:
        if "bind" not in local_kw and self.kw.get("bind") is None:
            local_kw["bind"] = get_engine()
        return super().__call__(**local_kw)


SessionLocal: sessionmaker = _LazySessionMaker(expire_on_commit=False, autoflush=False)  # type: ignore[type-arg]


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session."""
    db = SessionLocal()
    try:
        yield db
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for background code: commit on success, rollback on error, always close."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def import_models() -> None:
    """Import every model module so ``Base.metadata`` is complete."""
    import app.db.models  # noqa: F401  (side effect: registers all tables)


def init_db(engine: Engine | None = None) -> None:
    """Create all tables that do not exist yet (dev/test). Safe to call concurrently and repeatedly."""
    import_models()
    from app.db.base import Base

    engine = engine or get_engine()
    for attempt in range(3):
        try:
            Base.metadata.create_all(engine)
            return
        except (OperationalError, ProgrammingError) as exc:
            # Another process created a table between the existence check and CREATE TABLE.
            if "already exists" in str(exc).lower() and attempt < 2:
                log.info("init_db raced with another process; retrying")
                continue
            raise


def ping_db() -> bool:
    """``SELECT 1`` against the current database (health checks)."""
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return True


__all__ = [
    "SessionLocal",
    "create_engine_for_url",
    "get_db",
    "get_engine",
    "import_models",
    "init_db",
    "ping_db",
    "reset_engine",
    "session_scope",
]
