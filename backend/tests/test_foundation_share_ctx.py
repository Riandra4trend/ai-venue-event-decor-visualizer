"""Public share-link context (app.core.deps.get_share_ctx): token, expiry, PIN sessions, voters, rate limit."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

import pytest
from conftest import orm_event
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.config import reset_settings
from app.core.deps import ShareContext, get_share_ctx, get_share_ctx_locked, issue_share_session, verify_share_session
from app.core.errors import install_error_handlers
from app.core.ids import new_token
from app.core.security import hash_password, hash_token
from app.core.timeutil import utcnow
from app.db.models import Organization, ShareLink, Voter

router = APIRouter()


@router.get("/public/share/{token}")
def view(share: Annotated[ShareContext, Depends(get_share_ctx)]) -> dict:
    return {
        "event_id": share.event.id,
        "org_id": share.org.id,
        "voter": share.voter.name if share.voter else None,
        "voter_token_invalid": share.voter_token_invalid,
        "locale": share.locale,
        "unlocked": share.unlocked,
        "can_vote": share.can("vote"),
    }


@router.post("/public/share/{token}/unlock")
def unlock(share: Annotated[ShareContext, Depends(get_share_ctx_locked)]) -> dict:
    return {"pin_required": share.pin_required, "unlocked": share.unlocked, "session": issue_share_session(share.link)}


@router.post("/public/share/{token}/votes")
def vote(share: Annotated[ShareContext, Depends(get_share_ctx)]) -> dict:
    share.require("vote")
    voter = share.require_voter()
    return {"voter_id": voter.id}


@pytest.fixture
def public() -> TestClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def share(db):
    org = Organization(name="Share Org", slug="share-org", default_locale="id")
    db.add(org)
    db.flush()
    event = orm_event(db, org.id)
    link = ShareLink(event_id=event.id, org_id=org.id, token=new_token(32), default_locale="en")
    db.add(link)
    db.flush()
    voter_token = new_token(24)
    voter = Voter(share_link_id=link.id, event_id=event.id, name="Ibu Sari", role="parent", token_hash=hash_token(voter_token))
    db.add(voter)
    db.commit()
    return {"org": org, "event": event, "link": link, "voter": voter, "voter_token": voter_token}


def _url(link: ShareLink, suffix: str = "") -> str:
    return f"/api/v1/public/share/{link.token}{suffix}"


def test_valid_link_with_voter(public, share):
    response = public.get(_url(share["link"]), headers={"X-Voter-Token": share["voter_token"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "event_id": share["event"].id,
        "org_id": share["org"].id,
        "voter": "Ibu Sari",
        "voter_token_invalid": False,
        "locale": "en",  # link default locale
        "unlocked": True,
        "can_vote": True,
    }
    assert public.get(_url(share["link"]), headers={"Accept-Language": "id"}).json()["locale"] == "id"


def test_unknown_revoked_expired_and_deleted(public, share, db):
    unknown = public.get("/api/v1/public/share/not-a-real-token")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "share.not_found"
    link = share["link"]
    link.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    expired = public.get(_url(link))
    assert expired.status_code == 410 and expired.json()["error"]["code"] == "share.expired"
    link.expires_at = utcnow() + timedelta(days=1)
    db.commit()
    assert public.get(_url(link)).status_code == 200
    link.revoked_at = utcnow()
    db.commit()
    revoked = public.get(_url(link))
    assert revoked.status_code == 404 and revoked.json()["error"]["code"] == "share.not_found"
    link.revoked_at = None
    share["event"].deleted_at = utcnow()
    db.commit()
    assert public.get(_url(link)).status_code == 404


def test_invalid_or_foreign_voter_tokens(public, share, db):
    bad = public.get(_url(share["link"]), headers={"X-Voter-Token": "garbage"}).json()
    assert bad["voter"] is None and bad["voter_token_invalid"] is True
    other_link = ShareLink(event_id=share["event"].id, org_id=share["org"].id, token=new_token(32))
    db.add(other_link)
    db.commit()
    foreign = public.get(_url(other_link), headers={"X-Voter-Token": share["voter_token"]}).json()
    assert foreign["voter"] is None and foreign["voter_token_invalid"] is True
    anonymous = public.get(_url(share["link"])).json()
    assert anonymous["voter"] is None and anonymous["voter_token_invalid"] is False


def test_voter_and_permission_requirements(public, share, db):
    needs_voter = public.post(_url(share["link"], "/votes"))
    assert needs_voter.status_code == 401 and needs_voter.json()["error"]["code"] == "share.voter_required"
    ok = public.post(_url(share["link"], "/votes"), headers={"X-Voter-Token": share["voter_token"]})
    assert ok.status_code == 200 and ok.json() == {"voter_id": share["voter"].id}
    share["link"].permissions = {**share["link"].permissions, "vote": False}
    db.commit()
    denied = public.post(_url(share["link"], "/votes"), headers={"X-Voter-Token": share["voter_token"]})
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "share.permission_denied"


def test_pin_protected_link(public, share, db):
    link = share["link"]
    link.pin_hash = hash_password("1234")
    db.commit()
    locked = public.get(_url(link), headers={"X-Voter-Token": share["voter_token"]})
    assert locked.status_code == 401 and locked.json()["error"]["code"] == "share.pin_required"
    # the unlock endpoint works without a session
    unlock = public.post(_url(link, "/unlock"))
    assert unlock.status_code == 200
    assert unlock.json()["pin_required"] is True and unlock.json()["unlocked"] is False
    session = unlock.json()["session"]
    opened = public.get(_url(link), headers={"X-Share-Session": session, "X-Voter-Token": share["voter_token"]})
    assert opened.status_code == 200 and opened.json()["voter"] == "Ibu Sari"
    # changing the PIN invalidates existing sessions
    link.pin_hash = hash_password("9999")
    db.commit()
    stale = public.get(_url(link), headers={"X-Share-Session": session})
    assert stale.status_code == 401 and stale.json()["error"]["code"] == "share.session_invalid"
    assert not verify_share_session(link, session)
    assert not verify_share_session(link, None) and not verify_share_session(link, "x.y.z")


def test_share_session_is_bound_to_link(share, db):
    other = ShareLink(event_id=share["event"].id, org_id=share["org"].id, token=new_token(32), pin_hash="h")
    share["link"].pin_hash = "h"
    db.add(other)
    db.commit()
    session = issue_share_session(share["link"])
    assert verify_share_session(share["link"], session)
    assert not verify_share_session(other, session)


def test_public_rate_limit_per_ip_and_token(public, share, monkeypatch, db):
    monkeypatch.setenv("RATE_LIMIT_PUBLIC_PER_MIN", "3")
    reset_settings()
    codes = [public.get(_url(share["link"])).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    other = ShareLink(event_id=share["event"].id, org_id=share["org"].id, token=new_token(32))
    db.add(other)
    db.commit()
    assert public.get(_url(other)).status_code == 200  # separate bucket per token
