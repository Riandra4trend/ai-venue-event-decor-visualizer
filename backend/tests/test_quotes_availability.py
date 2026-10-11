"""B8 inventory availability (DV-FR-64): reservations of other approved/booked events on the same date, latest
final (else latest) BOM, variant stock pools, conflicts, exclusions, roles and cross-organization isolation."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from conftest import API, orm_event
from test_quotes_support import approve, create_bom, line_of, make_item, make_variant, make_world, place

from app.db.models import Event

DAY = date(2027, 6, 12)


def _event_with(db: Any, client: Any, actor: Any, venue: Any, item: Any, quantity: int, *, status: str = "booked",
                day: date = DAY, variant: Any = None, final: bool = False) -> tuple[Event, dict[str, Any]]:
    from conftest import orm_scene

    event = orm_event(db, actor.org_id, venue, event_date=day, status=status, guest_count=100)
    scene = orm_scene(db, event)
    approve(db, event, scene)
    place(db, scene, item, quantity=quantity, variant=variant)
    db.commit()
    response = create_bom(client, actor, event.id)
    assert response.status_code == 201, response.text
    bom = response.json()
    if final:
        assert client.post(f"{API}/boms/{bom['id']}/finalize", headers=actor.headers).status_code == 200
    return event, bom


@pytest.fixture
def stand(db, owner):
    item = make_item(db, owner.org_id, "Standing Bunga", category="flower_stand", stock=20, price=400_000)
    db.commit()
    return item


def test_item_availability_counts_only_reserving_events_of_that_date(client, db, owner, stand):
    w = make_world(db, owner.org_id)
    venue = w.venue
    booked, _ = _event_with(db, client, owner, venue, stand, 10, status="booked", final=True)
    approved, _ = _event_with(db, client, owner, venue, stand, 5, status="approved")
    _event_with(db, client, owner, venue, stand, 7, status="lead")  # not reserving
    _event_with(db, client, owner, venue, stand, 9, status="booked", day=date(2027, 6, 13))  # other day
    deleted, _ = _event_with(db, client, owner, venue, stand, 4, status="booked")
    from app.core.timeutil import utcnow

    db.get(Event, deleted.id).deleted_at = utcnow()
    db.commit()

    response = client.get(f"{API}/catalog/items/{stand.id}/availability", params={"date": DAY.isoformat()},
                          headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stock_qty"] == 20 and body["reserved"] == 15 and body["available"] == 5
    assert body["conflict"] is False and body["unlimited"] is False and body["date"] == DAY.isoformat()
    assert {r["event_id"] for r in body["reservations"]} == {booked.id, approved.id}
    assert {r["event_status"] for r in body["reservations"]} == {"booked", "approved"}

    excluded = client.get(f"{API}/catalog/items/{stand.id}/availability",
                          params={"date": DAY.isoformat(), "event_id": booked.id}, headers=owner.headers).json()
    assert excluded["reserved"] == 5 and excluded["available"] == 15


def test_latest_final_bom_wins_over_a_newer_draft(client, db, owner, stand):
    w = make_world(db, owner.org_id)
    event, final_bom = _event_with(db, client, owner, w.venue, stand, 6, final=True)
    # a newer draft BOM of the same event with more stands does not reserve anything yet
    draft = create_bom(client, owner, event.id).json()
    line = line_of(draft, "Standing Bunga")
    client.patch(f"{API}/boms/{draft['id']}/lines/{line['id']}", json={"quantity": 18, "override_reason": "draft"},
                 headers=owner.headers)
    body = client.get(f"{API}/catalog/items/{stand.id}/availability", params={"date": DAY.isoformat()},
                      headers=owner.headers).json()
    assert body["reserved"] == 6 and body["reservations"][0]["bom_id"] == final_bom["id"]


def test_event_availability_flags_conflicts(client, db, owner, stand):
    w = make_world(db, owner.org_id, event_date=DAY)
    _event_with(db, client, owner, w.venue, stand, 15, status="booked", final=True)
    place(db, w.scene, stand, photo=w.photos["aisle"], quantity=4)
    place(db, w.scene, stand, photo=w.photos["pelaminan"], quantity=4)  # same stock pool, other area
    runner = make_item(db, owner.org_id, "Runner", rule="per_meter_aisle", unit="m", price=1_000)  # unlimited
    place(db, w.scene, runner, photo=w.photos["aisle"])
    db.commit()
    bom = create_bom(client, owner, w.event.id).json()
    client.post(f"{API}/boms/{bom['id']}/lines", json={"description": "Manual", "quantity": 1, "unit_price": 1},
                headers=owner.headers)
    response = client.get(f"{API}/events/{w.event.id}/availability", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["has_bom"] and body["bom_id"] == bom["id"] and body["date"] == DAY.isoformat()
    by_name = {line["name"]: line for line in body["lines"]}
    assert set(by_name) == {"Standing Bunga", "Runner"}  # manual lines are not inventory
    stands = by_name["Standing Bunga"]
    assert stands["required"] == 8 and stands["reserved"] == 15 and stands["available"] == 5
    assert stands["shortfall"] == 3 and stands["conflict"] is True and len(stands["bom_line_ids"]) == 2
    runner_line = by_name["Runner"]
    assert runner_line["unlimited"] and runner_line["available"] is None and not runner_line["conflict"]
    assert body["conflict_count"] == 1


def test_variant_with_own_stock_is_a_separate_pool(client, db, owner):
    item = make_item(db, owner.org_id, "Kursi Tiffany", category="chair", stock=100, price=25_000)
    gold = make_variant(db, item, "Emas", stock=10)
    silver = make_variant(db, item, "Perak")  # shares the item's stock
    w = make_world(db, owner.org_id, event_date=DAY)
    _event_with(db, client, owner, w.venue, item, 8, variant=gold)
    _event_with(db, client, owner, w.venue, item, 30, variant=silver)
    _event_with(db, client, owner, w.venue, item, 20)
    place(db, w.scene, item, variant=gold, quantity=5)
    db.commit()
    create_bom(client, owner, w.event.id)

    body = client.get(f"{API}/catalog/items/{item.id}/availability", params={"date": DAY.isoformat()},
                      headers=owner.headers).json()
    assert body["reserved"] == 50 and body["available"] == 50  # silver + plain share the item stock
    assert [(v["name"], v["stock_qty"], v["reserved"], v["available"], v["conflict"]) for v in body["variants"]] == [
        ("Emas", 10, 8, 2, False)]
    event = client.get(f"{API}/events/{w.event.id}/availability", headers=owner.headers).json()
    line = event["lines"][0]
    assert line["variant_id"] == gold.id and line["name"] == "Kursi Tiffany — Emas"
    assert line["required"] == 5 and line["reserved"] == 8 and line["available"] == 2 and line["shortfall"] == 3


def test_overbooked_item_is_a_conflict(client, db, owner, stand):
    w = make_world(db, owner.org_id)
    _event_with(db, client, owner, w.venue, stand, 12)
    _event_with(db, client, owner, w.venue, stand, 12, status="approved")
    body = client.get(f"{API}/catalog/items/{stand.id}/availability", params={"date": DAY.isoformat()},
                      headers=owner.headers).json()
    assert body["reserved"] == 24 and body["available"] == -4 and body["conflict"] is True


def test_event_without_bom(client, db, owner):
    w = make_world(db, owner.org_id)
    db.commit()
    body = client.get(f"{API}/events/{w.event.id}/availability", headers=owner.headers).json()
    assert body == {"event_id": w.event.id, "date": w.event.event_date.isoformat(), "has_bom": False, "bom_id": None,
                    "bom_status": None, "conflict_count": 0, "lines": []}


def test_validation_roles_and_cross_org(client, db, owner, other_org, make_member, stand):
    w = make_world(db, owner.org_id)
    db.commit()
    url = f"{API}/catalog/items/{stand.id}/availability"
    assert client.get(url, headers=owner.headers).status_code == 422
    assert client.get(url, params={"date": "12-06-2027"}, headers=owner.headers).status_code == 422
    crew = make_member("crew")
    assert client.get(url, params={"date": DAY.isoformat()}, headers=crew.headers).status_code == 200
    assert client.get(f"{API}/events/{w.event.id}/availability", headers=crew.headers).status_code == 200
    response = client.get(url, params={"date": DAY.isoformat()}, headers=other_org.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "catalog.item_not_found"
    response = client.get(f"{API}/events/{w.event.id}/availability", headers=other_org.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "event.not_found"
    foreign = make_world(db, other_org.org_id)
    db.commit()
    response = client.get(url, params={"date": DAY.isoformat(), "event_id": foreign.event.id}, headers=owner.headers)
    assert response.status_code == 404


def test_other_organizations_bookings_never_count(client, db, owner, other_org, stand):
    theirs = make_item(db, other_org.org_id, "Standing Bunga", stock=5)
    w = make_world(db, other_org.org_id)
    _event_with(db, client, other_org, w.venue, theirs, 5)
    body = client.get(f"{API}/catalog/items/{stand.id}/availability", params={"date": DAY.isoformat()},
                      headers=owner.headers).json()
    assert body["reserved"] == 0 and body["available"] == 20 and body["reservations"] == []
