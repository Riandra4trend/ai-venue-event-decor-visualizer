"""Resource access helpers (app.services.access): venue levels, shares, photos, cross-org 404s."""

from __future__ import annotations

import pytest
from conftest import orm_event, orm_item, orm_photo, orm_scene, orm_venue
from sqlalchemy import select

from app.core.deps import OrgContext, build_org_context
from app.core.errors import Forbidden, NotFound
from app.core.timeutil import utcnow
from app.db.models import DesignAsset, Membership, Organization, User, VenuePhoto, VenueShare
from app.services.access import (
    accessible_venue_ids_query,
    get_asset_or_404,
    get_event_or_404,
    get_item_or_404,
    get_photo_or_404,
    get_scene_or_404,
    get_venue_or_404,
    level_at_least,
    photo_access_level,
    venue_access_level,
    visible_photos_query,
)


def _org(db, name: str) -> tuple[Organization, User]:
    org = Organization(name=name, slug=name.lower().replace(" ", "-"))
    user = User(email=f"{org.slug}@example.com", password_hash="x", full_name=name)
    db.add_all([org, user])
    db.flush()
    db.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
    db.flush()
    return org, user


def _ctx(db, org: Organization, user: User) -> OrgContext:
    return build_org_context(db, user, org.id)


@pytest.fixture
def world(db):
    """Three organizations: venue owner (hotel), grantee decorator, unrelated decorator."""
    hotel, hotel_user = _org(db, "Hotel Mulia")
    deco, deco_user = _org(db, "Deco One")
    stranger, stranger_user = _org(db, "Stranger Co")
    venue = orm_venue(db, hotel.id)
    db.commit()
    return {
        "venue": venue,
        "hotel": _ctx(db, hotel, hotel_user),
        "deco": _ctx(db, deco, deco_user),
        "stranger": _ctx(db, stranger, stranger_user),
    }


def _share(db, venue, org_id: str, permission: str, *, revoked: bool = False) -> VenueShare:
    share = VenueShare(venue_id=venue.id, org_id=org_id, permission=permission, revoked_at=utcnow() if revoked else None)
    db.add(share)
    db.commit()
    return share


def test_level_ordering():
    assert level_at_least("owner", "edit") and level_at_least("edit", "use") and level_at_least("use", "view")
    assert not level_at_least("view", "use") and not level_at_least(None, "view")
    with pytest.raises(ValueError):
        level_at_least("view", "admin")


def test_owner_has_all_levels(db, world):
    venue, hotel = world["venue"], world["hotel"]
    assert venue_access_level(db, hotel.org_id, venue) == "owner"
    for need in ("view", "use", "edit", "owner"):
        assert get_venue_or_404(db, hotel, venue.id, need=need) is venue


@pytest.mark.parametrize("permission", ["view", "use", "edit"])
def test_share_levels(db, world, permission):
    venue, deco = world["venue"], world["deco"]
    _share(db, venue, deco.org_id, permission)
    assert venue_access_level(db, deco.org_id, venue) == permission
    assert get_venue_or_404(db, deco, venue.id, need=permission).id == venue.id
    for higher in [lvl for lvl in ("use", "edit", "owner") if not level_at_least(permission, lvl)]:
        with pytest.raises(Forbidden) as excinfo:
            get_venue_or_404(db, deco, venue.id, need=higher)
        assert excinfo.value.code == "venue.access_denied"


def test_best_active_share_wins_and_revoked_shares_do_not_count(db, world):
    venue, deco = world["venue"], world["deco"]
    _share(db, venue, deco.org_id, "edit", revoked=True)
    _share(db, venue, deco.org_id, "view")
    assert venue_access_level(db, deco.org_id, venue) == "view"
    _share(db, venue, deco.org_id, "use")
    assert venue_access_level(db, deco.org_id, venue) == "use"


def test_revoked_share_and_strangers_get_404(db, world):
    venue = world["venue"]
    _share(db, venue, world["deco"].org_id, "edit", revoked=True)
    for ctx in (world["deco"], world["stranger"]):
        with pytest.raises(NotFound) as excinfo:
            get_venue_or_404(db, ctx, venue.id)
        assert excinfo.value.code == "venue.not_found"
    with pytest.raises(NotFound):
        get_venue_or_404(db, world["hotel"], "0" * 32)


def test_deleted_venue_is_404_except_include_deleted_for_owner(db, world):
    venue = world["venue"]
    _share(db, venue, world["deco"].org_id, "edit")
    venue.deleted_at = utcnow()
    db.commit()
    assert venue_access_level(db, world["hotel"].org_id, venue) is None
    with pytest.raises(NotFound):
        get_venue_or_404(db, world["hotel"], venue.id)
    assert get_venue_or_404(db, world["hotel"], venue.id, include_deleted=True) is venue
    with pytest.raises(NotFound):
        get_venue_or_404(db, world["deco"], venue.id, include_deleted=True)


def test_ctx_only_call_form(db, world):
    venue, hotel = world["venue"], world["hotel"]
    assert get_venue_or_404(hotel, venue.id) is venue
    assert get_venue_or_404(hotel, venue.id, "edit") is venue
    with pytest.raises(TypeError):
        get_venue_or_404("not-a-ctx", venue.id)


def test_accessible_venue_scopes(db, world):
    hotel, deco = world["hotel"], world["deco"]
    own = orm_venue(db, deco.org_id, name="Deco Studio")
    _share(db, world["venue"], deco.org_id, "use")
    db.commit()
    mine = set(db.scalars(accessible_venue_ids_query(deco.org_id, scope="mine")).all())
    shared = set(db.scalars(accessible_venue_ids_query(deco.org_id, scope="shared")).all())
    everything = set(db.scalars(accessible_venue_ids_query(deco.org_id)).all())
    assert mine == {own.id} and shared == {world["venue"].id} and everything == {own.id, world["venue"].id}
    assert set(db.scalars(accessible_venue_ids_query(hotel.org_id)).all()) == {world["venue"].id}


def test_photo_visibility_between_grantees(db, world):
    venue, hotel, deco, stranger = world["venue"], world["hotel"], world["deco"], world["stranger"]
    _share(db, venue, deco.org_id, "use")
    _share(db, venue, stranger.org_id, "view")
    hotel_photo = orm_photo(db, venue, hotel.org_id)
    deco_photo = orm_photo(db, venue, deco.org_id)
    db.commit()

    assert photo_access_level(db, hotel.org_id, deco_photo) == "owner"
    assert photo_access_level(db, deco.org_id, deco_photo) == "edit"  # own upload
    assert photo_access_level(db, deco.org_id, hotel_photo) == "use"
    assert photo_access_level(db, stranger.org_id, hotel_photo) == "view"
    assert photo_access_level(db, stranger.org_id, deco_photo) is None  # another grantee's photo

    assert get_photo_or_404(db, deco, deco_photo.id, need="edit") is deco_photo
    with pytest.raises(Forbidden):
        get_photo_or_404(db, deco, hotel_photo.id, need="edit")
    with pytest.raises(NotFound) as excinfo:
        get_photo_or_404(db, stranger, deco_photo.id)
    assert excinfo.value.code == "photo.not_found"

    visible = [p.id for p in db.scalars(visible_photos_query(stranger.org_id, venue)).all()]
    assert visible == [hotel_photo.id]
    assert {p.id for p in db.scalars(visible_photos_query(hotel.org_id, venue)).all()} == {hotel_photo.id, deco_photo.id}


def test_deleted_photo_is_404(db, world):
    photo = orm_photo(db, world["venue"], world["hotel"].org_id, deleted_at=utcnow())
    db.commit()
    with pytest.raises(NotFound):
        get_photo_or_404(db, world["hotel"], photo.id)
    assert db.scalar(select(VenuePhoto).where(VenuePhoto.id == photo.id)) is not None


def test_event_scene_item_asset_are_org_scoped(db, world):
    hotel, deco = world["hotel"], world["deco"]
    event = orm_event(db, deco.org_id)
    scene = orm_scene(db, event)
    item = orm_item(db, deco.org_id)
    asset = DesignAsset(org_id=deco.org_id, kind="item")
    db.add(asset)
    db.commit()

    assert get_event_or_404(db, deco, event.id) is event
    assert get_scene_or_404(db, deco, scene.id) is scene
    assert get_item_or_404(db, deco, item.id) is item
    assert get_asset_or_404(db, deco, asset.id) is asset
    assert get_event_or_404(deco, event.id) is event  # (ctx, id) form

    for fn, ident, code in (
        (get_event_or_404, event.id, "event.not_found"),
        (get_scene_or_404, scene.id, "scene.not_found"),
        (get_item_or_404, item.id, "catalog.item_not_found"),
        (get_asset_or_404, asset.id, "asset.not_found"),
    ):
        with pytest.raises(NotFound) as excinfo:
            fn(db, hotel, ident)
        assert excinfo.value.code == code and excinfo.value.status == 404
        with pytest.raises(NotFound):
            fn(db, deco, "0" * 32)


def test_soft_deleted_resources_are_404(db, world):
    deco = world["deco"]
    event = orm_event(db, deco.org_id)
    scene = orm_scene(db, event)
    item = orm_item(db, deco.org_id, deleted_at=utcnow())
    db.commit()
    with pytest.raises(NotFound):
        get_item_or_404(db, deco, item.id)
    assert get_item_or_404(db, deco, item.id, include_deleted=True) is item
    event.deleted_at = utcnow()
    db.commit()
    with pytest.raises(NotFound):
        get_event_or_404(db, deco, event.id)
    with pytest.raises(NotFound):
        get_scene_or_404(db, deco, scene.id)  # scene of a deleted event
    assert get_scene_or_404(db, deco, scene.id, include_deleted=True) is scene
    event.deleted_at = None
    scene.deleted_at = utcnow()
    db.commit()
    with pytest.raises(NotFound):
        get_scene_or_404(db, deco, scene.id)
