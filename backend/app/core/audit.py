"""Audit trail (ARCHITECTURE §2.14).

``audit(db, action=..., entity_type=..., entity_id=..., org_id=..., user_id=..., actor="user", data=..., ip=...)``
adds an :class:`~app.db.models.core.AuditLog` row to the session – **the caller commits** (so the audit row
is atomic with the audited change).

Must be called for: share link create/revoke, venue share grant/revoke, rights changes, member role
changes, client erase/export, price changes, quote status changes.

``data`` is sanitised to JSON (datetimes → ISO strings, enums → values, sets → lists, unknown → ``str``);
never put secrets, tokens, passwords or image bytes into it.
"""

from __future__ import annotations

import enum
import logging
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy.orm import Session

from app.db.models.core import AuditLog

if TYPE_CHECKING:
    from app.core.deps import OrgContext

log = logging.getLogger(__name__)

Actor = Literal["user", "voter", "system"]
_ACTORS = {"user", "voter", "system"}
_MAX_DEPTH = 8


def to_jsonable(value: Any, _depth: int = 0) -> Any:
    """Best-effort conversion of *value* into JSON-compatible data."""
    if _depth > _MAX_DEPTH:
        return str(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, enum.Enum):
        return to_jsonable(value.value, _depth + 1)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [to_jsonable(v, _depth + 1) for v in items]
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if hasattr(value, "model_dump"):
        return to_jsonable(value.model_dump(mode="json"), _depth + 1)
    return str(value)


def audit(
    db: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: str | None,
    org_id: str | None = None,
    user_id: str | None = None,
    actor: Actor = "user",
    data: Mapping[str, Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Add an audit row (not committed). Returns the pending ``AuditLog``."""
    if actor not in _ACTORS:
        raise ValueError(f"invalid audit actor {actor!r}")
    if not action or not entity_type:
        raise ValueError("audit action and entity_type are required")
    row = AuditLog(
        org_id=org_id,
        user_id=user_id,
        actor=actor,
        action=action[:100],
        entity_type=entity_type[:50],
        entity_id=str(entity_id)[:64] if entity_id is not None else None,
        data=to_jsonable(dict(data)) if data else None,
        ip=(ip or None) and str(ip)[:64],
    )
    db.add(row)
    return row


def audit_ctx(
    db: Session,
    ctx: OrgContext,
    *,
    action: str,
    entity_type: str,
    entity_id: str | None,
    data: Mapping[str, Any] | None = None,
) -> AuditLog:
    """:func:`audit` filling ``org_id``/``user_id``/``ip`` from an authenticated :class:`OrgContext`."""
    return audit(
        db,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        org_id=ctx.org.id,
        user_id=ctx.user.id,
        actor="user",
        data=data,
        ip=getattr(ctx, "ip", None),
    )


__all__ = ["audit", "audit_ctx", "to_jsonable"]
