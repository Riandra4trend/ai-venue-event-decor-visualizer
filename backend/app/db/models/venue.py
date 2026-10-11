"""Venue tables: venues, shares, photos, zones, twins, markers, alignment points (§2.3).

Soft delete: ``Venue.deleted_at`` / ``VenuePhoto.deleted_at`` must be filtered in every query
(relationship collections include deleted rows – filter them).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import FrameSource, MarkerKind, MarkerMount, ShotType, VenueType
from app.db.base import Base, IdMixin, JSONType, TimestampMixin, UTCDateTime


def default_venue_notes() -> dict[str, Any]:
    """Defaults of ``Venue.notes`` (load-in rules, ceiling hooks, power points, other)."""
    return {"load_in": "", "ceiling_hooks": "", "power_points": "", "other": ""}


class Venue(IdMixin, TimestampMixin, Base):
    """A physical venue owned by one organization and optionally shared with others (VenueShare)."""

    __tablename__ = "venues"
    __table_args__ = (Index("ix_venues_owner_org_deleted", "owner_org_id", "deleted_at"),)

    owner_org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(120))
    venue_type: Mapped[str] = mapped_column(String(32), nullable=False, default=VenueType.other.value)
    capacity: Mapped[int | None] = mapped_column(Integer)
    #: §4.2 ``{width_m, length_m, ceiling_height_m, floor_area_m2}`` (all optional floats)
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: ``{load_in, ceiling_hooks, power_points, other}``
    notes: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=default_venue_notes)
    #: §4.3 photo ownership & reuse permission (DV-FR-74); ``{}`` until recorded
    photo_rights: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    frame_source: Mapped[str] = mapped_column(String(16), nullable=False, default=FrameSource.none.value)
    frame_meta: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    is_official: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="private")  # private|shared
    created_by: Mapped[str | None] = mapped_column(String(32))
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    shares: Mapped[list[VenueShare]] = relationship(
        back_populates="venue", cascade="all, delete-orphan", passive_deletes=True
    )
    photos: Mapped[list[VenuePhoto]] = relationship(
        back_populates="venue",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="[VenuePhoto.sort_order, VenuePhoto.created_at]",
    )
    twins: Mapped[list[Twin]] = relationship(
        back_populates="venue", cascade="all, delete-orphan", passive_deletes=True
    )
    markers: Mapped[list[VenueMarker]] = relationship(
        back_populates="venue",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="VenueMarker.code",
    )
    alignment_points: Mapped[list[AlignmentPoint]] = relationship(
        back_populates="venue", cascade="all, delete-orphan", passive_deletes=True
    )


class VenueShare(IdMixin, TimestampMixin, Base):
    """Grants another organization (``org_id``) view/use/edit access to a venue. Active = ``revoked_at IS NULL``."""

    __tablename__ = "venue_shares"
    __table_args__ = (Index("ix_venue_shares_org_venue", "org_id", "venue_id"),)

    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    permission: Mapped[str] = mapped_column(String(16), nullable=False)
    granted_by: Mapped[str | None] = mapped_column(String(32))
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    venue: Mapped[Venue] = relationship(back_populates="shares")


class VenuePhoto(IdMixin, TimestampMixin, Base):
    """A (privacy-masked) venue photo. ``org_id`` = uploader organization."""

    __tablename__ = "venue_photos"
    __table_args__ = (
        Index("ix_venue_photos_venue_deleted", "venue_id", "deleted_at"),
        Index("ix_venue_photos_org_id", "org_id"),
    )

    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    uploaded_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    shot_type: Mapped[str] = mapped_column(String(32), nullable=False, default=ShotType.general.value)
    area_label: Mapped[str | None] = mapped_column(String(120))
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)
    thumb_key: Mapped[str | None] = mapped_column(String(512))
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    exif: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: §4.4 ``{faces, persons, masked, method, version, checked_at}``
    privacy: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: §4.5 ``{f35_mm, horizon_v, camera_height_m, roll_deg, calibrated, source, calibration?}``
    camera: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    depth_key: Mapped[str | None] = mapped_column(String(512))
    analysis_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    analysis_error: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    venue: Mapped[Venue] = relationship(back_populates="photos")
    zones: Mapped[list[Zone]] = relationship(
        back_populates="photo", cascade="all, delete-orphan", passive_deletes=True, order_by="Zone.created_at"
    )


class Zone(IdMixin, TimestampMixin, Base):
    """A labelled region (mask) of a venue photo."""

    __tablename__ = "zones"
    __table_args__ = (Index("ix_zones_photo_id", "photo_id"),)

    photo_id: Mapped[str] = mapped_column(ForeignKey("venue_photos.id", ondelete="CASCADE"), nullable=False)
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(120))
    mask_key: Mapped[str] = mapped_column(String(512), nullable=False)
    #: normalized ``[x, y, w, h]``
    bbox: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=lambda: [0.0, 0.0, 0.0, 0.0])
    area_px: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    #: §4.6 ``{width_m?, depth_m?, height_m?, area_m2?, length_m?, confidence, method}``
    size: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")  # auto|manual|edited|gemini
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    dominant_hex: Mapped[str | None] = mapped_column(String(7))
    #: §4.7 list of ``{element, title{en,id}, reason{en,id}, source}``
    suggestions: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    is_protected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    photo: Mapped[VenuePhoto] = relationship(back_populates="zones")


class Twin(IdMixin, TimestampMixin, Base):
    """Imported 3D twin of a venue (PRD 2).

    The JSON column is named ``metadata`` in the database but mapped to the attribute **``meta``**
    (``metadata`` is reserved by SQLAlchemy): ``{units, up_axis, to_venue: 4x4 row-major list[16], bounds}``.
    """

    __tablename__ = "twins"
    __table_args__ = (Index("ix_twins_venue_id", "venue_id"),)

    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    glb_key: Mapped[str | None] = mapped_column(String(512))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, nullable=False, default=dict)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="upload")  # prd2_import|upload
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")  # ready|processing|failed
    created_by: Mapped[str | None] = mapped_column(String(32))

    venue: Mapped[Venue] = relationship(back_populates="twins")


class VenueMarker(IdMixin, TimestampMixin, Base):
    """Printable alignment marker with its pose in the venue frame (§5.1)."""

    __tablename__ = "venue_markers"
    __table_args__ = (UniqueConstraint("venue_id", "code"),)

    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default=MarkerKind.aruco.value)
    dictionary: Mapped[str] = mapped_column(String(32), nullable=False, default="DICT_4X4_50")
    size_m: Mapped[float] = mapped_column(Float, nullable=False, default=0.2)
    position: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=lambda: [0.0, 0.0, 0.0])
    rotation: Mapped[list[Any]] = mapped_column(
        JSONType, nullable=False, default=lambda: [0.0, 0.0, 0.0, 1.0]
    )
    mount: Mapped[str] = mapped_column(String(16), nullable=False, default=MarkerMount.wall.value)
    label: Mapped[str | None] = mapped_column(String(120))
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    image_key: Mapped[str | None] = mapped_column(String(512))
    pdf_key: Mapped[str | None] = mapped_column(String(512))

    venue: Mapped[Venue] = relationship(back_populates="markers")


class AlignmentPoint(IdMixin, TimestampMixin, Base):
    """Known floor point used for two-point alignment (§5.2)."""

    __tablename__ = "alignment_points"
    __table_args__ = (Index("ix_alignment_points_venue_id", "venue_id"),)

    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=lambda: [0.0, 0.0, 0.0])
    description: Mapped[str | None] = mapped_column(Text)

    venue: Mapped[Venue] = relationship(back_populates="alignment_points")


__all__ = [
    "AlignmentPoint",
    "Twin",
    "Venue",
    "VenueMarker",
    "VenuePhoto",
    "VenueShare",
    "Zone",
    "default_venue_notes",
]
