"""Event tables: clients, events, scenes (options), versions, placed items, templates, captures (§2.3)."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import EventStatus, EventType, SceneStatus
from app.db.base import Base, CreatedAtMixin, IdMixin, JSONType, TimestampMixin, UTCDateTime

if TYPE_CHECKING:
    from app.db.models.catalog import CatalogItem
    from app.db.models.venue import Venue


def default_scene_data() -> dict[str, Any]:
    """Empty ``Scene.data`` (SceneData, ARCHITECTURE §4.13)."""
    return {
        "palette": [],
        "elements": {},
        "lighting_preset": "evening",
        "recolors": {},
        "area_previews": {},
        "measurements": {"aisle_length_m": None, "ceiling_area_m2": None, "density": "medium"},
        "notes": "",
    }


class Client(IdMixin, TimestampMixin, Base):
    """End client (couple, company). Personal data under UU PDP: ``erased_at`` marks anonymisation."""

    __tablename__ = "clients"
    __table_args__ = (Index("ix_clients_org_deleted", "org_id", "deleted_at"),)

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    partner_name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(50))
    email: Mapped[str | None] = mapped_column(String(320))
    notes: Mapped[str | None] = mapped_column(Text)
    locale: Mapped[str] = mapped_column(String(5), nullable=False, default="id")
    consent_pdp_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    erased_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    events: Mapped[list[Event]] = relationship(back_populates="client", passive_deletes=True)


class Event(IdMixin, TimestampMixin, Base):
    """An event links a client, a venue and a date (DV-FR-91)."""

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_org_date", "org_id", "event_date"),
        Index("ix_events_org_deleted_status", "org_id", "deleted_at", "status"),
        Index("ix_events_venue_id", "venue_id"),
        Index("ix_events_client_id", "client_id"),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    # No ON DELETE action: a shared venue must never cascade-delete other organizations' events.
    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, default=EventType.wedding.value)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[str | None] = mapped_column(String(8))  # "HH:MM"
    guest_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    seats_per_table: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    table_count_override: Mapped[int | None] = mapped_column(Integer)
    #: §4.12 PRD 2 layout import (optional)
    layout: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=EventStatus.lead.value)
    approved_scene_id: Mapped[str | None] = mapped_column(String(32))  # plain column, no FK
    locale: Mapped[str] = mapped_column(String(5), nullable=False, default="id")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(32))
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    client: Mapped[Client] = relationship(back_populates="events")
    venue: Mapped[Venue] = relationship()
    scenes: Mapped[list[Scene]] = relationship(
        back_populates="event",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Scene.label",
    )


class Scene(IdMixin, TimestampMixin, Base):
    """A design option (A..F) of an event. ``revision`` provides optimistic concurrency."""

    __tablename__ = "scenes"
    __table_args__ = (Index("ix_scenes_event_deleted", "event_id", "deleted_at"),)

    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    label: Mapped[str] = mapped_column(String(2), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    theme_id: Mapped[str | None] = mapped_column(String(32))
    brief_id: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=SceneStatus.draft.value)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: §4.13 SceneData
    data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=default_scene_data)
    current_version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(32))
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    event: Mapped[Event] = relationship(back_populates="scenes")
    versions: Mapped[list[SceneVersion]] = relationship(
        back_populates="scene",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SceneVersion.number",
    )
    items: Mapped[list[PlacedItem]] = relationship(
        back_populates="scene",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="[PlacedItem.sort_order, PlacedItem.created_at]",
    )


class SceneVersion(IdMixin, CreatedAtMixin, Base):
    """Immutable snapshot of a scene (§4.14). No ``updated_at``."""

    __tablename__ = "scene_versions"
    __table_args__ = (UniqueConstraint("scene_id", "number"),)

    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    message: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    comment_id: Mapped[str | None] = mapped_column(String(32))
    created_by_user_id: Mapped[str | None] = mapped_column(String(32))
    created_by_voter_id: Mapped[str | None] = mapped_column(String(32))

    scene: Mapped[Scene] = relationship(back_populates="versions")


class PlacedItem(IdMixin, TimestampMixin, Base):
    """A catalog item placed in a scene.

    ``space="venue3d"``: ``position=[x,y,z]`` m (base center), ``rotation=[x,y,z,w]``, ``scale=[sx,sy,sz]``.
    ``space="photo"`` (§5.3): ``position=[u,v]`` normalized base contact point, ``rotation=[deg]``,
    ``scale=[s,s,s]``.
    """

    __tablename__ = "placed_items"
    __table_args__ = (
        Index("ix_placed_items_scene_id", "scene_id"),
        Index("ix_placed_items_catalog_item_id", "catalog_item_id"),
    )

    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False)
    catalog_item_id: Mapped[str] = mapped_column(ForeignKey("catalog_items.id"), nullable=False)
    variant_id: Mapped[str | None] = mapped_column(String(32))
    space: Mapped[str] = mapped_column(String(16), nullable=False, default="venue3d")  # venue3d|photo
    photo_id: Mapped[str | None] = mapped_column(String(32))
    zone_id: Mapped[str | None] = mapped_column(String(32))
    position: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=lambda: [0.0, 0.0, 0.0])
    rotation: Mapped[list[Any]] = mapped_column(
        JSONType, nullable=False, default=lambda: [0.0, 0.0, 0.0, 1.0]
    )
    scale: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=lambda: [1.0, 1.0, 1.0])
    anchor: Mapped[str | None] = mapped_column(String(64))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_by: Mapped[str | None] = mapped_column(String(32))

    scene: Mapped[Scene] = relationship(back_populates="items")
    catalog_item: Mapped[CatalogItem] = relationship()


class Template(IdMixin, TimestampMixin, Base):
    """Reusable scene template (§4.15), re-fitted to another venue when applied (DV-FR-93)."""

    __tablename__ = "templates"
    __table_args__ = (Index("ix_templates_org_id", "org_id"),)

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    source_scene_id: Mapped[str | None] = mapped_column(String(32))
    source_venue_id: Mapped[str | None] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    thumbnail_key: Mapped[str | None] = mapped_column(String(512))
    tags: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    created_by: Mapped[str | None] = mapped_column(String(32))


class SceneCapture(IdMixin, TimestampMixin, Base):
    """AR / 3D screenshot of a scene ("AR preview" watermark)."""

    __tablename__ = "scene_captures"
    __table_args__ = (Index("ix_scene_captures_scene_id", "scene_id"),)

    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # ar_screenshot|3d_screenshot
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(32))


__all__ = [
    "Client",
    "Event",
    "PlacedItem",
    "Scene",
    "SceneCapture",
    "SceneVersion",
    "Template",
    "default_scene_data",
]
