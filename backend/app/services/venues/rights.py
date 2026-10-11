"""Venue photo ownership and reuse permission (DV-FR-74, §4.3) – owner level + ``venue.write``; audited.

``Venue.photo_rights = {owner_name, owner_type, license, reuse_allowed, permission_note, permission_doc_key?,
permission_doc_type?, recorded_by_user_id, recorded_at}``. A PATCH merges the given fields into the record;
``recorded_by_user_id`` / ``recorded_at`` are always set by the server. ``reuse_allowed=true`` requires the
license ``own`` or ``permission`` (422 ``venue.rights_reuse_requires_license``).

The permission document (PDF / JPEG / PNG, ≤ 10 MB) is stored under ``orgs/{owner}/venues/{venue}/rights/``.
Images are people-masked like every other upload before they are stored (privacy rules §5.10).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.config import get_settings
from app.core.deps import OrgContext
from app.core.errors import NotFound, UnsupportedMedia, ValidationFailed
from app.core.ids import new_id
from app.core.timeutil import to_iso, utcnow
from app.db.models.venue import Venue
from app.imaging.io import encode_jpeg, encode_png, load_upload, sniff_format
from app.schemas.venues import PhotoRightsIn
from app.services import privacy as privacy_service
from app.services.venues.common import delete_keys, venue_key
from app.storage import get_storage

RIGHTS_FIELDS = ("owner_name", "owner_type", "license", "reuse_allowed", "permission_note")
_DOC_TYPES = {"pdf": ("application/pdf", "pdf"), "jpeg": ("image/jpeg", "jpg"), "png": ("image/png", "png")}


def _defaults() -> dict[str, Any]:
    return {"owner_name": "", "owner_type": "other", "license": "unknown", "reuse_allowed": False, "permission_note": ""}


def stored_rights(venue: Venue) -> dict[str, Any]:
    return dict(venue.photo_rights) if isinstance(venue.photo_rights, dict) else {}


def update_rights(db: Session, ctx: OrgContext, venue: Venue, body: PhotoRightsIn) -> Venue:
    current = stored_rights(venue)
    patch = body.model_dump(exclude_unset=True)
    merged: dict[str, Any] = {**_defaults(), **{k: v for k, v in current.items()}}
    for key in RIGHTS_FIELDS:
        if key not in patch:
            continue
        value = patch[key]
        if value is None:
            value = _defaults()[key]
        merged[key] = value
    merged["reuse_allowed"] = bool(merged.get("reuse_allowed"))
    if merged["reuse_allowed"] and merged.get("license") not in ("own", "permission"):
        raise ValidationFailed("venue.rights_reuse_requires_license", details={"license": merged.get("license")})
    merged["recorded_by_user_id"] = ctx.user.id
    merged["recorded_at"] = to_iso(utcnow())
    changes = {
        key: {"from": current.get(key), "to": merged.get(key)}
        for key in RIGHTS_FIELDS
        if current.get(key) != merged.get(key)
    }
    venue.photo_rights = merged
    audit_ctx(db, ctx, action="venue.rights.update", entity_type="venue", entity_id=venue.id,
              data={"changes": changes, "first_record": not bool(current.get("recorded_at"))})
    db.commit()
    db.refresh(venue)
    return venue


def _prepare_document(data: bytes) -> tuple[bytes, str, str]:
    """Validate the document; images are people-masked and re-encoded without metadata.

    Returns ``(bytes_to_store, content_type, extension)``.
    """
    if not data:
        raise UnsupportedMedia("venue.document_unsupported")
    if data[:5] == b"%PDF-":
        return data, *_DOC_TYPES["pdf"]
    fmt = sniff_format(data)
    if fmt not in ("jpeg", "png"):
        raise UnsupportedMedia("venue.document_unsupported", details={"format": fmt})
    loaded = load_upload(data, max_side=max(get_settings().MAX_IMAGE_SIDE, 2048))
    masked, _report = privacy_service.mask_people(loaded.rgb)
    if fmt == "png":
        return encode_png(masked), *_DOC_TYPES["png"]
    return encode_jpeg(masked, quality=90), *_DOC_TYPES["jpeg"]


def upload_document(db: Session, ctx: OrgContext, venue: Venue, data: bytes) -> Venue:
    content, content_type, ext = _prepare_document(data)
    key = venue_key(venue.owner_org_id, venue.id, "rights", f"permission-{new_id()[:12]}.{ext}")
    get_storage().put(key, content, content_type)
    current = stored_rights(venue)
    old_key = current.get("permission_doc_key")
    try:
        venue.photo_rights = {
            **_defaults(),
            **current,
            "permission_doc_key": key,
            "permission_doc_type": content_type,
            "recorded_by_user_id": ctx.user.id,
            "recorded_at": to_iso(utcnow()),
        }
        audit_ctx(db, ctx, action="venue.rights.document", entity_type="venue", entity_id=venue.id,
                  data={"content_type": content_type, "bytes": len(content), "replaced": bool(old_key)})
        db.commit()
    except BaseException:
        db.rollback()
        delete_keys([key])
        raise
    if old_key and old_key != key:
        delete_keys([old_key])
    db.refresh(venue)
    return venue


def delete_document(db: Session, ctx: OrgContext, venue: Venue) -> Venue:
    current = stored_rights(venue)
    key = current.get("permission_doc_key")
    if not key:
        raise NotFound("venue.document_not_found")
    rights = {k: v for k, v in current.items() if k not in ("permission_doc_key", "permission_doc_type")}
    rights["recorded_by_user_id"] = ctx.user.id
    rights["recorded_at"] = to_iso(utcnow())
    venue.photo_rights = rights
    audit_ctx(db, ctx, action="venue.rights.document_remove", entity_type="venue", entity_id=venue.id, data={})
    db.commit()
    delete_keys([key])
    db.refresh(venue)
    return venue


__all__ = ["RIGHTS_FIELDS", "delete_document", "stored_rights", "update_rights", "upload_document"]
