"""B6 placed items (DV-FR-92): placement validation (venue3d / photo), item operations shared with B9 live sync,
REST endpoints with base_revision, locked items, atomic batches, roles and cross-org isolation."""

from __future__ import annotations

import math

import pytest
from conftest import API, orm_item, orm_scene
from sqlalchemy import select
from test_events_support import make_venue, make_zone, place, scene_world

from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.timeutil import utcnow
from app.db.models import CatalogVariant, DesignAsset, PlacedItem, Scene
from app.services.events.placements import apply_item_op, normalize_placement, serialize_item


@pytest.fixture
def world(db, owner):
    data = scene_world(db, owner.org_id)
    data["scene"] = orm_scene(db, data["event"])
    db.commit()
    return data


def _code(fn, *args, **kwargs) -> str:
    with pytest.raises(AppError) as exc:
        fn(*args, **kwargs)
    return exc.value.code


# ---------------------------------------------------------------------------------------------
# normalize_placement (unit)
# ---------------------------------------------------------------------------------------------
def test_normalize_venue3d_defaults_and_normalization(db, world):
    scene, item = world["scene"], world["item"]
    values = normalize_placement(db, scene, {"catalog_item_id": item.id})
    assert values == {
        "catalog_item_id": item.id, "variant_id": None, "space": "venue3d", "photo_id": None, "zone_id": None,
        "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0], "scale": [1.0, 1.0, 1.0], "anchor": None,
        "quantity": 1, "locked": False, "notes": None, "sort_order": 0,
    }
    values = normalize_placement(db, scene, {"catalog_item_id": item.id, "position": [500, 50, -500],
                                             "rotation": [0, 2, 0, 2], "scale": 2, "quantity": 3.0,
                                             "notes": "  depan  ", "anchor": " aisle_start "})
    assert values["position"] == [500.0, 50.0, -500.0]
    assert values["rotation"] == pytest.approx([0.0, math.sqrt(0.5), 0.0, math.sqrt(0.5)])
    assert values["scale"] == [2.0, 2.0, 2.0] and values["quantity"] == 3
    assert values["notes"] == "depan" and values["anchor"] == "aisle_start"
    # explicit nulls of a new item fall back to the defaults
    nulls = normalize_placement(db, scene, {"catalog_item_id": item.id, "space": None, "position": None,
                                            "rotation": None, "scale": None, "quantity": None, "locked": None})
    assert nulls["space"] == "venue3d" and nulls["position"] == [0.0, 0.0, 0.0] and nulls["quantity"] == 1
    assert nulls["rotation"] == [0.0, 0.0, 0.0, 1.0] and nulls["scale"] == [1.0, 1.0, 1.0] and nulls["locked"] is False
    placed = place(db, scene, item)
    assert _code(normalize_placement, db, scene, {"position": None}, existing=placed) == "events.invalid_placement"


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"position": [500.1, 0, 0]}, "events.position_out_of_range"),
        ({"position": [0, 0, -501]}, "events.position_out_of_range"),
        ({"position": [0, -0.01, 0]}, "events.position_out_of_range"),
        ({"position": [0, 50.5, 0]}, "events.position_out_of_range"),
        ({"position": [0, 0]}, "events.invalid_placement"),
        ({"position": [0, float("nan"), 0]}, "events.invalid_placement"),
        ({"position": [0, float("inf"), 0]}, "events.invalid_placement"),
        ({"position": ["1", 0, 0]}, "events.invalid_placement"),
        ({"position": [True, 0, 0]}, "events.invalid_placement"),
        ({"rotation": [0, 0, 0, 0]}, "events.rotation_invalid"),
        ({"rotation": [0, 0, 1]}, "events.invalid_placement"),
        ({"scale": [1, 0.04, 1]}, "events.scale_out_of_range"),
        ({"scale": 20.5}, "events.scale_out_of_range"),
        ({"scale": [1, 1]}, "events.invalid_placement"),
        ({"quantity": 0}, "events.quantity_out_of_range"),
        ({"quantity": 1001}, "events.quantity_out_of_range"),
        ({"quantity": 1.5}, "events.invalid_placement"),
        ({"quantity": True}, "events.invalid_placement"),
        ({"locked": "yes"}, "events.invalid_placement"),
        ({"notes": "x" * 2001}, "events.invalid_placement"),
        ({"space": "orbit"}, "events.invalid_placement"),
        ({"photo_id": "abc"}, "events.invalid_placement"),
        ({"sort_order": "1"}, "events.invalid_placement"),
    ],
)
def test_normalize_venue3d_rejects(db, world, fields, code):
    assert _code(normalize_placement, db, world["scene"], {"catalog_item_id": world["item"].id, **fields}) == code


def test_normalize_photo_space(db, world):
    scene, item, photo = world["scene"], world["item"], world["photos"][0]
    zone = make_zone(db, photo, "aisle")
    db.commit()
    values = normalize_placement(db, scene, {"catalog_item_id": item.id, "space": "photo", "photo_id": photo.id,
                                             "zone_id": zone.id, "position": [-0.2, 1.2], "rotation": -360,
                                             "scale": [1.5]})
    assert values["space"] == "photo" and values["photo_id"] == photo.id and values["zone_id"] == zone.id
    assert values["position"] == [-0.2, 1.2] and values["rotation"] == [-360.0] and values["scale"] == [1.5, 1.5, 1.5]
    defaults = normalize_placement(db, scene, {"catalog_item_id": item.id, "space": "photo", "photo_id": photo.id})
    assert defaults["position"] == [0.5, 0.75] and defaults["rotation"] == [0.0]
    assert defaults["scale"] == [1.0, 1.0, 1.0]


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"position": [1.21, 0.5]}, "events.position_out_of_range"),
        ({"position": [0.5, -0.21]}, "events.position_out_of_range"),
        ({"position": [0.5, 0.5, 0.0]}, "events.invalid_placement"),
        ({"rotation": [361]}, "events.rotation_invalid"),
        ({"rotation": [0, 0, 0, 1]}, "events.invalid_placement"),
        ({"scale": [1, 2, 1]}, "events.invalid_placement"),
        ({"scale": [25, 25, 25]}, "events.scale_out_of_range"),
        ({"scale": 0.01}, "events.scale_out_of_range"),
    ],
)
def test_normalize_photo_rejects(db, world, fields, code):
    base = {"catalog_item_id": world["item"].id, "space": "photo", "photo_id": world["photos"][0].id}
    assert _code(normalize_placement, db, world["scene"], {**base, **fields}) == code


def test_normalize_photo_references(db, owner, other_org, world):
    scene, item, photos = world["scene"], world["item"], world["photos"]
    other_venue, other_photos = make_venue(db, owner.org_id, name="Other")
    foreign_venue, foreign_photos = make_venue(db, other_org.org_id, name="Foreign")
    deleted_photo = photos[3]
    deleted_photo.deleted_at = utcnow()
    zone_other_photo = make_zone(db, photos[1])
    db.commit()
    base = {"catalog_item_id": item.id, "space": "photo"}
    assert _code(normalize_placement, db, scene, base) == "events.photo_required"
    for photo in (other_photos[0], foreign_photos[0], deleted_photo):
        assert _code(normalize_placement, db, scene, {**base, "photo_id": photo.id}) == "events.photo_not_in_venue"
    assert _code(normalize_placement, db, scene, {**base, "photo_id": "nope"}) == "events.photo_not_in_venue"
    assert _code(normalize_placement, db, scene, {**base, "photo_id": photos[0].id,
                                                   "zone_id": zone_other_photo.id}) == "events.zone_mismatch"
    unknown_zone = {**base, "photo_id": photos[0].id, "zone_id": "x"}
    assert _code(normalize_placement, db, scene, unknown_zone) == "events.zone_mismatch"
    # venue3d items may reference a zone of any photo of the venue, but never carry a photo
    ok = normalize_placement(db, scene, {"catalog_item_id": item.id, "zone_id": zone_other_photo.id})
    assert ok["zone_id"] == zone_other_photo.id
    assert _code(normalize_placement, db, scene, {"catalog_item_id": item.id, "photo_id": photos[0].id}) == \
        "events.invalid_placement"


def test_grantee_cannot_place_on_another_grantees_photo(db, owner, other_org, client):
    from conftest import register_actor
    from test_events_support import share_venue

    from app.db.models import Event

    third = register_actor(client, full_name="Third", org_name="Third Decor")
    venue, owner_photos = make_venue(db, other_org.org_id, name="Hotel")
    share_venue(db, venue, owner.org_id, "use")
    share_venue(db, venue, third.org_id, "use")
    from conftest import orm_photo

    third_photo = orm_photo(db, venue, third.org_id, shot_type="aisle")
    own_photo = orm_photo(db, venue, owner.org_id, shot_type="aisle")
    from conftest import orm_event

    event = orm_event(db, owner.org_id, venue)
    scene = orm_scene(db, event)
    item = orm_item(db, owner.org_id)
    db.commit()
    base = {"catalog_item_id": item.id, "space": "photo"}
    assert normalize_placement(db, scene, {**base, "photo_id": owner_photos[0].id})["photo_id"] == owner_photos[0].id
    assert normalize_placement(db, scene, {**base, "photo_id": own_photo.id})["photo_id"] == own_photo.id
    assert _code(normalize_placement, db, scene, {**base, "photo_id": third_photo.id}) == "events.photo_not_in_venue"
    assert db.get(Event, event.id).org_id == owner.org_id


def test_normalize_catalog_references(db, owner, other_org, world):
    scene = world["scene"]
    archived = orm_item(db, owner.org_id, name="Old", status="archived")
    deleted = orm_item(db, owner.org_id, name="Gone", deleted_at=utcnow())
    foreign = orm_item(db, other_org.org_id, name="Theirs")
    concept = orm_item(db, owner.org_id, name="Concept", is_concept=True)
    item = world["item"]
    variant = CatalogVariant(item_id=item.id, name="Red", color_hex="#B3001B")
    foreign_variant = CatalogVariant(item_id=concept.id, name="White")
    db.add_all([variant, foreign_variant])
    db.commit()
    assert _code(normalize_placement, db, scene, {"catalog_item_id": archived.id}) == "events.item_archived"
    for missing in (deleted.id, foreign.id, "0" * 32):
        assert _code(normalize_placement, db, scene, {"catalog_item_id": missing}) == "catalog.item_not_found"
    assert _code(normalize_placement, db, scene, {}) == "events.invalid_placement"
    assert normalize_placement(db, scene, {"catalog_item_id": concept.id})["catalog_item_id"] == concept.id
    with_variant = normalize_placement(db, scene, {"catalog_item_id": item.id, "variant_id": variant.id})
    assert with_variant["variant_id"] == variant.id
    assert _code(normalize_placement, db, scene, {"catalog_item_id": item.id, "variant_id": foreign_variant.id}) == \
        "events.variant_mismatch"


def test_normalize_patch_validates_only_changed_fields(db, owner, world):
    scene, item = world["scene"], world["item"]
    placed = place(db, scene, item, position=[1.0, 0.0, 1.0])
    item.status = "archived"  # archived after placement
    db.commit()
    values = normalize_placement(db, scene, {"catalog_item_id": item.id, "position": [2, 0, 2]}, existing=placed)
    assert values["position"] == [2.0, 0.0, 2.0] and values["sort_order"] == placed.sort_order
    # switching space resets the pose to the new space's default unless given
    photo = world["photos"][0]
    switched = normalize_placement(db, scene, {"space": "photo", "photo_id": photo.id}, existing=placed)
    assert switched["position"] == [0.5, 0.75] and switched["rotation"] == [0.0] and switched["photo_id"] == photo.id
    back = normalize_placement(db, scene, {"space": "venue3d"}, existing=placed)
    assert back["photo_id"] is None
    assert _code(normalize_placement, db, scene, {"space": None}, existing=placed) == "events.invalid_placement"
    other = orm_item(db, owner.org_id, name="Other")
    variant = CatalogVariant(item_id=item.id, name="Red")
    db.add(variant)
    db.commit()
    placed.variant_id = variant.id
    db.commit()
    swapped = normalize_placement(db, scene, {"catalog_item_id": other.id}, existing=placed)
    assert swapped["catalog_item_id"] == other.id and swapped["variant_id"] is None


# ---------------------------------------------------------------------------------------------
# apply_item_op (unit; shared with B9)
# ---------------------------------------------------------------------------------------------
def test_apply_item_op_lifecycle(db, owner, world):
    scene, item = world["scene"], world["item"]
    added = apply_item_op(db, scene, {"op": "item.add", "item": {"catalog_item_id": item.id, "position": [1, 0, 2]}},
                          user_id=owner.user_id)
    assert added["op"] == "item.add" and added["revision"] == 1 and added["item"]["updated_by"] == owner.user_id
    assert added["item_id"] == added["item"]["id"] and added["item"]["sort_order"] == 0
    second = apply_item_op(db, scene, {"op": "item.add", "item": {"catalog_item_id": item.id}}, user_id=None)
    assert second["item"]["sort_order"] == 1 and second["revision"] == 2
    updated = apply_item_op(db, scene, {"op": "item.update", "item_id": added["item_id"],
                                        "patch": {"quantity": 4, "notes": "x"}}, user_id=owner.user_id)
    assert updated["item"]["quantity"] == 4 and updated["revision"] == 3
    # item given instead of patch / item.id instead of item_id
    via_item = apply_item_op(db, scene, {"op": "item.update", "item": {"id": added["item_id"], "locked": True}},
                             user_id=None)
    assert via_item["item"]["locked"] is True
    removed = apply_item_op(db, scene, {"op": "item.remove", "item_id": second["item_id"]}, user_id=None)
    assert removed == {"op": "item.remove", "item": None, "item_id": second["item_id"], "revision": 5}
    db.commit()
    assert db.get(Scene, scene.id).revision == 5
    remaining = db.scalars(select(PlacedItem).where(PlacedItem.scene_id == scene.id)).all()
    assert [i.id for i in remaining] == [added["item_id"]]


def test_apply_item_op_errors(db, owner, world):
    scene, item = world["scene"], world["item"]
    other_scene = orm_scene(db, world["event"], label="B")
    foreign_item = place(db, other_scene, item)
    db.commit()
    assert _code(apply_item_op, db, scene, {"op": "item.move"}, user_id=None) == "events.invalid_op"
    assert _code(apply_item_op, db, scene, "nope", user_id=None) == "events.invalid_op"
    assert _code(apply_item_op, db, scene, {"op": "item.add"}, user_id=None) == "events.invalid_op"
    assert _code(apply_item_op, db, scene, {"op": "item.add", "item": [1]}, user_id=None) == "events.invalid_op"
    assert _code(apply_item_op, db, scene, {"op": "item.update", "patch": {}}, user_id=None) == "events.invalid_op"
    assert _code(apply_item_op, db, scene, {"op": "item.remove", "item_id": foreign_item.id}, user_id=None) == \
        "events.item_not_found"
    assert _code(apply_item_op, db, scene, {"op": "item.update", "item_id": foreign_item.id, "patch": {}},
                 user_id=None) == "events.item_not_found"
    with pytest.raises(NotFound):
        apply_item_op(db, scene, {"op": "item.remove", "item_id": "0" * 32}, user_id=None)
    assert db.get(Scene, scene.id).revision == 0


def test_client_chosen_item_ids(db, world):
    scene, item = world["scene"], world["item"]
    wanted = "ab" * 16
    op = {"op": "item.add", "item": {"id": wanted, "catalog_item_id": item.id}}
    result = apply_item_op(db, scene, op, user_id=None)
    assert result["item_id"] == wanted
    with pytest.raises(Conflict) as exc:
        apply_item_op(db, scene, op, user_id=None)
    assert exc.value.code == "events.item_exists"
    with pytest.raises(ValidationFailed):
        apply_item_op(db, scene, {"op": "item.add", "item": {"id": "NOT-HEX", "catalog_item_id": item.id}},
                      user_id=None)


def test_locked_items(db, world):
    scene, item = world["scene"], world["item"]
    placed = apply_item_op(db, scene, {"op": "item.add", "item": {"catalog_item_id": item.id, "position": [1, 0, 1],
                                                                  "locked": True}}, user_id=None)
    item_id = placed["item_id"]
    for patch in ({"position": [2, 0, 2]}, {"rotation": [0, 1, 0, 0]}, {"scale": 2}, {"locked": True, "scale": 2},
                  {"space": "photo", "photo_id": world["photos"][0].id}):
        with pytest.raises(Conflict) as exc:
            apply_item_op(db, scene, {"op": "item.update", "item_id": item_id, "patch": patch}, user_id=None)
        assert exc.value.code == "scene.item_locked"
        assert exc.value.details["item_id"] == item_id
    # resending the same pose and changing other fields is fine
    same = apply_item_op(db, scene, {"op": "item.update", "item_id": item_id,
                                     "patch": {"position": [1.0, 0.0, 1.0], "rotation": [0, 0, 0, 1],
                                               "scale": [1, 1, 1], "quantity": 2, "notes": "fixed"}}, user_id=None)
    assert same["item"]["quantity"] == 2 and same["item"]["position"] == [1.0, 0.0, 1.0]
    # unlocking in the same patch allows the move
    moved = apply_item_op(db, scene, {"op": "item.update", "item_id": item_id,
                                      "patch": {"locked": False, "position": [3, 0, 3]}}, user_id=None)
    assert moved["item"]["locked"] is False and moved["item"]["position"] == [3.0, 0.0, 3.0]
    # locked items may still be removed
    apply_item_op(db, scene, {"op": "item.update", "item_id": item_id, "patch": {"locked": True}}, user_id=None)
    assert apply_item_op(db, scene, {"op": "item.remove", "item_id": item_id}, user_id=None)["item"] is None


def test_serialize_item(db, owner, world, client):
    scene, item = world["scene"], world["item"]
    item.dimensions = {"width_m": 2.0, "height_m": 2.4, "depth_m": 0.6, "extra": 1}
    item.cover_image_key = f"orgs/{owner.org_id}/assets/a/cover.jpg"
    asset = DesignAsset(org_id=owner.org_id, item_id=item.id, cutout_key=f"orgs/{owner.org_id}/assets/a/cutout.png",
                        cutout_status="ready")
    db.add(asset)
    db.flush()
    item.asset_id = asset.id
    variant = CatalogVariant(item_id=item.id, name="Merah", color_hex="#B3001B",
                             image_key=f"orgs/{owner.org_id}/assets/a/red.png")
    db.add(variant)
    db.flush()
    with_variant = place(db, scene, item, variant_id=variant.id, position=[1, 0, 2])
    plain = place(db, scene, item, position=[0, 0, 0])
    db.commit()
    data = serialize_item(with_variant)
    assert data["name"] == "Red Rose Arch" and data["category"] == "arch" and data["is_concept"] is False
    assert data["item_status"] == "active" and data["variant_name"] == "Merah" and data["color_hex"] == "#B3001B"
    assert data["dimensions"] == {"width_m": 2.0, "height_m": 2.4, "depth_m": 0.6}
    assert data["cutout_url"].startswith(f"/files/orgs/{owner.org_id}/assets/a/red.png")
    assert data["image_url"].startswith("/files/") and data["position"] == [1.0, 0.0, 2.0]
    assert isinstance(data["created_at"], str) and data["created_at"].endswith("Z")
    assert serialize_item(plain)["cutout_url"].startswith(f"/files/orgs/{owner.org_id}/assets/a/cutout.png")
    item.deleted_at = utcnow()
    db.commit()
    assert serialize_item(plain)["item_status"] == "deleted"
    import json

    json.dumps(data)  # JSON-compatible for the WebSocket


# ---------------------------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------------------------
def _items(client, actor, scene_id):
    return client.get(f"{API}/scenes/{scene_id}/items", headers=actor.headers).json()


def test_rest_item_crud_with_revisions(client, owner, world):
    scene_id, item = world["scene"].id, world["item"]
    response = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                           json={"base_revision": 0, "catalog_item_id": item.id, "position": [1, 0, 2], "quantity": 2})
    assert response.status_code == 201, response.text
    added = response.json()
    assert added["revision"] == 1 and added["op"] == "item.add" and added["item"]["quantity"] == 2
    photo_item = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers, json={
        "base_revision": 1, "catalog_item_id": item.id, "space": "photo", "photo_id": world["photos"][0].id,
        "position": [0.4, 0.9], "rotation": 12, "scale": 1.5}).json()
    assert photo_item["item"]["rotation"] == [12.0] and photo_item["item"]["scale"] == [1.5, 1.5, 1.5]

    listed = _items(client, owner, scene_id)
    assert listed["total"] == 2 and listed["revision"] == 2 and listed["items"][0]["id"] == added["item_id"]

    response = client.patch(f"{API}/scenes/{scene_id}/items/{added['item_id']}", headers=owner.headers,
                             json={"base_revision": 2, "position": [3, 0, 4], "notes": "dekat panggung"})
    assert response.status_code == 200 and response.json()["revision"] == 3
    assert response.json()["item"]["position"] == [3.0, 0.0, 4.0]

    response = client.delete(f"{API}/scenes/{scene_id}/items/{added['item_id']}", params={"base_revision": 3},
                             headers=owner.headers)
    assert response.status_code == 200 and response.json() == {"op": "item.remove", "item": None,
                                                               "item_id": added["item_id"], "revision": 4}
    assert _items(client, owner, scene_id)["total"] == 1
    response = client.delete(f"{API}/scenes/{scene_id}/items/{added['item_id']}", params={"base_revision": 4},
                             headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "events.item_not_found"


def test_rest_items_require_fresh_base_revision(client, owner, world):
    scene_id, item = world["scene"].id, world["item"]
    first = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                        json={"base_revision": 0, "catalog_item_id": item.id}).json()
    stale = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                        json={"base_revision": 0, "catalog_item_id": item.id})
    assert stale.status_code == 409
    error = stale.json()["error"]
    assert error["code"] == "scene.revision_conflict" and error["details"]["revision"] == 1
    assert [i["id"] for i in error["details"]["scene"]["items"]] == [first["item_id"]]
    for method, kwargs in (
        ("patch", {"json": {"base_revision": 5, "quantity": 2}}),
        ("delete", {"params": {"base_revision": 0}}),
    ):
        response = getattr(client, method)(f"{API}/scenes/{scene_id}/items/{first['item_id']}", headers=owner.headers,
                                           **kwargs)
        assert response.status_code == 409, response.text
    # base_revision is mandatory
    assert client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                       json={"catalog_item_id": item.id}).status_code == 422
    assert client.delete(f"{API}/scenes/{scene_id}/items/{first['item_id']}", headers=owner.headers).status_code == 422
    assert _items(client, owner, scene_id)["revision"] == 1


def test_rest_item_validation_errors(client, owner, world):
    scene_id, item = world["scene"].id, world["item"]
    cases = [
        ({"position": [0, 0, 999]}, "events.position_out_of_range"),
        ({"rotation": [0, 0, 0, 0]}, "events.rotation_invalid"),
        ({"quantity": 0}, "events.quantity_out_of_range"),
        ({"space": "photo"}, "events.photo_required"),
        ({"scale": [0.01, 1, 1]}, "events.scale_out_of_range"),
    ]
    for fields, code in cases:
        response = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                               json={"base_revision": 0, "catalog_item_id": item.id, **fields})
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == code
    assert client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                       json={"base_revision": 0, "catalog_item_id": item.id, "colour": "red"}).status_code == 422
    assert _items(client, owner, scene_id)["revision"] == 0


def test_rest_locked_item(client, owner, world):
    scene_id, item = world["scene"].id, world["item"]
    added = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                        json={"base_revision": 0, "catalog_item_id": item.id, "locked": True}).json()
    response = client.patch(f"{API}/scenes/{scene_id}/items/{added['item_id']}", headers=owner.headers,
                            json={"base_revision": 1, "position": [1, 0, 1]})
    assert response.status_code == 409 and response.json()["error"]["code"] == "scene.item_locked"
    response = client.patch(f"{API}/scenes/{scene_id}/items/{added['item_id']}", headers=owner.headers,
                            json={"base_revision": 1, "position": [1, 0, 1], "locked": False})
    assert response.status_code == 200 and response.json()["revision"] == 2


def test_batch_is_atomic(client, owner, world):
    scene_id, item = world["scene"].id, world["item"]
    existing = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                           json={"base_revision": 0, "catalog_item_id": item.id}).json()
    ops = [
        {"op": "item.add", "item": {"catalog_item_id": item.id, "position": [1, 0, 1]}},
        {"op": "item.update", "item_id": existing["item_id"], "patch": {"quantity": 5}},
        {"op": "item.add", "item": {"catalog_item_id": item.id, "position": [0, 0, 900]}},  # invalid
    ]
    response = client.post(f"{API}/scenes/{scene_id}/items/batch", json={"base_revision": 1, "ops": ops},
                           headers=owner.headers)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "events.position_out_of_range"
    assert error["details"]["op_index"] == 2 and error["details"]["op"] == "item.add"
    listed = _items(client, owner, scene_id)
    assert listed["revision"] == 1 and listed["total"] == 1 and listed["items"][0]["quantity"] == 1

    ok_ops = ops[:2] + [{"op": "item.remove", "item_id": existing["item_id"]}]
    response = client.post(f"{API}/scenes/{scene_id}/items/batch", json={"base_revision": 1, "ops": ok_ops},
                           headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] == 4 and [r["revision"] for r in body["results"]] == [2, 3, 4]
    assert body["results"][2]["item"] is None
    assert _items(client, owner, scene_id)["total"] == 1

    stale = client.post(f"{API}/scenes/{scene_id}/items/batch", json={"base_revision": 1, "ops": ok_ops[:1]},
                        headers=owner.headers)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "scene.revision_conflict"
    empty = client.post(f"{API}/scenes/{scene_id}/items/batch", json={"base_revision": 4, "ops": []},
                        headers=owner.headers)
    assert empty.status_code == 200 and empty.json() == {"results": [], "revision": 4}


def test_batch_limits_and_lock_errors(client, owner, world):
    scene_id, item = world["scene"].id, world["item"]
    too_many = [{"op": "item.add", "item": {"catalog_item_id": item.id}}] * 201
    response = client.post(f"{API}/scenes/{scene_id}/items/batch", json={"base_revision": 0, "ops": too_many},
                           headers=owner.headers)
    assert response.status_code == 422
    exactly = client.post(f"{API}/scenes/{scene_id}/items/batch", json={"base_revision": 0, "ops": too_many[:200]},
                          headers=owner.headers)
    assert exactly.status_code == 200 and exactly.json()["revision"] == 200
    locked_id = exactly.json()["results"][0]["item_id"]
    client.patch(f"{API}/scenes/{scene_id}/items/{locked_id}", json={"base_revision": 200, "locked": True},
                 headers=owner.headers)
    response = client.post(f"{API}/scenes/{scene_id}/items/batch", headers=owner.headers, json={
        "base_revision": 201, "ops": [{"op": "item.update", "item_id": locked_id, "patch": {"position": [5, 0, 5]}}]})
    assert response.status_code == 409 and response.json()["error"]["code"] == "scene.item_locked"
    assert response.json()["error"]["details"]["op_index"] == 0
    response = client.post(f"{API}/scenes/{scene_id}/items/batch", headers=owner.headers,
                           json={"base_revision": 201, "ops": [{"op": "item.fly"}]})
    assert response.status_code == 422


def test_item_roles_and_isolation(client, owner, other_org, make_member, world):
    scene_id, item = world["scene"].id, world["item"]
    added = client.post(f"{API}/scenes/{scene_id}/items", headers=owner.headers,
                        json={"base_revision": 0, "catalog_item_id": item.id}).json()
    for role in ("sales", "crew"):
        actor = make_member(role)
        assert client.get(f"{API}/scenes/{scene_id}/items", headers=actor.headers).status_code == 200
        assert client.post(f"{API}/scenes/{scene_id}/items", headers=actor.headers,
                           json={"base_revision": 1, "catalog_item_id": item.id}).status_code == 403
        assert client.patch(f"{API}/scenes/{scene_id}/items/{added['item_id']}", headers=actor.headers,
                            json={"base_revision": 1, "quantity": 2}).status_code == 403
        assert client.post(f"{API}/scenes/{scene_id}/items/batch", headers=actor.headers,
                           json={"base_revision": 1, "ops": []}).status_code == 403
    designer = make_member("designer")
    assert client.patch(f"{API}/scenes/{scene_id}/items/{added['item_id']}", headers=designer.headers,
                        json={"base_revision": 1, "quantity": 2}).status_code == 200
    for method, path, kwargs in (
        ("get", f"/scenes/{scene_id}/items", {}),
        ("post", f"/scenes/{scene_id}/items", {"json": {"base_revision": 2, "catalog_item_id": item.id}}),
        ("delete", f"/scenes/{scene_id}/items/{added['item_id']}", {"params": {"base_revision": 2}}),
        ("post", f"/scenes/{scene_id}/items/batch", {"json": {"base_revision": 2, "ops": []}}),
    ):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404 and response.json()["error"]["code"] == "scene.not_found"


def test_lock_revision_serializes_concurrent_writers(world):
    """Two writers with the same base revision: the second waits for the first and then gets a conflict."""
    import threading
    import time

    from app.db.session import SessionLocal
    from app.services.events.scenes import lock_revision
    from app.services.versioning import bump_revision

    first, second = SessionLocal(), SessionLocal()
    outcome: list[object] = []
    try:
        scene_1 = first.get(Scene, world["scene"].id)
        scene_2 = second.get(Scene, world["scene"].id)
        lock_revision(first, scene_1, 0, lambda current: {})

        def other_writer() -> None:
            try:
                lock_revision(second, scene_2, 0, lambda current: {"seen": current.revision})
                outcome.append("applied")
            except Conflict as exc:
                outcome.append((exc.code, exc.details["revision"], exc.details["seen"]))

        thread = threading.Thread(target=other_writer)
        thread.start()
        time.sleep(0.3)
        assert thread.is_alive()  # blocked behind the first writer
        bump_revision(scene_1)
        first.commit()
        thread.join(20)
        assert outcome == [("scene.revision_conflict", 1, 1)]
    finally:
        first.close()
        second.close()


def test_cannot_place_other_orgs_catalog_items(client, owner, other_org, db, world):
    foreign = orm_item(db, other_org.org_id, name="Theirs")
    db.commit()
    response = client.post(f"{API}/scenes/{world['scene'].id}/items", headers=owner.headers,
                           json={"base_revision": 0, "catalog_item_id": foreign.id})
    assert response.status_code == 404 and response.json()["error"]["code"] == "catalog.item_not_found"
