"""B6 compare (DV-FR-50), global search and calendar (DV-FR-96)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from conftest import API, orm_event, orm_item, orm_photo, orm_scene
from test_events_support import api_client, make_image, make_theme, make_venue, place, share_venue

from app.core.timeutil import utcnow
from app.services.events.areas import shot_ranks, sort_areas


# ---------------------------------------------------------------------------------------------
# areas order (unit)
# ---------------------------------------------------------------------------------------------
def test_shot_ranks_follow_event_type():
    wedding = shot_ranks("wedding")
    assert wedding["entrance"] < wedding["aisle"] < wedding["pelaminan"] < wedding["ceiling"] < wedding["general"]
    corporate = shot_ranks("corporate")
    assert corporate["registration"] < corporate["stage"] < corporate["aisle"]
    unknown = shot_ranks(None)
    assert unknown["entrance"] == 0 and unknown["general"] == len(unknown) - 1


def test_shot_order_falls_back_without_b1(monkeypatch):
    import sys

    from app.services.events.areas import SHOT_ORDER_BY_EVENT_TYPE, capture_order

    capture_order.cache_clear()
    monkeypatch.setitem(sys.modules, "app.services.venues.shotlists", None)  # import fails
    try:
        ranks = shot_ranks("wedding")
        expected = SHOT_ORDER_BY_EVENT_TYPE["wedding"]
        assert sorted(ranks, key=ranks.get)[: len(expected)] == list(expected)
    finally:
        capture_order.cache_clear()


def test_sort_areas(db, owner):
    venue, photos = make_venue(db, owner.org_id, shots=("general", "ceiling", "aisle", "entrance", "aisle"))
    photos[2].sort_order, photos[4].sort_order = 5, 1
    db.commit()
    ordered = sort_areas(photos, "wedding")
    assert [p.shot_type for p in ordered] == ["entrance", "aisle", "aisle", "ceiling", "general"]
    assert ordered[1].id == photos[4].id  # same shot type → sort_order


# ---------------------------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def compare_world(db, owner):
    venue, photos = make_venue(db, owner.org_id, shots=("ceiling", "aisle", "entrance"))
    event = orm_event(db, owner.org_id, venue)
    theme = make_theme(db, None)
    item = orm_item(db, owner.org_id)
    a = orm_scene(db, event, label="A", name="Merah", theme_id=theme.id)
    b = orm_scene(db, event, label="B", name="Putih")
    c = orm_scene(db, event, label="C", name="Hijau")
    a.data = {**a.data, "palette": ["#B3001B"], "lighting_preset": "day"}
    place(db, a, item, quantity=3)
    place(db, a, item, space="photo", photo_id=photos[1].id, position=[0.5, 0.8], rotation=[0.0], scale=[1, 1, 1])
    entrance, aisle, ceiling = photos[2], photos[1], photos[0]
    # A: a selected preview for the aisle + older/newer latest images for the entrance
    selected = make_image(db, owner.org_id, aisle, a)
    newer_unselected = make_image(db, owner.org_id, aisle, a)
    old = make_image(db, owner.org_id, entrance, a)
    old.generation.created_at = utcnow() - timedelta(hours=2)
    newest_gen = make_image(db, owner.org_id, entrance, a, variation_index=0)
    make_image(db, owner.org_id, entrance, a, variation_index=1, gen=newest_gen.generation)
    make_image(db, owner.org_id, ceiling, a, status="failed")  # failed generation → ignored
    make_image(db, owner.org_id, ceiling, a, deleted=True)  # deleted → ignored
    a.data = {**a.data, "area_previews": {aisle.id: {"image_id": selected.id, "set_at": None, "set_by": None}}}
    # B: only a recolor (no generation) for the ceiling
    recolor = make_image(db, owner.org_id, ceiling, b, kind="recolor", generation=False)
    db.commit()
    return {"venue": venue, "photos": photos, "event": event, "theme": theme, "scenes": (a, b, c),
            "images": {"selected": selected, "newer": newer_unselected, "newest": newest_gen, "recolor": recolor}}


def _compare(client, actor, event_id, scene_ids, **params):
    return client.get(f"{API}/events/{event_id}/compare", params={"scene_ids": ",".join(scene_ids), **params},
                      headers=actor.headers)


def test_compare_per_area(client, owner, compare_world):
    a, b, c = compare_world["scenes"]
    images = compare_world["images"]
    response = _compare(client, owner, compare_world["event"].id, [b.id, a.id, c.id])
    assert response.status_code == 200, response.text
    body = response.json()
    assert [s["label"] for s in body["scenes"]] == ["B", "A", "C"]
    scene_a = body["scenes"][1]
    assert scene_a["theme_name"] == "Romansa Merah" and scene_a["palette"] == ["#B3001B"]
    assert scene_a["lighting_preset"] == "day" and scene_a["item_count"] == 2 and scene_a["total_quantity"] == 4
    assert scene_a["venue3d_item_count"] == 1 and scene_a["photo_item_count"] == 1 and scene_a["status"] == "draft"
    assert [area["shot_type"] for area in body["areas"]] == ["entrance", "aisle", "ceiling"]
    assert body["areas"][0]["shot_label"] == "Pintu masuk"

    entrance, aisle, ceiling = body["areas"]
    # entrance: A has no selection → latest generation, first variation
    assert [cell["scene_id"] for cell in entrance["cells"]] == [b.id, a.id, c.id]
    assert entrance["cells"][1]["source"] == "latest" and entrance["cells"][1]["image_id"] == images["newest"].id
    assert entrance["cells"][0] == {**entrance["cells"][0], "source": "original", "is_original": True, "image_id": None}
    assert entrance["cells"][0]["image_url"] == entrance["photo_url"]
    # aisle: the selected preview wins over a newer image
    assert aisle["cells"][1]["source"] == "selected" and aisle["cells"][1]["image_id"] == images["selected"].id
    # ceiling: failed / deleted images are ignored; B has a recolor without a generation
    assert ceiling["cells"][1]["source"] == "original"
    assert ceiling["cells"][0]["source"] == "latest" and ceiling["cells"][0]["kind"] == "recolor"
    assert "clean" not in str(body)


def test_compare_single_area_and_validation(client, owner, other_org, db, compare_world):
    a, b, c = compare_world["scenes"]
    event_id = compare_world["event"].id
    aisle = compare_world["photos"][1]
    body = _compare(client, owner, event_id, [a.id, b.id], photo_id=aisle.id).json()
    assert [area["photo_id"] for area in body["areas"]] == [aisle.id]
    assert _compare(client, owner, event_id, [a.id, b.id], photo_id="nope").status_code == 404

    response = _compare(client, owner, event_id, [a.id])
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.compare_scene_count"
    assert _compare(client, owner, event_id, [a.id, a.id]).status_code == 422  # duplicates collapse
    extra = [orm_scene(db, compare_world["event"], label=label) for label in ("D", "E")]
    db.commit()
    response = _compare(client, owner, event_id, [a.id, b.id, c.id, extra[0].id, extra[1].id])
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.compare_scene_count"
    assert _compare(client, owner, event_id, [a.id, b.id, c.id, extra[0].id]).status_code == 200

    other_event = orm_event(db, owner.org_id, compare_world["venue"])
    foreign_scene = orm_scene(db, other_event)
    c.deleted_at = utcnow()
    db.add(c)
    db.commit()
    for ids in ([a.id, foreign_scene.id], [a.id, c.id]):
        response = _compare(client, owner, event_id, ids)
        assert response.status_code == 422 and response.json()["error"]["code"] == "events.compare_invalid_scene"
    assert _compare(client, other_org, event_id, [a.id, b.id]).status_code == 404
    crew_like = client.get(f"{API}/events/{event_id}/compare", headers=owner.headers)
    assert crew_like.status_code == 422  # scene_ids is required


def test_compare_is_readable_by_crew(client, owner, make_member, compare_world):
    a, b, _ = compare_world["scenes"]
    crew = make_member("crew")
    assert _compare(client, crew, compare_world["event"].id, [a.id, b.id]).status_code == 200


# ---------------------------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------------------------
def test_search_venues_clients_events(client, owner, other_org, make_member, db):
    own_venue, _ = make_venue(db, owner.org_id, name="Ballroom Melati", city="Jakarta", shots=())
    shared, _ = make_venue(db, other_org.org_id, name="Melati Garden", city="Bogor", shots=())
    share_venue(db, shared, owner.org_id, "view")
    make_venue(db, other_org.org_id, name="Melati Private", shots=())
    gone, _ = make_venue(db, owner.org_id, name="Melati Lama", shots=())
    gone.deleted_at = utcnow()
    db.commit()
    melati_client = api_client(client, owner, name="Melati Putri", partner_name="Rudi", phone="0812-7777-8888")
    api_client(client, other_org, name="Melati Other Org")
    event = client.post(f"{API}/events", headers=owner.headers, json={
        "client_id": melati_client["id"], "venue_id": own_venue.id, "name": "Akad Melati & Rudi",
        "event_date": "2027-02-02", "guest_count": 50}).json()

    response = client.get(f"{API}/search", params={"q": "melati"}, headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [v["name"] for v in body["venues"]] == ["Ballroom Melati", "Melati Garden"]
    assert [v["access_level"] for v in body["venues"]] == ["owner", "view"]
    assert [c["name"] for c in body["clients"]] == ["Melati Putri"] and body["clients_included"] is True
    assert [e["id"] for e in body["events"]] == [event["id"]]
    assert body["events"][0]["venue_name"] == "Ballroom Melati" and body["events"][0]["client_name"] == "Melati Putri"
    # events match by client and venue names, clients by phone
    by_partner = client.get(f"{API}/search", params={"q": "rudi"}, headers=owner.headers).json()
    assert [e["id"] for e in by_partner["events"]] == [event["id"]]
    assert client.get(f"{API}/search", params={"q": "0812 7777"}, headers=owner.headers).json()["clients"][0]["id"] \
        == melati_client["id"]

    crew = make_member("crew")
    crew_body = client.get(f"{API}/search", params={"q": "melati"}, headers=crew.headers).json()
    assert crew_body["clients"] == [] and crew_body["clients_included"] is False and len(crew_body["events"]) == 1


def test_search_validation_and_limits(client, owner, db):
    for index in range(12):
        make_venue(db, owner.org_id, name=f"Hall {index:02d}", shots=())
    db.commit()
    assert len(client.get(f"{API}/search", params={"q": "hall"}, headers=owner.headers).json()["venues"]) == 10
    for q in ("a", "", " a "):
        response = client.get(f"{API}/search", params={"q": q}, headers=owner.headers)
        assert response.status_code == 422
    assert client.get(f"{API}/search", headers=owner.headers).status_code == 422
    assert client.get(f"{API}/search", params={"q": "%_"}, headers=owner.headers).json()["venues"] == []


# ---------------------------------------------------------------------------------------------
# calendar
# ---------------------------------------------------------------------------------------------
def test_calendar(client, owner, other_org, db):
    venue_a, _ = make_venue(db, owner.org_id, name="A", shots=())
    venue_b, _ = make_venue(db, owner.org_id, name="B", shots=())
    e1 = orm_event(db, owner.org_id, venue_a, name="Akad", event_date=date(2027, 3, 5), start_time="08:00")
    e2 = orm_event(db, owner.org_id, venue_b, name="Resepsi", event_date=date(2027, 3, 5), start_time="18:00")
    e3 = orm_event(db, owner.org_id, venue_a, name="Lamaran", event_date=date(2027, 3, 20))
    orm_event(db, owner.org_id, venue_a, name="April", event_date=date(2027, 4, 2))
    gone = orm_event(db, owner.org_id, venue_a, name="Deleted", event_date=date(2027, 3, 6))
    gone.deleted_at = utcnow()
    orm_event(db, other_org.org_id, None, name="Theirs", event_date=date(2027, 3, 5))
    db.commit()

    response = client.get(f"{API}/calendar", params={"from": "2027-03-01", "to": "2027-03-31"}, headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3 and body["date_from"] == "2027-03-01" and body["date_to"] == "2027-03-31"
    assert [d["date"] for d in body["days"]] == ["2027-03-05", "2027-03-20"]
    assert [e["id"] for e in body["days"][0]["events"]] == [e1.id, e2.id]
    assert body["days"][0]["events"][0]["venue"]["name"] == "A" and body["days"][0]["events"][0]["client"]["name"]
    by_venue = client.get(f"{API}/calendar", params={"from": "2027-03-01", "to": "2027-03-31", "venue_id": venue_a.id},
                          headers=owner.headers).json()
    assert [e["id"] for d in by_venue["days"] for e in d["events"]] == [e1.id, e3.id]


def test_calendar_range_rules(client, owner):
    ok = client.get(f"{API}/calendar", params={"from": "2027-01-01", "to": "2027-04-02"}, headers=owner.headers)
    assert ok.status_code == 200  # 92 days inclusive
    too_long = client.get(f"{API}/calendar", params={"from": "2027-01-01", "to": "2027-04-03"}, headers=owner.headers)
    assert too_long.status_code == 422 and too_long.json()["error"]["code"] == "events.calendar_range_too_large"
    reversed_range = client.get(f"{API}/calendar", params={"from": "2027-02-01", "to": "2027-01-01"},
                                headers=owner.headers)
    assert reversed_range.status_code == 422 and reversed_range.json()["error"]["code"] == "events.invalid_date_range"
    default = client.get(f"{API}/calendar", headers=owner.headers).json()
    start = date.fromisoformat(default["date_from"])
    end = date.fromisoformat(default["date_to"])
    assert start.day == 1 and end.month == start.month and (end + timedelta(days=1)).day == 1
    only_from = client.get(f"{API}/calendar", params={"from": "2027-02-01"}, headers=owner.headers).json()
    assert only_from["date_to"] == "2027-02-28"
    only_to = client.get(f"{API}/calendar", params={"to": "2027-02-14"}, headers=owner.headers).json()
    assert only_to["date_from"] == "2027-02-01" and only_to["date_to"] == "2027-02-14"
    assert client.get(f"{API}/calendar", params={"from": "nope"}, headers=owner.headers).status_code == 422


def test_calendar_roles(client, owner, make_member):
    crew = make_member("crew")
    assert client.get(f"{API}/calendar", headers=crew.headers).status_code == 200
    assert client.get(f"{API}/calendar").status_code == 401


def test_photo_helper_creates_visible_area(db, owner):
    venue, _ = make_venue(db, owner.org_id, shots=())
    photo = orm_photo(db, venue, owner.org_id, shot_type="stage")
    db.commit()
    assert photo.venue_id == venue.id
