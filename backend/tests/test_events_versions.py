"""B6 versions (DV-FR-52/92): manual versions, history list, snapshots, non-destructive restore, roles, isolation."""

from __future__ import annotations

import pytest
from conftest import API, orm_item, orm_scene
from test_events_support import make_voter, place, scene_world

from app.db.models import SceneVersion
from app.services.versioning import create_version


@pytest.fixture
def world(db, owner):
    data = scene_world(db, owner.org_id)
    data["scene"] = orm_scene(db, data["event"], name="Merah")
    db.commit()
    return data


def _add_item(client, actor, scene_id, item_id, revision, **fields):
    response = client.post(f"{API}/scenes/{scene_id}/items", headers=actor.headers,
                           json={"base_revision": revision, "catalog_item_id": item_id, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def test_manual_versions_and_history(client, owner, world, db, make_member):
    scene_id, item = world["scene"].id, world["item"]
    _add_item(client, owner, scene_id, item.id, 0, position=[1, 0, 1])
    response = client.post(f"{API}/scenes/{scene_id}/versions", json={"message": "  Draf pertama  "},
                           headers=owner.headers)
    assert response.status_code == 201, response.text
    v1 = response.json()
    assert v1["number"] == 1 and v1["message"] == "Draf pertama" and v1["source"] == "manual"
    assert v1["created_by_user_id"] == owner.user_id and v1["created_by_name"] == "Owner One" and v1["items_count"] == 1

    designer = make_member("designer", full_name="Dina Desainer")
    _add_item(client, designer, scene_id, item.id, 1)
    v2 = client.post(f"{API}/scenes/{scene_id}/versions", headers=designer.headers).json()
    assert v2["number"] == 2 and v2["message"] is None and v2["items_count"] == 2
    assert v2["created_by_name"] == "Dina Desainer"

    # a version created by a client voter (B7 change request) shows the voter's name
    _, voter = make_voter(db, world["event"], "Ibu Sari")
    from app.db.models import Scene

    create_version(db, db.get(Scene, scene_id), message="Permintaan klien", source="change_request", voter_id=voter.id)
    db.commit()

    page = client.get(f"{API}/scenes/{scene_id}/versions", headers=owner.headers).json()
    assert page["total"] == 3 and [v["number"] for v in page["items"]] == [3, 2, 1]
    assert page["items"][0]["created_by_name"] == "Ibu Sari" and page["items"][0]["source"] == "change_request"
    page = client.get(f"{API}/scenes/{scene_id}/versions", params={"limit": 1, "offset": 1},
                      headers=owner.headers).json()
    assert [v["number"] for v in page["items"]] == [2]

    detail = client.get(f"{API}/scenes/{scene_id}/versions/1", headers=owner.headers).json()
    assert detail["snapshot"]["schema"] == 1 and detail["snapshot"]["scene"]["name"] == "Merah"
    assert len(detail["snapshot"]["items"]) == 1 and detail["snapshot"]["items"][0]["position"] == [1.0, 0.0, 1.0]
    missing = client.get(f"{API}/scenes/{scene_id}/versions/99", headers=owner.headers)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "scene.version_not_found"
    assert client.get(f"{API}/scenes/{scene_id}/versions/0", headers=owner.headers).status_code == 422

    info = client.get(f"{API}/scenes/{scene_id}", headers=owner.headers).json()["version"]
    assert info["current_number"] == 3 and info["count"] == 3 and info["latest"]["number"] == 3


def test_restore_is_non_destructive(client, owner, world, db):
    scene_id, item = world["scene"].id, world["item"]
    first = _add_item(client, owner, scene_id, item.id, 0, position=[1, 0, 1])
    client.patch(f"{API}/scenes/{scene_id}", json={"base_revision": 1, "data": {"palette": ["#B3001B"]}},
                 headers=owner.headers)
    client.post(f"{API}/scenes/{scene_id}/versions", json={"message": "v1"}, headers=owner.headers)
    # edit after v1: move the item, add another, rename
    client.patch(f"{API}/scenes/{scene_id}/items/{first['item_id']}", json={"base_revision": 2, "position": [5, 0, 5]},
                 headers=owner.headers)
    _add_item(client, owner, scene_id, item.id, 3)
    client.patch(f"{API}/scenes/{scene_id}", json={"base_revision": 4, "name": "Putih",
                                                   "data": {"palette": ["#FFFFFF"]}}, headers=owner.headers)

    response = client.post(f"{API}/scenes/{scene_id}/versions/1/restore", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]["number"] == 3 and body["version"]["source"] == "restore"
    assert body["version"]["message"] == "Dipulihkan dari versi 1" and body["skipped_items"] == []
    scene = body["scene"]
    assert scene["name"] == "Merah" and scene["data"]["palette"] == ["#B3001B"] and scene["revision"] == 6
    assert [i["id"] for i in scene["items"]] == [first["item_id"]] and scene["items"][0]["position"] == [1.0, 0.0, 1.0]
    versions = client.get(f"{API}/scenes/{scene_id}/versions", headers=owner.headers).json()["items"]
    assert [(v["number"], v["source"]) for v in versions] == [(3, "restore"), (2, "auto"), (1, "manual")]
    assert versions[1]["items_count"] == 2  # the auto-save kept the edited state


def test_restore_reports_skipped_items_and_checks_revision(client, owner, world, db):
    scene_id = world["scene"].id
    temp_item = orm_item(db, owner.org_id, name="Temp")
    db.commit()
    _add_item(client, owner, scene_id, temp_item.id, 0)
    client.post(f"{API}/scenes/{scene_id}/versions", headers=owner.headers)
    response = client.post(f"{API}/scenes/{scene_id}/versions/1/restore", json={"base_revision": 0},
                           headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "scene.revision_conflict"
    from app.db.models import PlacedItem

    db.query(PlacedItem).filter(PlacedItem.catalog_item_id == temp_item.id).delete()
    db.delete(db.get(type(temp_item), temp_item.id))
    db.commit()
    body = client.post(f"{API}/scenes/{scene_id}/versions/1/restore", json={"base_revision": 1},
                       headers=owner.headers).json()
    assert len(body["skipped_items"]) == 1 and body["scene"]["items"] == []
    assert client.post(f"{API}/scenes/{scene_id}/versions/42/restore", headers=owner.headers).status_code == 404


def test_version_roles_and_isolation(client, owner, other_org, make_member, world, db):
    scene_id = world["scene"].id
    client.post(f"{API}/scenes/{scene_id}/versions", headers=owner.headers)
    for role in ("crew", "sales"):
        actor = make_member(role)
        assert client.get(f"{API}/scenes/{scene_id}/versions", headers=actor.headers).status_code == 200
        assert client.get(f"{API}/scenes/{scene_id}/versions/1", headers=actor.headers).status_code == 200
        assert client.post(f"{API}/scenes/{scene_id}/versions", headers=actor.headers).status_code == 403
        assert client.post(f"{API}/scenes/{scene_id}/versions/1/restore", headers=actor.headers).status_code == 403
    for method, path in (("get", f"/scenes/{scene_id}/versions"), ("get", f"/scenes/{scene_id}/versions/1"),
                         ("post", f"/scenes/{scene_id}/versions"), ("post", f"/scenes/{scene_id}/versions/1/restore")):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers)
        assert response.status_code == 404
    assert db.query(SceneVersion).count() == 1
    assert client.post(f"{API}/scenes/{scene_id}/versions", json={"message": "x" * 501},
                       headers=owner.headers).status_code == 422


def test_place_helper_items_appear_in_snapshots(client, owner, world, db):
    place(db, world["scene"], world["item"], position=[2.0, 0.0, 3.0], quantity=4)
    db.commit()
    version = client.post(f"{API}/scenes/{world['scene'].id}/versions", headers=owner.headers).json()
    assert version["items_count"] == 1
