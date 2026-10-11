"""Authentication: register, login (+ rate limit), refresh rotation & reuse detection, logout, me, password change."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import API, DEFAULT_PASSWORD, Actor, login_actor, register_actor
from sqlalchemy import select

from app.core.permissions import permissions_for
from app.core.security import create_access_token
from app.core.timeutil import utcnow
from app.db.models import AuditLog, Membership, Organization, RefreshToken, User


def _register_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "email": "Ayu@Example.com",
        "password": DEFAULT_PASSWORD,
        "full_name": "Ayu Lestari",
        "org_name": "Dekorasi Melati",
        "org_kind": "decorator",
        "locale": "id",
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------------------------
# register
# ---------------------------------------------------------------------------------------------
def test_register_creates_user_org_owner_membership_and_tokens(client, db):
    response = client.post(f"{API}/auth/register", json=_register_payload())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"] and body["refresh_token"]
    assert body["expires_in"] > 0
    assert body["user"]["email"] == "ayu@example.com"  # stored lower-case
    assert body["user"]["must_change_password"] is False
    assert "password_hash" not in body["user"]
    assert len(body["memberships"]) == 1
    membership = body["memberships"][0]
    assert membership["role"] == "owner"
    assert membership["org"]["name"] == "Dekorasi Melati"
    assert membership["org"]["slug"] == "dekorasi-melati"
    assert membership["org"]["kind"] == "decorator"

    org = db.get(Organization, membership["org_id"])
    assert org.default_locale == "id" and org.timezone == "Asia/Jakarta"
    assert org.tax_rate_bp == 1100 and org.is_pkp is True and org.currency == "IDR"
    assert org.settings["seats_per_table_default"] == 10
    audit = db.scalars(select(AuditLog).where(AuditLog.entity_id == org.id)).all()
    assert [a.action for a in audit] == ["org.create"]

    me = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["user"]["id"] == body["user"]["id"]


def test_register_duplicate_email_is_conflict_case_insensitive(client):
    assert client.post(f"{API}/auth/register", json=_register_payload()).status_code == 201
    again = client.post(f"{API}/auth/register", json=_register_payload(email="AYU@example.COM", org_name="Other"))
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "auth.email_taken"


def test_register_generates_unique_slugs(client):
    first = register_actor(client, org_name="Rose & Co")
    second = register_actor(client, org_name="Rose & Co")
    third = register_actor(client, org_name="Rosé & Co")  # accent folds to the same slug
    slugs = set()
    for actor in (first, second, third):
        me = client.get(f"{API}/auth/me", headers=actor.headers).json()
        slugs.add(me["current_org"]["slug"])
    assert slugs == {"rose-co", "rose-co-2", "rose-co-3"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"password": "short"},
        {"email": "not-an-email"},
        {"full_name": "   "},
        {"org_name": ""},
        {"org_kind": "spaceship"},
        {"locale": "fr"},
        {"unexpected": "field"},
    ],
)
def test_register_validation_errors(client, overrides):
    response = client.post(f"{API}/auth/register", json=_register_payload(**overrides))
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert isinstance(error["details"], list) and error["details"]
    assert {"loc", "msg", "type"} <= set(error["details"][0])


def test_register_accepts_locale_tags(client, db):
    response = client.post(f"{API}/auth/register", json=_register_payload(locale="en-US"))
    assert response.status_code == 201, response.text
    assert response.json()["user"]["locale"] == "en"


# ---------------------------------------------------------------------------------------------
# login
# ---------------------------------------------------------------------------------------------
def test_login_success_updates_last_login(client, owner, db):
    response = client.post(f"{API}/auth/login", json={"email": owner.email.upper(), "password": owner.password})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["id"] == owner.user_id
    assert body["memberships"][0]["org_id"] == owner.org_id
    user = db.get(User, owner.user_id)
    assert user.last_login_at is not None and user.last_login_at.tzinfo is not None


def test_login_wrong_password_and_unknown_email_are_401_with_same_code(client, owner):
    wrong = client.post(f"{API}/auth/login", json={"email": owner.email, "password": "WrongPassword1"})
    unknown = client.post(f"{API}/auth/login", json={"email": "nobody@example.com", "password": "WrongPassword1"})
    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth.invalid_credentials"
        assert response.headers.get("www-authenticate") == "Bearer"


def test_login_inactive_user_is_rejected(client, owner, db):
    user = db.get(User, owner.user_id)
    user.is_active = False
    db.commit()
    response = client.post(f"{API}/auth/login", json={"email": owner.email, "password": owner.password})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.inactive"
    # existing access tokens stop working too
    me = client.get(f"{API}/auth/me", headers=owner.headers)
    assert me.status_code == 401 and me.json()["error"]["code"] == "auth.inactive"


def test_login_is_rate_limited_per_ip(client, owner, monkeypatch):
    from app.core.config import reset_settings

    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MIN", "10")
    reset_settings()
    codes = [
        client.post(f"{API}/auth/login", json={"email": owner.email, "password": "WrongPassword1"}).status_code
        for _ in range(10)
    ]
    assert codes == [401] * 10
    blocked = client.post(f"{API}/auth/login", json={"email": owner.email, "password": owner.password})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    retry_after = int(blocked.headers["retry-after"])
    assert 1 <= retry_after <= 60


def test_login_validation_error_for_missing_fields(client):
    response = client.post(f"{API}/auth/login", json={"email": "a@b.c"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------------------------
# tokens & sessions
# ---------------------------------------------------------------------------------------------
def test_refresh_rotates_tokens(client, owner, db):
    response = client.post(f"{API}/auth/refresh", json={"refresh_token": owner.refresh_token})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refresh_token"] != owner.refresh_token
    assert body["access_token"] != owner.access_token
    # new tokens work
    me = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    # the previous access token of the same session keeps working until it expires
    assert client.get(f"{API}/auth/me", headers=owner.headers).status_code == 200
    rows = db.scalars(select(RefreshToken).where(RefreshToken.user_id == owner.user_id)).all()
    old = next(r for r in rows if r.revoked_at is not None)
    new = next(r for r in rows if r.revoked_at is None)
    assert old.replaced_by_id == new.id and old.family_id == new.family_id
    # chained rotation works
    again = client.post(f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert again.status_code == 200


def test_refresh_reuse_revokes_all_sessions(client, owner):
    second_device = login_actor(client, owner.email, owner.password, org_id=owner.org_id, role="owner")
    rotated = client.post(f"{API}/auth/refresh", json={"refresh_token": owner.refresh_token}).json()

    reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": owner.refresh_token})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "auth.refresh_reused"

    # every refresh token and every access token of the user is now dead
    for token in (rotated["refresh_token"], second_device.refresh_token):
        response = client.post(f"{API}/auth/refresh", json={"refresh_token": token})
        assert response.status_code == 401
    for access in (rotated["access_token"], owner.access_token, second_device.access_token):
        me = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {access}"})
        assert me.status_code == 401
        assert me.json()["error"]["code"] == "auth.session_revoked"
    # signing in again works
    assert client.post(f"{API}/auth/login", json={"email": owner.email, "password": owner.password}).status_code == 200


def test_refresh_unknown_and_expired_tokens(client, owner, db):
    unknown = client.post(f"{API}/auth/refresh", json={"refresh_token": "definitely-not-a-token"})
    assert unknown.status_code == 401 and unknown.json()["error"]["code"] == "auth.invalid_refresh"

    row = db.scalar(select(RefreshToken).where(RefreshToken.user_id == owner.user_id))
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    expired = client.post(f"{API}/auth/refresh", json={"refresh_token": owner.refresh_token})
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "auth.refresh_expired"
    # an expired session also invalidates its access tokens
    assert client.get(f"{API}/auth/me", headers=owner.headers).status_code == 401


def test_logout_revokes_session_and_is_idempotent(client, owner):
    other_session = login_actor(client, owner.email, owner.password, org_id=owner.org_id, role="owner")
    response = client.post(f"{API}/auth/logout", json={"refresh_token": owner.refresh_token})
    assert response.status_code == 200 and response.json() == {"ok": True}
    # access token of the logged-out session is rejected immediately
    me = client.get(f"{API}/auth/me", headers=owner.headers)
    assert me.status_code == 401 and me.json()["error"]["code"] == "auth.session_revoked"
    # other sessions are unaffected
    assert client.get(f"{API}/auth/me", headers=other_session.headers).status_code == 200
    # logging out again / with garbage still succeeds
    assert client.post(f"{API}/auth/logout", json={"refresh_token": owner.refresh_token}).status_code == 200
    assert client.post(f"{API}/auth/logout", json={"refresh_token": "garbage"}).status_code == 200


def test_access_token_errors(client, owner):
    missing = client.get(f"{API}/auth/me")
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "auth.unauthorized"
    garbage = client.get(f"{API}/auth/me", headers={"Authorization": "Bearer abc.def.ghi"})
    assert garbage.status_code == 401 and garbage.json()["error"]["code"] == "auth.invalid_token"
    basic = client.get(f"{API}/auth/me", headers={"Authorization": "Basic dXNlcjpwYXNz"})
    assert basic.status_code == 401
    sid = "0" * 32
    expired_token, _ = create_access_token(owner.user_id, sid, ttl_minutes=-10)
    expired = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "auth.token_expired"
    forged_session, _ = create_access_token(owner.user_id, sid)
    forged = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {forged_session}"})
    assert forged.status_code == 401 and forged.json()["error"]["code"] == "auth.invalid_token"


# ---------------------------------------------------------------------------------------------
# me & password
# ---------------------------------------------------------------------------------------------
def test_me_returns_memberships_and_permissions(client, owner, make_member):
    body = client.get(f"{API}/auth/me", headers=owner.headers).json()
    assert body["role"] == "owner"
    assert body["permissions"] == permissions_for("owner")
    assert body["current_org"]["id"] == owner.org_id
    assert body["current_org"]["settings"]["gemini_mode"] == "auto"

    crew = make_member("crew")
    crew_body = client.get(f"{API}/auth/me", headers=crew.headers).json()
    assert crew_body["role"] == "crew"
    assert crew_body["permissions"] == permissions_for("crew")
    assert "org.manage" not in crew_body["permissions"]
    assert crew_body["user"]["must_change_password"] is True


def test_me_switches_org_with_header_and_ignores_unknown_org(client, owner, other_org, db):
    # make owner a member of the second organization too
    db.add(Membership(org_id=other_org.org_id, user_id=owner.user_id, role="sales"))
    db.commit()
    switched = client.get(f"{API}/auth/me", headers=owner.with_org(other_org.org_id).headers).json()
    assert switched["current_org"]["id"] == other_org.org_id and switched["role"] == "sales"
    assert len(switched["memberships"]) == 2
    unknown = client.get(f"{API}/auth/me", headers=owner.with_org("f" * 32).headers)
    assert unknown.status_code == 200
    assert unknown.json()["current_org"]["id"] == owner.org_id


def test_update_profile(client, owner):
    response = client.patch(f"{API}/auth/me", json={"full_name": "  Ayu L.  ", "locale": "en"}, headers=owner.headers)
    assert response.status_code == 200, response.text
    assert response.json()["user"]["full_name"] == "Ayu L."
    assert response.json()["user"]["locale"] == "en"
    # errors now default to the user's locale
    forbidden = client.patch(f"{API}/auth/me", json={"locale": "xx"}, headers=owner.headers)
    assert forbidden.status_code == 422


def test_password_change_flow(client, owner, db):
    other_session = login_actor(client, owner.email, owner.password, org_id=owner.org_id, role="owner")
    incomplete = client.patch(f"{API}/auth/me", json={"new_password": "NewPassword456!"}, headers=owner.headers)
    assert incomplete.status_code == 422
    assert incomplete.json()["error"]["code"] == "auth.password_change_incomplete"
    wrong = client.patch(
        f"{API}/auth/me",
        json={"current_password": "nope-nope", "new_password": "NewPassword456!"},
        headers=owner.headers,
    )
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "auth.invalid_current_password"
    same = client.patch(
        f"{API}/auth/me",
        json={"current_password": owner.password, "new_password": owner.password},
        headers=owner.headers,
    )
    assert same.status_code == 400 and same.json()["error"]["code"] == "auth.password_unchanged"
    too_short = client.patch(
        f"{API}/auth/me", json={"current_password": owner.password, "new_password": "short"}, headers=owner.headers
    )
    assert too_short.status_code == 422

    ok = client.patch(
        f"{API}/auth/me",
        json={"current_password": owner.password, "new_password": "NewPassword456!"},
        headers=owner.headers,
    )
    assert ok.status_code == 200, ok.text
    # current session keeps working, the other session is signed out
    assert client.get(f"{API}/auth/me", headers=owner.headers).status_code == 200
    assert client.get(f"{API}/auth/me", headers=other_session.headers).status_code == 401
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": other_session.refresh_token}).status_code == 401
    # old password fails, new password works
    assert client.post(f"{API}/auth/login", json={"email": owner.email, "password": owner.password}).status_code == 401
    assert (
        client.post(f"{API}/auth/login", json={"email": owner.email, "password": "NewPassword456!"}).status_code == 200
    )
    assert db.scalar(select(AuditLog).where(AuditLog.action == "user.password_change")) is not None


def test_password_change_clears_must_change_flag(client, make_member, db):
    member = make_member("designer")
    assert db.get(User, member.user_id).must_change_password is True
    response = client.patch(
        f"{API}/auth/me",
        json={"current_password": member.password, "new_password": "BrandNewPass789"},
        headers=member.headers,
    )
    assert response.status_code == 200
    assert response.json()["user"]["must_change_password"] is False


def test_actor_helper_headers_are_fresh(owner: Actor):
    headers = owner.headers
    headers["X-Org-Id"] = "changed"
    assert owner.headers["X-Org-Id"] == owner.org_id
