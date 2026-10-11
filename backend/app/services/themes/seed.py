"""Start-up seeding of the global theme presets (DV-FR-20; ARCHITECTURE §2.14 ``@on_startup``).

:func:`seed_theme_presets` is an idempotent upsert keyed by ``(org_id IS NULL, key)``:

* missing presets are inserted (``is_preset=True``, ``review_status`` from the definition);
* existing presets get their content columns synced with the code (only changed columns are written, so an
  unchanged database is not touched and ``updated_at`` stays put);
* ``review_status`` is only set on insert – an approval recorded later by an admin (e.g. after the pilot
  decorators reviewed an adat preset) survives restarts;
* presets removed from the code are left in place (scenes and briefs may reference them).

Concurrent start-ups (API + worker) are safe: inserts run in savepoints and a lost race re-reads the row.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.hooks import on_startup
from app.db.models.theme import Theme
from app.services.themes.presets import PRESETS

log = logging.getLogger(__name__)


def _sync(row: Theme, values: dict[str, Any]) -> bool:
    changed = False
    for column, value in values.items():
        if getattr(row, column) != value:
            setattr(row, column, value)  # always a fresh object (row_values deep-copies)
            changed = True
    return changed


def seed_theme_presets(db: Session) -> dict[str, int]:
    """Insert or update every preset; returns ``{"inserted", "updated", "unchanged"}`` counts. Caller commits."""
    counts = {"inserted": 0, "updated": 0, "unchanged": 0}
    existing = {t.key: t for t in db.scalars(select(Theme).where(Theme.org_id.is_(None))).all()}
    for key, preset in PRESETS.items():
        values = preset.row_values()
        row = existing.get(key)
        if row is None:
            try:
                with db.begin_nested():
                    row = Theme(org_id=None, key=key, review_status=preset.review_status, **values)
                    db.add(row)
                    db.flush()
                counts["inserted"] += 1
                continue
            except IntegrityError:  # another process inserted it first
                row = db.scalar(select(Theme).where(Theme.org_id.is_(None), Theme.key == key))
                if row is None:  # pragma: no cover - unique violation without a row
                    raise
        if _sync(row, values):
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    db.flush()
    if counts["inserted"] or counts["updated"]:
        log.info("theme presets seeded: %s", counts)
    return counts


@on_startup(order=50)
def seed_theme_presets_on_startup(db: Session) -> None:
    """Start-up hook (runs in its own session, committed by the hook runner)."""
    seed_theme_presets(db)


__all__ = ["seed_theme_presets", "seed_theme_presets_on_startup"]
