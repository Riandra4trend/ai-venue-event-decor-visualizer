"""Role → permission matrix (ARCHITECTURE §2.6), mirrored in ``frontend/src/lib/permissions.ts``.

Use ``Depends(require("venue.write"))`` in routers (see :mod:`app.core.deps`) and
:func:`has_permission` for ad-hoc checks. Both accept :class:`Permission` members or their string values.
"""

from __future__ import annotations

from app.core.enums import DVEnum, Role


class Permission(DVEnum):
    """Permission names. Members use underscores (``Permission.venue_write == "venue.write"``)."""

    org_manage = "org.manage"
    venue_read = "venue.read"
    venue_write = "venue.write"
    venue_share = "venue.share"
    catalog_read = "catalog.read"
    catalog_write = "catalog.write"
    catalog_price = "catalog.price"
    client_read = "client.read"
    client_write = "client.write"
    client_erase = "client.erase"
    event_read = "event.read"
    event_write = "event.write"
    scene_write = "scene.write"
    scene_approve = "scene.approve"
    ai_generate = "ai.generate"
    share_manage = "share.manage"
    comment_respond = "comment.respond"
    quote_read = "quote.read"
    quote_write = "quote.write"
    setup_read = "setup.read"
    setup_check = "setup.check"
    ar_edit = "ar.edit"
    metrics_read = "metrics.read"


P = Permission

#: Exactly the §2.6 table.
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.owner: frozenset(Permission),
    Role.designer: frozenset(
        {
            P.venue_read,
            P.venue_write,
            P.catalog_read,
            P.catalog_write,
            P.client_read,
            P.event_read,
            P.event_write,
            P.scene_write,
            P.scene_approve,
            P.ai_generate,
            P.share_manage,
            P.comment_respond,
            P.quote_read,
            P.setup_read,
            P.setup_check,
            P.ar_edit,
        }
    ),
    Role.sales: frozenset(
        {
            P.venue_read,
            P.catalog_read,
            P.catalog_price,
            P.client_read,
            P.client_write,
            P.event_read,
            P.event_write,
            P.share_manage,
            P.comment_respond,
            P.quote_read,
            P.quote_write,
            P.setup_read,
            P.setup_check,
            P.metrics_read,
        }
    ),
    Role.crew: frozenset(
        {
            P.venue_read,
            P.catalog_read,
            P.event_read,
            P.setup_read,
            P.setup_check,
        }
    ),
}


def _as_permission(perm: str | Permission) -> Permission | None:
    try:
        return Permission(str(perm))
    except ValueError:
        return None


def has_permission(role: str | Role | None, perm: str | Permission) -> bool:
    """True when *role* grants *perm*. Unknown roles/permissions grant nothing."""
    if role is None:
        return False
    try:
        role_enum = Role(str(role))
    except ValueError:
        return False
    permission = _as_permission(perm)
    if permission is None:
        return False
    return permission in ROLE_PERMISSIONS.get(role_enum, frozenset())


def permissions_for(role: str | Role | None) -> list[str]:
    """Sorted permission strings granted to *role* (``[]`` for unknown roles)."""
    if role is None:
        return []
    try:
        role_enum = Role(str(role))
    except ValueError:
        return []
    return sorted(p.value for p in ROLE_PERMISSIONS.get(role_enum, frozenset()))


def is_known_permission(perm: str) -> bool:
    """True when *perm* is one of the §2.6 permissions."""
    return _as_permission(perm) is not None


__all__ = ["ROLE_PERMISSIONS", "Permission", "has_permission", "is_known_permission", "permissions_for"]
