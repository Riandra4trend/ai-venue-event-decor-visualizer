"""B9 shared test helpers (ORM factories for AR scenes) + unit tests of ``app.services.ar.common``.

Other ``test_ar_*`` modules import the helpers: ``from test_ar_common import seed_scene, ...``.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import timedelta
from typing import Any

import anyio
import pytest
from conftest import orm_event, orm_item, orm_scene, orm_venue

from app.core.ids import new_token
from app.core.security import hash_password, hash_token
from app.core.timeutil import utcnow
from app.db.models import (
    AlignmentPoint,
    CatalogItem,
    CatalogVariant,
    DesignAsset,
    PlacedItem,
    ShareLink,
    Twin,
    VenueMarker,
    Voter,
)
from app.services.ar import common
from app.storage import get_storage

GLB_BYTES = b"glTF" + b"\x02\x00\x00\x00" + b"\x00" * 120
USDZ_BYTES = b"PK\x03\x04" + b"\x00" * 60
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


# ---------------------------------------------------------------------------------------------
# factories (the caller commits)
# ---------------------------------------------------------------------------------------------
def put_file(key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    get_storage().put(key, data, content_type)
    return key


def seed_scene(
    db: Any, org_id: str, *, status: str = "draft", label: str = "A", dimensions: dict[str, Any] | None = None,
    venue: Any = None, **scene_fields: Any,
) -> tuple[Any, Any, Any]:
    """Venue (30 × 40 m unless *dimensions*) + event + scene → ``(venue, event, scene)``."""
    if venue is None:
        venue = orm_venue(db, org_id, dimensions=dimensions if dimensions is not None else
                          {"width_m": 30.0, "length_m": 40.0, "ceiling_height_m": 8.0})
    event = orm_event(db, org_id, venue)
    scene = orm_scene(db, event, label=label, name=f"Option {label}", status=status, **scene_fields)
    return venue, event, scene


def add_scene(db: Any, event: Any, label: str, status: str = "draft", **fields: Any) -> Any:
    return orm_scene(db, event, label=label, name=f"Option {label}", status=status, **fields)


def catalog_item(
    db: Any, org_id: str, *, name: str = "Red Rose Arch", category: str = "arch", colors: list[Any] | None = None,
    dimensions: dict[str, Any] | None = None, **fields: Any,
) -> CatalogItem:
    return orm_item(db, org_id, name=name, category=category, colors=colors or [], dimensions=dimensions or {},
                    **fields)


def asset_for(db: Any, item: CatalogItem, *, model_status: str = "ready", glb: bool = True, usdz: bool = False,
              cutout: bool = True, real_size: dict[str, Any] | None = None, deleted: bool = False) -> DesignAsset:
    asset_id = uuid.uuid4().hex
    base = f"orgs/{item.org_id}/assets/{asset_id}"
    asset = DesignAsset(
        id=asset_id,
        org_id=item.org_id,
        item_id=item.id,
        kind="item",
        glb_key=put_file(f"{base}/model.glb", GLB_BYTES, "model/gltf-binary") if glb else None,
        usdz_key=put_file(f"{base}/model.usdz", USDZ_BYTES, "model/vnd.usdz+zip") if usdz else None,
        cutout_key=put_file(f"{base}/cutout.png", PNG_BYTES, "image/png") if cutout else None,
        cutout_status="ready" if cutout else "none",
        model3d_status=model_status,
        real_size=real_size or {},
        deleted_at=utcnow() if deleted else None,
    )
    db.add(asset)
    db.flush()
    item.asset_id = asset.id
    db.flush()
    return asset


def variant_for(db: Any, item: CatalogItem, *, name: str = "Putih", color_hex: str | None = "#FFFFFF",
                image: bool = False) -> CatalogVariant:
    variant = CatalogVariant(item_id=item.id, name=name, color_hex=color_hex)
    if image:
        variant.image_key = put_file(f"orgs/{item.org_id}/assets/variants/{uuid.uuid4().hex}.png", PNG_BYTES,
                                     "image/png")
    db.add(variant)
    db.flush()
    return variant


def place(db: Any, scene: Any, item: CatalogItem, *, position: list[float] | None = None, space: str = "venue3d",
          **fields: Any) -> PlacedItem:
    placed = PlacedItem(
        scene_id=scene.id,
        catalog_item_id=item.id,
        space=space,
        position=position if position is not None else ([0.0, 0.0, 0.0] if space == "venue3d" else [0.5, 0.8]),
        rotation=fields.pop("rotation", [0.0, 0.0, 0.0, 1.0] if space == "venue3d" else [0.0]),
        scale=fields.pop("scale", [1.0, 1.0, 1.0]),
        **fields,
    )
    db.add(placed)
    db.flush()
    return placed


def marker(db: Any, venue: Any, *, code: int = 1, size_m: float = 0.2, is_primary: bool = True,
           label: str | None = "Main marker", position: list[float] | None = None, image: bool = True) -> VenueMarker:
    row = VenueMarker(
        venue_id=venue.id,
        code=code,
        size_m=size_m,
        is_primary=is_primary,
        label=label,
        position=position or [0.0, 1.5, 0.0],
        image_key=put_file(f"orgs/{venue.owner_org_id}/venues/{venue.id}/markers/{code}.png", PNG_BYTES, "image/png")
        if image else None,
    )
    db.add(row)
    db.flush()
    return row


def alignment_point(db: Any, venue: Any, label: str, position: list[float]) -> AlignmentPoint:
    row = AlignmentPoint(venue_id=venue.id, label=label, position=position)
    db.add(row)
    db.flush()
    return row


def twin(db: Any, venue: Any, *, status: str = "ready", meta: dict[str, Any] | None = None) -> Twin:
    key = put_file(f"orgs/{venue.owner_org_id}/venues/{venue.id}/twin/{uuid.uuid4().hex}.glb", GLB_BYTES,
                   "model/gltf-binary")
    row = Twin(venue_id=venue.id, glb_key=key, status=status, source="upload",
               meta=meta if meta is not None else {"units": "m", "up_axis": "Y"})
    db.add(row)
    db.flush()
    return row


def share_link(db: Any, event: Any, *, permissions: dict[str, Any] | None = None, scene_ids: list[str] | None = None,
               expires_in: timedelta | None = None, pin: str | None = None) -> ShareLink:
    link = ShareLink(
        event_id=event.id,
        org_id=event.org_id,
        token=new_token(32),
        default_locale="en",
        scene_ids=scene_ids,
        expires_at=utcnow() + expires_in if expires_in is not None else None,
        pin_hash=hash_password(pin) if pin else None,
    )
    if permissions is not None:
        link.permissions = {**link.permissions, **permissions} if link.permissions else permissions
    db.add(link)
    db.flush()
    return link


def voter_for(db: Any, link: ShareLink, *, name: str = "Ibu Sari", role: str = "parent") -> tuple[Voter, str]:
    token = new_token(24)
    voter = Voter(share_link_id=link.id, event_id=link.event_id, name=name, role=role, token_hash=hash_token(token))
    db.add(voter)
    db.flush()
    return voter, token


# ---------------------------------------------------------------------------------------------
# websocket helpers (Starlette TestClient sessions have no receive timeout)
# ---------------------------------------------------------------------------------------------
def ws_recv(ws: Any, timeout: float = 3.0) -> dict[str, Any]:
    """Next JSON message (raises ``WebSocketDisconnect`` when the server closed, ``TimeoutError`` otherwise)."""

    async def _get() -> Any:
        with anyio.fail_after(timeout):
            return await ws._send_rx.receive()

    message = ws.portal.call(_get)
    ws._raise_on_close(message)
    return json.loads(message["text"])


def ws_recv_type(ws: Any, kind: str, timeout: float = 3.0) -> dict[str, Any]:
    """Next message of *kind*, skipping others (e.g. coalesced presence broadcasts)."""
    end = time.monotonic() + timeout
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"no {kind!r} message within {timeout}s")
        message = ws_recv(ws, remaining)
        if message.get("type") == kind:
            return message


def ws_quiet(ws: Any, seconds: float) -> list[dict[str, Any]]:
    """Every message received during *seconds* (stops early when the socket closes)."""
    out: list[dict[str, Any]] = []

    async def _drain() -> list[Any]:
        got: list[Any] = []
        with anyio.move_on_after(seconds):
            while True:
                got.append(await ws._send_rx.receive())
        return got

    for message in ws.portal.call(_drain):
        if message["type"] == "websocket.send":
            out.append(json.loads(message["text"]))
    return out


# ---------------------------------------------------------------------------------------------
# unit tests of app.services.ar.common
# ---------------------------------------------------------------------------------------------
def test_long_ttl_rounds_expiry_up_to_the_hour() -> None:
    for now in (1_700_000_000, 1_700_003_599, 1_700_003_600, 1_700_000_001):
        ttl = common.long_ttl(now)
        assert (now + ttl) % 3600 == 0
        assert 24 * 3600 < ttl <= 25 * 3600


def test_resolve_real_size_precedence_per_dimension(db: Any, owner: Any) -> None:
    item = catalog_item(db, owner.org_id, category="flower_stand", dimensions={"width_m": 0.6, "height_m": 1.5})
    asset = asset_for(db, item, real_size={"height_m": 1.8})
    size = common.resolve_real_size(item.category, asset, item)
    assert size == {"width_m": 0.6, "height_m": 1.8, "depth_m": 0.5, "source": "asset"}
    assert common.resolve_real_size("flower_stand", None, item)["source"] == "item"
    assert common.resolve_real_size("chandelier", None, None) == {
        "width_m": 0.8, "height_m": 1.0, "depth_m": 0.8, "source": "default"}
    assert common.resolve_real_size("unknown-category", None, None)["width_m"] == 0.5
    bad = catalog_item(db, owner.org_id, name="Bad", dimensions={"width_m": -1, "height_m": "x", "depth_m": True})
    assert common.resolve_real_size("arch", None, bad) == {"width_m": 2.4, "height_m": 2.6, "depth_m": 0.6,
                                                         "source": "default"}


def test_first_color_and_vectors() -> None:
    assert common.first_color_hex([{"hex": "nope"}, {"hex": "b3001b", "name": "red"}]) == "#B3001B"
    assert common.first_color_hex(["#fff"]) == "#FFFFFF"
    assert common.first_color_hex(None) is None and common.first_color_hex([{"name": "x"}]) is None
    assert common.vec([1, 2, 3], 3, (0, 0, 0)) == [1.0, 2.0, 3.0]
    assert common.vec([1, float("nan"), 3], 3, (0, 0, 0)) == [0.0, 0.0, 0.0]
    assert common.vec([1, 2], 3, (9, 9, 9)) == [9.0, 9.0, 9.0]
    assert common.vec([True, 2, 3], 3, (0, 0, 0)) == [0.0, 0.0, 0.0]


def test_share_scene_visibility(db: Any, owner: Any) -> None:
    _venue, event, scene = seed_scene(db, owner.org_id, status="client_visible")
    hidden = add_scene(db, event, "B", status="internal_review")
    approved = add_scene(db, event, "C", status="approved")
    link = share_link(db, event)
    assert common.share_scene_visible(link, scene) and common.share_scene_visible(link, approved)
    assert not common.share_scene_visible(link, hidden)
    assert not common.share_scene_visible(link, None)
    restricted = share_link(db, event, scene_ids=[approved.id])
    assert not common.share_scene_visible(restricted, scene) and common.share_scene_visible(restricted, approved)
    _v2, other_event, other_scene = seed_scene(db, owner.org_id, status="client_visible")
    assert not common.share_scene_visible(link, other_scene)
    scene.deleted_at = utcnow()
    assert not common.share_scene_visible(link, scene)
    assert other_event.id != event.id


def test_ar_item_shape_and_fallbacks(db: Any, owner: Any) -> None:
    _venue, _event, scene = seed_scene(db, owner.org_id)
    arch = catalog_item(db, owner.org_id, colors=[{"hex": "#B3001B", "name": "red"}],
                        dimensions={"width_m": 2.0, "height_m": 2.5, "depth_m": 0.5})
    asset = asset_for(db, arch, usdz=True)
    white = variant_for(db, arch, image=True)
    with_variant = place(db, scene, arch, position=[1, 0, 2], variant_id=white.id, locked=True)
    plain = place(db, scene, arch, position=[-1, 0, 2])
    photo_item = place(db, scene, arch, space="photo")
    db.commit()
    bundle = common.load_bundle(db, [with_variant, plain, photo_item])
    a = common.ar_item(with_variant, bundle, public=False)
    assert a is not None
    assert a["color_hex"] == "#FFFFFF" and a["locked"] is True and a["variant_id"] == white.id
    assert a["cutout_url"].startswith("/files/") and white.image_key.split("/")[-1] in a["cutout_url"]
    assert a["glb_url"].startswith("/files/") and a["usdz_url"].startswith("/files/")
    b = common.ar_item(plain, bundle, public=False)
    assert b["color_hex"] == "#B3001B" and asset.cutout_key.split("/")[-1] in b["cutout_url"]
    assert b["real_size"] == {"width_m": 2.0, "height_m": 2.5, "depth_m": 0.5, "source": "item"}
    items = common.ar_items(db, scene.id, public=False)
    assert [i["id"] for i in items] == [with_variant.id, plain.id]  # photo-space items are not AR items
    # not ready / rejected models are not served
    asset.model3d_status = "rejected"
    db.commit()
    assert common.ar_item(plain, common.load_bundle(db, [plain]), public=False)["glb_url"] is None
    # concept items never reach share viewers
    arch.is_concept = True
    db.commit()
    assert common.ar_item(plain, common.load_bundle(db, [plain]), public=True) is None
    assert common.ar_item(plain, common.load_bundle(db, [plain]), public=False) is not None


def test_signed_url_and_file_size(owner: Any) -> None:
    key = put_file(f"orgs/{owner.org_id}/assets/x/model.glb", GLB_BYTES)
    url = common.signed_url(key)
    assert url and url.startswith("/files/orgs/") and "exp=" in url and "sig=" in url
    assert common.file_size(key) == len(GLB_BYTES)
    assert common.signed_url(None) is None and common.signed_url("../evil") is None
    assert common.file_size("orgs/missing/file.glb") is None


@pytest.mark.parametrize("scene_id", ["abc", "f" * 32])
def test_paths(scene_id: str) -> None:
    assert common.ws_path(scene_id) == f"/api/v1/ws/scenes/{scene_id}"
    assert common.ar_package_path(scene_id) == f"/api/v1/scenes/{scene_id}/ar"
    assert common.ar_package_path(scene_id, share_token="tok") == f"/api/v1/public/share/tok/scenes/{scene_id}/ar"
