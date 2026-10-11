"""B6 templates (DV-FR-93): re-fit math, save-as-template data (§4.15), apply to another venue (fit report),
template CRUD, roles and isolation."""

from __future__ import annotations

import pytest
from conftest import API, orm_event, orm_item, orm_scene
from sqlalchemy import select
from test_events_support import make_brief, make_image, make_theme, make_venue, make_zone, place

from app.db.models import DesignBrief, PlacedItem, SceneVersion, Template
from app.services.events.templates import (
    Room,
    clamp_into_room,
    from_fraction,
    refit_position,
    room_of,
    room_of_dimensions,
    to_fraction,
)


# ---------------------------------------------------------------------------------------------
# re-fit math (unit)
# ---------------------------------------------------------------------------------------------
def test_fraction_roundtrip_and_scaling():
    source, target = Room(0, 0, 30, 40), Room(0, 0, 15, 20)
    rel = to_fraction([6.0, 1.5, -10.0], source)
    assert rel == pytest.approx([0.2, 1.5, -0.25])
    assert from_fraction(rel, source) == pytest.approx([6.0, 1.5, -10.0])
    assert from_fraction(rel, target) == pytest.approx([3.0, 1.5, -5.0])
    offset = Room(5, 10, 30, 40)  # room center not at the origin
    assert to_fraction([5.0, 0.0, 30.0], offset) == pytest.approx([0.0, 0.0, 0.5])
    assert from_fraction([0.0, 0.0, 0.5], offset) == pytest.approx([5.0, 0.0, 30.0])


def test_clamp_into_room_with_margin():
    room = Room(0, 0, 10, 8, ceiling=4.0)
    assert clamp_into_room([4.9, 0, -3.95], room) == ([pytest.approx(4.7), 0.0, pytest.approx(-3.7)], True)
    assert clamp_into_room([1, 2, 1], room) == ([1.0, 2.0, 1.0], False)
    assert clamp_into_room([0, 6, 0], room)[0][1] == pytest.approx(3.7)  # below the ceiling minus the margin
    tiny = Room(1, 1, 0.4, 0.5)
    assert clamp_into_room([3, 0, -3], tiny)[0] == [1.0, 0.0, 1.0]  # narrower than 2 × margin → center


def test_refit_position_modes():
    source, target = Room(0, 0, 30, 40), Room(0, 0, 20, 20)
    entry = {"rel_position": [0.2, 0.0, 0.45], "absolute": False}
    position, mode, clamped = refit_position(entry, source, target)
    assert mode == "fraction" and position == pytest.approx([4.0, 0.0, 9.0]) and clamped is False
    position, mode, clamped = refit_position({"rel_position": [0.5, 0, 0.5], "absolute": False}, source, target)
    assert position == pytest.approx([9.7, 0.0, 9.7]) and clamped is True
    position, mode, _ = refit_position(entry, source, None)
    assert mode == "absolute_kept" and position == pytest.approx([6.0, 0.0, 18.0])
    position, mode, clamped = refit_position({"rel_position": [12.0, 1.0, -3.0], "absolute": True}, None, target)
    assert mode == "absolute" and position == pytest.approx([9.7, 1.0, -3.0]) and clamped is True
    position, mode, clamped = refit_position({"rel_position": [12.0, 1.0, -3.0], "absolute": True}, None, None)
    assert position == [12.0, 1.0, -3.0] and clamped is False


def test_room_of_venue(db, owner):
    plain, _ = make_venue(db, owner.org_id, shots=(), dims={"width_m": 30, "length_m": 40, "ceiling_height_m": 8})
    bounded, _ = make_venue(db, owner.org_id, shots=(), dims={"width_m": 30, "length_m": 40},
                            frame_meta={"room_bounds": {"min": [-2, 0, 0], "max": [18, 6, 25]}})
    partial, _ = make_venue(db, owner.org_id, shots=(), dims={"width_m": 30})
    bad, _ = make_venue(db, owner.org_id, shots=(), dims={"width_m": -1, "length_m": "x"})
    assert room_of(plain) == Room(0.0, 0.0, 30.0, 40.0, 8.0)
    assert room_of(bounded) == Room(8.0, 12.5, 20.0, 25.0, None)
    assert room_of(partial) is None and room_of(bad) is None and room_of(None) is None
    assert room_of_dimensions({"width_m": 10, "length_m": 5}) == Room(0.0, 0.0, 10.0, 5.0, None)


# ---------------------------------------------------------------------------------------------
# save as template
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def source(db, owner, jpeg_bytes):
    venue, photos = make_venue(db, owner.org_id, dims={"width_m": 30.0, "length_m": 40.0, "ceiling_height_m": 8.0},
                               shots=("entrance", "aisle", "pelaminan"))
    event = orm_event(db, owner.org_id, venue)
    theme = make_theme(db, None)
    brief = make_brief(db, owner.org_id, event_id=event.id)
    scene = orm_scene(db, event, name="Red Romance", theme_id=theme.id, brief_id=brief.id)
    arch = orm_item(db, owner.org_id, name="Arch")
    stand = orm_item(db, owner.org_id, name="Stand", category="flower_stand")
    aisle_zone = make_zone(db, photos[1], "aisle")
    scene.data = {**scene.data, "palette": ["#B3001B", "#FFFFFF"], "lighting_preset": "day",
                  "elements": {"aisle": [{"element": "flowers", "params": {}, "catalog_item_ids": [], "notes": ""}]},
                  "notes": "venue-specific"}
    place(db, scene, arch, position=[6.0, 0.0, -10.0], rotation=[0.0, 0.7071068, 0.0, 0.7071068], quantity=1,
          sort_order=0)
    place(db, scene, stand, position=[15.0, 0.0, 20.0], quantity=2, sort_order=1)
    place(db, scene, stand, space="photo", photo_id=photos[1].id, zone_id=aisle_zone.id, position=[0.3, 0.85],
          rotation=[5.0], scale=[1.2, 1.2, 1.2], sort_order=2)
    place(db, scene, arch, space="photo", photo_id=photos[2].id, position=[0.5, 0.7], rotation=[0.0],
          scale=[1.0, 1.0, 1.0], sort_order=3)
    preview = make_image(db, owner.org_id, photos[2], scene, with_file=jpeg_bytes())
    entrance_preview = make_image(db, owner.org_id, photos[0], scene, with_file=jpeg_bytes())
    scene.data = {**scene.data, "area_previews": {
        photos[2].id: {"image_id": preview.id, "set_at": None, "set_by": None},
        photos[0].id: {"image_id": entrance_preview.id, "set_at": None, "set_by": None},
    }}
    db.commit()
    return {"venue": venue, "photos": photos, "event": event, "scene": scene, "theme": theme, "brief": brief,
            "arch": arch, "stand": stand, "entrance_preview": entrance_preview}


def _save(client, actor, scene_id, **body):
    payload = {"name": "Red romance — Ballroom Melati", "description": "Merah",
               "tags": ["merah", "ballroom", "merah"]}
    payload.update(body)
    response = client.post(f"{API}/scenes/{scene_id}/save-as-template", json=payload, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_save_as_template_data(client, owner, source):
    body = _save(client, owner, source["scene"].id)
    assert body["name"] == "Red romance — Ballroom Melati" and body["tags"] == ["merah", "ballroom"]
    assert body["item_count"] == 4 and body["venue3d_item_count"] == 2 and body["photo_item_count"] == 2
    assert body["palette"] == ["#B3001B", "#FFFFFF"] and body["lighting_preset"] == "day"
    assert body["source_scene_id"] == source["scene"].id and body["source_venue"]["dimensions"]["width_m"] == 30.0
    # thumbnail = first area preview in shot-list order (entrance before pelaminan), copied into template storage
    assert body["thumbnail_url"].startswith(f"/files/orgs/{owner.org_id}/templates/{body['id']}/thumb.jpg")
    data = body["data"]
    assert data["brief"]["title"] == "Red Romance" and data["theme_id"] == source["theme"].id
    assert data["elements"]["aisle"][0]["element"] == "flowers" and "notes" not in data
    items = data["items"]
    assert items[0]["space"] == "venue3d" and items[0]["absolute"] is False
    assert items[0]["rel_position"] == pytest.approx([0.2, 0.0, -0.25])
    assert items[0]["rotation"] == pytest.approx([0.0, 0.7071068, 0.0, 0.7071068])
    assert items[1]["rel_position"] == pytest.approx([0.5, 0.0, 0.5]) and items[1]["quantity"] == 2
    assert items[2] == {**items[2], "space": "photo", "rel_position": [0.3, 0.85], "shot_type": "aisle",
                        "zone_label": "aisle", "scale": [1.2, 1.2, 1.2]}
    assert items[3]["shot_type"] == "pelaminan" and items[3]["zone_label"] is None
    assert data["source_venue"]["room"]["width_m"] == 30.0


def test_thumbnail_file_is_a_copy(client, owner, source, db):
    body = _save(client, owner, source["scene"].id)
    from app.storage import get_storage

    template = db.get(Template, body["id"])
    assert get_storage().exists(template.thumbnail_key)
    assert get_storage().get(template.thumbnail_key) == get_storage().get(source["entrance_preview"].thumb_key)
    assert client.delete(f"{API}/templates/{body['id']}", headers=owner.headers).json() == {"ok": True}
    assert not get_storage().exists(template.thumbnail_key)


def test_save_without_venue_dimensions_stores_absolute_meters(client, owner, db):
    venue, photos = make_venue(db, owner.org_id, dims={})
    event = orm_event(db, owner.org_id, venue)
    scene = orm_scene(db, event)
    place(db, scene, orm_item(db, owner.org_id), position=[3.0, 0.5, -4.0])
    db.commit()
    body = _save(client, owner, scene.id, tags=[])
    item = body["data"]["items"][0]
    assert item["absolute"] is True and item["rel_position"] == [3.0, 0.5, -4.0]
    assert body["thumbnail_url"] is None and body["data"]["brief"] == {}


# ---------------------------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------------------------
def _apply(client, actor, template_id, event_id, **body):
    return client.post(f"{API}/templates/{template_id}/apply", json={"event_id": event_id, **body},
                       headers=actor.headers)


def test_apply_refits_to_target_venue(client, owner, db, source):
    template = _save(client, owner, source["scene"].id)
    target_venue, target_photos = make_venue(db, owner.org_id, name="Garden Kecil",
                                             dims={"width_m": 15.0, "length_m": 20.0, "ceiling_height_m": 4.0},
                                             shots=("general", "aisle", "aisle"))
    target_zone = make_zone(db, target_photos[1], "aisle")
    target_event = orm_event(db, owner.org_id, target_venue)
    db.commit()

    response = _apply(client, owner, template["id"], target_event.id)
    assert response.status_code == 201, response.text
    body = response.json()
    report, scene = body["fit_report"], body["scene"]
    assert report["placed"] == 3 and report["scale"] == {"sx": 0.5, "sz": 0.5}
    assert report["skipped"] == [{"catalog_item_id": source["arch"].id, "reason": "no_matching_photo",
                                  "message": report["skipped"][0]["message"], "space": "photo",
                                  "shot_type": "pelaminan"}]
    assert "pelaminan" in report["skipped"][0]["message"]
    assert [w["code"] for w in report["warnings"]] == ["clamped"] and report["warnings"][0]["count"] == 1

    assert scene["label"] == "A" and scene["name"] == template["name"] and scene["theme_id"] == source["theme"].id
    assert scene["data"]["palette"] == ["#B3001B", "#FFFFFF"] and scene["data"]["lighting_preset"] == "day"
    assert scene["data"]["area_previews"] == {} and scene["data"]["notes"] == ""
    assert scene["brief"]["title"] == "Red Romance" and scene["brief_id"] != source["brief"].id
    assert db.get(DesignBrief, scene["brief_id"]).event_id == target_event.id
    items = scene["items"]
    assert items[0]["position"] == pytest.approx([3.0, 0.0, -5.0])  # 0.2 × 15, -0.25 × 20
    assert items[1]["position"] == pytest.approx([7.2, 0.0, 9.7]) and items[1]["quantity"] == 2  # clamped, 0.3 m margin
    photo_item = items[2]
    assert photo_item["space"] == "photo" and photo_item["photo_id"] == target_photos[1].id  # first aisle photo
    assert photo_item["zone_id"] == target_zone.id and photo_item["position"] == [0.3, 0.85]
    assert photo_item["scale"] == [1.2, 1.2, 1.2] and photo_item["rotation"] == [5.0]
    version = body["scene"]["version"]["latest"]
    assert version["source"] == "template" and template["name"] in version["message"]


def test_apply_without_target_dimensions_keeps_meters(client, owner, db, source):
    template = _save(client, owner, source["scene"].id)
    target_venue, _ = make_venue(db, owner.org_id, dims={"width_m": 15.0}, shots=())
    target_event = orm_event(db, owner.org_id, target_venue)
    db.commit()
    body = _apply(client, owner, template["id"], target_event.id).json()
    report = body["fit_report"]
    assert report["scale"] == {"sx": None, "sz": None} and report["placed"] == 2
    assert [w["code"] for w in report["warnings"]] == ["target_dimensions_missing"]
    assert {s["reason"] for s in report["skipped"]} == {"no_matching_photo"} and len(report["skipped"]) == 2
    assert body["scene"]["items"][0]["position"] == pytest.approx([6.0, 0.0, -10.0])
    assert body["scene"]["items"][1]["position"] == pytest.approx([15.0, 0.0, 20.0])


def test_apply_absolute_template_into_known_room(client, owner, db):
    venue, _ = make_venue(db, owner.org_id, dims={}, shots=())
    event = orm_event(db, owner.org_id, venue)
    scene = orm_scene(db, event)
    place(db, scene, orm_item(db, owner.org_id), position=[12.0, 0.0, 2.0])
    target_venue, _ = make_venue(db, owner.org_id, dims={"width_m": 10.0, "length_m": 10.0}, shots=())
    target_event = orm_event(db, owner.org_id, target_venue)
    db.commit()
    template = _save(client, owner, scene.id, tags=[])
    body = _apply(client, owner, template["id"], target_event.id).json()
    codes = [w["code"] for w in body["fit_report"]["warnings"]]
    assert codes == ["source_dimensions_missing", "clamped"]
    assert body["scene"]["items"][0]["position"] == pytest.approx([4.7, 0.0, 2.0])


def test_apply_skips_unavailable_items(client, owner, db, source):
    template = _save(client, owner, source["scene"].id)
    target_venue, _ = make_venue(db, owner.org_id, shots=("aisle", "pelaminan"))
    target_event = orm_event(db, owner.org_id, target_venue)
    stand = db.get(type(source["stand"]), source["stand"].id)
    stand.status = "archived"
    db.query(PlacedItem).filter(PlacedItem.catalog_item_id == source["arch"].id).delete()
    db.delete(db.get(type(source["arch"]), source["arch"].id))
    db.commit()
    body = _apply(client, owner, template["id"], target_event.id).json()
    reasons = sorted(s["reason"] for s in body["fit_report"]["skipped"])
    assert reasons == ["item_archived", "item_archived", "item_unavailable", "item_unavailable"]
    assert body["fit_report"]["placed"] == 0 and body["scene"]["items"] == []


def test_apply_with_label_name_and_limits(client, owner, db, source):
    template = _save(client, owner, source["scene"].id)
    event = source["event"]  # already has option A
    body = _apply(client, owner, template["id"], event.id, label="D", name="Versi taman").json()
    assert body["scene"]["label"] == "D" and body["scene"]["name"] == "Versi taman"
    response = _apply(client, owner, template["id"], event.id, label="A")
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.label_taken"


def test_create_scene_from_template_endpoint(client, owner, db, source):
    template = _save(client, owner, source["scene"].id)
    response = client.post(f"{API}/events/{source['event'].id}/scenes", json={"from": "template",
                                                                             "template_id": template["id"]},
                           headers=owner.headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["label"] == "B" and body["fit_report"]["placed"] == 4 and body["fit_report"]["skipped"] == []
    assert body["fit_report"]["scale"] == {"sx": 1.0, "sz": 1.0}
    assert len(body["items"]) == 4
    db.expire_all()
    assert db.scalar(select(SceneVersion).where(SceneVersion.scene_id == body["id"])).source == "template"
    response = client.post(f"{API}/events/{source['event'].id}/scenes", json={"from": "template"},
                           headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.source_required"


def test_theme_unavailable_warning(client, owner, other_org, db):
    venue, _ = make_venue(db, owner.org_id, shots=())
    event = orm_event(db, owner.org_id, venue)
    org_theme = make_theme(db, owner.org_id)
    scene = orm_scene(db, event, theme_id=org_theme.id)
    db.commit()
    template = _save(client, owner, scene.id, tags=[])
    db.delete(db.get(type(org_theme), org_theme.id))
    db.commit()
    body = _apply(client, owner, template["id"], event.id).json()
    assert body["scene"]["theme_id"] is None
    assert [w["code"] for w in body["fit_report"]["warnings"]] == ["theme_unavailable"]


# ---------------------------------------------------------------------------------------------
# CRUD, roles, isolation
# ---------------------------------------------------------------------------------------------
def test_template_crud(client, owner, source):
    first = _save(client, owner, source["scene"].id, name="Merah Klasik", tags=["merah"])
    second = _save(client, owner, source["scene"].id, name="Putih Emas", description="elegan", tags=["putih"])
    page = client.get(f"{API}/templates", headers=owner.headers).json()
    assert page["total"] == 2 and [t["id"] for t in page["items"]] == [second["id"], first["id"]]
    assert "data" not in page["items"][0]
    def listed(**params):
        return [t["id"] for t in client.get(f"{API}/templates", params=params, headers=owner.headers).json()["items"]]

    assert listed(q="ELEGAN") == [second["id"]]
    assert listed(tag="Merah") == [first["id"]]
    detail = client.get(f"{API}/templates/{first['id']}", headers=owner.headers).json()
    assert detail["data"]["items"] and detail["name"] == "Merah Klasik"
    patched = client.patch(f"{API}/templates/{first['id']}", json={"name": "Merah Modern", "description": None,
                                                                     "tags": ["modern", "modern"]},
                           headers=owner.headers).json()
    assert patched["name"] == "Merah Modern" and patched["description"] is None and patched["tags"] == ["modern"]
    assert client.patch(f"{API}/templates/{first['id']}", json={"name": ""}, headers=owner.headers).status_code == 422
    assert client.delete(f"{API}/templates/{first['id']}", headers=owner.headers).status_code == 200
    response = client.get(f"{API}/templates/{first['id']}", headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "events.template_not_found"


def test_template_validation(client, owner, source):
    url = f"{API}/scenes/{source['scene'].id}/save-as-template"
    assert client.post(url, json={"name": ""}, headers=owner.headers).status_code == 422
    assert client.post(url, json={"name": "x", "tags": ["t"] * 21}, headers=owner.headers).status_code == 422
    assert client.post(url, json={"name": "x", "tags": ["x" * 41]}, headers=owner.headers).status_code == 422


def test_template_roles_and_isolation(client, owner, other_org, make_member, db, source):
    template = _save(client, owner, source["scene"].id)
    sales, crew = make_member("sales"), make_member("crew")
    for actor in (sales, crew):
        assert client.get(f"{API}/templates", headers=actor.headers).status_code == 200
        assert client.get(f"{API}/templates/{template['id']}", headers=actor.headers).status_code == 200
        assert client.post(f"{API}/scenes/{source['scene'].id}/save-as-template", json={"name": "x"},
                           headers=actor.headers).status_code == 403
        assert _apply(client, actor, template["id"], source["event"].id).status_code == 403
        response = client.patch(f"{API}/templates/{template['id']}", json={"name": "y"}, headers=actor.headers)
        assert response.status_code == 403
        assert client.delete(f"{API}/templates/{template['id']}", headers=actor.headers).status_code == 403
    designer = make_member("designer")
    assert _apply(client, designer, template["id"], source["event"].id).status_code == 201

    for method, path, kwargs in (("get", f"/templates/{template['id']}", {}),
                                 ("patch", f"/templates/{template['id']}", {"json": {"name": "x"}}),
                                 ("delete", f"/templates/{template['id']}", {})):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404 and response.json()["error"]["code"] == "events.template_not_found"
    assert client.get(f"{API}/templates", headers=other_org.headers).json()["total"] == 0
    # applying someone else's template, or my template to someone else's event, is 404
    their_venue, _ = make_venue(db, other_org.org_id, shots=())
    their_event = orm_event(db, other_org.org_id, their_venue)
    db.commit()
    assert _apply(client, other_org, template["id"], their_event.id).status_code == 404
    response = _apply(client, owner, template["id"], their_event.id)
    assert response.status_code == 404 and response.json()["error"]["code"] == "event.not_found"
    response = client.post(f"{API}/scenes/{source['scene'].id}/save-as-template", json={"name": "x"},
                           headers=other_org.headers)
    assert response.status_code == 404
