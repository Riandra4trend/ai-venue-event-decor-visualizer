"""B7 vendor share-link management: lifecycle, expiry, PIN, revoke, QR, audit, roles, cross-org."""

from __future__ import annotations

import io
from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest
from conftest import API, orm_event, orm_scene
from PIL import Image
from sqlalchemy import select
from test_share_support import build_world, create_link, share_url

from app.core.config import get_settings
from app.core.deps import issue_share_session
from app.core.security import hash_token, verify_password
from app.core.timeutil import ensure_utc, utcnow
from app.db.models import AuditLog, ShareLink, Voter


def _link_row(db, link_id: str) -> ShareLink:
    db.expire_all()
    return db.get(ShareLink, link_id)


def _audits(db, action: str, link_id: str) -> list[AuditLog]:
    db.expire_all()
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action, AuditLog.entity_id == link_id)).all())


# ---------------------------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------------------------
def test_create_link_defaults_token_url_and_audit(client, db, owner):
    event = orm_event(db, owner.org_id, locale="en")
    db.commit()
    before = utcnow()
    link = create_link(client, owner, event.id, label="  Keluarga   Ayu ")
    token = link["token"]
    assert len(token) >= 43 and all(c.isalnum() or c in "-_" for c in token)
    assert link["url"] == f"{get_settings().FRONTEND_BASE_URL}/s/{token}"
    assert link["status"] == "active" and link["label"] == "Keluarga Ayu"
    assert link["permissions"] == {"vote": True, "comment": True, "favorite": True, "view_proposal": True,
                                   "view_ar": True}
    assert link["scene_ids"] is None and link["pin_set"] is False and link["default_locale"] == "en"
    assert link["access_count"] == 0 and link["last_accessed_at"] is None and link["voter_count"] == 0
    expires = ensure_utc(datetime.fromisoformat(link["expires_at"]))
    assert timedelta(days=29, hours=23) < expires - before < timedelta(days=30, minutes=1)
    assert link["created_by"] == owner.user_id

    rows = _audits(db, "share_link.create", link["id"])
    assert len(rows) == 1
    row = rows[0]
    assert row.org_id == owner.org_id and row.user_id == owner.user_id and row.entity_type == "share_link"
    assert row.data["event_id"] == event.id and row.data["pin_set"] is False
    assert token not in str(row.data)  # never audit secrets
    # the link works publicly
    assert client.get(share_url(token)).status_code == 200


def test_create_link_with_options_pin_and_expiry(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(
        client, owner, world.event.id, pin="0042", expires_in_days=7, default_locale="en-US",
        permissions={"vote": False, "view_ar": False}, scene_ids=[world.scene("A").id, world.scene("B").id,
                                                                 world.scene("A").id],
    )
    assert link["pin_set"] is True and link["default_locale"] == "en"
    assert link["permissions"] == {"vote": False, "comment": True, "favorite": True, "view_proposal": True,
                                   "view_ar": False}
    assert link["scene_ids"] == [world.scene("A").id, world.scene("B").id]  # de-duplicated, draft allowed
    row = _link_row(db, link["id"])
    assert row.pin_hash and row.pin_hash.startswith("$argon2") and verify_password("0042", row.pin_hash)
    assert "0042" not in str(_audits(db, "share_link.create", link["id"])[0].data)
    remaining = ensure_utc(row.expires_at) - utcnow()
    assert timedelta(days=6, hours=23) < remaining <= timedelta(days=7)

    at = (utcnow() + timedelta(days=100)).replace(microsecond=0)
    link2 = create_link(client, owner, world.event.id, expires_at=at.isoformat())
    assert ensure_utc(_link_row(db, link2["id"]).expires_at) == at


@pytest.mark.parametrize(
    "body",
    [
        {"expires_in_days": 0},
        {"expires_in_days": 366},
        {"expires_in_days": 5, "expires_at": "2030-01-01T00:00:00Z"},
        {"pin": "123"},
        {"pin": "123456789"},
        {"pin": "12a4"},
        {"pin": 1234},
        {"permissions": {"vote": True, "dance": True}},
        {"scene_ids": []},
        {"label": "x" * 201},
        {"default_locale": "fr"},
        {"unknown": 1},
    ],
)
def test_create_link_validation(client, db, owner, body):
    event = orm_event(db, owner.org_id)
    db.commit()
    response = client.post(f"{API}/events/{event.id}/share-links", json=body, headers=owner.headers)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_blank_and_null_optional_fields(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    blank = create_link(client, owner, event.id, label="   ‮ ")
    assert blank["label"] is None
    named = create_link(client, owner, event.id, label="Orang tua", scene_ids=None, pin=None)
    url = f"{API}/share-links/{named['id']}"
    cleared = client.patch(url, json={"label": None}, headers=owner.headers)
    assert cleared.status_code == 200 and cleared.json()["label"] is None
    assert client.patch(url, json={"label": "  "}, headers=owner.headers).json()["label"] is None
    for body in ({"expires_in_days": None}, {"expires_at": None}):
        response = client.patch(url, json=body, headers=owner.headers)
        assert response.status_code == 422 and response.json()["error"]["code"] == "share.invalid_expiry"
    assert client.patch(url, json={"permissions": None, "default_locale": None}, headers=owner.headers
                        ).status_code == 200


def test_create_link_expiry_and_scene_checks(client, db, owner):
    event = orm_event(db, owner.org_id)
    other_event = orm_event(db, owner.org_id, name="Other event")
    foreign_scene = orm_scene(db, other_event)
    deleted_scene = orm_scene(db, event, label="B", deleted_at=utcnow())
    db.commit()
    url = f"{API}/events/{event.id}/share-links"
    past = client.post(url, json={"expires_at": (utcnow() - timedelta(hours=1)).isoformat()}, headers=owner.headers)
    assert past.status_code == 422 and past.json()["error"]["code"] == "share.invalid_expiry"
    far = client.post(url, json={"expires_at": (utcnow() + timedelta(days=400)).isoformat()}, headers=owner.headers)
    assert far.status_code == 422 and far.json()["error"]["code"] == "share.invalid_expiry"
    assert "365" in far.json()["error"]["message"]
    for scene_id in (foreign_scene.id, deleted_scene.id, "nope"):
        bad = client.post(url, json={"scene_ids": [scene_id]}, headers=owner.headers)
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "share.invalid_scene"
        assert bad.json()["error"]["details"] == {"scene_ids": [scene_id]}


def test_roles_and_cross_org(client, db, owner, make_member, other_org):
    event = orm_event(db, owner.org_id)
    db.commit()
    url = f"{API}/events/{event.id}/share-links"
    for role in ("designer", "sales"):
        member = make_member(role)
        assert client.post(url, json={}, headers=member.headers).status_code == 201
        assert client.get(url, headers=member.headers).status_code == 200
    crew = make_member("crew")
    denied = client.post(url, json={}, headers=crew.headers)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "auth.forbidden"
    assert client.get(url, headers=crew.headers).status_code == 403

    link = create_link(client, owner, event.id)
    # another organization never sees the event or the link
    for response in (
        client.post(url, json={}, headers=other_org.headers),
        client.get(url, headers=other_org.headers),
    ):
        assert response.status_code == 404 and response.json()["error"]["code"] == "event.not_found"
    for method, path in (("get", ""), ("patch", ""), ("delete", ""), ("get", "/qr.png")):
        kwargs = {"json": {"label": "x"}} if method == "patch" else {}
        response = getattr(client, method)(f"{API}/share-links/{link['id']}{path}", headers=other_org.headers,
                                           **kwargs)
        assert response.status_code == 404, (method, path)
        assert response.json()["error"]["code"] == "share.link_not_found"
    assert client.get(f"{API}/share-links/does-not-exist", headers=owner.headers).status_code == 404
    unauthenticated = client.get(url)
    assert unauthenticated.status_code == 401


# ---------------------------------------------------------------------------------------------
# list / get
# ---------------------------------------------------------------------------------------------
def test_list_status_filter_and_voter_count(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    active = create_link(client, owner, event.id, label="active")
    expired = create_link(client, owner, event.id, label="expired")
    revoked = create_link(client, owner, event.id, label="revoked")
    row = _link_row(db, expired["id"])
    row.expires_at = utcnow() - timedelta(minutes=5)
    db.add(Voter(share_link_id=active["id"], event_id=event.id, name="Ayu", role="couple",
                 token_hash=hash_token("t" * 43)))
    db.commit()
    assert client.delete(f"{API}/share-links/{revoked['id']}", headers=owner.headers).status_code == 200

    listing = client.get(f"{API}/events/{event.id}/share-links", headers=owner.headers).json()
    assert listing["total"] == 3 and listing["limit"] == 50 and listing["offset"] == 0
    by_label = {item["label"]: item for item in listing["items"]}
    assert by_label["active"]["status"] == "active" and by_label["active"]["voter_count"] == 1
    assert by_label["expired"]["status"] == "expired"
    assert by_label["revoked"]["status"] == "revoked" and by_label["revoked"]["revoked_at"]
    assert [i["label"] for i in listing["items"]] == ["revoked", "expired", "active"]  # newest first
    for status in ("active", "expired", "revoked"):
        filtered = client.get(f"{API}/events/{event.id}/share-links", params={"status": status},
                              headers=owner.headers).json()
        assert [i["label"] for i in filtered["items"]] == [status]
    paged = client.get(f"{API}/events/{event.id}/share-links", params={"limit": 1, "offset": 1},
                       headers=owner.headers).json()
    assert paged["total"] == 3 and len(paged["items"]) == 1
    one = client.get(f"{API}/share-links/{active['id']}", headers=owner.headers).json()
    assert one["id"] == active["id"] and one["voter_count"] == 1


def test_link_of_deleted_event_is_gone(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    link = create_link(client, owner, event.id)
    event.deleted_at = utcnow()
    db.commit()
    assert client.get(f"{API}/share-links/{link['id']}", headers=owner.headers).status_code == 404
    assert client.get(share_url(link["token"])).status_code == 404


# ---------------------------------------------------------------------------------------------
# update / revoke
# ---------------------------------------------------------------------------------------------
def test_patch_fields_permissions_scenes_and_audit(client, db, owner):
    world = build_world(db, owner.org_id)
    link = create_link(client, owner, world.event.id, scene_ids=[world.scene("A").id])
    url = f"{API}/share-links/{link['id']}"
    updated = client.patch(url, json={"label": "Orang tua", "permissions": {"comment": False},
                                      "default_locale": "en"}, headers=owner.headers)
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["label"] == "Orang tua" and body["default_locale"] == "en"
    assert body["permissions"]["comment"] is False and body["permissions"]["vote"] is True
    assert body["scene_ids"] == [world.scene("A").id]  # untouched
    all_scenes = client.patch(url, json={"scene_ids": None}, headers=owner.headers).json()
    assert all_scenes["scene_ids"] is None
    bad = client.patch(url, json={"scene_ids": ["nope"]}, headers=owner.headers)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "share.invalid_scene"
    # no-op patch → no audit row
    client.patch(url, json={"label": "Orang tua"}, headers=owner.headers)
    updates = _audits(db, "share_link.update", link["id"])
    assert len(updates) == 2
    assert set(updates[0].data["fields"]) | set(updates[1].data["fields"]) == {
        "label", "permissions", "default_locale", "scene_ids"}


def test_patch_expiry_reactivates_expired_link(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    link = create_link(client, owner, event.id, expires_in_days=1)
    row = _link_row(db, link["id"])
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert client.get(share_url(link["token"])).status_code == 410
    url = f"{API}/share-links/{link['id']}"
    extended = client.patch(url, json={"expires_in_days": 14}, headers=owner.headers).json()
    assert extended["status"] == "active"
    assert client.get(share_url(link["token"])).status_code == 200
    at = (utcnow() + timedelta(days=3)).replace(microsecond=0)
    moved = client.patch(url, json={"expires_at": at.isoformat()}, headers=owner.headers).json()
    assert ensure_utc(datetime.fromisoformat(moved["expires_at"])) == at
    cleared = client.patch(url, json={"expires_at": None}, headers=owner.headers)
    assert cleared.status_code == 422 and cleared.json()["error"]["code"] == "share.invalid_expiry"


def test_patch_pin_set_change_clear_invalidates_sessions(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    link = create_link(client, owner, event.id)
    url = f"{API}/share-links/{link['id']}"
    token = link["token"]
    assert client.patch(url, json={"pin": "1357"}, headers=owner.headers).json()["pin_set"] is True
    locked = client.get(share_url(token))
    assert locked.status_code == 401 and locked.json()["error"]["code"] == "share.pin_required"
    session = client.post(share_url(token, "/unlock"), json={"pin": "1357"}).json()["share_session"]
    assert client.get(share_url(token), headers={"X-Share-Session": session}).status_code == 200
    # a lockout is reset by a new PIN
    row = _link_row(db, link["id"])
    row.failed_pin_attempts, row.pin_locked_until = 3, utcnow() + timedelta(minutes=10)
    db.commit()
    assert client.patch(url, json={"pin": "2468"}, headers=owner.headers).json()["pin_locked_until"] is None
    row = _link_row(db, link["id"])
    assert row.failed_pin_attempts == 0 and row.pin_locked_until is None
    stale = client.get(share_url(token), headers={"X-Share-Session": session})
    assert stale.status_code == 401 and stale.json()["error"]["code"] == "share.session_invalid"
    cleared = client.patch(url, json={"pin": None}, headers=owner.headers).json()
    assert cleared["pin_set"] is False
    assert client.get(share_url(token)).status_code == 200
    update_rows = _audits(db, "share_link.update", link["id"])
    assert [r.data.get("pin") for r in update_rows] == ["set", "set", "cleared"]
    assert all("1357" not in str(r.data) and "2468" not in str(r.data) for r in update_rows)


def test_revoke_via_patch_and_delete_is_permanent_and_audited_once(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    first = create_link(client, owner, event.id)
    second = create_link(client, owner, event.id)
    revoked = client.patch(f"{API}/share-links/{first['id']}", json={"revoked": True, "label": "old"},
                           headers=owner.headers)
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    assert revoked.json()["label"] == "old"
    gone = client.get(share_url(first["token"]))
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "share.not_found"
    # revoked links cannot be changed or reactivated; repeating the revoke is a no-op
    for body in ({"label": "new"}, {"revoked": False}, {"pin": "1234"}):
        conflict = client.patch(f"{API}/share-links/{first['id']}", json=body, headers=owner.headers)
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "share.link_revoked"
    assert client.patch(f"{API}/share-links/{first['id']}", json={"revoked": True},
                        headers=owner.headers).status_code == 200
    assert len(_audits(db, "share_link.revoke", first["id"])) == 1

    deleted = client.delete(f"{API}/share-links/{second['id']}", headers=owner.headers)
    assert deleted.status_code == 200 and deleted.json()["status"] == "revoked"
    assert client.delete(f"{API}/share-links/{second['id']}", headers=owner.headers).status_code == 200
    rows = _audits(db, "share_link.revoke", second["id"])
    assert len(rows) == 1 and rows[0].user_id == owner.user_id
    assert client.get(share_url(second["token"])).status_code == 404
    # sessions and voter tokens of a revoked link are useless
    row = _link_row(db, second["id"])
    assert client.get(share_url(second["token"]), headers={"X-Share-Session": issue_share_session(row)}
                      ).status_code == 404


def test_crew_cannot_patch_or_revoke(client, db, owner, make_member):
    event = orm_event(db, owner.org_id)
    db.commit()
    link = create_link(client, owner, event.id)
    crew = make_member("crew")
    assert client.patch(f"{API}/share-links/{link['id']}", json={"label": "x"},
                        headers=crew.headers).status_code == 403
    assert client.delete(f"{API}/share-links/{link['id']}", headers=crew.headers).status_code == 403
    assert client.get(f"{API}/share-links/{link['id']}/qr.png", headers=crew.headers).status_code == 403


# ---------------------------------------------------------------------------------------------
# QR code
# ---------------------------------------------------------------------------------------------
def _decode_qr(png: bytes) -> str:
    image = np.array(Image.open(io.BytesIO(png)).convert("L"))
    data, _points, _ = cv2.QRCodeDetector().detectAndDecode(image)
    return data


def test_qr_png_encodes_the_share_url(client, db, owner):
    event = orm_event(db, owner.org_id)
    db.commit()
    link = create_link(client, owner, event.id)
    response = client.get(f"{API}/share-links/{link['id']}/qr.png", headers=owner.headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert _decode_qr(response.content) == link["url"]
    width, height = Image.open(io.BytesIO(response.content)).size
    assert width == height and 400 <= width <= 512

    small = client.get(f"{API}/share-links/{link['id']}/qr.png", params={"size": 200, "download": True},
                       headers=owner.headers)
    assert small.status_code == 200 and Image.open(io.BytesIO(small.content)).size[0] <= 200
    assert small.headers["content-disposition"].startswith("attachment;")
    assert _decode_qr(small.content) == link["url"]
    too_small = client.get(f"{API}/share-links/{link['id']}/qr.png", params={"size": 10}, headers=owner.headers)
    assert too_small.status_code == 422

    client.delete(f"{API}/share-links/{link['id']}", headers=owner.headers)
    revoked = client.get(f"{API}/share-links/{link['id']}/qr.png", headers=owner.headers)
    assert revoked.status_code == 409 and revoked.json()["error"]["code"] == "share.link_revoked"


def test_openapi_documents_b7_endpoints(app):
    spec = app.openapi()
    paths = spec["paths"]
    expected = {
        ("post", "/api/v1/events/{event_id}/share-links"): "create_share_link",
        ("get", "/api/v1/events/{event_id}/share-links"): "list_share_links",
        ("patch", "/api/v1/share-links/{link_id}"): "update_share_link",
        ("delete", "/api/v1/share-links/{link_id}"): "revoke_share_link",
        ("get", "/api/v1/share-links/{link_id}/qr.png"): "get_share_link_qr",
        ("get", "/api/v1/public/share/{token}"): "get_public_share",
        ("post", "/api/v1/public/share/{token}/unlock"): "unlock_public_share",
        ("post", "/api/v1/public/share/{token}/voters"): "register_share_voter",
        ("put", "/api/v1/public/share/{token}/votes"): "put_share_vote",
        ("get", "/api/v1/public/share/{token}/votes/summary"): "get_share_votes_summary",
        ("post", "/api/v1/public/share/{token}/comments"): "create_share_comment",
        ("get", "/api/v1/public/share/{token}/favorites"): "list_share_favorites",
        ("get", "/api/v1/public/share/{token}/proposal"): "get_share_proposal",
        ("get", "/api/v1/events/{event_id}/comments"): "list_event_comments",
        ("post", "/api/v1/comments/{comment_id}/convert"): "convert_comment_to_change_request",
        ("get", "/api/v1/inbox"): "get_inbox",
    }
    for (method, path), operation_id in expected.items():
        operation = paths[path][method]
        assert operation["operationId"] == operation_id
        assert operation["tags"] == ["share"]
    share_schema = paths["/api/v1/public/share/{token}"]["get"]["responses"]["200"]["content"]["application/json"]
    assert share_schema["schema"]["$ref"].endswith("/ShareOut")
    assert "image/png" in paths["/api/v1/share-links/{link_id}/qr.png"]["get"]["responses"]["200"]["content"]
