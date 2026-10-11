"""B1 venue sharing (DV-FR-02/94): grants by id/slug, rules, permission updates, revocation, re-granting, audit,
shared-with-me listing and what grantees may do at each level."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import API, register_actor
from sqlalchemy import select
from test_venues_support import analysis_stub, grant, record_rights


@pytest.fixture(autouse=True)
def _stub_analysis() -> Any:
    with analysis_stub() as calls:
        yield calls


def _shares_url(venue_id: str) -> str:
    return f"{API}/venues/{venue_id}/shares"


def test_grant_requires_recorded_reuse_permission(client: Any, owner: Any, other_org: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    body = {"org_id": other_org.org_id, "permission": "use"}
    response = client.post(_shares_url(venue["id"]), json=body, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "venue.reuse_not_permitted"
    record_rights(client, owner, venue["id"], reuse_allowed=False)
    assert client.post(_shares_url(venue["id"]), json=body, headers=owner.headers).status_code == 409
    record_rights(client, owner, venue["id"], reuse_allowed=True)
    response = client.post(_shares_url(venue["id"]), json=body, headers=owner.headers)
    assert response.status_code == 201, response.text
    share = response.json()
    assert share["venue_id"] == venue["id"] and share["permission"] == "use" and share["active"] is True
    assert share["org"] == {"id": other_org.org_id, "name": "Other Decor Co", "slug": share["org"]["slug"],
                            "kind": "decorator"}
    assert share["granted_by"] == owner.user_id and share["granted_by_name"] == "Owner One"
    assert share["revoked_at"] is None


def test_grant_by_slug_and_validation(client: Any, owner: Any, other_org: Any, create_venue: Any, db: Any) -> None:
    from app.db.models import Organization

    venue = create_venue(owner)
    record_rights(client, owner, venue["id"])
    slug = db.get(Organization, other_org.org_id).slug
    response = client.post(_shares_url(venue["id"]), json={"org_slug": slug.upper(), "permission": "view"},
                           headers=owner.headers)
    assert response.status_code == 201 and response.json()["org"]["id"] == other_org.org_id
    url = _shares_url(venue["id"])
    for bad in ({"permission": "view"}, {"org_id": other_org.org_id, "org_slug": slug},
                {"org_id": other_org.org_id, "permission": "admin"}, {"org_id": "", "permission": "view"}):
        assert client.post(url, json=bad, headers=owner.headers).status_code == 422, bad
    response = client.post(url, json={"org_slug": "no-such-org"}, headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.share_org_not_found"
    response = client.post(url, json={"org_id": owner.org_id}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "venue.share_self"


def test_regrant_updates_revoke_and_grant_again(
    client: Any, owner: Any, other_org: Any, create_venue: Any, db: Any
) -> None:
    from app.db.models import AuditLog, VenueShare

    venue = create_venue(owner)
    first = grant(client, owner, venue["id"], other_org, "view")
    url = _shares_url(venue["id"])
    updated = client.post(url, json={"org_id": other_org.org_id, "permission": "edit"}, headers=owner.headers)
    assert updated.status_code == 200 and updated.json()["id"] == first["id"]
    assert updated.json()["permission"] == "edit"
    same = client.post(url, json={"org_id": other_org.org_id, "permission": "edit"}, headers=owner.headers)
    assert same.status_code == 200 and same.json()["id"] == first["id"]  # idempotent
    assert client.get(f"{API}/venues/{venue['id']}", headers=other_org.headers).json()["access_level"] == "edit"
    # revoke → the grantee loses access immediately
    revoked = client.delete(f"{url}/{first['id']}", headers=owner.headers)
    assert revoked.status_code == 200 and revoked.json()["active"] is False and revoked.json()["revoked_at"]
    response = client.get(f"{API}/venues/{venue['id']}", headers=other_org.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.not_found"
    assert client.get(f"{API}/venues/shared-with-me", headers=other_org.headers).json()["total"] == 0
    again = client.delete(f"{url}/{first['id']}", headers=owner.headers)  # idempotent
    assert again.status_code == 200 and again.json()["revoked_at"] == revoked.json()["revoked_at"]
    # granting again creates a new active share; the revoked row stays as history
    regranted = client.post(url, json={"org_id": other_org.org_id, "permission": "use"}, headers=owner.headers)
    assert regranted.status_code == 201 and regranted.json()["id"] != first["id"]
    active = client.get(url, headers=owner.headers).json()
    assert active["total"] == 1 and active["items"][0]["id"] == regranted.json()["id"]
    history = client.get(url, params={"include_revoked": "true"}, headers=owner.headers).json()
    assert history["total"] == 2 and {s["active"] for s in history["items"]} == {True, False}
    assert client.get(f"{API}/venues/{venue['id']}", headers=other_org.headers).json()["access_level"] == "use"
    response = client.delete(f"{url}/does-not-exist", headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.share_not_found"
    db.expire_all()
    actions = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_type == "venue_share")
                                            .order_by(AuditLog.created_at)).all()]
    assert actions == ["venue.share.grant", "venue.share.update", "venue.share.revoke", "venue.share.grant"]
    assert db.scalar(select(VenueShare).where(VenueShare.id == first["id"])).revoked_at is not None


def test_share_management_needs_owner_level_and_permission(
    client: Any, owner: Any, other_org: Any, make_member: Any, create_venue: Any
) -> None:
    venue = create_venue(owner)
    share = grant(client, owner, venue["id"], other_org, "edit")
    url = _shares_url(venue["id"])
    third = register_actor(client, org_name="Third Decor")
    # an edit-level grantee is not the owner
    for method, path, kwargs in (
        ("get", url, {}),
        ("post", url, {"json": {"org_id": third.org_id, "permission": "view"}}),
        ("delete", f"{url}/{share['id']}", {}),
    ):
        response = getattr(client, method)(path, headers=other_org.headers, **kwargs)
        assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    designer = make_member("designer")
    response = client.post(url, json={"org_id": third.org_id}, headers=designer.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "auth.forbidden"
    response = client.get(url, headers=third.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "venue.not_found"


def test_venue_detail_shows_shares_to_the_owner_only(
    client: Any, owner: Any, other_org: Any, create_venue: Any
) -> None:
    venue = create_venue(owner)
    assert venue["visibility"] == "private"
    grant(client, owner, venue["id"], other_org, "use")
    detail = client.get(f"{API}/venues/{venue['id']}", headers=owner.headers).json()
    assert detail["visibility"] == "shared"  # granting marks the venue as shared
    assert [s["org"]["id"] for s in detail["shares"]] == [other_org.org_id]
    grantee_view = client.get(f"{API}/venues/{venue['id']}", headers=other_org.headers).json()
    assert grantee_view["shares"] is None and grantee_view["access_level"] == "use"
    assert grantee_view["share"]["permission"] == "use" and grantee_view["owner_org_name"] == "Dekorasi Melati"


def test_shared_with_me_and_scopes(client: Any, owner: Any, other_org: Any, create_venue: Any) -> None:
    shared = create_venue(owner, name="Ballroom Shared")
    create_venue(owner, name="Ballroom Private")
    own = create_venue(other_org, name="Gedung Sendiri")
    grant(client, owner, shared["id"], other_org, "view")
    listed = client.get(f"{API}/venues/shared-with-me", headers=other_org.headers).json()
    assert listed["total"] == 1
    row = listed["items"][0]
    assert row["id"] == shared["id"] and row["access_level"] == "view"
    assert row["owner_org"]["id"] == owner.org_id and row["owner_org_name"] == "Dekorasi Melati"
    assert row["share"]["permission"] == "view" and row["share"]["share_id"]

    def ids(scope: str) -> set[str]:
        response = client.get(f"{API}/venues", params={"scope": scope}, headers=other_org.headers)
        return {v["id"] for v in response.json()["items"]}

    assert ids("mine") == {own["id"]}
    assert ids("shared") == {shared["id"]}
    assert ids("all") == {own["id"], shared["id"]}
    assert client.get(f"{API}/venues/shared-with-me", params={"q": "zzz"},
                      headers=other_org.headers).json()["total"] == 0
    assert client.get(f"{API}/venues/shared-with-me", headers=owner.headers).json()["total"] == 0
    # deleted venues disappear from grantees' lists
    client.delete(f"{API}/venues/{shared['id']}", headers=owner.headers)
    assert client.get(f"{API}/venues/shared-with-me", headers=other_org.headers).json()["total"] == 0


def test_grantee_levels_on_venue_edits(client: Any, owner: Any, other_org: Any, create_venue: Any) -> None:
    venue = create_venue(owner)
    url = f"{API}/venues/{venue['id']}"
    grant(client, owner, venue["id"], other_org, "use")
    response = client.patch(url, json={"notes": {"load_in": "x"}}, headers=other_org.headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "venue.access_denied"
    grant(client, owner, venue["id"], other_org, "edit")
    edited = client.patch(url, json={"notes": {"load_in": "Lewat lift barang"}, "capacity": 450},
                          headers=other_org.headers)
    assert edited.status_code == 200 and edited.json()["notes"]["load_in"] == "Lewat lift barang"
    assert edited.json()["access_level"] == "edit" and edited.json()["shares"] is None
    for field, value in (("visibility", "private"), ("is_official", True)):
        response = client.patch(url, json={field: value}, headers=other_org.headers)
        assert response.status_code == 403 and response.json()["error"]["code"] == "venue.owner_only", field
        assert field in response.json()["error"]["message"]
    response = client.patch(f"{url}/rights", json={"owner_name": "x"}, headers=other_org.headers)
    assert response.status_code == 403


def test_revoked_grantee_loses_photos_and_markers(
    client: Any, owner: Any, other_org: Any, create_venue: Any, upload_photo: Any
) -> None:
    import numpy as np

    venue = create_venue(owner)
    photo = upload_photo(owner, venue["id"], np.full((240, 320, 3), 100, np.uint8))
    marker = client.post(f"{API}/venues/{venue['id']}/markers", json={}, headers=owner.headers).json()
    share = grant(client, owner, venue["id"], other_org, "view")
    assert client.get(f"{API}/photos/{photo['id']}", headers=other_org.headers).status_code == 200
    assert client.get(f"{API}/venues/{venue['id']}/markers", headers=other_org.headers).json()["total"] == 1
    client.delete(f"{_shares_url(venue['id'])}/{share['id']}", headers=owner.headers)
    assert client.get(f"{API}/photos/{photo['id']}", headers=other_org.headers).status_code == 404
    assert client.get(f"{API}/venues/{venue['id']}/markers", headers=other_org.headers).status_code == 404
    response = client.get(f"{API}/venues/{venue['id']}/markers/{marker['id']}/print", headers=other_org.headers)
    assert response.status_code == 404
