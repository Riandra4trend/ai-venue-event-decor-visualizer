"""``POST /previews``: validate a preview request, record the ``Generation`` and enqueue ``preview.generate``.

Checks, in order: photo access (≥ ``use``), scene of the organization at the photo's venue (422
``previews.scene_venue_mismatch``), people-safety of every free-text instruction (400 ``safety.people_edit``),
the per-organization cap of queued + running generations (429 ``previews.too_many_pending``), the brief, the
target zones (422 ``previews.zone_not_in_photo`` / ``previews.no_target_zones``) and the region (mask size,
emptiness, faces → 400 ``safety.region_overlaps_face``).
"""

from __future__ import annotations

import io
import secrets
from typing import Any

import numpy as np
from PIL import Image
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.ai.gpu_client import decode_b64_bytes
from app.core.deps import OrgContext
from app.core.errors import NotFound, PayloadTooLarge, RateLimited, ValidationFailed
from app.core.ids import new_id
from app.db.models.core import Job
from app.db.models.event import Event, Scene
from app.db.models.preview import Generation
from app.db.models.venue import VenuePhoto, Zone
from app.imaging.masks import encode_mask, load_mask
from app.jobs.queue import enqueue
from app.schemas.common import OrgSettings
from app.schemas.previews import MAX_REGION_MASK_BYTES, PreviewCreate, RegionIn
from app.services.access import get_photo_or_404, get_scene_or_404
from app.services.previews.briefs import effective_brief, photo_zones, resolve_targets, zone_plan
from app.services.previews.common import ACTIVE_STATUSES, MAX_PENDING_PER_ORG, PRIORITY, region_mask_key
from app.services.previews.references import collect_references
from app.services.privacy import check_instruction, ensure_region_allowed
from app.storage import get_storage

__all__ = ["check_scene_for_photo", "create_preview", "pending_generations", "region_mask_from_request"]

_ASPECT_TOLERANCE = 0.02


def pending_generations(db: Session, org_id: str) -> int:
    """Queued/running generations of an organization whose job is still active (or not yet created)."""
    stmt = (
        select(func.count(Generation.id))
        .select_from(Generation)
        .outerjoin(Job, Job.id == Generation.job_id)
        .where(
            Generation.org_id == org_id,
            Generation.status.in_(ACTIVE_STATUSES),
            or_(Generation.job_id.is_(None), Job.status.in_(ACTIVE_STATUSES)),
        )
    )
    return int(db.scalar(stmt) or 0)


def check_scene_for_photo(db: Session, ctx: OrgContext, scene_id: str, photo: VenuePhoto) -> Scene:
    scene = get_scene_or_404(db, ctx, scene_id)
    event = db.get(Event, scene.event_id)
    if event is None or event.venue_id != photo.venue_id:
        raise ValidationFailed("previews.scene_venue_mismatch",
                               details={"scene_id": scene.id, "photo_venue_id": photo.venue_id})
    return scene


def _photo_size(photo: VenuePhoto) -> tuple[int, int] | None:
    if photo.width and photo.height:
        return int(photo.width), int(photo.height)
    return None


def region_mask_from_request(region: RegionIn, photo: VenuePhoto, zones: list[Zone]) -> tuple[np.ndarray, Zone | None]:
    """Decode the brushed mask (or load the region zone's mask) at the photo size."""
    size = _photo_size(photo)
    if region.zone_id:
        zone = next((z for z in zones if z.id == region.zone_id), None)
        if zone is None:
            raise ValidationFailed("previews.zone_not_in_photo", params={"zone_id": region.zone_id},
                                   details={"zone_id": region.zone_id})
        try:
            data = get_storage().get(zone.mask_key)
        except NotFound:
            raise ValidationFailed("previews.zone_mask_missing", params={"zone_id": zone.id}) from None
        if size is None:
            with Image.open(io.BytesIO(data)) as im:
                size = im.size
        return load_mask(data, size), zone
    try:
        data = decode_b64_bytes(region.mask_png_b64 or "")
    except ValueError:
        raise ValidationFailed("previews.region_mask_invalid") from None
    if len(data) > MAX_REGION_MASK_BYTES:
        raise PayloadTooLarge("previews.region_mask_too_large", params={"max_mb": MAX_REGION_MASK_BYTES // (1024 * 1024)})
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "WEBP", "JPEG"]) as im:
            mw, mh = im.size
    except Exception:  # noqa: BLE001 - any undecodable upload
        raise ValidationFailed("previews.region_mask_invalid") from None
    if size is None:
        size = (mw, mh)
    pw, ph = size
    if (mw, mh) != (pw, ph) and abs(mw / max(1, mh) - pw / max(1, ph)) > _ASPECT_TOLERANCE * (pw / max(1, ph)):
        raise ValidationFailed("previews.region_mask_size", params={"width": pw, "height": ph},
                               details={"mask": [mw, mh], "photo": [pw, ph]})
    try:
        mask = load_mask(data, (pw, ph))
    except Exception:  # noqa: BLE001
        raise ValidationFailed("previews.region_mask_invalid") from None
    return mask, None


def _element_notes(body: PreviewCreate) -> list[str]:
    notes = []
    for items in (body.elements or {}).values():
        for el in items:
            if el.notes.strip():
                notes.append(el.notes)
    return notes


def create_preview(db: Session, ctx: OrgContext, body: PreviewCreate) -> tuple[Generation, Job]:
    """Validate, store the request and enqueue the job (runs inline with ``JOBS_EAGER``)."""
    photo = get_photo_or_404(db, ctx, body.photo_id, need="use")
    scene = check_scene_for_photo(db, ctx, body.scene_id, photo) if body.scene_id else None
    org_settings = OrgSettings.from_stored(ctx.org.settings)
    mode = body.mode or ("region_edit" if body.region is not None else org_settings.preview_default_mode)
    if mode == "region_edit" and body.region is None:
        raise ValidationFailed("previews.region_required")
    if body.region is not None:
        check_instruction(body.region.instruction)
    for note in _element_notes(body):
        check_instruction(note)
    if pending_generations(db, ctx.org.id) >= MAX_PENDING_PER_ORG:
        raise RateLimited("previews.too_many_pending", params={"limit": MAX_PENDING_PER_ORG}, retry_after=15)

    elements = {k: [e.model_dump(mode="json") for e in v] for k, v in (body.elements or {}).items()} or None
    brief, brief_id = effective_brief(db, ctx.org.id, brief_id=body.brief_id, scene=scene, palette=body.palette,
                                      elements=elements, locale=ctx.locale)
    zones = photo_zones(db, photo)
    targets = resolve_targets(zones, brief, body.zone_ids, mode=mode)

    gen_id = new_id()
    region_record: dict[str, Any] | None = None
    if body.region is not None:
        mask, zone = region_mask_from_request(body.region, photo, zones)
        if not mask.any():
            raise ValidationFailed("previews.region_empty")
        ensure_region_allowed(mask, photo.privacy or {})
        mask_key = None
        if zone is None:
            mask_key = region_mask_key(ctx.org.id, gen_id)
            get_storage().put(mask_key, encode_mask(mask), "image/png")
        region_record = {"zone_id": zone.id if zone else None, "has_mask": zone is None, "mask_key": mask_key,
                         "instruction": body.region.instruction}
    if not targets and region_record is None:
        raise ValidationFailed("previews.no_target_zones", details={"zones": len(zones)})

    refs = collect_references(db, ctx.org.id, brief=brief, scene=scene, photo_id=photo.id, mode=mode)
    seed = int(body.seed) if body.seed is not None else secrets.randbelow(2**31)
    plan = zone_plan(targets)
    request: dict[str, Any] = {
        "photo_id": photo.id,
        "scene_id": scene.id if scene else None,
        "brief_id": brief_id,
        "mode": mode,
        "quality": body.quality,
        "variations": body.variations,
        "seed": seed,
        "zone_ids": list(plan),
        "zone_plan": plan,
        "brief": brief,
        "region": region_record,
        "references": [r.stored() for r in refs],
        "overrides": {"palette": body.palette, "elements": elements, "zone_ids": body.zone_ids},
    }
    gen = Generation(id=gen_id, org_id=ctx.org.id, photo_id=photo.id, scene_id=scene.id if scene else None,
                     brief_id=brief_id, mode=mode, request=request, status="queued", timing={},
                     created_by=ctx.user.id)
    db.add(gen)
    db.flush()
    job = enqueue(db, "preview.generate", {"generation_id": gen.id}, org_id=ctx.org.id, created_by=ctx.user.id,
                  priority=PRIORITY.get(body.quality, 100), entity=("generation", gen.id))
    gen = db.get(Generation, gen_id)
    if gen is None:  # pragma: no cover - the row was committed by enqueue
        raise NotFound("previews.generation_not_found")
    if gen.job_id != job.id:
        gen.job_id = job.id
        db.commit()
    return gen, job
