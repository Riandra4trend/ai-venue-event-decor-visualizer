"""B8 quote endpoints (DV-FR-61, §5.5): creation with organization defaults, numbering, packages, draft-only edits,
status transitions with the event funnel and audit, derived expiry, role matrix and cross-organization 404."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from conftest import API
from test_quotes_support import create_bom, line_of, make_item, make_variant, make_world, place

from app.core.timeutil import today_in
from app.db.models import AuditLog, BillOfMaterials, Event, Organization, Package, PackageItem, Quote


@pytest.fixture
def world(client, db, owner):
    """Approved option with 30 centerpieces (100 000) + 1 arch (2 500 000) → subtotal 5 500 000."""
    w = make_world(db, owner.org_id, guest_count=300)
    w.centerpiece = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    w.arch = make_item(db, owner.org_id, "Red Rose Arch", price=2_500_000)
    w.red = make_variant(db, w.arch, "Merah")
    place(db, w.scene, w.centerpiece, photo=w.photos["aisle"])
    place(db, w.scene, w.arch, photo=w.photos["aisle"], variant=w.red)
    db.commit()
    response = create_bom(client, owner, w.event.id)
    assert response.status_code == 201, response.text
    w.bom = response.json()
    return w


def _quote(client: Any, actor: Any, bom_id: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"{API}/quotes", json={"bom_id": bom_id, **body}, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def _status(client: Any, actor: Any, quote_id: str, status: str) -> Any:
    return client.post(f"{API}/quotes/{quote_id}/status", json={"status": status}, headers=actor.headers)


def test_create_quote_with_organization_defaults(client, db, owner, world):
    quote = _quote(client, owner, world.bom["id"])
    today = today_in("Asia/Jakarta")
    assert quote["number"] == f"Q-{today.year}-0001" and quote["status"] == "draft"
    assert quote["subtotal"] == 5_500_000 and quote["package_discount"] == 0 and quote["discount_total"] == 0
    assert quote["tax_rate_bp"] == 1100 and quote["tax_amount"] == 605_000 and quote["total"] == 6_105_000
    assert quote["deposit_pct"] == 30 and quote["deposit_amount"] == 1_831_500
    assert quote["valid_until"] == (today + timedelta(days=14)).isoformat()
    assert quote["currency"] == "IDR" and quote["proposal_status"] == "none" and quote["bom_status"] == "draft"
    assert [line["line_total"] for line in quote["lines"]] == [3_000_000, 2_500_000]
    assert quote["lines"][0]["unit_name"] == "pcs" and not any(line["in_package"] for line in quote["lines"])
    second = _quote(client, owner, world.bom["id"])
    assert second["number"] == f"Q-{today.year}-0002"
    listing = client.get(f"{API}/events/{world.event.id}/quotes", headers=owner.headers).json()
    assert listing["total"] == 2 and [q["number"] for q in listing["items"]] == [second["number"], quote["number"]]
    db.expire_all()
    audit = db.query(AuditLog).filter(AuditLog.entity_id == quote["id"], AuditLog.action == "quote.create").one()
    assert audit.data["number"] == quote["number"] and audit.user_id == owner.user_id


def test_explicit_terms_package_discounts_and_fees(client, db, owner, world):
    package = Package(org_id=owner.org_id, name="Paket Silver", price=2_000_000, active=True)
    db.add(package)
    db.flush()
    db.add(PackageItem(package_id=package.id, item_id=world.arch.id, variant_id=world.red.id, quantity=1))
    db.commit()
    quote = _quote(client, owner, world.bom["id"], package_id=package.id, tax_rate_bp=500, deposit_pct=50,
                   valid_days=7, notes="  Harga termasuk pemasangan  ",
                   discounts=[{"label": "Promo", "type": "pct", "value": 10}, {"label": "VIP", "type": "fixed", "value": 100_000}],
                   fees=[{"label": "Transport", "amount": 750_000}])
    assert quote["package"]["name"] == "Paket Silver" and quote["package"]["matched_total"] == 2_500_000
    assert quote["package_discount"] == 500_000
    arch_line = next(line for line in quote["lines"] if line["catalog_item_id"] == world.arch.id)
    assert arch_line["in_package"] is True
    assert [d["amount"] for d in quote["discounts"]] == [500_000, 100_000]  # 10 % of 5 000 000, then fixed
    assert quote["fees_total"] == 750_000
    assert quote["taxable_base"] == 5_500_000 - 500_000 - 600_000 + 750_000
    assert quote["tax_rate_bp"] == 500 and quote["tax_amount"] == 257_500 and quote["total"] == 5_407_500
    assert quote["deposit_amount"] == 2_703_750 and quote["notes"] == "Harga termasuk pemasangan"
    assert quote["valid_until"] == (today_in("Asia/Jakarta") + timedelta(days=7)).isoformat()


def test_non_pkp_organization_never_charges_ppn(client, db, owner, world):
    org = db.get(Organization, owner.org_id)
    org.is_pkp = False
    org.settings = {**org.settings, "deposit_pct_default": 40, "quote_valid_days": 30}
    db.commit()
    quote = _quote(client, owner, world.bom["id"], tax_rate_bp=1100)
    assert quote["tax_rate_bp"] == 0 and quote["tax_amount"] == 0 and quote["total"] == 5_500_000
    assert quote["deposit_pct"] == 40 and quote["deposit_amount"] == 2_200_000


def test_validation_errors(client, db, owner, world, other_org):
    bad_bodies = [
        {"discounts": [{"label": "x", "type": "pct", "value": 101}]},
        {"discounts": [{"label": "x", "type": "fixed", "value": 10.5}]},
        {"discounts": [{"label": "x", "type": "bogus", "value": 1}]},
        {"discounts": [{"label": "", "type": "pct", "value": 1}]},
        {"fees": [{"label": "Transport", "amount": -1}]},
        {"tax_rate_bp": 10001},
        {"deposit_pct": 120},
        {"valid_days": 0},
        {"unknown": True},
        {"discounts": [{"label": "x", "type": "pct", "value": 1}] * 21},
    ]
    for body in bad_bodies:
        response = client.post(f"{API}/quotes", json={"bom_id": world.bom["id"], **body}, headers=owner.headers)
        assert response.status_code == 422, (body, response.text)
        assert response.json()["error"]["code"] == "validation_error"
    response = client.post(f"{API}/quotes", json={"bom_id": "missing"}, headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "bom.not_found"
    foreign = Package(org_id=other_org.org_id, name="Theirs", price=1, active=True)
    inactive = Package(org_id=owner.org_id, name="Old", price=1, active=False)
    db.add_all([foreign, inactive])
    db.commit()
    response = client.post(f"{API}/quotes", json={"bom_id": world.bom["id"], "package_id": foreign.id}, headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "quote.package_not_found"
    response = client.post(f"{API}/quotes", json={"bom_id": world.bom["id"], "package_id": inactive.id}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "quote.package_inactive"


def test_patch_recomputes_draft_only(client, db, owner, world):
    quote = _quote(client, owner, world.bom["id"])
    url = f"{API}/quotes/{quote['id']}"
    response = client.patch(url, json={"discounts": [{"label": "Early bird", "type": "pct", "value": 20}],
                                       "fees": [{"label": "Lighting crew", "amount": 500_000}], "deposit_pct": 50},
                            headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["discount_total"] == 1_100_000 and body["fees_total"] == 500_000
    assert body["taxable_base"] == 4_900_000 and body["tax_amount"] == 539_000 and body["total"] == 5_439_000
    assert body["deposit_amount"] == 2_719_500
    body = client.patch(url, json={"discounts": [], "tax_rate_bp": None}, headers=owner.headers).json()
    assert body["discount_total"] == 0 and body["tax_rate_bp"] == 1100 and body["fees_total"] == 500_000

    # a BOM change recomputes the draft quote built on it
    line = line_of(world.bom, "Centerpiece")
    client.patch(f"{API}/boms/{world.bom['id']}/lines/{line['id']}", json={"quantity": 10, "override_reason": "small"},
                 headers=owner.headers)
    body = client.get(url, headers=owner.headers).json()
    assert body["subtotal"] == 3_500_000 and body["total"] == 4_440_000

    assert _status(client, owner, quote["id"], "sent").status_code == 200
    response = client.patch(url, json={"notes": "late change"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "quote.not_draft"


def test_patch_switches_bom_of_the_same_event(client, db, owner, world, other_org):
    quote = _quote(client, owner, world.bom["id"])
    second = create_bom(client, owner, world.event.id).json()
    body = client.patch(f"{API}/quotes/{quote['id']}", json={"bom_id": second["id"]}, headers=owner.headers).json()
    assert body["bom_id"] == second["id"]
    other = make_world(db, owner.org_id)
    db.commit()
    other_bom = create_bom(client, owner, other.event.id).json()
    response = client.patch(f"{API}/quotes/{quote['id']}", json={"bom_id": other_bom["id"]}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "quote.bom_other_event"


def test_status_flow_moves_the_event_funnel_and_is_audited(client, db, owner, world):
    quote = _quote(client, owner, world.bom["id"])
    response = _status(client, owner, quote["id"], "accepted")
    assert response.status_code == 409 and response.json()["error"]["code"] == "quote.invalid_transition"
    assert response.json()["error"]["details"]["allowed"] == ["sent"]

    sent = _status(client, owner, quote["id"], "sent").json()
    assert sent["status"] == "sent" and sent["bom_status"] == "final" and sent["event_status"] == "proposal_sent"
    assert _status(client, owner, quote["id"], "sent").status_code == 200  # idempotent
    accepted = _status(client, owner, quote["id"], "accepted").json()
    assert accepted["status"] == "accepted" and accepted["event_status"] == "booked"
    response = _status(client, owner, quote["id"], "rejected")
    assert response.status_code == 409

    db.expire_all()
    assert db.get(Event, world.event.id).status == "booked"
    assert db.get(BillOfMaterials, world.bom["id"]).status == "final"
    changes = db.query(AuditLog).filter(AuditLog.entity_id == quote["id"], AuditLog.action == "quote.status_change") \
        .order_by(AuditLog.created_at).all()
    assert [(a.data["from"], a.data["to"]) for a in changes] == [("draft", "sent"), ("sent", "accepted")]
    event_changes = db.query(AuditLog).filter(AuditLog.entity_id == world.event.id,
                                              AuditLog.action == "event.status_change").order_by(AuditLog.created_at).all()
    assert [(a.data["from"], a.data["to"]) for a in event_changes] == [("lead", "proposal_sent"),
                                                                       ("proposal_sent", "booked")]
    assert event_changes[1].data["path"] == ["approved", "booked"]


def test_event_funnel_never_moves_backwards_and_reopens_closed_events(client, db, owner, world):
    world.event.status = "completed"
    db.commit()
    quote = _quote(client, owner, world.bom["id"])
    _status(client, owner, quote["id"], "sent")
    assert _status(client, owner, quote["id"], "accepted").json()["event_status"] == "completed"

    other = make_world(db, owner.org_id, status="lost")
    db.commit()
    bom = create_bom(client, owner, other.event.id).json()
    q2 = _quote(client, owner, bom["id"])
    assert _status(client, owner, q2["id"], "sent").json()["event_status"] == "lost"
    assert _status(client, owner, q2["id"], "accepted").json()["event_status"] == "booked"


def test_rejection_and_derived_expiry(client, db, owner, world):
    rejected = _quote(client, owner, world.bom["id"])
    _status(client, owner, rejected["id"], "sent")
    body = _status(client, owner, rejected["id"], "rejected").json()
    assert body["status"] == "rejected" and body["event_status"] == "proposal_sent"

    quote = _quote(client, owner, world.bom["id"])
    _status(client, owner, quote["id"], "sent")
    row = db.get(Quote, quote["id"])
    row.valid_until = today_in("Asia/Jakarta") - timedelta(days=1)
    db.commit()
    body = client.get(f"{API}/quotes/{quote['id']}", headers=owner.headers).json()
    assert body["status"] == "expired" and body["stored_status"] == "sent" and body["is_expired"]
    listing = client.get(f"{API}/events/{world.event.id}/quotes", headers=owner.headers).json()
    assert {q["id"]: q["status"] for q in listing["items"]}[quote["id"]] == "expired"
    response = _status(client, owner, quote["id"], "accepted")
    assert response.status_code == 409 and response.json()["error"]["code"] == "quote.expired"
    response = _status(client, owner, quote["id"], "sent")
    assert response.status_code == 409 and response.json()["error"]["code"] == "quote.invalid_transition"
    assert _status(client, owner, quote["id"], "rejected").json()["status"] == "rejected"
    assert _status(client, owner, quote["id"], "draft").status_code == 422


@pytest.mark.parametrize(("role", "read", "write"), [
    ("designer", 200, 403), ("sales", 200, 201), ("crew", 403, 403),
])
def test_role_matrix(client, db, owner, make_member, world, role, read, write):
    quote = _quote(client, owner, world.bom["id"])
    member = make_member(role)
    assert client.get(f"{API}/quotes/{quote['id']}", headers=member.headers).status_code == read
    assert client.get(f"{API}/events/{world.event.id}/quotes", headers=member.headers).status_code == read
    response = client.post(f"{API}/quotes", json={"bom_id": world.bom["id"]}, headers=member.headers)
    assert response.status_code == write
    patch = client.patch(f"{API}/quotes/{quote['id']}", json={"notes": "x"}, headers=member.headers)
    assert patch.status_code == (200 if write == 201 else 403)
    status = _status(client, member, quote["id"], "sent")
    assert status.status_code == (200 if write == 201 else 403)


def test_cross_org_quotes_are_404(client, db, owner, other_org, world):
    quote = _quote(client, owner, world.bom["id"])
    for response in (
        client.get(f"{API}/quotes/{quote['id']}", headers=other_org.headers),
        client.patch(f"{API}/quotes/{quote['id']}", json={"notes": "x"}, headers=other_org.headers),
        _status(client, other_org, quote["id"], "sent"),
    ):
        assert response.status_code == 404 and response.json()["error"]["code"] == "quote.not_found"
    response = client.post(f"{API}/quotes", json={"bom_id": world.bom["id"]}, headers=other_org.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "bom.not_found"
    response = client.get(f"{API}/events/{world.event.id}/quotes", headers=other_org.headers)
    assert response.status_code == 404
    other_quote_number = _quote(client, other_org, create_bom(client, other_org, _foreign_event(db, other_org)).json()["id"])
    assert other_quote_number["number"].endswith("-0001")  # numbering is per organization


def _foreign_event(db: Any, actor: Any) -> str:
    w = make_world(db, actor.org_id)
    db.commit()
    return w.event.id


def test_deleted_event_hides_its_quotes(client, db, owner, world):
    from app.core.timeutil import utcnow

    quote = _quote(client, owner, world.bom["id"])
    world.event.deleted_at = utcnow()
    db.commit()
    assert client.get(f"{API}/quotes/{quote['id']}", headers=owner.headers).status_code == 404
