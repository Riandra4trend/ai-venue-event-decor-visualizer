"""Clients (DV-FR-91) and their personal data under UU PDP (Law 27/2022).

* :func:`normalize_phone` – Indonesian numbers to E.164 (``0812-3456-789`` → ``+628123456789``,
  ``62812…`` / ``812…`` → ``+62812…``); other international numbers must start with ``+``;
* :func:`normalize_email` – syntax check (no DNS), lower-cased;
* :func:`get_client_or_404` – org-scoped lookup (404 ``events.client_not_found`` for other organizations);
* :func:`erase_client` – anonymize the client (name → ``Anonymized client``; partner name, phone, email, notes
  cleared; ``erased_at`` set) and the voter names on the share links of the client's events (``Voter N`` per
  event); events, votes, comments and financial records are kept;
* :func:`export_client` – the client's data with their events, votes and comments (data-subject export).
"""

from __future__ import annotations

import re
from typing import Any

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.errors import NotFound, ValidationFailed
from app.core.timeutil import utcnow
from app.db.models.core import User
from app.db.models.event import Client, Event, Scene
from app.db.models.share import Comment, ShareLink, Vote, Voter
from app.db.models.venue import Venue

ANONYMIZED_NAME = "Anonymized client"
_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_PHONE_CHARS_RE = re.compile(r"[\s\-.()/]")


def normalize_phone(raw: str | None) -> str | None:
    """E.164 phone number or ``None`` for empty input; 422 ``events.invalid_phone`` otherwise.

    Indonesian formats: ``08…`` → ``+628…``, ``628…`` / ``0062…`` → ``+628…``, ``8…`` (9–12 digits) → ``+628…``.
    """
    if raw is None:
        return None
    text = _PHONE_CHARS_RE.sub("", str(raw).strip())
    if not text:
        return None
    invalid = ValidationFailed("events.invalid_phone", details={"field": "phone"})
    if text.startswith("00"):
        text = "+" + text[2:]
    if text.startswith("+"):
        digits = text[1:]
    elif not text.isdigit():
        raise invalid
    elif text.startswith("0"):
        digits = "62" + text[1:]  # national trunk prefix
    elif text.startswith("62"):
        digits = text
    elif text.startswith("8") and 9 <= len(text) <= 12:
        digits = "62" + text  # mobile number without the trunk zero
    else:
        raise invalid
    if not digits.isdigit():
        raise invalid
    if digits.startswith("620"):  # "+62 0812…": trunk zero kept after the country code
        digits = "62" + digits[3:]
    phone = "+" + digits
    if not _E164_RE.match(phone):
        raise invalid
    if phone.startswith("+62") and not 10 <= len(phone) <= 16:  # +62 and 7..13 national digits
        raise invalid
    return phone


def normalize_email(raw: str | None) -> str | None:
    """Lower-cased email address or ``None`` for empty input; 422 ``events.invalid_email`` otherwise."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        result = validate_email(text, check_deliverability=False)
    except EmailNotValidError:
        raise ValidationFailed("events.invalid_email", details={"field": "email"}) from None
    return result.normalized.lower()


def clean_text(raw: str | None) -> str | None:
    """Stripped text or ``None`` when empty."""
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def get_client_or_404(db: Session, ctx: OrgContext, client_id: str, *, include_deleted: bool = False) -> Client:
    """The organization's client (404 ``events.client_not_found`` for missing / deleted / other orgs')."""
    client = db.get(Client, client_id) if isinstance(client_id, str) else None
    if client is None or client.org_id != ctx.org.id or (client.deleted_at is not None and not include_deleted):
        raise NotFound("events.client_not_found")
    return client


def _client_event_ids(db: Session, client: Client) -> list[str]:
    return list(db.scalars(select(Event.id).where(Event.client_id == client.id)).all())


def erase_client(db: Session, client: Client) -> dict[str, int]:
    """Anonymize *client* and the voters of its events' share links (the caller audits and commits).

    Returns ``{"events": n, "voters_anonymized": m}``. Running it again re-anonymizes voters who registered
    after the first erasure.
    """
    client.name = ANONYMIZED_NAME
    client.partner_name = None
    client.phone = None
    client.email = None
    client.notes = None
    if client.erased_at is None:
        client.erased_at = utcnow()
    event_ids = _client_event_ids(db, client)
    renamed = 0
    if event_ids:
        voters = db.scalars(
            select(Voter)
            .join(ShareLink, ShareLink.id == Voter.share_link_id)
            .where(ShareLink.event_id.in_(event_ids))
            .order_by(ShareLink.event_id, Voter.created_at, Voter.id)
        ).all()
        counters: dict[str, int] = {}
        for voter in voters:
            event_id = voter.share_link.event_id
            counters[event_id] = counters.get(event_id, 0) + 1
            new_name = f"Voter {counters[event_id]}"
            if voter.name != new_name:
                voter.name = new_name
            renamed += 1
    db.flush()
    return {"events": len(event_ids), "voters_anonymized": renamed}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def export_client(db: Session, client: Client) -> dict[str, Any]:
    """Data-subject export: ``{exported_at, client, events, votes, comments}`` (JSON-compatible)."""
    events = db.scalars(
        select(Event).where(Event.client_id == client.id).order_by(Event.event_date, Event.created_at)
    ).all()
    event_ids = [e.id for e in events]
    venue_names = {
        v.id: v.name
        for v in db.scalars(select(Venue).where(Venue.id.in_({e.venue_id for e in events}))).all()
    } if events else {}
    scene_labels: dict[str, str] = {}
    votes_out: list[dict[str, Any]] = []
    comments_out: list[dict[str, Any]] = []
    if event_ids:
        scene_labels = {
            s.id: s.label for s in db.scalars(select(Scene).where(Scene.event_id.in_(event_ids))).all()
        }
        voters = {
            v.id: v
            for v in db.scalars(
                select(Voter)
                .join(ShareLink, ShareLink.id == Voter.share_link_id)
                .where(ShareLink.event_id.in_(event_ids))
            ).all()
        }
        for vote in db.scalars(
            select(Vote).where(Vote.event_id.in_(event_ids)).order_by(Vote.event_id, Vote.created_at)
        ).all():
            voter = voters.get(vote.voter_id)
            votes_out.append(
                {
                    "event_id": vote.event_id,
                    "scene_id": vote.scene_id,
                    "scene_label": scene_labels.get(vote.scene_id),
                    "voter_name": voter.name if voter is not None else None,
                    "voter_role": voter.role if voter is not None else None,
                    "preferred": bool(vote.preferred),
                    "rating": vote.rating,
                    "created_at": _iso(vote.created_at),
                }
            )
        comments = db.scalars(
            select(Comment).where(Comment.event_id.in_(event_ids)).order_by(Comment.event_id, Comment.created_at)
        ).all()
        user_ids = {c.user_id for c in comments if c.user_id}
        users = (
            {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
            if user_ids
            else {}
        )
        for comment in comments:
            if comment.author_type == "voter":
                voter = voters.get(comment.voter_id or "")
                author = voter.name if voter is not None else None
            else:
                author = users.get(comment.user_id or "")
            comments_out.append(
                {
                    "id": comment.id,
                    "event_id": comment.event_id,
                    "scene_id": comment.scene_id,
                    "scene_label": scene_labels.get(comment.scene_id or ""),
                    "parent_id": comment.parent_id,
                    "author_type": comment.author_type,
                    "author_name": author,
                    "body": comment.body,
                    "is_change_request": bool(comment.is_change_request),
                    "status": comment.status,
                    "created_at": _iso(comment.created_at),
                }
            )
    return {
        "exported_at": _iso(utcnow()),
        "client": {
            "id": client.id,
            "name": client.name,
            "partner_name": client.partner_name,
            "phone": client.phone,
            "email": client.email,
            "notes": client.notes,
            "locale": client.locale,
            "consent_pdp_at": _iso(client.consent_pdp_at),
            "erased_at": _iso(client.erased_at),
            "created_at": _iso(client.created_at),
            "updated_at": _iso(client.updated_at),
        },
        "events": [
            {
                "id": e.id,
                "name": e.name,
                "event_type": e.event_type,
                "event_date": e.event_date.isoformat(),
                "start_time": e.start_time,
                "guest_count": e.guest_count,
                "status": e.status,
                "venue_id": e.venue_id,
                "venue_name": venue_names.get(e.venue_id),
                "notes": e.notes,
                "deleted": e.deleted_at is not None,
                "created_at": _iso(e.created_at),
            }
            for e in events
        ],
        "votes": votes_out,
        "comments": comments_out,
    }


__all__ = [
    "ANONYMIZED_NAME",
    "clean_text",
    "erase_client",
    "export_client",
    "get_client_or_404",
    "normalize_email",
    "normalize_phone",
]
