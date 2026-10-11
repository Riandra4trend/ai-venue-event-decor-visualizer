"""Organization settings, directory and member management (permissions, last-owner protection, audit)."""

from __future__ import annotations

import threading

import pytest
from conftest import API, DEFAULT_PASSWORD, login_actor
from sqlalchemy import select

from app.db.models import AuditLog, Membership, Organization, User


# ---------------------------------------------------------------------------------------------
# organization
# ---------------------------------------------------------------------------------------------
def test_get_org_for_every_role(client, owner, make_member):
    for actor in (owner, make_member("crew"), make_member("sales")):
        response = client.get(f"{API}/org", headers=actor.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == owner.org_id
        assert body["settings"] == {
            "gemini_mode": "auto",
            "allow_free_tier_photo_use": False,
            "seats_per_table_default": 10,
            "chair_buffer_pct": 5.0,
            "deposit_pct_default": 30.0,
            "quote_valid_days": 14,
            "proposal_terms": {"en": "", "id": ""},
            "preview_default_mode": "catalog",
        }
        assert "logo_key" not in body


def test_patch_org_updates_fields_merges_settings_and_audits(client, owner, db):
    response = client.patch(
        f"{API}/org",
        json={
            "name": "Dekorasi Melati Indah",
            "tax_rate_bp": 1200,
            "is_pkp": False,
            "timezone": "Asia/Makassar",
            "brand_colors": ["#b3001b", "fff", "#B3001B"],
            "settings": {"seats_per_table_default": 8, "proposal_terms": {"en": "Terms EN"}},
            "email": "Hello@Melati.ID",
        },
        headers=owner.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Dekorasi Melati Indah"
    assert body["slug"] == "dekorasi-melati"  # slug is stable
    assert body["tax_rate_bp"] == 1200 and body["is_pkp"] is False
    assert body["timezone"] == "Asia/Makassar"
    assert body["brand_colors"] == ["#B3001B", "#FFFFFF"]
    assert body["email"] == "hello@melati.id"
    assert body["settings"]["seats_per_table_default"] == 8
    assert body["settings"]["quote_valid_days"] == 14  # untouched keys keep their values
    assert body["settings"]["proposal_terms"] == {"en": "Terms EN", "id": ""}

    # partial nested update keeps the other language
    second = client.patch(f"{API}/org", json={"settings": {"proposal_terms": {"id": "Syarat"}}}, headers=owner.headers)
    assert second.json()["settings"]["proposal_terms"] == {"en": "Terms EN", "id": "Syarat"}

    rows = db.scalars(select(AuditLog).where(AuditLog.action == "org.update")).all()
    assert len(rows) == 2
    changes = rows[0].data["changes"]
    assert changes["tax_rate_bp"] == {"from": 1100, "to": 1200}
    assert rows[0].user_id == owner.user_id and rows[0].org_id == owner.org_id


def test_patch_org_noop_does_not_audit(client, owner, db):
    response = client.patch(f"{API}/org", json={"name": "Dekorasi Melati"}, headers=owner.headers)
    assert response.status_code == 200
    assert db.scalar(select(AuditLog).where(AuditLog.action == "org.update")) is None


@pytest.mark.parametrize(
    "payload",
    [
        {"timezone": "Mars/Olympus"},
        {"brand_colors": ["#12345"]},
        {"tax_rate_bp": -1},
        {"tax_rate_bp": 10001},
        {"currency": "USD"},
        {"settings": {"gemini_mode": "sometimes"}},
        {"settings": {"deposit_pct_default": 101}},
        {"settings": {"unknown_key": 1}},
        {"slug": "new-slug"},
        {"default_locale": "fr"},
    ],
)
def test_patch_org_validation(client, owner, payload):
    response = client.patch(f"{API}/org", json=payload, headers=owner.headers)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("role", ["designer", "sales", "crew"])
def test_patch_org_requires_org_manage(client, make_member, role):
    actor = make_member(role)
    response = client.patch(f"{API}/org", json={"name": "Hacked"}, headers=actor.headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "auth.forbidden"
    assert response.json()["error"]["details"] == {"missing": ["org.manage"]}


def test_org_context_errors(client, owner, other_org, db):
    not_member = client.get(f"{API}/org", headers=owner.with_org(other_org.org_id).headers)
    assert not_member.status_code == 403 and not_member.json()["error"]["code"] == "org.not_member"
    # a user without memberships
    user_id = owner.user_id
    db.query(Membership).filter(Membership.user_id == user_id).delete()
    db.commit()
    no_headers = {"Authorization": owner.headers["Authorization"]}
    lonely = client.get(f"{API}/org", headers=no_headers)
    assert lonely.status_code == 403 and lonely.json()["error"]["code"] == "org.no_membership"


def test_directory_search_and_pagination(client, owner, other_org):
    everyone = client.get(f"{API}/orgs/directory", headers=owner.headers).json()
    assert everyone["total"] == 2 and everyone["limit"] == 50 and everyone["offset"] == 0
    assert set(everyone["items"][0]) == {"id", "name", "slug", "kind"}
    found = client.get(f"{API}/orgs/directory", params={"q": "OTHER"}, headers=owner.headers).json()
    assert [o["id"] for o in found["items"]] == [other_org.org_id]
    wildcard = client.get(f"{API}/orgs/directory", params={"q": "%"}, headers=owner.headers).json()
    assert wildcard["total"] == 0  # LIKE wildcards are escaped
    page = client.get(f"{API}/orgs/directory", params={"limit": 1, "offset": 1}, headers=owner.headers).json()
    assert len(page["items"]) == 1 and page["total"] == 2
    assert client.get(f"{API}/orgs/directory", params={"limit": 0}, headers=owner.headers).status_code == 422
    assert client.get(f"{API}/orgs/directory", params={"limit": 201}, headers=owner.headers).status_code == 422
    assert client.get(f"{API}/orgs/directory").status_code == 401


# ---------------------------------------------------------------------------------------------
# members
# ---------------------------------------------------------------------------------------------
def test_add_new_member_with_temporary_password(client, owner, db):
    response = client.post(
        f"{API}/org/members", json={"email": "New.Designer@Example.com", "role": "designer"}, headers=owner.headers
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_created"] is True
    assert body["role"] == "designer"
    assert body["user"]["email"] == "new.designer@example.com"
    assert body["user"]["full_name"] == "new.designer"
    temp = body["temporary_password"]
    assert temp and len(temp) >= 8
    user = db.get(User, body["user_id"])
    assert user.must_change_password is True
    login = client.post(f"{API}/auth/login", json={"email": "new.designer@example.com", "password": temp})
    assert login.status_code == 200
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "member.add"))
    assert audit.data["user_created"] is True


def test_add_existing_user_by_email(client, owner, other_org, db):
    response = client.post(f"{API}/org/members", json={"email": other_org.email, "role": "sales"}, headers=owner.headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_created"] is False and body["temporary_password"] is None
    assert body["user_id"] == other_org.user_id
    # the existing user can now act in both organizations
    me = client.get(f"{API}/auth/me", headers=other_org.with_org(owner.org_id).headers).json()
    assert me["role"] == "sales"
    duplicate = client.post(f"{API}/org/members", json={"email": other_org.email, "role": "crew"}, headers=owner.headers)
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "org.member_exists"


def test_add_member_validation_and_permissions(client, owner, make_member):
    bad_role = client.post(f"{API}/org/members", json={"email": "x@example.com", "role": "admin"}, headers=owner.headers)
    assert bad_role.status_code == 422
    bad_email = client.post(f"{API}/org/members", json={"email": "nope", "role": "crew"}, headers=owner.headers)
    assert bad_email.status_code == 422
    short_password = client.post(
        f"{API}/org/members", json={"email": "x@example.com", "role": "crew", "password": "123"}, headers=owner.headers
    )
    assert short_password.status_code == 422
    designer = make_member("designer")
    forbidden = client.post(f"{API}/org/members", json={"email": "y@example.com", "role": "crew"}, headers=designer.headers)
    assert forbidden.status_code == 403


def test_list_members(client, owner, make_member):
    make_member("crew", full_name="Budi")
    make_member("sales", full_name="Citra")
    crew = make_member("crew", full_name="Andi")
    response = client.get(f"{API}/org/members", headers=crew.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4
    assert body["items"][0]["role"] == "owner"  # owners first
    names = [m["user"]["full_name"] for m in body["items"][1:]]
    assert names == sorted(names, key=str.lower)
    assert all(m["org_id"] == owner.org_id for m in body["items"])


def test_role_change_is_audited(client, owner, make_member, db):
    member = make_member("crew")
    response = client.patch(
        f"{API}/org/members/{member.membership_id}", json={"role": "designer"}, headers=owner.headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "designer"
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "member.role_change"))
    assert audit.data == {"user_id": member.user_id, "from": "crew", "to": "designer"}
    assert audit.org_id == owner.org_id and audit.user_id == owner.user_id
    # permissions follow the new role immediately
    me = client.get(f"{API}/auth/me", headers=member.headers).json()
    assert "scene.write" in me["permissions"]
    # same role → no new audit row
    client.patch(f"{API}/org/members/{member.membership_id}", json={"role": "designer"}, headers=owner.headers)
    assert len(db.scalars(select(AuditLog).where(AuditLog.action == "member.role_change")).all()) == 1


def test_last_owner_cannot_be_demoted_or_removed(client, owner, db):
    demote = client.patch(f"{API}/org/members/{owner.membership_id}", json={"role": "designer"}, headers=owner.headers)
    assert demote.status_code == 409 and demote.json()["error"]["code"] == "org.last_owner"
    remove = client.delete(f"{API}/org/members/{owner.membership_id}", headers=owner.headers)
    assert remove.status_code == 409 and remove.json()["error"]["code"] == "org.last_owner"
    db.expire_all()
    assert db.get(Membership, owner.membership_id).role == "owner"
    assert db.scalar(select(AuditLog).where(AuditLog.action.in_(["member.role_change", "member.remove"]))) is None


def test_owner_can_step_down_when_another_owner_exists(client, owner, make_member):
    co_owner = make_member("owner")
    demote = client.patch(f"{API}/org/members/{owner.membership_id}", json={"role": "sales"}, headers=owner.headers)
    assert demote.status_code == 200
    # now co_owner is the last owner
    last = client.delete(f"{API}/org/members/{co_owner.membership_id}", headers=co_owner.headers)
    assert last.status_code == 409


def test_concurrent_owner_demotions_keep_one_owner(client, owner, make_member, db):
    co_owner = make_member("owner")
    results: list[int] = []
    barrier = threading.Barrier(2)

    def demote(actor, membership_id):
        barrier.wait()
        response = client.patch(f"{API}/org/members/{membership_id}", json={"role": "crew"}, headers=actor.headers)
        results.append(response.status_code)

    threads = [
        threading.Thread(target=demote, args=(owner, co_owner.membership_id)),
        threading.Thread(target=demote, args=(co_owner, owner.membership_id)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    owners = db.scalars(select(Membership).where(Membership.org_id == owner.org_id, Membership.role == "owner")).all()
    # exactly one demotion wins; the other is refused (role already lost → 403, or last owner → 409)
    assert len(owners) == 1
    assert sorted(results) in ([200, 403], [200, 409])


def test_remove_member_permissions_and_self_leave(client, owner, make_member, db):
    designer = make_member("designer")
    crew = make_member("crew")
    forbidden = client.delete(f"{API}/org/members/{crew.membership_id}", headers=designer.headers)
    assert forbidden.status_code == 403
    leave = client.delete(f"{API}/org/members/{designer.membership_id}", headers=designer.headers)
    assert leave.status_code == 200
    assert client.get(f"{API}/org", headers=designer.headers).status_code == 403  # no membership left
    removed = client.delete(f"{API}/org/members/{crew.membership_id}", headers=owner.headers)
    assert removed.status_code == 200
    assert db.get(Membership, crew.membership_id) is None
    actions = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.action == "member.remove")).all()]
    assert actions == ["member.remove", "member.remove"]


def test_members_of_other_orgs_are_404(client, owner, other_org):
    for method, kwargs in (("patch", {"json": {"role": "crew"}}), ("delete", {})):
        response = getattr(client, method)(
            f"{API}/org/members/{other_org.membership_id}", headers=owner.headers, **kwargs
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "org.member_not_found"


def test_removed_member_user_can_still_login(client, owner, make_member, db):
    member = make_member("sales")
    client.delete(f"{API}/org/members/{member.membership_id}", headers=owner.headers)
    again = login_actor(client, member.email, DEFAULT_PASSWORD, org_id=owner.org_id, role="sales")
    me = client.get(f"{API}/auth/me", headers=again.headers).json()
    assert me["memberships"] == [] and me["current_org"] is None and me["permissions"] == []
    assert db.get(Organization, owner.org_id) is not None
