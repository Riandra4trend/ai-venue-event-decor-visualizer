"""Preview tables: generations, generated images, ratings, detail crops (§2.3).

``GeneratedImage.clean_key`` (unlabelled image) is internal only and must never be returned by any API;
``image_key`` always holds the labelled ("AI preview") image.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import JobStatus
from app.db.base import Base, IdMixin, JSONType, TimestampMixin, UTCDateTime


class Generation(IdMixin, TimestampMixin, Base):
    """One preview request (1–4 variations) for a venue photo."""

    __tablename__ = "generations"
    __table_args__ = (
        Index("ix_generations_org_id", "org_id"),
        Index("ix_generations_photo_scene", "photo_id", "scene_id"),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    photo_id: Mapped[str] = mapped_column(ForeignKey("venue_photos.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str | None] = mapped_column(String(32))
    brief_id: Mapped[str | None] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    request: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=JobStatus.queued.value)
    job_id: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    timing: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(32))

    images: Mapped[list[GeneratedImage]] = relationship(
        back_populates="generation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="GeneratedImage.variation_index",
    )


class GeneratedImage(IdMixin, TimestampMixin, Base):
    """A labelled generated / recolored / region-edited image."""

    __tablename__ = "generated_images"
    __table_args__ = (
        Index("ix_generated_images_org_id", "org_id"),
        Index("ix_generated_images_photo_scene", "photo_id", "scene_id"),
        Index("ix_generated_images_generation_id", "generation_id"),
    )

    generation_id: Mapped[str | None] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"))
    org_id: Mapped[str] = mapped_column(String(32), nullable=False)
    photo_id: Mapped[str] = mapped_column(ForeignKey("venue_photos.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str | None] = mapped_column(String(32))
    variation_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    seed: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="preview")  # preview|recolor|region_edit
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)  # LABELED, public
    clean_key: Mapped[str | None] = mapped_column(String(512))  # unlabeled; internal only
    thumb_key: Mapped[str | None] = mapped_column(String(512))
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: §5.7 ``{ssim, edge_f1, passed, attempts, pasted_back, protected_fraction}``
    structure: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    fidelity: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    label_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    generation: Mapped[Generation | None] = relationship(back_populates="images")


class PreviewRating(IdMixin, TimestampMixin, Base):
    """Decorator rating of a preview ("this is our venue" / "we can build this")."""

    __tablename__ = "preview_ratings"
    __table_args__ = (UniqueConstraint("image_id", "user_id"),)

    image_id: Mapped[str] = mapped_column(ForeignKey("generated_images.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    venue_fidelity: Mapped[bool | None] = mapped_column(Boolean)
    buildable: Mapped[bool | None] = mapped_column(Boolean)
    comment: Mapped[str | None] = mapped_column(Text)


class DetailCrop(IdMixin, TimestampMixin, Base):
    """2× upscaled detail crop of a generated image (DV-FR-41)."""

    __tablename__ = "detail_crops"
    __table_args__ = (Index("ix_detail_crops_image_id", "image_id"),)

    image_id: Mapped[str] = mapped_column(ForeignKey("generated_images.id", ondelete="CASCADE"), nullable=False)
    #: normalized ``[x, y, w, h]``
    rect: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    scale: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)


__all__ = ["DetailCrop", "GeneratedImage", "Generation", "PreviewRating"]
