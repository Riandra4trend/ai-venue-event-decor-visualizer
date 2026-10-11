"""AR package (ARCHITECTURE §4.17): GET /scenes/{id}/ar and GET /public/share/{token}/scenes/{scene_id}/ar."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from conftest import API, orm_venue
from test_ar_common import (
    add_scene,
    alignment_point,
    asset_for,
    catalog_item,
    marker,
    place,
    seed_scene,
    share_link,
    twin,
    variant_for,
    voter_for,
)

from app.core.timeutil import utcnow
from app.db.models import DesignBrief, VenueShare


def _scene_url(scene_id: str) -> str:
    return f"{API}/scenes/{scene_id}/ar"


def _public_url(token: str, scene_id: str) -> str:
    return f"{API}/public/share/{token}/scenes/{scene_id}/ar"


@pytest.fixture
def world(db: Any, owner: Any) -> dict[str, Any]:
    """A venue with markers/points/twin and a scene with a mix of items (committed)."""
    venue, event, scene = seed_scene(db, owner.org_id, status="client_visible")
    option_b = add_scene(db, event, "B", status="draft")
    archived = add_scene(db, event, "C", status="archived")
    deleted = add_scene(db, event, "D", status="client_visible", deleted_at=utcnow())
    primary = marker(db, venue, code=7, size_m=0.25, is_primary=True)
    secondary = marker(db, venue, code=3, size_m=0.2, is_primary=False, label="Stage marker", image=False)
    point = alignment_point(db, venue, "Aisle start", [0.0, 0.0, 15.0])
    twin(db, venue, meta={"units": "m", "up_axis": "Y", "bounds": {"min": [-15, 0, -20], "max": [15, 8, 20]}})

    arch = catalog_item(db, owner.org_id, name="Red Rose Arch", category="arch",
                        colors=[{"hex": "#B3001B", "name": "red"}],
                        dimensions={"width_m": 2.2, "height_m": 2.6, "depth_m": 0.6})
    asset_for(db, arch, usdz=True, real_size={"width_m": 2.4, "height_m": 2.7, "depth_m": 0.7})
    stand = catalog_item(db, owner.org_id, name="Standing Flower Putih", category="flower_stand")
    stand_asset = asset_for(db, stand, model_status="processing")
    white = variant_for(db, stand, name="Putih", color_hex="#FAFAFA", image=True)
    chandelier = catalog_item(db, owner.org_id, name="Crystal Chandelier", category="chandelier",
                              colors=[{"hex": "#D4AF37"}])
    concept = catalog_item(db, owner.org_id, name="Concept Gate", category="gate", is_concept=True)

    placed_arch = place(db, scene, arch, position=[0.0, 0.0, 12.0], locked=True, anchor="aisle_start")
    placed_stand = place(db, scene, stand, position=[1.2, 0.0, 12.0], variant_id=white.id)
    placed_chandelier = place(db, scene, chandelier, position=[0.0, 5.0, 0.0])
    placed_concept = place(db, scene, concept, position=[0.0, 0.0, 18.0])
    place(db, scene, arch, space="photo")  # photo-space placements are not AR items
    db.commit()
    return {
        "venue": venue, "event": event, "scene": scene, "option_b": option_b, "archived": archived,
        "deleted": deleted, "primary": primary, "secondary": secondary, "point": point, "arch": placed_arch,
        "stand": placed_stand, "stand_asset": stand_asset, "chandelier": placed_chandelier,
        "concept": placed_concept, "white": white,
    }


def test_vendor_package_contents(client: Any, owner: Any, world: dict[str, Any]) -> None:
    scene = world["scene"]
    response = client.get(_scene_url(scene.id), headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scene"] == {"id": scene.id, "label": "A", "name": "Option A", "status": "client_visible",
                             "revision": 0, "event_id": world["event"].id}
    # options: other live options (no archived, no deleted, not itself)
    assert [o["label"] for o in body["options"]] == ["B"]
    assert body["options"][0] == {"id": world["option_b"].id, "label": "B", "name": "Option B", "status": "draft"}
    assert body["venue"]["id"] == world["venue"].id
    assert body["venue"]["dimensions"]["width_m"] == 30.0
    assert body["can_edit"] is True and body["ws_path"] == f"/api/v1/ws/scenes/{scene.id}"

    # markers: primary first, target size = 1.6 × printed size, signed poster URL
    markers = body["markers"]
    assert [m["code"] for m in markers] == [7, 3]
    assert markers[0]["size_m"] == 0.25 and markers[0]["target_size_m"] == pytest.approx(0.4)
    assert markers[1]["target_size_m"] == pytest.approx(0.32)
    assert markers[0]["image_url"].startswith("/files/orgs/") and "sig=" in markers[0]["image_url"]
    assert markers[1]["image_url"] is None
    assert markers[0]["is_primary"] is True and markers[0]["label"] == "Main marker"
    assert body["alignment_points"] == [
        {"id": world["point"].id, "label": "Aisle start", "position": [0.0, 0.0, 15.0], "description": None}]
    assert body["twin"]["glb_url"].startswith("/files/") and body["twin"]["metadata"]["bounds"]["max"] == [15, 8, 20]

    items = {i["id"]: i for i in body["items"]}
    assert set(items) == {world["arch"].id, world["stand"].id, world["chandelier"].id, world["concept"].id}
    arch = items[world["arch"].id]
    assert arch["name"] == "Red Rose Arch" and arch["category"] == "arch" and arch["locked"] is True
    assert arch["position"] == [0.0, 0.0, 12.0] and arch["rotation"] == [0.0, 0.0, 0.0, 1.0]
    assert arch["real_size"] == {"width_m": 2.4, "height_m": 2.7, "depth_m": 0.7, "source": "asset"}
    assert "model.glb" in arch["glb_url"] and "model.usdz" in arch["usdz_url"]
    assert "cutout.png" in arch["cutout_url"] and arch["color_hex"] == "#B3001B" and arch["anchor"] == "aisle_start"
    stand = items[world["stand"].id]
    assert stand["glb_url"] is None and stand["usdz_url"] is None  # model still processing
    assert world["white"].image_key.split("/")[-1] in stand["cutout_url"]  # variant cut-out wins
    assert stand["color_hex"] == "#FAFAFA" and stand["variant_id"] == world["white"].id
    assert stand["real_size"] == {"width_m": 0.5, "height_m": 1.4, "depth_m": 0.5, "source": "default"}
    chandelier = items[world["chandelier"].id]
    assert chandelier["glb_url"] is None and chandelier["cutout_url"] is None and chandelier["color_hex"] == "#D4AF37"
    assert body["lighting_presets"]["day"] == {"ambient": 0.9, "sun": 1.0, "color": "#ffffff", "uplight_hex": None}
    assert body["lighting_presets"]["evening"]["uplight_hex"] is None
    assert body["lighting_preset"] == "evening"


def test_role_access_and_can_edit(client: Any, owner: Any, make_member: Any, world: dict[str, Any]) -> None:
    scene = world["scene"]
    for role, can_edit in (("designer", True), ("sales", False), ("crew", False)):
        actor = make_member(role)
        response = client.get(_scene_url(scene.id), headers=actor.headers)
        assert response.status_code == 200, (role, response.text)
        assert response.json()["can_edit"] is can_edit, role


def test_vendor_not_found_cases(client: Any, owner: Any, other_org: Any, db: Any, world: dict[str, Any]) -> None:
    scene = world["scene"]
    response = client.get(_scene_url(scene.id), headers=other_org.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "scene.not_found"
    assert client.get(_scene_url("f" * 32), headers=owner.headers).status_code == 404
    assert client.get(_scene_url(world["deleted"].id), headers=owner.headers).status_code == 404
    assert client.get(_scene_url(scene.id)).status_code == 401
    world["event"].deleted_at = utcnow()
    db.commit()
    assert client.get(_scene_url(scene.id), headers=owner.headers).status_code == 404


def test_lighting_from_brief_and_scene_preset(client: Any, owner: Any, db: Any, world: dict[str, Any]) -> None:
    scene = world["scene"]
    brief = DesignBrief(org_id=owner.org_id, structured={"lighting": {"uplight_hex": "#ffb347", "temperature": "warm"}})
    db.add(brief)
    db.flush()
    scene.brief_id = brief.id
    scene.data = {**scene.data, "lighting_preset": "day"}
    db.commit()
    body = client.get(_scene_url(scene.id), headers=owner.headers).json()
    assert body["lighting_presets"]["evening"] == {"ambient": 0.35, "sun": 0.2, "color": "#ffd8a8",
                                                   "uplight_hex": "#FFB347"}
    assert body["lighting_preset"] == "day"
    brief.structured = {"lighting": {"uplight_hex": "not-a-colour"}}
    db.commit()
    assert client.get(_scene_url(scene.id), headers=owner.headers).json()["lighting_presets"]["evening"][
        "uplight_hex"] is None


def test_twin_only_when_ready(client: Any, owner: Any, db: Any) -> None:
    venue, _event, scene = seed_scene(db, owner.org_id)
    twin(db, venue, status="processing")
    db.commit()
    body = client.get(_scene_url(scene.id), headers=owner.headers).json()
    assert body["twin"] is None and body["markers"] == [] and body["items"] == []


def test_revoked_venue_share_hides_venue_details(client: Any, owner: Any, other_org: Any, db: Any) -> None:
    """An event of org B at org A's shared venue: venue details disappear when the share is revoked."""
    venue = orm_venue(db, owner.org_id, dimensions={"width_m": 20.0, "length_m": 30.0})
    marker(db, venue, code=1)
    share = VenueShare(venue_id=venue.id, org_id=other_org.org_id, permission="use")
    db.add(share)
    _v, _event, scene = seed_scene(db, other_org.org_id, venue=venue)
    db.commit()
    body = client.get(_scene_url(scene.id), headers=other_org.headers).json()
    assert len(body["markers"]) == 1 and body["venue"]["dimensions"]["width_m"] == 20.0
    share.revoked_at = utcnow()
    db.commit()
    body = client.get(_scene_url(scene.id), headers=other_org.headers).json()
    assert body["markers"] == [] and body["venue"]["dimensions"] == {} and body["venue"]["frame_source"] == "none"
    assert body["venue"]["id"] == venue.id
    # the venue owner never sees org B's scene
    assert client.get(_scene_url(scene.id), headers=owner.headers).status_code == 404


def test_share_viewer_package(client: Any, db: Any, world: dict[str, Any]) -> None:
    scene, event = world["scene"], world["event"]
    visible_b = add_scene(db, event, "E", status="client_selected")
    link = share_link(db, event)
    db.commit()
    response = client.get(_public_url(link.token, scene.id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["can_edit"] is False
    assert [o["id"] for o in body["options"]] == [visible_b.id]  # draft / archived / deleted options hidden
    assert world["concept"].id not in {i["id"] for i in body["items"]}  # concept items stay internal
    assert len(body["items"]) == 3 and len(body["markers"]) == 2
    # voters see the same (read-only) package
    _voter, voter_token = voter_for(db, link)
    db.commit()
    assert client.get(_public_url(link.token, scene.id), headers={"X-Voter-Token": voter_token}).status_code == 200


def test_share_viewer_visibility_rules(client: Any, db: Any, world: dict[str, Any]) -> None:
    scene, event = world["scene"], world["event"]
    link = share_link(db, event)
    restricted = share_link(db, event, scene_ids=[world["option_b"].id])
    no_ar = share_link(db, event, permissions={"view_ar": False})
    expired = share_link(db, event, expires_in=timedelta(seconds=-5))
    revoked = share_link(db, event)
    revoked.revoked_at = utcnow()
    pinned = share_link(db, event, pin="1234")
    db.commit()
    # hidden statuses → 404
    for hidden in (world["option_b"], world["archived"], world["deleted"]):
        response = client.get(_public_url(link.token, hidden.id))
        assert response.status_code == 404 and response.json()["error"]["code"] == "scene.not_found"
    # not in the link's scene list → 404 (even if visible)
    assert client.get(_public_url(restricted.token, scene.id)).status_code == 404
    # another event's scene → 404
    _v, _e, foreign = seed_scene(db, event.org_id, status="client_visible")
    db.commit()
    assert client.get(_public_url(link.token, foreign.id)).status_code == 404
    response = client.get(_public_url(no_ar.token, scene.id))
    assert response.status_code == 403 and response.json()["error"]["code"] == "share.permission_denied"
    assert client.get(_public_url(expired.token, scene.id)).status_code == 410
    assert client.get(_public_url(revoked.token, scene.id)).status_code == 404
    response = client.get(_public_url(pinned.token, scene.id))
    assert response.status_code == 401 and response.json()["error"]["code"] == "share.pin_required"
    assert client.get(_public_url("x" * 40, scene.id)).status_code == 404


def test_option_switcher_lists_every_live_option(client: Any, owner: Any, db: Any) -> None:
    _venue, event, scene_a = seed_scene(db, owner.org_id)
    scene_b = add_scene(db, event, "B")
    scene_c = add_scene(db, event, "C", status="approved")
    db.commit()
    body = client.get(_scene_url(scene_b.id), headers=owner.headers).json()
    assert [o["id"] for o in body["options"]] == [scene_a.id, scene_c.id]


def test_openapi_documents_the_package(app: Any) -> None:
    spec = app.openapi()
    op = spec["paths"]["/api/v1/scenes/{scene_id}/ar"]["get"]
    assert op["operationId"] == "get_scene_ar_package" and op["tags"] == ["ar"]
    schema = spec["components"]["schemas"]["ArPackageOut"]
    assert {"scene", "options", "venue", "twin", "markers", "alignment_points", "items", "lighting_presets",
            "can_edit", "ws_path"} <= set(schema["properties"])
    item = spec["components"]["schemas"]["ArItemOut"]["properties"]
    assert {"glb_url", "usdz_url", "cutout_url", "color_hex", "real_size", "locked"} <= set(item)
