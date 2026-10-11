"""B6 events (DV-FR-91): CRUD, venue usability (shares), validation, list filters, status pipeline, detail
summaries and counts, soft delete, roles and cross-org isolation."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import API, orm_event, orm_item, orm_scene
from test_events_support import api_client, api_event, make_image, make_venue, make_voter, place, share_venue

from app.db.models import Comment, Event, Vote
from app.services.events.lifecycle import check_event_transition, event_next_statuses


@pytest.fixture
def setup(client, owner, db):
    venue, photos = make_venue(db, owner.org_id)
    db.commit()
    created = api_client(client, owner)
    return {"venue": venue, "photos": photos, "client": created}


def _create(client, actor, setup, **fields):
    return api_event(client, actor, client_id=setup["client"]["id"], venue_id=setup["venue"].id, **fields)


# ---------------------------------------------------------------------------------------------
# create / get
# ---------------------------------------------------------------------------------------------
def test_create_event_happy_path(client, owner, setup):
    body = _create(client, owner, setup, start_time="18:30", notes="  Ballroom lantai 2 ")
    assert body["status"] == "lead" and body["next_statuses"] == ["concept", "cancelled", "lost"]
    assert body["seats_per_table"] == 10 and body["table_count"] == 30 and body["table_count_override"] is None
    assert body["start_time"] == "18:30" and body["notes"] == "Ballroom lantai 2"
    assert body["client"]["id"] == setup["client"]["id"] and body["client"]["phone"] == "+6281234567890"
    assert body["venue"]["id"] == setup["venue"].id and body["venue"]["access_level"] == "owner"
    assert body["venue"]["dimensions"]["width_m"] == 30.0
    assert body["scenes"] == [] and body["counts"] == {"scenes": 0, "open_comments": 0, "votes": 0, "voters": 0}
    assert body["locale"] == "id" and body["created_by"] == owner.user_id
    fetched = client.get(f"{API}/events/{body['id']}", headers=owner.headers).json()
    assert fetched["name"] == "Wedding Ayu & Budi"


def test_table_count_rules(client, owner, setup):
    assert _create(client, owner, setup, guest_count=301, seats_per_table=8)["table_count"] == 38
    assert _create(client, owner, setup, guest_count=301, table_count_override=20)["table_count"] == 20
    layout = {"source": "prd2", "table_count": 33, "tables": [{"id": "T1", "seats": 10, "position": [1, 0, 2]}]}
    body = _create(client, owner, setup, layout=layout)
    assert body["table_count"] == 33 and body["layout"]["tables"][0]["position"] == [1.0, 0.0, 2.0]


def test_seats_default_follows_org_settings(client, owner, setup):
    response = client.patch(f"{API}/org", json={"settings": {"seats_per_table_default": 8}}, headers=owner.headers)
    assert response.status_code == 200
    assert _create(client, owner, setup)["seats_per_table"] == 8


@pytest.mark.parametrize(
    "fields",
    [{"guest_count": 0}, {"guest_count": 10001}, {"seats_per_table": 0}, {"seats_per_table": 31},
     {"table_count_override": 0}, {"start_time": "25:00"}, {"start_time": "7pm"}, {"event_type": "party"},
     {"event_date": "2027-02-30"}, {"status": "booked"}, {"name": ""}, {"layout": {"table_count": -1}}],
)
def test_create_event_validation(client, owner, setup, fields):
    payload = {"client_id": setup["client"]["id"], "venue_id": setup["venue"].id, "name": "W",
               "event_date": "2027-05-01", "guest_count": 100, **fields}
    response = client.post(f"{API}/events", json=payload, headers=owner.headers)
    assert response.status_code == 422, (fields, response.text)


def test_guest_count_is_required(client, owner, setup):
    payload = {"client_id": setup["client"]["id"], "venue_id": setup["venue"].id, "name": "W",
               "event_date": "2027-05-01"}
    assert client.post(f"{API}/events", json=payload, headers=owner.headers).status_code == 422


def test_venue_must_be_usable(client, owner, other_org, db, setup):
    venue_use, _ = make_venue(db, other_org.org_id, name="Hotel Use")
    venue_edit, _ = make_venue(db, other_org.org_id, name="Hotel Edit")
    venue_view, _ = make_venue(db, other_org.org_id, name="Hotel View")
    venue_none, _ = make_venue(db, other_org.org_id, name="Hotel Private")
    revoked, _ = make_venue(db, other_org.org_id, name="Hotel Revoked")
    share_venue(db, venue_use, owner.org_id, "use")
    share_venue(db, venue_edit, owner.org_id, "edit")
    share_venue(db, venue_view, owner.org_id, "view")
    from app.core.timeutil import utcnow

    share_venue(db, revoked, owner.org_id, "use").revoked_at = utcnow()
    db.commit()
    client_id = setup["client"]["id"]
    for venue in (venue_use, venue_edit):
        body = api_event(client, owner, client_id=client_id, venue_id=venue.id)
        assert body["venue"]["access_level"] in ("use", "edit")
    payload = {"client_id": client_id, "name": "W", "event_date": "2027-05-01", "guest_count": 10}
    response = client.post(f"{API}/events", json={**payload, "venue_id": venue_view.id}, headers=owner.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "events.venue_not_usable"
    for venue in (venue_none, revoked):
        response = client.post(f"{API}/events", json={**payload, "venue_id": venue.id}, headers=owner.headers)
        assert response.status_code == 404 and response.json()["error"]["code"] == "venue.not_found"


def test_client_must_belong_to_org(client, owner, other_org, setup):
    foreign = api_client(client, other_org)
    payload = {"client_id": foreign["id"], "venue_id": setup["venue"].id, "name": "W", "event_date": "2027-05-01",
               "guest_count": 10}
    response = client.post(f"{API}/events", json=payload, headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "events.client_not_found"


# ---------------------------------------------------------------------------------------------
# list & filters
# ---------------------------------------------------------------------------------------------
def test_list_filters_sort_and_pagination(client, owner, db, setup):
    other_venue, _ = make_venue(db, owner.org_id, name="Garden Kenanga")
    db.commit()
    second_client = api_client(client, owner, name="Citra", partner_name="Dimas", phone=None, email=None)
    e1 = _create(client, owner, setup, name="Akad Ayu", event_date="2027-03-01")
    e2 = _create(client, owner, setup, name="Resepsi Ayu", event_date="2027-03-15", guest_count=500)
    e3 = api_event(client, owner, client_id=second_client["id"], venue_id=other_venue.id, name="Lamaran",
                   event_type="engagement", event_date="2027-01-10", status="concept")

    def ids(**params):
        response = client.get(f"{API}/events", params=params, headers=owner.headers)
        assert response.status_code == 200, response.text
        return [e["id"] for e in response.json()["items"]]

    assert ids() == [e3["id"], e1["id"], e2["id"]]  # default: event_date ascending
    assert ids(sort="-event_date") == [e2["id"], e1["id"], e3["id"]]
    assert ids(sort="-guest_count")[0] == e2["id"]
    assert ids(q="resepsi") == [e2["id"]]
    assert ids(q="dimas") == [e3["id"]]  # client partner name
    assert set(ids(q="kenanga")) == {e3["id"]}  # venue name
    assert ids(status="concept") == [e3["id"]]
    assert set(ids(status=["lead", "concept"])) == {e1["id"], e2["id"], e3["id"]}
    assert set(ids(venue_id=setup["venue"].id)) == {e1["id"], e2["id"]}
    assert ids(client_id=second_client["id"]) == [e3["id"]]
    assert ids(date_from="2027-03-01", date_to="2027-03-10") == [e1["id"]]
    page = client.get(f"{API}/events", params={"limit": 1, "offset": 1}, headers=owner.headers).json()
    assert page["total"] == 3 and [e["id"] for e in page["items"]] == [e1["id"]]
    item = page["items"][0]
    assert item["client"]["name"] == "Ayu Lestari" and item["venue"]["name"] == "Ballroom Melati"
    assert item["scene_count"] == 0
    response = client.get(f"{API}/events", params={"date_from": "2027-04-01", "date_to": "2027-03-01"},
                          headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.invalid_date_range"
    assert client.get(f"{API}/events", params={"status": "bogus"}, headers=owner.headers).status_code == 422
    assert client.get(f"{API}/events", params={"sort": "venue"}, headers=owner.headers).status_code == 422


def test_deleted_events_are_hidden(client, owner, setup):
    e1 = _create(client, owner, setup)
    assert client.delete(f"{API}/events/{e1['id']}", headers=owner.headers).json() == {"ok": True}
    assert client.get(f"{API}/events", headers=owner.headers).json()["total"] == 0
    assert client.get(f"{API}/events/{e1['id']}", headers=owner.headers).status_code == 404
    assert client.patch(f"{API}/events/{e1['id']}", json={"name": "x"}, headers=owner.headers).status_code == 404


# ---------------------------------------------------------------------------------------------
# detail: scenes summary & counts
# ---------------------------------------------------------------------------------------------
def test_event_detail_scenes_and_counts(client, owner, db):
    venue, photos = make_venue(db, owner.org_id)
    event = orm_event(db, owner.org_id, venue)
    item = orm_item(db, owner.org_id)
    scene_a = orm_scene(db, event, label="A", name="Merah")
    scene_b = orm_scene(db, event, label="B", name="Putih")
    deleted = orm_scene(db, event, label="C", name="Gone")
    from app.core.timeutil import utcnow

    deleted.deleted_at = utcnow()
    place(db, scene_a, item, position=[1.0, 0.0, 1.0])
    place(db, scene_a, item, position=[2.0, 0.0, 1.0])
    image = make_image(db, owner.org_id, photos[1], scene_a)
    previews = {photos[1].id: {"image_id": image.id, "set_at": None, "set_by": None}}
    scene_a.data = {**scene_a.data, "area_previews": previews}
    make_image(db, owner.org_id, photos[2], scene_b)
    link, voter = make_voter(db, event, "Ibu Sari")
    _, voter2 = make_voter(db, event, "Pak Joko", link=link)
    db.add(Vote(event_id=event.id, voter_id=voter.id, scene_id=scene_a.id, preferred=True, rating=5))
    db.add(Vote(event_id=event.id, voter_id=voter2.id, scene_id=scene_a.id, preferred=False, rating=3))
    db.add(Comment(event_id=event.id, scene_id=scene_b.id, body="Lebih terang", author_type="voter", voter_id=voter.id))
    db.add(Comment(event_id=event.id, scene_id=scene_b.id, body="ok", author_type="voter", voter_id=voter.id,
                   status="resolved"))
    db.commit()

    body = client.get(f"{API}/events/{event.id}", headers=owner.headers).json()
    assert [s["label"] for s in body["scenes"]] == ["A", "B"]
    a, b = body["scenes"]
    assert a["item_count"] == 2 and a["vote_count"] == 2 and a["preferred_count"] == 1
    assert a["thumbnail_url"].startswith("/files/") and image.id in a["thumbnail_url"]
    assert b["thumbnail_url"] is not None and b["open_comment_count"] == 1
    assert body["counts"] == {"scenes": 2, "open_comments": 1, "votes": 2, "voters": 2}
    assert "clean" not in str(body)  # unlabelled images are never exposed


def test_crew_sees_events_without_client_contact(client, owner, make_member, setup):
    created = _create(client, owner, setup)
    crew = make_member("crew")
    body = client.get(f"{API}/events/{created['id']}", headers=crew.headers).json()
    assert body["client"]["name"] == "Ayu Lestari"
    assert body["client"]["phone"] is None and body["client"]["email"] is None
    listed = client.get(f"{API}/events", headers=crew.headers).json()["items"][0]
    assert listed["client"]["phone"] is None


# ---------------------------------------------------------------------------------------------
# update & status pipeline
# ---------------------------------------------------------------------------------------------
def test_event_status_pipeline_unit():
    assert event_next_statuses("lead") == ["concept", "cancelled", "lost"]
    assert event_next_statuses("booked") == ["completed", "cancelled", "lost"]
    assert event_next_statuses("completed") == []
    assert event_next_statuses("cancelled") == ["lead"] and event_next_statuses("lost") == ["lead"]
    assert check_event_transition("lead", "lead", "en") is False
    assert check_event_transition("approved", "booked", "en") is True


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        (["concept", "proposal_sent", "approved", "booked", "completed"], True),
        (["cancelled", "lead", "concept"], True),
        (["concept", "lost", "lead"], True),
        (["approved"], False),  # skipping stages
        (["concept", "lead"], False),  # backwards
        (["cancelled", "concept"], False),  # reopen only to lead
        (["concept", "proposal_sent", "approved", "booked", "completed", "cancelled"], False),
    ],
)
def test_event_status_transitions(client, owner, setup, path, ok):
    created = _create(client, owner, setup)
    responses = [client.patch(f"{API}/events/{created['id']}", json={"status": s}, headers=owner.headers) for s in path]
    if ok:
        assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
        assert responses[-1].json()["status"] == path[-1]
    else:
        last = responses[-1]
        assert all(r.status_code == 200 for r in responses[:-1])
        assert last.status_code == 409 and last.json()["error"]["code"] == "events.invalid_transition"
        assert last.json()["error"]["details"]["to"] == path[-1]


def test_same_status_is_a_noop(client, owner, setup):
    created = _create(client, owner, setup)
    response = client.patch(f"{API}/events/{created['id']}", json={"status": "lead"}, headers=owner.headers)
    assert response.status_code == 200 and response.json()["status"] == "lead"


def test_update_event_fields(client, owner, setup, db):
    created = _create(client, owner, setup, start_time="10:00", table_count_override=20, notes="n")
    second = api_client(client, owner, name="Citra", phone=None, email=None)
    response = client.patch(
        f"{API}/events/{created['id']}",
        json={"name": "Resepsi", "event_date": "2027-06-01", "guest_count": 120, "seats_per_table": 12,
              "start_time": None, "table_count_override": None, "notes": None, "event_type": "engagement",
              "client_id": second["id"], "locale": "en"},
        headers=owner.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Resepsi" and body["event_date"] == "2027-06-01" and body["guest_count"] == 120
    assert body["start_time"] is None and body["table_count_override"] is None and body["notes"] is None
    assert body["table_count"] == 10 and body["event_type"] == "engagement" and body["client"]["id"] == second["id"]
    assert body["locale"] == "en"
    invalid = client.patch(f"{API}/events/{created['id']}", json={"guest_count": 0}, headers=owner.headers)
    assert invalid.status_code == 422


def test_venue_change_rules(client, owner, other_org, db, setup):
    created = _create(client, owner, setup)
    new_venue, _ = make_venue(db, owner.org_id, name="Garden")
    viewed, _ = make_venue(db, other_org.org_id, name="View only")
    share_venue(db, viewed, owner.org_id, "view")
    db.commit()
    response = client.patch(f"{API}/events/{created['id']}", json={"venue_id": viewed.id}, headers=owner.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "events.venue_not_usable"
    response = client.patch(f"{API}/events/{created['id']}", json={"venue_id": new_venue.id}, headers=owner.headers)
    assert response.status_code == 200 and response.json()["venue"]["id"] == new_venue.id

    # an option with photo placements blocks a venue change
    event = db.get(Event, created["id"])
    db.expire_all()
    scene = orm_scene(db, event)
    photo = make_venue(db, owner.org_id, name="tmp")[1][0]
    photo.venue_id = new_venue.id
    place(db, scene, orm_item(db, owner.org_id), space="photo", photo_id=photo.id, position=[0.5, 0.5],
          rotation=[0.0], scale=[1.0, 1.0, 1.0])
    db.commit()
    response = client.patch(f"{API}/events/{created['id']}", json={"venue_id": setup["venue"].id},
                            headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.venue_change_blocked"


@pytest.mark.parametrize("final", ["booked", "completed"])
def test_booked_or_completed_events_cannot_be_deleted(client, owner, setup, final):
    created = _create(client, owner, setup)
    for s in ["concept", "proposal_sent", "approved", "booked", "completed"]:
        response = client.patch(f"{API}/events/{created['id']}", json={"status": s}, headers=owner.headers)
        assert response.status_code == 200
        if s == final:
            break
    response = client.delete(f"{API}/events/{created['id']}", headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.cannot_delete"


def test_cancelled_events_can_be_deleted(client, owner, setup):
    created = _create(client, owner, setup)
    client.patch(f"{API}/events/{created['id']}", json={"status": "cancelled"}, headers=owner.headers)
    assert client.delete(f"{API}/events/{created['id']}", headers=owner.headers).status_code == 200


# ---------------------------------------------------------------------------------------------
# roles & isolation
# ---------------------------------------------------------------------------------------------
def test_event_roles(client, owner, make_member, setup):
    created = _create(client, owner, setup)
    sales, designer, crew = make_member("sales"), make_member("designer"), make_member("crew")
    assert _create(client, sales, setup)["created_by"] == sales.user_id
    assert _create(client, designer, setup)["id"]
    assert client.get(f"{API}/events/{created['id']}", headers=crew.headers).status_code == 200
    assert client.get(f"{API}/events", headers=crew.headers).json()["total"] == 3
    payload = {"client_id": setup["client"]["id"], "venue_id": setup["venue"].id, "name": "W",
               "event_date": "2027-05-01", "guest_count": 10}
    assert client.post(f"{API}/events", json=payload, headers=crew.headers).status_code == 403
    assert client.patch(f"{API}/events/{created['id']}", json={"name": "x"}, headers=crew.headers).status_code == 403
    assert client.delete(f"{API}/events/{created['id']}", headers=crew.headers).status_code == 403
    moved = client.patch(f"{API}/events/{created['id']}", json={"status": "concept"}, headers=sales.headers)
    assert moved.status_code == 200


def test_cross_org_events_are_404(client, owner, other_org, setup):
    created = _create(client, owner, setup)
    for method, kwargs in (("get", {}), ("patch", {"json": {"name": "x"}}), ("delete", {})):
        response = getattr(client, method)(f"{API}/events/{created['id']}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404 and response.json()["error"]["code"] == "event.not_found"
    assert client.get(f"{API}/events", headers=other_org.headers).json()["total"] == 0
    # other org cannot use my venue nor my client
    their_client = api_client(client, other_org)
    payload = {"client_id": their_client["id"], "venue_id": setup["venue"].id, "name": "W",
               "event_date": "2027-05-01", "guest_count": 10}
    assert client.post(f"{API}/events", json=payload, headers=other_org.headers).status_code == 404


def test_event_date_roundtrip(client, owner, setup, db):
    created = _create(client, owner, setup, event_date="2027-12-31")
    db.expire_all()
    assert db.get(Event, created["id"]).event_date == date(2027, 12, 31)
