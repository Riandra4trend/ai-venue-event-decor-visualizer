"""B7 public share page: visibility (draft scenes hidden), signed URLs, PIN flow + lockout, voters + limits,
rate limit, access statistics, N+1 guard and cross-event isolation."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from conftest import API, orm_event, orm_photo, orm_scene, orm_venue
from sqlalchemy import event as sa_event
from sqlalchemy import select
from test_share_support import (
    CLIENT_EMAIL,
    CLIENT_PHONE,
    build_world,
    create_link,
    join,
    share_url,
    voter_headers,
)

from app.core.config import reset_settings
from app.core.security import hash_token
from app.core.timeutil import utcnow
from app.db.models import AuditLog, Comment, Organization, Scene, ShareLink, Theme, Venue, VenueShare, Vote, Voter
from app.db.session import get_engine


def _row(db, model, row_id):
    db.expire_all()
    return db.get(model, row_id)


# ---------------------------------------------------------------------------------------------
# the share page
# ---------------------------------------------------------------------------------------------
def test_share_page_exposes_only_client_visible_options(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    response = client.get(share_url(link["token"]))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    page = response.json()
    assert [o["label"] for o in page["options"]] == ["A", "C", "E"]  # draft B and internal D never exposed
    assert [o["status"] for o in page["options"]] == ["client_visible", "approved", "client_selected"]
    assert page["vendor"] == {"name": "Dekorasi Melati", "logo_url": None}
    assert page["event"] == {
        "name": "Wedding Ayu & Budi", "event_type": "wedding", "event_date": "2027-05-01",
        "venue": {"name": "Ballroom Melati", "city": "Jakarta"}, "guest_count": 300,
    }
    assert page["permissions"] == link["permissions"] and page["pin_required"] is False
    assert page["voter"] is None and page["voter_token_invalid"] is False
    assert page["proposal_available"] is False and page["ar_available"] is False
    assert page["locale"] == "id"

    option_a, option_c, option_e = page["options"]
    assert option_a["name"] == "Option A" and option_a["palette"] == ["#B3001B", "#FFFFFF"]
    assert option_a["version_number"] == 0 and option_a["ar_available"] is False
    assert [a["photo_id"] for a in option_a["areas"]] == [p.id for p in world.photos]
    area = option_a["areas"][0]
    assert area["shot_type"] == "pelaminan" and area["area_label"] == "Pelaminan utama"
    assert area["comments_count"] == 0
    assert area["preview"]["image_id"] == world.image("A", 0).id
    assert area["preview"]["is_ai_preview"] is True and area["preview"]["mode"] == "catalog"
    assert "/labeled.png?" in area["preview"]["url"] and "/thumb.jpg?" in area["preview"]["thumb_url"]
    assert area["original"]["url"].startswith("/files/orgs/") and area["original"]["width"] == 1024
    # option C: only the pelaminan has a preview (inspiration mode); option E has none
    assert [bool(a["preview"]) for a in option_c["areas"]] == [True, False, False]
    assert option_c["areas"][0]["preview"]["mode"] == "inspiration"
    assert all(a["preview"] is None for a in option_e["areas"])

    text = response.text
    for scene in (world.scene("B"), world.scene("D")):
        assert scene.id not in text
    for key, image in world.images.items():
        assert image.clean_key.split("/")[-1] not in text  # unlabeled images never leak
        if key[0] in ("B", "D"):
            assert image.id not in text
    assert world.hidden_images[0].id not in text  # unchosen variations never leak
    for secret in (CLIENT_PHONE, CLIENT_EMAIL, "very private note", "internal event note", link["id"],
                   "image_key", "orgs/" + owner.org_id + "/previews/" + world.image("A", 0).id + "/clean"):
        assert secret not in text


def test_signed_urls_cover_a_share_session_and_are_stable(client, db, owner, monkeypatch):
    import app.core.security as security
    import app.services.share.common as share_common
    from app.core.timeutil import from_timestamp

    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    frozen = int(utcnow().timestamp())
    monkeypatch.setattr(security, "utcnow", lambda: from_timestamp(frozen))
    monkeypatch.setattr(share_common, "unix_now", lambda: frozen)
    first = client.get(share_url(link["token"])).json()
    url = first["options"][0]["areas"][0]["preview"]["url"]
    exp = int(parse_qs(urlparse(url).query)["exp"][0])
    assert exp - frozen >= 12 * 3600 and exp % 3600 == 0 and exp - frozen <= 13 * 3600
    # later in the same hour → identical URLs (browser cache hits on reload)
    later = frozen + min(600, max(0, (exp - 12 * 3600) - frozen - 1))
    monkeypatch.setattr(security, "utcnow", lambda: from_timestamp(later))
    monkeypatch.setattr(share_common, "unix_now", lambda: later)
    second = client.get(share_url(link["token"])).json()
    assert url == second["options"][0]["areas"][0]["preview"]["url"]
    image = client.get(url)  # the file itself is missing in this ORM world, but the signature is valid
    assert image.status_code == 404 and image.json()["error"]["code"] == "files.not_found"


def test_theme_name_localized_and_link_scene_restriction(client, db, owner):
    world = build_world(db, owner.org_id)
    theme = Theme(org_id=owner.org_id, key="red-romance", name={"en": "Red Romance", "id": "Romansa Merah"},
                  palette=[{"hex": "#aa0000", "role": "primary", "name": "Merah"}])
    db.add(theme)
    db.flush()
    world.scene("C").theme_id = theme.id
    db.commit()
    link = create_link(client, owner, world.event.id, scene_ids=[world.scene("C").id, world.scene("B").id])
    page = client.get(share_url(link["token"])).json()
    assert [o["label"] for o in page["options"]] == ["C"]  # ∩ visible statuses
    assert page["options"][0]["theme_name"] == "Romansa Merah"
    assert page["options"][0]["palette"] == ["#AA0000"]  # falls back to the theme palette
    english = client.get(share_url(link["token"]), headers={"Accept-Language": "en-US,en;q=0.9"}).json()
    assert english["locale"] == "en" and english["options"][0]["theme_name"] == "Red Romance"
    assert client.get(share_url(link["token"]), params={"lang": "en"}).json()["locale"] == "en"


def test_deleted_rows_are_not_exposed(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    world.image("A", 1).deleted_at = utcnow()
    world.photos[2].deleted_at = utcnow()
    world.scene("C").deleted_at = utcnow()
    db.commit()
    page = client.get(share_url(link["token"])).json()
    assert [o["label"] for o in page["options"]] == ["A", "E"]
    areas = page["options"][0]["areas"]
    assert [a["photo_id"] for a in areas] == [world.photos[0].id, world.photos[1].id]
    assert areas[1]["preview"] is None
    # a preview whose image belongs to another photo / organization is ignored
    data = dict(world.scene("A").data)
    data["area_previews"] = {
        world.photos[0].id: {"image_id": world.image("A", 1).id},  # image of photo 1
        world.photos[1].id: {"image_id": "missing"},
    }
    world.scene("A").data = data
    db.commit()
    page = client.get(share_url(link["token"])).json()
    assert all(a["preview"] is None for a in page["options"][0]["areas"])


def test_shared_venue_photos_follow_venue_access(client, db, owner, other_org):
    """DV-FR-94: a decorator using a hotel's shared venue sees the hotel's photos and its own uploads, never
    another grantee's; when the hotel revokes the share, the client page shows no venue photos any more."""
    hotel = db.get(Organization, other_org.org_id)
    third = Organization(name="Competitor", slug="competitor-decor")
    db.add(third)
    db.flush()
    venue = orm_venue(db, hotel.id, name="Hotel Ballroom", city="Bandung")
    share = VenueShare(venue_id=venue.id, org_id=owner.org_id, permission="use")
    db.add_all([share, VenueShare(venue_id=venue.id, org_id=third.id, permission="use")])
    db.flush()
    hotel_photo = orm_photo(db, venue, hotel.id, sort_order=0)
    own_photo = orm_photo(db, venue, owner.org_id, sort_order=1)
    orm_photo(db, venue, third.id, sort_order=2)  # competitor's upload
    event = orm_event(db, owner.org_id, venue=venue)
    orm_scene(db, event, status="client_visible")
    db.commit()
    link = create_link(client, owner, event.id)
    page = client.get(share_url(link["token"])).json()
    assert [a["photo_id"] for a in page["options"][0]["areas"]] == [hotel_photo.id, own_photo.id]
    assert page["event"]["venue"] == {"name": "Hotel Ballroom", "city": "Bandung"}
    share.revoked_at = utcnow()
    db.commit()
    assert client.get(share_url(link["token"])).json()["options"][0]["areas"] == []


def test_ar_available_needs_permission_and_3d_items(client, db, owner):
    from conftest import orm_item

    from app.db.models import PlacedItem

    world = build_world(db, owner.org_id)
    item = orm_item(db, owner.org_id)
    db.add(PlacedItem(scene_id=world.scene("A").id, catalog_item_id=item.id, space="venue3d"))
    db.add(PlacedItem(scene_id=world.scene("C").id, catalog_item_id=item.id, space="photo", position=[0.5, 0.8]))
    db.commit()
    link = create_link(client, owner, world.event.id)
    page = client.get(share_url(link["token"])).json()
    assert page["ar_available"] is True
    assert [o["ar_available"] for o in page["options"]] == [True, False, False]
    no_ar = create_link(client, owner, world.event.id, permissions={"view_ar": False})
    page = client.get(share_url(no_ar["token"])).json()
    assert page["ar_available"] is False and not any(o["ar_available"] for o in page["options"])


def test_access_count_at_most_once_per_minute(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    for _ in range(3):
        assert client.get(share_url(link["token"])).status_code == 200
    row = _row(db, ShareLink, link["id"])
    assert row.access_count == 1 and row.last_accessed_at is not None
    row.last_accessed_at = utcnow() - timedelta(seconds=61)
    db.commit()
    updated_at = _row(db, ShareLink, link["id"]).updated_at
    client.get(share_url(link["token"]))
    row = _row(db, ShareLink, link["id"])
    assert row.access_count == 2 and row.updated_at == updated_at  # statistics do not touch updated_at
    vendor_view = client.get(f"{API}/share-links/{link['id']}", headers=owner.headers).json()
    assert vendor_view["access_count"] == 2 and vendor_view["last_accessed_at"]
    # sub-resources do not count as visits
    voter, voter_token = join(client, link["token"])
    client.get(share_url(link["token"], "/me"), headers=voter_headers(voter_token))
    assert _row(db, ShareLink, link["id"]).access_count == 2
    client.get(share_url(link["token"]), headers=voter_headers(voter_token))
    assert _row(db, Voter, voter["id"]).last_seen_at is not None


def test_share_page_query_count_does_not_grow_with_content(client, db, owner):
    """Eager loading: the number of SQL statements is independent of the number of options and areas."""
    small = build_world(db, owner.org_id, n_photos=1, statuses={"A": "client_visible"})
    large = build_world(db, owner.org_id, n_photos=3, statuses={"A": "client_visible", "C": "approved",
                                                               "E": "client_selected", "F": "client_visible"})
    small_link = create_link(client, owner, small.event.id)
    large_link = create_link(client, owner, large.event.id)
    engine = get_engine()
    statements: list[str] = []

    def count(_conn, _cursor, statement, *_args):
        statements.append(statement)

    sa_event.listen(engine, "before_cursor_execute", count)
    try:
        statements.clear()
        assert client.get(share_url(small_link["token"])).status_code == 200
        small_count = len(statements)
        statements.clear()
        page = client.get(share_url(large_link["token"])).json()
        large_count = len(statements)
    finally:
        sa_event.remove(engine, "before_cursor_execute", count)
    assert len(page["options"]) == 4 and sum(len(o["areas"]) for o in page["options"]) == 12
    assert large_count == small_count, (small_count, large_count)
    assert large_count <= 25


# ---------------------------------------------------------------------------------------------
# tokens: unknown / revoked / expired
# ---------------------------------------------------------------------------------------------
def test_unknown_revoked_and_expired_tokens_everywhere(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    _voter, voter_token = join(client, link["token"])
    suffixes = [("get", ""), ("post", "/voters"), ("get", "/me"), ("put", "/votes"), ("get", "/votes/summary"),
                ("get", "/comments"), ("post", "/comments"), ("get", "/favorites"), ("get", "/proposal"),
                ("post", "/unlock")]
    bodies = {("post", "/voters"): {"name": "X"},
              ("put", "/votes"): {"scene_id": world.scene("A").id, "preferred": True},
              ("post", "/comments"): {"body": "hi"}, ("post", "/unlock"): {"pin": "1234"}}

    def call(token, method, suffix):
        kwargs = {"headers": voter_headers(voter_token)}
        if (method, suffix) in bodies:
            kwargs["json"] = bodies[(method, suffix)]
        return getattr(client, method)(share_url(token, suffix), **kwargs)

    for method, suffix in suffixes:
        response = call("x" * 43, method, suffix)
        assert response.status_code == 404 and response.json()["error"]["code"] == "share.not_found", suffix
    row = _row(db, ShareLink, link["id"])
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    for method, suffix in suffixes:
        response = call(link["token"], method, suffix)
        assert response.status_code == 410 and response.json()["error"]["code"] == "share.expired", suffix
    row.expires_at = utcnow() + timedelta(days=1)
    row.revoked_at = utcnow()
    db.commit()
    for method, suffix in suffixes:
        response = call(link["token"], method, suffix)
        assert response.status_code == 404 and response.json()["error"]["code"] == "share.not_found", suffix
    too_long = client.get(share_url("y" * 129))
    assert too_long.status_code in (404, 422)


# ---------------------------------------------------------------------------------------------
# PIN flow
# ---------------------------------------------------------------------------------------------
def test_pin_required_reveals_only_vendor_and_locale(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id, pin="2468", default_locale="en")
    locked = client.get(share_url(link["token"]))
    assert locked.status_code == 401
    error = locked.json()["error"]
    assert error["code"] == "share.pin_required"
    assert error["details"] == {"vendor": {"name": "Dekorasi Melati", "logo_url": None}, "pin_required": True,
                                "locale": "en"}
    assert error["message"] == "Enter the PIN to open this link."
    assert locked.headers["www-authenticate"] == "ShareSession"
    for secret in ("Wedding", "Ayu", "Ballroom", world.scene("A").id, world.photos[0].id):
        assert secret not in locked.text
    stale = client.get(share_url(link["token"]), headers={"X-Share-Session": "garbage.token.value"})
    assert stale.status_code == 401 and stale.json()["error"]["code"] == "share.session_invalid"
    assert set(stale.json()["error"]["details"]) == {"vendor", "pin_required", "locale"}
    # every other public endpoint is locked as well
    for method, suffix in (("post", "/voters"), ("get", "/votes/summary"), ("get", "/proposal")):
        kwargs = {"json": {"name": "Ayu"}} if suffix == "/voters" else {}
        response = getattr(client, method)(share_url(link["token"], suffix), **kwargs)
        assert response.status_code == 401 and response.json()["error"]["code"] == "share.pin_required"
    assert _row(db, ShareLink, link["id"]).access_count == 0  # locked views are not visits


def test_unlock_flow_with_session_and_voter(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id, pin="2468")
    unlocked = client.post(share_url(link["token"], "/unlock"), json={"pin": "2468"})
    assert unlocked.status_code == 200, unlocked.text
    body = unlocked.json()
    assert body["expires_in"] == 12 * 3600 and body["share_session"]
    headers = {"X-Share-Session": body["share_session"]}
    page = client.get(share_url(link["token"]), headers=headers)
    assert page.status_code == 200 and page.json()["pin_required"] is True
    voter, voter_token = join(client, link["token"], headers=headers)
    me = client.get(share_url(link["token"], "/me"), headers={**headers, **voter_headers(voter_token)})
    assert me.status_code == 200 and me.json()["voter"]["id"] == voter["id"]
    # without the session the voter token alone does not open a PIN link
    no_session = client.get(share_url(link["token"], "/me"), headers=voter_headers(voter_token))
    assert no_session.status_code == 401 and no_session.json()["error"]["code"] == "share.pin_required"
    # a session of another link is useless
    other = create_link(client, owner, world.event.id, pin="2468")
    foreign = client.get(share_url(other["token"]), headers=headers)
    assert foreign.status_code == 401 and foreign.json()["error"]["code"] == "share.session_invalid"
    # unlocking a link without a PIN simply works
    open_link = create_link(client, owner, world.event.id)
    assert client.post(share_url(open_link["token"], "/unlock"), json={"pin": "0000"}).status_code == 200


def test_pin_lockout_after_five_failures(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id, pin="2468", default_locale="en")
    url = share_url(link["token"], "/unlock")
    malformed = client.post(url, json={"pin": "12"})
    assert malformed.status_code == 422  # not a PIN at all: not counted
    for attempt in range(1, 5):
        wrong = client.post(url, json={"pin": "1111"})
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "share.pin_invalid"
        assert wrong.json()["error"]["details"] == {"attempts_left": 5 - attempt}
        assert wrong.json()["error"]["message"] == f"Incorrect PIN. Attempts left: {5 - attempt}."
    fifth = client.post(url, json={"pin": "1111"})
    assert fifth.status_code == 429 and fifth.json()["error"]["code"] == "share.pin_locked"
    retry_after = int(fifth.headers["retry-after"])
    assert 14 * 60 < retry_after <= 15 * 60
    assert fifth.json()["error"]["details"]["retry_after"] == retry_after
    assert "15 minute" in fifth.json()["error"]["message"]
    # even the right PIN is refused while locked
    locked = client.post(url, json={"pin": "2468"})
    assert locked.status_code == 429 and locked.json()["error"]["code"] == "share.pin_locked"
    row = _row(db, ShareLink, link["id"])
    assert row.pin_locked_until is not None and row.failed_pin_attempts == 0
    db.expire_all()
    audits = db.scalars(select(AuditLog).where(AuditLog.action == "share_link.pin_locked")).all()
    assert len(audits) == 1 and audits[0].actor == "system" and audits[0].entity_id == link["id"]
    vendor_view = client.get(f"{API}/share-links/{link['id']}", headers=owner.headers).json()
    assert vendor_view["pin_locked_until"] is not None
    # the lock expires: a fresh window of five attempts starts
    row.pin_locked_until = utcnow() - timedelta(seconds=1)
    db.commit()
    again = client.post(url, json={"pin": "9999"})
    assert again.status_code == 401 and again.json()["error"]["details"] == {"attempts_left": 4}
    ok = client.post(url, json={"pin": "2468"})
    assert ok.status_code == 200
    row = _row(db, ShareLink, link["id"])
    assert row.failed_pin_attempts == 0 and row.pin_locked_until is None


def test_pin_attempt_budget_is_reserved_atomically(client, db, owner):
    """Guesses beyond the budget (e.g. sent in parallel) are refused without being checked."""
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id, pin="2468")
    row = _row(db, ShareLink, link["id"])
    row.failed_pin_attempts = 5  # five guesses are in flight / already counted
    db.commit()
    response = client.post(share_url(link["token"], "/unlock"), json={"pin": "2468"})
    assert response.status_code == 429 and response.json()["error"]["code"] == "share.pin_locked"


# ---------------------------------------------------------------------------------------------
# voters
# ---------------------------------------------------------------------------------------------
def test_register_voter_me_and_rename(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    response = client.post(share_url(link["token"], "/voters"), json={"name": "  Ibu \n Sari‮ ", "role": "parent"})
    assert response.status_code == 201, response.text
    body = response.json()
    voter, token = body["voter"], body["voter_token"]
    assert voter["name"] == "Ibu Sari" and voter["role"] == "parent" and len(token) >= 43
    row = _row(db, Voter, voter["id"])
    assert row.token_hash == hash_token(token) and token not in json.dumps(row.to_dict(), default=str)
    assert row.event_id == world.event.id and row.share_link_id == link["id"]

    page = client.get(share_url(link["token"]), headers=voter_headers(token)).json()
    assert page["voter"]["id"] == voter["id"] and page["voter_token_invalid"] is False
    me = client.get(share_url(link["token"], "/me"), headers=voter_headers(token)).json()
    assert me == {"voter": voter, "votes": [], "favorite_image_ids": []}
    renamed = client.patch(share_url(link["token"], "/me"), json={"name": "Mama Sari"}, headers=voter_headers(token))
    assert renamed.status_code == 200 and renamed.json()["voter"]["name"] == "Mama Sari"
    assert renamed.json()["voter"]["role"] == "parent"
    default_role = client.post(share_url(link["token"], "/voters"), json={"name": "Om Budi"}).json()
    assert default_role["voter"]["role"] == "other"


def test_voter_required_and_stale_voter_tokens(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    missing = client.get(share_url(link["token"], "/me"))
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "share.voter_required"
    stale = client.get(share_url(link["token"]), headers=voter_headers("not-a-voter-token"))
    assert stale.status_code == 200
    assert stale.json()["voter"] is None and stale.json()["voter_token_invalid"] is True
    stale_me = client.patch(share_url(link["token"], "/me"), json={"name": "x"},
                            headers=voter_headers("not-a-voter-token"))
    assert stale_me.status_code == 401 and "voter" in stale_me.json()["error"]["code"]


def test_voter_validation(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    url = share_url(link["token"], "/voters")
    for body in ({"name": ""}, {"name": "   ‮ "}, {"name": "x" * 81}, {"name": "Ayu", "role": "boss"},
                 {"role": "couple"}, {"name": "Ayu", "extra": True}, {"name": 12}):
        response = client.post(url, json=body)
        assert response.status_code == 422, body
    assert client.post(url, json={"name": "x" * 80}).status_code == 201


def test_voter_limit_per_link(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    other = create_link(client, owner, world.event.id)
    for i in range(49):
        db.add(Voter(share_link_id=link["id"], event_id=world.event.id, name=f"Guest {i}", role="family",
                     token_hash=hash_token(f"token-{i}-" + "x" * 30)))
    db.commit()
    assert client.post(share_url(link["token"], "/voters"), json={"name": "Fiftieth"}).status_code == 201
    full = client.post(share_url(link["token"], "/voters"), json={"name": "One too many"}, params={"lang": "en"})
    assert full.status_code == 409 and full.json()["error"]["code"] == "share.too_many_voters"
    assert "50" in full.json()["error"]["message"] and full.json()["error"]["details"] == {"max": 50}
    # the cap is per link
    assert client.post(share_url(other["token"], "/voters"), json={"name": "Separate"}).status_code == 201


# ---------------------------------------------------------------------------------------------
# rate limit & permissions
# ---------------------------------------------------------------------------------------------
def test_public_rate_limit(client, db, owner, monkeypatch):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    other = create_link(client, owner, world.event.id)
    monkeypatch.setenv("RATE_LIMIT_PUBLIC_PER_MIN", "3")
    reset_settings()
    codes = [client.get(share_url(link["token"])).status_code for _ in range(3)]
    limited = client.post(share_url(link["token"], "/voters"), json={"name": "Ayu"})
    assert codes == [200, 200, 200]
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) >= 1
    assert client.get(share_url(other["token"])).status_code == 200  # separate bucket per token


def test_link_permissions_are_enforced(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id,
                       permissions={"vote": False, "comment": False, "favorite": False, "view_proposal": False})
    _voter, token = join(client, link["token"])
    headers = voter_headers(token)
    checks = [
        ("put", "/votes", {"scene_id": world.scene("A").id, "preferred": True}),
        ("delete", f"/votes/{world.scene('A').id}", None),
        ("get", "/votes/summary", None),
        ("get", "/comments", None),
        ("post", "/comments", {"body": "Bagus"}),
        ("get", "/favorites", None),
        ("post", "/favorites", {"image_id": world.image("A", 0).id}),
        ("delete", f"/favorites/{world.image('A', 0).id}", None),
        ("get", "/proposal", None),
    ]
    for method, suffix, body in checks:
        kwargs = {"headers": headers}
        if body is not None:
            kwargs["json"] = body
        response = getattr(client, method)(share_url(link["token"], suffix), **kwargs)
        assert response.status_code == 403, (method, suffix, response.text)
        assert response.json()["error"]["code"] == "share.permission_denied"


# ---------------------------------------------------------------------------------------------
# cross-event isolation
# ---------------------------------------------------------------------------------------------
def test_token_of_event_a_never_reaches_event_b(client, db, owner, other_org):
    world_a = build_world(db, owner.org_id, name="Event A")
    world_b = build_world(db, owner.org_id, venue=world_a.venue, name="Event B")  # same venue, same org
    world_x = build_world(db, other_org.org_id, name="Foreign event")
    link_a = create_link(client, owner, world_a.event.id)
    link_b = create_link(client, owner, world_b.event.id)
    _voter_a, token_a = join(client, link_a["token"], name="Ayu")
    voter_b, token_b = join(client, link_b["token"], name="Budi")
    headers = voter_headers(token_a)
    url = lambda suffix="": share_url(link_a["token"], suffix)  # noqa: E731

    # B's voter token is not a voter of link A
    page = client.get(url(), headers=voter_headers(token_b)).json()
    assert page["voter"] is None and page["voter_token_invalid"] is True
    assert client.put(url("/votes"), json={"scene_id": world_a.scene("A").id, "preferred": True},
                      headers=voter_headers(token_b)).status_code == 401

    for scene in (world_b.scene("A"), world_x.scene("A")):
        vote = client.put(url("/votes"), json={"scene_id": scene.id, "preferred": True}, headers=headers)
        assert vote.status_code == 404 and vote.json()["error"]["code"] == "share.scene_not_found"
        comment = client.post(url("/comments"), json={"scene_id": scene.id, "body": "x"}, headers=headers)
        assert comment.status_code == 404 and comment.json()["error"]["code"] == "share.scene_not_found"
    for image in (world_b.image("A", 0), world_x.image("A", 0)):
        comment = client.post(url("/comments"), json={"image_id": image.id, "body": "x", "x": 0.5, "y": 0.5},
                              headers=headers)
        assert comment.status_code == 404 and comment.json()["error"]["code"] == "share.image_not_found"
        favorite = client.post(url("/favorites"), json={"image_id": image.id}, headers=headers)
        assert favorite.status_code == 404 and favorite.json()["error"]["code"] == "share.image_not_found"
    # a scene of event A with an image of event B is rejected too
    mixed = client.post(url("/comments"), json={"scene_id": world_a.scene("A").id,
                                                "image_id": world_b.image("A", 0).id, "body": "x"}, headers=headers)
    assert mixed.status_code == 404
    # a foreign venue's photo is not visible; the shared venue's originals are (same venue)
    foreign_photo = client.post(url("/comments"), json={"photo_id": world_x.photos[0].id, "body": "x"},
                                headers=headers)
    assert foreign_photo.status_code == 404 and foreign_photo.json()["error"]["code"] == "share.photo_not_found"
    # B's comment can neither be listed nor answered through A
    b_comment = client.post(share_url(link_b["token"], "/comments"),
                            json={"scene_id": world_b.scene("A").id, "body": "Secret B"},
                            headers=voter_headers(token_b)).json()
    reply = client.post(url("/comments"), json={"parent_id": b_comment["id"], "body": "peek"}, headers=headers)
    assert reply.status_code == 404 and reply.json()["error"]["code"] == "share.comment_not_found"
    listing = client.get(url("/comments"), headers=headers).json()
    assert listing["total"] == 0 and "Secret B" not in json.dumps(listing)
    for params in ({"scene_id": world_b.scene("A").id}, {"image_id": world_b.image("A", 0).id}):
        assert client.get(url("/comments"), params=params, headers=headers).json()["total"] == 0
    # B's votes and favorites never show up in A's summary or board
    client.put(share_url(link_b["token"], "/votes"), json={"scene_id": world_b.scene("A").id, "preferred": True},
               headers=voter_headers(token_b))
    summary = client.get(url("/votes/summary"), headers=headers).json()
    assert {s["scene_id"] for s in summary["scenes"]} == {world_a.scene(x).id for x in "ACE"}
    assert summary["totals"]["preferred_votes"] == 0 and "Budi" not in json.dumps(summary)
    assert summary["totals"]["registered_voters"] == 1
    page = client.get(url(), headers=headers).json()
    assert world_b.scene("A").id not in json.dumps(page) and world_b.image("A", 0).id not in json.dumps(page)
    # B's vote on A's scene id through B's link is not possible either
    cross = client.put(share_url(link_b["token"], "/votes"), json={"scene_id": world_a.scene("A").id,
                                                                    "preferred": True},
                       headers=voter_headers(token_b))
    assert cross.status_code == 404
    db.expire_all()
    assert db.scalar(select(Vote).where(Vote.voter_id == voter_b["id"], Vote.scene_id == world_a.scene("A").id)) is None
    assert db.scalar(select(Comment).where(Comment.event_id == world_a.event.id)) is None
    assert db.get(Scene, world_a.scene("A").id).current_version_number == 0


def test_vendor_venue_rows_untouched_by_public_reads(client, db, owner):
    """Public reads never modify vendor data (only the link's access statistics)."""
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id)
    venue_updated = world.venue.updated_at
    scene_updated = world.scene("A").updated_at
    client.get(share_url(link["token"]))
    assert _row(db, Venue, world.venue.id).updated_at == venue_updated
    assert _row(db, Scene, world.scene("A").id).updated_at == scene_updated
    assert re.fullmatch(r"[A-Za-z0-9_-]{43,}", link["token"])
