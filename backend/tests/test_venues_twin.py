"""B1 venue twin (DV-FR-04/95): GLB validation, metadata, bounds in the venue frame, replace/delete, visibility."""

from __future__ import annotations

import json
import struct
from typing import Any

import numpy as np
import pytest
from conftest import API, register_actor
from test_venues_support import grant

from app.services.venues import twins as twin_svc


def _box_glb(extents: tuple[float, float, float] = (10.0, 4.0, 20.0), center: tuple[float, float, float] = (0, 2, 0)) -> bytes:
    import trimesh

    mesh = trimesh.creation.box(extents=extents)
    mesh.apply_translation(center)
    return trimesh.Scene(mesh).export(file_type="glb")


def _upload(client: Any, actor: Any, venue_id: str, payload: bytes, metadata: Any = None) -> Any:
    data = {}
    if metadata is not None:
        data["metadata"] = metadata if isinstance(metadata, str) else json.dumps(metadata)
    return client.post(f"{API}/venues/{venue_id}/twin", files={"file": ("twin.glb", payload, "model/gltf-binary")},
                       data=data, headers=actor.headers)


def test_upload_get_replace_and_delete_twin(client: Any, owner: Any, create_venue: Any) -> None:
    from app.storage import get_storage

    venue = create_venue(owner)
    glb = _box_glb()
    response = _upload(client, owner, venue["id"], glb)
    assert response.status_code == 201, response.text
    twin = response.json()
    assert twin["venue_id"] == venue["id"] and twin["status"] == "ready" and twin["source"] == "upload"
    assert twin["read_only"] is False and twin["size_bytes"] == len(glb)
    meta = twin["metadata"]
    assert meta["units"] == "m" and meta["up_axis"] == "Y" and meta["to_venue"] == [1, 0, 0, 0, 0, 1, 0, 0,
                                                                                    0, 0, 1, 0, 0, 0, 0, 1]
    assert meta["bounds"] == {"min": [-5.0, 0.0, -10.0], "max": [5.0, 4.0, 10.0], "size": [10.0, 4.0, 20.0]}
    assert meta["model_bounds"] == meta["bounds"]
    download = client.get(twin["glb_url"])
    assert download.status_code == 200 and download.content == glb
    assert download.headers["content-type"] == "model/gltf-binary"
    assert client.get(f"{API}/venues/{venue['id']}/twin", headers=owner.headers).json()["id"] == twin["id"]
    assert client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()["has_twin"] is True
    # replacing deletes the previous file
    old_key = twin["glb_url"].split("?")[0].removeprefix("/files/")
    replaced = _upload(client, owner, venue["id"], _box_glb((6, 3, 8)), {"source": "prd2_import"}).json()
    assert replaced["id"] != twin["id"] and replaced["source"] == "prd2_import"
    assert not get_storage().exists(old_key)
    assert client.get(f"{API}/venues/{venue['id']}/twin", headers=owner.headers).json()["id"] == replaced["id"]
    # frame from the twin, then delete → frame falls back to none
    framed = client.put(f"{API}/venues/{venue['id']}/frame", json={"frame_source": "twin"}, headers=owner.headers)
    assert framed.status_code == 200 and framed.json()["twin_id"] == replaced["id"]
    assert client.delete(f"{API}/venues/{venue['id']}/twin", headers=owner.headers).status_code == 200
    response = client.get(f"{API}/venues/{venue['id']}/twin", headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.twin_not_found"
    assert client.delete(f"{API}/venues/{venue['id']}/twin", headers=owner.headers).status_code == 404
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["frame_source"] == "none" and detail["has_twin"] is False


def test_metadata_units_up_axis_and_transform_give_venue_bounds(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    # a Z-up model in centimetres: 1000 × 2000 × 400 cm box standing on z = 0
    glb = _box_glb((1000.0, 2000.0, 400.0), (0.0, 0.0, 200.0))
    to_venue = [1, 0, 0, 3,
                0, 1, 0, 0,
                0, 0, 1, -2,
                0, 0, 0, 1]
    twin = _upload(client, owner, venue["id"], glb, {"units": "cm", "up_axis": "Z", "to_venue": to_venue}).json()
    bounds = twin["metadata"]["bounds"]
    # cm → m, then (x, y, z) → (x, z, −y), then translate by (3, 0, −2)
    assert bounds["min"] == pytest.approx([-2.0, 0.0, -12.0]) and bounds["max"] == pytest.approx([8.0, 4.0, 8.0])
    assert bounds["size"] == pytest.approx([10.0, 4.0, 20.0])
    assert twin["metadata"]["model_bounds"]["size"] == pytest.approx([1000.0, 2000.0, 400.0])
    assert twin["metadata"]["units"] == "cm" and twin["metadata"]["up_axis"] == "Z"


def test_venue_bounds_unit() -> None:
    meta = twin_svc.TwinMetadataIn(units="mm", up_axis="Y", to_venue=[0, 0, 1, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 0, 1])
    bounds = twin_svc.venue_bounds([0, 0, 0], [1000, 2000, 3000], meta)  # rotate 90° about Y
    assert bounds["min"] == pytest.approx([0.0, 0.0, -1.0]) and bounds["max"] == pytest.approx([3.0, 2.0, 0.0])


@pytest.mark.parametrize(
    ("mutate", "status", "code"),
    [
        (lambda glb: b"GLTF" + glb[4:], 415, "venue.twin_invalid"),
        (lambda glb: b"PK\x03\x04" + b"0" * 64, 415, "venue.twin_invalid"),
        (lambda glb: b"", 415, "venue.twin_invalid"),
        (lambda glb: glb[:4] + struct.pack("<I", 1) + glb[8:], 415, "venue.twin_unsupported_version"),
        (lambda glb: glb[:-16], 422, "venue.twin_length_mismatch"),
        (lambda glb: glb + b"\x00" * 8, 422, "venue.twin_length_mismatch"),
        (lambda glb: b"glTF" + struct.pack("<II", 2, 36) + struct.pack("<II", 16, 0x4E4F534A) + b"{not json!!}    ",
         422, "venue.twin_unreadable"),
    ],
)
def test_glb_validation_errors(client: Any, owner: Any, create_venue: Any, mutate: Any, status: int,
                               code: str) -> None:
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], mutate(_box_glb()))
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert client.get(f"{API}/venues/{venue['id']}/twin", headers=owner.headers).status_code == 404


def test_glb_without_geometry_is_rejected(client: Any, owner: Any, create_venue: Any) -> None:
    gltf = json.dumps({"asset": {"version": "2.0"}, "scenes": [{"nodes": []}], "scene": 0}).encode()
    gltf += b" " * (-len(gltf) % 4)
    glb = b"glTF" + struct.pack("<II", 2, 12 + 8 + len(gltf)) + struct.pack("<II", len(gltf), 0x4E4F534A) + gltf
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], glb)
    assert response.status_code == 422 and response.json()["error"]["code"] in ("venue.twin_empty",
                                                                                  "venue.twin_unreadable")


@pytest.mark.parametrize(
    "metadata",
    [
        "not json",
        "[1, 2]",
        {"units": "inch"},
        {"up_axis": "X"},
        {"to_venue": [1, 0, 0]},
        {"to_venue": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1]},  # not affine
        {"to_venue": [0] * 15 + [1]},  # singular
        {"source": "scan"},
        {"bounds": {}},
    ],
)
def test_invalid_metadata_is_422(client: Any, owner: Any, create_venue: Any, metadata: Any) -> None:
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], _box_glb(), metadata)
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "venue.twin_invalid_metadata" and error["message"]


def test_twin_size_limit(client: Any, owner: Any, create_venue: Any, monkeypatch: Any) -> None:
    import app.api.routers.venues as venues_router

    glb = _box_glb()
    monkeypatch.setattr(venues_router, "MAX_TWIN_BYTES", len(glb) - 1)
    venue = create_venue(owner)
    response = _upload(client, owner, venue["id"], glb)
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    monkeypatch.setattr(venues_router, "MAX_TWIN_BYTES", 1000)  # Content-Length check before parsing
    response = _upload(client, owner, venue["id"], glb + b"0" * 200_000)
    assert response.status_code == 413


def test_twin_permissions_and_official_visibility(
    client: Any, owner: Any, other_org: Any, make_member: Any, create_venue: Any
) -> None:
    venue = create_venue(owner)
    assert _upload(client, owner, venue["id"], _box_glb()).status_code == 201
    grant(client, owner, venue["id"], other_org, "edit")
    # non-official venue: grantees do not see the twin and cannot upload one
    response = client.get(f"{API}/venues/{venue['id']}/twin", headers=other_org.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.twin_not_found"
    assert client.get(f"{API}/venues/{venue['id']}", headers=other_org.headers).json()["has_twin"] is False
    response = _upload(client, other_org, venue["id"], _box_glb())
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    assert client.delete(f"{API}/venues/{venue['id']}/twin", headers=other_org.headers).status_code == 403
    crew = make_member("crew")
    assert client.get(f"{API}/venues/{venue['id']}/twin", headers=crew.headers).status_code == 200
    assert _upload(client, crew, venue["id"], _box_glb()).status_code == 403
    # official venue: grantees see the twin read-only and may use it as frame source only via the owner
    hotel = register_actor(client, org_name="Hotel Mulia", org_kind="venue_owner")
    official = client.post(f"{API}/venues", json={"name": "Grand Ballroom", "is_official": True},
                           headers=hotel.headers).json()
    _upload(client, hotel, official["id"], _box_glb())
    grant(client, hotel, official["id"], other_org, "view")
    seen = client.get(f"{API}/venues/{official['id']}/twin", headers=other_org.headers)
    assert seen.status_code == 200 and seen.json()["read_only"] is True
    assert client.get(seen.json()["glb_url"]).status_code == 200
    listed = client.get(f"{API}/venues/shared-with-me", headers=other_org.headers).json()["items"]
    assert {v["id"]: v["has_twin"] for v in listed} == {venue["id"]: False, official["id"]: True}
    stranger = register_actor(client, org_name="Stranger")
    assert client.get(f"{API}/venues/{official['id']}/twin", headers=stranger.headers).status_code == 404


def test_parse_glb_header_unit() -> None:
    glb = _box_glb()
    version, length = twin_svc.parse_glb_header(glb)
    assert version == 2 and length == len(glb)
    lo, hi = twin_svc.validate_glb(glb)
    assert np.allclose(lo, [-5, 0, -10]) and np.allclose(hi, [5, 4, 10])
