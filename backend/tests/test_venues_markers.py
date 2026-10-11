"""B1 markers (DV-FR-100/102): codes, primary marker, default poses, posters (QR / ArUco decode), A4 print PDF,
grantee permissions."""

from __future__ import annotations

import base64
import math
import re
import zlib
from typing import Any

import cv2
import numpy as np
import pytest
from conftest import API, register_actor
from test_venues_support import analysis_stub, grant

from app.services.venues import markers as marker_svc
from app.services.venues import posters


@pytest.fixture(autouse=True)
def _stub_analysis() -> Any:
    with analysis_stub() as calls:
        yield calls


def _gray(png: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    assert img is not None
    return img


def _decode_qr(gray: np.ndarray) -> str:
    data, _points, _ = cv2.QRCodeDetector().detectAndDecode(gray)
    return data


def _detect_aruco(gray: np.ndarray) -> list[int]:
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    _corners, ids, _rejected = cv2.aruco.ArucoDetector(dictionary, cv2.aruco.DetectorParameters()).detectMarkers(gray)
    return [] if ids is None else [int(i) for i in ids.ravel()]


def _markers_url(venue_id: str) -> str:
    return f"{API}/venues/{venue_id}/markers"


# =============================================================================================
# pure helpers
# =============================================================================================
def test_default_pose_follows_the_venue_frame_convention() -> None:
    position, rotation = marker_svc.default_pose("wall")
    assert position == [0.0, 1.5, 0.0] and rotation == [0.0, 0.0, 0.0, 1.0]
    assert marker_svc.default_pose("stand", 1.2) == ([0.0, 1.2, 0.0], [0.0, 0.0, 0.0, 1.0])
    position, rotation = marker_svc.default_pose("floor", 2.0)
    assert position == [0.0, 0.0, 0.0]
    x, y, z, w = rotation
    assert math.isclose(math.sqrt(x * x + y * y + z * z + w * w), 1.0)
    # −90° about X: the printed face (+Z) points up (+Y), the top edge (+Y) points to −Z
    angle = 2 * math.atan2(-x, w)
    assert math.isclose(angle, math.pi / 2, abs_tol=1e-9) and y == 0 and z == 0
    rot = _quat_matrix(rotation)
    assert np.allclose(rot @ [0, 0, 1], [0, 1, 0]) and np.allclose(rot @ [0, 1, 0], [0, 0, -1])


def _quat_matrix(q: list[float]) -> np.ndarray:
    x, y, z, w = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def test_code_helpers() -> None:
    assert marker_svc.code_range("aruco") == (0, 49) and marker_svc.code_range("qr") == (0, 999)
    assert marker_svc.next_free_code({0, 1, 3}, "qr") == 2
    assert marker_svc.next_free_code(set(range(50)), "aruco") is None
    assert marker_svc.next_free_code(set(range(50)), "qr") == 50
    assert marker_svc.dictionary_for("aruco") == "DICT_4X4_50" and marker_svc.dictionary_for("qr") == "QR"


def test_poster_is_deterministic_textured_and_sized() -> None:
    url = posters.ar_url("venue-a", 3)
    a = posters.render_poster("venue-a", 3, "qr", url)
    assert a.shape == (posters.POSTER_PX, posters.POSTER_PX, 3) and a.dtype == np.uint8
    assert posters.POSTER_PX / posters.CODE_PX == pytest.approx(posters.TARGET_FACTOR)
    assert np.array_equal(a, posters.render_poster("venue-a", 3, "qr", url))  # deterministic
    b = posters.render_poster("venue-b", 3, "qr", posters.ar_url("venue-b", 3))
    width = (posters.POSTER_PX - posters.CODE_PX) // 2 - posters.QUIET_PX  # texture band
    band = (slice(0, width), slice(None))
    assert not np.array_equal(a[band], b[band])  # seeded by venue + code
    c = posters.render_poster("venue-a", 4, "qr", posters.ar_url("venue-a", 4))
    assert not np.array_equal(a[band], c[band])
    # high-texture border: many colours, strong local contrast, lots of edges
    border = np.concatenate([a[:width].reshape(-1, 3), a[-width:].reshape(-1, 3)])
    assert len(np.unique(border, axis=0)) > 200 and border.std() > 40
    edges = cv2.Canny(cv2.cvtColor(np.ascontiguousarray(a[:width]), cv2.COLOR_RGB2GRAY), 50, 150)
    assert (edges > 0).mean() > 0.02
    # white quiet zone around the code, code exactly the central 1/1.6
    start = (posters.POSTER_PX - posters.CODE_PX) // 2
    quiet = a[start - posters.QUIET_PX : start, start : start + posters.CODE_PX]
    assert (quiet == 255).all()
    code = a[start : start + posters.CODE_PX, start : start + posters.CODE_PX, 0]
    assert set(np.unique(code)) <= {0, 255} and code[:20, :20].max() == 0  # QR finder pattern corner


def test_render_poster_retries_deterministic_variants_until_verified(monkeypatch: Any, caplog: Any) -> None:
    seen: list[int] = []
    real = posters.poster_decodes

    def first_fails(rgb: np.ndarray, kind: str, code: int, payload: str) -> bool:
        seen.append(len(seen))
        return len(seen) > 1 and real(rgb, kind, code, payload)

    monkeypatch.setattr(posters, "poster_decodes", first_fails)
    url = posters.ar_url("venue-r", 9)
    img = posters.render_poster("venue-r", 9, "qr", url)
    assert len(seen) == 2 and _decode_qr(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)) == url
    monkeypatch.setattr(posters, "poster_decodes", lambda *a: False)
    with caplog.at_level("ERROR", logger="app.venues.posters"):
        fallback = posters.render_poster("venue-r", 9, "aruco", url)
    assert fallback.shape == (posters.POSTER_PX, posters.POSTER_PX, 3) and "could not be verified" in caplog.text


@pytest.mark.parametrize("seed", range(4))
def test_rendered_posters_decode(seed: int) -> None:
    venue_id = f"{seed:032x}"
    for code in (0, 7 + seed, 49):
        url = posters.ar_url(venue_id, code)
        qr = cv2.cvtColor(posters.render_poster(venue_id, code, "qr", url), cv2.COLOR_RGB2GRAY)
        assert _decode_qr(qr) == url
        aruco = cv2.cvtColor(posters.render_poster(venue_id, code, "aruco", url), cv2.COLOR_RGB2GRAY)
        assert _detect_aruco(aruco) == [code]


def test_print_plan_tiles_cover_the_poster_exactly() -> None:
    small = posters.plan_print(0.08)
    assert small.poster_mm == pytest.approx(128.0) and (small.rows, small.cols) == (1, 1) and small.pages == 2
    for size in (0.08, 0.1, 0.2, 0.35, 0.5, 1.0):
        plan = posters.plan_print(size)
        assert plan.poster_mm == pytest.approx(1600 * size)
        area = 0.0
        for tile in plan.tiles:
            assert tile.w_mm <= posters.TILE_MAX_W_MM + 1e-6 and tile.h_mm <= posters.TILE_MAX_H_MM + 1e-6
            assert tile.x_mm + tile.w_mm <= plan.poster_mm + 1e-6 and tile.y_mm + tile.h_mm <= plan.poster_mm + 1e-6
            area += tile.w_mm * tile.h_mm
        assert area == pytest.approx(plan.poster_mm**2)
        assert len({(t.row, t.col) for t in plan.tiles}) == len(plan.tiles) == plan.rows * plan.cols
    assert (posters.plan_print(0.2).rows, posters.plan_print(0.2).cols) == (2, 2)
    # a tile always fits on the A4 page with room for crop marks
    assert posters.TILE_MAX_W_MM + 2 * posters.CROP_MM <= posters.A4_W_MM - 2 * posters.MARGIN_MM + 1e-9


# =============================================================================================
# API
# =============================================================================================
def test_first_marker_defaults_poster_and_qr_payload(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    response = client.post(_markers_url(venue["id"]), json={"label": "Pintu utama"}, headers=owner.headers)
    assert response.status_code == 201, response.text
    marker = response.json()
    expected_url = f"http://localhost:5173/ar/venue/{venue['id']}?m=0"
    assert marker["code"] == 0 and marker["kind"] == "qr" and marker["dictionary"] == "QR"
    assert marker["size_m"] == 0.2 and marker["target_size_m"] == pytest.approx(0.32)
    assert marker["position"] == [0.0, 1.5, 0.0] and marker["rotation"] == [0.0, 0.0, 0.0, 1.0]
    assert marker["mount"] == "wall" and marker["is_primary"] is True and marker["label"] == "Pintu utama"
    assert marker["ar_url"] == expected_url and marker["pdf_filename"] == "marker-ballroom-melati-0.pdf"
    png = client.get(marker["poster_url"])
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    gray = _gray(png.content)
    assert gray.shape == (posters.POSTER_PX, posters.POSTER_PX)
    assert _decode_qr(gray) == expected_url
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["markers_count"] == 1 and detail["primary_marker_id"] == marker["id"]


def test_aruco_marker_poster_is_detected_with_its_id(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    marker = client.post(_markers_url(venue["id"]), json={"kind": "aruco", "code": 17, "size_m": 0.15,
                                                           "mount": "floor"}, headers=owner.headers).json()
    assert marker["dictionary"] == "DICT_4X4_50" and marker["target_size_m"] == pytest.approx(0.24)
    assert marker["position"] == [0.0, 0.0, 0.0] and marker["rotation"][0] == pytest.approx(-math.sqrt(0.5))
    image = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/image", headers=owner.headers)
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"
    assert _detect_aruco(_gray(image.content)) == [17]
    image_kind = client.post(_markers_url(venue["id"]), json={"kind": "image"}, headers=owner.headers).json()
    assert image_kind["code"] == 0 and image_kind["dictionary"] == "QR"
    assert _decode_qr(_gray(client.get(image_kind["poster_url"]).content)) == image_kind["ar_url"]


def test_codes_are_unique_auto_assigned_and_range_checked(
    client: Any, owner: Any, create_venue: Any, monkeypatch: Any
) -> None:
    venue = create_venue(owner)
    url = _markers_url(venue["id"])
    assert client.post(url, json={"code": 1}, headers=owner.headers).json()["code"] == 1
    assert client.post(url, json={}, headers=owner.headers).json()["code"] == 0
    assert client.post(url, json={}, headers=owner.headers).json()["code"] == 2
    response = client.post(url, json={"code": 2}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.marker_code_taken"
    assert "2" in response.json()["error"]["message"]
    response = client.post(url, json={"kind": "aruco", "code": 50}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "venue.marker_code_range"
    assert client.post(url, json={"code": 1000}, headers=owner.headers).status_code == 422
    assert client.post(url, json={"kind": "qr", "code": 999}, headers=owner.headers).status_code == 201
    # the same code may be used in another venue
    other = create_venue(owner, name="Aula")
    assert client.post(_markers_url(other["id"]), json={"code": 1}, headers=owner.headers).status_code == 201
    # exhausted ArUco codes
    monkeypatch.setattr(marker_svc, "ARUCO_MAX_CODE", 4)
    assert client.post(url, json={"kind": "aruco"}, headers=owner.headers).json()["code"] == 3
    assert client.post(url, json={"kind": "aruco"}, headers=owner.headers).json()["code"] == 4
    response = client.post(url, json={"kind": "aruco"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.marker_codes_exhausted"


def test_marker_body_validation(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = _markers_url(venue["id"])
    for bad in ({"size_m": 0.05}, {"size_m": 1.5}, {"rotation": [0, 0, 0, 0]}, {"rotation": [0, 0, 1]},
                {"position": [0, 1]}, {"position": [0, "a", 1]}, {"kind": "nfc"}, {"mount": "ceiling"},
                {"code": -1}, {"height_m": -1}, {"label": "x" * 121}, {"extra": 1}):
        response = client.post(url, json=bad, headers=owner.headers)
        assert response.status_code == 422, (bad, response.text)
    marker = client.post(url, json={"rotation": [0, 2, 0, 2], "position": [3, 1.2, -0.5]},
                         headers=owner.headers).json()
    assert marker["rotation"] == pytest.approx([0, math.sqrt(0.5), 0, math.sqrt(0.5)])  # normalized
    assert marker["position"] == [3.0, 1.2, -0.5]


def test_primary_marker_rules(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = _markers_url(venue["id"])
    first = client.post(url, json={}, headers=owner.headers).json()
    second = client.post(url, json={"is_primary": False}, headers=owner.headers).json()
    assert first["is_primary"] is True and second["is_primary"] is False
    third = client.post(url, json={"is_primary": True}, headers=owner.headers).json()
    assert third["is_primary"] is True

    def primaries() -> list[str]:
        return [m["id"] for m in client.get(url, headers=owner.headers).json()["items"] if m["is_primary"]]

    assert primaries() == [third["id"]]
    assert client.patch(f"{url}/{first['id']}", json={"is_primary": True}, headers=owner.headers).status_code == 200
    assert primaries() == [first["id"]]
    response = client.patch(f"{url}/{first['id']}", json={"is_primary": False}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.marker_primary_required"
    # deleting the primary promotes the oldest remaining marker
    assert client.delete(f"{url}/{first['id']}", headers=owner.headers).status_code == 200
    assert primaries() == [second["id"]]
    listed = client.get(url, headers=owner.headers).json()
    assert listed["total"] == 2 and [m["code"] for m in listed["items"]] == [1, 2]


def test_patch_marker_rerenders_poster_and_updates_pose(client: Any, owner: Any, create_venue: Any) -> None:
    from app.storage import get_storage

    venue = create_venue(owner)
    url = _markers_url(venue["id"])
    marker = client.post(url, json={"height_m": 1.6}, headers=owner.headers).json()
    assert marker["position"] == [0.0, 1.6, 0.0]
    old_key = marker["poster_url"].split("?")[0].removeprefix("/files/")
    patched = client.patch(f"{url}/{marker['id']}", json={"code": 5, "kind": "aruco", "label": "Pilar"},
                           headers=owner.headers)
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["code"] == 5 and body["kind"] == "aruco" and body["dictionary"] == "DICT_4X4_50"
    new_key = body["poster_url"].split("?")[0].removeprefix("/files/")
    assert new_key != old_key and not get_storage().exists(old_key) and get_storage().exists(new_key)
    assert _detect_aruco(_gray(get_storage().get(new_key))) == [5]
    # size or label changes keep the poster file (pixels depend on venue, code and kind only)
    same = client.patch(f"{url}/{marker['id']}", json={"size_m": 0.3}, headers=owner.headers).json()
    assert same["poster_url"].split("?")[0] == body["poster_url"].split("?")[0] and same["target_size_m"] == 0.48
    # changing the mount resets the pose to that mount's default (keeping x/z)
    moved = client.patch(f"{url}/{marker['id']}", json={"position": [2, 1.6, 4]}, headers=owner.headers).json()
    floor = client.patch(f"{url}/{marker['id']}", json={"mount": "floor"}, headers=owner.headers).json()
    assert moved["position"] == [2.0, 1.6, 4.0]
    assert floor["position"] == [2.0, 0.0, 4.0] and floor["rotation"][0] == pytest.approx(-math.sqrt(0.5))
    wall = client.patch(f"{url}/{marker['id']}", json={"mount": "wall", "height_m": 2.0}, headers=owner.headers).json()
    assert wall["position"] == [2.0, 2.0, 4.0] and wall["rotation"] == [0.0, 0.0, 0.0, 1.0]
    second = client.post(url, json={}, headers=owner.headers).json()
    response = client.patch(f"{url}/{second['id']}", json={"code": 5}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.marker_code_taken"
    response = client.patch(f"{url}/{marker['id']}", json={"code": 60}, headers=owner.headers)  # aruco range
    assert response.status_code == 422 and response.json()["error"]["code"] == "venue.marker_code_range"


def test_image_and_pdf_are_regenerated_when_missing(client: Any, owner: Any, create_venue: Any, db: Any) -> None:
    from app.db.models import VenueMarker
    from app.storage import get_storage

    venue = create_venue(owner)
    marker = client.post(_markers_url(venue["id"]), json={}, headers=owner.headers).json()
    row = db.get(VenueMarker, marker["id"])
    get_storage().delete(row.image_key)
    image = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/image", headers=owner.headers)
    assert image.status_code == 200 and _decode_qr(_gray(image.content)) == marker["ar_url"]
    db.expire_all()
    assert get_storage().exists(db.get(VenueMarker, marker["id"]).image_key)
    pdf = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/print", headers=owner.headers)
    assert pdf.status_code == 200
    db.expire_all()
    pdf_key = db.get(VenueMarker, marker["id"]).pdf_key
    assert pdf_key and get_storage().exists(pdf_key)
    get_storage().delete(pdf_key)
    again = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/print", headers=owner.headers)
    assert again.status_code == 200 and again.content[:5] == b"%PDF-"
    # a renamed venue gets a fresh PDF (venue name is printed)
    client.patch(f"{API}/venues/{venue['id']}", json={"name": "Ballroom Anggrek"}, headers=owner.headers)
    renamed = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/print", headers=owner.headers)
    assert "marker-ballroom-anggrek-0.pdf" in renamed.headers["content-disposition"]
    db.expire_all()
    new_key = db.get(VenueMarker, marker["id"]).pdf_key
    assert new_key != pdf_key and not get_storage().exists(pdf_key)


def _pdf_streams(pdf: bytes) -> list[bytes]:
    """Decoded PDF streams (reportlab writes ASCII85 + Flate)."""
    out = []
    for match in re.finditer(rb">>\s*stream\r?\n(.*?)endstream", pdf, re.S):
        raw = match.group(1).strip()
        if raw.endswith(b"~>"):
            raw = base64.a85decode(raw[:-2], adobe=False)
        try:
            out.append(zlib.decompress(raw))
        except zlib.error:
            out.append(raw)
    return out


def _image_placements(pdf: bytes) -> list[tuple[float, float, float, float]]:
    placements = []
    for stream in _pdf_streams(pdf):
        for m in re.finditer(rb"([\d.\-]+) 0 0 ([\d.\-]+) ([\d.\-]+) ([\d.\-]+) cm\s*/FormXob", stream):
            placements.append(tuple(float(v) for v in m.groups()))
    return placements


@pytest.mark.parametrize(("size_m", "tiles"), [(0.2, 4), (0.08, 1)])
def test_print_pdf_is_a4_with_the_poster_at_exact_size(
    client: Any, owner: Any, create_venue: Any, size_m: float, tiles: int
) -> None:
    venue = create_venue(owner)
    marker = client.post(_markers_url(venue["id"]), json={"size_m": size_m, "label": "Lobi"},
                         headers=owner.headers).json()
    response = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/print", headers=owner.headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment") and "marker-ballroom-melati-0.pdf" in disposition
    pdf = response.content
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    media_boxes = re.findall(rb"/MediaBox \[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", pdf)
    assert len(media_boxes) == 1 + tiles  # instruction page + tiles
    for w, h in media_boxes:
        assert float(w) == pytest.approx(595.2756, abs=0.01) and float(h) == pytest.approx(841.8898, abs=0.01)
    poster_pt = 1.6 * size_m * 1000 * 72 / 25.4
    placements = _image_placements(pdf)
    full_size = [p for p in placements if p[0] == pytest.approx(poster_pt, abs=0.01)]
    assert len(full_size) == tiles and all(p[1] == pytest.approx(poster_pt, abs=0.01) for p in full_size)
    text = b"".join(_pdf_streams(pdf))
    for needle in (b"AR marker 0", b"Lobi", b"Ballroom Melati", b"10 cm", b"Harus tepat 10 cm", b"English",
                   b"Bahasa Indonesia", marker["ar_url"].encode()):
        assert needle in text, needle


def test_print_pdf_of_large_marker_lists_tiles(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    marker = client.post(_markers_url(venue["id"]), json={"size_m": 0.5, "mount": "floor", "kind": "aruco"},
                         headers=owner.headers).json()
    pdf = client.get(f"{_markers_url(venue['id'])}/{marker['id']}/print", headers=owner.headers).content
    plan = posters.plan_print(0.5)
    assert len(re.findall(rb"/MediaBox", pdf)) == plan.pages
    text = b"".join(_pdf_streams(pdf))
    assert f"Tile {len(plan.tiles)} / {len(plan.tiles)}".encode() in text
    assert b"Trim" in text and b"Potong" in text and b"primary" in text  # tiling + floor mounting texts


# =============================================================================================
# permissions
# =============================================================================================
def test_marker_permissions_for_grantees_and_roles(
    client: Any, owner: Any, other_org: Any, make_member: Any, create_venue: Any
) -> None:
    venue = create_venue(owner)
    url = _markers_url(venue["id"])
    marker = client.post(url, json={}, headers=owner.headers).json()
    viewer = register_actor(client, org_name="Viewer Decor")
    user = register_actor(client, org_name="User Decor")
    grant(client, owner, venue["id"], viewer, "view")
    grant(client, owner, venue["id"], user, "use")
    grant(client, owner, venue["id"], other_org, "edit")
    for actor in (viewer, user):
        assert client.get(url, headers=actor.headers).json()["total"] == 1
        assert client.get(f"{url}/{marker['id']}/image", headers=actor.headers).status_code == 200
        response = client.post(url, json={}, headers=actor.headers)
        assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
        assert client.patch(f"{url}/{marker['id']}", json={"label": "x"}, headers=actor.headers).status_code == 403
        assert client.delete(f"{url}/{marker['id']}", headers=actor.headers).status_code == 403
    assert client.get(f"{url}/{marker['id']}/print", headers=viewer.headers).status_code == 200
    # edit-level grantee edits markers
    created = client.post(url, json={"label": "Dari WO"}, headers=other_org.headers)
    assert created.status_code == 201 and created.json()["is_primary"] is False
    assert client.patch(f"{url}/{created.json()['id']}", json={"position": [1, 1.5, 0]},
                        headers=other_org.headers).status_code == 200
    assert client.patch(f"{url}/{marker['id']}", json={"label": "Utama"}, headers=other_org.headers).status_code == 200
    assert client.delete(f"{url}/{created.json()['id']}", headers=other_org.headers).status_code == 200
    # roles
    crew = make_member("crew")
    assert client.get(url, headers=crew.headers).status_code == 200
    assert client.post(url, json={}, headers=crew.headers).status_code == 403
    # cross-org and wrong venue
    stranger = register_actor(client, org_name="Stranger")
    assert client.get(url, headers=stranger.headers).status_code == 404
    assert client.get(f"{url}/{marker['id']}/print", headers=stranger.headers).status_code == 404
    another = create_venue(owner, name="Aula")
    response = client.patch(f"{_markers_url(another['id'])}/{marker['id']}", json={"label": "x"}, headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.marker_not_found"
    assert client.get(f"{url}/nope/image", headers=owner.headers).status_code == 404


def test_official_venue_markers_are_read_only_for_grantees(client: Any, other_org: Any) -> None:
    hotel = register_actor(client, org_name="Hotel Mulia", org_kind="venue_owner")
    venue = client.post(f"{API}/venues", json={"name": "Grand Ballroom", "is_official": True},
                        headers=hotel.headers).json()
    url = _markers_url(venue["id"])
    marker = client.post(url, json={}, headers=hotel.headers).json()
    grant(client, hotel, venue["id"], other_org, "edit")
    assert client.get(url, headers=other_org.headers).json()["items"][0]["id"] == marker["id"]
    for method, path, kwargs in (
        ("post", url, {"json": {}}),
        ("patch", f"{url}/{marker['id']}", {"json": {"label": "x"}}),
        ("delete", f"{url}/{marker['id']}", {}),
        ("post", f"{API}/venues/{venue['id']}/alignment-points", {"json": {"label": "A", "position": [0, 0, 0]}}),
        ("put", f"{API}/venues/{venue['id']}/frame", {"json": {"frame_source": "manual"}}),
    ):
        response = getattr(client, method)(path, headers=other_org.headers, **kwargs)
        assert response.status_code == 403, (method, path, response.text)
        assert response.json()["error"]["code"] == "venue.official_read_only"
    # non-structural edits are still allowed at edit level
    assert client.patch(f"{API}/venues/{venue['id']}", json={"notes": {"other": "Catatan WO"}},
                        headers=other_org.headers).status_code == 200
