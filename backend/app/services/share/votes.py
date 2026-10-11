"""Votes and the vote summary (DV-FR-53).

* A voter has at most one vote per option (``preferred`` and/or ``rating`` 1–5). ``preferred=true`` moves
  the voter's single preferred vote of the event to that option.
* Summary per option: ``preferred_count``, ``rating_avg`` (mean, rounded half-up to 2 decimals),
  ``rating_count`` and the voters (name, role, preferred, rating). Totals: distinct voters who expressed
  something, registered voters of the event, preferred votes, ratings and the leading option(s): most
  preferred votes, ties broken by the higher average rating; options still tied are all listed.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import ShareContext
from app.core.enums import VoterRole
from app.core.errors import NotFound
from app.db.models.event import Scene
from app.db.models.share import ShareLink, Vote, Voter
from app.schemas.share import (
    SceneVotesOut,
    VendorSceneVotesOut,
    VendorVoteSummaryOut,
    VendorVoteVoterOut,
    VoteIn,
    VoteOut,
    VoteResultOut,
    VoteSummaryOut,
    VoteTotalsOut,
    VoteVoterOut,
)
from app.services.share.view import visible_scene, visible_scenes, voter_votes


# ---------------------------------------------------------------------------------------------
# summary math (pure)
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class VoteRow:
    """One vote joined with its voter (input of :func:`summarize`)."""

    scene_id: str
    voter_id: str
    name: str
    role: str
    preferred: bool
    rating: int | None
    share_link_id: str = ""
    share_link_label: str | None = None


def rating_average(ratings: Sequence[int]) -> float | None:
    """Mean of *ratings* rounded half-up to 2 decimals (``None`` without ratings)."""
    if not ratings:
        return None
    mean = Decimal(sum(int(r) for r in ratings)) / Decimal(len(ratings))
    return float(mean.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def summarize(
    scenes: Sequence[Any], rows: Iterable[VoteRow], *, registered_voters: int, vendor: bool = False
) -> dict[str, Any]:
    """Vote summary for *scenes* (objects with ``id``, ``label``, ``name``, ``status``) as plain data.

    Votes without a preference and without a rating are ignored; votes on other scenes are ignored.
    """
    by_scene: dict[str, list[VoteRow]] = {s.id: [] for s in scenes}
    for row in rows:
        if row.scene_id in by_scene and (row.preferred or row.rating is not None):
            by_scene[row.scene_id].append(row)

    scene_entries: list[dict[str, Any]] = []
    voters_seen: set[str] = set()
    preferred_total = 0
    ratings_total = 0
    for scene in scenes:
        votes = by_scene[scene.id]
        ratings = [r.rating for r in votes if r.rating is not None]
        preferred = sum(1 for r in votes if r.preferred)
        preferred_total += preferred
        ratings_total += len(ratings)
        voters_seen.update(r.voter_id for r in votes)
        ordered = sorted(votes, key=lambda r: (not r.preferred, -(r.rating or 0), r.name.casefold(), r.voter_id))
        voters = []
        for r in ordered:
            entry: dict[str, Any] = {
                "name": r.name,
                "role": r.role if VoterRole.has(r.role) else VoterRole.other.value,
                "preferred": bool(r.preferred),
                "rating": r.rating,
            }
            if vendor:
                entry.update(voter_id=r.voter_id, share_link_id=r.share_link_id, share_link_label=r.share_link_label)
            voters.append(entry)
        item: dict[str, Any] = {
            "scene_id": scene.id,
            "label": scene.label,
            "name": scene.name or "",
            "preferred_count": preferred,
            "rating_avg": rating_average(ratings),
            "rating_count": len(ratings),
            "voters": voters,
        }
        if vendor:
            item["status"] = scene.status
        scene_entries.append(item)

    leading: list[str] = []
    ranked = [e for e in scene_entries if e["preferred_count"] or e["rating_count"]]
    if ranked:
        def key(e: dict[str, Any]) -> tuple[int, float]:
            return (e["preferred_count"], e["rating_avg"] or 0.0)

        best = max(key(e) for e in ranked)
        leading = [e["scene_id"] for e in ranked if key(e) == best]
    return {
        "scenes": scene_entries,
        "totals": {
            "voters": len(voters_seen),
            "registered_voters": int(registered_voters),
            "preferred_votes": preferred_total,
            "ratings": ratings_total,
            "leading_scene_ids": leading,
        },
    }


# ---------------------------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------------------------
def _vote_rows(db: Session, event_id: str, scene_ids: list[str]) -> list[VoteRow]:
    if not scene_ids:
        return []
    rows = db.execute(
        select(Vote, Voter, ShareLink.label)
        .join(Voter, Voter.id == Vote.voter_id)
        .join(ShareLink, ShareLink.id == Voter.share_link_id)
        .where(Vote.event_id == event_id, Vote.scene_id.in_(scene_ids), Voter.event_id == event_id)
    ).all()
    return [
        VoteRow(
            scene_id=vote.scene_id,
            voter_id=voter.id,
            name=voter.name,
            role=voter.role,
            preferred=bool(vote.preferred),
            rating=vote.rating,
            share_link_id=voter.share_link_id,
            share_link_label=label,
        )
        for vote, voter, label in rows
    ]


def _registered_voters(db: Session, event_id: str) -> int:
    return int(db.scalar(select(func.count(Voter.id)).where(Voter.event_id == event_id)) or 0)


def public_summary(db: Session, share: ShareContext) -> VoteSummaryOut:
    """Summary over the options visible through the link (votes of every voter of the event)."""
    scenes = visible_scenes(db, share.link)
    data = summarize(scenes, _vote_rows(db, share.event.id, [s.id for s in scenes]),
                     registered_voters=_registered_voters(db, share.event.id))
    return VoteSummaryOut(
        scenes=[SceneVotesOut(**{**e, "voters": [VoteVoterOut(**v) for v in e["voters"]]}) for e in data["scenes"]],
        totals=VoteTotalsOut(**data["totals"]),
    )


def vendor_summary(db: Session, event_id: str) -> VendorVoteSummaryOut:
    """Summary over every non-deleted option of the event (vendor view, with voter and link ids)."""
    scenes = list(
        db.scalars(
            select(Scene).where(Scene.event_id == event_id, Scene.deleted_at.is_(None))
            .order_by(Scene.label, Scene.created_at, Scene.id)
        ).all()
    )
    data = summarize(scenes, _vote_rows(db, event_id, [s.id for s in scenes]),
                     registered_voters=_registered_voters(db, event_id), vendor=True)
    return VendorVoteSummaryOut(
        scenes=[
            VendorSceneVotesOut(**{**e, "voters": [VendorVoteVoterOut(**v) for v in e["voters"]]})
            for e in data["scenes"]
        ],
        totals=VoteTotalsOut(**data["totals"]),
    )


# ---------------------------------------------------------------------------------------------
# mutations
# ---------------------------------------------------------------------------------------------
def _require_visible_scene(db: Session, share: ShareContext, scene_id: str) -> Scene:
    scene = visible_scene(db, share.link, scene_id)
    if scene is None:
        raise NotFound("share.scene_not_found")
    return scene


def put_vote(db: Session, share: ShareContext, voter: Voter, body: VoteIn) -> VoteResultOut:
    """Upsert the voter's vote on a visible option. Commits."""
    scene = _require_visible_scene(db, share, body.scene_id)
    given = body.model_fields_set

    def apply(vote: Vote) -> None:
        if body.preferred is not None:
            vote.preferred = bool(body.preferred)
        if "rating" in given:
            vote.rating = body.rating

    vote = db.scalar(select(Vote).where(Vote.voter_id == voter.id, Vote.scene_id == scene.id))
    if vote is None:
        vote = Vote(event_id=share.event.id, voter_id=voter.id, scene_id=scene.id, preferred=False, rating=None)
        apply(vote)
        try:
            with db.begin_nested():
                db.add(vote)
                db.flush()
        except IntegrityError:  # the same voter voted concurrently: update that row instead
            vote = db.scalar(select(Vote).where(Vote.voter_id == voter.id, Vote.scene_id == scene.id))
            if vote is None:  # pragma: no cover - the conflicting row vanished again
                raise
            apply(vote)
    else:
        apply(vote)
    if vote.preferred:
        db.execute(
            update(Vote)
            .where(Vote.voter_id == voter.id, Vote.event_id == share.event.id, Vote.scene_id != scene.id,
                   Vote.preferred.is_(True))
            .values(preferred=False)
            .execution_options(synchronize_session="fetch")
        )
    db.commit()
    scene_ids = [s.id for s in visible_scenes(db, share.link)]
    return VoteResultOut(vote=VoteOut.model_validate(vote), votes=voter_votes(db, voter, scene_ids))


def delete_vote(db: Session, share: ShareContext, voter: Voter, scene_id: str) -> list[VoteOut]:
    """Remove the voter's vote on *scene_id* (idempotent). Commits. Returns the remaining visible votes."""
    vote = db.scalar(select(Vote).where(Vote.voter_id == voter.id, Vote.scene_id == scene_id))
    if vote is not None:
        db.delete(vote)
        db.commit()
    scene_ids = [s.id for s in visible_scenes(db, share.link)]
    return voter_votes(db, voter, scene_ids)


__all__ = [
    "VoteRow",
    "delete_vote",
    "public_summary",
    "put_vote",
    "rating_average",
    "summarize",
    "vendor_summary",
]
