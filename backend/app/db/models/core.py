"""Core tables: organizations, users, memberships, refresh tokens, audit log, jobs, counters (§2.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, validates

from app.core.enums import JobStatus, Locale
from app.db.base import Base, CreatedAtMixin, IdMixin, JSONType, TimestampMixin, UTCDateTime


def default_org_settings() -> dict[str, Any]:
    """Defaults of ``Organization.settings`` (OrgSettings, ARCHITECTURE §4.1)."""
    return {
        "gemini_mode": "auto",
        "allow_free_tier_photo_use": False,
        "seats_per_table_default": 10,
        "chair_buffer_pct": 5,
        "deposit_pct_default": 30,
        "quote_valid_days": 14,
        "proposal_terms": {"en": "", "id": ""},
        "preview_default_mode": "catalog",
    }


class Organization(IdMixin, TimestampMixin, Base):
    """A vendor workspace (decorator, venue owner, organizer, …)."""

    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="decorator")
    default_locale: Mapped[str] = mapped_column(String(5), nullable=False, default=Locale.id.value)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Jakarta")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="IDR")
    tax_rate_bp: Mapped[int] = mapped_column(Integer, nullable=False, default=1100)
    is_pkp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    brand_colors: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=default_org_settings)
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(50))
    email: Mapped[str | None] = mapped_column(String(320))
    logo_key: Mapped[str | None] = mapped_column(String(512))

    memberships: Mapped[list[Membership]] = relationship(
        back_populates="org", cascade="all, delete-orphan", passive_deletes=True
    )


class User(IdMixin, TimestampMixin, Base):
    """A person who signs in. ``email`` is stored lower-case and unique."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    locale: Mapped[str] = mapped_column(String(5), nullable=False, default=Locale.id.value)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    memberships: Mapped[list[Membership]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        return (value or "").strip().lower()


class Membership(IdMixin, TimestampMixin, Base):
    """A user's role inside an organization."""

    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id"),
        Index("ix_memberships_user_id", "user_id"),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    org: Mapped[Organization] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class RefreshToken(IdMixin, TimestampMixin, Base):
    """Opaque refresh token (stored as sha256 hash).

    ``family_id`` (extension) groups the tokens of one sign-in session across rotations; access tokens
    carry the refresh-token id as ``sid`` and stay valid only while their family has a live token.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index("ix_refresh_tokens_family_id", "family_id"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    family_id: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    user_agent: Mapped[str | None] = mapped_column(String(512))
    replaced_by_id: Mapped[str | None] = mapped_column(String(32))

    user: Mapped[User] = relationship(back_populates="refresh_tokens")


class AuditLog(IdMixin, CreatedAtMixin, Base):
    """Append-only audit trail (no ``updated_at``). ``org_id``/``user_id`` are plain columns so history
    survives deletions."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_org_created", "org_id", "created_at"),
        Index("ix_audit_logs_entity", "entity_type", "entity_id"),
    )

    org_id: Mapped[str | None] = mapped_column(String(32))
    user_id: Mapped[str | None] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(64))
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    ip: Mapped[str | None] = mapped_column(String(64))


class Job(IdMixin, TimestampMixin, Base):
    """Background job (see ``app.jobs``)."""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_priority_created", "status", "priority", "created_at"),
        Index("ix_jobs_entity", "entity_type", "entity_id"),
        Index("ix_jobs_org_id", "org_id"),
        Index("ix_jobs_dedupe_key", "dedupe_key"),
        # At most one queued/running job per dedupe key (race-free de-duplication).
        Index(
            "uq_jobs_active_dedupe_key",
            "dedupe_key",
            unique=True,
            sqlite_where=text("dedupe_key IS NOT NULL AND status IN ('queued', 'running')"),
            postgresql_where=text("dedupe_key IS NOT NULL AND status IN ('queued', 'running')"),
        ),
    )

    org_id: Mapped[str | None] = mapped_column(String(32))
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=JobStatus.queued.value)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    progress_message: Mapped[str | None] = mapped_column(String(500))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime | None] = mapped_column(UTCDateTime())
    locked_by: Mapped[str | None] = mapped_column(String(128))
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    heartbeat_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    entity_type: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    @property
    def is_terminal(self) -> bool:
        return self.status in (JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled)


class OrgCounter(IdMixin, TimestampMixin, Base):
    """Per-organization yearly counters (quote numbers ``Q-YYYY-NNNN``)."""

    __tablename__ = "org_counters"
    __table_args__ = (UniqueConstraint("org_id", "name", "year"),)

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    @classmethod
    def next_value(cls, db: Session, org_id: str, name: str, year: int) -> int:
        """Atomically increment and return the counter (creates it at 1). Caller commits.

        Concurrency-safe on SQLite (the UPDATE takes the write lock) and PostgreSQL (row lock); a
        concurrent first insert is resolved through a savepoint + retry.
        """
        for _ in range(5):
            stmt = (
                update(cls)
                .where(cls.org_id == org_id, cls.name == name, cls.year == year)
                .values(value=cls.value + 1)
                .returning(cls.value)
            )
            value = db.execute(stmt).scalar_one_or_none()
            if value is not None:
                return int(value)
            try:
                with db.begin_nested():
                    db.add(cls(org_id=org_id, name=name, year=year, value=1))
                    db.flush()
                return 1
            except IntegrityError:
                continue  # someone else created it first – increment theirs
        raise RuntimeError(f"could not allocate counter {name}/{year} for org {org_id}")


__all__ = [
    "AuditLog",
    "Job",
    "Membership",
    "OrgCounter",
    "Organization",
    "RefreshToken",
    "User",
    "default_org_settings",
]
