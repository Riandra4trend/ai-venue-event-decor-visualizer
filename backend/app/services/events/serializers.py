"""Response builders of package B6 (Pydantic models of :mod:`app.schemas.events`).

Storage keys are never exposed: every image is returned as a signed URL. Client contact data (phone, email) in
event payloads is only included for roles with ``client.read``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import CommentStatus
from app.db.models.core import User
from app.db.models.event import Client, Event, PlacedItem, Scene, SceneVersion, Template
from app.db.models.share import Comment, Vote, Voter
from app.db.models.theme import DesignBrief, Theme
from app.db.models.venue import Venue
from app.schemas.events import (
    AreaPreviewOut,
    BriefSummary,
    ClientOut,
    ClientSummary,
    EventBrief,
    EventCounts,
    EventListItem,
    EventOut,
    EventStateOut,
    PlacedItemOut,
    SceneDataOut,
    SceneOut,
    SceneSummary,
    TemplateOut,
    TemplateSourceVenue,
    ThemeBrief,
    VenueSummary,
    VersionInfo,
    VersionOut,
)
from app.services.access import venue_access_level
from app.services.events.areas import (
    event_areas,
    preview_entries,
    resolve_area_previews,
    scene_thumbnails,
    signed_url,
)
from app.services.events.lifecycle import event_next_statuses, scene_next_statuses
from app.services.events.placements import serialize_item
from app.services.events.scenes import active_scenes, normalized_scene_data, theme_name

# ---------------------------------------------------------------------------------------------
# small pieces
# ---------------------------------------------------------------------------------------------
def venue_summary(db: Session, ctx: OrgContext, venue: Venue | None, venue_id: str | None = None) -> VenueSummary:
    if venue is None:
        return VenueSummary(id=venue_id or "", name="", deleted=True)
    return VenueSummary(
        id=venue.id,
        name=venue.name,
        city=venue.city,
        venue_type=venue.venue_type,
        dimensions=dict(venue.dimensions or {}) if isinstance(venue.dimensions, dict) else {},
        frame_source=venue.frame_source,
        access_level=venue_access_level(db, ctx.org.id, venue),
        deleted=venue.deleted_at is not None,
    )


def client_summary(client: Client | None, *, with_contact: bool, client_id: str | None = None) -> ClientSummary:
    if client is None:
        return ClientSummary(id=client_id or "", name="", deleted=True)
    return ClientSummary(
        id=client.id,
        name=client.name,
        partner_name=client.partner_name,
        erased=client.erased_at is not None,
        deleted=client.deleted_at is not None,
        phone=client.phone if with_contact else None,
        email=client.email if with_contact else None,
    )


def client_out(client: Client, event_count: int = 0) -> ClientOut:
    return ClientOut(
        id=client.id,
        name=client.name,
        partner_name=client.partner_name,
        phone=client.phone,
        email=client.email,
        notes=client.notes,
        locale=client.locale,
        consent_pdp_at=client.consent_pdp_at,
        erased_at=client.erased_at,
        erased=client.erased_at is not None,
        event_count=int(event_count),
        created_at=client.created_at,
        updated_at=client.updated_at,
    )


def client_event_counts(db: Session, client_ids: Iterable[str]) -> dict[str, int]:
    ids = list(set(client_ids))
    if not ids:
        return {}
    rows = db.execute(
        select(Event.client_id, func.count(Event.id))
        .where(Event.client_id.in_(ids), Event.deleted_at.is_(None))
        .group_by(Event.client_id)
    ).all()
    return {cid: int(n) for cid, n in rows}


def event_brief(event: Event) -> EventBrief:
    return EventBrief(
        id=event.id,
        name=event.name,
        event_type=event.event_type,
        event_date=event.event_date,
        start_time=event.start_time,
        status=event.status,
        guest_count=event.guest_count,
        venue_id=event.venue_id,
        client_id=event.client_id,
    )


def table_count(event: Event) -> int:
    """``table_count_override ?? layout.table_count ?? ceil(guest_count / seats_per_table)`` (§5.4)."""
    if event.table_count_override:
        return int(event.table_count_override)
    layout = event.layout if isinstance(event.layout, dict) else {}
    count = layout.get("table_count")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        return count
    seats = max(1, int(event.seats_per_table or 10))
    return int(math.ceil(max(0, int(event.guest_count or 0)) / seats))


def brief_summary(brief: DesignBrief | None) -> BriefSummary | None:
    if brief is None:
        return None
    structured = brief.structured if isinstance(brief.structured, dict) else {}
    palette: list[str] = []
    for entry in structured.get("palette") or []:
        value = entry.get("hex") if isinstance(entry, dict) else entry
        if isinstance(value, str):
            palette.append(value)
    title = structured.get("title")
    return BriefSummary(
        id=brief.id,
        title=title if isinstance(title, str) else None,
        source=brief.source,
        locale=brief.locale,
        theme_key=structured.get("theme_key") if isinstance(structured.get("theme_key"), str) else None,
        palette=palette,
        updated_at=brief.updated_at,
    )


def theme_brief(theme: Theme | None, locale: str) -> ThemeBrief | None:
    if theme is None:
        return None
    return ThemeBrief(id=theme.id, key=theme.key, name=theme_name(theme, locale) or theme.key)


def theme_names(db: Session, ctx: OrgContext, theme_ids: Iterable[str | None]) -> dict[str, str | None]:
    ids = {i for i in theme_ids if i}
    if not ids:
        return {}
    out: dict[str, str | None] = {}
    for theme in db.scalars(select(Theme).where(Theme.id.in_(ids))).all():
        if theme.org_id is None or theme.org_id == ctx.org.id:
            out[theme.id] = theme_name(theme, ctx.locale)
    return out


# ---------------------------------------------------------------------------------------------
# versions
# ---------------------------------------------------------------------------------------------
def _creator_names(db: Session, versions: Sequence[SceneVersion]) -> tuple[dict[str, str], dict[str, str]]:
    user_ids = {v.created_by_user_id for v in versions if v.created_by_user_id}
    voter_ids = {v.created_by_voter_id for v in versions if v.created_by_voter_id}
    users = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
    voters = {v.id: v.name for v in db.scalars(select(Voter).where(Voter.id.in_(voter_ids))).all()} if voter_ids else {}
    return users, voters


def version_outs(db: Session, versions: Sequence[SceneVersion]) -> list[VersionOut]:
    users, voters = _creator_names(db, versions)
    out = []
    for version in versions:
        name = None
        if version.created_by_user_id:
            name = users.get(version.created_by_user_id)
        elif version.created_by_voter_id:
            name = voters.get(version.created_by_voter_id)
        snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
        items = snapshot.get("items")
        out.append(
            VersionOut(
                id=version.id,
                number=version.number,
                message=version.message,
                source=version.source,
                comment_id=version.comment_id,
                created_by_user_id=version.created_by_user_id,
                created_by_voter_id=version.created_by_voter_id,
                created_by_name=name,
                items_count=len(items) if isinstance(items, list) else 0,
                created_at=version.created_at,
            )
        )
    return out


def version_out(db: Session, version: SceneVersion | None) -> VersionOut | None:
    if version is None:
        return None
    return version_outs(db, [version])[0]


def version_info(db: Session, scene: Scene) -> VersionInfo:
    count = int(db.scalar(select(func.count(SceneVersion.id)).where(SceneVersion.scene_id == scene.id)) or 0)
    latest = db.scalar(
        select(SceneVersion).where(SceneVersion.scene_id == scene.id).order_by(SceneVersion.number.desc()).limit(1)
    )
    return VersionInfo(
        current_number=int(scene.current_version_number or 0), count=count, latest=version_out(db, latest)
    )


# ---------------------------------------------------------------------------------------------
# scenes
# ---------------------------------------------------------------------------------------------
def placed_items(db: Session, scene: Scene) -> list[PlacedItemOut]:
    items = db.scalars(
        select(PlacedItem)
        .where(PlacedItem.scene_id == scene.id)
        .order_by(PlacedItem.sort_order, PlacedItem.created_at, PlacedItem.id)
    ).all()
    return [PlacedItemOut.model_validate(serialize_item(item)) for item in items]


def scene_data_out(scene: Scene) -> SceneDataOut:
    data = normalized_scene_data(scene.data)
    elements: dict[str, list[dict[str, Any]]] = {}
    for zone, entries in (data.get("elements") or {}).items():
        if isinstance(entries, list):
            elements[str(zone)] = [
                {
                    "element": str(e.get("element", "")),
                    "params": e.get("params") if isinstance(e.get("params"), dict) else {},
                    "catalog_item_ids": [str(i) for i in (e.get("catalog_item_ids") or []) if isinstance(i, str)],
                    "notes": e.get("notes") if isinstance(e.get("notes"), str) else "",
                }
                for e in entries
                if isinstance(e, dict)
            ]
    recolors: dict[str, list[dict[str, Any]]] = {}
    for photo_id, entries in (data.get("recolors") or {}).items():
        if isinstance(entries, list):
            recolors[str(photo_id)] = [
                {"zone_id": str(e.get("zone_id")), "hex": str(e.get("hex")), "strength": _strength(e.get("strength"))}
                for e in entries
                if isinstance(e, dict) and e.get("zone_id") and e.get("hex")
            ]
    previews = preview_entries(data.get("area_previews"))
    measurements = data.get("measurements") if isinstance(data.get("measurements"), dict) else {}
    return SceneDataOut.model_validate(
        {
            "palette": [p for p in data.get("palette") or [] if isinstance(p, str)],
            "elements": elements,
            "lighting_preset": (
                data.get("lighting_preset") if isinstance(data.get("lighting_preset"), str) else "evening"
            ),
            "recolors": recolors,
            "area_previews": previews,
            "measurements": {
                "aisle_length_m": _num_or_none(measurements.get("aisle_length_m")),
                "ceiling_area_m2": _num_or_none(measurements.get("ceiling_area_m2")),
                "density": measurements.get("density") if isinstance(measurements.get("density"), str) else "medium",
            },
            "notes": data.get("notes") if isinstance(data.get("notes"), str) else "",
        }
    )


def _strength(value: Any) -> float:
    number = _num_or_none(value)
    return 1.0 if number is None else min(1.0, max(0.0, number))


def _num_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(float(value)) else None


def scene_out(db: Session, ctx: OrgContext, scene: Scene, *, event: Event | None = None) -> SceneOut:
    """Full option payload: data, items, resolved area previews, theme/brief summaries, version info."""
    event = event or db.get(Event, scene.event_id)
    assert event is not None
    theme = db.get(Theme, scene.theme_id) if scene.theme_id else None
    if theme is not None and theme.org_id is not None and theme.org_id != ctx.org.id:
        theme = None
    brief = db.get(DesignBrief, scene.brief_id) if scene.brief_id else None
    if brief is not None and brief.org_id != ctx.org.id:
        brief = None
    previews = resolve_area_previews(db, ctx.org.id, scene, event)
    return SceneOut(
        id=scene.id,
        event_id=scene.event_id,
        label=scene.label,
        name=scene.name,
        status=scene.status,
        revision=int(scene.revision or 0),
        is_approved=event.approved_scene_id == scene.id,
        theme_id=scene.theme_id,
        theme=theme_brief(theme, ctx.locale),
        brief_id=scene.brief_id,
        brief=brief_summary(brief),
        data=scene_data_out(scene),
        items=placed_items(db, scene),
        area_previews=[AreaPreviewOut.model_validate(p) for p in previews],
        version=version_info(db, scene),
        next_statuses=scene_next_statuses(scene.status),
        created_by=scene.created_by,
        created_at=scene.created_at,
        updated_at=scene.updated_at,
    )


def scene_out_dict(db: Session, ctx: OrgContext, scene: Scene) -> dict[str, Any]:
    """``{"scene": SceneOut as JSON}`` for 409 ``scene.revision_conflict`` details."""
    return {"scene": scene_out(db, ctx, scene).model_dump(mode="json")}


def scene_summaries(db: Session, ctx: OrgContext, event: Event, scenes: Sequence[Scene]) -> list[SceneSummary]:
    if not scenes:
        return []
    ids = [s.id for s in scenes]
    areas = event_areas(db, ctx.org.id, event)
    thumbs = scene_thumbnails(db, ctx.org.id, event, scenes, areas)
    names = theme_names(db, ctx, [s.theme_id for s in scenes])
    item_counts = dict(
        db.execute(
            select(PlacedItem.scene_id, func.count(PlacedItem.id))
            .where(PlacedItem.scene_id.in_(ids))
            .group_by(PlacedItem.scene_id)
        ).all()
    )
    votes: dict[str, list[int]] = {}
    for scene_id, preferred, count in db.execute(
        select(Vote.scene_id, Vote.preferred, func.count(Vote.id))
        .where(Vote.scene_id.in_(ids))
        .group_by(Vote.scene_id, Vote.preferred)
    ).all():
        bucket = votes.setdefault(scene_id, [0, 0])
        bucket[0] += int(count)
        if preferred:
            bucket[1] += int(count)
    comments = dict(
        db.execute(
            select(Comment.scene_id, func.count(Comment.id))
            .where(Comment.scene_id.in_(ids), Comment.status == CommentStatus.open.value, Comment.parent_id.is_(None))
            .group_by(Comment.scene_id)
        ).all()
    )
    return [
        SceneSummary(
            id=s.id,
            label=s.label,
            name=s.name,
            status=s.status,
            revision=int(s.revision or 0),
            theme_id=s.theme_id,
            theme_name=names.get(s.theme_id or ""),
            thumbnail_url=thumbs.get(s.id),
            item_count=int(item_counts.get(s.id, 0)),
            vote_count=votes.get(s.id, [0, 0])[0],
            preferred_count=votes.get(s.id, [0, 0])[1],
            open_comment_count=int(comments.get(s.id, 0)),
            is_approved=event.approved_scene_id == s.id,
            current_version_number=int(s.current_version_number or 0),
            updated_at=s.updated_at,
        )
        for s in scenes
    ]


# ---------------------------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------------------------
def event_state(event: Event) -> EventStateOut:
    return EventStateOut(id=event.id, status=event.status, approved_scene_id=event.approved_scene_id)


def event_counts(db: Session, event: Event, scene_count: int) -> EventCounts:
    open_comments = db.scalar(
        select(func.count(Comment.id)).where(
            Comment.event_id == event.id, Comment.status == CommentStatus.open.value, Comment.parent_id.is_(None)
        )
    )
    votes = db.scalar(select(func.count(Vote.id)).where(Vote.event_id == event.id))
    voters = db.scalar(select(func.count(Voter.id)).where(Voter.event_id == event.id))
    return EventCounts(scenes=scene_count, open_comments=int(open_comments or 0), votes=int(votes or 0),
                       voters=int(voters or 0))


def event_out(db: Session, ctx: OrgContext, event: Event) -> EventOut:
    client = db.get(Client, event.client_id)
    venue = db.get(Venue, event.venue_id)
    scenes = active_scenes(db, event.id)
    return EventOut(
        id=event.id,
        name=event.name,
        event_type=event.event_type,
        event_date=event.event_date,
        start_time=event.start_time,
        guest_count=event.guest_count,
        seats_per_table=event.seats_per_table,
        table_count_override=event.table_count_override,
        table_count=table_count(event),
        layout=event.layout if isinstance(event.layout, dict) else None,
        status=event.status,
        next_statuses=event_next_statuses(event.status),
        approved_scene_id=event.approved_scene_id,
        locale=event.locale,
        notes=event.notes,
        created_by=event.created_by,
        created_at=event.created_at,
        updated_at=event.updated_at,
        client=client_summary(client, with_contact=ctx.can("client.read"), client_id=event.client_id),
        venue=venue_summary(db, ctx, venue, event.venue_id),
        scenes=scene_summaries(db, ctx, event, scenes),
        counts=event_counts(db, event, len(scenes)),
    )


def event_list_items(db: Session, ctx: OrgContext, events: Sequence[Event]) -> list[EventListItem]:
    if not events:
        return []
    client_ids = {e.client_id for e in events}
    venue_ids = {e.venue_id for e in events}
    clients = {c.id: c for c in db.scalars(select(Client).where(Client.id.in_(client_ids))).all()}
    venues = {v.id: v for v in db.scalars(select(Venue).where(Venue.id.in_(venue_ids))).all()}
    scene_counts = dict(
        db.execute(
            select(Scene.event_id, func.count(Scene.id))
            .where(Scene.event_id.in_([e.id for e in events]), Scene.deleted_at.is_(None))
            .group_by(Scene.event_id)
        ).all()
    )
    with_contact = ctx.can("client.read")
    return [
        EventListItem(
            id=e.id,
            name=e.name,
            event_type=e.event_type,
            event_date=e.event_date,
            start_time=e.start_time,
            status=e.status,
            guest_count=e.guest_count,
            approved_scene_id=e.approved_scene_id,
            client=client_summary(clients.get(e.client_id), with_contact=with_contact, client_id=e.client_id),
            venue=venue_summary(db, ctx, venues.get(e.venue_id), e.venue_id),
            scene_count=int(scene_counts.get(e.id, 0)),
            created_at=e.created_at,
            updated_at=e.updated_at,
        )
        for e in events
    ]


# ---------------------------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------------------------
def template_out(template: Template) -> TemplateOut:
    data = template.data if isinstance(template.data, dict) else {}
    items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
    source = data.get("source_venue") if isinstance(data.get("source_venue"), dict) else None
    return TemplateOut(
        id=template.id,
        name=template.name,
        description=template.description,
        tags=[str(tag) for tag in (template.tags or []) if isinstance(tag, str)],
        thumbnail_url=signed_url(template.thumbnail_key),
        source_scene_id=template.source_scene_id,
        source_venue_id=template.source_venue_id,
        source_venue=TemplateSourceVenue(
            id=source.get("id"), name=source.get("name"),
            dimensions=source.get("dimensions") if isinstance(source.get("dimensions"), dict) else {},
        ) if source else None,
        item_count=len(items),
        venue3d_item_count=sum(1 for i in items if i.get("space") != "photo"),
        photo_item_count=sum(1 for i in items if i.get("space") == "photo"),
        palette=[p for p in (data.get("palette") or []) if isinstance(p, str)],
        lighting_preset=data.get("lighting_preset") if isinstance(data.get("lighting_preset"), str) else None,
        created_by=template.created_by,
        created_at=template.created_at,
        updated_at=template.updated_at,
    )


__all__ = [
    "brief_summary",
    "client_event_counts",
    "client_out",
    "client_summary",
    "event_brief",
    "event_counts",
    "event_list_items",
    "event_out",
    "event_state",
    "placed_items",
    "scene_data_out",
    "scene_out",
    "scene_out_dict",
    "scene_summaries",
    "table_count",
    "template_out",
    "theme_brief",
    "theme_names",
    "venue_summary",
    "version_info",
    "version_out",
    "version_outs",
]
