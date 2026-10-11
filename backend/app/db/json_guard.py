"""Detects JSON columns that were mutated in place (ARCHITECTURE §2.2 "never mutate a JSON value in place").

SQLAlchemy only writes a JSON column when the attribute was *assigned* a value that compares unequal to
the loaded one (or was flagged with ``flag_modified``). Mutating the loaded dict/list in place – even
followed by ``obj.data = obj.data`` – is silently **not persisted**::

    scene.data["notes"] = "x"; db.commit()               # lost
    scene.data = {**scene.data, "notes": "x"}; db.commit()  # persisted
    scene.data["notes"] = "x"; flag_modified(scene, "data")  # persisted

This guard snapshots every JSON attribute when a row is loaded/refreshed/flushed and, before each flush,
reports attributes whose current value differs from the snapshot although SQLAlchemy would not write
them. ``ENV=test`` raises :class:`JsonMutationError` (the test fails at the faulty line's flush/commit);
``ENV=development`` logs a warning; production does nothing (zero overhead apart from one settings
lookup per ORM load).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import JSON, event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Mapper, Session, attributes

log = logging.getLogger(__name__)

_SNAPSHOT = "dv_json_snapshot"
_json_keys_cache: dict[Mapper[Any], tuple[str, ...]] = {}


class JsonMutationError(RuntimeError):
    """A JSON column was modified in place; the change would not be saved."""


def _mode() -> str:
    """``"raise"`` (test), ``"warn"`` (development) or ``"off"`` (production / settings unavailable)."""
    try:
        from app.core.config import get_settings

        env = get_settings().ENV
    except Exception:  # pragma: no cover - invalid settings: never interfere
        return "off"
    if env == "test":
        return "raise"
    if env == "development":
        return "warn"
    return "off"


def _json_keys(mapper: Mapper[Any]) -> tuple[str, ...]:
    keys = _json_keys_cache.get(mapper)
    if keys is None:
        found = []
        for prop in mapper.column_attrs:
            columns = getattr(prop, "columns", None) or []
            if len(columns) == 1 and isinstance(getattr(columns[0], "type", None), JSON):
                found.append(prop.key)
        keys = tuple(found)
        _json_keys_cache[mapper] = keys
    return keys


def _freeze(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    except (TypeError, ValueError):  # pragma: no cover - circular structures
        return repr(value)


def _snapshot(state: Any, keys: Any = None) -> None:
    json_keys = _json_keys(state.mapper)
    if not json_keys:
        return
    wanted = json_keys if keys is None else [k for k in json_keys if k in keys]
    snap: dict[str, str] = state.info.setdefault(_SNAPSHOT, {})
    for key in wanted:
        if key in state.dict:
            snap[key] = _freeze(state.dict[key])


def _on_load(target: Any, _context: Any) -> None:
    if _mode() != "off":
        _snapshot(sa_inspect(target))


def _on_refresh(target: Any, _context: Any, attrs: Any) -> None:
    if _mode() != "off":
        _snapshot(sa_inspect(target), attrs)


def _violations(session: Session, objects: Any = None) -> list[str]:
    found: list[str] = []
    deleted = set(map(id, session.deleted))
    for obj in list(session.identity_map.values() if objects is None else objects):
        if id(obj) in deleted:
            continue
        state = sa_inspect(obj)
        snap = state.info.get(_SNAPSHOT)
        if not snap:
            continue
        for key, frozen in snap.items():
            if key not in state.dict or _freeze(state.dict[key]) == frozen:
                continue
            history = attributes.get_history(obj, key, passive=attributes.PASSIVE_NO_INITIALIZE)
            if not history.has_changes():
                found.append(f"{type(obj).__name__}.{key} (id={getattr(obj, 'id', '?')})")
    return found


def _before_flush(session: Session, _flush_context: Any, _instances: Any) -> None:
    mode = _mode()
    if mode == "off":
        return
    dirty = list(session.dirty)
    session.info[_SNAPSHOT] = list(session.new) + dirty
    # Only objects about to be written can lose an edit in *this* flush (e.g. ``obj.data = obj.data`` after
    # an in-place edit); everything else is checked once per commit (cheap for flush-heavy code).
    _check(session, mode, dirty)


def _before_commit(session: Session) -> None:
    # In-place edits do not mark an object modified, so a session holding nothing else is "clean" and
    # commit() skips the flush (and before_flush) entirely: check the whole identity map here.
    mode = _mode()
    if mode != "off":
        _check(session, mode)


def _check(session: Session, mode: str, objects: Any = None) -> None:
    problems = _violations(session, objects)
    if not problems:
        return
    message = (
        "JSON column(s) modified in place and NOT saved: " + ", ".join(problems) + ". Assign a new object "
        "(obj.data = {**obj.data, 'key': value}) or call sqlalchemy.orm.attributes.flag_modified(obj, 'data')."
    )
    if mode == "raise":
        raise JsonMutationError(message)
    log.warning(message)
    for obj in list(session.identity_map.values()):  # warn once per change
        _snapshot(sa_inspect(obj))


def _after_flush_postexec(session: Session, _flush_context: Any) -> None:
    flushed = session.info.pop(_SNAPSHOT, None)
    if not flushed or _mode() == "off":
        return
    for obj in flushed:
        state = sa_inspect(obj)
        if state.persistent:
            _snapshot(state)


def install(base: type, session_class: type[Session] = Session) -> None:
    """Attach the listeners to every mapped subclass of *base* and to *session_class* (idempotent)."""
    if not event.contains(base, "load", _on_load):
        event.listen(base, "load", _on_load, propagate=True)
        event.listen(base, "refresh", _on_refresh, propagate=True)
    if not event.contains(session_class, "before_flush", _before_flush):
        event.listen(session_class, "before_flush", _before_flush)
        event.listen(session_class, "before_commit", _before_commit)
        event.listen(session_class, "after_flush_postexec", _after_flush_postexec)


__all__ = ["JsonMutationError", "install"]
