"""Offline manifest (DV-FR-110) and AR captures with "AR preview" watermark + privacy masking (DV-FR-111)."""

from __future__ import annotations

import io
from typing import Any
from urllib.parse import parse_qs, urlparse

import numpy as np
import pytest
from conftest import API
from PIL import Image
from skimage import data as skdata
from test_ar_common import (
    GLB_BYTES,
    PNG_BYTES,
    USDZ_BYTES,
    add_scene,
    asset_for,
    catalog_item,
    marker,
    place,
    seed_scene,
    share_link,
    twin,
)

from app.core.errors import ProviderUnavailable
from app.core.timeutil import utcnow
from app.db.models import SceneCapture
from app.imaging.label import read_provenance
from app.services.ar import captures as capture_service
from app.storage import get_storage


# ---------------------------------------------------------------------------------------------
# offline manifest
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def offline(db: Any, owner: Any) -> dict[str, Any]:
    venue, event, scene = seed_scene(db, owner.org_id, status="client_visible")
    option_b = add_scene(db, event, "B", status="client_visible")
    hidden = add_scene(db, event, "C", status="draft")
    arch = catalog_item(db, owner.org_id, name="Arch")
    asset_for(db, arch, usdz=True)
    stand = catalog_item(db, owner.org_id, name="Stand", category="flower_stand")
    asset_for(db, stand, model_status="queued")
    concept = catalog_item(db, owner.org_id, name="Concept", category="props", is_concept=True)
    concept_asset = asset_for(db, concept)
    gate = catalog_item(db, owner.org_id, name="Gate", category="gate")
    gate_asset = asset_for(db, gate)
    place(db, scene, arch, position=[0, 0, 1])
    place(db, scene, arch, position=[1, 0, 1])  # same files are listed once
    place(db, scene, stand, position=[2, 0, 1])
    place(db, scene, concept, position=[3, 0, 1])
    place(db, option_b, gate, position=[0, 0, 3])
    place(db, hidden, gate, position=[0, 0, 3])
    marker(db, venue, code=1)
    marker(db, venue, code=2, is_primary=False, image=False)
    venue_twin = twin(db, venue)
    link = share_link(db, event)
    db.commit()
    return {"venue": venue, "event": event, "scene": scene, "option_b": option_b, "hidden": hidden, "link": link,
            "concept_asset": concept_asset, "gate_asset": gate_asset, "twin": venue_twin}


def _kinds(manifest: dict[str, Any]) -> list[str]:
    return [u["kind"] for u in manifest["urls"]]


def test_vendor_manifest(client: Any, owner: Any, offline: dict[str, Any]) -> None:
    scene = offline["scene"]
    started = utcnow()
    response = client.get(f"{API}/scenes/{scene.id}/offline-manifest", headers=owner.headers)
    assert response.status_code == 200, response.text
    manifest = response.json()
    assert manifest["scene_id"] == scene.id and manifest["revision"] == 0
    assert manifest["urls"][0] == {"url": f"/api/v1/scenes/{scene.id}/ar", "kind": "ar_package", "bytes": None,
                                   "scene_id": scene.id}
    # arch GLB + USDZ + cut-out once, stand cut-out only (model not ready), concept files (vendor), marker, twin
    assert sorted(_kinds(manifest)) == sorted(["ar_package", "glb", "usdz", "cutout", "cutout", "glb", "cutout",
                                               "marker_image", "twin"])
    sizes = {u["kind"]: u["bytes"] for u in manifest["urls"]}
    assert sizes["usdz"] == len(USDZ_BYTES) and sizes["twin"] == len(GLB_BYTES)
    assert sizes["marker_image"] == len(PNG_BYTES)
    assert manifest["total_bytes"] == sum(u["bytes"] or 0 for u in manifest["urls"])
    assert manifest["total_bytes"] == 2 * len(GLB_BYTES) + len(USDZ_BYTES) + 4 * len(PNG_BYTES) + len(GLB_BYTES)
    # long-lived (24–25 h) signed URLs with one common expiry
    expiries = set()
    for entry in manifest["urls"][1:]:
        query = parse_qs(urlparse(entry["url"]).query)
        expiries.add(int(query["exp"][0]))
    assert len(expiries) == 1
    expiry = expiries.pop()
    assert expiry % 3600 == 0 and 24 * 3600 <= expiry - started.timestamp() <= 25 * 3600 + 5
    # every listed file can actually be downloaded
    for entry in manifest["urls"][1:]:
        downloaded = client.get(entry["url"])
        assert downloaded.status_code == 200 and len(downloaded.content) == entry["bytes"]


def test_manifest_with_options_and_permissions(client: Any, owner: Any, other_org: Any, make_member: Any,
                                               offline: dict[str, Any]) -> None:
    scene = offline["scene"]
    url = f"{API}/scenes/{scene.id}/offline-manifest"
    manifest = client.get(url, params={"include_options": True}, headers=owner.headers).json()
    packages = [u for u in manifest["urls"] if u["kind"] == "ar_package"]
    assert [p["scene_id"] for p in packages] == [scene.id, offline["option_b"].id, offline["hidden"].id]
    gate_files = [u for u in manifest["urls"] if f"/assets/{offline['gate_asset'].id}/" in u["url"]]
    assert sorted(u["kind"] for u in gate_files) == ["cutout", "glb"]  # shared by B and C: listed once
    assert {u["scene_id"] for u in gate_files} == {offline["option_b"].id}
    assert client.get(url, headers=make_member("crew").headers).status_code == 200
    assert client.get(url, headers=other_org.headers).status_code == 404
    assert client.get(url).status_code == 401


def test_share_viewer_manifest(client: Any, db: Any, offline: dict[str, Any]) -> None:
    scene, link = offline["scene"], offline["link"]
    url = f"{API}/public/share/{link.token}/scenes/{scene.id}/offline-manifest"
    manifest = client.get(url, params={"include_options": "true"}).json()
    packages = [u for u in manifest["urls"] if u["kind"] == "ar_package"]
    assert [p["url"] for p in packages] == [
        f"/api/v1/public/share/{link.token}/scenes/{scene.id}/ar",
        f"/api/v1/public/share/{link.token}/scenes/{offline['option_b'].id}/ar",
    ]  # draft option C is not offered to clients
    concept_files = offline["concept_asset"].glb_key.split("/")[-2]
    assert not any(concept_files in u["url"] for u in manifest["urls"])  # concept items stay internal
    hidden_url = f"{API}/public/share/{link.token}/scenes/{offline['hidden'].id}/offline-manifest"
    assert client.get(hidden_url).status_code == 404
    no_ar = share_link(db, offline["event"], permissions={"view_ar": False})
    db.commit()
    response = client.get(f"{API}/public/share/{no_ar.token}/scenes/{scene.id}/offline-manifest")
    assert response.status_code == 403


def test_manifest_and_package_share_urls_within_the_hour(client: Any, owner: Any, offline: dict[str, Any],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Cache-friendly: the AR package and the manifest reference identical asset URLs."""
    import datetime as dt

    import app.core.security as security
    import app.services.ar.common as common
    import app.services.ar.manifest as manifest_module

    frozen = dt.datetime(2026, 10, 5, 10, 15, 0, tzinfo=dt.UTC)
    for module in (security, common, manifest_module):
        monkeypatch.setattr(module, "utcnow", lambda: frozen)
    scene = offline["scene"]
    package = client.get(f"{API}/scenes/{scene.id}/ar", headers=owner.headers).json()
    manifest = client.get(f"{API}/scenes/{scene.id}/offline-manifest", headers=owner.headers).json()
    manifest_urls = {u["url"] for u in manifest["urls"]}
    package_urls = {i[k] for i in package["items"] for k in ("glb_url", "usdz_url", "cutout_url") if i[k]}
    package_urls |= {m["image_url"] for m in package["markers"] if m["image_url"]} | {package["twin"]["glb_url"]}
    assert package_urls <= manifest_urls


# ---------------------------------------------------------------------------------------------
# captures
# ---------------------------------------------------------------------------------------------
def _jpeg(rgb: np.ndarray, quality: int = 92) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(rgb).save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


@pytest.fixture
def capture_scene(db: Any, owner: Any) -> Any:
    _venue, _event, scene = seed_scene(db, owner.org_id)
    db.commit()
    return scene


def _upload(client: Any, actor: Any, scene_id: str, payload: bytes, *, kind: str | None = None,
            filename: str = "shot.jpg", content_type: str = "image/jpeg") -> Any:
    data = {"kind": kind} if kind else None
    return client.post(f"{API}/scenes/{scene_id}/captures", files={"file": (filename, payload, content_type)},
                       data=data, headers=actor.headers)


def test_capture_is_masked_and_watermarked(client: Any, owner: Any, db: Any, capture_scene: Any) -> None:
    from app.ai.privacy.detectors import detect_faces_haar

    astronaut = np.full((512, 800, 3), 235, np.uint8)  # bright canvas: the dark badge must stand out
    astronaut[:, :512] = skdata.astronaut()  # photo with one detectable face
    assert len(detect_faces_haar(astronaut)) == 1
    response = _upload(client, owner, capture_scene.id, _jpeg(astronaut))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["scene_id"] == capture_scene.id and body["kind"] == "ar_screenshot"
    assert body["created_by"] == owner.user_id and body["url"].startswith("/files/orgs/")
    assert body["privacy"] == {"faces": 1, "persons": 0}

    stored = client.get(body["url"])
    assert stored.status_code == 200 and stored.headers["content-type"] == "image/jpeg"
    image = np.asarray(Image.open(io.BytesIO(stored.content)).convert("RGB"))
    assert image.shape == astronaut.shape
    # privacy: the face was anonymized before storage
    assert detect_faces_haar(image) == []
    # watermark: dark "AR preview" badge burned into the bottom-right corner, top-left untouched
    corner = image[-26:-8, -100:-8].astype(float)
    original_corner = astronaut[-26:-8, -100:-8].astype(float)
    assert corner.mean() < original_corner.mean() - 60
    assert corner.max() > 200  # white badge text
    assert np.abs(image[:60, :60].astype(float) - astronaut[:60, :60].astype(float)).mean() < 6
    provenance = read_provenance(stored.content)
    assert provenance is not None and provenance["label"] == "AR preview"
    assert provenance["digital_source_type"].endswith("/compositeSynthetic")
    assert provenance["mode"] == "ar_screenshot" and provenance["scene_id"] == capture_scene.id
    # no metadata from the upload survives; the row exists once
    db.expire_all()
    rows = db.query(SceneCapture).filter_by(scene_id=capture_scene.id).all()
    assert len(rows) == 1 and rows[0].org_id == owner.org_id and rows[0].image_key.endswith(".jpg")


def test_capture_kinds_list_and_delete(client: Any, owner: Any, make_member: Any, capture_scene: Any,
                                       synth_venue: Any) -> None:
    rgb = synth_venue(width=320, height=240)[0]
    first = _upload(client, owner, capture_scene.id, _jpeg(rgb)).json()
    crew = make_member("crew")
    second = _upload(client, crew, capture_scene.id, _jpeg(rgb), kind="3d_screenshot")
    assert second.status_code == 201 and second.json()["kind"] == "3d_screenshot"
    listing = client.get(f"{API}/scenes/{capture_scene.id}/captures", headers=crew.headers)
    assert listing.status_code == 200
    page = listing.json()
    assert page["total"] == 2 and [c["id"] for c in page["items"]] == [second.json()["id"], first["id"]]
    assert all(c["privacy"] is None and c["url"].startswith("/files/") for c in page["items"])
    limited = client.get(f"{API}/scenes/{capture_scene.id}/captures", params={"limit": 1, "offset": 1},
                         headers=owner.headers).json()
    assert [c["id"] for c in limited["items"]] == [first["id"]] and limited["total"] == 2
    # crew may delete their own capture but not the owner's; designers (scene.write) may delete any
    url = f"{API}/scenes/{capture_scene.id}/captures"
    assert client.delete(f"{url}/{first['id']}", headers=crew.headers).status_code == 403
    assert client.delete(f"{url}/{second.json()['id']}", headers=crew.headers).status_code == 200
    assert client.delete(f"{url}/{first['id']}", headers=make_member("designer").headers).status_code == 200
    response = client.delete(f"{url}/{first['id']}", headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "ar.capture_not_found"
    assert client.get(first["url"]).status_code == 404  # the file is gone too


def test_capture_validation_errors(client: Any, owner: Any, other_org: Any, capture_scene: Any,
                                   monkeypatch: pytest.MonkeyPatch) -> None:
    rgb = np.full((120, 160, 3), 200, np.uint8)
    response = _upload(client, owner, capture_scene.id, b"not an image at all", filename="x.txt",
                       content_type="text/plain")
    assert response.status_code == 415
    response = _upload(client, owner, capture_scene.id, _jpeg(rgb), kind="video")
    assert response.status_code == 422
    response = client.post(f"{API}/scenes/{capture_scene.id}/captures", headers=owner.headers)
    assert response.status_code == 422
    assert _upload(client, other_org, capture_scene.id, _jpeg(rgb)).status_code == 404
    assert _upload(client, owner, "f" * 32, _jpeg(rgb)).status_code == 404
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    from app.core.config import reset_settings

    reset_settings()
    noise = (np.random.default_rng(1).random((1200, 1200, 3)) * 255).astype(np.uint8)
    big = _jpeg(noise, quality=100)
    assert len(big) > 1024 * 1024
    response = _upload(client, owner, capture_scene.id, big)
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"


def test_store_capture_service_validation(db: Any, owner: Any, capture_scene: Any) -> None:
    from app.core.errors import UnsupportedMedia, ValidationFailed
    from app.db.models import Event

    event = db.get(Event, capture_scene.event_id)
    with pytest.raises(ValidationFailed) as exc:
        capture_service.store_capture(db, scene=capture_scene, event=event, org_id=owner.org_id, user_id=None,
                                      data=_jpeg(np.zeros((50, 50, 3), np.uint8)), kind="movie")
    assert exc.value.code == "ar.capture_kind_invalid"
    with pytest.raises(UnsupportedMedia) as exc:
        capture_service.store_capture(db, scene=capture_scene, event=event, org_id=owner.org_id, user_id=None,
                                      data=b"")
    assert exc.value.code == "image.empty"
    assert capture_service.capture_key("o1", "e1", "c1") == "orgs/o1/events/e1/captures/c1.jpg"


def test_capture_not_stored_when_privacy_is_unavailable(client: Any, owner: Any, db: Any, capture_scene: Any,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(rgb: Any, **_kwargs: Any) -> Any:
        raise ProviderUnavailable("privacy.unavailable")

    monkeypatch.setattr(capture_service, "mask_people", unavailable)
    storage = get_storage()
    before = storage.list_keys(f"orgs/{owner.org_id}") if hasattr(storage, "list_keys") else []
    response = _upload(client, owner, capture_scene.id, _jpeg(np.full((100, 100, 3), 90, np.uint8)))
    assert response.status_code == 503 and response.json()["error"]["code"] == "privacy.unavailable"
    db.expire_all()
    assert db.query(SceneCapture).count() == 0
    after = storage.list_keys(f"orgs/{owner.org_id}") if hasattr(storage, "list_keys") else []
    assert after == before


def test_capture_stores_the_masked_pixels(client: Any, owner: Any, capture_scene: Any,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The stored image is derived from mask_people's output, never from the upload itself."""
    seen: dict[str, Any] = {}

    def fake_mask(rgb: Any, **_kwargs: Any) -> Any:
        seen["shape"] = rgb.shape
        masked = np.zeros_like(rgb)
        masked[..., 1] = 255  # pure green marks "masked" pixels
        return masked, {"faces": 2, "persons": 1, "masked": True, "version": 1}

    monkeypatch.setattr(capture_service, "mask_people", fake_mask)
    upload = np.full((200, 300, 3), 30, np.uint8)
    body = _upload(client, owner, capture_scene.id, _jpeg(upload)).json()
    assert seen["shape"] == (200, 300, 3) and body["privacy"] == {"faces": 2, "persons": 1}
    image = np.asarray(Image.open(io.BytesIO(client.get(body["url"]).content)).convert("RGB")).astype(int)
    top_left = image[:50, :50]
    assert top_left[..., 1].mean() > 240 and top_left[..., 0].mean() < 15
