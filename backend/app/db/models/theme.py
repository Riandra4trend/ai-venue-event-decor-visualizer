"""Theme tables: themes (global presets + org themes), design briefs, reference images (§2.3)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, JSONType, TimestampMixin


class Theme(IdMixin, TimestampMixin, Base):
    """Theme preset (``org_id IS NULL`` = global preset) or organization theme.

    ``(org_id, key)`` is unique; global presets additionally have a partial unique index on ``key``
    (NULLs are distinct in SQL unique constraints).
    """

    __tablename__ = "themes"
    __table_args__ = (
        UniqueConstraint("org_id", "key"),
        Index(
            "uq_themes_global_key",
            "key",
            unique=True,
            sqlite_where=text("org_id IS NULL"),
            postgresql_where=text("org_id IS NULL"),
        ),
    )

    org_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    #: ``{en, id}``
    name: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: ``{en, id}``
    description: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: list of ``{hex, role, name}``
    palette: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    #: zone → list[Element]
    elements: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    mood: Mapped[str] = mapped_column(String(16), nullable=False, default="evening")  # day|evening
    materials: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    flowers: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    style_tags: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    adat: Mapped[str | None] = mapped_column(String(32))
    cover_image_key: Mapped[str | None] = mapped_column(String(512))
    reference_image_keys: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")
    is_preset: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class DesignBrief(IdMixin, TimestampMixin, Base):
    """Structured design brief (§4.8) parsed from free text, a preset or edited manually."""

    __tablename__ = "design_briefs"
    __table_args__ = (
        Index("ix_design_briefs_org_id", "org_id"),
        Index("ix_design_briefs_event_id", "event_id"),
        Index("ix_design_briefs_scene_id", "scene_id"),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[str | None] = mapped_column(String(32))
    scene_id: Mapped[str | None] = mapped_column(String(32))
    theme_id: Mapped[str | None] = mapped_column(String(32))
    source_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    locale: Mapped[str] = mapped_column(String(5), nullable=False, default="id")
    structured: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")  # gemini|rules|preset|manual
    model: Mapped[str | None] = mapped_column(String(100))
    created_by: Mapped[str | None] = mapped_column(String(32))


class ReferenceImage(IdMixin, TimestampMixin, Base):
    """Inspiration image (privacy-masked) with extracted palette and cues (DV-FR-27)."""

    __tablename__ = "reference_images"
    __table_args__ = (Index("ix_reference_images_org_id", "org_id"),)

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)
    thumb_key: Mapped[str | None] = mapped_column(String(512))
    palette: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    cues: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    source: Mapped[str | None] = mapped_column(String(32))
    created_by: Mapped[str | None] = mapped_column(String(32))


__all__ = ["DesignBrief", "ReferenceImage", "Theme"]
