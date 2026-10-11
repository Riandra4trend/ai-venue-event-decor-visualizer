"""B6 options (scenes, DV-FR-50/92): creation (blank / theme / duplicate), labels A–F, detail payload, PATCH with
deep merge and revision conflicts, area preview validation, status pipeline and approval, roles, isolation."""

from __future__ import annotations

import pytest
from conftest import API, orm_event, orm_item, orm_scene
from sqlalchemy import select
from test_events_support import (
    make_brief,
    make_image,
    make_theme,
    make_venue,
    make_zone,
    place,
    scene_world,
)

from app.db.models import DesignBrief, Event, PlacedItem, Scene, SceneVersion


@pytest.fixture
def world(db, owner):
    return scene_world(db, owner.org_id)


def _new(client, actor, event_id, **fields):
    response = client.post(f"{API}/events/{event_id}/scenes", json=fields, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def _patch(client, actor, scene_id, **body):
    return client.patch(f"{API}/scenes/{scene_id}", json=body, headers=actor.headers)


# ---------------------------------------------------------------------------------------------
# creation & labels
# ---------------------------------------------------------------------------------------------
def test_blank_scene_defaults(client, owner, world):
    body = _new(client, owner, world["event"].id)
    assert body["label"] == "A" and body["name"] == "Opsi A" and body["status"] == "draft" and body["revision"] == 0
    assert body["data"]["palette"] == [] and body["data"]["lighting_preset"] == "evening"
    assert body["data"]["measurements"] == {"aisle_length_m": None, "ceiling_area_m2": None, "density": "medium"}
    assert body["items"] == [] and body["area_previews"] == [] and body["fit_report"] is None
    assert body["version"] == {"current_number": 0, "count": 0, "latest": None}
    assert body["next_statuses"] == ["internal_review", "client_visible", "archived"]
    english = client.post(f"{API}/events/{world['event'].id}/scenes", json={},
                          headers={**owner.headers, "Accept-Language": "en"}).json()
    assert english["label"] == "B" and english["name"] == "Option B"


def test_labels_a_to_f_and_limits(client, owner, world):
    event_id = world["event"].id
    labels = [_new(client, owner, event_id)["label"] for _ in range(6)]
    assert labels == ["A", "B", "C", "D", "E", "F"]
    response = client.post(f"{API}/events/{event_id}/scenes", json={}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.too_many_options"


def test_requested_label_and_reuse_after_delete(client, owner, world):
    event_id = world["event"].id
    c = _new(client, owner, event_id, label="c", name="Rustic")
    assert c["label"] == "C" and c["name"] == "Rustic"
    response = client.post(f"{API}/events/{event_id}/scenes", json={"label": "C"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.label_taken"
    assert client.post(f"{API}/events/{event_id}/scenes", json={"label": "G"}, headers=owner.headers).status_code == 422
    assert _new(client, owner, event_id)["label"] == "A"
    assert client.delete(f"{API}/scenes/{c['id']}", headers=owner.headers).status_code == 200
    assert _new(client, owner, event_id, label="C")["label"] == "C"


def test_scene_from_theme(client, owner, db, world):
    theme = make_theme(db, None)
    db.commit()
    body = _new(client, owner, world["event"].id, **{"from": "theme", "theme_id": theme.id})
    assert body["theme_id"] == theme.id and body["theme"]["name"] == "Romansa Merah" and body["name"] == "Romansa Merah"
    assert body["data"]["palette"] == ["#B3001B", "#FFFFFF"]
    assert body["data"]["elements"]["pelaminan"][0]["element"] == "flowers"
    assert body["data"]["lighting_preset"] == "day"
    assert body["version"]["count"] == 1 and body["version"]["latest"]["source"] == "auto"
    assert "Romansa Merah" in body["version"]["latest"]["message"]
    # inferred "from" when only theme_id is given; org themes of other orgs are invisible
    assert _new(client, owner, world["event"].id, theme_id=theme.id)["theme_id"] == theme.id


def test_theme_elements_are_normalized(client, owner, db, world):
    theme = make_theme(db, None, mood="evening", elements={
        "pelaminan": [{"element": "flowers", "params": {"density": "high"},
                       "notes_i18n": {"en": "Lush roses", "id": "Mawar lebat"}}, "junk"],
        "broken": "not-a-list",
    })
    db.commit()
    body = _new(client, owner, world["event"].id, theme_id=theme.id)
    assert body["data"]["elements"] == {"pelaminan": [{"element": "flowers", "params": {"density": "high"},
                                                       "catalog_item_ids": [], "notes": "Mawar lebat"}]}
    assert body["data"]["lighting_preset"] == "evening"


def test_scene_from_seeded_preset(client, owner, db, world):
    from app.db.models import Theme

    preset = db.scalar(select(Theme).where(Theme.org_id.is_(None), Theme.is_preset.is_(True)).limit(1))
    if preset is None:
        pytest.skip("no theme presets seeded (B3 not installed)")
    body = _new(client, owner, world["event"].id, **{"from": "theme", "theme_id": preset.id})
    assert body["theme_id"] == preset.id and body["data"]["palette"]
    assert all(color.startswith("#") and len(color) == 7 for color in body["data"]["palette"])


def test_theme_of_other_org_is_404(client, owner, other_org, db, world):
    foreign = make_theme(db, other_org.org_id)
    own = make_theme(db, owner.org_id, name={"en": "Ours", "id": "Milik kami"})
    db.commit()
    response = client.post(f"{API}/events/{world['event'].id}/scenes", json={"from": "theme", "theme_id": foreign.id},
                           headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "events.theme_not_found"
    assert _new(client, owner, world["event"].id, theme_id=own.id)["name"] == "Milik kami"
    response = client.post(f"{API}/events/{world['event'].id}/scenes", json={"from": "theme"}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.source_required"


def test_duplicate_scene_copies_data_brief_and_items(client, owner, db, world):
    event, item, photos = world["event"], world["item"], world["photos"]
    brief = make_brief(db, owner.org_id, event_id=event.id)
    source = orm_scene(db, event, label="A", name="Merah", brief_id=brief.id, theme_id=None)
    source.data = {**source.data, "palette": ["#B3001B"], "notes": "VIP"}
    place(db, source, item, position=[1.0, 0.0, 2.0], quantity=3, locked=True, notes="center")
    place(db, source, item, space="photo", photo_id=photos[0].id, position=[0.5, 0.8], rotation=[10.0],
          scale=[1.2, 1.2, 1.2])
    db.commit()

    body = _new(client, owner, event.id, **{"from": "duplicate", "duplicate_of": source.id})
    assert body["label"] == "B" and body["name"] == "Merah (salinan)" and body["data"]["notes"] == "VIP"
    assert body["data"]["palette"] == ["#B3001B"] and len(body["items"]) == 2
    assert {i["id"] for i in body["items"]}.isdisjoint({i.id for i in db.scalars(select(PlacedItem).where(
        PlacedItem.scene_id == source.id)).all()})
    assert body["items"][0]["locked"] is True and body["items"][0]["quantity"] == 3
    assert body["brief_id"] and body["brief_id"] != brief.id and body["brief"]["title"] == "Red Romance"
    assert db.get(DesignBrief, body["brief_id"]).scene_id == body["id"]
    assert body["version"]["latest"]["message"] == "Diduplikasi dari opsi A"

    again = client.post(f"{API}/scenes/{source.id}/duplicate", json={"name": "Merah 2"}, headers=owner.headers)
    assert again.status_code == 201 and again.json()["label"] == "C" and again.json()["name"] == "Merah 2"
    plain = client.post(f"{API}/scenes/{source.id}/duplicate", headers=owner.headers)
    assert plain.status_code == 201 and plain.json()["label"] == "D"


def test_duplicate_of_another_event_is_rejected(client, owner, db, world):
    other_event = orm_event(db, owner.org_id, world["venue"])
    foreign_scene = orm_scene(db, other_event)
    db.commit()
    response = client.post(f"{API}/events/{world['event'].id}/scenes",
                           json={"from": "duplicate", "duplicate_of": foreign_scene.id}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.duplicate_other_event"


def test_list_event_scenes(client, owner, world):
    a = _new(client, owner, world["event"].id, name="Merah")
    _new(client, owner, world["event"].id, name="Putih")
    page = client.get(f"{API}/events/{world['event'].id}/scenes", headers=owner.headers).json()
    assert page["total"] == 2 and [s["label"] for s in page["items"]] == ["A", "B"]
    assert page["items"][0]["id"] == a["id"] and page["items"][0]["thumbnail_url"] is None


# ---------------------------------------------------------------------------------------------
# GET detail
# ---------------------------------------------------------------------------------------------
def test_get_scene_resolves_area_previews(client, owner, db, world):
    event, photos = world["event"], world["photos"]
    scene = orm_scene(db, event)
    selected = make_image(db, owner.org_id, photos[2], scene)
    gone = make_image(db, owner.org_id, photos[3], scene, deleted=True)
    scene.data = {**scene.data, "area_previews": {
        photos[2].id: {"image_id": selected.id, "set_at": "2026-10-01T00:00:00Z", "set_by": owner.user_id},
        photos[3].id: {"image_id": gone.id, "set_at": None, "set_by": None},
    }}
    db.commit()
    body = client.get(f"{API}/scenes/{scene.id}", headers=owner.headers).json()
    # area order follows the wedding shot list: entrance, aisle, pelaminan, …, ceiling
    assert [p["shot_type"] for p in body["area_previews"]] == ["pelaminan", "ceiling"]
    ok, missing = body["area_previews"]
    assert ok["available"] is True and ok["image_id"] == selected.id and ok["kind"] == "preview"
    assert ok["image_url"].startswith(f"/files/orgs/{owner.org_id}/previews/{selected.id}/image.jpg")
    assert ok["thumb_url"].startswith("/files/") and ok["photo_url"].startswith("/files/")
    assert ok["set_by"] == owner.user_id
    assert missing["available"] is False and missing["image_url"] is None and missing["photo_url"]
    assert "clean" not in str(body)


def test_get_scene_of_deleted_event_is_404(client, owner, db, world):
    scene = orm_scene(db, world["event"])
    from app.core.timeutil import utcnow

    world["event"].deleted_at = utcnow()
    db.add(world["event"])
    db.commit()
    assert client.get(f"{API}/scenes/{scene.id}", headers=owner.headers).status_code == 404


# ---------------------------------------------------------------------------------------------
# PATCH: deep merge, revisions, validation
# ---------------------------------------------------------------------------------------------
def test_patch_deep_merges_scene_data(client, owner, db, world):
    created = _new(client, owner, world["event"].id)
    response = _patch(client, owner, created["id"], base_revision=0, name="Merah Jawa", data={
        "palette": ["b3001b", "#fff", "#B3001B"],
        "elements": {"pelaminan": [{"element": "flowers", "params": {"density": "high"}}],
                     "aisle": [{"element": "aisle_runner"}]},
        "measurements": {"aisle_length_m": 12.5},
        "lighting_preset": "day",
        "notes": "catatan",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] == 1 and body["name"] == "Merah Jawa"
    assert body["data"]["palette"] == ["#B3001B", "#FFFFFF"]
    assert set(body["data"]["elements"]) == {"pelaminan", "aisle"}
    assert body["data"]["measurements"] == {"aisle_length_m": 12.5, "ceiling_area_m2": None, "density": "medium"}

    response = _patch(client, owner, created["id"], base_revision=1, data={
        "elements": {"aisle": None, "ceiling": [{"element": "ceiling_drapery", "notes": "putih"}]},
        "measurements": {"density": "high"},
    })
    body = response.json()
    assert body["revision"] == 2 and set(body["data"]["elements"]) == {"pelaminan", "ceiling"}
    assert body["data"]["elements"]["pelaminan"][0]["params"] == {"density": "high"}
    assert body["data"]["measurements"] == {"aisle_length_m": 12.5, "ceiling_area_m2": None, "density": "high"}
    assert body["data"]["palette"] == ["#B3001B", "#FFFFFF"] and body["data"]["notes"] == "catatan"
    # a no-op patch keeps the revision
    assert _patch(client, owner, created["id"], base_revision=2, name="Merah Jawa").json()["revision"] == 2


def test_patch_revision_conflict_returns_current_scene(client, owner, world):
    created = _new(client, owner, world["event"].id)
    assert _patch(client, owner, created["id"], base_revision=0, name="v1").status_code == 200
    response = _patch(client, owner, created["id"], base_revision=0, name="stale")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "scene.revision_conflict"
    assert error["details"]["revision"] == 1 and error["details"]["scene"]["name"] == "v1"
    assert error["details"]["scene"]["id"] == created["id"] and "items" in error["details"]["scene"]
    assert _patch(client, owner, created["id"], name="x").status_code == 422  # base_revision is required


@pytest.mark.parametrize(
    "data",
    [{"unknown": 1}, {"palette": ["red"]}, {"lighting_preset": "night"}, {"elements": {"aisle": [{"element": "x"}]}},
     {"measurements": {"aisle_length_m": -1}}, {"measurements": {"density": "max"}}, {"palette": ["#000000"] * 13},
     {"recolors": {"p": [{"zone_id": "z", "hex": "#fff", "strength": 2}]}}],
)
def test_patch_rejects_invalid_data(client, owner, world, data):
    created = _new(client, owner, world["event"].id)
    response = _patch(client, owner, created["id"], base_revision=0, data=data)
    assert response.status_code == 422, response.text


def test_patch_theme_and_brief(client, owner, other_org, db, world):
    theme = make_theme(db, None)
    brief = make_brief(db, owner.org_id)
    foreign_brief = make_brief(db, other_org.org_id)
    db.commit()
    created = _new(client, owner, world["event"].id)
    body = _patch(client, owner, created["id"], base_revision=0, theme_id=theme.id, brief_id=brief.id).json()
    assert body["theme"]["id"] == theme.id and body["brief"]["id"] == brief.id
    assert body["brief"]["palette"] == ["#B3001B"]
    response = _patch(client, owner, created["id"], base_revision=1, brief_id=foreign_brief.id)
    assert response.status_code == 404 and response.json()["error"]["code"] == "events.brief_not_found"
    body = _patch(client, owner, created["id"], base_revision=1, theme_id=None, brief_id=None).json()
    assert body["theme_id"] is None and body["brief_id"] is None and body["revision"] == 2


def test_area_preview_selection_validation(client, owner, other_org, db, world):
    event, photos = world["event"], world["photos"]
    created = _new(client, owner, event.id)
    scene = db.get(Scene, created["id"])
    good = make_image(db, owner.org_id, photos[0], scene)
    recolor = make_image(db, owner.org_id, photos[0], None, kind="recolor", generation=False)
    other_photo_image = make_image(db, owner.org_id, photos[1], scene)
    deleted = make_image(db, owner.org_id, photos[0], scene, deleted=True)
    odd_kind = make_image(db, owner.org_id, photos[0], scene, kind="upscale")
    foreign_venue, foreign_photos = make_venue(db, other_org.org_id)
    foreign_image = make_image(db, other_org.org_id, foreign_photos[0], None)
    my_other_venue, my_other_photos = make_venue(db, owner.org_id, name="Other")
    other_venue_image = make_image(db, owner.org_id, my_other_photos[0], None)
    db.commit()

    def select_preview(photo_id, value, revision):
        return _patch(client, owner, created["id"], base_revision=revision, data={"area_previews": {photo_id: value}})

    response = select_preview(photos[0].id, {"image_id": good.id}, 0)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["area_previews"][photos[0].id]["image_id"] == good.id
    assert body["data"]["area_previews"][photos[0].id]["set_by"] == owner.user_id
    assert body["area_previews"][0]["available"] is True
    assert select_preview(photos[0].id, recolor.id, 1).status_code == 200  # plain id, recolor kind

    for photo_id, image_id, reason in (
        (photos[0].id, other_photo_image.id, "photo_mismatch"),
        (photos[0].id, deleted.id, "image"),
        (photos[0].id, odd_kind.id, "kind"),
        (photos[0].id, foreign_image.id, "image"),
        (photos[0].id, "0" * 32, "image"),
        (foreign_photos[0].id, foreign_image.id, "photo"),
        (my_other_photos[0].id, other_venue_image.id, "photo"),
    ):
        response = select_preview(photo_id, image_id, 2)
        assert response.status_code == 422, (reason, response.text)
        error = response.json()["error"]
        assert error["code"] == "events.preview_invalid" and error["details"]["reason"] == reason

    response = select_preview(photos[0].id, None, 2)
    assert response.status_code == 200 and response.json()["data"]["area_previews"] == {}


def test_recolors_validation(client, owner, db, world):
    photos = world["photos"]
    zone = make_zone(db, photos[0], "carpet")
    other_zone = make_zone(db, photos[1], "wall")
    db.commit()
    created = _new(client, owner, world["event"].id)
    ok = _patch(client, owner, created["id"], base_revision=0,
                data={"recolors": {photos[0].id: [{"zone_id": zone.id, "hex": "#fff"}]}})
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["recolors"] == {photos[0].id: [{"zone_id": zone.id, "hex": "#FFFFFF", "strength": 1.0}]}
    bad = _patch(client, owner, created["id"], base_revision=1,
                 data={"recolors": {photos[0].id: [{"zone_id": other_zone.id, "hex": "#fff"}]}})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "events.invalid_scene_data"
    removed = _patch(client, owner, created["id"], base_revision=1, data={"recolors": {photos[0].id: None}})
    assert removed.json()["data"]["recolors"] == {}


# ---------------------------------------------------------------------------------------------
# status pipeline & approval
# ---------------------------------------------------------------------------------------------
def _status(client, actor, scene_id, status, **extra):
    return client.post(f"{API}/scenes/{scene_id}/status", json={"status": status, **extra}, headers=actor.headers)


def test_status_pipeline_versions_and_approval(client, owner, db, world):
    event = world["event"]
    a = _new(client, owner, event.id)
    b = _new(client, owner, event.id)
    assert _status(client, owner, a["id"], "internal_review").json()["version"] is None
    shared = _status(client, owner, a["id"], "client_visible").json()
    assert shared["scene"]["status"] == "client_visible" and shared["version"]["message"] == "Dibagikan ke klien"
    assert shared["version"]["source"] == "auto"
    assert _status(client, owner, a["id"], "client_selected").status_code == 200
    approved = _status(client, owner, a["id"], "approved").json()
    assert approved["scene"]["status"] == "approved" and approved["scene"]["is_approved"] is True
    assert approved["event"] == {"id": event.id, "status": "approved", "approved_scene_id": a["id"]}
    assert approved["version"]["message"] == "Disetujui"
    db.expire_all()
    snapshot = db.scalar(select(SceneVersion).where(SceneVersion.id == approved["version"]["id"])).snapshot
    assert snapshot["scene"]["status"] == "approved"

    # approving B demotes A to client_visible
    assert _status(client, owner, b["id"], "client_visible").status_code == 200
    response = client.post(f"{API}/events/{event.id}/approve", json={"scene_id": b["id"]}, headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["demoted_scene_ids"] == [a["id"]] and body["event"]["approved_scene_id"] == b["id"]
    assert client.get(f"{API}/scenes/{a['id']}", headers=owner.headers).json()["status"] == "client_visible"

    # the approved option cannot be deleted; withdrawing the approval clears event.approved_scene_id
    response = client.delete(f"{API}/scenes/{b['id']}", headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.scene_approved"
    withdrawn = _status(client, owner, b["id"], "client_visible").json()
    assert withdrawn["event"]["approved_scene_id"] is None and withdrawn["event"]["status"] == "approved"


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        (["approved"], False),
        (["client_selected"], False),
        (["internal_review", "draft", "client_visible", "draft"], True),
        (["archived", "draft"], True),
        (["archived", "client_visible"], False),
        (["client_visible", "approved", "archived"], True),
        (["client_visible", "client_selected", "internal_review"], False),
    ],
)
def test_scene_transitions(client, owner, world, path, ok):
    created = _new(client, owner, world["event"].id)
    responses = [_status(client, owner, created["id"], s) for s in path]
    if ok:
        assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    else:
        assert all(r.status_code == 200 for r in responses[:-1])
        assert responses[-1].status_code == 409
        assert responses[-1].json()["error"]["code"] == "events.invalid_scene_transition"


def test_archiving_the_approved_scene_clears_the_event(client, owner, world, db):
    created = _new(client, owner, world["event"].id)
    _status(client, owner, created["id"], "client_visible")
    _status(client, owner, created["id"], "approved")
    body = _status(client, owner, created["id"], "archived").json()
    assert body["event"]["approved_scene_id"] is None
    assert client.delete(f"{API}/scenes/{created['id']}", headers=owner.headers).status_code == 200


def test_approval_keeps_later_event_status(client, owner, db, world):
    event = world["event"]
    event_row = db.get(Event, event.id)
    event_row.status = "booked"
    db.commit()
    created = _new(client, owner, event.id)
    _status(client, owner, created["id"], "client_visible")
    body = _status(client, owner, created["id"], "approved").json()
    assert body["event"]["status"] == "booked" and body["event"]["approved_scene_id"] == created["id"]


def test_status_with_stale_base_revision(client, owner, world):
    created = _new(client, owner, world["event"].id)
    _patch(client, owner, created["id"], base_revision=0, name="x")
    response = _status(client, owner, created["id"], "internal_review", base_revision=0)
    assert response.status_code == 409 and response.json()["error"]["code"] == "scene.revision_conflict"
    assert _status(client, owner, created["id"], "internal_review", base_revision=1).status_code == 200


def test_approve_endpoint_validates_scene(client, owner, db, world):
    other_event = orm_event(db, owner.org_id, world["venue"])
    foreign = orm_scene(db, other_event)
    db.commit()
    response = client.post(f"{API}/events/{world['event'].id}/approve", json={"scene_id": foreign.id},
                           headers=owner.headers)
    assert response.status_code == 404
    draft = _new(client, owner, world["event"].id)
    response = client.post(f"{API}/events/{world['event'].id}/approve", json={"scene_id": draft["id"]},
                           headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.invalid_scene_transition"


# ---------------------------------------------------------------------------------------------
# roles & isolation
# ---------------------------------------------------------------------------------------------
def test_scene_roles(client, owner, make_member, world):
    created = _new(client, owner, world["event"].id)
    sales, crew, designer = make_member("sales"), make_member("crew"), make_member("designer")
    event_id = world["event"].id
    for actor in (sales, crew):
        assert client.post(f"{API}/events/{event_id}/scenes", json={}, headers=actor.headers).status_code == 403
        assert _patch(client, actor, created["id"], base_revision=0, name="x").status_code == 403
        assert _status(client, actor, created["id"], "internal_review").status_code == 403
        assert client.delete(f"{API}/scenes/{created['id']}", headers=actor.headers).status_code == 403
        assert client.post(f"{API}/scenes/{created['id']}/duplicate", headers=actor.headers).status_code == 403
        assert client.post(f"{API}/events/{event_id}/approve", json={"scene_id": created["id"]},
                           headers=actor.headers).status_code == 403
        assert client.get(f"{API}/scenes/{created['id']}", headers=actor.headers).status_code == 200
        assert client.get(f"{API}/events/{event_id}/scenes", headers=actor.headers).status_code == 200
    assert _new(client, designer, event_id)["created_by"] == designer.user_id
    assert _status(client, designer, created["id"], "client_visible").status_code == 200
    assert _status(client, designer, created["id"], "approved").status_code == 200


def test_cross_org_scenes_are_404(client, owner, other_org, world):
    created = _new(client, owner, world["event"].id)
    for method, path, kwargs in (
        ("get", f"/scenes/{created['id']}", {}),
        ("patch", f"/scenes/{created['id']}", {"json": {"base_revision": 0, "name": "x"}}),
        ("delete", f"/scenes/{created['id']}", {}),
        ("post", f"/scenes/{created['id']}/duplicate", {}),
        ("post", f"/scenes/{created['id']}/status", {"json": {"status": "archived"}}),
        ("get", f"/events/{world['event'].id}/scenes", {}),
        ("post", f"/events/{world['event'].id}/scenes", {"json": {}}),
        ("post", f"/events/{world['event'].id}/approve", {"json": {"scene_id": created["id"]}}),
    ):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404, (method, path, response.text)


def test_malformed_stored_data_does_not_break_payloads(client, owner, db, world):
    """Scene.data / item vectors written by other packages may be malformed; reads must still work."""
    scene = orm_scene(db, world["event"])
    scene.data = {**scene.data, "palette": ["#B3001B", 5], "elements": {"x": "bad", "y": [1, {"element": "flowers"}]},
                  "recolors": {"p": [{"zone_id": "z", "hex": "#FFFFFF", "strength": "strong"}, "junk"]},
                  "area_previews": {"p": "not-a-dict"}, "measurements": {"aisle_length_m": "long"}}
    place(db, scene, world["item"], position=[1, "a", None], scale=[1, 1, 1])
    db.commit()
    response = client.get(f"{API}/scenes/{scene.id}", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["palette"] == ["#B3001B"] and body["data"]["elements"] == {"y": [
        {"element": "flowers", "params": {}, "catalog_item_ids": [], "notes": ""}]}
    assert body["data"]["recolors"] == {"p": [{"zone_id": "z", "hex": "#FFFFFF", "strength": 1.0}]}
    assert body["data"]["area_previews"] == {"p": {"image_id": "not-a-dict", "set_at": None, "set_by": None}}
    assert body["data"]["measurements"]["aisle_length_m"] is None
    assert body["items"][0]["position"] == [1.0, 0.0, 0.0]
    template = client.post(f"{API}/scenes/{scene.id}/save-as-template", json={"name": "T"}, headers=owner.headers)
    assert template.status_code == 201 and template.json()["data"]["items"][0]["rel_position"][1] == 0.0


def test_scene_items_survive_in_detail(client, owner, db, world):
    scene = orm_scene(db, world["event"])
    concept = orm_item(db, owner.org_id, name="Concept Arch", is_concept=True)
    place(db, scene, concept, position=[0.0, 0.0, 1.0])
    db.commit()
    body = client.get(f"{API}/scenes/{scene.id}", headers=owner.headers).json()
    assert body["items"][0]["is_concept"] is True and body["items"][0]["name"] == "Concept Arch"
