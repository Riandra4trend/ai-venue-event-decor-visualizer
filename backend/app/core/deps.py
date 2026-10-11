"""FastAPI dependencies: database, locale, authentication, organization context, permissions,
public share-link context and pagination (ARCHITECTURE §2.6).

Typical router usage::

    @router.post("/venues", response_model=VenueOut, operation_id="create_venue")
    def create_venue(body: VenueCreate, ctx: OrgContext = Depends(require("venue.write")),
                     db: Session = Depends(get_db)) -> VenueOut: ...

    @router.get("/public/share/{token}/votes/summary")
    def votes_summary(share: ShareContext = Depends(get_share_ctx)) -> ...: ...

``ctx.db`` / ``share.db`` is the same request session as ``Depends(get_db)`` (FastAPI caches
dependencies per request). The non-HTTP helpers :func:`authenticate_access_token`,
:func:`build_org_context` and :func:`resolve_share_context` serve WebSocket handlers.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, Path, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.enums import Role
from app.core.errors import Forbidden, Gone, NotFound, Unauthorized
from app.core.i18n import match_locale, normalize_locale, parse_accept_language
from app.core.permissions import Permission, has_permission, is_known_permission, permissions_for
from app.core.ratelimit import check_rate_limit, client_ip
from app.core.security import (
    TokenError,
    create_signed_token,
    decode_access_token,
    decode_signed_token,
    hash_token,
)
from app.core.timeutil import ensure_utc, utcnow
from app.db.models.core import Membership, Organization, RefreshToken, User
from app.db.models.event import Event
from app.db.models.share import ShareLink, Voter
from app.db.session import get_db

__all__ = [
    "SHARE_SESSION_TTL_SEC",
    "OrgContext",
    "Pagination",
    "ShareContext",
    "authenticate_access_token",
    "bearer_scheme",
    "build_org_context",
    "get_ctx",
    "get_current_user",
    "get_db",
    "get_locale",
    "get_optional_user",
    "get_share_ctx",
    "get_share_ctx_locked",
    "issue_share_session",
    "pagination",
    "require",
    "resolve_locale",
    "resolve_share_context",
    "verify_share_session",
]

bearer_scheme = HTTPBearer(auto_error=False, description="Access token from /api/v1/auth/login")

SHARE_SESSION_TYPE = "share_session"
SHARE_SESSION_TTL_SEC = 12 * 60 * 60
MAX_SHARE_TOKEN_LENGTH = 128


# ---------------------------------------------------------------------------------------------
# locale
# ---------------------------------------------------------------------------------------------
def resolve_locale(
    request: Request | None,
    *,
    user_locale: str | None = None,
    org_locale: str | None = None,
    fallback: str | None = None,
) -> str:
    """``?lang`` > ``Accept-Language`` > user.locale > org/link locale > *fallback* > ``DEFAULT_LOCALE``."""
    if request is not None:
        loc = match_locale(request.query_params.get("lang")) or parse_accept_language(
            request.headers.get("accept-language")
        )
        if loc:
            return loc
    for candidate in (user_locale, org_locale, fallback):
        loc = match_locale(candidate)
        if loc:
            return loc
    return normalize_locale(None)


def get_locale(request: Request) -> str:
    """Request locale (``?lang`` > ``Accept-Language`` > default).

    Returns the locale already resolved by an earlier dependency of the same request (``get_ctx`` /
    ``get_current_user`` / ``get_share_ctx`` add user/org/link preferences). In authenticated endpoints prefer
    ``ctx.locale``.
    """
    existing = getattr(request.state, "locale", None)
    if existing:
        return str(existing)
    loc = resolve_locale(request)
    request.state.locale = loc
    return loc


# ---------------------------------------------------------------------------------------------
# authentication
# ---------------------------------------------------------------------------------------------
def _session_alive(db: Session, family_id: str) -> bool:
    stmt = (
        select(RefreshToken.id)
        .where(
            RefreshToken.family_id == family_id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > utcnow(),
        )
        .limit(1)
    )
    return db.scalar(stmt) is not None


def authenticate_access_token(db: Session, token: str | None) -> tuple[User, RefreshToken]:
    """Validate an access token and its session. Returns ``(user, refresh_token_row)``.

    Raises ``Unauthorized`` with ``auth.invalid_token`` / ``auth.token_expired`` / ``auth.session_revoked``
    / ``auth.inactive``. Usable outside HTTP (WebSockets: ``?access_token=``).
    """
    if not token:
        raise Unauthorized("auth.unauthorized")
    try:
        claims = decode_access_token(token)
    except TokenError as exc:
        raise Unauthorized("auth.token_expired" if exc.expired else "auth.invalid_token") from None
    session_row = db.get(RefreshToken, claims.session_id)
    if session_row is None or session_row.user_id != claims.user_id:
        raise Unauthorized("auth.invalid_token")
    if not _session_alive(db, session_row.family_id):
        raise Unauthorized("auth.session_revoked")
    user = db.get(User, claims.user_id)
    if user is None:
        raise Unauthorized("auth.invalid_token")
    if not user.is_active:
        raise Unauthorized("auth.inactive")
    return user, session_row


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    """The authenticated user (``Authorization: Bearer <access token>``); 401 otherwise."""
    if credentials is None or (credentials.scheme or "").lower() != "bearer" or not credentials.credentials:
        raise Unauthorized("auth.unauthorized")
    user, session_row = authenticate_access_token(db, credentials.credentials)
    request.state.user_id = user.id
    request.state.session_id = session_row.id
    request.state.session_family_id = session_row.family_id
    request.state.locale = resolve_locale(request, user_locale=user.locale)
    return user


def get_optional_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User | None:
    """Like :func:`get_current_user` but returns ``None`` for anonymous or invalid credentials."""
    if credentials is None or not credentials.credentials:
        return None
    try:
        return get_current_user(request, credentials, db)
    except Unauthorized:
        return None


# ---------------------------------------------------------------------------------------------
# organization context
# ---------------------------------------------------------------------------------------------
@dataclass
class OrgContext:
    """Authenticated request context inside one organization."""

    user: User
    org: Organization
    membership: Membership
    role: str
    locale: str
    db: Session | None = field(default=None, repr=False, compare=False)
    ip: str | None = None
    session_id: str | None = None

    @property
    def user_id(self) -> str:
        return self.user.id

    @property
    def org_id(self) -> str:
        return self.org.id

    @property
    def permissions(self) -> list[str]:
        return permissions_for(self.role)

    def can(self, perm: str | Permission) -> bool:
        """True when the member's role grants *perm*."""
        return has_permission(self.role, perm)

    def require(self, *perms: str | Permission) -> None:
        """Raise 403 ``auth.forbidden`` unless every permission is granted."""
        missing = [str(p) for p in perms if not self.can(p)]
        if missing:
            raise Forbidden("auth.forbidden", details={"missing": missing})


def build_org_context(
    db: Session,
    user: User,
    org_id: str | None,
    *,
    request: Request | None = None,
    ip: str | None = None,
    session_id: str | None = None,
) -> OrgContext:
    """Resolve the membership of *user* in *org_id* (or the first membership when ``None``).

    Raises 403 ``org.not_member`` / ``org.no_membership``.
    """
    if org_id:
        membership = db.scalar(
            select(Membership).where(Membership.user_id == user.id, Membership.org_id == org_id.strip())
        )
        if membership is None:
            raise Forbidden("org.not_member")
    else:
        membership = db.scalar(
            select(Membership)
            .where(Membership.user_id == user.id)
            .order_by(Membership.created_at, Membership.id)
            .limit(1)
        )
        if membership is None:
            raise Forbidden("org.no_membership")
    org = db.get(Organization, membership.org_id)
    if org is None:  # pragma: no cover - FK guarantees existence
        raise Forbidden("org.not_member")
    locale = resolve_locale(request, user_locale=user.locale, org_locale=org.default_locale)
    role: str = Role(membership.role) if Role.has(membership.role) else str(membership.role)
    return OrgContext(
        user=user,
        org=org,
        membership=membership,
        role=role,
        locale=locale,
        db=db,
        ip=ip,
        session_id=session_id,
    )


def get_ctx(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrgContext:
    """:class:`OrgContext` for header ``X-Org-Id`` (or the user's first membership)."""
    header = request.headers.get("x-org-id")
    ctx = build_org_context(
        db,
        user,
        header.strip() if header and header.strip() else None,
        request=request,
        ip=client_ip(request),
        session_id=getattr(request.state, "session_id", None),
    )
    request.state.locale = ctx.locale
    request.state.org_id = ctx.org.id
    return ctx


def require(*perms: str | Permission) -> Callable[..., OrgContext]:
    """Dependency factory: ``Depends(require("venue.write"))`` → :class:`OrgContext` or 403 ``auth.forbidden``.

    Unknown permission names raise ``ValueError`` at import time (typos fail fast).
    """
    unknown = [str(p) for p in perms if not is_known_permission(str(p))]
    if unknown:
        raise ValueError(f"unknown permission(s): {unknown}")
    required = tuple(str(p) for p in perms)

    def dependency(ctx: Annotated[OrgContext, Depends(get_ctx)]) -> OrgContext:
        ctx.require(*required)
        return ctx

    dependency.__name__ = "require_" + "_".join(p.replace(".", "_") for p in required) if required else "require_member"
    return dependency


# ---------------------------------------------------------------------------------------------
# pagination
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Pagination:
    limit: int = 50
    offset: int = 0

    def page(self, items: list[Any], total: int) -> dict[str, Any]:
        """``{"items", "total", "limit", "offset"}`` for ``Page[T]`` responses."""
        return {"items": items, "total": int(total), "limit": self.limit, "offset": self.offset}


def pagination(
    limit: Annotated[int, Query(ge=1, le=200, description="Page size (max 200)")] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
) -> Pagination:
    """``?limit=50&offset=0`` (limit 1–200)."""
    return Pagination(limit=limit, offset=offset)


# ---------------------------------------------------------------------------------------------
# public share links
# ---------------------------------------------------------------------------------------------
@dataclass
class ShareContext:
    """Context of a public share-link request (no login).

    ``voter`` is the voter identified by ``X-Voter-Token`` (``None`` when absent or invalid;
    ``voter_token_invalid`` tells the client to drop a stale token). ``unlocked`` is ``False`` only for
    :func:`get_share_ctx_locked` when the link has a PIN and no valid ``X-Share-Session`` was sent.
    """

    link: ShareLink
    event: Event
    org: Organization
    voter: Voter | None
    locale: str
    db: Session | None = field(default=None, repr=False, compare=False)
    ip: str | None = None
    unlocked: bool = True
    voter_token_invalid: bool = False

    @property
    def pin_required(self) -> bool:
        return bool(self.link.pin_hash)

    def can(self, permission: str) -> bool:
        """Link permission (``vote``, ``comment``, ``favorite``, ``view_proposal``, ``view_ar``)."""
        return self.link.allows(permission)

    def require(self, permission: str) -> None:
        """403 ``share.permission_denied`` unless the link grants *permission*."""
        if not self.can(permission):
            raise Forbidden("share.permission_denied", details={"permission": permission})

    def require_voter(self) -> Voter:
        """The current voter or 401 ``share.voter_required``."""
        if self.voter is None:
            raise Unauthorized("share.voter_required", headers={"WWW-Authenticate": "VoterToken"})
        return self.voter


def _pin_fingerprint(link: ShareLink) -> str:
    return hash_token(f"{link.id}|{link.pin_hash or ''}")[:24]


def issue_share_session(link: ShareLink, ttl_seconds: int = SHARE_SESSION_TTL_SEC) -> str:
    """Signed short-lived ``X-Share-Session`` token after a correct PIN (invalidated when the PIN changes)."""
    return create_signed_token(
        {"lid": link.id, "pf": _pin_fingerprint(link)}, typ=SHARE_SESSION_TYPE, ttl_seconds=ttl_seconds
    )


def verify_share_session(link: ShareLink, token: str | None) -> bool:
    """True when *token* is a valid, unexpired session for *link* and its current PIN."""
    if not token:
        return False
    try:
        claims = decode_signed_token(token, typ=SHARE_SESSION_TYPE)
    except TokenError:
        return False
    return claims.get("lid") == link.id and claims.get("pf") == _pin_fingerprint(link)


def resolve_share_context(
    db: Session,
    token: str,
    *,
    voter_token: str | None = None,
    share_session: str | None = None,
    require_unlocked: bool = True,
    request: Request | None = None,
    ip: str | None = None,
    rate_limit: bool = True,
) -> ShareContext:
    """Resolve a share link by its token (also usable from WebSocket handlers).

    * unknown or revoked token → 404 ``share.not_found``; expired → 410 ``share.expired``;
    * deleted event → 404 ``share.not_found``;
    * PIN-protected link without a valid session → 401 ``share.pin_required`` (no session sent) or
      ``share.session_invalid`` (stale session), unless ``require_unlocked=False``;
    * rate-limited per client IP and token (``RATE_LIMIT_PUBLIC_PER_MIN``) → 429.
    """
    settings = get_settings()
    if rate_limit:
        check_rate_limit("share", f"{ip or 'unknown'}|{(token or '')[:MAX_SHARE_TOKEN_LENGTH]}",
                         lambda: get_settings().RATE_LIMIT_PUBLIC_PER_MIN)
    if not token or len(token) > MAX_SHARE_TOKEN_LENGTH:
        raise NotFound("share.not_found")
    link = db.scalar(select(ShareLink).where(ShareLink.token == token))
    if link is None or link.revoked_at is not None:
        raise NotFound("share.not_found")
    if link.expires_at is not None and ensure_utc(link.expires_at) <= utcnow():  # type: ignore[operator]
        raise Gone("share.expired")
    event = db.get(Event, link.event_id)
    if event is None or event.deleted_at is not None or event.org_id != link.org_id:
        raise NotFound("share.not_found")
    org = db.get(Organization, link.org_id)
    if org is None:  # pragma: no cover - FK guarantees existence
        raise NotFound("share.not_found")
    locale = resolve_locale(
        request, org_locale=link.default_locale, fallback=org.default_locale or settings.DEFAULT_LOCALE
    )

    unlocked = True
    if link.pin_hash:
        unlocked = verify_share_session(link, share_session)
        if require_unlocked and not unlocked:
            raise Unauthorized(
                "share.session_invalid" if share_session else "share.pin_required",
                headers={"WWW-Authenticate": "ShareSession"},
            )

    voter: Voter | None = None
    voter_invalid = False
    if voter_token and unlocked:
        if len(voter_token) <= 256:
            candidate = db.scalar(select(Voter).where(Voter.token_hash == hash_token(voter_token)))
            if candidate is not None and candidate.share_link_id == link.id:
                voter = candidate
        voter_invalid = voter is None

    return ShareContext(
        link=link,
        event=event,
        org=org,
        voter=voter,
        locale=locale,
        db=db,
        ip=ip,
        unlocked=unlocked,
        voter_token_invalid=voter_invalid,
    )


def _share_ctx(request: Request, token: str, db: Session, require_unlocked: bool) -> ShareContext:
    ctx = resolve_share_context(
        db,
        token,
        voter_token=(request.headers.get("x-voter-token") or "").strip() or None,
        share_session=(request.headers.get("x-share-session") or "").strip() or None,
        require_unlocked=require_unlocked,
        request=request,
        ip=client_ip(request),
    )
    request.state.locale = ctx.locale
    return ctx


def get_share_ctx(
    request: Request,
    token: Annotated[str, Path(min_length=1, max_length=MAX_SHARE_TOKEN_LENGTH, description="Share link token")],
    db: Annotated[Session, Depends(get_db)],
) -> ShareContext:
    """Public share context for routes with a ``{token}`` path parameter (PIN must be unlocked)."""
    return _share_ctx(request, token, db, True)


def get_share_ctx_locked(
    request: Request,
    token: Annotated[str, Path(min_length=1, max_length=MAX_SHARE_TOKEN_LENGTH, description="Share link token")],
    db: Annotated[Session, Depends(get_db)],
) -> ShareContext:
    """Like :func:`get_share_ctx` but does not require the PIN session (for ``POST …/unlock``)."""
    return _share_ctx(request, token, db, False)
