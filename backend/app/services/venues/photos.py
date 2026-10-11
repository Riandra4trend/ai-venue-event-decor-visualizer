"""Venue photos (DV-FR-01/03): privacy-first upload pipeline, listing, metadata edits, soft delete, analysis jobs.

Upload pipeline (nothing is stored before people are masked)::

    bytes ─ load_upload(max_side=MAX_IMAGE_SIDE)   (format/bomb checks, EXIF orientation, metadata stripped)
          ─ privacy.mask_people(rgb)               (ProviderUnavailable → 503, nothing stored)
          ─ JPEG q90 + thumbnail (≤ 384 px)         → orgs/{uploader_org}/venues/{venue}/photos/{photo}/…
          ─ VenuePhoto(org_id = uploader org, analysis_status = pending)
          ─ enqueue("photo.analyze", {photo_id}, entity=("venue_photo", id), dedupe_key="photo.analyze:<id>")
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.base import CameraModel
from app.core.config import get_settings
from app.core.deps import OrgContext
from app.core.enums import JobStatus, ShotType
from app.core.errors import Forbidden
from app.core.ids import new_id
from app.core.timeutil import utcnow
from app.db.models.core import Job
from app.db.models.venue import Venue, VenuePhoto, Zone
from app.imaging.geometry import camera_from_exif
from app.imaging.io import encode_jpeg, load_upload, make_thumbnail
from app.jobs.queue import enqueue
from app.schemas.venues import CameraOut, PhotoOut, PhotoUpdate, PrivacySummary
from app.services import privacy as privacy_service
from app.services.access import photo_access_level, visible_photos_query
from app.services.venues.common import THUMB_MAX_SIDE, count, delete_keys, photo_key, signed_url
from app.storage import get_storage

log = logging.getLogger("app.venues.photos")

ANALYZE_JOB = "photo.analyze"
ANALYSIS_STATUSES = ("pending", "running", "done", "failed")
JPEG_QUALITY = 90
THUMB_QUALITY = 85


def analyze_dedupe_key(photo_id: str) -> str:
    return f"{ANALYZE_JOB}:{photo_id}"


# =============================================================================================
# serialization
# =============================================================================================
def camera_out(photo: VenuePhoto) -> CameraOut:
    """§4.5 camera of *photo* (normalized; extra keys such as ``calibration`` pass through)."""
    stored = dict(photo.camera) if isinstance(photo.camera, dict) else {}
    width, height = max(1, int(photo.width or 0)), max(1, int(photo.height or 0))
    normalized = CameraModel.from_dict(stored, width, height).to_dict()
    extra = {k: v for k, v in stored.items() if k not in normalized and isinstance(k, str)}
    return CameraOut(**{**extra, **normalized})


def privacy_out(photo: VenuePhoto) -> PrivacySummary:
    report = photo.privacy if isinstance(photo.privacy, dict) else {}

    def _int(key: str) -> int:
        try:
            return max(0, int(report.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    method = report.get("method")
    return PrivacySummary(
        faces=_int("faces"),
        persons=_int("persons"),
        masked=bool(report.get("masked")),
        method=str(method) if method else None,
    )


def zones_counts(db: Session, photo_ids: Sequence[str]) -> dict[str, int]:
    if not photo_ids:
        return {}
    return {
        pid: int(n)
        for pid, n in db.execute(
            select(Zone.photo_id, func.count(Zone.id)).where(Zone.photo_id.in_(list(photo_ids))).group_by(Zone.photo_id)
        ).all()
    }


def photo_out(photo: VenuePhoto, org_id: str, zones_count: int = 0) -> PhotoOut:
    status = photo.analysis_status if photo.analysis_status in ANALYSIS_STATUSES else "pending"
    return PhotoOut(
        id=photo.id,
        venue_id=photo.venue_id,
        org_id=photo.org_id,
        uploaded_by=photo.uploaded_by,
        own=photo.org_id == org_id,
        shot_type=photo.shot_type if ShotType.has(photo.shot_type) else ShotType.general,
        area_label=photo.area_label,
        width=int(photo.width or 0),
        height=int(photo.height or 0),
        image_url=signed_url(photo.image_key) or "",
        thumb_url=signed_url(photo.thumb_key),
        camera=camera_out(photo),
        privacy=privacy_out(photo),
        analysis_status=status,
        analysis_error=photo.analysis_error,
        sort_order=int(photo.sort_order or 0),
        zones_count=int(zones_count),
        created_at=photo.created_at,
        updated_at=photo.updated_at,
    )


def photos_out(db: Session, photos: Sequence[VenuePhoto], org_id: str) -> list[PhotoOut]:
    counts = zones_counts(db, [p.id for p in photos])
    return [photo_out(p, org_id, counts.get(p.id, 0)) for p in photos]


# =============================================================================================
# queries
# =============================================================================================
def list_photos(
    db: Session, ctx: OrgContext, venue: Venue, *, shot_type: str | None, limit: int, offset: int
) -> tuple[list[VenuePhoto], int]:
    """Visible photos of *venue* ordered by ``sort_order``, ``created_at`` (optionally one shot type)."""
    stmt = visible_photos_query(ctx.org.id, venue)
    if shot_type:
        stmt = stmt.where(VenuePhoto.shot_type == str(shot_type))
    total = count(db, stmt)
    rows = list(db.scalars(stmt.limit(limit).offset(offset)).all())
    return rows, total


def _next_sort_order(db: Session, venue_id: str) -> int:
    current = db.scalar(
        select(func.max(VenuePhoto.sort_order)).where(VenuePhoto.venue_id == venue_id, VenuePhoto.deleted_at.is_(None))
    )
    return 0 if current is None else int(current) + 1


# =============================================================================================
# upload
# =============================================================================================
def upload_photo(
    db: Session,
    ctx: OrgContext,
    venue: Venue,
    data: bytes,
    *,
    shot_type: str = ShotType.general.value,
    area_label: str | None = None,
    sort_order: int | None = None,
) -> tuple[VenuePhoto, Job | None]:
    """Validate, privacy-mask, store and register a photo, then enqueue ``photo.analyze``.

    :raises UnsupportedMedia: 415 for non-images; :raises PayloadTooLarge: 413 (bytes or pixels);
    :raises ProviderUnavailable: 503 when people masking cannot run (nothing is stored).
    """
    settings = get_settings()
    loaded = load_upload(data, max_side=settings.MAX_IMAGE_SIDE)
    # Privacy first (DV-FR-03): the masked copy is the only version that is ever stored.
    masked, report = privacy_service.mask_people(loaded.rgb)
    image_bytes = encode_jpeg(masked, quality=JPEG_QUALITY)
    thumb_bytes = encode_jpeg(make_thumbnail(masked, THUMB_MAX_SIDE), quality=THUMB_QUALITY)
    height, width = int(masked.shape[0]), int(masked.shape[1])
    meta = loaded.meta or {}
    exif = dict(meta.get("exif") or {})
    camera = camera_from_exif(exif, width, height).to_dict()

    photo_id = new_id()
    image_key = photo_key(ctx.org.id, venue.id, photo_id, "image.jpg")
    thumb_key = photo_key(ctx.org.id, venue.id, photo_id, "thumb.jpg")
    storage = get_storage()
    stored: list[str] = []
    try:
        storage.put(image_key, image_bytes, "image/jpeg")
        stored.append(image_key)
        storage.put(thumb_key, thumb_bytes, "image/jpeg")
        stored.append(thumb_key)
        photo = VenuePhoto(
            id=photo_id,
            venue_id=venue.id,
            org_id=ctx.org.id,
            uploaded_by=ctx.user.id,
            shot_type=ShotType(shot_type).value,
            area_label=area_label,
            image_key=image_key,
            thumb_key=thumb_key,
            width=width,
            height=height,
            exif={
                **exif,
                "orientation": meta.get("orientation"),
                "original_width": meta.get("original_width"),
                "original_height": meta.get("original_height"),
                "format": meta.get("format"),
            },
            privacy=dict(report),
            camera=camera,
            analysis_status="pending",
            analysis_error=None,
            sort_order=_next_sort_order(db, venue.id) if sort_order is None else int(sort_order),
        )
        db.add(photo)
        db.commit()
    except BaseException:
        db.rollback()
        delete_keys(stored)
        raise
    job = enqueue_analysis(db, ctx, photo)
    return photo, job


def enqueue_analysis(db: Session, ctx: OrgContext, photo: VenuePhoto, *, swallow_errors: bool = True) -> Job | None:
    """Enqueue ``photo.analyze`` (deduplicated per photo; commits *db*).

    With *swallow_errors* a failed enqueue is logged and ``None`` returned – the photo stays ``pending`` and can
    be re-analyzed later.
    """
    try:
        return enqueue(
            db,
            ANALYZE_JOB,
            {"photo_id": photo.id},
            org_id=ctx.org.id,
            created_by=ctx.user.id,
            entity=("venue_photo", photo.id),
            dedupe_key=analyze_dedupe_key(photo.id),
        )
    except Exception:
        if not swallow_errors:
            raise
        log.exception("could not enqueue %s for photo %s", ANALYZE_JOB, photo.id)
        db.rollback()
        return None


def active_analysis_job(db: Session, photo_id: str) -> Job | None:
    return db.scalar(
        select(Job)
        .where(
            Job.dedupe_key == analyze_dedupe_key(photo_id),
            Job.status.in_((JobStatus.queued.value, JobStatus.running.value)),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )


def reanalyze_photo(db: Session, ctx: OrgContext, photo: VenuePhoto) -> Job:
    """Queue a new analysis unless one is already queued/running (then that job is returned)."""
    existing = active_analysis_job(db, photo.id)
    if existing is not None:
        return existing
    photo.analysis_status = "pending"
    photo.analysis_error = None
    db.flush()
    return enqueue_analysis(db, ctx, photo, swallow_errors=False)


# =============================================================================================
# edits
# =============================================================================================
def update_photo(db: Session, photo: VenuePhoto, body: PhotoUpdate) -> VenuePhoto:
    data = body.model_dump(exclude_unset=True)
    changed = False
    if data.get("shot_type") is not None and str(data["shot_type"]) != photo.shot_type:
        photo.shot_type = ShotType(data["shot_type"]).value
        changed = True
    if "area_label" in data and data["area_label"] != photo.area_label:
        photo.area_label = data["area_label"]
        changed = True
    if data.get("sort_order") is not None and int(data["sort_order"]) != photo.sort_order:
        photo.sort_order = int(data["sort_order"])
        changed = True
    if changed:
        db.commit()
        db.refresh(photo)
    return photo


def delete_photo(db: Session, ctx: OrgContext, photo: VenuePhoto) -> None:
    """Soft delete – allowed for the uploader organization and the venue owner (``venue.write``)."""
    venue = db.get(Venue, photo.venue_id)
    if venue is None:  # pragma: no cover - FK guarantees existence
        raise Forbidden("venue.access_denied")
    if ctx.org.id not in (photo.org_id, venue.owner_org_id):
        level = photo_access_level(db, ctx.org.id, photo, venue)
        raise Forbidden("venue.access_denied", details={"level": level, "need": "owner"})
    photo.deleted_at = utcnow()
    db.commit()



__all__ = [
    "ANALYZE_JOB",
    "active_analysis_job",
    "analyze_dedupe_key",
    "camera_out",
    "delete_photo",
    "enqueue_analysis",
    "list_photos",
    "photo_out",
    "photos_out",
    "privacy_out",
    "reanalyze_photo",
    "update_photo",
    "upload_photo",
    "zones_counts",
]
