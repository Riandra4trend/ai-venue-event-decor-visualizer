"""Preview pipeline API (B5): create/poll via eager jobs, validation, safety, permissions, cross-org isolation,
image lifecycle (in-use conflicts, ratings, export)."""

from __future__ import annotations

import io
import json
from typing import Any

import cv2
import numpy as np
import pytest

from conftest import API, orm_venue
from test_previews_support import (
    RED_BRIEF,
    fetch_file,
    jpeg_roundtrip,
    make_brief,
    make_cutout_item,
    make_scene,
    mask_b64,
    read_storage_image,
    stored_photo,
    venue_photo,
)


def _setup(db: Any, owner: Any, **kw: Any) -> dict[str, Any]:
    data = venue_photo(db, owner.org_id, **kw)
    data["brief"] = make_brief(db, owner.org_id)
    db.commit()
    return data


def _post(client: Any, actor: Any, body: dict[str, Any]) -> Any:
    return client.post(f"{API}/previews", json=body, headers=actor.headers)


# ---------------------------------------------------------------------------------------------
# happy paths
# ---------------------------------------------------------------------------------------------
def test_create_preview_catalog_runs_job_and_returns_labeled_images(client: Any, db: Any, owner: Any) -> None:
    from app.imaging.label import read_provenance

    s = _setup(db, owner)
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id, "variations": 2, "seed": 42})
    assert resp.status_code == 202, resp.text
    body = resp.json()
    gen, job = body["generation"], body["job"]
    assert job["status"] == "succeeded" and job["type"] == "preview.generate"
    assert gen["status"] == "succeeded" and gen["mode"] == "catalog" and gen["provider"] == "compositor"
    assert len(gen["images"]) == 2 and gen["seed"] == 42
    labels = {s["zones"]["aisle"].id, s["zones"]["table"].id}
    assert labels <= set(gen["zone_ids"])
    timing = gen["timing"]
    assert {"queued_ms", "run_ms", "per_variation_ms"} <= set(timing) and len(timing["per_variation_ms"]) == 2
    assert gen["prompts"]["source"] == "template" and "people" in gen["prompts"]["negative_prompt"]
    for i, image in enumerate(gen["images"]):
        assert image["variation_index"] == i and image["kind"] == "preview" and image["label"] == "AI preview"
        assert image["url"].startswith("/files/") and image["thumb_url"].startswith("/files/")
        assert image["structure"]["passed"] is True and image["structure"]["attempts"] == 1
        assert image["width"] == 640 and image["height"] == 480
        data = fetch_file(client, image["url"])
        prov = read_provenance(data)
        assert prov and prov["digital_source_type"].endswith("trainedAlgorithmicMedia") and prov["label"] == "AI preview"
    assert gen["images"][0]["seed"] != gen["images"][1]["seed"]
    # the unlabeled copy is never exposed
    dumped = json.dumps(body)
    assert "clean" not in dumped and "image_key" not in dumped and "mask_key" not in dumped
    polled = client.get(f"{API}/previews/{gen['id']}", headers=owner.headers)
    assert polled.status_code == 200 and [i["id"] for i in polled.json()["images"]] == [i["id"] for i in gen["images"]]


def test_preview_variations_differ_and_seed_is_deterministic(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.preview import GeneratedImage

    s = _setup(db, owner)
    first = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id, "variations": 2, "seed": 7}).json()
    second = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id, "variations": 1, "seed": 7}).json()
    db.expire_all()
    a0 = db.get(GeneratedImage, first["generation"]["images"][0]["id"])
    a1 = db.get(GeneratedImage, first["generation"]["images"][1]["id"])
    b0 = db.get(GeneratedImage, second["generation"]["images"][0]["id"])
    img_a0, img_a1, img_b0 = (read_storage_image(i.clean_key) for i in (a0, a1, b0))
    assert np.abs(img_a0.astype(int) - img_b0.astype(int)).mean() < 0.5  # same seed → same picture (JPEG noise only)
    assert np.abs(img_a0.astype(int) - img_a1.astype(int)).mean() > 2.0  # variations differ


def test_region_edit_changes_only_the_region(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.preview import GeneratedImage

    s = _setup(db, owner)
    region = np.zeros((480, 640), np.uint8)
    region[330:480, 0:250] = 255
    region &= s["masks"]["carpet"]
    resp = _post(client, owner, {"photo_id": s["photo"].id, "mode": "region_edit", "seed": 3,
                                 "region": {"mask_png_b64": mask_b64(region), "instruction": "jadikan karpet putih"}})
    assert resp.status_code == 202, resp.text
    gen = resp.json()["generation"]
    assert gen["status"] == "succeeded" and gen["mode"] == "region_edit"
    assert gen["region"] == {"zone_id": None, "has_mask": True, "instruction": "jadikan karpet putih", "action": "recolor"}
    image = gen["images"][0]
    assert image["kind"] == "region_edit" and image["structure"]["passed"] is True
    db.expire_all()
    clean = read_storage_image(db.get(GeneratedImage, image["id"]).clean_key).astype(int)
    original = stored_photo(s["photo"]).astype(int)
    baseline = np.abs(jpeg_roundtrip(original.astype(np.uint8)).astype(int) - original)
    outside = cv2.dilate(region, np.ones((25, 25), np.uint8)) == 0
    assert np.abs(clean - original)[outside].mean() <= baseline[outside].mean() + 0.3  # JPEG noise only
    inside = region > 0
    assert clean[inside].mean() > original[inside].mean() + 40  # the carpet became light


def test_region_edit_with_zone_and_catalog_arch(client: Any, db: Any, owner: Any) -> None:
    s = _setup(db, owner)
    arch = make_cutout_item(db, owner.org_id, "arch", name="Red Rose Arch")
    brief = make_brief(db, owner.org_id, {**RED_BRIEF, "catalog_matches": [{"item_id": arch.id, "zone": "aisle"}]})
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": brief.id, "seed": 1,
                                 "region": {"zone_id": s["zones"]["backdrop"].id, "instruction": "add a red rose arch here"}})
    assert resp.status_code == 202, resp.text
    gen = resp.json()["generation"]
    assert gen["mode"] == "region_edit" and gen["status"] == "succeeded"
    assert gen["region"]["zone_id"] == s["zones"]["backdrop"].id and gen["region"]["action"] == "arch"
    assert [r["item_id"] for r in gen["references"]] == [arch.id]


def test_catalog_mode_uses_placements_and_reports_fidelity(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.event import PlacedItem

    s = _setup(db, owner)
    stand = make_cutout_item(db, owner.org_id, "flower_stand", name="Purple Stand")
    concept = make_cutout_item(db, owner.org_id, "centerpiece", concept=True, name="Concept piece")
    scene = make_scene(db, owner.org_id, s["venue"], brief=s["brief"])
    db.add(PlacedItem(scene_id=scene.id, catalog_item_id=stand.id, space="photo", photo_id=s["photo"].id,
                      position=[0.62, 0.86], rotation=[0.0], scale=[1.0, 1.0, 1.0]))
    db.add(PlacedItem(scene_id=scene.id, catalog_item_id=concept.id, space="photo", photo_id=s["photo"].id,
                      position=[0.3, 0.9], rotation=[0.0], scale=[1.0, 1.0, 1.0]))
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "scene_id": scene.id, "seed": 5})
    assert resp.status_code == 202, resp.text
    gen = resp.json()["generation"]
    assert gen["scene_id"] == scene.id and gen["brief_id"] == s["brief"].id
    refs = gen["references"]
    assert [r["item_id"] for r in refs] == [stand.id]  # concept items never reference catalog mode
    assert refs[0]["placed"] is True and refs[0]["has_cutout"] is True
    fidelity = gen["images"][0]["fidelity"]
    assert fidelity["items"][0]["item_id"] == stand.id and fidelity["items"][0]["score"] >= 0.8
    assert fidelity["mean"] >= 0.8
    assert gen["images"][0]["scene_id"] == scene.id


def test_inspiration_mode_is_labeled_and_has_no_references(client: Any, db: Any, owner: Any) -> None:
    from app.imaging.label import read_provenance

    s = _setup(db, owner)
    arch = make_cutout_item(db, owner.org_id, "arch")
    brief = make_brief(db, owner.org_id, {**RED_BRIEF, "catalog_matches": [{"item_id": arch.id, "zone": "aisle"}]})
    db.commit()
    gen = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": brief.id, "mode": "inspiration"}).json()["generation"]
    assert gen["mode"] == "inspiration" and gen["references"] == []
    image = gen["images"][0]
    assert image["label"] == "AI preview · Inspiration" and image["is_inspiration"] is True and image["fidelity"]["items"] == []
    assert read_provenance(fetch_file(client, image["url"]))["label"] == "AI preview · Inspiration"
    assert "Inspiration" in gen["prompts"]["global_prompt"]


def test_default_mode_follows_org_setting_and_request_overrides(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.core import Organization

    s = _setup(db, owner)
    org = db.get(Organization, owner.org_id)
    org.settings = {**org.settings, "preview_default_mode": "inspiration"}
    db.commit()
    body = {"photo_id": s["photo"].id, "zone_ids": [s["zones"]["aisle"].id], "palette": ["#2F5DA8", "#FFFFFF"],
            "elements": {"aisle": [{"element": "aisle_runner", "params": {"color_hex": "#2F5DA8"}}]}}
    gen = _post(client, owner, body).json()["generation"]
    assert gen["mode"] == "inspiration" and gen["zone_ids"] == [s["zones"]["aisle"].id]
    assert "blue" in json.dumps(gen["prompts"]).lower()


def test_scene_data_overrides_the_brief(client: Any, db: Any, owner: Any) -> None:
    s = _setup(db, owner)
    scene = make_scene(db, owner.org_id, s["venue"], brief=s["brief"], data={
        "palette": ["#6A2C8F", "#FFFFFF"], "elements": {"ceiling": [{"element": "ceiling_drapery"}]},
        "lighting_preset": "day", "recolors": {}, "area_previews": {}, "measurements": {}, "notes": ""})
    db.commit()
    gen = _post(client, owner, {"photo_id": s["photo"].id, "scene_id": scene.id}).json()["generation"]
    assert s["zones"]["ceiling"].id in gen["zone_ids"]
    assert "purple" in gen["prompts"]["global_prompt"].lower() and "daytime" in gen["prompts"]["global_prompt"]


# ---------------------------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------------------------
def test_scene_at_another_venue_is_422(client: Any, db: Any, owner: Any) -> None:
    s = _setup(db, owner)
    other_venue = orm_venue(db, owner.org_id, name="Other hall")
    scene = make_scene(db, owner.org_id, other_venue)
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "scene_id": scene.id})
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.scene_venue_mismatch"


def test_no_target_zones_and_foreign_zone_ids_are_422(client: Any, db: Any, owner: Any) -> None:
    s = _setup(db, owner, labels=["wall", "ceiling"])
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.no_target_zones"
    other = venue_photo(db, owner.org_id, labels=["aisle"])
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "zone_ids": [other["zones"]["aisle"].id]})
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.zone_not_in_photo"
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": "0" * 32})
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "previews.brief_not_found"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"variations": 5}, 422, "validation_error"),
        ({"variations": 0}, 422, "validation_error"),
        ({"quality": "ultra"}, 422, "validation_error"),
        ({"mode": "recolor"}, 422, "validation_error"),
        ({"palette": ["#12"]}, 422, "validation_error"),
        ({"unknown": 1}, 422, "validation_error"),
        ({"mode": "region_edit"}, 422, "previews.region_required"),
        ({"region": {"instruction": "more flowers"}}, 422, "validation_error"),
        ({"region": {"zone_id": "z", "mask_png_b64": "aGVsbG8=", "instruction": "x"}}, 422, "validation_error"),
        ({"region": {"zone_id": "z", "instruction": "x" * 501}}, 422, "validation_error"),
    ],
)
def test_request_validation(client: Any, db: Any, owner: Any, body: dict[str, Any], status: int, code: str) -> None:
    s = _setup(db, owner)
    resp = _post(client, owner, {"photo_id": s["photo"].id, **body})
    assert resp.status_code == status, resp.text
    assert resp.json()["error"]["code"] == code


def test_region_mask_validation(client: Any, db: Any, owner: Any) -> None:
    s = _setup(db, owner)
    base = {"photo_id": s["photo"].id, "mode": "region_edit"}

    def region(**kw: Any) -> Any:
        return _post(client, owner, {**base, "region": {"instruction": "more flowers here", **kw}})

    resp = region(mask_png_b64="!!!not-base64!!!")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.region_mask_invalid"
    resp = region(mask_png_b64="aGVsbG8gd29ybGQ=")  # valid base64, not an image
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.region_mask_invalid"
    resp = region(mask_png_b64=mask_b64(np.full((100, 300), 255, np.uint8)))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.region_mask_size"
    resp = region(mask_png_b64=mask_b64(np.zeros((480, 640), np.uint8)))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.region_empty"
    resp = region(zone_id="0" * 32)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "previews.zone_not_in_photo"
    import base64

    payload = base64.b64encode(bytes([137, 80, 78, 71, 13, 10, 26, 10]) + bytes(4 * 1024 * 1024 + 10)).decode()
    resp = region(mask_png_b64=payload)
    assert resp.status_code == 413 and resp.json()["error"]["code"] == "previews.region_mask_too_large"
    # same aspect ratio at another resolution is accepted (scaled to the photo)
    half = cv2.resize(s["masks"]["carpet"], (320, 240), interpolation=cv2.INTER_NEAREST)
    resp = region(mask_png_b64="data:image/png;base64," + mask_b64(half))
    assert resp.status_code == 202, resp.text


def test_region_safety_people_and_faces(client: Any, db: Any, owner: Any) -> None:
    privacy = {"faces": 1, "persons": 0, "masked": True, "method": "haar", "version": 1,
               "detections": [{"kind": "face", "box": [0.45, 0.2, 0.08, 0.1], "score": 0.9}]}
    s = venue_photo(db, owner.org_id, privacy=privacy)
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "mode": "region_edit",
                                 "region": {"zone_id": s["zones"]["aisle"].id, "instruction": "add a bride here"}})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "safety.people_edit"
    resp = _post(client, owner, {"photo_id": s["photo"].id, "mode": "region_edit",
                                 "region": {"zone_id": s["zones"]["aisle"].id, "instruction": "tambahkan orang di sini"}})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "safety.people_edit"
    face = np.zeros((480, 640), np.uint8)
    face[100:160, 280:340] = 255
    resp = _post(client, owner, {"photo_id": s["photo"].id,
                                 "region": {"mask_png_b64": mask_b64(face), "instruction": "more flowers here"}})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "safety.region_overlaps_face"
    resp = _post(client, owner, {"photo_id": s["photo"].id, "zone_ids": [s["zones"]["aisle"].id],
                                 "elements": {"aisle": [{"element": "flowers", "notes": "add the groom's face"}]}})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "safety.people_edit"


def test_pending_cap_returns_429(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.preview import Generation

    s = _setup(db, owner)
    for _ in range(6):
        db.add(Generation(org_id=owner.org_id, photo_id=s["photo"].id, mode="catalog", request={}, status="queued",
                          timing={}))
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 429 and resp.json()["error"]["code"] == "previews.too_many_pending"
    assert "Retry-After" in resp.headers and "6" in resp.json()["error"]["message"]


def test_finished_or_dead_jobs_do_not_count_against_the_cap(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.core import Job
    from app.db.models.preview import Generation

    s = _setup(db, owner)
    for _ in range(6):
        job = Job(org_id=owner.org_id, type="preview.generate", status="failed", payload={}, max_attempts=3)
        db.add(job)
        db.flush()
        db.add(Generation(org_id=owner.org_id, photo_id=s["photo"].id, mode="catalog", request={}, status="running",
                          job_id=job.id, timing={}))
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 202, resp.text


# ---------------------------------------------------------------------------------------------
# permissions & isolation
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("role", ["sales", "crew"])
def test_sales_and_crew_cannot_generate_recolor_or_delete(client: Any, db: Any, owner: Any, make_member: Any,
                                                          role: str) -> None:
    s = _setup(db, owner)
    image = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id}).json()["generation"]["images"][0]
    member = make_member(role)
    resp = _post(client, member, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "auth.forbidden"
    resp = client.post(f"{API}/photos/{s['photo'].id}/recolor", headers=member.headers,
                       json={"recolors": [{"zone_id": s["zones"]["aisle"].id, "hex": "#B3001B"}]})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "auth.forbidden"
    resp = client.delete(f"{API}/images/{image['id']}", headers=member.headers)
    assert resp.status_code == 403
    # reading, zooming, rating and exporting are open to every member
    assert client.get(f"{API}/images/{image['id']}", headers=member.headers).status_code == 200
    assert client.post(f"{API}/images/{image['id']}/ratings", headers=member.headers,
                       json={"buildable": True}).status_code == 200


def test_designer_can_generate(client: Any, db: Any, owner: Any, make_member: Any) -> None:
    s = _setup(db, owner)
    designer = make_member("designer")
    resp = _post(client, designer, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 202 and resp.json()["generation"]["created_by"] == designer.user_id


def test_other_organizations_get_404(client: Any, db: Any, owner: Any, other_org: Any) -> None:
    s = _setup(db, owner)
    gen = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id}).json()["generation"]
    image_id = gen["images"][0]["id"]
    h = other_org.headers
    checks = [
        (client.get(f"{API}/previews/{gen['id']}", headers=h), "previews.generation_not_found"),
        (client.get(f"{API}/images/{image_id}", headers=h), "previews.image_not_found"),
        (client.delete(f"{API}/images/{image_id}", headers=h), "previews.image_not_found"),
        (client.post(f"{API}/images/{image_id}/zoom", headers=h, json={"rect": [0, 0, 0.5, 0.5]}), "previews.image_not_found"),
        (client.post(f"{API}/images/{image_id}/ratings", headers=h, json={"buildable": True}), "previews.image_not_found"),
        (client.get(f"{API}/images/{image_id}/export", headers=h), "previews.image_not_found"),
        (client.get(f"{API}/photos/{s['photo'].id}/previews", headers=h), "photo.not_found"),
        (_post(client, other_org, {"photo_id": s["photo"].id}), "photo.not_found"),
        (client.post(f"{API}/photos/{s['photo'].id}/recolor", headers=h,
                     json={"recolors": [{"zone_id": s["zones"]["aisle"].id, "hex": "#B3001B"}]}), "photo.not_found"),
    ]
    for resp, code in checks:
        assert resp.status_code == 404, (code, resp.text)
        assert resp.json()["error"]["code"] == code
    # a scene of another organization is 404 too
    foreign_scene = make_scene(db, other_org.org_id, orm_venue(db, other_org.org_id))
    db.commit()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "scene_id": foreign_scene.id})
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "scene.not_found"


def test_shared_venue_grantee_needs_use_level(client: Any, db: Any, owner: Any, other_org: Any) -> None:
    from app.db.models.venue import VenueShare

    s = _setup(db, owner)
    share = VenueShare(venue_id=s["venue"].id, org_id=other_org.org_id, permission="view")
    db.add(share)
    db.commit()
    resp = _post(client, other_org, {"photo_id": s["photo"].id, "zone_ids": [s["zones"]["aisle"].id]})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "venue.access_denied"
    share.permission = "use"
    db.commit()
    resp = _post(client, other_org, {"photo_id": s["photo"].id, "zone_ids": [s["zones"]["aisle"].id]})
    assert resp.status_code == 202, resp.text
    assert resp.json()["generation"]["status"] == "succeeded"


# ---------------------------------------------------------------------------------------------
# images: listing, in-use conflicts, ratings, export
# ---------------------------------------------------------------------------------------------
def test_list_photo_previews_filters_and_paginates(client: Any, db: Any, owner: Any) -> None:
    s = _setup(db, owner)
    scene = make_scene(db, owner.org_id, s["venue"], brief=s["brief"])
    db.commit()
    _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id, "variations": 2})
    _post(client, owner, {"photo_id": s["photo"].id, "scene_id": scene.id})
    client.post(f"{API}/photos/{s['photo'].id}/recolor", headers=owner.headers,
                json={"recolors": [{"zone_id": s["zones"]["aisle"].id, "hex": "#B3001B"}]})
    url = f"{API}/photos/{s['photo'].id}/previews"
    all_items = client.get(url, headers=owner.headers).json()
    assert all_items["total"] == 4 and len(all_items["items"]) == 4
    assert all_items["items"][0]["kind"] == "recolor"  # newest first
    assert client.get(url, headers=owner.headers, params={"scene_id": scene.id}).json()["total"] == 1
    assert client.get(url, headers=owner.headers, params={"kind": "recolor"}).json()["total"] == 1
    page = client.get(url, headers=owner.headers, params={"limit": 2, "offset": 2}).json()
    assert page["limit"] == 2 and page["offset"] == 2 and len(page["items"]) == 2
    assert client.get(url, headers=owner.headers, params={"kind": "bogus"}).status_code == 422


def test_delete_image_in_use_conflicts_then_soft_deletes(client: Any, db: Any, owner: Any) -> None:
    from app.db.models.event import Scene
    from app.db.models.preview import GeneratedImage

    s = _setup(db, owner)
    scene = make_scene(db, owner.org_id, s["venue"], brief=s["brief"])
    db.commit()
    image_id = _post(client, owner, {"photo_id": s["photo"].id, "scene_id": scene.id}).json()["generation"]["images"][0]["id"]
    db.expire_all()
    scene = db.get(Scene, scene.id)
    scene.data = {**scene.data, "area_previews": {s["photo"].id: {"image_id": image_id, "set_at": "x", "set_by": owner.user_id}}}
    db.commit()
    resp = client.delete(f"{API}/images/{image_id}", headers=owner.headers)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "previews.image_in_use"
    assert resp.json()["error"]["details"]["scene_ids"] == [scene.id]
    scene.deleted_at = scene.created_at  # a deleted option no longer blocks the deletion
    db.commit()
    assert client.delete(f"{API}/images/{image_id}", headers=owner.headers).json() == {"ok": True}
    assert client.get(f"{API}/images/{image_id}", headers=owner.headers).status_code == 404
    db.expire_all()
    assert db.get(GeneratedImage, image_id).deleted_at is not None
    listing = client.get(f"{API}/photos/{s['photo'].id}/previews", headers=owner.headers).json()
    assert image_id not in [i["id"] for i in listing["items"]]


def test_ratings_upsert_per_user(client: Any, db: Any, owner: Any, make_member: Any) -> None:
    s = _setup(db, owner)
    image_id = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id}).json()["generation"]["images"][0]["id"]
    url = f"{API}/images/{image_id}/ratings"
    first = client.post(url, headers=owner.headers, json={"venue_fidelity": True, "comment": "  looks right "})
    assert first.status_code == 200 and first.json()["venue_fidelity"] is True and first.json()["comment"] == "looks right"
    second = client.post(url, headers=owner.headers, json={"buildable": False})
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["venue_fidelity"] is True and second.json()["buildable"] is False
    designer = make_member("designer")
    client.post(url, headers=designer.headers, json={"venue_fidelity": False, "buildable": True})
    image = client.get(f"{API}/images/{image_id}", headers=owner.headers).json()
    assert image["ratings"] == {"count": 2, "venue_fidelity_yes": 1, "venue_fidelity_no": 1, "buildable_yes": 1,
                                "buildable_no": 1}
    assert image["my_rating"]["id"] == first.json()["id"]
    assert client.post(url, headers=owner.headers, json={}).status_code == 422
    assert client.post(url, headers=owner.headers, json={"comment": "x" * 2001}).status_code == 422


def test_export_has_xmp_provenance(client: Any, db: Any, owner: Any) -> None:
    from app.imaging.label import read_provenance

    s = _setup(db, owner)
    image_id = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id}).json()["generation"]["images"][0]["id"]
    resp = client.get(f"{API}/images/{image_id}/export", headers=owner.headers)
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/jpeg"
    assert resp.headers["X-Content-Credentials"] == "xmp"
    assert "attachment" in resp.headers["content-disposition"] and image_id in resp.headers["content-disposition"]
    prov = read_provenance(resp.content)
    assert prov["mode"] == "catalog" and prov["image_id"] == image_id and "exported" in prov
    assert prov["digital_source_type"].endswith("trainedAlgorithmicMedia")


def _test_certs(tmp_path: Any) -> tuple[str, str]:
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    def name(cn: str) -> Any:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "DV Test")])

    now = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    usage = dict(content_commitment=False, key_encipherment=False, data_encipherment=False, key_agreement=False,
                 encipher_only=False, decipher_only=False)
    ca = (x509.CertificateBuilder().subject_name(name("DV Root")).issuer_name(name("DV Root"))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, **usage), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder().subject_name(name("DV Signer")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=False, crl_sign=False, **usage), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    cert_path = tmp_path / "chain.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return str(cert_path), str(key_path)


def test_export_is_c2pa_signed_when_configured(client: Any, db: Any, owner: Any, monkeypatch: Any, tmp_path: Any) -> None:
    import c2pa

    from app.core.config import reset_settings
    from app.imaging.label import read_provenance

    s = _setup(db, owner)
    image_id = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id}).json()["generation"]["images"][0]["id"]
    cert, key = _test_certs(tmp_path)
    monkeypatch.setenv("C2PA_CERT_PATH", cert)
    monkeypatch.setenv("C2PA_KEY_PATH", key)
    reset_settings()
    resp = client.get(f"{API}/images/{image_id}/export", headers=owner.headers)
    assert resp.status_code == 200 and resp.headers["X-Content-Credentials"] == "c2pa"
    reader = c2pa.Reader("image/jpeg", io.BytesIO(resp.content))
    manifest = json.loads(reader.json())
    active = manifest["manifests"][manifest["active_manifest"]]
    actions = next(a for a in active["assertions"] if a["label"].startswith("c2pa.actions"))["data"]["actions"]
    assert actions[0]["action"] == "c2pa.created"
    assert actions[0]["digitalSourceType"].endswith("trainedAlgorithmicMedia")
    assert read_provenance(resp.content)["image_id"] == image_id  # XMP survives signing
    # a broken key falls back to XMP-only provenance
    monkeypatch.setenv("C2PA_KEY_PATH", str(tmp_path / "missing.pem"))
    reset_settings()
    resp = client.get(f"{API}/images/{image_id}/export", headers=owner.headers)
    assert resp.status_code == 200 and resp.headers["X-Content-Credentials"] == "xmp"


# ---------------------------------------------------------------------------------------------
# job failures, cancellation, prompts
# ---------------------------------------------------------------------------------------------
def test_missing_photo_file_fails_the_job_with_a_localized_code(client: Any, db: Any, owner: Any) -> None:
    from app.storage import get_storage

    s = _setup(db, owner)
    get_storage().delete(s["photo"].image_key)
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 202
    gen, job = resp.json()["generation"], resp.json()["job"]
    assert job["status"] == "failed" and job["error"]["code"] == "previews.photo_file_missing"
    assert gen["status"] == "failed" and gen["error"]["code"] == "previews.photo_file_missing"
    localized = client.get(f"{API}/previews/{gen['id']}", headers={**owner.headers, "Accept-Language": "id"}).json()
    assert localized["error"]["message"].startswith("Foto venue")


def test_cancelled_queued_job_is_reflected_on_the_generation(client: Any, db: Any, owner: Any, monkeypatch: Any) -> None:
    from app.core.config import reset_settings

    s = _setup(db, owner)
    monkeypatch.setenv("JOBS_EAGER", "false")
    reset_settings()
    resp = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id})
    assert resp.status_code == 202
    gen, job = resp.json()["generation"], resp.json()["job"]
    assert gen["status"] == "queued" and job["status"] == "queued" and gen["job_id"] == job["id"]
    assert client.post(f"{API}/jobs/{job['id']}/cancel", headers=owner.headers).json()["status"] == "cancelled"
    polled = client.get(f"{API}/previews/{gen['id']}", headers=owner.headers).json()
    assert polled["status"] == "cancelled" and polled["images"] == []


def test_job_handler_handles_cancelled_and_unknown_generations(db: Any, owner: Any) -> None:
    from app.db.models.preview import Generation
    from app.jobs.queue import enqueue

    s = _setup(db, owner)
    gen = Generation(org_id=owner.org_id, photo_id=s["photo"].id, mode="catalog", request={}, status="cancelled", timing={})
    db.add(gen)
    db.commit()
    job = enqueue(db, "preview.generate", {"generation_id": gen.id}, org_id=owner.org_id)
    assert job.status == "succeeded" and job.result == {"generation_id": gen.id, "cancelled": True}
    job = enqueue(db, "preview.generate", {"generation_id": "missing"}, org_id=owner.org_id)
    assert job.status == "failed" and job.error["code"] == "previews.generation_not_found"


def test_prompts_are_polished_by_gemini_when_available(client: Any, db: Any, owner: Any, monkeypatch: Any) -> None:
    from app.services.previews import prompts as prompts_module

    class FakeGemini:
        def available(self, org: Any = None, *, with_images: bool = False) -> bool:
            return True

        def generate_json(self, *, schema: Any, prompt: str, **kwargs: Any) -> Any:
            data = json.loads(prompt)
            return schema(global_prompt="Polished: " + data["global_prompt"][:50],
                          zone_prompts={k: "Polished " + v for k, v in data["zone_prompts"].items()})

    monkeypatch.setattr("app.ai.gemini.client.get_gemini", lambda: FakeGemini())
    s = _setup(db, owner)
    gen = _post(client, owner, {"photo_id": s["photo"].id, "brief_id": s["brief"].id}).json()["generation"]
    assert gen["prompts"]["source"] == "gemini" and gen["prompts"]["global_prompt"].startswith("Polished:")
    assert all(v.startswith("Polished") for v in gen["prompts"]["zone_prompts"].values())
    assert prompts_module.BASE_NEGATIVE in gen["prompts"]["negative_prompt"]
