"""Event list filters, calendar (DV-FR-96) and global search across venues, clients and events (DV-FR-96)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.db.models.event import Client, Event
from app.db.models.venue import Venue
from app.services.access import accessible_venue_ids_query, venue_access_level

SEARCH_LIMIT = 10
CALENDAR_MAX_DAYS = 92
EVENT_SORTS: dict[str, tuple[Any, ...]] = {
    "event_date": (Event.event_date.asc(), Event.start_time.asc(), Event.created_at.asc()),
    "-event_date": (Event.event_date.desc(), Event.start_time.desc(), Event.created_at.desc()),
    "created_at": (Event.created_at.asc(),),
    "-created_at": (Event.created_at.desc(),),
    "updated_at": (Event.updated_at.asc(),),
    "-updated_at": (Event.updated_at.desc(),),
    "name": (func.lower(Event.name).asc(),),
    "-name": (func.lower(Event.name).desc(),),
    "guest_count": (Event.guest_count.asc(),),
    "-guest_count": (Event.guest_count.desc(),),
}
_DIGITS_RE = re.compile(r"\D+")


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def like_pattern(q: str) -> str:
    return f"%{escape_like(q.strip().lower())}%"


def phone_fragment(q: str) -> str | None:
    """Digits of a phone-like query without the trunk/country prefix (``0812 34`` → ``81234``)."""
    digits = _DIGITS_RE.sub("", q)
    if len(digits) < 4:
        return None
    if digits.startswith("0"):
        digits = digits[1:]
    elif digits.startswith("62"):
        digits = digits[2:]
    return digits or None


def client_match(q: str) -> Any:
    pattern = like_pattern(q)
    conditions = [
        func.lower(Client.name).like(pattern, escape="\\"),
        func.lower(func.coalesce(Client.partner_name, "")).like(pattern, escape="\\"),
        func.lower(func.coalesce(Client.email, "")).like(pattern, escape="\\"),
    ]
    fragment = phone_fragment(q)
    if fragment:
        conditions.append(func.coalesce(Client.phone, "").like(f"%{escape_like(fragment)}%", escape="\\"))
    return or_(*conditions)


def event_query(
    ctx: OrgContext,
    *,
    q: str | None = None,
    statuses: Sequence[str] | None = None,
    venue_id: str | None = None,
    client_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Select[tuple[Event]]:
    """Non-deleted events of the organization matching the filters (``q``: event, client or venue name)."""
    stmt = select(Event).where(Event.org_id == ctx.org.id, Event.deleted_at.is_(None))
    if statuses:
        stmt = stmt.where(Event.status.in_(list(statuses)))
    if venue_id:
        stmt = stmt.where(Event.venue_id == venue_id)
    if client_id:
        stmt = stmt.where(Event.client_id == client_id)
    if date_from is not None:
        stmt = stmt.where(Event.event_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(Event.event_date <= date_to)
    if q and q.strip():
        pattern = like_pattern(q)
        stmt = (
            stmt.outerjoin(Client, Client.id == Event.client_id)
            .outerjoin(Venue, Venue.id == Event.venue_id)
            .where(
                or_(
                    func.lower(Event.name).like(pattern, escape="\\"),
                    func.lower(func.coalesce(Client.name, "")).like(pattern, escape="\\"),
                    func.lower(func.coalesce(Client.partner_name, "")).like(pattern, escape="\\"),
                    func.lower(func.coalesce(Venue.name, "")).like(pattern, escape="\\"),
                )
            )
        )
    return stmt


def count_rows(db: Session, stmt: Select[Any]) -> int:
    return int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)


def calendar_events(db: Session, ctx: OrgContext, date_from: date, date_to: date, venue_id: str | None) -> list[Event]:
    stmt = event_query(ctx, venue_id=venue_id, date_from=date_from, date_to=date_to)
    return list(db.scalars(stmt.order_by(Event.event_date, Event.start_time, func.lower(Event.name), Event.id)).all())


def search(db: Session, ctx: OrgContext, q: str) -> dict[str, Any]:
    """Top :data:`SEARCH_LIMIT` accessible venues, clients (only with ``client.read``) and events for *q*."""
    pattern = like_pattern(q)
    venue_ids = accessible_venue_ids_query(ctx.org.id)
    venues = db.scalars(
        select(Venue)
        .where(
            Venue.id.in_(venue_ids),
            Venue.deleted_at.is_(None),
            or_(
                func.lower(Venue.name).like(pattern, escape="\\"),
                func.lower(func.coalesce(Venue.city, "")).like(pattern, escape="\\"),
                func.lower(func.coalesce(Venue.address, "")).like(pattern, escape="\\"),
            ),
        )
        .order_by(func.lower(Venue.name), Venue.id)
        .limit(SEARCH_LIMIT)
    ).all()
    clients_included = ctx.can("client.read")
    clients: list[Client] = []
    if clients_included:
        clients = list(
            db.scalars(
                select(Client)
                .where(Client.org_id == ctx.org.id, Client.deleted_at.is_(None), client_match(q))
                .order_by(func.lower(Client.name), Client.id)
                .limit(SEARCH_LIMIT)
            ).all()
        )
    events = list(
        db.scalars(event_query(ctx, q=q).order_by(Event.event_date.desc(), Event.id).limit(SEARCH_LIMIT)).all()
    )
    names_needed_clients = {e.client_id for e in events}
    names_needed_venues = {e.venue_id for e in events}
    client_names = (
        {c.id: c.name for c in db.scalars(select(Client).where(Client.id.in_(names_needed_clients))).all()}
        if names_needed_clients else {}
    )
    venue_names = (
        {v.id: v.name for v in db.scalars(select(Venue).where(Venue.id.in_(names_needed_venues))).all()}
        if names_needed_venues else {}
    )
    return {
        "q": q,
        "venues": [
            {"id": v.id, "name": v.name, "city": v.city, "venue_type": v.venue_type,
             "access_level": venue_access_level(db, ctx.org.id, v)}
            for v in venues
        ],
        "clients": [
            {"id": c.id, "name": c.name, "partner_name": c.partner_name, "erased": c.erased_at is not None}
            for c in clients
        ],
        "events": [
            {"id": e.id, "name": e.name, "event_date": e.event_date, "status": e.status, "venue_id": e.venue_id,
             "venue_name": venue_names.get(e.venue_id), "client_id": e.client_id,
             "client_name": client_names.get(e.client_id)}
            for e in events
        ],
        "clients_included": clients_included,
    }


__all__ = [
    "CALENDAR_MAX_DAYS",
    "EVENT_SORTS",
    "SEARCH_LIMIT",
    "calendar_events",
    "client_match",
    "count_rows",
    "escape_like",
    "event_query",
    "like_pattern",
    "phone_fragment",
    "search",
]
