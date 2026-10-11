"""Placed-item operations of AR / 3D sessions, applied through B6's placement service.

All validation and mutation is delegated to :mod:`app.services.events.placements`
(``normalize_placement`` / ``apply_item_op``); this module only adds the AR-session policy on top:

* only items in venue coordinates (``space='venue3d'``) are managed by AR sessions
  (``ar.space_unsupported`` otherwise);
* an ``item.update`` patch may change ``position``, ``rotation``, ``scale``, ``variant_id`` and ``locked``
  (§5.9); other placement fields → ``ar.invalid_op``;
* a locked item can neither be moved (B6: 409 ``scene.item_locked``) nor removed (409 ``scene.item_locked``);
* the editor must still hold ``ar.edit`` in the scene's organization when the op is applied;
* the scene row is locked first (``UPDATE … SET revision = revision``) so revision numbers stay unique and
  monotonic while REST edits run concurrently (SQLite write lock / PostgreSQL row lock).

:func:`apply_live_op` runs in its own session (call it from a worker thread) and commits.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.i18n import t
from app.core.permissions import has_permission
from app.db.models.core import Membership
from app.db.models.event import Event, PlacedItem, Scene
from app.db.session import session_scope
from app.services.ar.common import VENUE3D, ar_item, load_bundle
from app.services.events.placements import OPS, PLACEMENT_FIELDS, apply_item_op
from app.services.versioning import create_version

#: Fields an AR client may patch (§5.9).
AR_PATCH_FIELDS: tuple[str, ...] = ("position", "rotation", "scale", "variant_id", "locked")
MAX_ID_LENGTH = 64


def _invalid(reason: str, **details: Any) -> ValidationFailed:
    return ValidationFailed("ar.invalid_op", params={"reason": reason}, details={"reason": reason, **details})


def prepare_op(message: dict[str, Any]) -> dict[str, Any]:
    """Validate the shape of a client ``op`` message and return the B6 operation dict."""
    kind = message.get("op")
    if kind not in OPS:
        raise _invalid("op", allowed=list(OPS))
    if kind == "item.add":
        item = message.get("item")
        if not isinstance(item, dict):
            raise _invalid("item")
        space = item.get("space", VENUE3D)
        if space != VENUE3D:
            raise ValidationFailed("ar.space_unsupported", details={"space": str(space)[:16]})
        return {"op": kind, "item": {**item, "space": VENUE3D}}
    item_id = message.get("item_id")
    if not isinstance(item_id, str) or not item_id.strip() or len(item_id) > MAX_ID_LENGTH:
        raise _invalid("item_id")
    if kind == "item.update":
        patch = message.get("patch")
        if not isinstance(patch, dict):
            raise _invalid("patch")
        forbidden = sorted(k for k in patch if k in PLACEMENT_FIELDS and k not in AR_PATCH_FIELDS)
        if forbidden:
            raise _invalid("patch", fields=forbidden, allowed=list(AR_PATCH_FIELDS))
        clean = {k: v for k, v in patch.items() if k in AR_PATCH_FIELDS}
        if not clean:
            raise _invalid("patch", allowed=list(AR_PATCH_FIELDS))
        return {"op": kind, "item_id": item_id.strip(), "patch": clean}
    return {"op": kind, "item_id": item_id.strip()}


@dataclass
class LiveOpResult:
    """Outcome of an applied op: AR items for vendors and for share viewers (``None`` = hidden/removed)."""

    op: str
    item_id: str
    revision: int
    item_vendor: dict[str, Any] | None
    item_public: dict[str, Any] | None


def _lock_scene(db: Session, scene_id: str) -> None:
    """Take the scene's write lock before reading it (see module docs)."""
    db.execute(
        update(Scene)
        .where(Scene.id == scene_id)
        .values(revision=Scene.revision)
        .execution_options(synchronize_session=False)
    )


def load_live_scene(db: Session, scene_id: str, org_id: str) -> tuple[Scene, Event]:
    """The scene (and its event) of an AR session; 404 ``scene.not_found`` when deleted or foreign."""
    scene = db.get(Scene, scene_id)
    event = db.get(Event, scene.event_id) if scene is not None else None
    if (
        scene is None
        or event is None
        or scene.deleted_at is not None
        or event.deleted_at is not None
        or event.org_id != org_id
    ):
        raise NotFound("scene.not_found")
    return scene, event


def _require_editor(db: Session, org_id: str, user_id: str | None) -> None:
    role = (
        db.scalar(select(Membership.role).where(Membership.org_id == org_id, Membership.user_id == user_id))
        if user_id
        else None
    )
    if not has_permission(role, "ar.edit"):
        raise Forbidden("auth.forbidden", details={"missing": ["ar.edit"]})


def apply_live_op(scene_id: str, op: dict[str, Any], *, org_id: str, user_id: str | None) -> LiveOpResult:
    """Apply a prepared op (see :func:`prepare_op`) in a new session and commit."""
    with session_scope() as db:
        _lock_scene(db, scene_id)
        scene, _event = load_live_scene(db, scene_id, org_id)
        _require_editor(db, org_id, user_id)
        if op["op"] != "item.add":
            target = db.get(PlacedItem, op["item_id"])
            if target is not None and target.scene_id == scene.id:
                if target.space != VENUE3D:
                    raise ValidationFailed("ar.space_unsupported", details={"space": target.space})
                if op["op"] == "item.remove" and target.locked:
                    raise Conflict("scene.item_locked", details={"item_id": target.id, "fields": ["remove"]})
        result = apply_item_op(db, scene, op, user_id=user_id)
        item_id = str(result["item_id"])
        vendor_item = public_item = None
        if result.get("item") is not None:
            placed = db.get(PlacedItem, item_id)
            if placed is not None:
                bundle = load_bundle(db, [placed])
                vendor_item = ar_item(placed, bundle, public=False)
                public_item = ar_item(placed, bundle, public=True)
        revision = int(result.get("revision") or scene.revision or 0)
    return LiveOpResult(op=str(result["op"]), item_id=item_id, revision=revision, item_vendor=vendor_item,
                        item_public=public_item)


def create_session_version(scene_id: str, *, user_id: str | None, count: int, locale: str | None) -> int | None:
    """Snapshot the scene after an AR editing session (``VersionSource.ar_session``); returns the number."""
    with session_scope() as db:
        scene = db.get(Scene, scene_id)
        if scene is None or scene.deleted_at is not None:
            return None
        version = create_version(
            db,
            scene,
            message=t("ar.session_version", locale, count=count),
            source="ar_session",
            user_id=user_id,
        )
        return int(version.number)


__all__ = [
    "AR_PATCH_FIELDS",
    "LiveOpResult",
    "apply_live_op",
    "create_session_version",
    "load_live_scene",
    "prepare_op",
]
