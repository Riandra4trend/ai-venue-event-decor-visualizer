"""B8 setup guide & checklist (DV-FR-63): areas with previews, human-readable positions (photo zones, calibrated
distance, primary marker offsets), BOM lines without prices, checklist updates and privacy-masked photos,
progress and accuracy, printable PDF, carry-over on regeneration, roles and cross-organization access."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest
from conftest import API, orm_scene
from test_quotes_support import (
    create_bom,
    jpeg,
    make_item,
    make_world,
    make_zone,
    pdf_text,
    place,
    store,
)

from app.core.config import reset_settings
from app.db.models import BillOfMaterials, ChecklistItem, GeneratedImage, SetupGuide, VenueMarker


@pytest.fixture
def world(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=300)
    aisle, pelaminan = w.photos["aisle"], w.photos["pelaminan"]
    store(aisle.image_key, jpeg((90, 90, 90)))
    store(pelaminan.image_key, jpeg((120, 60, 60)))
    make_zone(db, aisle, "aisle", bbox=[0.35, 0.5, 0.3, 0.5])
    make_zone(db, pelaminan, "pelaminan", bbox=[0.2, 0.3, 0.6, 0.4])
    db.add(VenueMarker(venue_id=w.venue.id, code=3, label="Pintu utama", position=[0.0, 1.5, 0.0],
                       rotation=[0.0, 0.0, 0.0, 1.0], mount="wall", is_primary=True))
    w.arch = make_item(db, owner.org_id, "Red Rose Arch", price=2_500_000)
    w.stand = make_item(db, owner.org_id, "Standing Bunga", category="flower_stand", price=400_000)
    w.centerpiece = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    w.gate = make_item(db, owner.org_id, "Gerbang Janur", category="gate", price=1_500_000)
    w.p_arch = place(db, w.scene, w.arch, photo=aisle, uv=(0.45, 0.92))
    w.p_stand = place(db, w.scene, w.stand, photo=aisle, uv=(0.38, 0.9), sort_order=1)
    w.p_center = place(db, w.scene, w.centerpiece, photo=pelaminan, uv=(0.7, 0.85))
    w.p_gate = place(db, w.scene, w.gate, position=[2.0, 0.0, 5.0], anchor="entrance")
    preview = GeneratedImage(org_id=owner.org_id, photo_id=aisle.id, scene_id=w.scene.id, kind="preview",
                             image_key=store(f"orgs/{owner.org_id}/previews/a/labeled.jpg", jpeg((200, 30, 30))),
                             width=320, height=240, label_applied=True)
    db.add(preview)
    db.flush()
    data = dict(w.scene.data)
    data["area_previews"] = {aisle.id: {"image_id": preview.id}}
    w.scene.data = data
    w.preview = preview
    db.commit()
    bom = create_bom(client, owner, w.event.id).json()
    client.post(f"{API}/boms/{bom['id']}/lines", json={"description": "Transport", "quantity": 1, "unit_price": 900_000},
                headers=owner.headers)
    w.bom = bom
    return w


def _create(client: Any, actor: Any, event_id: str, **body: Any) -> Any:
    return client.post(f"{API}/events/{event_id}/setup-guide", json=body or None, headers=actor.headers)


def _guide(client: Any, actor: Any, event_id: str, **headers: str) -> dict[str, Any]:
    response = client.get(f"{API}/events/{event_id}/setup-guide", headers={**actor.headers, **headers})
    assert response.status_code == 200, response.text
    return response.json()


def _area(guide: dict[str, Any], key_prefix: str, label: str) -> dict[str, Any]:
    return next(a for a in guide["areas"] if a["key"].startswith(key_prefix) and a["area_label"] == label)


def _item(guide: dict[str, Any], title: str) -> dict[str, Any]:
    """Checklist item by title: ``"Place X"`` = placement item of X, ``"X"`` = material (BOM line) item of X."""
    kind, name = ("placement", title[len("Place "):]) if title.startswith("Place ") else ("material", title)
    return next(c for a in guide["areas"] for c in a["checklist"] if c["title"] == name and c["kind"] == kind)


def test_setup_guide_areas_positions_and_checklist(client, db, owner, make_member, world):
    response = _create(client, owner, world.event.id)
    assert response.status_code == 201, response.text
    crew = make_member("crew")
    guide = _guide(client, crew, world.event.id, **{"Accept-Language": "en"})
    assert guide["scene_id"] == world.scene.id and guide["bom_id"] == world.bom["id"]
    assert guide["origin"]["frame"] == "marker" and guide["origin"]["marker_code"] == 3
    assert "primary marker 3 (Pintu utama)" in guide["origin"]["description_text"]

    assert [a["key"].split(":")[0] for a in guide["areas"]] == ["photo", "photo", "area", "area"]
    aisle = _area(guide, "photo", "aisle")
    assert aisle["name"] == "Aisle" and aisle["photo"]["preview_url"].startswith("/files/")
    assert aisle["photo"]["original_url"].startswith("/files/") and aisle["photo"]["preview_image_id"] == world.preview.id
    arch = next(i for i in aisle["items"] if i["name"] == "Red Rose Arch")
    assert arch["placements"][0]["position"] == {"en": "center, near the aisle start", "id": "tengah, dekat awal aisle"}
    stand = next(i for i in aisle["items"] if i["name"] == "Standing Bunga")
    assert stand["placements"][0]["position_text"] == "center-left, near the aisle start"
    assert stand["placements"][0]["uv"] == [0.38, 0.9]
    assert sorted(line["description"] for line in aisle["bom_lines"]) == ["Red Rose Arch", "Standing Bunga"]

    pelaminan = _area(guide, "photo", "pelaminan")
    assert pelaminan["photo"]["preview_url"] is None  # no selected preview for that photo
    center = pelaminan["items"][0]
    assert center["placements"][0]["position_text"] == "center-right, in the foreground"
    assert pelaminan["bom_lines"][0]["description"] == "Centerpiece" and pelaminan["bom_lines"][0]["quantity"] == 30

    entrance = _area(guide, "area", "entrance")
    gate = entrance["items"][0]["placements"][0]
    assert gate["position_text"] == "2 m to the right and 5 m in front of marker 3 (Pintu utama)"
    assert gate["position"]["id"] == "2 m ke kanan dan 5 m ke depan dari penanda 3 (Pintu utama)"
    assert gate["coords"]["frame"] == "marker" and gate["coords"]["right_m"] == 2.0 and gate["coords"]["forward_m"] == 5.0
    assert gate["coords"]["x"] == 2.0 and gate["coords"]["z"] == 5.0

    manual = _area(guide, "area", "manual")
    assert manual["name"] == "Additional items" and manual["bom_lines"][0]["description"] == "Transport"

    checklist = [c for a in guide["areas"] for c in a["checklist"]]
    kinds = sorted((c["kind"], c["title"]) for c in checklist)
    assert kinds == sorted([("placement", "Red Rose Arch"), ("placement", "Standing Bunga"),
                            ("placement", "Centerpiece"), ("placement", "Gerbang Janur"),
                            ("material", "Red Rose Arch"), ("material", "Standing Bunga"), ("material", "Centerpiece"),
                            ("material", "Gerbang Janur"), ("material", "Transport")])
    assert _item(guide, "Centerpiece")["quantity_planned"] == 30 and _item(guide, "Centerpiece")["unit_name"] == "pcs"
    assert _item(guide, "Place Red Rose Arch")["position"]["en"] == "center, near the aisle start"
    assert guide["progress"] == {"done": 0, "issue": 0, "todo": 9, "total": 9, "percent": 0}
    assert guide["accuracy"] == {"measured": 0, "within_10pct": 0, "mean_abs_pct_error": None}
    text = json.dumps(guide)
    assert "unit_price" not in text and "line_total" not in text and "_key" not in text  # crew-friendly, no keys


def test_checklist_updates_progress_and_accuracy(client, db, owner, make_member, world):
    _create(client, owner, world.event.id)
    guide = _guide(client, owner, world.event.id)
    crew = make_member("crew", full_name="Budi Kru")
    material = _item(guide, "Centerpiece")
    url = f"{API}/checklist-items/{material['id']}"
    response = client.patch(url, json={"status": "done", "quantity_actual": 28, "notes": "2 meja digabung"},
                            headers=crew.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item"]["status"] == "done" and body["item"]["checked_by_user_id"] == crew.user_id
    assert body["item"]["checked_by_name"] == "Budi Kru" and body["item"]["checked_at"]
    assert body["item"]["quantity_actual"] == 28 and body["item"]["notes"] == "2 meja digabung"
    assert body["progress"] == {"done": 1, "issue": 0, "todo": 8, "total": 9, "percent": 11}

    arch = _item(guide, "Place Red Rose Arch")
    body = client.patch(f"{API}/checklist-items/{arch['id']}", json={"status": "issue", "notes": "bunga layu"},
                        headers=crew.headers).json()
    assert body["item"]["status"] == "issue" and body["progress"]["issue"] == 1
    body = client.patch(f"{API}/checklist-items/{arch['id']}", json={"status": "todo"}, headers=crew.headers).json()
    assert body["item"]["checked_by_user_id"] is None and body["item"]["checked_at"] is None
    assert body["item"]["notes"] == "bunga layu"  # untouched fields stay
    body = client.patch(f"{API}/checklist-items/{arch['id']}", json={"notes": None, "quantity_actual": None},
                        headers=crew.headers).json()
    assert body["item"]["notes"] is None and body["item"]["status"] == "todo"

    stand = _item(guide, "Standing Bunga")
    client.patch(f"{API}/checklist-items/{stand['id']}", json={"quantity_actual": 1}, headers=crew.headers)
    accuracy = _guide(client, crew, world.event.id)["accuracy"]
    assert accuracy == {"measured": 2, "within_10pct": 2, "mean_abs_pct_error": 3.3}  # 2/30 → 6.7 %, 0 %

    for bad in ({"status": "finished"}, {"quantity_actual": -1}, {"color": "red"}, {"notes": "x" * 2001}):
        assert client.patch(url, json=bad, headers=crew.headers).status_code == 422


def test_checklist_photo_is_masked_stored_and_marks_done(client, db, owner, make_member, world, monkeypatch,
                                                        jpeg_bytes):
    import app.services.quotes.setup as setup_module
    from app.services.privacy import mask_people as real_mask
    from app.storage import get_storage

    _create(client, owner, world.event.id)
    guide = _guide(client, owner, world.event.id)
    crew = make_member("crew")
    calls: list[tuple[int, ...]] = []

    def recording_mask(rgb, **kwargs):
        calls.append(rgb.shape)
        return real_mask(rgb, **kwargs)

    monkeypatch.setattr(setup_module, "mask_people", recording_mask)
    item = _item(guide, "Place Standing Bunga")
    photo = np.full((480, 640, 3), 140, np.uint8)
    response = client.post(f"{API}/checklist-items/{item['id']}/photo",
                           files={"file": ("done.jpg", jpeg_bytes(photo), "image/jpeg")}, headers=crew.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert calls == [(480, 640, 3)]  # masked before storage
    assert body["item"]["status"] == "done" and body["item"]["photo_url"].startswith("/files/")
    assert body["item"]["checked_by_user_id"] == crew.user_id and body["progress"]["done"] == 1
    db.expire_all()
    key = db.get(ChecklistItem, item["id"]).photo_key
    assert key.startswith(f"orgs/{owner.org_id}/events/{world.event.id}/checklist/") and get_storage().get(key)[:3] == b"\xff\xd8\xff"
    assert client.get(body["item"]["photo_url"]).status_code == 200

    issue = _item(guide, "Place Red Rose Arch")
    client.patch(f"{API}/checklist-items/{issue['id']}", json={"status": "issue"}, headers=crew.headers)
    body = client.post(f"{API}/checklist-items/{issue['id']}/photo",
                       files={"file": ("issue.jpg", jpeg_bytes(photo), "image/jpeg")}, headers=crew.headers).json()
    assert body["item"]["status"] == "issue" and body["item"]["photo_url"]


def test_checklist_photo_validation_and_privacy_failure(client, db, owner, world, monkeypatch, jpeg_bytes):
    import app.services.quotes.setup as setup_module
    from app.core.errors import ProviderUnavailable
    from app.storage import get_storage

    _create(client, owner, world.event.id)
    item = _item(_guide(client, owner, world.event.id), "Place Standing Bunga")
    url = f"{API}/checklist-items/{item['id']}/photo"
    response = client.post(url, files={"file": ("x.txt", b"hello world, not an image", "text/plain")}, headers=owner.headers)
    assert response.status_code == 415 and response.json()["error"]["code"] == "image.unsupported_format"
    response = client.post(url, files={"file": ("x.jpg", b"", "image/jpeg")}, headers=owner.headers)
    assert response.status_code == 415 and response.json()["error"]["code"] == "image.empty"
    assert client.post(url, headers=owner.headers).status_code == 422

    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    reset_settings()
    response = client.post(url, files={"file": ("big.jpg", b"\xff\xd8\xff" + b"0" * (1024 * 1024 + 10), "image/jpeg")},
                           headers=owner.headers)
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    monkeypatch.setenv("MAX_UPLOAD_MB", "25")
    reset_settings()

    def unavailable(*_args, **_kwargs):
        raise ProviderUnavailable("privacy.unavailable")

    monkeypatch.setattr(setup_module, "mask_people", unavailable)
    response = client.post(url, files={"file": ("ok.jpg", jpeg_bytes(np.full((64, 64, 3), 99, np.uint8)), "image/jpeg")},
                           headers=owner.headers)
    assert response.status_code == 503 and response.json()["error"]["code"] == "privacy.unavailable"
    assert get_storage().list_keys(f"orgs/{owner.org_id}/events/{world.event.id}/checklist") == []
    db.expire_all()
    assert db.get(ChecklistItem, item["id"]).status == "todo"


def test_setup_guide_pdf(client, db, owner, make_member, world):
    _create(client, owner, world.event.id)
    guide = _guide(client, owner, world.event.id)
    crew = make_member("crew")
    client.patch(f"{API}/checklist-items/{_item(guide, 'Place Red Rose Arch')['id']}", json={"status": "done"},
                 headers=crew.headers)
    response = client.get(f"{API}/events/{world.event.id}/setup-guide/pdf", headers={**crew.headers,
                                                                                     "Accept-Language": "en"})
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    text = pdf_text(response.content)
    for expected in ("Setup guide", "Wedding Ayu & Budi", "Aisle", "Red Rose Arch", "center, near the aisle start",
                     "Items to place", "Materials", "[x]", "[ ]", "Page 1 of", "Transport",
                     "Progress: 1 done, 0 with issues, 8 to do (11%)"):
        assert expected in text, expected
    assert "Rp" not in text
    indonesian = client.get(f"{API}/events/{world.event.id}/setup-guide/pdf", headers=crew.headers)
    assert "Panduan setup" in pdf_text(indonesian.content) and "Halaman 1 dari" in pdf_text(indonesian.content)


def test_regenerating_carries_progress_over(client, db, owner, world):
    first = _create(client, owner, world.event.id).json()
    arch = _item(first, "Place Red Rose Arch")
    client.patch(f"{API}/checklist-items/{arch['id']}", json={"status": "done", "notes": "terpasang"},
                 headers=owner.headers)
    second = _create(client, owner, world.event.id).json()
    assert second["id"] != first["id"]
    carried = _item(second, "Place Red Rose Arch")
    assert carried["id"] != arch["id"] and carried["status"] == "done" and carried["notes"] == "terpasang"
    assert carried["checked_by_user_id"] == owner.user_id
    assert _guide(client, owner, world.event.id)["id"] == second["id"]
    assert _item(second, "Place Standing Bunga")["status"] == "todo"
    # the superseded guide is gone: its checklist can no longer be updated and nothing is counted twice
    stale = client.patch(f"{API}/checklist-items/{arch['id']}", json={"status": "issue"}, headers=owner.headers)
    assert stale.status_code == 404
    db.expire_all()
    assert db.query(SetupGuide).count() == 1
    assert db.query(ChecklistItem).filter(ChecklistItem.notes == "terpasang").count() == 1


def test_guide_creates_a_bom_when_needed_and_uses_explicit_options(client, db, owner):
    w = make_world(db, owner.org_id, approved=False)
    item = make_item(db, owner.org_id, "Lampu", category="lighting", price=100_000)
    place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    response = _create(client, owner, w.event.id)
    assert response.status_code == 409 and response.json()["error"]["code"] == "setup.no_approved_scene"
    response = client.get(f"{API}/events/{w.event.id}/setup-guide", headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "setup.not_found"
    guide = _create(client, owner, w.event.id, scene_id=w.scene.id).json()
    db.expire_all()
    bom = db.get(BillOfMaterials, guide["bom_id"])
    assert bom is not None and bom.scene_id == w.scene.id and bom.status == "draft"
    assert guide["origin"]["frame"] == "venue"
    assert "has no printed marker" in guide["origin"]["description"]["en"]
    other = orm_scene(db, make_world(db, owner.org_id).event, label="B")
    db.commit()
    response = _create(client, owner, w.event.id, scene_id=other.id)
    assert response.status_code == 422


@pytest.mark.parametrize(("role", "create", "read", "check"), [
    ("designer", 201, 200, 200), ("sales", 201, 200, 200), ("crew", 403, 200, 200),
])
def test_role_matrix(client, owner, make_member, world, role, create, read, check):
    _create(client, owner, world.event.id)
    member = make_member(role)
    assert _create(client, member, world.event.id).status_code == create
    response = client.get(f"{API}/events/{world.event.id}/setup-guide", headers=member.headers)
    assert response.status_code == read
    item = _item(response.json(), "Place Standing Bunga")
    assert client.patch(f"{API}/checklist-items/{item['id']}", json={"status": "done"},
                        headers=member.headers).status_code == check
    assert client.get(f"{API}/events/{world.event.id}/setup-guide/pdf", headers=member.headers).status_code == read


def test_cross_org_is_404(client, db, owner, other_org, world, jpeg_bytes):
    _create(client, owner, world.event.id)
    item = _item(_guide(client, owner, world.event.id), "Place Standing Bunga")
    for response in (
        client.get(f"{API}/events/{world.event.id}/setup-guide", headers=other_org.headers),
        client.get(f"{API}/events/{world.event.id}/setup-guide/pdf", headers=other_org.headers),
        _create(client, other_org, world.event.id),
    ):
        assert response.status_code == 404 and response.json()["error"]["code"] == "event.not_found"
    for response in (
        client.patch(f"{API}/checklist-items/{item['id']}", json={"status": "done"}, headers=other_org.headers),
        client.post(f"{API}/checklist-items/{item['id']}/photo",
                    files={"file": ("x.jpg", jpeg_bytes(np.full((64, 64, 3), 9, np.uint8)), "image/jpeg")},
                    headers=other_org.headers),
        client.patch(f"{API}/checklist-items/unknown", json={"status": "done"}, headers=owner.headers),
    ):
        assert response.status_code == 404 and response.json()["error"]["code"] == "setup.checklist_item_not_found"
    db.expire_all()
    assert db.query(SetupGuide).count() == 1


# ---------------------------------------------------------------------------------------------
# position units
# ---------------------------------------------------------------------------------------------
def _zone(label: str, bbox: list[float]):
    from app.services.quotes.positions import ZoneShape

    return ZoneShape(id=label, label=label, bbox=tuple(bbox))


def test_photo_positions_from_zones_and_depth():
    from app.services.quotes.positions import describe_photo_position

    zones = [_zone("aisle", [0.35, 0.5, 0.3, 0.5]), _zone("pelaminan", [0.2, 0.2, 0.6, 0.3]),
             _zone("pillar", [0.05, 0.1, 0.05, 0.6])]

    def en(u: float, v: float, **kw: Any) -> str:
        return describe_photo_position([u, v], zones=zones, camera=None, width=1000, height=750, **kw)[0]["en"]

    assert en(0.38, 0.9) == "center-left, near the aisle start"
    assert en(0.5, 0.75) == "center, midway along the aisle"
    assert en(0.6, 0.55) == "center-right, near the aisle end"
    assert en(0.5, 0.52) == "center, near the aisle end"
    assert en(0.5, 0.55, zone_id="pelaminan") == "center, on the pelaminan"
    assert en(0.5, 0.45) == "center, on the pelaminan"
    assert en(0.3, 0.6) == "center-left, near the aisle"  # 0.05 left of the aisle bbox
    assert en(0.5, 0.505) == "center, near the aisle end"
    assert en(0.13, 0.4) == "left, beside the pillar"
    assert en(0.9, 0.95) == "right, in the foreground"
    assert en(0.9, 0.65) == "right, mid-room"
    assert en(0.9, 0.53) == "right, toward the back"
    text, uv = describe_photo_position("garbage", zones=zones, camera=None, width=1000, height=750)
    assert text == {"en": "position not set", "id": "posisi belum ditentukan"} and uv is None
    assert describe_photo_position([2, -1], zones=[], camera=None, width=10, height=10)[1] == [1.0, 0.0]


def test_photo_position_distance_needs_a_calibrated_camera():
    from app.services.quotes.positions import describe_photo_position

    camera = {"f35_mm": 26, "horizon_v": 0.5, "camera_height_m": 1.5, "roll_deg": 0, "calibrated": True}
    text, _ = describe_photo_position([0.5, 0.75], zones=[], camera=camera, width=1000, height=750)
    # f = 1000·26/36 = 722.2 px; Z = f·h/(v − v_h) = 722.2·1.5/187.5 = 5.78 m → 6 m (0.5 m steps)
    assert text["en"] == "center, mid-room, about 6 m from where the photo was taken"
    assert text["id"] == "tengah, di bagian tengah ruangan, sekitar 6 m dari posisi pengambilan foto"
    uncalibrated, _ = describe_photo_position([0.5, 0.75], zones=[], camera={**camera, "calibrated": False},
                                              width=1000, height=750)
    assert "about" not in uncalibrated["en"]


def test_zone_masks_refine_containment(owner):
    from app.imaging.io import encode_png
    from app.services.quotes.positions import describe_photo_position, zone_shapes
    from app.storage import get_storage

    mask = np.zeros((100, 200), np.uint8)
    mask[:, :100] = 255  # only the left half of the bbox is aisle
    key = store("orgs/x/zones/mask.png", encode_png(mask), "image/png")

    class ZoneRow:
        id, label, bbox, mask_key = "z1", "aisle", [0.0, 0.0, 1.0, 1.0], key

    shapes = zone_shapes([ZoneRow()], get_storage(), (200, 100))
    assert shapes[0].mask is not None
    assert describe_photo_position([0.2, 0.9], zones=shapes, camera=None, width=200, height=100)[0]["en"] \
        == "center-left, near the aisle start"
    assert describe_photo_position([0.9, 0.9], zones=shapes, camera=None, width=200, height=100)[0]["en"] \
        == "right, near the aisle"  # outside the mask, inside the bbox
    broken = type("Z", (), {"id": "z2", "label": "aisle", "bbox": [0, 0, 1, 1], "mask_key": "orgs/x/missing.png"})()
    assert zone_shapes([broken], get_storage(), (200, 100))[0].mask is None


def test_marker_relative_positions():
    from app.services.quotes.positions import MarkerRef, describe_venue_position, rotate

    assert np.allclose(rotate((0.0, 1.0, 0.0, 0.0), (1.0, 0.0, 2.0)), (-1.0, 0.0, -2.0))
    facing = MarkerRef(code=1, label=None, position=(0.0, 1.5, 0.0), rotation=(0.0, 1.0, 0.0, 0.0), mount="wall")
    text, coords = describe_venue_position([2.0, 0.0, 5.0], facing)
    assert text == {"en": "2 m to the left and 5 m behind marker 1",
                    "id": "2 m ke kiri dan 5 m ke belakang dari penanda 1"}
    assert coords["right_m"] == -2.0 and coords["forward_m"] == -5.0 and coords["distance_m"] == 5.39
    offset = MarkerRef(code=2, label="Panggung", position=(1.0, 0.0, 1.0), rotation=(0.0, 0.0, 0.0, 1.0), mount="floor")
    text, coords = describe_venue_position([1.5, 0.0, 1.0], offset)
    assert coords["right_m"] == 0.5 and coords["forward_m"] == 0.0 and "Panggung" in text["id"]
    yaw90 = MarkerRef(code=4, label=None, position=(0.0, 1.0, 0.0),
                      rotation=(0.0, float(np.sin(np.pi / 4)), 0.0, float(np.cos(np.pi / 4))), mount="stand")
    _, coords = describe_venue_position([3.0, 0.0, 0.0], yaw90)
    assert coords["right_m"] == 0.0 and coords["forward_m"] == 3.0  # the marker faces +X
    text, coords = describe_venue_position([1.25, 0.0, -3.5], None)
    assert text == {"en": "x = 1.3 m, z = -3.5 m from the venue origin",
                    "id": "x = 1,3 m, z = -3,5 m dari titik nol venue"}
    assert coords["frame"] == "venue" and coords["right_m"] is None
    assert describe_venue_position("bad", None) == ({"en": "position not set", "id": "posisi belum ditentukan"}, None)
