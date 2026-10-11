"""Comments pinned on image spots, replies, change requests and the vendor inbox (DV-FR-51/52).

Targets (public ``POST /comments``): ``image_id`` = an area preview of a visible option (the option and the
photo are derived from it), ``photo_id`` = an original photo of the event's venue, optionally pinned at
``x``,``y`` (normalized 0..1), and/or ``scene_id``. ``version_number`` is the option's current version.

Threads are one level deep: a reply to a reply is attached to the thread root, and replies inherit the
root's option / image / photo (they cannot be pinned elsewhere). A voter's reply re-opens a resolved or
converted thread so that it shows up in the vendor inbox again.

Change requests (DV-FR-52): ``is_change_request`` (client) or ``POST /comments/{id}/convert`` (vendor) creates
a new scene version (``source="change_request"``, linked to the comment and the voter; message
"Change request: …" in the requester's language). Versions are never deleted, so the history is kept.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.deps import OrgContext, Pagination, ShareContext
from app.core.enums import CommentStatus, VersionSource, VoterRole
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.i18n import t
from app.core.ids import new_id
from app.core.timeutil import ensure_utc
from app.db.models.core import Organization, User
from app.db.models.event import Event, Scene, SceneVersion
from app.db.models.share import Comment, ShareLink, Voter
from app.schemas.share import (
    CommentAuthorOut,
    CommentCreate,
    CommentStatusUpdate,
    InboxEventOut,
    InboxItemOut,
    InboxSceneOut,
    PublicCommentOut,
    PublicCommentThreadOut,
    VendorCommentAuthorOut,
    VendorCommentOut,
    VendorCommentThreadOut,
)
from app.services.share.common import excerpt
from app.services.share.view import ShareView, build_share_view, visible_scenes
from app.services.versioning import create_version

VENDOR_ROLE = "vendor"


# ---------------------------------------------------------------------------------------------
# authors & output
# ---------------------------------------------------------------------------------------------
@dataclass
class _Authors:
    voters: dict[str, Voter]
    users: dict[str, User]
    link_labels: dict[str, str | None]
    org_name: str
    version_numbers: dict[str, int]
    scene_labels: dict[str, str]


def _load_authors(db: Session, comments: Sequence[Comment], org_id: str, *, vendor: bool) -> _Authors:
    voter_ids = {c.voter_id for c in comments if c.voter_id}
    user_ids = {c.user_id for c in comments if c.user_id}
    version_ids = {c.created_version_id for c in comments if c.created_version_id}
    voters = {v.id: v for v in db.scalars(select(Voter).where(Voter.id.in_(voter_ids))).all()} if voter_ids else {}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
    versions = (
        dict(db.execute(select(SceneVersion.id, SceneVersion.number).where(SceneVersion.id.in_(version_ids))).all())
        if version_ids
        else {}
    )
    link_labels: dict[str, str | None] = {}
    scene_labels: dict[str, str] = {}
    if vendor:
        link_ids = {v.share_link_id for v in voters.values()}
        if link_ids:
            link_labels = dict(
                db.execute(select(ShareLink.id, ShareLink.label).where(ShareLink.id.in_(link_ids))).all()
            )
        scene_ids = {c.scene_id for c in comments if c.scene_id}
        if scene_ids:
            scene_labels = dict(db.execute(select(Scene.id, Scene.label).where(Scene.id.in_(scene_ids))).all())
    org_name = db.scalar(select(Organization.name).where(Organization.id == org_id)) or ""
    return _Authors(voters, users, link_labels, org_name, {k: int(v) for k, v in versions.items()}, scene_labels)


def _author_fields(comment: Comment, authors: _Authors) -> dict[str, Any]:
    if comment.author_type == "voter":
        voter = authors.voters.get(comment.voter_id or "")
        role = voter.role if voter is not None and VoterRole.has(voter.role) else VoterRole.other.value
        return {"type": "voter", "name": voter.name if voter is not None else "", "role": role}
    user = authors.users.get(comment.user_id or "")
    name = (user.full_name or "").strip() if user is not None else ""
    return {"type": "user", "name": name or authors.org_name, "role": VENDOR_ROLE}


def _common_fields(comment: Comment, authors: _Authors) -> dict[str, Any]:
    status = comment.status if CommentStatus.has(comment.status) else CommentStatus.open.value
    return {
        "id": comment.id,
        "scene_id": comment.scene_id,
        "image_id": comment.image_id,
        "photo_id": comment.photo_id,
        "version_number": comment.version_number,
        "x": comment.x,
        "y": comment.y,
        "body": comment.body,
        "is_change_request": bool(comment.is_change_request),
        "status": status,
        "parent_id": comment.parent_id,
        "created_version_number": authors.version_numbers.get(comment.created_version_id or ""),
        "created_at": comment.created_at,
        "updated_at": comment.updated_at,
    }


def public_comment_out(comment: Comment, authors: _Authors, voter_id: str | None) -> PublicCommentOut:
    return PublicCommentOut(
        **_common_fields(comment, authors),
        author=CommentAuthorOut(**_author_fields(comment, authors)),
        is_mine=bool(voter_id) and comment.author_type == "voter" and comment.voter_id == voter_id,
    )


def vendor_comment_out(comment: Comment, authors: _Authors) -> VendorCommentOut:
    voter = authors.voters.get(comment.voter_id or "")
    author = VendorCommentAuthorOut(
        **_author_fields(comment, authors),
        voter_id=comment.voter_id,
        user_id=comment.user_id,
        share_link_id=voter.share_link_id if voter is not None else None,
        share_link_label=authors.link_labels.get(voter.share_link_id) if voter is not None else None,
    )
    return VendorCommentOut(
        **_common_fields(comment, authors),
        event_id=comment.event_id,
        scene_label=authors.scene_labels.get(comment.scene_id or ""),
        author=author,
        resolved_by_user_id=comment.resolved_by_user_id,
        created_version_id=comment.created_version_id,
    )


def vendor_comments_out(db: Session, comments: Sequence[Comment], org_id: str) -> list[VendorCommentOut]:
    authors = _load_authors(db, comments, org_id, vendor=True)
    return [vendor_comment_out(c, authors) for c in comments]


# ---------------------------------------------------------------------------------------------
# listing (threads)
# ---------------------------------------------------------------------------------------------
def _visible_clause(scene_ids: Sequence[str]) -> Any:
    if scene_ids:
        return or_(Comment.scene_id.is_(None), Comment.scene_id.in_(list(scene_ids)))
    return Comment.scene_id.is_(None)


def _thread_query(
    event_id: str,
    *,
    visible_scene_ids: Sequence[str] | None,
    scene_id: str | None = None,
    image_id: str | None = None,
    photo_id: str | None = None,
    status: str | None = None,
    change_requests_only: bool = False,
) -> Select[Any]:
    stmt = select(Comment).where(Comment.event_id == event_id, Comment.parent_id.is_(None))
    if visible_scene_ids is not None:
        stmt = stmt.where(_visible_clause(visible_scene_ids))
    if scene_id:
        stmt = stmt.where(Comment.scene_id == scene_id)
    if image_id:
        stmt = stmt.where(Comment.image_id == image_id)
    if photo_id:
        stmt = stmt.where(Comment.photo_id == photo_id)
    if status:
        stmt = stmt.where(Comment.status == status)
    if change_requests_only:
        stmt = stmt.where(Comment.is_change_request.is_(True))
    return stmt


def _load_threads(
    db: Session, stmt: Select[Any], page: Pagination, visible_scene_ids: Sequence[str] | None
) -> tuple[list[Comment], dict[str, list[Comment]], int]:
    total = int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    roots = list(
        db.scalars(stmt.order_by(Comment.created_at.desc(), Comment.id.desc()).limit(page.limit).offset(page.offset))
        .all()
    )
    replies: dict[str, list[Comment]] = {r.id: [] for r in roots}
    if roots:
        reply_stmt = select(Comment).where(Comment.parent_id.in_(list(replies)))
        if visible_scene_ids is not None:
            reply_stmt = reply_stmt.where(_visible_clause(visible_scene_ids))
        for reply in db.scalars(reply_stmt.order_by(Comment.created_at, Comment.id)).all():
            replies.setdefault(reply.parent_id or "", []).append(reply)
    return roots, replies, total


def list_public_threads(
    db: Session,
    share: ShareContext,
    page: Pagination,
    *,
    scene_id: str | None = None,
    image_id: str | None = None,
    photo_id: str | None = None,
) -> dict[str, Any]:
    """Threads (newest first) of the event on visible options (+ general comments), replies oldest first."""
    visible_ids = [s.id for s in visible_scenes(db, share.link)]
    stmt = _thread_query(share.event.id, visible_scene_ids=visible_ids, scene_id=scene_id, image_id=image_id,
                         photo_id=photo_id)
    roots, replies, total = _load_threads(db, stmt, page, visible_ids)
    everything = [*roots, *(r for rs in replies.values() for r in rs)]
    authors = _load_authors(db, everything, share.event.org_id, vendor=False)
    voter_id = share.voter.id if share.voter is not None else None
    items = [
        PublicCommentThreadOut(
            **public_comment_out(root, authors, voter_id).model_dump(),
            replies=[public_comment_out(r, authors, voter_id) for r in replies.get(root.id, [])],
        )
        for root in roots
    ]
    return page.page(items, total)


def list_vendor_threads(
    db: Session,
    event: Event,
    page: Pagination,
    *,
    status: str | None = None,
    scene_id: str | None = None,
    photo_id: str | None = None,
    change_requests_only: bool = False,
) -> dict[str, Any]:
    stmt = _thread_query(event.id, visible_scene_ids=None, scene_id=scene_id, photo_id=photo_id, status=status,
                         change_requests_only=change_requests_only)
    roots, replies, total = _load_threads(db, stmt, page, None)
    everything = [*roots, *(r for rs in replies.values() for r in rs)]
    authors = _load_authors(db, everything, event.org_id, vendor=True)
    items = [
        VendorCommentThreadOut(
            **vendor_comment_out(root, authors).model_dump(),
            replies=[vendor_comment_out(r, authors) for r in replies.get(root.id, [])],
        )
        for root in roots
    ]
    return page.page(items, total)


# ---------------------------------------------------------------------------------------------
# creation
# ---------------------------------------------------------------------------------------------
def _thread_root(db: Session, comment: Comment) -> Comment:
    if comment.parent_id is None:
        return comment
    root = db.get(Comment, comment.parent_id)
    return root if root is not None and root.event_id == comment.event_id else comment


def _comment_visible(comment: Comment, view: ShareView) -> bool:
    return comment.event_id == view.event.id and (comment.scene_id is None or view.scene(comment.scene_id) is not None)


def change_request_message(body: str, locale: str | None) -> str:
    """Version message ``"Change request: <excerpt>"`` (localized)."""
    return t("share.change_request_version", locale, text=excerpt(body))


def _create_change_request_version(
    db: Session, scene: Scene, comment: Comment, *, locale: str | None, user_id: str | None = None
) -> SceneVersion:
    version = create_version(
        db,
        scene,
        message=change_request_message(comment.body, locale),
        source=VersionSource.change_request,
        user_id=user_id,
        voter_id=comment.voter_id,
        comment_id=comment.id,
    )
    comment.created_version_id = version.id
    return version


def _reopen_thread(root: Comment) -> None:
    if root.status in (CommentStatus.resolved.value, CommentStatus.converted.value):
        root.status = CommentStatus.open.value
        root.resolved_by_user_id = None


def create_public_comment(db: Session, share: ShareContext, voter: Voter, body: CommentCreate) -> Comment:
    """Create a voter's comment / reply / change request (see module docs). Commits."""
    view = build_share_view(db, share.link, share.event)
    given = body.model_fields_set
    root: Comment | None = None
    scene: Scene | None = None
    image_id: str | None = None
    photo_id: str | None = None
    x = y = None

    if body.parent_id:
        parent = db.get(Comment, body.parent_id)
        if parent is None or not _comment_visible(parent, view):
            raise NotFound("share.comment_not_found")
        root = _thread_root(db, parent)
        if not _comment_visible(root, view):
            raise NotFound("share.comment_not_found")
        if body.x is not None or body.y is not None:
            raise ValidationFailed("share.invalid_reply")
        for name in ("scene_id", "image_id", "photo_id"):
            value = getattr(body, name)
            if name in given and value is not None and value != getattr(root, name):
                raise ValidationFailed("share.invalid_reply")
        scene = view.scene(root.scene_id)
        image_id, photo_id = root.image_id, root.photo_id
    else:
        if body.scene_id is not None:
            scene = view.scene(body.scene_id)
            if scene is None:
                raise NotFound("share.scene_not_found")
        if body.image_id is not None:
            locations = view.image_locations(body.image_id)
            if scene is not None:
                locations = [loc for loc in locations if loc[0] == scene.id]
            if not locations:
                raise NotFound("share.image_not_found")
            scene = scene or view.scene(locations[0][0])
            image_id, photo_id = body.image_id, locations[0][1]
        elif body.photo_id is not None:
            if view.photo(body.photo_id) is None:
                raise NotFound("share.photo_not_found")
            photo_id = body.photo_id
        x, y = body.x, body.y

    if body.is_change_request and scene is None:
        raise ValidationFailed("share.change_request_needs_scene")

    comment = Comment(
        id=new_id(),
        event_id=share.event.id,
        scene_id=scene.id if scene is not None else None,
        image_id=image_id,
        photo_id=photo_id,
        version_number=int(scene.current_version_number or 0) if scene is not None else None,
        x=x,
        y=y,
        body=body.body,
        author_type="voter",
        voter_id=voter.id,
        parent_id=root.id if root is not None else None,
        is_change_request=bool(body.is_change_request),
        status=CommentStatus.open.value,
    )
    db.add(comment)
    db.flush()
    if comment.is_change_request and scene is not None:
        _create_change_request_version(db, scene, comment, locale=share.locale)
    if root is not None:
        _reopen_thread(root)
    db.commit()
    return comment


def public_comment_response(db: Session, share: ShareContext, comment: Comment) -> PublicCommentOut:
    authors = _load_authors(db, [comment], share.event.org_id, vendor=False)
    return public_comment_out(comment, authors, share.voter.id if share.voter is not None else None)


# ---------------------------------------------------------------------------------------------
# vendor side
# ---------------------------------------------------------------------------------------------
def get_comment_or_404(db: Session, ctx: OrgContext, comment_id: str) -> tuple[Comment, Event]:
    """A comment of a non-deleted event of the context organization (404 ``share.comment_not_found``)."""
    row = db.execute(
        select(Comment, Event).join(Event, Event.id == Comment.event_id).where(Comment.id == comment_id)
    ).first()
    if row is None:
        raise NotFound("share.comment_not_found")
    comment, event = row
    if event.org_id != ctx.org.id or event.deleted_at is not None:
        raise NotFound("share.comment_not_found")
    return comment, event


def create_vendor_reply(db: Session, ctx: OrgContext, comment: Comment, body: str) -> Comment:
    """Reply of a team member (``author_type="user"``) in the comment's thread. Commits."""
    root = _thread_root(db, comment)
    scene = db.get(Scene, root.scene_id) if root.scene_id else None
    live_scene = scene is not None and scene.deleted_at is None
    version_number = int(scene.current_version_number or 0) if live_scene else root.version_number
    reply = Comment(
        id=new_id(),
        event_id=root.event_id,
        scene_id=root.scene_id,
        image_id=root.image_id,
        photo_id=root.photo_id,
        version_number=version_number,
        body=body,
        author_type="user",
        user_id=ctx.user.id,
        parent_id=root.id,
        is_change_request=False,
        status=CommentStatus.open.value,
    )
    db.add(reply)
    db.commit()
    return reply


def set_comment_status(db: Session, ctx: OrgContext, comment: Comment, body: CommentStatusUpdate) -> Comment:
    """``open`` | ``resolved`` (``resolved_by_user_id`` recorded). Commits."""
    if comment.status != body.status:
        comment.status = body.status
        comment.resolved_by_user_id = ctx.user.id if body.status == CommentStatus.resolved.value else None
        db.commit()
    return comment


def convert_comment(db: Session, ctx: OrgContext, comment: Comment) -> SceneVersion:
    """Regular comment → change request → new scene version; status ``converted``. Commits.

    409 ``share.already_change_request`` (also when two conversions race), 422
    ``share.change_request_needs_scene`` for comments without an option, 404 ``scene.not_found`` when the
    option was deleted.
    """
    if comment.is_change_request:
        raise Conflict("share.already_change_request")
    if not comment.scene_id:
        raise ValidationFailed("share.change_request_needs_scene")
    scene = db.get(Scene, comment.scene_id)
    if scene is None or scene.deleted_at is not None or scene.event_id != comment.event_id:
        raise NotFound("scene.not_found")
    claimed = db.execute(
        update(Comment)
        .where(Comment.id == comment.id, Comment.is_change_request.is_(False))
        .values(is_change_request=True, status=CommentStatus.converted.value)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise Conflict("share.already_change_request")
    comment.is_change_request = True
    comment.status = CommentStatus.converted.value
    comment.resolved_by_user_id = None
    version = _create_change_request_version(db, scene, comment, locale=ctx.locale, user_id=ctx.user.id)
    db.commit()
    return version


def inbox(
    db: Session, ctx: OrgContext, page: Pagination, *, change_requests_only: bool = False, event_id: str | None = None
) -> dict[str, Any]:
    """Open threads (comments and change requests) of the organization's events, latest activity first."""
    events = select(Event.id).where(Event.org_id == ctx.org.id, Event.deleted_at.is_(None))
    if event_id:
        events = events.where(Event.id == event_id)
    live_scenes = select(Scene.id).where(Scene.event_id.in_(events), Scene.deleted_at.is_(None))
    thread_id = func.coalesce(Comment.parent_id, Comment.id)
    activity = (
        select(
            thread_id.label("thread_id"),
            func.max(Comment.created_at).label("last_at"),
            func.count(Comment.id).label("messages"),
        )
        .where(Comment.event_id.in_(events))
        .group_by(thread_id)
        .subquery()
    )
    stmt = (
        select(Comment, activity.c.last_at, activity.c.messages)
        .join(activity, activity.c.thread_id == Comment.id)
        .where(
            Comment.parent_id.is_(None),
            Comment.status == CommentStatus.open.value,
            Comment.event_id.in_(events),
            or_(Comment.scene_id.is_(None), Comment.scene_id.in_(live_scenes)),
        )
    )
    if change_requests_only:
        stmt = stmt.where(Comment.is_change_request.is_(True))
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.execute(
        stmt.order_by(activity.c.last_at.desc(), Comment.created_at.desc(), Comment.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    comments = [row[0] for row in rows]
    authors = _load_authors(db, comments, ctx.org.id, vendor=True)
    event_ids = {c.event_id for c in comments}
    scene_ids = {c.scene_id for c in comments if c.scene_id}
    event_rows = {e.id: e for e in db.scalars(select(Event).where(Event.id.in_(event_ids))).all()} if event_ids else {}
    scene_rows = {s.id: s for s in db.scalars(select(Scene).where(Scene.id.in_(scene_ids))).all()} if scene_ids else {}
    items = []
    for comment, last_at, messages in rows:
        event = event_rows[comment.event_id]
        scene = scene_rows.get(comment.scene_id or "")
        items.append(
            InboxItemOut(
                comment=vendor_comment_out(comment, authors),
                event=InboxEventOut(id=event.id, name=event.name, event_date=event.event_date),
                scene=InboxSceneOut(id=scene.id, label=scene.label, name=scene.name or "") if scene else None,
                reply_count=max(0, int(messages or 1) - 1),
                last_activity_at=_as_datetime(last_at, comment.created_at),
            )
        )
    return page.page(items, total)


def _as_datetime(value: Any, fallback: datetime) -> datetime:
    """``max(created_at)`` as an aware UTC datetime (also when a driver returns text)."""
    if isinstance(value, datetime):
        return ensure_utc(value) or fallback
    if isinstance(value, str) and value:
        try:
            return ensure_utc(datetime.fromisoformat(value)) or fallback
        except ValueError:
            return fallback
    return fallback


__all__ = [
    "change_request_message",
    "convert_comment",
    "create_public_comment",
    "create_vendor_reply",
    "get_comment_or_404",
    "inbox",
    "list_public_threads",
    "list_vendor_threads",
    "public_comment_out",
    "public_comment_response",
    "set_comment_status",
    "vendor_comment_out",
    "vendor_comments_out",
]
