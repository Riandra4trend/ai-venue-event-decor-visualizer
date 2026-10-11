"""Scene versioning: snapshot shape, create, non-destructive restore, concurrency."""

from __future__ import annotations

import threading

import pytest
from conftest import orm_event, orm_item, orm_scene
from sqlalchemy import select

from app.core.errors import Conflict, NotFound
from app.db.models import CatalogItem, DesignBrief, Organization, PlacedItem, SceneVersion
from app.db.session import session_scope
from app.services.versioning import (
    RESTORABLE_ITEM_FIELDS,
    bump_revision,
    create_version,
    restore_version,
    snapshot_scene,
)


@pytest.fixture
def scene_world(db):
    org = Organization(name="Versioning Org", slug="versioning-org")
    db.add(org)
    db.flush()
    event = orm_event(db, org.id)
    brief = DesignBrief(org_id=org.id, event_id=event.id, source_text="tema merah", locale="id",
                        structured={"version": 1, "title": "Red", "palette": [{"hex": "#B3001B"}]}, source="rules")
    db.add(brief)
    db.flush()
    scene = orm_scene(db, event, brief_id=brief.id, theme_id="theme-1")
    arch = orm_item(db, org.id, name="Rose Arch")
    stand = orm_item(db, org.id, name="Flower Stand", category="flower_stand")
    db.commit()
    return {"org": org, "event": event, "scene": scene, "brief": brief, "arch": arch, "stand": stand}


def _place(db, scene, item, **fields) -> PlacedItem:
    placed = PlacedItem(scene_id=scene.id, catalog_item_id=item.id, **fields)
    db.add(placed)
    db.flush()
    return placed


def test_snapshot_shape(db, scene_world):
    scene, arch = scene_world["scene"], scene_world["arch"]
    placed = _place(db, scene, arch, position=[1.0, 0.0, 2.0], rotation=[0, 0.7071, 0, 0.7071], quantity=2,
                    notes="near stage", anchor="aisle_start")
    snap = snapshot_scene(db, scene)
    assert snap["schema"] == 1
    assert snap["scene"] == {
        "label": "A",
        "name": "Option A",
        "theme_id": "theme-1",
        "brief_id": scene_world["brief"].id,
        "status": "draft",
        "data": scene.data,
    }
    assert snap["brief"] == {"id": scene_world["brief"].id, "structured": scene_world["brief"].structured}
    assert len(snap["items"]) == 1
    item = snap["items"][0]
    for field in ("id", "scene_id", "created_at", "updated_at", "updated_by", *RESTORABLE_ITEM_FIELDS):
        assert field in item
    assert item["id"] == placed.id and item["quantity"] == 2 and item["notes"] == "near stage"
    assert isinstance(item["created_at"], str)  # JSON-serialisable
    # the snapshot is a deep copy
    snap["scene"]["data"]["palette"].append("#000000")
    assert scene.data["palette"] == []


def test_create_version_numbers_and_metadata(db, scene_world):
    scene = scene_world["scene"]
    v1 = create_version(db, scene, message="First", source="manual", user_id="u1")
    v2 = create_version(db, scene, message=None, source="ai", voter_id="voter-1", comment_id="c1")
    db.commit()
    assert (v1.number, v2.number) == (1, 2)
    assert scene.current_version_number == 2
    assert v1.message == "First" and v1.created_by_user_id == "u1" and v1.source == "manual"
    assert v2.message is None and v2.created_by_voter_id == "voter-1" and v2.comment_id == "c1"
    with pytest.raises(ValueError):
        create_version(db, scene, source="bogus")


def test_bump_revision(scene_world):
    scene = scene_world["scene"]
    assert bump_revision(scene) == 1 and bump_revision(scene) == 2


def test_restore_is_non_destructive_and_preserves_item_ids(db, scene_world):
    scene, arch, stand = scene_world["scene"], scene_world["arch"], scene_world["stand"]
    keep = _place(db, scene, arch, position=[0.0, 0.0, 0.0])
    removed_later = _place(db, scene, stand, position=[3.0, 0.0, 1.0], quantity=4)
    scene.data = {**scene.data, "palette": ["#B3001B"], "notes": "v1"}
    db.flush()
    v1 = create_version(db, scene, message="v1", source="manual", user_id="u1")
    db.commit()

    # edit: move one item, delete another, add a third, change data and name
    keep.position = [5.0, 0.0, 5.0]
    db.delete(removed_later)
    added = _place(db, scene, stand, position=[9.0, 0.0, 9.0])
    scene.data = {**scene.data, "palette": ["#FFFFFF"], "notes": "v2"}
    scene.name = "Option A (white)"
    db.commit()
    revision_before = scene.revision

    restored = restore_version(db, scene, v1.number, user_id="u2", locale="en")
    db.commit()

    versions = db.scalars(select(SceneVersion).where(SceneVersion.scene_id == scene.id).order_by(SceneVersion.number)).all()
    assert [(v.number, v.source) for v in versions] == [(1, "manual"), (2, "auto"), (3, "restore")]
    assert versions[1].message == "Automatic save before restoring version 1"
    assert restored.message == "Restored version 1" and restored.number == 3 and restored.created_by_user_id == "u2"
    # the auto-save captured the edited state
    auto_items = {i["id"]: i for i in versions[1].snapshot["items"]}
    assert set(auto_items) == {keep.id, added.id} and auto_items[keep.id]["position"] == [5.0, 0.0, 5.0]

    db.expire_all()
    scene = db.get(type(scene), scene.id)
    items = {i.id: i for i in db.scalars(select(PlacedItem).where(PlacedItem.scene_id == scene.id)).all()}
    assert set(items) == {keep.id, removed_later.id}  # ids preserved, extra item removed
    assert items[keep.id].position == [0.0, 0.0, 0.0]
    assert items[removed_later.id].quantity == 4 and items[removed_later.id].updated_by == "u2"
    assert scene.data["palette"] == ["#B3001B"] and scene.data["notes"] == "v1"
    assert scene.name == "Option A"
    assert scene.revision == revision_before + 1
    assert scene.current_version_number == 3
    assert restored.snapshot["meta"] == {"restored_from": 1, "skipped_items": []}


def test_restore_without_changes_skips_autosave(db, scene_world):
    scene = scene_world["scene"]
    _place(db, scene, scene_world["arch"])
    create_version(db, scene, source="manual")
    db.commit()
    restore_version(db, scene, 1, user_id=None)
    db.commit()
    sources = [v.source for v in db.scalars(select(SceneVersion).where(SceneVersion.scene_id == scene.id)
                                              .order_by(SceneVersion.number)).all()]
    assert sources == ["manual", "restore"]


def test_restore_brings_back_brief_content_as_new_row(db, scene_world):
    scene, brief = scene_world["scene"], scene_world["brief"]
    create_version(db, scene, source="manual")
    db.commit()
    brief.structured = {"version": 1, "title": "White & Gold"}
    db.commit()
    restore_version(db, scene, 1, user_id="u1")
    db.commit()
    db.expire_all()
    assert scene.brief_id != brief.id
    copy = db.get(DesignBrief, scene.brief_id)
    assert copy.structured["title"] == "Red" and copy.org_id == scene_world["org"].id
    assert copy.scene_id == scene.id and copy.created_by == "u1"
    assert db.get(DesignBrief, brief.id).structured["title"] == "White & Gold"  # original untouched


def test_restore_skips_items_of_deleted_catalog_items(db, scene_world):
    scene, org = scene_world["scene"], scene_world["org"]
    temporary = orm_item(db, org.id, name="Temporary Item")
    gone = _place(db, scene, temporary)
    kept = _place(db, scene, scene_world["arch"])
    create_version(db, scene, source="manual")
    db.commit()
    db.delete(gone)
    db.flush()
    db.delete(db.get(CatalogItem, temporary.id))
    db.commit()
    restored = restore_version(db, scene, 1, user_id=None)
    db.commit()
    assert restored.snapshot["meta"]["skipped_items"] == [gone.id]
    ids = set(db.scalars(select(PlacedItem.id).where(PlacedItem.scene_id == scene.id)).all())
    assert ids == {kept.id}


def test_restore_errors(db, scene_world):
    scene = scene_world["scene"]
    with pytest.raises(NotFound) as excinfo:
        restore_version(db, scene, 99, user_id=None)
    assert excinfo.value.code == "scene.version_not_found"
    db.add(SceneVersion(scene_id=scene.id, number=7, snapshot={"schema": 99}, source="manual"))
    db.commit()
    with pytest.raises(Conflict) as excinfo:
        restore_version(db, scene, 7, user_id=None)
    assert excinfo.value.code == "scene.version_unsupported"


def test_version_counter_skips_existing_rows(db, scene_world):
    scene = scene_world["scene"]
    db.add(SceneVersion(scene_id=scene.id, number=5, snapshot={"schema": 1}, source="manual"))
    db.commit()
    version = create_version(db, scene, source="manual")
    assert version.number == 6 and scene.current_version_number == 6


def test_concurrent_version_creation_assigns_distinct_numbers(db, scene_world):
    scene_id = scene_world["scene"].id
    numbers: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()
    barrier = threading.Barrier(6)

    def worker() -> None:
        try:
            barrier.wait()
            with session_scope() as session:
                scene = session.get(type(scene_world["scene"]), scene_id)
                version = create_version(session, scene, source="auto")
                with lock:
                    numbers.append(version.number)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors
    assert sorted(numbers) == [1, 2, 3, 4, 5, 6]
