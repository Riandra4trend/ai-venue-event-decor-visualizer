"""Client collaboration tables: share links, voters, votes, comments, favorites (§2.3)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import CommentStatus, VoterRole
from app.db.base import Base, IdMixin, JSONType, TimestampMixin, UTCDateTime

if TYPE_CHECKING:
    from app.db.models.event import Event

#: Keys of ``ShareLink.permissions`` (all default to ``True``).
SHARE_PERMISSION_KEYS: tuple[str, ...] = ("vote", "comment", "favorite", "view_proposal", "view_ar")


def default_share_permissions() -> dict[str, Any]:
    """``{vote, comment, favorite, view_proposal, view_ar}`` all ``True``."""
    return {key: True for key in SHARE_PERMISSION_KEYS}


class ShareLink(IdMixin, TimestampMixin, Base):
    """Login-free client link to an event (DV-FR-51). ``token`` is ≥ 32 url-safe chars."""

    __tablename__ = "share_links"
    __table_args__ = (Index("ix_share_links_event_id", "event_id"), Index("ix_share_links_org_id", "org_id"))

    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    token: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    label: Mapped[str | None] = mapped_column(String(200))
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    pin_hash: Mapped[str | None] = mapped_column(String(255))
    permissions: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=default_share_permissions
    )
    #: ``None`` = all client-visible scenes
    scene_ids: Mapped[list[Any] | None] = mapped_column(JSONType)
    default_locale: Mapped[str] = mapped_column(String(5), nullable=False, default="id")
    created_by: Mapped[str | None] = mapped_column(String(32))
    last_accessed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_pin_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pin_locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime())

    event: Mapped[Event] = relationship()
    voters: Mapped[list[Voter]] = relationship(
        back_populates="share_link", cascade="all, delete-orphan", passive_deletes=True
    )

    def allows(self, permission: str) -> bool:
        """Whether the link grants *permission* (missing keys default to ``True``)."""
        perms = self.permissions or {}
        return bool(perms.get(permission, True))


class Voter(IdMixin, TimestampMixin, Base):
    """A named person voting/commenting through a share link (token stored as sha256 hash)."""

    __tablename__ = "voters"
    __table_args__ = (Index("ix_voters_share_link_id", "share_link_id"), Index("ix_voters_event_id", "event_id"))

    share_link_id: Mapped[str] = mapped_column(ForeignKey("share_links.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default=VoterRole.other.value)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    share_link: Mapped[ShareLink] = relationship(back_populates="voters")
    votes: Mapped[list[Vote]] = relationship(back_populates="voter", cascade="all, delete-orphan", passive_deletes=True)


class Vote(IdMixin, TimestampMixin, Base):
    """A voter's preference / rating for one option."""

    __tablename__ = "votes"
    __table_args__ = (
        UniqueConstraint("voter_id", "scene_id"),
        CheckConstraint("rating IS NULL OR (rating >= 1 AND rating <= 5)", name="rating_range"),
        Index("ix_votes_event_id", "event_id"),
        Index("ix_votes_scene_id", "scene_id"),
    )

    event_id: Mapped[str] = mapped_column(String(32), nullable=False)
    voter_id: Mapped[str] = mapped_column(ForeignKey("voters.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False)
    preferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rating: Mapped[int | None] = mapped_column(Integer)

    voter: Mapped[Voter] = relationship(back_populates="votes")


class Comment(IdMixin, TimestampMixin, Base):
    """Comment on an option / image / photo spot (``x``,``y`` normalized 0..1); may be a change request."""

    __tablename__ = "comments"
    __table_args__ = (
        Index("ix_comments_event_created", "event_id", "created_at"),
        Index("ix_comments_scene_id", "scene_id"),
        Index("ix_comments_parent_id", "parent_id"),
    )

    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str | None] = mapped_column(String(32))
    image_id: Mapped[str | None] = mapped_column(String(32))
    photo_id: Mapped[str | None] = mapped_column(String(32))
    version_number: Mapped[int | None] = mapped_column(Integer)
    x: Mapped[float | None] = mapped_column(Float)
    y: Mapped[float | None] = mapped_column(Float)
    body: Mapped[str] = mapped_column(Text, nullable=False)  # ≤ 2000 chars (validated by schemas)
    author_type: Mapped[str] = mapped_column(String(8), nullable=False)  # voter|user
    voter_id: Mapped[str | None] = mapped_column(String(32))
    user_id: Mapped[str | None] = mapped_column(String(32))
    parent_id: Mapped[str | None] = mapped_column(String(32))
    is_change_request: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=CommentStatus.open.value)
    resolved_by_user_id: Mapped[str | None] = mapped_column(String(32))
    created_version_id: Mapped[str | None] = mapped_column(String(32))


class Favorite(IdMixin, TimestampMixin, Base):
    """A voter's favorite image (favorites board, DV-FR-54)."""

    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("voter_id", "image_id"), Index("ix_favorites_event_id", "event_id"))

    voter_id: Mapped[str] = mapped_column(ForeignKey("voters.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[str] = mapped_column(String(32), nullable=False)
    image_id: Mapped[str] = mapped_column(ForeignKey("generated_images.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)


__all__ = [
    "SHARE_PERMISSION_KEYS",
    "Comment",
    "Favorite",
    "ShareLink",
    "Vote",
    "Voter",
    "default_share_permissions",
]
