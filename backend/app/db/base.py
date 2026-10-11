"""Declarative base, column types and mixins shared by every ORM model.

Conventions (ARCHITECTURE §2.2):

* primary keys ``id: str`` = ``uuid4().hex`` (:class:`IdMixin`);
* timestamps are :class:`UTCDateTime` – stored as ``DateTime(timezone=True)`` and **always returned as
  aware UTC datetimes**, also on SQLite (which drops tzinfo); naive input is interpreted as UTC;
* JSON columns use :data:`JSONType` (``sqlalchemy.JSON``, JSONB on PostgreSQL). Never mutate a JSON value
  in place – assign a new object (``obj.data = {**obj.data, "k": v}``); :mod:`app.db.json_guard` raises
  ``JsonMutationError`` at flush time in tests (warns in development) when that rule is broken;
* money is ``BigInteger`` IDR;
* constraint names follow :data:`NAMING_CONVENTION` so Alembic migrations are deterministic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, MetaData, String, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.core.ids import new_id
from app.core.timeutil import utcnow
from app.db import json_guard

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

#: JSON column type (plain JSON everywhere, JSONB on PostgreSQL).
JSONType = JSON().with_variant(postgresql.JSONB(), "postgresql")


class UTCDateTime(TypeDecorator[datetime]):
    """``DateTime(timezone=True)`` that always binds UTC and always returns aware UTC datetimes."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"expected datetime, got {type(value).__name__}")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            value = value.replace(tzinfo=UTC)
        value = value.astimezone(UTC)
        if dialect.name == "sqlite":
            # SQLite stores wall-clock text; keep it naive UTC so string comparisons stay correct.
            return value.replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    """Declarative base for all models (``Base.metadata`` is complete once ``app.db.models`` is imported)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        datetime: UTCDateTime(),
        dict[str, Any]: JSONType,
        list[Any]: JSONType,
    }

    def to_dict(self, *, exclude: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
        """Column values as a plain dict (datetimes stay datetimes; callers serialise)."""
        return {
            col.key: getattr(self, col.key)
            for col in self.__mapper__.column_attrs
            if col.key not in exclude
        }

    def __repr__(self) -> str:
        ident = getattr(self, "id", None)
        return f"<{type(self).__name__} id={ident!r}>"


def id_column() -> Mapped[str]:
    """Primary key column: ``String(32)`` filled with ``uuid4().hex``."""
    return mapped_column(String(32), primary_key=True, default=new_id)


class IdMixin:
    """Adds ``id`` (``String(32)`` primary key, ``uuid4().hex``)."""

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)


class CreatedAtMixin:
    """Adds ``created_at`` (UTC, set on insert)."""

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)


class TimestampMixin(CreatedAtMixin):
    """Adds ``created_at`` and ``updated_at`` (UTC; ``updated_at`` refreshed on every update)."""

    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False
    )


def money_column(default: int | None = 0, *, nullable: bool = False) -> Any:
    """``BigInteger`` IDR amount column."""
    return mapped_column(BigInteger, default=default, nullable=nullable)


@event.listens_for(Base, "before_insert", propagate=True)
def _same_insert_timestamp(_mapper: Any, _connection: Any, target: Any) -> None:
    """ORM inserts get identical ``created_at``/``updated_at`` (column defaults would differ by µs)."""
    if not hasattr(target, "created_at"):
        return
    now = utcnow()
    if getattr(target, "created_at", None) is None:
        target.created_at = now
    if hasattr(target, "updated_at") and getattr(target, "updated_at", None) is None:
        target.updated_at = target.created_at


# In-place JSON mutations are lost silently; fail loudly in tests, warn in development (see json_guard).
json_guard.install(Base)


__all__ = [
    "Base",
    "CreatedAtMixin",
    "IdMixin",
    "JSONType",
    "NAMING_CONVENTION",
    "TimestampMixin",
    "UTCDateTime",
    "id_column",
    "money_column",
]
