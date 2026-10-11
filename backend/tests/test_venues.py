"""B1 venues: shot lists, venue library CRUD, roles, deletion rules, photo rights, alignment points, frame, i18n."""

from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path
from string import Formatter
from typing import Any

import numpy as np
import pytest
from conftest import API, orm_event, register_actor
from sqlalchemy import select
from test_venues_support import analysis_stub, image_bytes, record_rights

from app.core.enums import EventType, ShotType


@pytest.fixture(autouse=True)
def _stub_analysis() -> Any:
    with analysis_stub() as calls:
        yield calls


# =============================================================================================
# shot lists (DV-FR-01/03)
# =============================================================================================
EXPECTED_SHOTS = {
    "wedding": ["entrance", "aisle", "pelaminan", "ceiling", "guest_tables", "photo_booth", "general"],
    "engagement": ["entrance", "aisle", "pelaminan", "ceiling", "guest_tables", "photo_booth", "general"],
    "sangjit": ["entrance", "backdrop", "guest_tables", "ceiling"],
    "corporate": ["registration", "stage", "seating", "ceiling", "backdrop", "booth_area"],
    "product_launch": ["registration", "stage", "seating", "ceiling", "backdrop", "booth_area"],
    "exhibition": ["booth_area", "entrance", "ceiling"],
    "retail": ["window_display", "entrance", "room"],
    "interior": ["room", "window_display"],
    "birthday": ["backdrop", "guest_tables", "entrance", "photo_booth"],
    "other": ["general"],
}


def test_expected_shot_lists_cover_every_event_type() -> None:
    assert set(EXPECTED_SHOTS) == set(EventType.values())


@pytest.mark.parametrize("event_type", sorted(EXPECTED_SHOTS))
def test_shot_list_content_for_every_event_type(client: Any, owner: Any, event_type: str) -> None:
    response = client.get(f"{API}/shot-lists/{event_type}", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["event_type"] == event_type
    assert [s["shot_type"] for s in body["shots"]] == EXPECTED_SHOTS[event_type]
    guidance = body["guidance"]
    assert "empty" in guidance["en"].lower() and "kosong" in guidance["id"].lower()
    assert "blurred" in guidance["en"] and "diburamkan" in guidance["id"]
    for shot in body["shots"]:
        assert ShotType.has(shot["shot_type"])
        assert shot["title"]["en"] and shot["title"]["id"]
        assert shot["min_photos"] >= 1
        tips_en, tips_id = shot["tips"]["en"], shot["tips"]["id"]
        assert tips_en and tips_id and tips_en != tips_id
        assert "stand" in tips_en.lower() and "berdiri" in tips_id.lower()  # where to stand
        assert "landscape" in tips_en and "lanskap" in tips_id
        assert "empty" in tips_en and "kosong" in tips_id
        assert "blurred" in tips_en and "diburamkan" in tips_id
        if shot["shot_type"] != "ceiling":
            assert "chest height" in tips_en and "1.5 m" in tips_en and "1,5 m" in tips_id
            assert "horizon level" in tips_en and "ceiling edge" in tips_en
    required = {s["shot_type"]: s["required"] for s in body["shots"]}
    if event_type in ("wedding", "engagement"):
        assert required["general"] is False
        assert all(v for k, v in required.items() if k != "general")
    else:
        assert all(required.values())


def test_shot_list_unknown_event_type_is_422(client: Any, owner: Any) -> None:
    response = client.get(f"{API}/shot-lists/funeral", headers=owner.headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_shot_list_requires_login(client: Any) -> None:
    assert client.get(f"{API}/shot-lists/wedding").status_code == 401


def test_interior_window_shot_and_sangjit_backdrop_are_event_specific(client: Any, owner: Any) -> None:
    interior = client.get(f"{API}/shot-lists/interior", headers=owner.headers).json()["shots"]
    window = next(s for s in interior if s["shot_type"] == "window_display")
    assert window["title"] == {"en": "Windows", "id": "Jendela"}
    sangjit = client.get(f"{API}/shot-lists/sangjit", headers=owner.headers).json()["shots"]
    backdrop = next(s for s in sangjit if s["shot_type"] == "backdrop")
    assert "sangjit" in backdrop["title"]["en"].lower() and "seserahan" in backdrop["title"]["id"]


# =============================================================================================
# venue CRUD
# =============================================================================================
def test_create_venue_returns_full_detail(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner, notes={"load_in": "Lift barang lt. B1", "power_points": "8 x 16A"})
    assert venue["name"] == "Ballroom Melati" and venue["city"] == "Jakarta"
    assert venue["venue_type"] == "ballroom" and venue["capacity"] == 500
    assert venue["dimensions"] == {"width_m": 30.0, "length_m": 40.0, "ceiling_height_m": 8.0, "floor_area_m2": 1200.0}
    assert venue["notes"] == {"load_in": "Lift barang lt. B1", "ceiling_hooks": "", "power_points": "8 x 16A",
                              "other": ""}
    assert venue["access_level"] == "owner" and venue["share"] is None
    assert venue["owner_org"]["id"] == owner.org_id and venue["owner_org_name"] == "Dekorasi Melati"
    assert venue["visibility"] == "private" and venue["is_official"] is False
    assert venue["frame_source"] == "none" and venue["frame_meta"] == {}
    assert venue["photo_count"] == 0 and venue["photo_counts"] == {} and venue["markers_count"] == 0
    assert venue["has_twin"] is False and venue["primary_marker_id"] is None
    assert venue["alignment_points_count"] == 0
    assert venue["photo_rights"]["recorded"] is False and venue["photo_rights"]["reuse_allowed"] is False
    assert venue["shares"] == [] and venue["created_by"] == owner.user_id


def test_create_minimal_venue_and_validation(client: Any, owner: Any) -> None:
    response = client.post(f"{API}/venues", json={"name": "  Rumah Ibu  "}, headers=owner.headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Rumah Ibu" and body["venue_type"] == "other"
    assert body["dimensions"] == {"width_m": None, "length_m": None, "ceiling_height_m": None, "floor_area_m2": None}
    for bad in (
        {},
        {"name": ""},
        {"name": "x" * 201},
        {"name": "A", "venue_type": "castle"},
        {"name": "A", "capacity": -1},
        {"name": "A", "dimensions": {"width_m": -3}},
        {"name": "A", "dimensions": {"depth": 3}},
        {"name": "A", "visibility": "public"},
        {"name": "A", "unknown_field": 1},
        {"name": "A", "notes": {"load_in": "x" * 4001}},
    ):
        r = client.post(f"{API}/venues", json=bad, headers=owner.headers)
        assert r.status_code == 422, (bad, r.text)
        assert r.json()["error"]["code"] == "validation_error"


def test_floor_area_is_kept_when_given_and_follows_width_length_when_derived(
    client: Any, owner: Any, create_venue: Any
) -> None:
    explicit = create_venue(owner, dimensions={"width_m": 10, "length_m": 20, "floor_area_m2": 150})
    assert explicit["dimensions"]["floor_area_m2"] == 150.0
    venue = create_venue(owner, dimensions={"width_m": 10.5, "length_m": 20})
    assert venue["dimensions"]["floor_area_m2"] == 210.0
    url = f"{API}/venues/{venue['id']}"
    body = client.patch(url, json={"dimensions": {"length_m": 30}}, headers=owner.headers).json()
    assert body["dimensions"] == {"width_m": 10.5, "length_m": 30.0, "ceiling_height_m": None, "floor_area_m2": 315.0}
    body = client.patch(url, json={"dimensions": {"floor_area_m2": 300}}, headers=owner.headers).json()
    assert body["dimensions"]["floor_area_m2"] == 300.0
    body = client.patch(url, json={"dimensions": {"width_m": 11}}, headers=owner.headers).json()
    assert body["dimensions"]["floor_area_m2"] == 300.0  # explicit value is kept
    body = client.patch(url, json={"dimensions": {"floor_area_m2": None}}, headers=owner.headers).json()
    assert body["dimensions"]["floor_area_m2"] == 330.0  # missing again → derived
    body = client.patch(url, json={"dimensions": {"width_m": None}}, headers=owner.headers).json()
    assert body["dimensions"]["width_m"] is None and body["dimensions"]["floor_area_m2"] is None
    body = client.patch(url, json={"dimensions": None}, headers=owner.headers).json()
    assert body["dimensions"] == {"width_m": None, "length_m": None, "ceiling_height_m": None, "floor_area_m2": None}


def test_patch_venue_fields_and_notes_merge(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner, notes={"load_in": "Pintu belakang", "other": "Tidak boleh paku"})
    url = f"{API}/venues/{venue['id']}"
    response = client.patch(
        url,
        json={"name": "Ballroom Melati 2", "city": "Bandung", "address": "", "venue_type": "hall", "capacity": None,
              "notes": {"ceiling_hooks": "12 titik, maks 50 kg", "other": None}},
        headers=owner.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Ballroom Melati 2" and body["city"] == "Bandung" and body["address"] is None
    assert body["venue_type"] == "hall" and body["capacity"] is None
    assert body["notes"] == {"load_in": "Pintu belakang", "ceiling_hooks": "12 titik, maks 50 kg",
                             "power_points": "", "other": ""}
    # explicit null on a required field = no change; empty patch = no change
    same = client.patch(url, json={"name": None, "venue_type": None}, headers=owner.headers).json()
    assert same["name"] == "Ballroom Melati 2" and same["venue_type"] == "hall"
    assert client.patch(url, json={}, headers=owner.headers).status_code == 200
    assert client.patch(url, json={"capacity": -5}, headers=owner.headers).status_code == 422
    assert client.patch(url, json={"visibility": "shared"}, headers=owner.headers).json()["visibility"] == "shared"
    assert client.patch(url, json={"visibility": "private"}, headers=owner.headers).json()["visibility"] == "private"
    assert client.patch(url, json={"visibility": "public"}, headers=owner.headers).status_code == 422


def test_official_venue_only_for_venue_owner_orgs(client: Any, owner: Any, create_venue: Any) -> None:
    response = client.post(f"{API}/venues", json={"name": "X", "is_official": True}, headers=owner.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.official_not_allowed"
    venue = create_venue(owner)
    response = client.patch(f"{API}/venues/{venue['id']}", json={"is_official": True}, headers=owner.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.official_not_allowed"
    hotel = register_actor(client, org_name="Hotel Mulia", org_kind="venue_owner")
    official = client.post(f"{API}/venues", json={"name": "Grand Ballroom", "is_official": True},
                           headers=hotel.headers)
    assert official.status_code == 201 and official.json()["is_official"] is True
    patched = client.patch(f"{API}/venues/{official.json()['id']}", json={"is_official": False},
                           headers=hotel.headers)
    assert patched.status_code == 200 and patched.json()["is_official"] is False


def test_get_and_list_cross_org_are_404(client: Any, owner: Any, other_org: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    for method, path, kwargs in (
        ("get", f"/venues/{venue['id']}", {}),
        ("patch", f"/venues/{venue['id']}", {"json": {"name": "Hacked"}}),
        ("delete", f"/venues/{venue['id']}", {}),
        ("get", f"/venues/{venue['id']}/photos", {}),
        ("get", f"/venues/{venue['id']}/markers", {}),
        ("get", f"/venues/{venue['id']}/alignment-points", {}),
        ("patch", f"/venues/{venue['id']}/rights", {"json": {"reuse_allowed": False}}),
        ("put", f"/venues/{venue['id']}/frame", {"json": {"frame_source": "manual"}}),
        ("get", f"/venues/{venue['id']}/twin", {}),
        ("get", "/venues/doesnotexist", {}),
    ):
        response = getattr(client, method)(f"{API}{path}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404, (method, path, response.text)
        assert response.json()["error"]["code"] == "venue.not_found"
    listed = client.get(f"{API}/venues", headers=other_org.headers).json()
    assert listed["total"] == 0 and listed["items"] == []


def test_roles_crew_and_sales_read_but_cannot_write(
    client: Any, owner: Any, make_member: Any, create_venue: Any
) -> None:
    venue = create_venue(owner)
    designer = make_member("designer")
    for role in ("crew", "sales"):
        member = make_member(role)
        assert client.get(f"{API}/venues", headers=member.headers).json()["total"] == 1
        detail = client.get(f"{API}/venues/{venue['id']}", headers=member.headers)
        assert detail.status_code == 200 and detail.json()["access_level"] == "owner"
        assert client.get(f"{API}/shot-lists/wedding", headers=member.headers).status_code == 200
        for method, path, kwargs in (
            ("post", "/venues", {"json": {"name": "New"}}),
            ("patch", f"/venues/{venue['id']}", {"json": {"name": "New"}}),
            ("delete", f"/venues/{venue['id']}", {}),
            ("patch", f"/venues/{venue['id']}/rights", {"json": {"owner_name": "X"}}),
            ("post", f"/venues/{venue['id']}/markers", {"json": {}}),
            ("post", f"/venues/{venue['id']}/alignment-points", {"json": {"label": "A", "position": [0, 0, 0]}}),
            ("put", f"/venues/{venue['id']}/frame", {"json": {"frame_source": "manual"}}),
        ):
            response = getattr(client, method)(f"{API}{path}", headers=member.headers, **kwargs)
            assert response.status_code == 403, (role, method, path, response.text)
            assert response.json()["error"]["code"] == "auth.forbidden"
    # designers may edit but cannot manage shares (venue.share is owner-only)
    assert client.patch(f"{API}/venues/{venue['id']}", json={"city": "Depok"},
                        headers=designer.headers).status_code == 200
    response = client.get(f"{API}/venues/{venue['id']}/shares", headers=designer.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "auth.forbidden"


def test_list_filters_sort_and_pagination(client: Any, owner: Any, create_venue: Any) -> None:
    a = create_venue(owner, name="Aula Garuda", city="Surabaya", venue_type="hall")
    b = create_venue(owner, name="ballroom Bougenville", city="Jakarta", venue_type="ballroom")
    c = create_venue(owner, name="Taman Cempaka", city="jakarta ", venue_type="garden", address="Jl. Kebun 5")
    url = f"{API}/venues"

    def names(params: dict[str, Any]) -> list[str]:
        response = client.get(url, params=params, headers=owner.headers)
        assert response.status_code == 200, response.text
        return [v["name"] for v in response.json()["items"]]

    assert names({"sort": "name"}) == ["Aula Garuda", "ballroom Bougenville", "Taman Cempaka"]
    assert names({"sort": "name", "order": "desc"}) == ["Taman Cempaka", "ballroom Bougenville", "Aula Garuda"]
    assert names({}) == ["Taman Cempaka", "ballroom Bougenville", "Aula Garuda"]  # updated_at desc
    client.patch(f"{url}/{a['id']}", json={"capacity": 100}, headers=owner.headers)
    assert names({})[0] == "Aula Garuda"
    assert names({"q": "BALL"}) == ["ballroom Bougenville"]
    assert names({"q": "kebun"}) == ["Taman Cempaka"]
    assert names({"q": "100%"}) == []
    assert sorted(names({"city": "JAKARTA"})) == ["Taman Cempaka", "ballroom Bougenville"]
    assert names({"venue_type": "garden"}) == ["Taman Cempaka"]
    assert names({"scope": "mine", "sort": "name", "limit": 2, "offset": 1}) == ["ballroom Bougenville",
                                                                                   "Taman Cempaka"]
    page = client.get(url, params={"limit": 1}, headers=owner.headers).json()
    assert page["total"] == 3 and page["limit"] == 1 and page["offset"] == 0 and len(page["items"]) == 1
    assert names({"scope": "shared"}) == []
    for bad in ({"scope": "everything"}, {"sort": "city"}, {"venue_type": "castle"}, {"limit": 0},
                {"limit": 500}, {"order": "up"}):
        assert client.get(url, params=bad, headers=owner.headers).status_code == 422, bad
    row = next(v for v in client.get(url, headers=owner.headers).json()["items"] if v["id"] == c["id"])
    assert row["access_level"] == "owner" and row["photo_count"] == 0 and row["cover_thumb_url"] is None
    assert b["id"] != c["id"]


def test_list_shows_photo_count_and_cover(client: Any, owner: Any, create_venue: Any, upload_photo: Any) -> None:
    venue = create_venue(owner)
    first = upload_photo(owner, venue["id"], shot_type="aisle")
    upload_photo(owner, venue["id"], shot_type="aisle")
    upload_photo(owner, venue["id"], shot_type="ceiling")
    row = client.get(f"{API}/venues", headers=owner.headers).json()["items"][0]
    assert row["photo_count"] == 3
    assert row["cover_thumb_url"] and row["cover_thumb_url"].split("?")[0] == first["thumb_url"].split("?")[0]
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["photo_counts"] == {"aisle": 2, "ceiling": 1}
    client.delete(f"{API}/photos/{first['id']}", headers=owner.headers)
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["photo_counts"] == {"aisle": 1, "ceiling": 1} and detail["photo_count"] == 2


# =============================================================================================
# delete
# =============================================================================================
def test_delete_venue_soft_deletes_and_hides_it(client: Any, owner: Any, create_venue: Any, db: Any) -> None:
    from app.db.models import AuditLog, Venue

    venue = create_venue(owner)
    response = client.delete(f"{API}/venues/{venue['id']}", headers=owner.headers)
    assert response.status_code == 200 and response.json() == {"ok": True}
    assert client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).status_code == 404
    assert client.get(f"{API}/venues", headers=owner.headers).json()["total"] == 0
    assert client.delete(f"{API}/venues/{venue['id']}", headers=owner.headers).status_code == 404
    db.expire_all()
    row = db.get(Venue, venue["id"])
    assert row is not None and row.deleted_at is not None
    assert db.scalar(select(AuditLog).where(AuditLog.action == "venue.delete", AuditLog.entity_id == venue["id"]))


def test_delete_venue_in_use_by_upcoming_events_is_409(
    client: Any, owner: Any, other_org: Any, create_venue: Any, db: Any
) -> None:
    from app.db.models import Venue

    venue = create_venue(owner)
    row = db.get(Venue, venue["id"])
    today = date.today()
    past = orm_event(db, owner.org_id, venue=row, event_date=today - timedelta(days=3))
    deleted = orm_event(db, owner.org_id, venue=row, event_date=today + timedelta(days=30))
    deleted.deleted_at = past.created_at
    db.commit()
    upcoming = orm_event(db, other_org.org_id, venue=row, event_date=today + timedelta(days=60))  # a grantee's event
    db.commit()
    response = client.delete(f"{API}/venues/{venue['id']}", headers=owner.headers)
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "venue.in_use" and error["details"] == {"upcoming_events": 1}
    assert "1" in error["message"]
    upcoming.event_date = today - timedelta(days=1)
    db.commit()
    assert client.delete(f"{API}/venues/{venue['id']}", headers=owner.headers).status_code == 200


def test_delete_needs_owner_level_and_venue_write(
    client: Any, owner: Any, other_org: Any, make_member: Any, create_venue: Any
) -> None:
    from test_venues_support import grant

    venue = create_venue(owner)
    grant(client, owner, venue["id"], other_org, "edit")
    response = client.delete(f"{API}/venues/{venue['id']}", headers=other_org.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    designer = make_member("designer")
    assert client.delete(f"{API}/venues/{venue['id']}", headers=designer.headers).status_code == 200


# =============================================================================================
# photo rights (DV-FR-74)
# =============================================================================================
def test_rights_are_recorded_merged_and_audited(client: Any, owner: Any, create_venue: Any, db: Any) -> None:
    from app.db.models import AuditLog, Venue

    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/rights"
    response = client.patch(url, json={"owner_name": "PT Hotel Melati", "owner_type": "venue", "license": "own",
                                       "reuse_allowed": True, "permission_note": "Kontrak 2026"},
                            headers=owner.headers)
    assert response.status_code == 200, response.text
    rights = response.json()
    assert rights["recorded"] is True and rights["owner_name"] == "PT Hotel Melati"
    assert rights["owner_type"] == "venue" and rights["license"] == "own" and rights["reuse_allowed"] is True
    assert rights["permission_note"] == "Kontrak 2026" and rights["recorded_by_user_id"] == owner.user_id
    assert rights["recorded_at"] and rights["has_document"] is False and rights["permission_doc_url"] is None
    partial = client.patch(url, json={"permission_note": "Diperbarui"}, headers=owner.headers).json()
    assert partial["owner_name"] == "PT Hotel Melati" and partial["permission_note"] == "Diperbarui"
    assert partial["reuse_allowed"] is True
    db.expire_all()
    stored = db.get(Venue, venue["id"]).photo_rights
    assert set(stored) >= {"owner_name", "owner_type", "license", "reuse_allowed", "permission_note",
                           "recorded_by_user_id", "recorded_at"}
    audits = db.scalars(select(AuditLog).where(AuditLog.action == "venue.rights.update")).all()
    assert len(audits) == 2 and audits[0].entity_id == venue["id"] and audits[0].user_id == owner.user_id
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["photo_rights"]["permission_note"] == "Diperbarui"


def test_rights_validation(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/rights"
    response = client.patch(url, json={"reuse_allowed": True}, headers=owner.headers)  # license unknown
    assert response.status_code == 422 and response.json()["error"]["code"] == "venue.rights_reuse_requires_license"
    for bad in ({"license": "stolen"}, {"owner_type": "client"}, {"recorded_at": "2020-01-01"},
                {"owner_name": "x" * 201}, {"reuse_allowed": "maybe"}):
        assert client.patch(url, json=bad, headers=owner.headers).status_code == 422, bad


def test_rights_need_owner_level_and_grantees_see_a_summary(
    client: Any, owner: Any, other_org: Any, create_venue: Any
) -> None:
    from test_venues_support import grant

    venue = create_venue(owner)
    record_rights(client, owner, venue["id"], permission_note="rahasia")
    grant(client, owner, venue["id"], other_org, "edit")
    response = client.patch(f"{API}/venues/{venue['id']}/rights", json={"owner_name": "Me"},
                            headers=other_org.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    rights = client.get(f"{API}/venues/{venue['id']}", headers=other_org.headers).json()["photo_rights"]
    assert rights["recorded"] is True and rights["reuse_allowed"] is True and rights["license"] == "permission"
    assert rights["permission_note"] is None and rights["recorded_by_user_id"] is None


def test_permission_document_pdf_and_image(client: Any, owner: Any, create_venue: Any, db: Any) -> None:
    from skimage import data as skdata

    from app.ai.privacy.detectors import detect_faces_haar
    from app.db.models import AuditLog
    from app.storage import get_storage

    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/rights/document"
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    response = client.post(url, files={"file": ("izin.pdf", pdf, "application/pdf")}, headers=owner.headers)
    assert response.status_code == 200, response.text
    rights = response.json()
    assert rights["has_document"] is True and rights["permission_doc_type"] == "application/pdf"
    doc = client.get(rights["permission_doc_url"])
    assert doc.status_code == 200 and doc.content == pdf
    first_key = rights["permission_doc_url"].split("?")[0].removeprefix("/files/")
    # an image document is people-masked before it is stored and replaces the PDF
    response = client.post(url, files={"file": ("scan.png", image_bytes(skdata.astronaut(), "PNG"), "image/png")},
                           headers=owner.headers)
    assert response.status_code == 200, response.text
    rights = response.json()
    assert rights["permission_doc_type"] == "image/png"
    stored = client.get(rights["permission_doc_url"]).content
    from test_venues_support import decode

    assert detect_faces_haar(decode(stored)) == []
    assert not get_storage().exists(first_key)
    assert db.scalar(select(AuditLog).where(AuditLog.action == "venue.rights.document"))
    removed = client.delete(url, headers=owner.headers)
    assert removed.status_code == 200 and removed.json()["has_document"] is False
    assert client.delete(url, headers=owner.headers).status_code == 404


def test_permission_document_validation(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/rights/document"
    for name, payload in (("notes.txt", b"hello"), ("doc.gif", b"GIF89a\x01\x00\x01\x00"), ("empty.pdf", b"")):
        response = client.post(url, files={"file": (name, payload, "application/octet-stream")},
                               headers=owner.headers)
        assert response.status_code == 415, (name, response.text)
        assert response.json()["error"]["code"] == "venue.document_unsupported"
    big = b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024)
    response = client.post(url, files={"file": ("big.pdf", big, "application/pdf")}, headers=owner.headers)
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    assert client.post(url, headers=owner.headers).status_code == 422  # file missing


# =============================================================================================
# alignment points & frame (DV-FR-100/102)
# =============================================================================================
def test_alignment_points_crud_and_floor_warning(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/alignment-points"
    on_floor = client.post(url, json={"label": "Sudut panggung kiri", "position": [-4, 0.02, 6]},
                           headers=owner.headers)
    assert on_floor.status_code == 201, on_floor.text
    assert on_floor.json()["warnings"] == [] and on_floor.json()["position"] == [-4.0, 0.02, 6.0]
    off = client.post(url, json={"label": "Meja", "position": [1, 0.75, 2], "description": "Atas meja"},
                      headers={**owner.headers, "Accept-Language": "en"})
    assert off.status_code == 201
    warning = off.json()["warnings"][0]
    assert warning["code"] == "venue.alignment_point_off_floor" and warning["params"] == {"y": 0.75}
    assert "0.75" in warning["message"] and "floor" in warning["message"]
    point_id = off.json()["id"]
    patched = client.patch(f"{url}/{point_id}", json={"position": [1, 0, 2], "description": None},
                           headers=owner.headers)
    assert patched.status_code == 200 and patched.json()["warnings"] == [] and patched.json()["description"] is None
    listed = client.get(url, headers=owner.headers).json()
    assert listed["total"] == 2 and [p["label"] for p in listed["items"]] == ["Sudut panggung kiri", "Meja"]
    assert client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()["alignment_points_count"] == 2
    for bad in ({"label": "", "position": [0, 0, 0]}, {"label": "A", "position": [0, 0]},
                {"label": "A", "position": [0, "x", 0]}, {"label": "A"}):
        assert client.post(url, json=bad, headers=owner.headers).status_code == 422, bad
    assert client.delete(f"{url}/{point_id}", headers=owner.headers).status_code == 200
    response = client.delete(f"{url}/{point_id}", headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.alignment_point_not_found"
    other = create_venue(owner)
    first_id = listed["items"][0]["id"]
    assert client.patch(f"{API}/venues/{other['id']}/alignment-points/{first_id}", json={"label": "B"},
                        headers=owner.headers).status_code == 404


def test_frame_requires_primary_marker_or_twin(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/frame"
    response = client.put(url, json={"frame_source": "marker"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.no_primary_marker"
    response = client.put(url, json={"frame_source": "twin"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.no_twin"
    manual = client.put(url, json={"frame_source": "manual", "frame_meta": {"origin": "pintu utama"}},
                        headers=owner.headers)
    assert manual.status_code == 200, manual.text
    assert manual.json() == {"venue_id": venue["id"], "frame_source": "manual", "frame_meta": {"origin": "pintu utama"},
                             "primary_marker_id": None, "twin_id": None}
    marker = client.post(f"{API}/venues/{venue['id']}/markers", json={}, headers=owner.headers).json()
    framed = client.put(url, json={"frame_source": "marker"}, headers=owner.headers).json()
    assert framed["frame_source"] == "marker" and framed["primary_marker_id"] == marker["id"]
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["frame_source"] == "marker" and detail["frame_meta"] == {}
    for bad in ({"frame_source": "gps"}, {"frame_meta": {}}, {"frame_source": "none", "frame_meta": "x"},
                {"frame_source": "none", "frame_meta": {"blob": "x" * 20000}}):
        assert client.put(url, json=bad, headers=owner.headers).status_code == 422, bad
    # deleting the last marker resets a marker frame
    client.delete(f"{API}/venues/{venue['id']}/markers/{marker['id']}", headers=owner.headers)
    assert client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()["frame_source"] == "none"


# =============================================================================================
# i18n: every code raised by B1 is registered in en + id with identical placeholders
# =============================================================================================
_ERROR_CLASSES = {"AppError", "BadRequest", "Unauthorized", "Forbidden", "NotFound", "Conflict", "Gone",
                  "ValidationFailed", "PayloadTooLarge", "UnsupportedMedia", "RateLimited", "ProviderUnavailable"}


def _b1_sources() -> list[Path]:
    root = Path(__file__).resolve().parents[1] / "app"
    return [root / "api" / "routers" / "venues.py", *sorted((root / "services" / "venues").glob("*.py"))]


def test_every_b1_error_code_is_bilingual() -> None:
    from app.core.i18n import load_message_modules, messages_snapshot

    load_message_modules()
    import app.services.privacy  # noqa: F401  (registers privacy.*)

    codes: set[str] = set()
    for path in _b1_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
                if name in _ERROR_CLASSES and node.args and isinstance(node.args[0], ast.Constant):
                    codes.add(str(node.args[0].value))
    codes.add("venue.alignment_point_off_floor")  # warning message
    assert {"venue.in_use", "venue.reuse_not_permitted", "venue.no_primary_marker", "venue.no_twin"} <= codes
    catalogue = messages_snapshot()
    for code in sorted(codes):
        assert code in catalogue, code
        entry = catalogue[code]
        assert entry.get("en") and entry.get("id"), code
        fields = {loc: sorted({f for _, f, _, _ in Formatter().parse(text) if f}) for loc, text in entry.items()}
        assert fields["en"] == fields["id"], code


def test_error_messages_are_localized(client: Any, owner: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}/frame"
    en = client.put(url, json={"frame_source": "twin"}, headers={**owner.headers, "Accept-Language": "en"})
    idn = client.put(url, json={"frame_source": "twin"}, headers={**owner.headers, "Accept-Language": "id"})
    assert en.json()["error"]["message"] != idn.json()["error"]["message"]
    assert "twin" in en.json()["error"]["message"].lower()


def test_venue_out_never_exposes_storage_keys(client: Any, owner: Any, create_venue: Any, upload_photo: Any) -> None:
    venue = create_venue(owner)
    upload_photo(owner, venue["id"], np.full((300, 400, 3), 180, np.uint8))
    client.post(f"{API}/venues/{venue['id']}/rights/document",
                files={"file": ("a.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")}, headers=owner.headers)
    client.post(f"{API}/venues/{venue['id']}/markers", json={}, headers=owner.headers)
    text = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).text
    text += client.get(f"{API}/venues/{venue['id']}/photos", headers=owner.headers).text
    text += client.get(f"{API}/venues/{venue['id']}/markers", headers=owner.headers).text
    assert "_key" not in text
    assert '"orgs/' not in text  # keys only appear inside signed /files/ URLs
