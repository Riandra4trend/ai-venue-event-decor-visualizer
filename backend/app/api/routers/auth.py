"""Authentication endpoints (ARCHITECTURE §3 Foundation).

* ``POST /auth/register`` – new user + organization (unique slug) + owner membership → tokens
* ``POST /auth/login`` – rate-limited per IP (``RATE_LIMIT_LOGIN_PER_MIN``)
* ``POST /auth/refresh`` – rotation with reuse detection (see :mod:`app.core.sessions`)
* ``POST /auth/logout`` – revokes the session of the given refresh token (idempotent, no auth needed)
* ``GET|PATCH /auth/me`` – profile, memberships, current organization + permissions; password change
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.config import get_settings
from app.core.deps import get_current_user, get_db
from app.core.enums import Role
from app.core.errors import BadRequest, Conflict, Unauthorized, ValidationFailed
from app.core.ids import new_token, slugify
from app.core.permissions import permissions_for
from app.core.ratelimit import client_ip, rate_limit
from app.core.security import (
    dummy_verify,
    hash_password,
    password_needs_rehash,
    validate_password,
    verify_password,
)
from app.core.sessions import (
    IssuedTokens,
    find_refresh_token,
    issue_session,
    revoke_all_user_sessions,
    revoke_family,
    rotate_refresh_token,
)
from app.core.timeutil import utcnow
from app.db.models.core import Membership, Organization, User, default_org_settings
from app.schemas.common import (
    AuthOut,
    LoginIn,
    LogoutIn,
    MembershipOut,
    MeOut,
    MeUpdate,
    OkOut,
    OrgBrief,
    OrgOut,
    RefreshIn,
    RegisterIn,
    UserOut,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

_login_limit = rate_limit("auth.login", lambda: get_settings().RATE_LIMIT_LOGIN_PER_MIN, client_ip)
_register_limit = rate_limit("auth.register", lambda: get_settings().RATE_LIMIT_LOGIN_PER_MIN, client_ip)


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def _user_agent(request: Request) -> str | None:
    value = request.headers.get("user-agent")
    return value[:512] if value else None


def user_memberships(db: Session, user_id: str) -> list[MembershipOut]:
    """Memberships of *user_id* with organization briefs (oldest first)."""
    rows = db.execute(
        select(Membership, Organization)
        .join(Organization, Organization.id == Membership.org_id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at, Membership.id)
    ).all()
    return [
        MembershipOut(
            id=m.id,
            org_id=m.org_id,
            user_id=m.user_id,
            role=Role(m.role),
            created_at=m.created_at,
            org=OrgBrief.model_validate(org),
        )
        for m, org in rows
    ]


def _auth_out(db: Session, user: User, issued: IssuedTokens) -> AuthOut:
    return AuthOut(
        **issued.as_token_pair(),  # type: ignore[arg-type]
        user=UserOut.model_validate(user),
        memberships=user_memberships(db, user.id),
    )


def _me_out(db: Session, request: Request, user: User) -> MeOut:
    memberships = user_memberships(db, user.id)
    header = (request.headers.get("x-org-id") or "").strip()
    current = next((m for m in memberships if m.org_id == header), None) if header else None
    if current is None and memberships:
        current = memberships[0]
    org = db.get(Organization, current.org_id) if current else None
    return MeOut(
        user=UserOut.model_validate(user),
        memberships=memberships,
        current_org=OrgOut.from_org(org) if org else None,
        role=current.role if current else None,
        permissions=permissions_for(current.role) if current else [],
    )


def _unique_slug(db: Session, name: str) -> str:
    base = slugify(name, max_length=60, fallback="org")
    if db.scalar(select(Organization.id).where(Organization.slug == base)) is None:
        return base
    taken = set(
        db.scalars(select(Organization.slug).where(Organization.slug.like(f"{base}-%"))).all()
    )
    for n in range(2, 200):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    return f"{base}-{new_token(16)[:8].lower().replace('_', 'x').replace('-', 'x')}"


# ---------------------------------------------------------------------------------------------
# endpoints
# ---------------------------------------------------------------------------------------------
@router.post(
    "/register",
    response_model=AuthOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_register_limit)],
)
def register(body: RegisterIn, request: Request, db: Annotated[Session, Depends(get_db)]) -> AuthOut:
    """Create an account, its organization (caller becomes owner) and sign in."""
    settings = get_settings()
    validate_password(body.password)
    email = str(body.email).strip().lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise Conflict("auth.email_taken")
    password_hash = hash_password(body.password)

    for attempt in range(5):
        user = User(
            email=email,
            password_hash=password_hash,
            full_name=body.full_name,
            locale=body.locale,
            last_login_at=utcnow(),
        )
        org = Organization(
            name=body.org_name,
            slug=_unique_slug(db, body.org_name),
            kind=str(body.org_kind),
            default_locale=body.locale,
            timezone=settings.DEFAULT_TIMEZONE,
            currency="IDR",
            tax_rate_bp=settings.DEFAULT_TAX_RATE_BP,
            is_pkp=True,
            brand_colors=[],
            settings=default_org_settings(),
        )
        db.add_all([user, org])
        db.add(Membership(org=org, user=user, role=Role.owner.value))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            if db.scalar(select(User.id).where(User.email == email)) is not None:
                raise Conflict("auth.email_taken") from None
            if attempt == 4:
                raise
            continue  # organization slug race – pick another slug
        issued = issue_session(db, user, user_agent=_user_agent(request))
        audit(
            db,
            action="org.create",
            entity_type="organization",
            entity_id=org.id,
            org_id=org.id,
            user_id=user.id,
            data={"name": org.name, "slug": org.slug, "kind": org.kind},
            ip=client_ip(request),
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if db.scalar(select(User.id).where(User.email == email)) is not None:
                raise Conflict("auth.email_taken") from None
            if attempt == 4:
                raise
            continue
        return _auth_out(db, user, issued)
    raise Conflict("auth.email_taken")  # pragma: no cover - loop always returns or raises


@router.post("/login", response_model=AuthOut, dependencies=[Depends(_login_limit)])
def login(body: LoginIn, request: Request, db: Annotated[Session, Depends(get_db)]) -> AuthOut:
    """Sign in with email + password."""
    email = body.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        dummy_verify(body.password)
        raise Unauthorized("auth.invalid_credentials")
    if not verify_password(body.password, user.password_hash):
        raise Unauthorized("auth.invalid_credentials")
    if not user.is_active:
        raise Unauthorized("auth.inactive")
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    user.last_login_at = utcnow()
    issued = issue_session(db, user, user_agent=_user_agent(request))
    db.commit()
    return _auth_out(db, user, issued)


@router.post("/refresh", response_model=AuthOut)
def refresh(body: RefreshIn, request: Request, db: Annotated[Session, Depends(get_db)]) -> AuthOut:
    """Rotate a refresh token. Reusing an old token signs the user out everywhere."""
    user, issued = rotate_refresh_token(db, body.refresh_token, user_agent=_user_agent(request))
    return _auth_out(db, user, issued)


@router.post("/logout", response_model=OkOut)
def logout(body: LogoutIn, db: Annotated[Session, Depends(get_db)]) -> OkOut:
    """Revoke the session of *refresh_token* (always succeeds; unknown tokens are ignored)."""
    row = find_refresh_token(db, body.refresh_token)
    if row is not None:
        revoke_family(db, row.family_id)
        db.commit()
    return OkOut()


@router.get("/me", response_model=MeOut)
def get_me(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeOut:
    """Current user, memberships and the permissions in the current organization (``X-Org-Id``)."""
    return _me_out(db, request, user)


@router.patch("/me", response_model=MeOut)
def update_me(
    body: MeUpdate,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeOut:
    """Update name/locale and/or change the password (other sessions are signed out)."""
    fields = body.model_fields_set
    if "current_password" in fields or "new_password" in fields:
        if not body.current_password or not body.new_password:
            raise ValidationFailed("auth.password_change_incomplete")
        if not verify_password(body.current_password, user.password_hash):
            raise BadRequest("auth.invalid_current_password")
        validate_password(body.new_password)
        if body.new_password == body.current_password:
            raise BadRequest("auth.password_unchanged")
        user.password_hash = hash_password(body.new_password)
        user.must_change_password = False
        revoke_all_user_sessions(db, user.id, except_family=getattr(request.state, "session_family_id", None))
        audit(
            db,
            action="user.password_change",
            entity_type="user",
            entity_id=user.id,
            user_id=user.id,
            ip=client_ip(request),
        )
    if body.full_name is not None:
        user.full_name = body.full_name
    if body.locale is not None:
        user.locale = body.locale
    db.commit()
    db.refresh(user)
    return _me_out(db, request, user)


__all__ = ["router", "user_memberships"]
