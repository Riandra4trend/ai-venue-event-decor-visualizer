"""PRD pilot goal metrics (``GET /metrics/pilot``; PRD "Goals" table).

All metrics are scoped to one organization; soft-deleted events, scenes and images are excluded. The
optional period ``[from, to]`` (dates, inclusive, in the organization's time zone) filters:

=========================  ========================================================================
metric                     definition (period filter)
=========================  ========================================================================
preview_speed              p50 / p90 seconds of succeeded themed previews (``Generation.mode`` catalog
                           or inspiration): ``Generation.timing`` queue wait + run time (``queued_ms`` +
                           ``run_ms``, or an explicit total); period on generation ``created_at``
venue_fidelity             % of decorator ratings with ``venue_fidelity = true`` (rating ``created_at``)
buildable                  % of ratings with ``buildable = true`` on **catalog-mode** images only
revisions                  change-request versions (``SceneVersion.source = change_request``) and all
                           versions per booked event (status booked/completed; event ``created_at``)
time_to_first_proposal     median hours from ``Event.created_at`` to the first generated proposal
                           (``Quote.proposal.generated_at``)
conversion                 events with a sent quote (sent/accepted/rejected/expired) that were won
                           (a quote accepted or the event booked/completed)
bom_accuracy               % of checklist lines whose ``quantity_actual`` is within ±10 % of
                           ``quantity_planned`` (+ mean absolute deviation); line checked/updated time
counts                     events, preview images, share-link views (links created in the period),
                           votes, comments
=========================  ========================================================================

Every metric carries its PRD target (``≤20 s``, ``≥90%``, ``≥80%``, ``≤2 h``, ``−40%``, ``+20%``,
``±10%``) and ``met`` (``None`` when there is no data or – for the relative targets – no comparable
previous period). The relative targets compare with the previous period of equal length (only when both
``from`` and ``to`` are given). Empty data gives ``None`` values, never division errors.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.timeutil import ensure_utc, get_zone, parse_iso, utcnow
from app.db.models.event import Event, Scene, SceneVersion
from app.db.models.preview import GeneratedImage, Generation, PreviewRating
from app.db.models.quote import ChecklistItem, Quote, SetupGuide
from app.db.models.share import Comment, ShareLink, Vote

PREVIEW_MODES = ("catalog", "inspiration")
BOOKED_STATUSES = ("booked", "completed")
SENT_QUOTE_STATUSES = ("sent", "accepted", "rejected", "expired")
BOM_TOLERANCE_PCT = 10.0

TARGETS: dict[str, dict[str, Any]] = {
    "preview_speed": {"label": "≤20 s", "comparison": "<=", "value": 20.0, "unit": "s"},
    "venue_fidelity": {"label": "≥90%", "comparison": ">=", "value": 90.0, "unit": "%"},
    "buildable": {"label": "≥80%", "comparison": ">=", "value": 80.0, "unit": "%"},
    "time_to_first_proposal": {"label": "≤2 h", "comparison": "<=", "value": 2.0, "unit": "h"},
    "revisions": {"label": "−40%", "comparison": "change<=", "value": -40.0, "unit": "%"},
    "conversion": {"label": "+20%", "comparison": "change>=", "value": 20.0, "unit": "%"},
    "bom_accuracy": {"label": "±10%", "comparison": "within", "value": BOM_TOLERANCE_PCT, "unit": "%"},
}

_MS_KEYS = ("total_ms", "elapsed_ms", "duration_ms", "wall_ms", "total_time_ms")
_S_KEYS = ("total_s", "total_sec", "total_seconds", "elapsed_s", "elapsed_sec", "elapsed_seconds", "duration_s",
           "duration_sec", "duration_seconds", "seconds")
_START_KEYS = ("queued_at", "created_at", "requested_at", "started_at")
_END_KEYS = ("finished_at", "completed_at", "ended_at", "done_at")


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Period:
    """UTC half-open interval ``[start, end)``; ``None`` bounds are open."""

    start: datetime | None
    end: datetime | None

    def apply(self, stmt: Select[Any], column: Any) -> Select[Any]:
        if self.start is not None:
            stmt = stmt.where(column >= self.start)
        if self.end is not None:
            stmt = stmt.where(column < self.end)
        return stmt

    def contains(self, value: datetime | None) -> bool:
        if value is None:
            return False
        value = ensure_utc(value)  # type: ignore[assignment]
        return (self.start is None or value >= self.start) and (self.end is None or value < self.end)


def make_period(date_from: date | None, date_to: date | None, tz_name: str | None) -> Period:
    """Inclusive local dates → UTC ``[start, end)``."""
    zone = get_zone(tz_name)
    start = datetime.combine(date_from, time.min, tzinfo=zone).astimezone(UTC) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=zone).astimezone(UTC) if date_to else None
    return Period(start, end)


def previous_period(date_from: date | None, date_to: date | None) -> tuple[date, date] | None:
    """The period of equal length right before ``[from, to]`` (``None`` unless both are given)."""
    if date_from is None or date_to is None:
        return None
    days = (date_to - date_from).days + 1
    return date_from - timedelta(days=days), date_from - timedelta(days=1)


def percentile(values: Iterable[float], p: float) -> float | None:
    """Linear-interpolation percentile (NumPy's default method); ``None`` for no values."""
    data = sorted(float(v) for v in values)
    if not data:
        return None
    if len(data) == 1:
        return data[0]
    rank = (len(data) - 1) * min(1.0, max(0.0, p))
    low = math.floor(rank)
    high = math.ceil(rank)
    return data[low] + (data[high] - data[low]) * (rank - low)


def _rate(positive: int, total: int) -> float | None:
    return round(positive * 100.0 / total, 1) if total else None


def _round(value: float | None, digits: int = 2) -> float | None:
    return round(value, digits) if value is not None else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def generation_seconds(timing: Any) -> float | None:
    """Request-to-result time in seconds from ``Generation.timing``.

    Accepted conventions, in order: an explicit total (``total_ms``, ``elapsed_ms`` … / ``total_s`` …); the
    preview pipeline's ``{queued_ms, run_ms, …}`` (queue wait + run time = what the user waits for); ISO
    ``queued_at``/``started_at`` … ``finished_at`` timestamps.
    """
    if not isinstance(timing, dict):
        return None
    for key in _MS_KEYS:
        value = _number(timing.get(key))
        if value is not None:
            return value / 1000.0
    for key in _S_KEYS:
        value = _number(timing.get(key))
        if value is not None:
            return value
    run_ms = _number(timing.get("run_ms"))
    if run_ms is not None:
        return (run_ms + (_number(timing.get("queued_ms")) or 0.0)) / 1000.0
    start = next((d for d in (safe_iso(timing.get(k)) for k in _START_KEYS) if d is not None), None)
    end = next((d for d in (safe_iso(timing.get(k)) for k in _END_KEYS) if d is not None), None)
    if start is not None and end is not None:
        seconds = (ensure_utc(end) - ensure_utc(start)).total_seconds()  # type: ignore[operator]
        return seconds if seconds >= 0 else None
    return None


def safe_iso(value: Any) -> datetime | None:
    """``parse_iso`` that returns ``None`` for missing or malformed values."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return parse_iso(value)
    except (TypeError, ValueError):
        return None


def _change_pct(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous <= 0:
        return None
    return round((current - previous) * 100.0 / previous, 1)


def _target(key: str) -> dict[str, Any]:
    return dict(TARGETS[key])


# ---------------------------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------------------------
def preview_speed(db: Session, org_id: str, period: Period) -> dict[str, Any]:
    stmt = select(Generation.timing).where(
        Generation.org_id == org_id,
        Generation.mode.in_(PREVIEW_MODES),
        Generation.status == "succeeded",
    )
    timings = db.scalars(period.apply(stmt, Generation.created_at))
    seconds = [s for s in (generation_seconds(t) for t in timings) if s is not None]
    p50, p90 = percentile(seconds, 0.5), percentile(seconds, 0.9)
    return {
        "p50_s": _round(p50),
        "p90_s": _round(p90),
        "count": len(seconds),
        "target": _target("preview_speed"),
        "met": (p90 <= TARGETS["preview_speed"]["value"]) if p90 is not None else None,
    }


def _rating_rate(
    db: Session, org_id: str, period: Period, *, column: Any, catalog_only: bool, key: str
) -> dict[str, Any]:
    stmt = (
        select(column)
        .join(GeneratedImage, GeneratedImage.id == PreviewRating.image_id)
        .where(GeneratedImage.org_id == org_id, GeneratedImage.deleted_at.is_(None), column.is_not(None))
    )
    if catalog_only:
        stmt = stmt.join(Generation, Generation.id == GeneratedImage.generation_id).where(Generation.mode == "catalog")
    values = list(db.scalars(period.apply(stmt, PreviewRating.created_at)))
    positive = sum(1 for v in values if v)
    rate = _rate(positive, len(values))
    return {
        "rate_pct": rate,
        "positive": positive,
        "rated": len(values),
        "target": _target(key),
        "met": (rate >= TARGETS[key]["value"]) if rate is not None else None,
    }


def _booked_events(db: Session, org_id: str, period: Period) -> list[str]:
    stmt = select(Event.id).where(
        Event.org_id == org_id, Event.deleted_at.is_(None), Event.status.in_(BOOKED_STATUSES)
    )
    return list(db.scalars(period.apply(stmt, Event.created_at)))


def _revision_stats(db: Session, org_id: str, period: Period) -> dict[str, Any]:
    event_ids = _booked_events(db, org_id, period)
    change_requests = total = 0
    if event_ids:
        rows = db.execute(
            select(SceneVersion.source, func.count(SceneVersion.id))
            .join(Scene, Scene.id == SceneVersion.scene_id)
            .where(Scene.event_id.in_(event_ids), Scene.deleted_at.is_(None))
            .group_by(SceneVersion.source)
        ).all()
        for source, count in rows:
            total += int(count)
            if source == "change_request":
                change_requests += int(count)
    booked = len(event_ids)
    return {
        "booked_events": booked,
        "change_request_rounds": change_requests,
        "total_versions": total,
        "rounds_per_booked_event": round(change_requests / booked, 2) if booked else None,
        "versions_per_booked_event": round(total / booked, 2) if booked else None,
    }


def revisions(db: Session, org_id: str, period: Period, previous: Period | None) -> dict[str, Any]:
    current = _revision_stats(db, org_id, period)
    prev = _revision_stats(db, org_id, previous)["rounds_per_booked_event"] if previous else None
    change = _change_pct(current["rounds_per_booked_event"], prev)
    return {
        **current,
        "previous_rounds_per_booked_event": prev,
        "change_pct": change,
        "target": _target("revisions"),
        "met": (change <= TARGETS["revisions"]["value"]) if change is not None else None,
    }


def time_to_first_proposal(db: Session, org_id: str, period: Period) -> dict[str, Any]:
    stmt = (
        select(Event.id, Event.created_at, Quote.proposal)
        .join(Quote, Quote.event_id == Event.id)
        .where(Event.org_id == org_id, Event.deleted_at.is_(None))
    )
    first: dict[str, float] = {}
    for event_id, created_at, proposal in db.execute(period.apply(stmt, Event.created_at)).all():
        generated = safe_iso(proposal.get("generated_at")) if isinstance(proposal, dict) else None
        if generated is None or created_at is None:
            continue
        hours = (ensure_utc(generated) - ensure_utc(created_at)).total_seconds() / 3600.0  # type: ignore[operator]
        if hours < 0:
            continue  # clock skew / imported data: not a meaningful lead time
        first[event_id] = min(hours, first.get(event_id, math.inf))
    values = list(first.values())
    median = statistics.median(values) if values else None
    return {
        "median_hours": _round(median),
        "count": len(values),
        "target": _target("time_to_first_proposal"),
        "met": (median <= TARGETS["time_to_first_proposal"]["value"]) if median is not None else None,
    }


def _conversion_stats(db: Session, org_id: str, period: Period) -> tuple[int, int]:
    stmt = (
        select(Event.id, Event.status, Quote.status)
        .join(Quote, Quote.event_id == Event.id)
        .where(Event.org_id == org_id, Event.deleted_at.is_(None), Quote.status.in_(SENT_QUOTE_STATUSES))
    )
    won: dict[str, bool] = {}
    for event_id, event_status, quote_status in db.execute(period.apply(stmt, Event.created_at)).all():
        converted = quote_status == "accepted" or event_status in BOOKED_STATUSES
        won[event_id] = won.get(event_id, False) or converted
    return len(won), sum(1 for v in won.values() if v)


def conversion(db: Session, org_id: str, period: Period, previous: Period | None) -> dict[str, Any]:
    sent, converted = _conversion_stats(db, org_id, period)
    rate = _rate(converted, sent)
    prev_rate = None
    if previous is not None:
        prev_sent, prev_converted = _conversion_stats(db, org_id, previous)
        prev_rate = _rate(prev_converted, prev_sent)
    change = _change_pct(rate, prev_rate)
    return {
        "events_with_sent_quote": sent,
        "converted": converted,
        "rate_pct": rate,
        "previous_rate_pct": prev_rate,
        "change_pct": change,
        "target": _target("conversion"),
        "met": (change >= TARGETS["conversion"]["value"]) if change is not None else None,
    }


def bom_deviation_pct(planned: float, actual: float) -> float:
    """Absolute deviation of *actual* from *planned* in % (planned 0: 0 % if actual is 0, else 100 %)."""
    if planned > 0:
        return abs(actual - planned) * 100.0 / planned
    return 0.0 if actual == 0 else 100.0


def bom_accuracy(db: Session, org_id: str, period: Period) -> dict[str, Any]:
    stmt = (
        select(ChecklistItem.quantity_planned, ChecklistItem.quantity_actual)
        .join(SetupGuide, SetupGuide.id == ChecklistItem.guide_id)
        .join(Event, Event.id == SetupGuide.event_id)
        .where(Event.org_id == org_id, Event.deleted_at.is_(None), ChecklistItem.quantity_actual.is_not(None))
    )
    stmt = period.apply(stmt, func.coalesce(ChecklistItem.checked_at, ChecklistItem.updated_at))
    deviations = [
        bom_deviation_pct(float(planned or 0.0), float(actual))
        for planned, actual in db.execute(stmt).all()
        if actual is not None and math.isfinite(float(actual))
    ]
    within = sum(1 for d in deviations if d <= BOM_TOLERANCE_PCT + 1e-9)
    mean_dev = sum(deviations) / len(deviations) if deviations else None
    return {
        "lines": len(deviations),
        "within_tolerance": within,
        "rate_pct": _rate(within, len(deviations)),
        "mean_abs_deviation_pct": _round(mean_dev, 1),
        "tolerance_pct": BOM_TOLERANCE_PCT,
        "target": _target("bom_accuracy"),
        "met": (mean_dev <= BOM_TOLERANCE_PCT + 1e-9) if mean_dev is not None else None,
    }


def counts(db: Session, org_id: str, period: Period) -> dict[str, int]:
    events = db.scalar(
        period.apply(
            select(func.count(Event.id)).where(Event.org_id == org_id, Event.deleted_at.is_(None)), Event.created_at
        )
    )
    previews = db.scalar(
        period.apply(
            select(func.count(GeneratedImage.id)).where(
                GeneratedImage.org_id == org_id, GeneratedImage.deleted_at.is_(None), GeneratedImage.kind == "preview"
            ),
            GeneratedImage.created_at,
        )
    )
    share_views = db.scalar(
        period.apply(
            select(func.coalesce(func.sum(ShareLink.access_count), 0))
            .join(Event, Event.id == ShareLink.event_id)
            .where(ShareLink.org_id == org_id, Event.deleted_at.is_(None)),
            ShareLink.created_at,
        )
    )
    votes = db.scalar(
        period.apply(
            select(func.count(Vote.id))
            .join(Event, Event.id == Vote.event_id)
            .where(Event.org_id == org_id, Event.deleted_at.is_(None)),
            Vote.created_at,
        )
    )
    comments = db.scalar(
        period.apply(
            select(func.count(Comment.id))
            .join(Event, Event.id == Comment.event_id)
            .where(Event.org_id == org_id, Event.deleted_at.is_(None)),
            Comment.created_at,
        )
    )
    return {
        "events": int(events or 0),
        "previews": int(previews or 0),
        "share_views": int(share_views or 0),
        "votes": int(votes or 0),
        "comments": int(comments or 0),
    }


def compute_pilot_metrics(
    db: Session, org_id: str, *, date_from: date | None = None, date_to: date | None = None, tz_name: str | None = None
) -> dict[str, Any]:
    """Every pilot metric for *org_id* (see module docs)."""
    period = make_period(date_from, date_to, tz_name)
    prev_dates = previous_period(date_from, date_to)
    previous = make_period(prev_dates[0], prev_dates[1], tz_name) if prev_dates else None
    return {
        "period": {"from": date_from, "to": date_to, "previous_from": prev_dates[0] if prev_dates else None,
                   "previous_to": prev_dates[1] if prev_dates else None},
        "generated_at": utcnow(),
        "preview_speed": preview_speed(db, org_id, period),
        "venue_fidelity": _rating_rate(db, org_id, period, column=PreviewRating.venue_fidelity, catalog_only=False,
                                       key="venue_fidelity"),
        "buildable": _rating_rate(db, org_id, period, column=PreviewRating.buildable, catalog_only=True,
                                  key="buildable"),
        "revisions": revisions(db, org_id, period, previous),
        "time_to_first_proposal": time_to_first_proposal(db, org_id, period),
        "conversion": conversion(db, org_id, period, previous),
        "bom_accuracy": bom_accuracy(db, org_id, period),
        "counts": counts(db, org_id, period),
    }


__all__ = [
    "BOM_TOLERANCE_PCT",
    "TARGETS",
    "Period",
    "bom_deviation_pct",
    "compute_pilot_metrics",
    "generation_seconds",
    "make_period",
    "percentile",
    "previous_period",
]
