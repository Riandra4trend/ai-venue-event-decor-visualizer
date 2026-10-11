"""Package B6 — clients, events, options (scenes), versions, placed items, compare, templates, calendar and
search (ARCHITECTURE §3 "B6"; PRD DV-FR-50, 52, 91, 92, 93, 94, 96).

Permissions (§2.6): clients ``client.read`` / ``client.write`` / ``client.erase``; events ``event.read`` /
``event.write``; options, items, versions and templates ``event.read`` to read and ``scene.write`` to change;
sharing with the client and approval ``scene.approve``. Other organizations' rows are 404.

Every mutation of an option's content (``PATCH /scenes/{id}``, item endpoints) requires ``base_revision`` and
answers 409 ``scene.revision_conflict`` (``details.scene`` = the current option) when it is stale; responses
carry the new ``revision``.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Path, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext, Pagination, get_db, pagination, require
from app.core.enums import EventStatus, SceneStatus
from app.core.errors import AppError, Conflict, Forbidden, NotFound, ValidationFailed
from app.core.timeutil import today_in, utcnow
from app.db.models.event import Client, Event, Scene, SceneVersion, Template
from app.db.models.venue import Venue
from app.schemas.common import OkOut, OrgSettings, Page
from app.schemas.events import (
    ApproveIn,
    CalendarOut,
    ClientCreate,
    ClientDetailOut,
    ClientEraseOut,
    ClientExportOut,
    ClientOut,
    ClientUpdate,
    CompareOut,
    EventCreate,
    EventListItem,
    EventOut,
    EventUpdate,
    ItemBatchIn,
    ItemBatchOut,
    ItemOpOut,
    PlacedItemCreate,
    PlacedItemListOut,
    PlacedItemPatch,
    SceneCreate,
    SceneCreateOut,
    SceneDuplicateIn,
    SceneOut,
    SceneStatusIn,
    SceneStatusOut,
    SceneSummary,
    SceneUpdate,
    SearchOut,
    TemplateApplyIn,
    TemplateApplyOut,
    TemplateCreateIn,
    TemplateDetailOut,
    TemplateOut,
    TemplateUpdate,
    VersionCreate,
    VersionDetailOut,
    VersionOut,
    VersionRestoreIn,
    VersionRestoreOut,
)
from app.services import versioning
from app.services.access import (
    get_event_or_404,
    get_scene_or_404,
    get_venue_or_404,
    level_at_least,
    venue_access_level,
)
from app.services.events import clients as client_svc
from app.services.events import lifecycle, queries, scenes as scene_svc, serializers as ser
from app.services.events import templates as template_svc
from app.services.events.areas import build_compare, event_areas
from app.services.events.placements import apply_item_op

router = APIRouter(tags=["events"])

ClientId = Annotated[str, Path(min_length=1, max_length=64)]
EventId = Annotated[str, Path(min_length=1, max_length=64)]
SceneId = Annotated[str, Path(min_length=1, max_length=64)]
ItemId = Annotated[str, Path(min_length=1, max_length=64)]
TemplateId = Annotated[str, Path(min_length=1, max_length=64)]
DB = Annotated[Session, Depends(get_db)]
Pager = Annotated[Pagination, Depends(pagination)]
ClientReader = Annotated[OrgContext, Depends(require("client.read"))]
ClientWriter = Annotated[OrgContext, Depends(require("client.write"))]
ClientEraser = Annotated[OrgContext, Depends(require("client.erase"))]
EventReader = Annotated[OrgContext, Depends(require("event.read"))]
EventWriter = Annotated[OrgContext, Depends(require("event.write"))]
SceneWriter = Annotated[OrgContext, Depends(require("scene.write"))]
SceneApprover = Annotated[OrgContext, Depends(require("scene.approve"))]


# =============================================================================================
# helpers
# =============================================================================================
def _usable_venue(db: Session, ctx: OrgContext, venue_id: str) -> Venue:
    """A venue the organization may use in events (own, or shared with ``use``/``edit``)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    level = venue_access_level(db, ctx.org.id, venue)
    if not level_at_least(level, "use"):
        raise Forbidden("events.venue_not_usable", details={"level": level, "need": "use"})
    return venue


def _active_client(db: Session, ctx: OrgContext, client_id: str) -> Client:
    client = client_svc.get_client_or_404(db, ctx, client_id)
    if client.erased_at is not None:
        raise Conflict("events.client_erased", details={"client_id": client.id})
    return client


def _scene_and_event(db: Session, ctx: OrgContext, scene_id: str) -> tuple[Scene, Event]:
    scene = get_scene_or_404(db, ctx, scene_id)
    event = db.get(Event, scene.event_id)
    if event is None:  # pragma: no cover - FK guarantees existence
        raise NotFound("scene.not_found")
    return scene, event


def _lock_revision(db: Session, ctx: OrgContext, scene: Scene, base_revision: int) -> None:
    scene_svc.lock_revision(db, scene, base_revision, lambda current: ser.scene_out_dict(db, ctx, current))


def _scene_out(db: Session, ctx: OrgContext, scene: Scene) -> SceneOut:
    return ser.scene_out(db, ctx, scene)


def _status_out(db: Session, ctx: OrgContext, scene: Scene, result: dict[str, Any]) -> SceneStatusOut:
    event = result.get("event") or db.get(Event, scene.event_id)
    return SceneStatusOut(
        scene=_scene_out(db, ctx, scene),
        event=ser.event_state(event),
        version=ser.version_out(db, result.get("version")),
        demoted_scene_ids=list(result.get("demoted_scene_ids") or []),
    )


def _item_op_out(result: dict[str, Any]) -> ItemOpOut:
    return ItemOpOut.model_validate(result)


# =============================================================================================
# clients
# =============================================================================================
@router.get("/clients", response_model=Page[ClientOut])
def list_clients(
    ctx: ClientReader,
    db: DB,
    page: Pager,
    q: Annotated[str | None, Query(max_length=100, description="Name, partner, email or phone")] = None,
    include_erased: Annotated[bool, Query(description="Include anonymized (erased) clients")] = True,
) -> dict[str, Any]:
    """Clients of the organization (by name)."""
    stmt = select(Client).where(Client.org_id == ctx.org.id, Client.deleted_at.is_(None))
    if q and q.strip():
        stmt = stmt.where(queries.client_match(q))
    if not include_erased:
        stmt = stmt.where(Client.erased_at.is_(None))
    total = queries.count_rows(db, stmt)
    rows = db.scalars(stmt.order_by(func.lower(Client.name), Client.id).limit(page.limit).offset(page.offset)).all()
    counts = ser.client_event_counts(db, [c.id for c in rows])
    return page.page([ser.client_out(c, counts.get(c.id, 0)) for c in rows], total)


@router.post("/clients", response_model=ClientOut, status_code=status.HTTP_201_CREATED)
def create_client(
    body: ClientCreate, ctx: ClientWriter, db: DB
) -> ClientOut:
    """Create a client. ``consent_pdp`` must be true (UU PDP); phones are normalized to E.164."""
    if body.consent_pdp is not True:
        raise ValidationFailed("events.consent_required", details={"field": "consent_pdp"})
    client = Client(
        org_id=ctx.org.id,
        name=body.name,
        partner_name=client_svc.clean_text(body.partner_name),
        phone=client_svc.normalize_phone(body.phone),
        email=client_svc.normalize_email(body.email),
        notes=client_svc.clean_text(body.notes),
        locale=body.locale or ctx.org.default_locale or "id",
        consent_pdp_at=utcnow(),
    )
    db.add(client)
    db.commit()
    return ser.client_out(client, 0)


@router.get("/clients/{client_id}", response_model=ClientDetailOut)
def get_client(client_id: ClientId, ctx: ClientReader, db: DB) -> ClientDetailOut:
    """A client with their (non-deleted) events, newest first."""
    client = client_svc.get_client_or_404(db, ctx, client_id)
    events = db.scalars(
        select(Event)
        .where(Event.client_id == client.id, Event.org_id == ctx.org.id, Event.deleted_at.is_(None))
        .order_by(Event.event_date.desc(), Event.created_at.desc())
    ).all()
    out = ser.client_out(client, len(events))
    return ClientDetailOut(**out.model_dump(), events=[ser.event_brief(e) for e in events])


@router.patch("/clients/{client_id}", response_model=ClientOut)
def update_client(
    client_id: ClientId, body: ClientUpdate, ctx: ClientWriter, db: DB
) -> ClientOut:
    """Update a client (409 ``events.client_erased`` after erasure). ``null`` clears optional fields."""
    client = client_svc.get_client_or_404(db, ctx, client_id)
    if client.erased_at is not None:
        raise Conflict("events.client_erased", details={"client_id": client.id})
    fields = body.model_fields_set
    if "name" in fields and body.name is not None:
        client.name = body.name
    if "partner_name" in fields:
        client.partner_name = client_svc.clean_text(body.partner_name)
    if "phone" in fields:
        client.phone = client_svc.normalize_phone(body.phone)
    if "email" in fields:
        client.email = client_svc.normalize_email(body.email)
    if "notes" in fields:
        client.notes = client_svc.clean_text(body.notes)
    if "locale" in fields and body.locale:
        client.locale = body.locale
    db.commit()
    return ser.client_out(client, ser.client_event_counts(db, [client.id]).get(client.id, 0))


@router.delete("/clients/{client_id}", response_model=OkOut)
def delete_client(client_id: ClientId, ctx: ClientWriter, db: DB) -> OkOut:
    """Soft-delete a client without (non-deleted) events (409 ``events.client_has_events``)."""
    client = client_svc.get_client_or_404(db, ctx, client_id)
    count = ser.client_event_counts(db, [client.id]).get(client.id, 0)
    if count:
        raise Conflict("events.client_has_events", params={"count": count}, details={"events": count})
    client.deleted_at = utcnow()
    audit_ctx(db, ctx, action="client.delete", entity_type="client", entity_id=client.id)
    db.commit()
    return OkOut()


@router.post("/clients/{client_id}/erase", response_model=ClientEraseOut)
def erase_client(client_id: ClientId, ctx: ClientEraser, db: DB) -> ClientEraseOut:
    """UU PDP erasure: anonymize the client and the voter names of their events' share links (audited).
    Events, votes, comments and financial records are kept. Idempotent."""
    client = client_svc.get_client_or_404(db, ctx, client_id, include_deleted=True)
    stats = client_svc.erase_client(db, client)
    audit_ctx(db, ctx, action="client.erase", entity_type="client", entity_id=client.id, data=stats)
    db.commit()
    count = ser.client_event_counts(db, [client.id]).get(client.id, 0)
    return ClientEraseOut(client=ser.client_out(client, count), **stats)


@router.get("/clients/{client_id}/export", response_model=ClientExportOut)
def export_client(
    client_id: ClientId, response: Response, ctx: ClientReader, db: DB
) -> dict[str, Any]:
    """Data-subject export (UU PDP): the client with their events, votes and comments (audited)."""
    client = client_svc.get_client_or_404(db, ctx, client_id, include_deleted=True)
    data = client_svc.export_client(db, client)
    audit_ctx(db, ctx, action="client.export", entity_type="client", entity_id=client.id,
              data={"events": len(data["events"]), "votes": len(data["votes"]), "comments": len(data["comments"])})
    db.commit()
    response.headers["Content-Disposition"] = f'attachment; filename="client-{client.id}.json"'
    return data


# =============================================================================================
# events
# =============================================================================================
EventSort = Literal[
    "event_date", "-event_date", "created_at", "-created_at", "updated_at", "-updated_at", "name", "-name",
    "guest_count", "-guest_count",
]


@router.get("/events", response_model=Page[EventListItem])
def list_events(
    ctx: EventReader,
    db: DB,
    page: Pager,
    q: Annotated[str | None, Query(max_length=100, description="Event, client or venue name")] = None,
    event_status: Annotated[list[EventStatus] | None, Query(alias="status", description="Repeat for several")] = None,
    venue_id: Annotated[str | None, Query(max_length=64)] = None,
    client_id: Annotated[str | None, Query(max_length=64)] = None,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    sort: Annotated[EventSort, Query()] = "event_date",
) -> dict[str, Any]:
    """Events of the organization with filters, pagination and sorting."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationFailed(
            "events.invalid_date_range", details={"date_from": str(date_from), "date_to": str(date_to)}
        )
    stmt = queries.event_query(
        ctx,
        q=q,
        statuses=[s.value for s in event_status] if event_status else None,
        venue_id=venue_id,
        client_id=client_id,
        date_from=date_from,
        date_to=date_to,
    )
    total = queries.count_rows(db, stmt)
    rows = db.scalars(stmt.order_by(*queries.EVENT_SORTS[sort], Event.id).limit(page.limit).offset(page.offset)).all()
    return page.page(ser.event_list_items(db, ctx, rows), total)


@router.post("/events", response_model=EventOut, status_code=status.HTTP_201_CREATED)
def create_event(body: EventCreate, ctx: EventWriter, db: DB) -> EventOut:
    """Create an event linking a client, a usable venue (own, or shared with ``use``/``edit``) and a date."""
    client = _active_client(db, ctx, body.client_id)
    venue = _usable_venue(db, ctx, body.venue_id)
    seats = body.seats_per_table
    if seats is None:
        seats = min(30, max(1, int(OrgSettings.from_stored(ctx.org.settings).seats_per_table_default)))
    event = Event(
        org_id=ctx.org.id,
        client_id=client.id,
        venue_id=venue.id,
        name=body.name,
        event_type=body.event_type.value,
        event_date=body.event_date,
        start_time=body.start_time,
        guest_count=body.guest_count,
        seats_per_table=seats,
        table_count_override=body.table_count_override,
        layout=body.layout.model_dump(mode="json") if body.layout is not None else None,
        status=body.status,
        locale=body.locale or client.locale or ctx.org.default_locale or "id",
        notes=client_svc.clean_text(body.notes),
        created_by=ctx.user.id,
    )
    db.add(event)
    db.commit()
    return ser.event_out(db, ctx, event)


@router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: EventId, ctx: EventReader, db: DB) -> EventOut:
    """An event with client and venue summaries, options (with thumbnails) and comment/vote counts."""
    return ser.event_out(db, ctx, get_event_or_404(db, ctx, event_id))


@router.patch("/events/{event_id}", response_model=EventOut)
def update_event(
    event_id: EventId, body: EventUpdate, ctx: EventWriter, db: DB
) -> EventOut:
    """Update an event. Status changes follow the pipeline (409 ``events.invalid_transition``)."""
    event = get_event_or_404(db, ctx, event_id)
    fields = body.model_fields_set
    if "client_id" in fields and body.client_id and body.client_id != event.client_id:
        event.client_id = _active_client(db, ctx, body.client_id).id
    if "venue_id" in fields and body.venue_id and body.venue_id != event.venue_id:
        venue = _usable_venue(db, ctx, body.venue_id)
        if scene_svc.scene_uses_venue_photos(db, event):
            raise Conflict("events.venue_change_blocked")
        event.venue_id = venue.id
    if "status" in fields and body.status is not None:
        if lifecycle.check_event_transition(event.status, body.status.value, ctx.locale):
            event.status = body.status.value
    for field in ("name", "event_date", "guest_count", "seats_per_table"):
        if field in fields and getattr(body, field) is not None:
            setattr(event, field, getattr(body, field))
    if "event_type" in fields and body.event_type is not None:
        event.event_type = body.event_type.value
    if "locale" in fields and body.locale:
        event.locale = body.locale
    if "start_time" in fields:
        event.start_time = body.start_time
    if "table_count_override" in fields:
        event.table_count_override = body.table_count_override
    if "layout" in fields:
        event.layout = body.layout.model_dump(mode="json") if body.layout is not None else None
    if "notes" in fields:
        event.notes = client_svc.clean_text(body.notes)
    db.commit()
    return ser.event_out(db, ctx, event)


@router.delete("/events/{event_id}", response_model=OkOut)
def delete_event(event_id: EventId, ctx: EventWriter, db: DB) -> OkOut:
    """Soft-delete an event (409 ``events.cannot_delete`` when booked or completed)."""
    event = get_event_or_404(db, ctx, event_id)
    if event.status in lifecycle.UNDELETABLE_EVENT_STATUSES:
        raise Conflict("events.cannot_delete", details={"status": event.status})
    event.deleted_at = utcnow()
    db.commit()
    return OkOut()


@router.get("/calendar", response_model=CalendarOut)
def get_calendar(
    ctx: EventReader,
    db: DB,
    date_from: Annotated[
        date | None, Query(alias="from", description="Default: first day of the month of `to` (else of today)")
    ] = None,
    date_to: Annotated[date | None, Query(alias="to", description="Default: last day of the month of `from`")] = None,
    venue_id: Annotated[str | None, Query(max_length=64)] = None,
) -> CalendarOut:
    """Days with events between ``from`` and ``to`` (inclusive, at most 92 days), optionally for one venue."""
    if date_from is None:
        date_from = (date_to or today_in(ctx.org.timezone)).replace(day=1)
    if date_to is None:
        next_month = (date_from.replace(day=1) + timedelta(days=32)).replace(day=1)
        date_to = next_month - timedelta(days=1)
    if date_from > date_to:
        raise ValidationFailed("events.invalid_date_range", details={"from": str(date_from), "to": str(date_to)})
    if (date_to - date_from).days + 1 > queries.CALENDAR_MAX_DAYS:
        raise ValidationFailed("events.calendar_range_too_large", params={"max_days": queries.CALENDAR_MAX_DAYS})
    events = queries.calendar_events(db, ctx, date_from, date_to, venue_id)
    items = ser.event_list_items(db, ctx, events)
    days: dict[date, list[dict[str, Any]]] = {}
    for event, item in zip(events, items, strict=True):
        days.setdefault(event.event_date, []).append(
            {"id": item.id, "name": item.name, "event_type": item.event_type, "status": item.status,
             "start_time": item.start_time, "guest_count": item.guest_count, "venue": item.venue, "client": item.client}
        )
    return CalendarOut.model_validate(
        {
            "date_from": date_from,
            "date_to": date_to,
            "venue_id": venue_id,
            "total": len(events),
            "days": [{"date": day, "events": entries} for day, entries in sorted(days.items())],
        }
    )


@router.get("/search", response_model=SearchOut)
def global_search(
    ctx: EventReader,
    db: DB,
    q: Annotated[str, Query(min_length=2, max_length=100, description="At least 2 characters")],
) -> dict[str, Any]:
    """Search accessible venues, clients (only with ``client.read``) and events — top 10 each."""
    text = q.strip()
    if len(text) < 2:
        raise ValidationFailed("events.search_too_short", params={"min_length": 2})
    return queries.search(db, ctx, text)


# =============================================================================================
# options (scenes)
# =============================================================================================
@router.get("/events/{event_id}/scenes", response_model=Page[SceneSummary])
def list_event_scenes(
    event_id: EventId, ctx: EventReader, db: DB, page: Pager
) -> dict[str, Any]:
    """Options (A–F) of an event with thumbnails, item and vote counts."""
    event = get_event_or_404(db, ctx, event_id)
    scenes = scene_svc.active_scenes(db, event.id)
    window = scenes[page.offset : page.offset + page.limit]
    return page.page(ser.scene_summaries(db, ctx, event, window), len(scenes))


@router.post("/events/{event_id}/scenes", response_model=SceneCreateOut, status_code=status.HTTP_201_CREATED)
def create_scene(
    event_id: EventId, body: SceneCreate, ctx: SceneWriter, db: DB
) -> SceneCreateOut:
    """New option from blank, a theme (palette/elements/mood), a template (re-fitted) or a duplicate.
    Labels are assigned A..F (max 6 per event)."""
    event = get_event_or_404(db, ctx, event_id)
    source = body.source or (
        "theme" if body.theme_id else "template" if body.template_id else "duplicate" if body.duplicate_of else "blank"
    )
    report: dict[str, Any] | None = None
    if source == "theme":
        if not body.theme_id:
            raise ValidationFailed(
                "events.source_required", params={"field": "theme_id"}, details={"field": "theme_id"}
            )
        theme = scene_svc.get_theme_or_404(db, ctx, body.theme_id)
        scene, _ = scene_svc.create_scene_from_theme(db, ctx, event, theme, name=body.name, label=body.label)
    elif source == "template":
        if not body.template_id:
            raise ValidationFailed("events.source_required", params={"field": "template_id"},
                                   details={"field": "template_id"})
        template = template_svc.get_template_or_404(db, ctx, body.template_id)
        scene, report, _ = template_svc.apply_template(db, ctx, template, event, label=body.label, name=body.name)
    elif source == "duplicate":
        if not body.duplicate_of:
            raise ValidationFailed("events.source_required", params={"field": "duplicate_of"},
                                   details={"field": "duplicate_of"})
        original = get_scene_or_404(db, ctx, body.duplicate_of)
        if original.event_id != event.id:
            raise ValidationFailed("events.duplicate_other_event", details={"duplicate_of": original.id})
        scene, _ = scene_svc.duplicate_scene(db, ctx, original, name=body.name, label=body.label)
    else:
        scene = scene_svc.create_blank_scene(db, ctx, event, name=body.name, label=body.label)
    db.commit()
    out = _scene_out(db, ctx, scene)
    return SceneCreateOut.model_validate({**out.model_dump(), "fit_report": report})


@router.get("/scenes/{scene_id}", response_model=SceneOut)
def get_scene(scene_id: SceneId, ctx: EventReader, db: DB) -> SceneOut:
    """An option with data, placed items, resolved area previews (+ original photos) and version info."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    return _scene_out(db, ctx, scene)


@router.patch("/scenes/{scene_id}", response_model=SceneOut)
def update_scene(
    scene_id: SceneId, body: SceneUpdate, ctx: SceneWriter, db: DB
) -> SceneOut:
    """Update name / theme / brief and deep-merge ``data`` (§4.13). Requires ``base_revision``."""
    scene, event = _scene_and_event(db, ctx, scene_id)
    _lock_revision(db, ctx, scene, body.base_revision)
    fields = body.model_fields_set
    changed = False
    if "name" in fields and body.name is not None and body.name != scene.name:
        scene.name = body.name
        changed = True
    if "theme_id" in fields:
        theme_id = scene_svc.get_theme_or_404(db, ctx, body.theme_id).id if body.theme_id else None
        if theme_id != scene.theme_id:
            scene.theme_id = theme_id
            changed = True
    if "brief_id" in fields:
        brief_id = scene_svc.get_brief_or_404(db, ctx, body.brief_id).id if body.brief_id else None
        if brief_id != scene.brief_id:
            scene.brief_id = brief_id
            changed = True
    if body.data is not None:
        patch = body.data.model_dump(exclude_unset=True, mode="json")
        merged = scene_svc.merge_scene_data(db, ctx, scene, event, patch)
        if merged != (scene.data or {}):
            scene.data = merged
            changed = True
    if changed:
        versioning.bump_revision(scene)
    db.commit()
    return _scene_out(db, ctx, scene)


@router.delete("/scenes/{scene_id}", response_model=OkOut)
def delete_scene(scene_id: SceneId, ctx: SceneWriter, db: DB) -> OkOut:
    """Soft-delete an option (409 ``events.scene_approved`` for the approved option)."""
    scene, event = _scene_and_event(db, ctx, scene_id)
    if scene.status == SceneStatus.approved or event.approved_scene_id == scene.id:
        raise Conflict("events.scene_approved")
    scene.deleted_at = utcnow()
    db.commit()
    return OkOut()


@router.post("/scenes/{scene_id}/duplicate", response_model=SceneOut, status_code=status.HTTP_201_CREATED)
def duplicate_scene(
    scene_id: SceneId,
    ctx: SceneWriter,
    db: DB,
    body: Annotated[SceneDuplicateIn | None, Body()] = None,
) -> SceneOut:
    """Copy an option (data, brief, placed items) into a new draft option of the same event."""
    original, _event = _scene_and_event(db, ctx, scene_id)
    body = body or SceneDuplicateIn()
    scene, _ = scene_svc.duplicate_scene(db, ctx, original, name=body.name, label=body.label)
    db.commit()
    return _scene_out(db, ctx, scene)


@router.post("/scenes/{scene_id}/status", response_model=SceneStatusOut)
def change_scene_status(
    scene_id: SceneId, body: SceneStatusIn, ctx: SceneWriter, db: DB
) -> SceneStatusOut:
    """Move an option through draft ↔ internal_review → client_visible → client_selected → approved (or
    archived). Sharing with the client and approving need ``scene.approve`` and create auto versions."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    if body.base_revision is not None:
        _lock_revision(db, ctx, scene, body.base_revision)
    result = lifecycle.change_scene_status(db, ctx, scene, body.status.value)
    db.commit()
    return _status_out(db, ctx, scene, result)


@router.post("/events/{event_id}/approve", response_model=SceneStatusOut)
def approve_event_scene(
    event_id: EventId, body: ApproveIn, ctx: SceneApprover, db: DB
) -> SceneStatusOut:
    """Approve one option of the event (same effects as ``status → approved``)."""
    event = get_event_or_404(db, ctx, event_id)
    scene = get_scene_or_404(db, ctx, body.scene_id)
    if scene.event_id != event.id:
        raise NotFound("scene.not_found")
    result = lifecycle.change_scene_status(db, ctx, scene, SceneStatus.approved.value)
    db.commit()
    return _status_out(db, ctx, scene, result)


# =============================================================================================
# versions
# =============================================================================================
@router.get("/scenes/{scene_id}/versions", response_model=Page[VersionOut])
def list_scene_versions(
    scene_id: SceneId, ctx: EventReader, db: DB, page: Pager
) -> dict[str, Any]:
    """Version history of an option, newest first."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    base = select(SceneVersion).where(SceneVersion.scene_id == scene.id)
    total = queries.count_rows(db, base)
    rows = db.scalars(base.order_by(SceneVersion.number.desc()).limit(page.limit).offset(page.offset)).all()
    return page.page(ser.version_outs(db, rows), total)


@router.post("/scenes/{scene_id}/versions", response_model=VersionOut, status_code=status.HTTP_201_CREATED)
def create_scene_version(
    scene_id: SceneId,
    ctx: SceneWriter,
    db: DB,
    body: Annotated[VersionCreate | None, Body()] = None,
) -> VersionOut:
    """Save the current state of an option as a manual version."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    version = versioning.create_version(
        db, scene, message=(body.message if body else None), source="manual", user_id=ctx.user.id
    )
    db.commit()
    out = ser.version_out(db, version)
    assert out is not None
    return out


@router.get("/scenes/{scene_id}/versions/{number}", response_model=VersionDetailOut)
def get_scene_version(
    scene_id: SceneId,
    number: Annotated[int, Path(ge=1, le=1_000_000)],
    ctx: EventReader,
    db: DB,
) -> VersionDetailOut:
    """One version with its snapshot (§4.14)."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    version = db.scalar(select(SceneVersion).where(SceneVersion.scene_id == scene.id, SceneVersion.number == number))
    if version is None:
        raise NotFound("scene.version_not_found")
    out = ser.version_out(db, version)
    assert out is not None
    return VersionDetailOut(**out.model_dump(), snapshot=dict(version.snapshot or {}))


@router.post("/scenes/{scene_id}/versions/{number}/restore", response_model=VersionRestoreOut)
def restore_scene_version(
    scene_id: SceneId,
    number: Annotated[int, Path(ge=1, le=1_000_000)],
    ctx: SceneWriter,
    db: DB,
    body: Annotated[VersionRestoreIn | None, Body()] = None,
) -> VersionRestoreOut:
    """Restore a version non-destructively (the current state is auto-saved first; a new version is created)."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    if body is not None and body.base_revision is not None:
        _lock_revision(db, ctx, scene, body.base_revision)
    version = versioning.restore_version(db, scene, number, user_id=ctx.user.id, locale=ctx.locale)
    db.commit()
    out = ser.version_out(db, version)
    assert out is not None
    skipped = ((version.snapshot or {}).get("meta") or {}).get("skipped_items") or []
    return VersionRestoreOut(version=out, scene=_scene_out(db, ctx, scene), skipped_items=[str(s) for s in skipped])


# =============================================================================================
# placed items
# =============================================================================================
@router.get("/scenes/{scene_id}/items", response_model=PlacedItemListOut)
def list_scene_items(scene_id: SceneId, ctx: EventReader, db: DB) -> PlacedItemListOut:
    """Placed items of an option (draw order: ``sort_order``) with the current revision."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    items = ser.placed_items(db, scene)
    return PlacedItemListOut(items=items, total=len(items), revision=int(scene.revision or 0))


@router.post("/scenes/{scene_id}/items", response_model=ItemOpOut, status_code=status.HTTP_201_CREATED)
def add_scene_item(
    scene_id: SceneId, body: PlacedItemCreate, ctx: SceneWriter, db: DB
) -> ItemOpOut:
    """Place a catalog item (venue3d pose or photo placement). Requires ``base_revision``."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    _lock_revision(db, ctx, scene, body.base_revision)
    item = body.model_dump(exclude_unset=True, exclude={"base_revision"})
    result = apply_item_op(db, scene, {"op": "item.add", "item": item}, user_id=ctx.user.id)
    db.commit()
    return _item_op_out(result)


@router.post("/scenes/{scene_id}/items/batch", response_model=ItemBatchOut)
def batch_scene_items(
    scene_id: SceneId, body: ItemBatchIn, ctx: SceneWriter, db: DB
) -> ItemBatchOut:
    """Apply up to 200 item operations atomically (all or nothing; the failing op index is in
    ``error.details.op_index``). Every applied op bumps the revision."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    _lock_revision(db, ctx, scene, body.base_revision)
    results = []
    for index, op in enumerate(body.ops):
        payload = {key: value for key, value in (("op", op.op), ("item", op.item), ("item_id", op.item_id),
                                                  ("patch", op.patch)) if value is not None}
        try:
            results.append(apply_item_op(db, scene, payload, user_id=ctx.user.id))
        except AppError as exc:
            db.rollback()
            exc.details = {"op_index": index, "op": op.op, "error": exc.details}
            raise
    db.commit()
    return ItemBatchOut(results=[_item_op_out(r) for r in results], revision=int(scene.revision or 0))


@router.patch("/scenes/{scene_id}/items/{item_id}", response_model=ItemOpOut)
def update_scene_item(
    scene_id: SceneId,
    item_id: ItemId,
    body: PlacedItemPatch,
    ctx: SceneWriter,
    db: DB,
) -> ItemOpOut:
    """Change a placed item (locked items refuse moves unless ``locked=false``). Requires ``base_revision``."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    _lock_revision(db, ctx, scene, body.base_revision)
    patch = body.model_dump(exclude_unset=True, exclude={"base_revision"})
    result = apply_item_op(db, scene, {"op": "item.update", "item_id": item_id, "patch": patch}, user_id=ctx.user.id)
    db.commit()
    return _item_op_out(result)


@router.delete("/scenes/{scene_id}/items/{item_id}", response_model=ItemOpOut)
def delete_scene_item(
    scene_id: SceneId,
    item_id: ItemId,
    base_revision: Annotated[int, Query(ge=0, description="The scene revision the client edited")],
    ctx: SceneWriter,
    db: DB,
) -> ItemOpOut:
    """Remove a placed item. Requires ``?base_revision=``."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    _lock_revision(db, ctx, scene, base_revision)
    result = apply_item_op(db, scene, {"op": "item.remove", "item_id": item_id}, user_id=ctx.user.id)
    db.commit()
    return _item_op_out(result)


# =============================================================================================
# compare
# =============================================================================================
@router.get("/events/{event_id}/compare", response_model=CompareOut)
def compare_scenes(
    event_id: EventId,
    ctx: EventReader,
    db: DB,
    scene_ids: Annotated[str, Query(max_length=400, description="2–4 comma-separated option ids of this event")],
    photo_id: Annotated[str | None, Query(max_length=64, description="Only this area")] = None,
) -> dict[str, Any]:
    """Side-by-side comparison per area: the selected preview, else the latest preview, else the original."""
    event = get_event_or_404(db, ctx, event_id)
    ids = list(dict.fromkeys(i.strip() for i in scene_ids.split(",") if i.strip()))
    if not 2 <= len(ids) <= 4:
        raise ValidationFailed("events.compare_scene_count", params={"min": 2, "max": 4}, details={"count": len(ids)})
    found = {
        s.id: s
        for s in db.scalars(
            select(Scene).where(Scene.id.in_(ids), Scene.event_id == event.id, Scene.deleted_at.is_(None))
        ).all()
    }
    missing = [i for i in ids if i not in found]
    if missing:
        raise ValidationFailed("events.compare_invalid_scene", details={"scene_ids": missing})
    if photo_id is not None and photo_id not in {p.id for p in event_areas(db, ctx.org.id, event)}:
        raise NotFound("photo.not_found")
    chosen = [found[i] for i in ids]
    return build_compare(
        db, ctx.org.id, event, chosen, photo_id=photo_id, locale=ctx.locale,
        theme_names=ser.theme_names(db, ctx, [s.theme_id for s in chosen]),
    )


# =============================================================================================
# templates
# =============================================================================================
@router.get("/templates", response_model=Page[TemplateOut])
def list_templates(
    ctx: EventReader,
    db: DB,
    page: Pager,
    q: Annotated[str | None, Query(max_length=100, description="Name or description")] = None,
    tag: Annotated[str | None, Query(max_length=40)] = None,
) -> dict[str, Any]:
    """Templates of the organization, most recently updated first."""
    stmt = select(Template).where(Template.org_id == ctx.org.id)
    if q and q.strip():
        pattern = queries.like_pattern(q)
        stmt = stmt.where(
            or_(
                func.lower(Template.name).like(pattern, escape="\\"),
                func.lower(func.coalesce(Template.description, "")).like(pattern, escape="\\"),
            )
        )
    rows = list(db.scalars(stmt.order_by(Template.updated_at.desc(), Template.id)).all())
    if tag and tag.strip():
        wanted = tag.strip().lower()
        rows = [r for r in rows if any(isinstance(t, str) and t.lower() == wanted for t in (r.tags or []))]
    window = rows[page.offset : page.offset + page.limit]
    return page.page([ser.template_out(r) for r in window], len(rows))


def _template_detail(template: Template) -> TemplateDetailOut:
    return TemplateDetailOut(**ser.template_out(template).model_dump(), data=dict(template.data or {}))


@router.post("/scenes/{scene_id}/save-as-template", response_model=TemplateDetailOut,
             status_code=status.HTTP_201_CREATED)
def save_scene_as_template(
    scene_id: SceneId, body: TemplateCreateIn, ctx: SceneWriter, db: DB
) -> TemplateDetailOut:
    """Save an option as a reusable template (3D positions as fractions of the venue width/length)."""
    scene, _event = _scene_and_event(db, ctx, scene_id)
    template = template_svc.save_as_template(
        db, ctx, scene, name=body.name, description=body.description, tags=list(body.tags)
    )
    db.commit()
    return _template_detail(template)


@router.get("/templates/{template_id}", response_model=TemplateDetailOut)
def get_template(template_id: TemplateId, ctx: EventReader, db: DB) -> TemplateDetailOut:
    """A template with its data (§4.15)."""
    return _template_detail(template_svc.get_template_or_404(db, ctx, template_id))


@router.patch("/templates/{template_id}", response_model=TemplateDetailOut)
def update_template(
    template_id: TemplateId, body: TemplateUpdate, ctx: SceneWriter, db: DB
) -> TemplateDetailOut:
    """Rename a template or change its description / tags."""
    template = template_svc.get_template_or_404(db, ctx, template_id)
    fields = body.model_fields_set
    if "name" in fields and body.name is not None:
        template.name = body.name
    if "description" in fields:
        template.description = (body.description or "").strip() or None
    if "tags" in fields and body.tags is not None:
        template.tags = list(dict.fromkeys(body.tags))
    db.commit()
    return _template_detail(template)


@router.delete("/templates/{template_id}", response_model=OkOut)
def delete_template(template_id: TemplateId, ctx: SceneWriter, db: DB) -> OkOut:
    """Delete a template (options created from it are kept)."""
    template = template_svc.get_template_or_404(db, ctx, template_id)
    db.delete(template)
    db.commit()
    template_svc.delete_template_files(template)
    return OkOut()


@router.post("/templates/{template_id}/apply", response_model=TemplateApplyOut, status_code=status.HTTP_201_CREATED)
def apply_template(
    template_id: TemplateId, body: TemplateApplyIn, ctx: SceneWriter, db: DB
) -> TemplateApplyOut:
    """Create a new option of an event from a template, re-fitted to the event's venue."""
    template = template_svc.get_template_or_404(db, ctx, template_id)
    event = get_event_or_404(db, ctx, body.event_id)
    scene, report, _version = template_svc.apply_template(db, ctx, template, event, label=body.label, name=body.name)
    db.commit()
    return TemplateApplyOut.model_validate({"scene": _scene_out(db, ctx, scene).model_dump(), "fit_report": report})


__all__ = ["router"]
