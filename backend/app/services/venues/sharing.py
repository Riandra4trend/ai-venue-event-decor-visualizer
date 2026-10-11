"""Venue sharing with other organizations (DV-FR-02/94) – owner level + ``venue.share``; every change audited.

* Grant: ``{org_id | org_slug, permission}``. Never with the owner organization itself (422 ``venue.share_self``);
  requires recorded photo rights with ``reuse_allowed`` (409 ``venue.reuse_not_permitted``).
* Re-granting while a share is active updates its permission (same row, 200). After a revoke, granting again
  creates a **new** active share row; revoked rows are kept as history (``?include_revoked=true``).
* Revoke sets ``revoked_at`` (idempotent). Grantees immediately lose access (404 on the venue).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext
from app.core.enums import VenueSharePermission
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.timeutil import utcnow
from app.db.models.core import Organization
from app.db.models.venue import Venue, VenueShare
from app.schemas.venues import VenueShareIn
from app.services.venues.common import count


def resolve_target_org(db: Session, body: VenueShareIn) -> Organization:
    if body.org_id:
        org = db.get(Organization, body.org_id.strip())
    else:
        org = db.scalar(select(Organization).where(Organization.slug == (body.org_slug or "").strip().lower()))
    if org is None:
        raise NotFound("venue.share_org_not_found")
    return org


def reuse_allowed(venue: Venue) -> bool:
    rights = venue.photo_rights if isinstance(venue.photo_rights, dict) else {}
    return bool(rights.get("reuse_allowed")) and bool(rights.get("recorded_at"))


def grant_share(db: Session, ctx: OrgContext, venue: Venue, body: VenueShareIn) -> tuple[VenueShare, bool]:
    """Create or update the active share of the target organization. Returns ``(share, created)``."""
    target = resolve_target_org(db, body)
    if target.id == venue.owner_org_id:
        raise ValidationFailed("venue.share_self")
    if not reuse_allowed(venue):
        raise Conflict("venue.reuse_not_permitted")
    permission = VenueSharePermission(body.permission).value
    active = db.scalars(
        select(VenueShare)
        .where(VenueShare.venue_id == venue.id, VenueShare.org_id == target.id, VenueShare.revoked_at.is_(None))
        .order_by(VenueShare.created_at, VenueShare.id)
    ).all()
    if active:
        share, duplicates = active[0], active[1:]
        now = utcnow()
        for extra in duplicates:  # defensive: keep exactly one active grant per organization
            extra.revoked_at = now
        previous = share.permission
        if previous != permission or duplicates:
            share.permission = permission
            audit_ctx(db, ctx, action="venue.share.update", entity_type="venue_share", entity_id=share.id,
                      data={"venue_id": venue.id, "org_id": target.id, "from": previous, "to": permission})
            db.commit()
            db.refresh(share)
        return share, False
    share = VenueShare(venue_id=venue.id, org_id=target.id, permission=permission, granted_by=ctx.user.id)
    db.add(share)
    db.flush()
    if venue.visibility != "shared":
        venue.visibility = "shared"
    audit_ctx(db, ctx, action="venue.share.grant", entity_type="venue_share", entity_id=share.id,
              data={"venue_id": venue.id, "org_id": target.id, "permission": permission})
    db.commit()
    db.refresh(share)
    return share, True


def get_share_or_404(db: Session, venue: Venue, share_id: str) -> VenueShare:
    share = db.get(VenueShare, share_id) if isinstance(share_id, str) else None
    if share is None or share.venue_id != venue.id:
        raise NotFound("venue.share_not_found")
    return share


def revoke_share(db: Session, ctx: OrgContext, venue: Venue, share_id: str) -> VenueShare:
    share = get_share_or_404(db, venue, share_id)
    if share.revoked_at is None:
        share.revoked_at = utcnow()
        audit_ctx(db, ctx, action="venue.share.revoke", entity_type="venue_share", entity_id=share.id,
                  data={"venue_id": venue.id, "org_id": share.org_id, "permission": share.permission})
        db.commit()
        db.refresh(share)
    return share


def list_shares(
    db: Session, venue: Venue, *, include_revoked: bool, limit: int, offset: int
) -> tuple[list[VenueShare], int]:
    stmt = select(VenueShare).where(VenueShare.venue_id == venue.id)
    if not include_revoked:
        stmt = stmt.where(VenueShare.revoked_at.is_(None))
    total = count(db, stmt)
    rows = list(
        db.scalars(stmt.order_by(VenueShare.created_at.desc(), VenueShare.id).limit(limit).offset(offset)).all()
    )
    return rows, total


__all__ = ["get_share_or_404", "grant_share", "list_shares", "resolve_target_org", "reuse_allowed", "revoke_share"]
