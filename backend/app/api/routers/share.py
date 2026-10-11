"""Client share & collaboration (B7; DV-FR-51/52/53/54/94) – ARCHITECTURE §3 "B7 Share & collaboration".

Vendor (login, ``X-Org-Id``):

* ``POST|GET /events/{id}/share-links``, ``GET|PATCH|DELETE /share-links/{id}``, ``GET /share-links/{id}/qr.png``
  (``share.manage``; create / revoke audited)
* ``GET /events/{id}/comments`` and ``GET /events/{id}/votes/summary`` (``event.read``)
* ``POST /comments/{id}/replies``, ``PATCH /comments/{id}``, ``POST /comments/{id}/convert``, ``GET /inbox``
  (``comment.respond``)

Public (no login; ``/public/share/{token}``; rate-limited per IP + token; unknown / revoked → 404
``share.not_found``, expired → 410 ``share.expired``; PIN links need ``X-Share-Session``; voters are identified
by ``X-Voter-Token``): the share page, ``/unlock``, ``/voters``, ``/me``, ``/votes``, ``/votes/summary``,
``/comments``, ``/favorites``, ``/proposal``.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import (
    SHARE_SESSION_TTL_SEC,
    OrgContext,
    Pagination,
    ShareContext,
    get_db,
    get_share_ctx,
    get_share_ctx_locked,
    pagination,
    require,
)
from app.core.errors import Conflict, Unauthorized
from app.db.models.share import ShareLink
from app.files import content_disposition
from app.schemas.common import ErrorOut, OkOut, Page
from app.schemas.share import (
    CommentConvertOut,
    CommentCreate,
    CommentStatusUpdate,
    FavoriteCreate,
    FavoriteOut,
    FavoritesBoardOut,
    InboxItemOut,
    MyVotesOut,
    PublicCommentOut,
    PublicCommentThreadOut,
    ReplyCreate,
    SceneVersionBriefOut,
    ShareLinkCreate,
    ShareLinkOut,
    ShareLinkUpdate,
    ShareOut,
    SharePinRequiredDetails,
    ShareProposalOut,
    UnlockIn,
    UnlockOut,
    VendorCommentOut,
    VendorCommentThreadOut,
    VendorVoteSummaryOut,
    VoteIn,
    VoterCreate,
    VoterCreateOut,
    VoterMeOut,
    VoterUpdate,
    VoteResultOut,
    VoteSummaryOut,
)
from app.services.access import get_event_or_404
from app.services.share import comments as comment_service
from app.services.share import favorites as favorite_service
from app.services.share import links as link_service
from app.services.share import votes as vote_service
from app.services.share.common import UrlSigner
from app.services.share.pins import unlock
from app.services.share.proposal import shared_proposal
from app.services.share.view import build_share_page, touch_access, vendor_out, voter_out
from app.services.share.voters import register_voter, update_voter, voter_me

router = APIRouter(tags=["share"])

PUBLIC = "/public/share/{token}"
_PUBLIC_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorOut, "description": "PIN session missing/stale (`share.pin_required` / "
                                            "`share.session_invalid`) or voter required (`share.voter_required`)"},
    403: {"model": ErrorOut, "description": "The link does not allow this (`share.permission_denied`)"},
    404: {"model": ErrorOut, "description": "Unknown or revoked link (`share.not_found`) or an option, image, "
                                            "photo or comment that is not visible through it"},
    410: {"model": ErrorOut, "description": "Expired link (`share.expired`)"},
    429: {"model": ErrorOut, "description": "Rate limited (`rate_limited`) or PIN entry locked (`share.pin_locked`)"},
}

ShareManager = Annotated[OrgContext, Depends(require("share.manage"))]
EventReader = Annotated[OrgContext, Depends(require("event.read"))]
Responder = Annotated[OrgContext, Depends(require("comment.respond"))]
Db = Annotated[Session, Depends(get_db)]
Share = Annotated[ShareContext, Depends(get_share_ctx)]
SharePage = Annotated[Pagination, Depends(pagination)]


# =============================================================================================
# vendor: share links
# =============================================================================================
@router.post("/events/{event_id}/share-links", response_model=ShareLinkOut, status_code=status.HTTP_201_CREATED)
def create_share_link(event_id: str, body: ShareLinkCreate, ctx: ShareManager, db: Db) -> ShareLinkOut:
    """Create a login-free client link for the event (token ≥ 43 url-safe chars; audited)."""
    event = get_event_or_404(ctx, event_id)
    link = link_service.create_link(db, ctx, event, body)
    return link_service.link_out(link, 0)


@router.get("/events/{event_id}/share-links", response_model=Page[ShareLinkOut])
def list_share_links(
    event_id: str,
    ctx: ShareManager,
    db: Db,
    page: SharePage,
    status_filter: Annotated[
        Literal["active", "expired", "revoked"] | None, Query(alias="status", description="Filter by link status")
    ] = None,
) -> dict[str, Any]:
    """Share links of the event (newest first) with status, access statistics and voter counts."""
    event = get_event_or_404(ctx, event_id)
    stmt = link_service.event_links_query(event.id, status_filter)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    links = list(
        db.scalars(stmt.order_by(ShareLink.created_at.desc(), ShareLink.id.desc()).limit(page.limit)
                   .offset(page.offset)).all()
    )
    return page.page(link_service.links_out(db, links), total)


@router.get("/share-links/{link_id}", response_model=ShareLinkOut)
def get_share_link(link_id: str, ctx: ShareManager, db: Db) -> ShareLinkOut:
    """One share link."""
    link = link_service.get_link_or_404(db, ctx, link_id)
    return link_service.links_out(db, [link])[0]


@router.patch("/share-links/{link_id}", response_model=ShareLinkOut)
def update_share_link(link_id: str, body: ShareLinkUpdate, ctx: ShareManager, db: Db) -> ShareLinkOut:
    """Change label, expiry, permissions, options, default language, set/clear the PIN (`pin: null`) or revoke
    (`revoked: true`, audited). A revoked link cannot be changed any more (409 `share.link_revoked`)."""
    link = link_service.get_link_or_404(db, ctx, link_id)
    event = get_event_or_404(ctx, link.event_id)
    link = link_service.update_link(db, ctx, event, link, body)
    return link_service.links_out(db, [link])[0]


@router.delete("/share-links/{link_id}", response_model=ShareLinkOut)
def revoke_share_link(link_id: str, ctx: ShareManager, db: Db) -> ShareLinkOut:
    """Revoke the link (idempotent, audited): the public page answers 404 `share.not_found` afterwards."""
    link = link_service.get_link_or_404(db, ctx, link_id)
    link = link_service.revoke_link(db, ctx, link)
    return link_service.links_out(db, [link])[0]


@router.get(
    "/share-links/{link_id}/qr.png",
    response_class=Response,
    responses={200: {"description": "QR code (PNG) of the share URL",
                     "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}},
)
def get_share_link_qr(
    link_id: str,
    ctx: ShareManager,
    db: Db,
    size: Annotated[int, Query(ge=128, le=2048, description="Approximate image size in pixels")] = 512,
    download: Annotated[bool, Query(description="Send as an attachment")] = False,
) -> Response:
    """QR code of the share URL (for printing or showing at the venue)."""
    link = link_service.get_link_or_404(db, ctx, link_id)
    if link.revoked_at is not None:
        raise Conflict("share.link_revoked")
    png = link_service.qr_png(link_service.link_url(link), size)
    headers = {"Cache-Control": "private, max-age=3600"}
    if download:
        headers["Content-Disposition"] = content_disposition(f"share-link-{link.id[:8]}.png")
    return Response(content=png, media_type="image/png", headers=headers)


# =============================================================================================
# vendor: comments, votes, inbox
# =============================================================================================
@router.get("/events/{event_id}/comments", response_model=Page[VendorCommentThreadOut])
def list_event_comments(
    event_id: str,
    ctx: EventReader,
    db: Db,
    page: SharePage,
    status_filter: Annotated[
        Literal["open", "resolved", "converted"] | None, Query(alias="status", description="Thread status")
    ] = None,
    scene_id: Annotated[str | None, Query(max_length=64)] = None,
    photo_id: Annotated[str | None, Query(max_length=64)] = None,
    change_requests_only: bool = False,
) -> dict[str, Any]:
    """Comment threads of the event (newest first; replies oldest first), incl. hidden options."""
    event = get_event_or_404(ctx, event_id)
    return comment_service.list_vendor_threads(db, event, page, status=status_filter, scene_id=scene_id,
                                               photo_id=photo_id, change_requests_only=change_requests_only)


@router.post("/comments/{comment_id}/replies", response_model=VendorCommentOut, status_code=status.HTTP_201_CREATED)
def reply_to_comment(comment_id: str, body: ReplyCreate, ctx: Responder, db: Db) -> VendorCommentOut:
    """Reply as the decorator team (the reply joins the comment's thread and spot)."""
    comment, _event = comment_service.get_comment_or_404(db, ctx, comment_id)
    reply = comment_service.create_vendor_reply(db, ctx, comment, body.body)
    return comment_service.vendor_comments_out(db, [reply], ctx.org.id)[0]


@router.patch("/comments/{comment_id}", response_model=VendorCommentOut)
def update_comment_status(comment_id: str, body: CommentStatusUpdate, ctx: Responder, db: Db) -> VendorCommentOut:
    """Mark a comment `resolved` (records who resolved it) or `open` again."""
    comment, _event = comment_service.get_comment_or_404(db, ctx, comment_id)
    comment = comment_service.set_comment_status(db, ctx, comment, body)
    return comment_service.vendor_comments_out(db, [comment], ctx.org.id)[0]


@router.post("/comments/{comment_id}/convert", response_model=CommentConvertOut)
def convert_comment_to_change_request(comment_id: str, ctx: Responder, db: Db) -> CommentConvertOut:
    """Turn a regular comment into a change request: a new option version is created (history kept) and the
    comment status becomes `converted`."""
    comment, _event = comment_service.get_comment_or_404(db, ctx, comment_id)
    version = comment_service.convert_comment(db, ctx, comment)
    out = comment_service.vendor_comments_out(db, [comment], ctx.org.id)[0]
    return CommentConvertOut(comment=out, version=SceneVersionBriefOut.model_validate(version))


@router.get("/events/{event_id}/votes/summary", response_model=VendorVoteSummaryOut)
def get_event_votes_summary(event_id: str, ctx: EventReader, db: Db) -> VendorVoteSummaryOut:
    """Votes per option of the event (all options, with voter and link ids)."""
    event = get_event_or_404(ctx, event_id)
    return vote_service.vendor_summary(db, event.id)


@router.get("/inbox", response_model=Page[InboxItemOut])
def get_inbox(
    ctx: Responder,
    db: Db,
    page: SharePage,
    change_requests_only: bool = False,
    event_id: Annotated[str | None, Query(max_length=64)] = None,
) -> dict[str, Any]:
    """Open client comments and change requests across the organization's events (latest activity first)."""
    return comment_service.inbox(db, ctx, page, change_requests_only=change_requests_only, event_id=event_id)


# =============================================================================================
# public share page
# =============================================================================================
@router.get(PUBLIC, response_model=ShareOut, responses=_PUBLIC_ERRORS)
def get_public_share(
    request: Request,
    response: Response,
    share: Annotated[ShareContext, Depends(get_share_ctx_locked)],
    db: Db,
) -> ShareOut:
    """The client share page: vendor, event card, visible options with their areas (original photo + labeled
    AI preview), permissions and the current voter.

    A PIN-protected link without a valid `X-Share-Session` answers 401 `share.pin_required` (none sent) or
    `share.session_invalid` (stale) whose `details` carry only `{vendor, pin_required, locale}`.
    """
    if share.pin_required and not share.unlocked:
        sent_session = bool((request.headers.get("x-share-session") or "").strip())
        details = SharePinRequiredDetails(vendor=vendor_out(share.org, UrlSigner()), pin_required=True,
                                          locale=share.locale)
        raise Unauthorized(
            "share.session_invalid" if sent_session else "share.pin_required",
            details=details.model_dump(mode="json"),
            headers={"WWW-Authenticate": "ShareSession"},
        )
    page = build_share_page(db, share)
    touch_access(db, share)
    response.headers["Cache-Control"] = "no-store"
    return page


@router.post(f"{PUBLIC}/unlock", response_model=UnlockOut, responses=_PUBLIC_ERRORS)
def unlock_public_share(
    body: UnlockIn, share: Annotated[ShareContext, Depends(get_share_ctx_locked)], db: Db
) -> UnlockOut:
    """Exchange the PIN for a 12-hour `X-Share-Session`. Wrong PIN → 401 `share.pin_invalid`
    (`details.attempts_left`); 5 failures lock PIN entry for 15 minutes → 429 `share.pin_locked` (+ Retry-After)."""
    session, expires_at = unlock(db, share, body.pin)
    return UnlockOut(share_session=session, expires_at=expires_at, expires_in=SHARE_SESSION_TTL_SEC)


# ---------------------------------------------------------------------------------------------
# voters
# ---------------------------------------------------------------------------------------------
@router.post(f"{PUBLIC}/voters", response_model=VoterCreateOut, status_code=status.HTTP_201_CREATED,
             responses=_PUBLIC_ERRORS)
def register_share_voter(body: VoterCreate, share: Share, db: Db) -> VoterCreateOut:
    """Join as a named voter (couple, parent, …). The voter token is returned once – send it as
    `X-Voter-Token`. At most 50 voters per link (409 `share.too_many_voters`)."""
    voter, token = register_voter(db, share, name=body.name, role=str(body.role))
    return VoterCreateOut(voter=voter_out(voter), voter_token=token)


@router.get(f"{PUBLIC}/me", response_model=VoterMeOut, responses=_PUBLIC_ERRORS)
def get_share_voter_me(share: Share, db: Db) -> VoterMeOut:
    """The current voter with their votes and favorite image ids (401 `share.voter_required` without one)."""
    voter = share.require_voter()
    return voter_me(db, share, voter)


@router.patch(f"{PUBLIC}/me", response_model=VoterMeOut, responses=_PUBLIC_ERRORS)
def update_share_voter_me(body: VoterUpdate, share: Share, db: Db) -> VoterMeOut:
    """Rename the current voter (or change the role)."""
    voter = share.require_voter()
    update_voter(db, voter, body)
    return voter_me(db, share, voter)


# ---------------------------------------------------------------------------------------------
# votes
# ---------------------------------------------------------------------------------------------
@router.put(f"{PUBLIC}/votes", response_model=VoteResultOut, responses=_PUBLIC_ERRORS)
def put_share_vote(body: VoteIn, share: Share, db: Db) -> VoteResultOut:
    """Upsert the voter's vote on an option (`preferred` and/or `rating` 1–5; `rating: null` clears it).
    `preferred: true` moves the voter's single preferred vote to this option."""
    share.require("vote")
    voter = share.require_voter()
    return vote_service.put_vote(db, share, voter, body)


@router.delete(f"{PUBLIC}/votes/{{scene_id}}", response_model=MyVotesOut, responses=_PUBLIC_ERRORS)
def delete_share_vote(scene_id: str, share: Share, db: Db) -> MyVotesOut:
    """Withdraw the voter's vote on an option (idempotent)."""
    share.require("vote")
    voter = share.require_voter()
    return MyVotesOut(votes=vote_service.delete_vote(db, share, voter, scene_id))


@router.get(f"{PUBLIC}/votes/summary", response_model=VoteSummaryOut, responses=_PUBLIC_ERRORS)
def get_share_votes_summary(share: Share, db: Db) -> VoteSummaryOut:
    """Vote summary of the visible options (every voter of the event; names and roles only)."""
    share.require("vote")
    return vote_service.public_summary(db, share)


# ---------------------------------------------------------------------------------------------
# comments
# ---------------------------------------------------------------------------------------------
@router.get(f"{PUBLIC}/comments", response_model=Page[PublicCommentThreadOut], responses=_PUBLIC_ERRORS)
def list_share_comments(
    share: Share,
    db: Db,
    page: SharePage,
    scene_id: Annotated[str | None, Query(max_length=64)] = None,
    image_id: Annotated[str | None, Query(max_length=64)] = None,
    photo_id: Annotated[str | None, Query(max_length=64)] = None,
) -> dict[str, Any]:
    """Comment threads on the visible options (newest first, replies oldest first); authors as display name
    and role only."""
    share.require("comment")
    share.require_voter()
    return comment_service.list_public_threads(db, share, page, scene_id=scene_id, image_id=image_id,
                                               photo_id=photo_id)


@router.post(f"{PUBLIC}/comments", response_model=PublicCommentOut, status_code=status.HTTP_201_CREATED,
             responses=_PUBLIC_ERRORS)
def create_share_comment(body: CommentCreate, share: Share, db: Db) -> PublicCommentOut:
    """Comment on an option, an area preview image (`image_id`) or an original venue photo (`photo_id`),
    optionally pinned at `x`,`y` (0..1). `is_change_request: true` creates a new version of the option."""
    share.require("comment")
    voter = share.require_voter()
    comment = comment_service.create_public_comment(db, share, voter, body)
    return comment_service.public_comment_response(db, share, comment)


# ---------------------------------------------------------------------------------------------
# favorites
# ---------------------------------------------------------------------------------------------
@router.get(f"{PUBLIC}/favorites", response_model=FavoritesBoardOut, responses=_PUBLIC_ERRORS)
def list_share_favorites(share: Share, db: Db) -> FavoritesBoardOut:
    """The voter's favorites board grouped by option, then area."""
    share.require("favorite")
    voter = share.require_voter()
    return favorite_service.favorites_board(db, share, voter)


@router.post(
    f"{PUBLIC}/favorites",
    response_model=FavoriteOut,
    status_code=status.HTTP_201_CREATED,
    responses={**_PUBLIC_ERRORS, 200: {"model": FavoriteOut, "description": "Already a favorite (note updated)"}},
)
def add_share_favorite(body: FavoriteCreate, response: Response, share: Share, db: Db) -> FavoriteOut:
    """Mark a visible area preview as favorite (201; 200 when it already was – the note is replaced)."""
    share.require("favorite")
    voter = share.require_voter()
    favorite, created = favorite_service.add_favorite(db, share, voter, body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return favorite


@router.delete(f"{PUBLIC}/favorites/{{image_id}}", response_model=OkOut, responses=_PUBLIC_ERRORS)
def remove_share_favorite(image_id: str, share: Share, db: Db) -> OkOut:
    """Remove a favorite (idempotent)."""
    share.require("favorite")
    voter = share.require_voter()
    favorite_service.remove_favorite(db, voter, image_id)
    return OkOut()


# ---------------------------------------------------------------------------------------------
# proposal
# ---------------------------------------------------------------------------------------------
@router.get(f"{PUBLIC}/proposal", response_model=ShareProposalOut, responses=_PUBLIC_ERRORS)
def get_share_proposal(share: Share, db: Db) -> ShareProposalOut:
    """The proposal shared with the client (404 `share.no_proposal` until a ready proposal is shared)."""
    share.require("view_proposal")
    return shared_proposal(db, share.link)


__all__ = ["router"]
