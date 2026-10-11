"""B1 venue photos (DV-FR-01/03): privacy-first upload pipeline, limits, listing, edits, deletion, analysis jobs."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pytest
from conftest import API
from PIL import Image
from sqlalchemy import func, select
from test_venues_support import analysis_stub, decode, grant, image_bytes

from app.core.config import reset_settings


@pytest.fixture(autouse=True)
def analysis_calls() -> Any:
    with analysis_stub() as calls:
        yield calls


def _upload(client: Any, actor: Any, venue_id: str, payload: bytes, *, name: str = "photo.jpg",
            mime: str = "image/jpeg", **form: Any) -> Any:
    return client.post(
        f"{API}/venues/{venue_id}/photos",
        files={"file": (name, payload, mime)},
        data={k: str(v) for k, v in form.items()},
        headers=actor.headers,
    )


def _key_of(url: str) -> str:
    return url.split("?")[0].removeprefix("/files/")


# =============================================================================================
# upload pipeline
# =============================================================================================
def test_upload_stores_masked_jpeg_thumbnail_and_enqueues_analysis(
    client: Any, owner: Any, create_venue: Any, synth_venue: Any, jpeg_bytes: Any, analysis_calls: list, db: Any
) -> None:
    from app.db.models import Job, VenuePhoto
    from app.storage import get_storage

    venue = create_venue(owner)
    rgb = synth_venue()[0]
    response = _upload(client, owner, venue["id"], jpeg_bytes(rgb), shot_type="aisle", area_label="  Aisle utama ")
    assert response.status_code == 201, response.text
    photo = response.json()
    assert photo["venue_id"] == venue["id"] and photo["org_id"] == owner.org_id and photo["own"] is True
    assert photo["uploaded_by"] == owner.user_id
    assert photo["shot_type"] == "aisle" and photo["area_label"] == "Aisle utama"
    assert (photo["width"], photo["height"]) == (1280, 960)
    assert photo["privacy"] == {"faces": 0, "persons": 0, "masked": True, "method": "haar"}
    assert photo["camera"] == {"f35_mm": 26.0, "horizon_v": 0.5, "camera_height_m": 1.5, "roll_deg": 0.0,
                               "calibrated": False, "source": "default"}
    assert photo["analysis_status"] in ("pending", "running", "done", "failed")
    assert photo["sort_order"] == 0 and photo["zones_count"] == 0 and photo["job_id"]
    # storage layout orgs/{org}/venues/{venue}/photos/{photo}/… and signed URLs
    image_key, thumb_key = _key_of(photo["image_url"]), _key_of(photo["thumb_url"])
    base = f"orgs/{owner.org_id}/venues/{venue['id']}/photos/{photo['id']}/"
    assert image_key == base + "image.jpg" and thumb_key == base + "thumb.jpg"
    image = client.get(photo["image_url"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    stored = Image.open(io.BytesIO(image.content))
    assert stored.format == "JPEG" and stored.size == (1280, 960)
    assert not stored.getexif()  # metadata stripped
    thumb = Image.open(io.BytesIO(get_storage().get(thumb_key)))
    assert max(thumb.size) == 384 and thumb.size == (384, 288)
    # the job: payload, entity, dedupe key, org
    assert analysis_calls == [{"payload": {"photo_id": photo["id"]}, "job_id": photo["job_id"],
                               "org_id": owner.org_id, "entity": ("venue_photo", photo["id"])}]
    job = db.get(Job, photo["job_id"])
    assert job.type == "photo.analyze" and job.dedupe_key == f"photo.analyze:{photo['id']}"
    row = db.get(VenuePhoto, photo["id"])
    assert row.privacy["masked"] is True and row.privacy["version"] == 1 and "checked_at" in row.privacy
    assert row.exif["orientation"] == 1 and row.exif["original_width"] == 1280
    second = _upload(client, owner, venue["id"], jpeg_bytes(rgb)).json()
    assert second["sort_order"] == 1 and second["shot_type"] == "general"


def test_privacy_faces_are_masked_before_storage(client: Any, owner: Any, create_venue: Any, db: Any) -> None:
    from skimage import data as skdata

    from app.ai.privacy.detectors import detect_faces_haar

    astronaut = skdata.astronaut()
    assert len(detect_faces_haar(astronaut)) == 1  # the original shows a face
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], image_bytes(astronaut, "PNG"), name="a.png", mime="image/png")
    assert response.status_code == 201, response.text
    photo = response.json()
    assert photo["privacy"]["faces"] >= 1 and photo["privacy"]["masked"] is True
    stored = decode(client.get(photo["image_url"]).content)
    assert stored.shape == astronaut.shape
    assert detect_faces_haar(stored) == []
    assert detect_faces_haar(decode(client.get(photo["thumb_url"]).content)) == []


def test_exif_rotated_upload_is_stored_upright(client: Any, owner: Any, create_venue: Any) -> None:
    upright = np.zeros((400, 300, 3), np.uint8)  # portrait: red top half, blue bottom half
    upright[:200] = (220, 20, 20)
    upright[200:] = (20, 20, 220)
    sensor = np.ascontiguousarray(np.rot90(upright, k=1))  # how the camera stored it (rotated 90° CCW)
    exif = Image.Exif()
    exif[0x0112] = 6  # display needs a 90° clockwise rotation
    exif[0x010F] = "PhoneMaker"
    payload = image_bytes(sensor, "JPEG", exif=exif.tobytes(), quality=95)
    venue = create_venue(owner)
    photo = _upload(client, owner, venue["id"], payload).json()
    assert (photo["width"], photo["height"]) == (300, 400)
    stored = decode(client.get(photo["image_url"]).content).astype(int)
    assert stored.shape == (400, 300, 3)
    assert stored[50, 150, 0] > 150 and stored[50, 150, 2] < 80  # top is red
    assert stored[350, 150, 2] > 150 and stored[350, 150, 0] < 80  # bottom is blue


def test_exif_focal_length_sets_the_camera(client: Any, owner: Any, create_venue: Any) -> None:
    exif = Image.Exif()
    sub = exif.get_ifd(0x8769)
    sub[0xA405] = 24  # FocalLengthIn35mmFilm
    rgb = np.full((480, 640, 3), 128, np.uint8)
    rgb[100:200, 100:300] = 30
    venue = create_venue(owner)
    photo = _upload(client, owner, venue["id"], image_bytes(rgb, "JPEG", exif=exif.tobytes())).json()
    assert photo["camera"]["f35_mm"] == 24.0 and photo["camera"]["source"] == "exif"


def test_large_images_are_resized_to_max_image_side(
    client: Any, owner: Any, create_venue: Any, monkeypatch: Any
) -> None:
    monkeypatch.setenv("MAX_IMAGE_SIDE", "512")
    reset_settings()
    rgb = (np.random.default_rng(1).random((600, 1000, 3)) * 255).astype(np.uint8)
    venue = create_venue(owner)
    photo = _upload(client, owner, venue["id"], image_bytes(rgb, "PNG"), name="x.png", mime="image/png").json()
    assert (photo["width"], photo["height"]) == (512, 307)


@pytest.mark.parametrize(
    ("name", "payload", "code"),
    [
        ("notes.txt", b"just some text, not an image", "image.unsupported_format"),
        ("anim.gif", "gif", "image.unsupported_format"),
        ("empty.jpg", b"", "image.empty"),
        ("broken.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 64, "image.corrupt"),
    ],
)
def test_unsupported_files_are_415_and_nothing_is_stored(
    client: Any, owner: Any, create_venue: Any, db: Any, name: str, payload: Any, code: str, analysis_calls: list
) -> None:
    from app.db.models import VenuePhoto
    from app.storage import get_storage

    if payload == "gif":
        payload = image_bytes(np.zeros((40, 40, 3), np.uint8), "GIF")
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], payload, name=name, mime="application/octet-stream")
    assert response.status_code == 415, response.text
    assert response.json()["error"]["code"] == code
    assert db.scalar(select(func.count(VenuePhoto.id))) == 0
    assert get_storage().list_keys(f"orgs/{owner.org_id}") == []
    assert analysis_calls == []


def test_too_large_upload_is_413_early_and_after_reading(
    client: Any, owner: Any, create_venue: Any, monkeypatch: Any, db: Any
) -> None:
    from app.db.models import VenuePhoto

    venue = create_venue(owner)
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    reset_settings()
    one_mb = 1024 * 1024
    # Content-Length alone proves it is too large → rejected before the body is parsed
    response = _upload(client, owner, venue["id"], b"\xff\xd8\xff" + b"0" * (2 * one_mb))
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "payload_too_large" and "1 MB" in error["message"]
    # slightly above the limit (within the multipart slack): rejected after reading the file
    response = _upload(client, owner, venue["id"], b"\xff\xd8\xff" + b"0" * (one_mb + 1000))
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    assert db.scalar(select(func.count(VenuePhoto.id))) == 0


def test_privacy_unavailable_stores_nothing(
    client: Any, owner: Any, create_venue: Any, jpeg_bytes: Any, monkeypatch: Any, db: Any, analysis_calls: list
) -> None:
    import app.services.privacy as privacy_service
    from app.core.errors import ProviderUnavailable
    from app.db.models import VenuePhoto
    from app.storage import get_storage

    def unavailable(rgb: Any, **_: Any) -> Any:
        raise ProviderUnavailable("privacy.unavailable")

    monkeypatch.setattr(privacy_service, "mask_people", unavailable)
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], jpeg_bytes())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "privacy.unavailable"
    assert db.scalar(select(func.count(VenuePhoto.id))) == 0
    assert get_storage().list_keys("orgs") == []
    assert analysis_calls == []


def test_upload_validation_and_permissions(
    client: Any, owner: Any, other_org: Any, make_member: Any, create_venue: Any, jpeg_bytes: Any
) -> None:
    venue = create_venue(owner)
    payload = jpeg_bytes()
    assert _upload(client, owner, venue["id"], payload, shot_type="rooftop").status_code == 422
    assert _upload(client, owner, venue["id"], payload, sort_order=-1).status_code == 422
    assert _upload(client, owner, venue["id"], payload, area_label="x" * 121).status_code == 422
    missing = client.post(f"{API}/venues/{venue['id']}/photos", data={"shot_type": "aisle"}, headers=owner.headers)
    assert missing.status_code == 422
    for role in ("crew", "sales"):
        member = make_member(role)
        response = _upload(client, member, venue["id"], payload)
        assert response.status_code == 403 and response.json()["error"]["code"] == "auth.forbidden"
    response = _upload(client, other_org, venue["id"], payload)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.not_found"
    designer = make_member("designer")
    assert _upload(client, designer, venue["id"], payload, sort_order=7).json()["sort_order"] == 7


# =============================================================================================
# list / get / patch / delete
# =============================================================================================
def test_list_get_patch_and_delete(client: Any, owner: Any, create_venue: Any, upload_photo: Any, db: Any) -> None:
    from app.db.models import VenuePhoto, Zone

    venue = create_venue(owner)
    flat = np.full((240, 320, 3), 150, np.uint8)
    a = upload_photo(owner, venue["id"], flat, shot_type="aisle")
    b = upload_photo(owner, venue["id"], flat, shot_type="ceiling")
    c = upload_photo(owner, venue["id"], flat, shot_type="aisle")
    url = f"{API}/venues/{venue['id']}/photos"
    listed = client.get(url, headers=owner.headers).json()
    assert listed["total"] == 3 and [p["id"] for p in listed["items"]] == [a["id"], b["id"], c["id"]]
    aisle = client.get(url, params={"shot_type": "aisle"}, headers=owner.headers).json()
    assert [p["id"] for p in aisle["items"]] == [a["id"], c["id"]]
    assert client.get(url, params={"shot_type": "roof"}, headers=owner.headers).status_code == 422
    paged = client.get(url, params={"limit": 1, "offset": 2}, headers=owner.headers).json()
    assert paged["total"] == 3 and [p["id"] for p in paged["items"]] == [c["id"]]
    # zones_count reflects B2's zones
    db.add(Zone(photo_id=a["id"], label="floor", mask_key=f"orgs/{owner.org_id}/x.png"))
    db.commit()
    one = client.get(f"{API}/photos/{a['id']}", headers=owner.headers).json()
    assert one["zones_count"] == 1 and one["id"] == a["id"]
    # reorder + relabel
    patched = client.patch(f"{API}/photos/{c['id']}", json={"sort_order": 0, "shot_type": "entrance",
                                                           "area_label": "Pintu timur"}, headers=owner.headers)
    assert patched.status_code == 200, patched.text
    assert patched.json()["shot_type"] == "entrance" and patched.json()["area_label"] == "Pintu timur"
    order = [p["id"] for p in client.get(url, headers=owner.headers).json()["items"]]
    assert order == [a["id"], c["id"], b["id"]]  # sort_order 0 (created first), 0, 1
    assert client.patch(f"{API}/photos/{c['id']}", json={"area_label": ""}, headers=owner.headers
                        ).json()["area_label"] is None
    for bad in ({"shot_type": "x"}, {"sort_order": -2}, {"width": 5}):
        assert client.patch(f"{API}/photos/{c['id']}", json=bad, headers=owner.headers).status_code == 422
    # soft delete
    assert client.delete(f"{API}/photos/{b['id']}", headers=owner.headers).status_code == 200
    assert client.get(f"{API}/photos/{b['id']}", headers=owner.headers).status_code == 404
    assert client.delete(f"{API}/photos/{b['id']}", headers=owner.headers).status_code == 404
    assert client.get(url, headers=owner.headers).json()["total"] == 2
    db.expire_all()
    assert db.get(VenuePhoto, b["id"]).deleted_at is not None


def test_photo_cross_org_and_roles(
    client: Any, owner: Any, other_org: Any, make_member: Any, create_venue: Any, upload_photo: Any
) -> None:
    venue = create_venue(owner)
    photo = upload_photo(owner, venue["id"], np.full((240, 320, 3), 90, np.uint8))
    for method, path, kwargs in (
        ("get", f"/photos/{photo['id']}", {}),
        ("patch", f"/photos/{photo['id']}", {"json": {"area_label": "x"}}),
        ("delete", f"/photos/{photo['id']}", {}),
        ("post", f"/photos/{photo['id']}/reanalyze", {}),
    ):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404, (method, path)
        assert response.json()["error"]["code"] == "photo.not_found"
    crew = make_member("crew")
    assert client.get(f"{API}/photos/{photo['id']}", headers=crew.headers).status_code == 200
    assert client.patch(f"{API}/photos/{photo['id']}", json={"area_label": "x"},
                        headers=crew.headers).status_code == 403
    assert client.delete(f"{API}/photos/{photo['id']}", headers=crew.headers).status_code == 403
    assert client.post(f"{API}/photos/{photo['id']}/reanalyze", headers=crew.headers).status_code == 403


def test_photos_of_deleted_venue_are_gone(client: Any, owner: Any, create_venue: Any, upload_photo: Any) -> None:
    venue = create_venue(owner)
    photo = upload_photo(owner, venue["id"], np.full((240, 320, 3), 90, np.uint8))
    client.delete(f"{API}/venues/{venue['id']}", headers=owner.headers)
    assert client.get(f"{API}/photos/{photo['id']}", headers=owner.headers).status_code == 404


# =============================================================================================
# grantees (DV-FR-02/94)
# =============================================================================================
def test_grantee_photo_visibility_and_upload_levels(
    client: Any, owner: Any, other_org: Any, create_venue: Any, upload_photo: Any, jpeg_bytes: Any
) -> None:
    from conftest import register_actor

    third = register_actor(client, org_name="Third Decor")
    viewer = register_actor(client, org_name="Viewer Decor")
    venue = create_venue(owner)
    owners_photo = upload_photo(owner, venue["id"], np.full((240, 320, 3), 60, np.uint8))
    grant(client, owner, venue["id"], other_org, "use")
    grant(client, owner, venue["id"], third, "use")
    grant(client, owner, venue["id"], viewer, "view")
    # view-level cannot upload, use-level can
    response = _upload(client, viewer, venue["id"], jpeg_bytes())
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    mine = _upload(client, other_org, venue["id"], jpeg_bytes(np.full((240, 320, 3), 70, np.uint8)))
    assert mine.status_code == 201, mine.text
    mine = mine.json()
    assert mine["org_id"] == other_org.org_id and mine["own"] is True
    assert _key_of(mine["image_url"]).startswith(f"orgs/{other_org.org_id}/venues/{venue['id']}/photos/")
    url = f"{API}/venues/{venue['id']}/photos"
    ids = lambda actor: {p["id"] for p in client.get(url, headers=actor.headers).json()["items"]}  # noqa: E731
    assert ids(owner) == {owners_photo["id"], mine["id"]}
    assert ids(other_org) == {owners_photo["id"], mine["id"]}
    assert ids(third) == {owners_photo["id"]}  # never another grantee's photos
    assert ids(viewer) == {owners_photo["id"]}
    assert client.get(f"{API}/photos/{mine['id']}", headers=third.headers).status_code == 404
    owner_view = client.get(f"{API}/photos/{mine['id']}", headers=owner.headers).json()
    assert owner_view["own"] is False
    # grantees manage their own uploads, cannot delete the owner's photos; the owner can delete everything
    assert client.patch(f"{API}/photos/{mine['id']}", json={"area_label": "Booth kami"},
                        headers=other_org.headers).status_code == 200
    response = client.patch(f"{API}/photos/{owners_photo['id']}", json={"area_label": "x"}, headers=other_org.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    response = client.delete(f"{API}/photos/{owners_photo['id']}", headers=other_org.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    assert client.delete(f"{API}/photos/{mine['id']}", headers=owner.headers).status_code == 200
    detail = client.get(f"{API}/venues/{venue['id']}", headers=third.headers).json()
    assert detail["photo_count"] == 1 and detail["access_level"] == "use"


def test_edit_level_grantee_may_edit_but_not_delete_owner_photos(
    client: Any, owner: Any, other_org: Any, create_venue: Any, upload_photo: Any
) -> None:
    venue = create_venue(owner)
    photo = upload_photo(owner, venue["id"], np.full((240, 320, 3), 60, np.uint8))
    grant(client, owner, venue["id"], other_org, "edit")
    assert client.patch(f"{API}/photos/{photo['id']}", json={"area_label": "Sisi kiri"},
                        headers=other_org.headers).status_code == 200
    assert client.delete(f"{API}/photos/{photo['id']}", headers=other_org.headers).status_code == 403


# =============================================================================================
# re-analysis
# =============================================================================================
def test_reanalyze_runs_the_job_again(
    client: Any, owner: Any, create_venue: Any, upload_photo: Any, analysis_calls: list, db: Any
) -> None:
    from app.db.models import VenuePhoto

    venue = create_venue(owner)
    photo = upload_photo(owner, venue["id"], np.full((240, 320, 3), 90, np.uint8))
    row = db.get(VenuePhoto, photo["id"])
    row.analysis_status, row.analysis_error = "failed", "segmentation crashed"
    db.commit()
    response = client.post(f"{API}/photos/{photo['id']}/reanalyze", headers=owner.headers)
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["type"] == "photo.analyze" and job["entity_type"] == "venue_photo" and job["entity_id"] == photo["id"]
    assert job["status"] == "succeeded"  # the stub ran inline (JOBS_EAGER)
    assert len(analysis_calls) == 2 and analysis_calls[-1]["payload"] == {"photo_id": photo["id"]}
    db.expire_all()
    assert db.get(VenuePhoto, photo["id"]).analysis_status == "pending"  # reset for the new run
    assert db.get(VenuePhoto, photo["id"]).analysis_error is None


def test_reanalyze_is_deduplicated_while_queued(
    client: Any, owner: Any, create_venue: Any, jpeg_bytes: Any, monkeypatch: Any, db: Any
) -> None:
    from app.db.models import Job

    monkeypatch.setenv("JOBS_EAGER", "false")
    reset_settings()
    venue = create_venue(owner)
    photo = _upload(client, owner, venue["id"], jpeg_bytes()).json()
    assert photo["analysis_status"] == "pending" and photo["job_id"]
    first = client.post(f"{API}/photos/{photo['id']}/reanalyze", headers=owner.headers).json()
    second = client.post(f"{API}/photos/{photo['id']}/reanalyze", headers=owner.headers).json()
    assert first["id"] == second["id"] == photo["job_id"] and first["status"] == "queued"
    assert db.scalar(select(func.count(Job.id)).where(Job.type == "photo.analyze")) == 1


def test_upload_survives_an_analysis_failure(
    client: Any, owner: Any, create_venue: Any, jpeg_bytes: Any, db: Any
) -> None:
    """With B2's handler failing (or missing) the upload still succeeds; the job records the failure."""
    from app.db.models import Job
    from app.jobs import registry

    def broken(ctx: Any) -> dict:
        raise RuntimeError("model crashed")

    registry.unregister_handler("photo.analyze")
    registry.register_handler("photo.analyze", broken)
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], jpeg_bytes())
    assert response.status_code == 201, response.text
    job = db.get(Job, response.json()["job_id"])
    assert job.status == "failed" and job.error["code"] == "job.failed"  # eager mode retries, then fails
    assert response.json()["analysis_status"] == "pending"
