"""Organization settings, directory and members (ARCHITECTURE §3 Foundation).

* ``GET /org`` (any member), ``PATCH /org`` (``org.manage``; settings validated by ``OrgSettings``; audited)
* ``GET /orgs/directory?q=`` – name/slug/kind of organizations (for venue sharing)
* ``GET /org/members`` (any member), ``POST /org/members`` (``org.manage``), ``PATCH|DELETE
  /org/members/{membership_id}`` (``org.manage``; a member may also remove themselves).
  The last owner can never be removed or demoted (checked inside the write transaction, safe under
  concurrency). Member changes are audited.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx, to_jsonable
from app.core.deps import OrgContext, Pagination, get_ctx, get_current_user, get_db, pagination, require
from app.core.enums import Role
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.security import generate_password, hash_password
from app.db.models.core import Membership, Organization, User
from app.schemas.common import (
    MemberCreate,
    MemberCreateOut,
    MembershipOut,
    MemberUpdate,
    OkOut,
    OrgDirectoryEntry,
    OrgOut,
    OrgSettings,
    OrgUpdate,
    Page,
    UserBrief,
)

router = APIRouter(tags=["org"])

_SIMPLE_FIELDS = ("name", "kind", "default_locale", "timezone", "currency", "tax_rate_bp", "is_pkp",
                  "address", "phone", "email")


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _membership_out(m: Membership, user: User | None = None) -> MembershipOut:
    user = user or m.user
    return MembershipOut(
        id=m.id,
        org_id=m.org_id,
        user_id=m.user_id,
        role=Role(m.role),
        created_at=m.created_at,
        user=UserBrief.model_validate(user) if user is not None else None,
    )


def _get_membership(db: Session, ctx: OrgContext, membership_id: str) -> Membership:
    membership = db.get(Membership, membership_id)
    if membership is None or membership.org_id != ctx.org.id:
        raise NotFound("org.member_not_found")
    return membership


def _lock_org(db: Session, org_id: str) -> None:
    """Serialise owner changes per organization (row lock on PostgreSQL; SQLite serialises writers)."""
    db.execute(select(Organization.id).where(Organization.id == org_id).with_for_update())


def _owner_count(db: Session, org_id: str) -> int:
    return int(
        db.scalar(
            select(func.count(Membership.id)).where(Membership.org_id == org_id, Membership.role == Role.owner.value)
        )
        or 0
    )


# ---------------------------------------------------------------------------------------------
# organization
# ---------------------------------------------------------------------------------------------
@router.get("/org", response_model=OrgOut)
def get_org(ctx: Annotated[OrgContext, Depends(get_ctx)]) -> OrgOut:
    """The current organization (``X-Org-Id`` or first membership)."""
    return OrgOut.from_org(ctx.org)


@router.patch("/org", response_model=OrgOut)
def update_org(
    body: OrgUpdate,
    ctx: Annotated[OrgContext, Depends(require("org.manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> OrgOut:
    """Update organization profile, tax settings, brand colors and ``settings`` (merged key by key)."""
    org = ctx.org
    provided = body.model_dump(exclude_unset=True)
    changes: dict[str, Any] = {}
    for field in _SIMPLE_FIELDS:
        if field not in provided:
            continue
        value = getattr(body, field)
        if field in ("name", "kind", "default_locale", "timezone", "currency", "tax_rate_bp", "is_pkp") and value is None:
            continue  # explicit null on a required column = no change
        if field == "email" and value is not None:
            value = str(value).lower()
        if isinstance(value, str) and field in ("address", "phone"):
            value = value.strip() or None
        value = str(value) if field == "kind" and value is not None else value
        old = getattr(org, field)
        if old != value:
            changes[field] = {"from": old, "to": value}
            setattr(org, field, value)
    if "brand_colors" in provided and body.brand_colors is not None:
        colors = list(dict.fromkeys(body.brand_colors))  # de-duplicate, keep order
        if colors != list(org.brand_colors or []):
            changes["brand_colors"] = {"from": list(org.brand_colors or []), "to": colors}
            org.brand_colors = colors
    if "settings" in provided and body.settings is not None:
        current = OrgSettings.from_stored(org.settings).model_dump(mode="json")
        patch = body.settings.model_dump(exclude_unset=True, mode="json")
        if "proposal_terms" in patch and isinstance(patch["proposal_terms"], dict):
            given = body.settings.proposal_terms.model_dump(exclude_unset=True) if body.settings.proposal_terms else {}
            patch["proposal_terms"] = {**current.get("proposal_terms", {}), **given}
        merged = OrgSettings.model_validate({**current, **{k: v for k, v in patch.items() if v is not None}})
        new_settings = merged.model_dump(mode="json")
        if new_settings != (org.settings or {}):
            changed_keys = sorted(k for k in new_settings if new_settings.get(k) != (org.settings or {}).get(k))
            changes["settings"] = {"changed": changed_keys}
            org.settings = new_settings
    if changes:
        audit_ctx(db, ctx, action="org.update", entity_type="organization", entity_id=org.id,
                  data={"changes": to_jsonable(changes)})
        db.commit()
        db.refresh(org)
    return OrgOut.from_org(org)


@router.get("/orgs/directory", response_model=Page[OrgDirectoryEntry])
def org_directory(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(get_current_user)],
    page: Annotated[Pagination, Depends(pagination)],
    q: Annotated[str | None, Query(max_length=100, description="Search in name or slug")] = None,
) -> dict[str, Any]:
    """Organization directory (name, slug, kind only) – used to pick organizations to share venues with."""
    stmt = select(Organization)
    if q and q.strip():
        pattern = f"%{_escape_like(q.strip().lower())}%"
        stmt = stmt.where(
            or_(func.lower(Organization.name).like(pattern, escape="\\"), Organization.slug.like(pattern, escape="\\"))
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(func.lower(Organization.name), Organization.id).limit(page.limit).offset(page.offset)).all()
    return page.page([OrgDirectoryEntry.model_validate(o) for o in rows], total)


# ---------------------------------------------------------------------------------------------
# members
# ---------------------------------------------------------------------------------------------
@router.get("/org/members", response_model=Page[MembershipOut])
def list_members(
    ctx: Annotated[OrgContext, Depends(get_ctx)],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Pagination, Depends(pagination)],
) -> dict[str, Any]:
    """Members of the current organization (owners first, then by name)."""
    base = select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.org_id == ctx.org.id)
    total = db.scalar(select(func.count(Membership.id)).where(Membership.org_id == ctx.org.id)) or 0
    owners_first = case((Membership.role == Role.owner.value, 0), else_=1)
    rows = db.execute(
        base.order_by(owners_first, func.lower(User.full_name), User.email, Membership.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return page.page([_membership_out(m, u) for m, u in rows], total)


@router.post("/org/members", response_model=MemberCreateOut, status_code=status.HTTP_201_CREATED)
def add_member(
    body: MemberCreate,
    ctx: Annotated[OrgContext, Depends(require("org.manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> MemberCreateOut:
    """Add an existing user (by email) or create a new user with a temporary password."""
    email = str(body.email).strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    created = False
    temporary_password: str | None = None
    if user is None:
        password = body.password or generate_password()
        temporary_password = None if body.password else password
        user = User(
            email=email,
            password_hash=hash_password(password),
            full_name=(body.full_name or "").strip() or email.split("@", 1)[0],
            locale=ctx.org.default_locale,
            must_change_password=True,
        )
        db.add(user)
        created = True
    elif db.scalar(
        select(Membership.id).where(Membership.org_id == ctx.org.id, Membership.user_id == user.id)
    ) is not None:
        raise Conflict("org.member_exists")
    membership = Membership(org_id=ctx.org.id, user=user, role=body.role.value)
    db.add(membership)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("org.member_exists") from None
    audit_ctx(db, ctx, action="member.add", entity_type="membership", entity_id=membership.id,
              data={"user_id": user.id, "role": membership.role, "user_created": created})
    db.commit()
    out = _membership_out(membership, user)
    return MemberCreateOut(**out.model_dump(), user_created=created, temporary_password=temporary_password)


@router.patch("/org/members/{membership_id}", response_model=MembershipOut)
def update_member(
    membership_id: str,
    body: MemberUpdate,
    ctx: Annotated[OrgContext, Depends(require("org.manage"))],
    db: Annotated[Session, Depends(get_db)],
) -> MembershipOut:
    """Change a member's role (audited). Demoting the last owner → 409 ``org.last_owner``."""
    membership = _get_membership(db, ctx, membership_id)
    new_role = body.role.value
    old_role = membership.role
    if old_role == new_role:
        return _membership_out(membership)
    _lock_org(db, ctx.org.id)
    membership.role = new_role
    db.flush()
    if old_role == Role.owner.value and _owner_count(db, ctx.org.id) == 0:
        db.rollback()
        raise Conflict("org.last_owner")
    audit_ctx(db, ctx, action="member.role_change", entity_type="membership", entity_id=membership.id,
              data={"user_id": membership.user_id, "from": old_role, "to": new_role})
    db.commit()
    db.refresh(membership)
    return _membership_out(membership)


@router.delete("/org/members/{membership_id}", response_model=OkOut)
def remove_member(
    membership_id: str,
    ctx: Annotated[OrgContext, Depends(get_ctx)],
    db: Annotated[Session, Depends(get_db)],
) -> OkOut:
    """Remove a member (``org.manage``, or yourself). Removing the last owner → 409 ``org.last_owner``."""
    membership = _get_membership(db, ctx, membership_id)
    if membership.id != ctx.membership.id and not ctx.can("org.manage"):
        raise Forbidden("auth.forbidden", details={"missing": ["org.manage"]})
    role, user_id = membership.role, membership.user_id
    _lock_org(db, ctx.org.id)
    db.delete(membership)
    db.flush()
    if role == Role.owner.value and _owner_count(db, ctx.org.id) == 0:
        db.rollback()
        raise Conflict("org.last_owner")
    audit_ctx(db, ctx, action="member.remove", entity_type="membership", entity_id=membership_id,
              data={"user_id": user_id, "role": role, "self": user_id == ctx.user.id})
    db.commit()
    return OkOut()
