"""Request / response models of the client share package (B7, ARCHITECTURE §3 "B7 Share & collaboration").

Vendor side: share-link management, comment moderation (replies, status, convert to change request), vote
summary and inbox. Public side (``/public/share/{token}``, no login): the share page, PIN unlock, voters,
votes, comments pinned on image spots, favorites board and the shared proposal.

Public models never carry storage keys, voter/user ids of other people, tokens (except the voter token
returned once by ``POST /voters``) or client personal data beyond the event card.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, model_validator

from app.core.enums import CommentStatus, GenerationMode, SceneStatus, VersionSource, VoterRole
from app.schemas.common import APIModel, InputModel, LocaleStr
from app.services.share.common import (
    MAX_LINK_DAYS,
    clean_multiline,
    clean_optional_line,
    clean_optional_text,
    clean_single_line,
)

# ---------------------------------------------------------------------------------------------
# field types
# ---------------------------------------------------------------------------------------------
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=64)]
PinStr = Annotated[
    str,
    StringConstraints(pattern=r"^[0-9]{4,8}$"),
    Field(description="4–8 digits", examples=["2468"]),
]
# Constraints sit on the ``str`` branch: a blank string is cleaned to ``None`` first (``Field(max_length)`` on the
# whole ``str | None`` would be applied to ``None`` and crash).
LinkLabel = Annotated[Annotated[str, StringConstraints(max_length=200)] | None, BeforeValidator(clean_optional_line)]
VoterName = Annotated[
    str,
    BeforeValidator(clean_single_line),
    StringConstraints(min_length=1, max_length=80),
    Field(description="Display name (trimmed, 1–80 characters)", examples=["Ibu Sari"]),
]
CommentBody = Annotated[
    str,
    BeforeValidator(clean_multiline),
    StringConstraints(min_length=1, max_length=2000),
    Field(description="1–2000 characters (trimmed, control characters removed)"),
]
FavoriteNote = Annotated[Annotated[str, StringConstraints(max_length=500)] | None, BeforeValidator(clean_optional_text)]
UnitFloat = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]

LinkStatus = Literal["active", "expired", "revoked"]


# ---------------------------------------------------------------------------------------------
# share links (vendor)
# ---------------------------------------------------------------------------------------------
class SharePermissions(BaseModel):
    """What a share link allows (all ``True`` by default)."""

    vote: bool = True
    comment: bool = True
    favorite: bool = True
    view_proposal: bool = True
    view_ar: bool = True


class SharePermissionsIn(SharePermissions):
    model_config = {"extra": "forbid"}


class SharePermissionsPatch(InputModel):
    """Partial permission change: only the given keys change."""

    vote: bool | None = None
    comment: bool | None = None
    favorite: bool | None = None
    view_proposal: bool | None = None
    view_ar: bool | None = None


def _check_expiry_choice(expires_in_days: int | None, expires_at: datetime | None) -> None:
    if expires_in_days is not None and expires_at is not None:
        raise ValueError("give either expires_in_days or expires_at, not both")


class ShareLinkCreate(InputModel):
    """``POST /events/{id}/share-links``.

    Expiry: ``expires_in_days`` (1–365, default 30) **or** ``expires_at`` (future, ≤ 365 days ahead).
    ``scene_ids`` restricts the link to some options of this event (``null`` = every client-visible option).
    """

    label: LinkLabel = None
    expires_in_days: int | None = Field(default=None, ge=1, le=MAX_LINK_DAYS)
    expires_at: datetime | None = None
    pin: PinStr | None = None
    permissions: SharePermissionsIn = Field(default_factory=SharePermissionsIn)
    scene_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=50)
    default_locale: LocaleStr | None = Field(default=None, description="Defaults to the event's locale")

    @model_validator(mode="after")
    def _expiry(self) -> ShareLinkCreate:
        _check_expiry_choice(self.expires_in_days, self.expires_at)
        return self


class ShareLinkUpdate(InputModel):
    """``PATCH /share-links/{id}`` – only the given fields change.

    ``pin: null`` clears the PIN, ``pin: "1234"`` sets a new one (existing unlock sessions end);
    ``scene_ids: null`` shows every client-visible option; ``revoked: true`` revokes the link for good;
    ``expires_in_days`` counts from now.
    """

    label: LinkLabel = None
    expires_in_days: int | None = Field(default=None, ge=1, le=MAX_LINK_DAYS)
    expires_at: datetime | None = None
    pin: PinStr | None = None
    permissions: SharePermissionsPatch | None = None
    scene_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=50)
    default_locale: LocaleStr | None = None
    revoked: bool | None = None

    @model_validator(mode="after")
    def _expiry(self) -> ShareLinkUpdate:
        _check_expiry_choice(self.expires_in_days, self.expires_at)
        return self


class ShareLinkOut(APIModel):
    """A share link as seen by the vendor."""

    id: str
    event_id: str
    token: str = Field(description="Secret part of the URL (≥ 43 url-safe characters)")
    url: str = Field(description="FRONTEND_BASE_URL + '/s/' + token")
    label: str | None = None
    status: LinkStatus
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    pin_set: bool
    pin_locked_until: datetime | None = Field(default=None, description="Set while PIN entry is locked")
    permissions: SharePermissions
    scene_ids: list[str] | None = Field(default=None, description="null = every client-visible option")
    default_locale: str
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime
    last_accessed_at: datetime | None = None
    access_count: int
    voter_count: int


# ---------------------------------------------------------------------------------------------
# public share page
# ---------------------------------------------------------------------------------------------
class ShareVendorOut(BaseModel):
    name: str
    logo_url: str | None = None


class ShareVenueOut(BaseModel):
    name: str
    city: str | None = None


class ShareEventOut(BaseModel):
    """The event card (the only event data a client sees)."""

    name: str
    event_type: str
    event_date: date
    venue: ShareVenueOut | None = None
    guest_count: int


class ShareVoterOut(APIModel):
    id: str
    name: str
    role: VoterRole
    created_at: datetime


class ShareImageOut(BaseModel):
    """Original (privacy-masked) venue photo."""

    url: str
    thumb_url: str
    width: int | None = None
    height: int | None = None


class SharePreviewOut(BaseModel):
    """The option's labeled "AI preview" image of an area."""

    image_id: str
    url: str
    thumb_url: str
    mode: GenerationMode = Field(description="inspiration previews are marked as inspiration (not from the catalog)")
    is_ai_preview: Literal[True] = True
    width: int | None = None
    height: int | None = None


class ShareAreaOut(BaseModel):
    photo_id: str
    shot_type: str
    area_label: str | None = None
    original: ShareImageOut
    preview: SharePreviewOut | None = None
    comments_count: int = Field(description="Comments (incl. replies) on this area of this option")


class ShareOptionOut(BaseModel):
    """A client-visible option (scene)."""

    id: str
    label: str
    name: str
    status: SceneStatus
    theme_name: str | None = None
    palette: list[str]
    version_number: int
    ar_available: bool = Field(description="view_ar allowed and the option has items placed in 3D")
    comments_count: int = Field(description="All comments (incl. replies) on this option")
    areas: list[ShareAreaOut]


class VoteOut(APIModel):
    scene_id: str
    preferred: bool
    rating: int | None = None
    updated_at: datetime


class ShareOut(BaseModel):
    """``GET /public/share/{token}``."""

    vendor: ShareVendorOut
    event: ShareEventOut
    locale: str
    permissions: SharePermissions
    pin_required: bool
    voter: ShareVoterOut | None = None
    voter_token_invalid: bool = Field(
        default=False, description="An X-Voter-Token was sent but is not valid for this link: drop it"
    )
    my_votes: list[VoteOut] = Field(default_factory=list, description="The current voter's votes (empty without one)")
    my_favorite_image_ids: list[str] = Field(default_factory=list, description="The current voter's favorite images")
    options: list[ShareOptionOut]
    proposal_available: bool
    ar_available: bool


class SharePinRequiredDetails(BaseModel):
    """``error.details`` of 401 ``share.pin_required`` / ``share.session_invalid`` on ``GET /public/share/{token}``."""

    vendor: ShareVendorOut
    pin_required: bool = True
    locale: str


class UnlockIn(InputModel):
    pin: PinStr


class UnlockOut(BaseModel):
    share_session: str = Field(description="Send as X-Share-Session (valid 12 h, bound to this link and PIN)")
    expires_at: datetime
    expires_in: int


# ---------------------------------------------------------------------------------------------
# voters & votes
# ---------------------------------------------------------------------------------------------
class VoterCreate(InputModel):
    name: VoterName
    role: VoterRole = VoterRole.other


class VoterUpdate(InputModel):
    name: VoterName | None = None
    role: VoterRole | None = None


class VoterCreateOut(BaseModel):
    voter: ShareVoterOut
    voter_token: str = Field(description="Returned once; send as X-Voter-Token")


class VoterMeOut(BaseModel):
    voter: ShareVoterOut
    votes: list[VoteOut] = Field(description="The voter's votes on options visible through this link")
    favorite_image_ids: list[str]


class VoteIn(InputModel):
    """Upsert the voter's vote on an option. ``rating: null`` clears the rating."""

    scene_id: Identifier
    preferred: bool | None = None
    rating: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def _something(self) -> VoteIn:
        given = self.model_fields_set
        if "rating" not in given and self.preferred is None:
            raise ValueError("give preferred and/or rating")
        return self


class VoteResultOut(BaseModel):
    vote: VoteOut
    votes: list[VoteOut] = Field(description="All of the voter's votes (preferred=true moves between options)")


class MyVotesOut(BaseModel):
    votes: list[VoteOut]


class VoteVoterOut(BaseModel):
    name: str
    role: VoterRole
    preferred: bool
    rating: int | None = None


class SceneVotesOut(BaseModel):
    scene_id: str
    label: str
    name: str
    preferred_count: int
    rating_avg: float | None = Field(default=None, description="Mean rating rounded half-up to 2 decimals")
    rating_count: int
    voters: list[VoteVoterOut]


class VoteTotalsOut(BaseModel):
    voters: int = Field(description="Distinct voters with a preference or rating on the listed options")
    registered_voters: int
    preferred_votes: int
    ratings: int
    leading_scene_ids: list[str] = Field(
        description="Options with the most preferred votes (ties: best average rating); several = tie"
    )


class VoteSummaryOut(BaseModel):
    scenes: list[SceneVotesOut]
    totals: VoteTotalsOut


class VendorVoteVoterOut(VoteVoterOut):
    voter_id: str
    share_link_id: str
    share_link_label: str | None = None


class VendorSceneVotesOut(SceneVotesOut):
    status: SceneStatus
    voters: list[VendorVoteVoterOut]  # type: ignore[assignment]


class VendorVoteSummaryOut(BaseModel):
    scenes: list[VendorSceneVotesOut]
    totals: VoteTotalsOut


# ---------------------------------------------------------------------------------------------
# comments
# ---------------------------------------------------------------------------------------------
class CommentCreate(InputModel):
    """``POST /public/share/{token}/comments``.

    Target: ``image_id`` (an area preview of a visible option) **or** ``photo_id`` (an original photo of the
    event's venue), optionally pinned at ``x``,``y`` (both or neither, normalized 0..1), and/or ``scene_id``.
    Replies (``parent_id``) belong to the parent's thread and spot. ``is_change_request`` creates a new version
    of the option.
    """

    scene_id: Identifier | None = None
    image_id: Identifier | None = None
    photo_id: Identifier | None = None
    x: UnitFloat | None = None
    y: UnitFloat | None = None
    body: CommentBody
    is_change_request: bool = False
    parent_id: Identifier | None = None

    @model_validator(mode="after")
    def _targets(self) -> CommentCreate:
        if self.image_id is not None and self.photo_id is not None:
            raise ValueError("give image_id or photo_id, not both")
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must be given together")
        if self.x is not None and self.parent_id is None and self.image_id is None and self.photo_id is None:
            raise ValueError("a pinned comment (x, y) needs image_id or photo_id")
        return self


class CommentAuthorOut(BaseModel):
    type: Literal["voter", "user"]
    name: str
    role: str | None = Field(default=None, description="VoterRole for voters, 'vendor' for the decorator team")


class PublicCommentOut(BaseModel):
    id: str
    scene_id: str | None = None
    image_id: str | None = None
    photo_id: str | None = None
    version_number: int | None = None
    x: float | None = None
    y: float | None = None
    body: str
    author: CommentAuthorOut
    is_mine: bool = False
    is_change_request: bool
    status: CommentStatus
    parent_id: str | None = None
    created_version_number: int | None = Field(default=None, description="Version created by this change request")
    created_at: datetime
    updated_at: datetime


class PublicCommentThreadOut(PublicCommentOut):
    replies: list[PublicCommentOut] = Field(default_factory=list)


class VendorCommentAuthorOut(CommentAuthorOut):
    voter_id: str | None = None
    user_id: str | None = None
    share_link_id: str | None = None
    share_link_label: str | None = None


class VendorCommentOut(BaseModel):
    id: str
    event_id: str
    scene_id: str | None = None
    scene_label: str | None = None
    image_id: str | None = None
    photo_id: str | None = None
    version_number: int | None = None
    x: float | None = None
    y: float | None = None
    body: str
    author: VendorCommentAuthorOut
    is_change_request: bool
    status: CommentStatus
    parent_id: str | None = None
    resolved_by_user_id: str | None = None
    created_version_id: str | None = None
    created_version_number: int | None = None
    created_at: datetime
    updated_at: datetime


class VendorCommentThreadOut(VendorCommentOut):
    replies: list[VendorCommentOut] = Field(default_factory=list)


class ReplyCreate(InputModel):
    body: CommentBody


class CommentStatusUpdate(InputModel):
    status: Literal["open", "resolved"]


class SceneVersionBriefOut(APIModel):
    id: str
    scene_id: str
    number: int
    source: VersionSource
    message: str | None = None
    comment_id: str | None = None
    created_at: datetime


class CommentConvertOut(BaseModel):
    comment: VendorCommentOut
    version: SceneVersionBriefOut


class InboxEventOut(BaseModel):
    id: str
    name: str
    event_date: date


class InboxSceneOut(BaseModel):
    id: str
    label: str
    name: str


class InboxItemOut(BaseModel):
    comment: VendorCommentOut
    event: InboxEventOut
    scene: InboxSceneOut | None = None
    reply_count: int
    last_activity_at: datetime


# ---------------------------------------------------------------------------------------------
# favorites & proposal
# ---------------------------------------------------------------------------------------------
class FavoriteCreate(InputModel):
    image_id: Identifier
    note: FavoriteNote = None


class FavoriteOut(BaseModel):
    id: str
    image_id: str
    scene_id: str
    photo_id: str
    note: str | None = None
    created_at: datetime
    image: SharePreviewOut
    favorite_count: int = Field(description="How many people of this event marked this image")


class FavoriteAreaOut(BaseModel):
    photo_id: str
    shot_type: str
    area_label: str | None = None
    favorites: list[FavoriteOut]


class FavoriteGroupOut(BaseModel):
    scene_id: str
    label: str
    name: str
    areas: list[FavoriteAreaOut]


class FavoritesBoardOut(BaseModel):
    """The voter's favorites grouped by option, then by area (options and areas in page order)."""

    groups: list[FavoriteGroupOut]
    total: int


class ShareProposalOut(BaseModel):
    quote_number: str
    total: int = Field(description="Integer IDR")
    currency: str
    valid_until: date | None = None
    pdf_url: str | None = None
    generated_at: datetime | None = None


__all__ = [
    "CommentAuthorOut",
    "CommentConvertOut",
    "CommentCreate",
    "CommentStatusUpdate",
    "FavoriteAreaOut",
    "FavoriteCreate",
    "FavoriteGroupOut",
    "FavoriteOut",
    "FavoritesBoardOut",
    "InboxEventOut",
    "InboxItemOut",
    "InboxSceneOut",
    "LinkStatus",
    "MyVotesOut",
    "PublicCommentOut",
    "PublicCommentThreadOut",
    "ReplyCreate",
    "SceneVersionBriefOut",
    "SceneVotesOut",
    "ShareAreaOut",
    "ShareEventOut",
    "ShareImageOut",
    "ShareLinkCreate",
    "ShareLinkOut",
    "ShareLinkUpdate",
    "ShareOptionOut",
    "ShareOut",
    "SharePermissions",
    "SharePermissionsIn",
    "SharePermissionsPatch",
    "SharePinRequiredDetails",
    "SharePreviewOut",
    "ShareProposalOut",
    "ShareVendorOut",
    "ShareVenueOut",
    "ShareVoterOut",
    "UnlockIn",
    "UnlockOut",
    "VendorCommentAuthorOut",
    "VendorCommentOut",
    "VendorCommentThreadOut",
    "VendorSceneVotesOut",
    "VendorVoteSummaryOut",
    "VendorVoteVoterOut",
    "VoteIn",
    "VoteOut",
    "VoteResultOut",
    "VoteSummaryOut",
    "VoteTotalsOut",
    "VoteVoterOut",
    "VoterCreate",
    "VoterCreateOut",
    "VoterMeOut",
    "VoterUpdate",
]
