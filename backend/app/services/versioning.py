"""Scene versions (ARCHITECTURE §4.14, DV-FR-52/92).

Snapshot shape::

    {"schema": 1,
     "scene": {"label", "name", "theme_id", "brief_id", "status", "data"},
     "brief": {"id", "structured"} | None,
     "items": [<every PlacedItem column as JSON>]}

* :func:`snapshot_scene` – serialise the current state (flushes pending changes first).
* :func:`create_version` – store a snapshot as version ``current_version_number + 1`` (atomic counter;
  concurrent creators never get the same number).
* :func:`restore_version` – **non-destructive**: if the current state differs from the latest version it is
  auto-saved first (``source="auto"``); then scene name/theme/brief/data and all placed items are rewritten
  from the snapshot (item ids preserved, items not in the snapshot removed), the revision is bumped and a
  new ``source="restore"`` version is created. Items whose catalog item no longer exists are skipped and
  reported in the new version's snapshot under ``meta.skipped_items``. A brief whose content changed since
  the snapshot is restored as a new ``DesignBrief`` row (the existing brief is never modified).
* :func:`bump_revision` – optimistic-concurrency counter.

The caller commits.
"""

from __future__ import annotations

import copy
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.core.enums import VersionSource
from app.core.errors import Conflict, NotFound
from app.core.i18n import normalize_locale, t
from app.core.ids import new_id
from app.db.models.catalog import CatalogItem
from app.db.models.event import Event, PlacedItem, Scene, SceneVersion, default_scene_data
from app.db.models.theme import DesignBrief

SNAPSHOT_SCHEMA = 1
#: PlacedItem columns restored from a snapshot (ids, ownership and timestamps are handled separately).
RESTORABLE_ITEM_FIELDS: tuple[str, ...] = (
    "catalog_item_id",
    "variant_id",
    "space",
    "photo_id",
    "zone_id",
    "position",
    "rotation",
    "scale",
    "anchor",
    "quantity",
    "locked",
    "notes",
    "sort_order",
)
_VOLATILE_ITEM_FIELDS = {"created_at", "updated_at", "updated_by"}
_ITEM_DEFAULTS: dict[str, Any] = {
    "variant_id": None,
    "space": "venue3d",
    "photo_id": None,
    "zone_id": None,
    "position": [0.0, 0.0, 0.0],
    "rotation": [0.0, 0.0, 0.0, 1.0],
    "scale": [1.0, 1.0, 1.0],
    "anchor": None,
    "quantity": 1,
    "locked": False,
    "notes": None,
    "sort_order": 0,
}


def bump_revision(scene: Scene) -> int:
    """Increment ``scene.revision`` (optimistic concurrency) and return the new value."""
    scene.revision = int(scene.revision or 0) + 1
    return scene.revision


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return copy.deepcopy(value)


def item_to_dict(item: PlacedItem) -> dict[str, Any]:
    """Every column of a placed item as JSON-compatible data."""
    return {col.key: _jsonable(getattr(item, col.key)) for col in PlacedItem.__mapper__.column_attrs}


def snapshot_scene(db: Session, scene: Scene) -> dict[str, Any]:
    """Serialise *scene*, its brief and every placed item (see module docs)."""
    db.flush()
    items = db.scalars(
        select(PlacedItem)
        .where(PlacedItem.scene_id == scene.id)
        .order_by(PlacedItem.sort_order, PlacedItem.created_at, PlacedItem.id)
    ).all()
    brief = db.get(DesignBrief, scene.brief_id) if scene.brief_id else None
    return {
        "schema": SNAPSHOT_SCHEMA,
        "scene": {
            "label": scene.label,
            "name": scene.name,
            "theme_id": scene.theme_id,
            "brief_id": scene.brief_id,
            "status": scene.status,
            "data": copy.deepcopy(scene.data if scene.data is not None else default_scene_data()),
        },
        "brief": {"id": brief.id, "structured": copy.deepcopy(brief.structured or {})} if brief else None,
        "items": [item_to_dict(item) for item in items],
    }


def _next_version_number(db: Session, scene: Scene) -> int:
    """Atomically increment ``scenes.current_version_number`` (UPDATE … RETURNING)."""
    db.flush()
    number = db.execute(
        update(Scene)
        .where(Scene.id == scene.id)
        .values(current_version_number=Scene.current_version_number + 1)
        .returning(Scene.current_version_number)
        .execution_options(synchronize_session=False)
    ).scalar_one()
    highest = db.scalar(select(func.max(SceneVersion.number)).where(SceneVersion.scene_id == scene.id)) or 0
    if number <= highest:  # counter lagging behind imported/legacy rows: jump past them
        number = highest + 1
        db.execute(
            update(Scene)
            .where(Scene.id == scene.id)
            .values(current_version_number=number)
            .execution_options(synchronize_session=False)
        )
    set_committed_value(scene, "current_version_number", int(number))
    return int(number)


def create_version(
    db: Session,
    scene: Scene,
    *,
    message: str | None = None,
    source: str | VersionSource = VersionSource.manual,
    user_id: str | None = None,
    voter_id: str | None = None,
    comment_id: str | None = None,
    snapshot: dict[str, Any] | None = None,
) -> SceneVersion:
    """Snapshot *scene* into a new :class:`SceneVersion` (``number = current_version_number + 1``)."""
    if not VersionSource.has(str(source)):
        raise ValueError(f"invalid version source {source!r}")
    data = snapshot if snapshot is not None else snapshot_scene(db, scene)
    number = _next_version_number(db, scene)
    version = SceneVersion(
        scene_id=scene.id,
        number=number,
        snapshot=data,
        message=(message or "").strip()[:500] or None,
        source=str(source),
        comment_id=comment_id,
        created_by_user_id=user_id,
        created_by_voter_id=voter_id,
    )
    db.add(version)
    db.flush()
    return version


def _comparable(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Snapshot without volatile fields (timestamps, editor ids, meta) for change detection."""
    if not snapshot:
        return {}
    items = [
        {k: v for k, v in item.items() if k not in _VOLATILE_ITEM_FIELDS}
        for item in (snapshot.get("items") or [])
        if isinstance(item, dict)
    ]
    items.sort(key=lambda i: str(i.get("id")))
    brief = snapshot.get("brief") or None
    return {
        "scene": snapshot.get("scene"),
        "brief": (brief or {}).get("structured") if brief else None,
        "items": items,
    }


def _validate_snapshot(snapshot: Any) -> dict[str, Any]:
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("schema") != SNAPSHOT_SCHEMA
        or not isinstance(snapshot.get("scene"), dict)
        or not isinstance(snapshot.get("items"), list)
    ):
        raise Conflict("scene.version_unsupported")
    return snapshot


def _restore_brief(
    db: Session, scene: Scene, event: Event | None, snap_brief: Any, snap_brief_id: str | None, user_id: str | None
) -> str | None:
    if not isinstance(snap_brief, dict):
        if snap_brief_id and db.get(DesignBrief, snap_brief_id) is not None:
            return snap_brief_id
        return None
    structured = snap_brief.get("structured") or {}
    base = db.get(DesignBrief, snap_brief.get("id") or snap_brief_id) if (snap_brief.get("id") or snap_brief_id) else None
    if base is not None and (base.structured or {}) == structured:
        return base.id
    org_id = base.org_id if base is not None else (event.org_id if event is not None else None)
    if org_id is None:
        return None
    copy_row = DesignBrief(
        org_id=org_id,
        event_id=scene.event_id,
        scene_id=scene.id,
        theme_id=base.theme_id if base is not None else scene.theme_id,
        source_text=base.source_text if base is not None else "",
        locale=base.locale if base is not None else normalize_locale(None),
        structured=copy.deepcopy(structured),
        source=base.source if base is not None else "manual",
        model=base.model if base is not None else None,
        created_by=user_id,
    )
    db.add(copy_row)
    db.flush()
    return copy_row.id


def _restore_items(db: Session, scene: Scene, items: list[Any], user_id: str | None) -> list[str]:
    current = {i.id: i for i in db.scalars(select(PlacedItem).where(PlacedItem.scene_id == scene.id)).all()}
    wanted = [d for d in items if isinstance(d, dict)]
    catalog_ids = {d.get("catalog_item_id") for d in wanted if isinstance(d.get("catalog_item_id"), str)}
    existing_catalog = (
        set(db.scalars(select(CatalogItem.id).where(CatalogItem.id.in_(catalog_ids))).all()) if catalog_ids else set()
    )
    kept: set[str] = set()
    skipped: list[str] = []
    for data in wanted:
        catalog_item_id = data.get("catalog_item_id")
        if catalog_item_id not in existing_catalog:
            skipped.append(str(data.get("id")))
            continue
        item_id = data.get("id") if isinstance(data.get("id"), str) else None
        obj = current.get(item_id) if item_id else None
        if obj is None:
            if item_id is None or item_id in kept or db.get(PlacedItem, item_id) is not None:
                item_id = new_id()  # id unusable (missing or taken by another scene)
            obj = PlacedItem(id=item_id, scene_id=scene.id)
            db.add(obj)
        for field in RESTORABLE_ITEM_FIELDS:
            value = data.get(field, _ITEM_DEFAULTS.get(field))
            if field == "catalog_item_id":
                value = catalog_item_id
            setattr(obj, field, copy.deepcopy(value))
        obj.updated_by = user_id
        kept.add(obj.id)
    for item_id, obj in current.items():
        if item_id not in kept:
            db.delete(obj)
    db.flush()
    db.expire(scene, ["items"])
    return skipped


def restore_version(
    db: Session, scene: Scene, number: int, *, user_id: str | None, locale: str | None = None
) -> SceneVersion:
    """Restore version *number* of *scene* non-destructively; returns the new ``restore`` version.

    404 ``scene.version_not_found`` for unknown numbers, 409 ``scene.version_unsupported`` for snapshots of
    an unknown schema.
    """
    loc = normalize_locale(locale)
    version = db.scalar(
        select(SceneVersion).where(SceneVersion.scene_id == scene.id, SceneVersion.number == int(number))
    )
    if version is None:
        raise NotFound("scene.version_not_found")
    snapshot = _validate_snapshot(copy.deepcopy(version.snapshot))

    latest = db.scalar(
        select(SceneVersion).where(SceneVersion.scene_id == scene.id).order_by(SceneVersion.number.desc()).limit(1)
    )
    current = snapshot_scene(db, scene)
    if latest is None or _comparable(latest.snapshot) != _comparable(current):
        create_version(
            db,
            scene,
            message=t("scene.autosave_before_restore", loc, number=number),
            source=VersionSource.auto,
            user_id=user_id,
            snapshot=current,
        )

    event = db.get(Event, scene.event_id)
    scene_data = snapshot["scene"]
    if isinstance(scene_data.get("name"), str):
        scene.name = scene_data["name"]
    scene.theme_id = scene_data.get("theme_id")
    scene.brief_id = _restore_brief(db, scene, event, snapshot.get("brief"), scene_data.get("brief_id"), user_id)
    data = scene_data.get("data")
    scene.data = copy.deepcopy(data) if isinstance(data, dict) else default_scene_data()
    skipped = _restore_items(db, scene, snapshot["items"], user_id)
    bump_revision(scene)
    db.flush()

    restored = snapshot_scene(db, scene)
    restored["meta"] = {"restored_from": int(number), "skipped_items": skipped}
    return create_version(
        db,
        scene,
        message=t("scene.version_restored", loc, number=number),
        source=VersionSource.restore,
        user_id=user_id,
        snapshot=restored,
    )


__all__ = [
    "RESTORABLE_ITEM_FIELDS",
    "SNAPSHOT_SCHEMA",
    "bump_revision",
    "create_version",
    "item_to_dict",
    "restore_version",
    "snapshot_scene",
]
