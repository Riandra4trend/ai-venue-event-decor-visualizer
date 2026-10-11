"""B6 clients: CRUD, UU PDP consent, E.164 phones, erase (anonymize) and export, roles, cross-org isolation."""

from __future__ import annotations

import pytest
from conftest import API, orm_event, orm_scene
from sqlalchemy import select
from test_events_support import api_client, api_event, make_venue, make_voter

from app.core.errors import ValidationFailed
from app.db.models import AuditLog, Client, Comment, Event, Vote, Voter
from app.services.events.clients import normalize_email, normalize_phone


# ---------------------------------------------------------------------------------------------
# phone / email normalization (unit)
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0812-3456-7890", "+6281234567890"),
        ("0812 3456 789", "+628123456789"),
        ("+62 812 3456 7890", "+6281234567890"),
        ("62812-3456-7890", "+6281234567890"),
        ("+62 0812 3456 7890", "+6281234567890"),
        ("0062 812 3456 7890", "+6281234567890"),
        ("81234567890", "+6281234567890"),
        ("(021) 555-1234", "+62215551234"),
        ("+1 (415) 555-0100", "+14155550100"),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", ["12345", "0812-abc-7890", "+62", "+0812345678", "08", "+12", "1234567890123456789"])
def test_normalize_phone_rejects_invalid(raw):
    with pytest.raises(ValidationFailed) as exc:
        normalize_phone(raw)
    assert exc.value.code == "events.invalid_phone"


def test_normalize_email():
    assert normalize_email("Ayu.Budi@Example.COM") == "ayu.budi@example.com"
    assert normalize_email("  ") is None and normalize_email(None) is None
    for bad in ("not-an-email", "a@b", "ayu@@example.com"):
        with pytest.raises(ValidationFailed) as exc:
            normalize_email(bad)
        assert exc.value.code == "events.invalid_email"


# ---------------------------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------------------------
def test_create_client_normalizes_and_records_consent(client, owner):
    body = api_client(client, owner, email="Ayu@Example.COM", phone="0812-3456-7890", notes="  VIP  ")
    assert body["phone"] == "+6281234567890"
    assert body["email"] == "ayu@example.com"
    assert body["notes"] == "VIP"
    assert body["consent_pdp_at"] is not None and body["erased"] is False and body["erased_at"] is None
    assert body["locale"] == "id" and body["event_count"] == 0


@pytest.mark.parametrize("consent", [None, False])
def test_create_client_requires_consent(client, owner, consent):
    payload = {"name": "Ayu"}
    if consent is not None:
        payload["consent_pdp"] = consent
    response = client.post(f"{API}/clients", json=payload, headers=owner.headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "events.consent_required"


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [("phone", "12-34", "events.invalid_phone"), ("email", "nope", "events.invalid_email"),
     ("name", "", "validation_error"), ("name", "x" * 201, "validation_error"),
     ("locale", "fr", "validation_error"), ("unknown", 1, "validation_error")],
)
def test_create_client_validation(client, owner, field, value, code):
    payload = {"name": "Ayu", "consent_pdp": True, field: value}
    response = client.post(f"{API}/clients", json=payload, headers=owner.headers)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == code


def test_error_messages_are_localized(client, owner):
    response = client.post(f"{API}/clients", json={"name": "Ayu"}, headers={**owner.headers, "Accept-Language": "en"})
    assert "consent" in response.json()["error"]["message"].lower()
    response = client.post(f"{API}/clients?lang=id", json={"name": "Ayu"}, headers=owner.headers)
    assert "persetujuan" in response.json()["error"]["message"].lower()


def test_list_search_and_paginate_clients(client, owner):
    api_client(client, owner, name="Ayu Lestari", partner_name="Budi", phone="0812-1111-2222", email="ayu@x.id")
    api_client(client, owner, name="Citra", partner_name="Dimas Pratama", phone=None, email="citra@x.id")
    api_client(client, owner, name="Eka", partner_name=None, phone="+62 813 9999 0000", email=None)
    response = client.get(f"{API}/clients", headers=owner.headers)
    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 3 and [c["name"] for c in page["items"]] == ["Ayu Lestari", "Citra", "Eka"]

    def names(q):
        return [c["name"] for c in client.get(f"{API}/clients", params={"q": q}, headers=owner.headers).json()["items"]]

    assert names("lestari") == ["Ayu Lestari"]
    assert names("pratama") == ["Citra"]  # partner name
    assert names("CITRA@X") == ["Citra"]  # email
    assert names("0813 9999") == ["Eka"]  # phone typed in national format
    assert names("100%") == []  # LIKE wildcards are escaped
    page = client.get(f"{API}/clients", params={"limit": 2, "offset": 2}, headers=owner.headers).json()
    assert page["total"] == 3 and len(page["items"]) == 1 and page["limit"] == 2 and page["offset"] == 2


def test_get_client_with_events(client, owner, db):
    created = api_client(client, owner)
    venue, _ = make_venue(db, owner.org_id)
    db.commit()
    event = api_event(client, owner, client_id=created["id"], venue_id=venue.id)
    response = client.get(f"{API}/clients/{created['id']}", headers=owner.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["event_count"] == 1 and [e["id"] for e in body["events"]] == [event["id"]]


def test_update_client(client, owner):
    created = api_client(client, owner)
    response = client.patch(
        f"{API}/clients/{created['id']}",
        json={"name": "Ayu L.", "phone": "+62 811 2222 3333", "email": None, "partner_name": "  "},
        headers=owner.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Ayu L." and body["phone"] == "+6281122223333"
    assert body["email"] is None and body["partner_name"] is None
    # explicit null on the required name is ignored; invalid phone is rejected
    unchanged = client.patch(f"{API}/clients/{created['id']}", json={"name": None}, headers=owner.headers)
    assert unchanged.json()["name"] == "Ayu L."
    response = client.patch(f"{API}/clients/{created['id']}", json={"phone": "abc"}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "events.invalid_phone"


def test_delete_client(client, owner, db):
    lone = api_client(client, owner, name="Lone")
    busy = api_client(client, owner, name="Busy")
    venue, _ = make_venue(db, owner.org_id)
    db.commit()
    api_event(client, owner, client_id=busy["id"], venue_id=venue.id)

    response = client.delete(f"{API}/clients/{busy['id']}", headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.client_has_events"
    assert client.delete(f"{API}/clients/{lone['id']}", headers=owner.headers).json() == {"ok": True}
    assert client.get(f"{API}/clients/{lone['id']}", headers=owner.headers).status_code == 404
    assert client.delete(f"{API}/clients/{lone['id']}", headers=owner.headers).status_code == 404
    assert [c["name"] for c in client.get(f"{API}/clients", headers=owner.headers).json()["items"]] == ["Busy"]
    assert db.scalar(select(AuditLog).where(AuditLog.action == "client.delete", AuditLog.entity_id == lone["id"]))


# ---------------------------------------------------------------------------------------------
# UU PDP: erase & export
# ---------------------------------------------------------------------------------------------
def _client_with_history(db, org_id):
    event = orm_event(db, org_id, client_name="Ayu Lestari")
    client_row = db.get(Client, event.client_id)
    client_row.partner_name, client_row.phone, client_row.email, client_row.notes = "Budi", "+628111", "a@x.id", "VIP"
    second = Event(org_id=org_id, client_id=client_row.id, venue_id=event.venue_id, name="Resepsi",
                   event_type="wedding", event_date=event.event_date, guest_count=100)
    db.add(second)
    db.flush()
    scene = orm_scene(db, event)
    link, mom = make_voter(db, event, "Ibu Sari")
    _, dad = make_voter(db, event, "Pak Joko", link=link)
    _, other = make_voter(db, second, "Tante Rina")
    db.add(Vote(event_id=event.id, voter_id=mom.id, scene_id=scene.id, preferred=True, rating=5))
    db.add(Comment(event_id=event.id, scene_id=scene.id, body="Bunganya lebih banyak di sini", author_type="voter",
                   voter_id=dad.id, x=0.4, y=0.5, is_change_request=True))
    db.commit()
    return client_row, event, second, (mom, dad, other)


def test_erase_client_anonymizes_and_keeps_records(client, owner, db):
    client_row, event, second, voters = _client_with_history(db, owner.org_id)
    response = client.post(f"{API}/clients/{client_row.id}/erase", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["events"] == 2 and body["voters_anonymized"] == 3
    out = body["client"]
    assert out["name"] == "Anonymized client" and out["erased"] is True and out["erased_at"]
    assert out["partner_name"] is None and out["phone"] is None and out["email"] is None and out["notes"] is None

    db.expire_all()
    names = {v.id: v.name for v in db.scalars(select(Voter)).all()}
    assert names[voters[0].id] == "Voter 1" and names[voters[1].id] == "Voter 2" and names[voters[2].id] == "Voter 1"
    assert db.get(Event, event.id).deleted_at is None and db.get(Event, second.id) is not None
    assert len(db.scalars(select(Vote)).all()) == 1 and len(db.scalars(select(Comment)).all()) == 1
    log = db.scalar(select(AuditLog).where(AuditLog.action == "client.erase"))
    assert log.entity_id == client_row.id and log.user_id == owner.user_id and log.data["voters_anonymized"] == 3

    # erased clients cannot be edited nor host new events; erasing again is idempotent
    response = client.patch(f"{API}/clients/{client_row.id}", json={"name": "Back"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.client_erased"
    response = client.post(f"{API}/events", headers=owner.headers, json={
        "client_id": client_row.id, "venue_id": event.venue_id, "name": "X", "event_date": "2027-01-01",
        "guest_count": 10})
    assert response.status_code == 409 and response.json()["error"]["code"] == "events.client_erased"
    again = client.post(f"{API}/clients/{client_row.id}/erase", headers=owner.headers)
    assert again.status_code == 200 and again.json()["client"]["erased_at"] == out["erased_at"]


def test_export_client(client, owner, db):
    client_row, event, second, voters = _client_with_history(db, owner.org_id)
    response = client.get(f"{API}/clients/{client_row.id}/export", headers=owner.headers)
    assert response.status_code == 200, response.text
    assert "attachment" in response.headers["content-disposition"]
    data = response.json()
    assert data["client"]["name"] == "Ayu Lestari" and data["client"]["phone"] == "+628111"
    assert {e["id"] for e in data["events"]} == {event.id, second.id}
    assert data["votes"] == [{
        "event_id": event.id, "scene_id": data["votes"][0]["scene_id"], "scene_label": "A", "voter_name": "Ibu Sari",
        "voter_role": "parent", "preferred": True, "rating": 5, "created_at": data["votes"][0]["created_at"]}]
    assert data["comments"][0]["body"] == "Bunganya lebih banyak di sini"
    assert data["comments"][0]["author_name"] == "Pak Joko" and data["comments"][0]["is_change_request"] is True
    assert db.scalar(select(AuditLog).where(AuditLog.action == "client.export", AuditLog.entity_id == client_row.id))


# ---------------------------------------------------------------------------------------------
# roles & isolation
# ---------------------------------------------------------------------------------------------
def test_role_matrix(client, owner, make_member):
    created = api_client(client, owner)
    designer, sales, crew = make_member("designer"), make_member("sales"), make_member("crew")
    payload = {"name": "New", "consent_pdp": True}
    # designer: read only, cannot erase
    assert client.get(f"{API}/clients", headers=designer.headers).status_code == 200
    assert client.post(f"{API}/clients", json=payload, headers=designer.headers).status_code == 403
    assert client.post(f"{API}/clients/{created['id']}/erase", headers=designer.headers).status_code == 403
    assert client.get(f"{API}/clients/{created['id']}/export", headers=designer.headers).status_code == 200
    # sales: create and edit, cannot erase
    assert client.post(f"{API}/clients", json=payload, headers=sales.headers).status_code == 201
    assert client.patch(f"{API}/clients/{created['id']}", json={"notes": "x"}, headers=sales.headers).status_code == 200
    response = client.post(f"{API}/clients/{created['id']}/erase", headers=sales.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "auth.forbidden"
    # crew: no client access at all
    for method, path in (("get", "/clients"), ("get", f"/clients/{created['id']}"),
                         ("get", f"/clients/{created['id']}/export")):
        assert getattr(client, method)(f"{API}{path}", headers=crew.headers).status_code == 403
    assert client.delete(f"{API}/clients/{created['id']}", headers=crew.headers).status_code == 403


def test_cross_org_clients_are_404(client, owner, other_org):
    created = api_client(client, owner)
    for method, path, kwargs in (
        ("get", f"/clients/{created['id']}", {}),
        ("patch", f"/clients/{created['id']}", {"json": {"name": "x"}}),
        ("delete", f"/clients/{created['id']}", {}),
        ("post", f"/clients/{created['id']}/erase", {}),
        ("get", f"/clients/{created['id']}/export", {}),
    ):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404, (method, path)
        assert response.json()["error"]["code"] == "events.client_not_found"
    assert client.get(f"{API}/clients", headers=other_org.headers).json()["total"] == 0


def test_unauthenticated_is_401(client):
    assert client.get(f"{API}/clients").status_code == 401
