"""Voters of a share link (DV-FR-53): named people (couple, parents, organizer, …) without accounts.

``POST /voters`` returns the voter token once; only its sha256 hash is stored. At most
:data:`MAX_VOTERS_PER_LINK` voters per link (409 ``share.too_many_voters``; the link row is locked while
counting so concurrent registrations cannot exceed the cap on PostgreSQL).
:func:`anonymize_event_voters` serves the client-erase flow (UU PDP).
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.deps import ShareContext
from app.core.errors import Conflict
from app.core.format import NOT_SET
from app.core.ids import new_token
from app.core.security import hash_token
from app.core.timeutil import utcnow
from app.db.models.share import ShareLink, Voter
from app.schemas.share import VoterMeOut, VoterUpdate
from app.services.share.common import MAX_VOTERS_PER_LINK
from app.services.share.view import ShareView, build_share_view, voter_favorite_ids, voter_out, voter_votes

#: Display name of voters after a client erasure (UU PDP).
ANONYMIZED_VOTER_NAME = NOT_SET


def register_voter(db: Session, share: ShareContext, *, name: str, role: str) -> tuple[Voter, str]:
    """Create a voter for the link; returns ``(voter, raw_token)``. Commits."""
    link = share.link
    db.execute(select(ShareLink.id).where(ShareLink.id == link.id).with_for_update())
    count = int(db.scalar(select(func.count(Voter.id)).where(Voter.share_link_id == link.id)) or 0)
    if count >= MAX_VOTERS_PER_LINK:
        raise Conflict("share.too_many_voters", params={"max": MAX_VOTERS_PER_LINK},
                       details={"max": MAX_VOTERS_PER_LINK})
    token = new_token(32)
    voter = Voter(
        share_link_id=link.id,
        event_id=link.event_id,
        name=name,
        role=str(role),
        token_hash=hash_token(token),
        last_seen_at=utcnow(),
    )
    db.add(voter)
    db.commit()
    return voter, token


def update_voter(db: Session, voter: Voter, body: VoterUpdate) -> Voter:
    """Rename / change the role of the current voter. Commits when something changed."""
    changed = False
    if body.name is not None and body.name != voter.name:
        voter.name = body.name
        changed = True
    if body.role is not None and str(body.role) != voter.role:
        voter.role = str(body.role)
        changed = True
    if changed:
        db.commit()
    return voter


def anonymize_event_voters(db: Session, event_ids: Iterable[str], *, revoke_links: bool = True) -> int:
    """UU PDP erasure helper for the client-erase flow (B6 ``POST /clients/{id}/erase``).

    Every voter of *event_ids* loses its name (:data:`ANONYMIZED_VOTER_NAME`) and its token (a fresh random
    hash is stored, so the old ``X-Voter-Token`` stops working); with *revoke_links* the events' share links
    are revoked as well. Votes, comments and favorites are kept as anonymous design feedback. Returns the
    number of anonymized voters. The caller commits (and audits the erasure).
    """
    ids = [event_id for event_id in event_ids if event_id]
    if not ids:
        return 0
    voters = db.scalars(select(Voter).where(Voter.event_id.in_(ids))).all()
    for voter in voters:
        voter.name = ANONYMIZED_VOTER_NAME
        voter.token_hash = hash_token(new_token(32))
        voter.last_seen_at = None
    if revoke_links:
        db.execute(
            update(ShareLink)
            .where(ShareLink.event_id.in_(ids), ShareLink.revoked_at.is_(None))
            .values(revoked_at=utcnow())
            .execution_options(synchronize_session="fetch")
        )
    db.flush()
    return len(voters)


def voter_me(db: Session, share: ShareContext, voter: Voter, view: ShareView | None = None) -> VoterMeOut:
    """``GET /me``: the voter, their votes and favorite images – limited to what the link shows."""
    view = view or build_share_view(db, share.link, share.event)
    return VoterMeOut(
        voter=voter_out(voter),
        votes=voter_votes(db, voter, view.scene_ids),
        favorite_image_ids=voter_favorite_ids(db, voter, view),
    )


__all__ = ["ANONYMIZED_VOTER_NAME", "anonymize_event_voters", "register_voter", "update_voter", "voter_me"]
