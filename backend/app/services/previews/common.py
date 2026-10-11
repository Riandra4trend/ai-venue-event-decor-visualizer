"""Shared helpers of the preview services: constants, storage keys, lookups and response builders."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import JobStatus
from app.core.errors import NotFound
from app.core.i18n import has_message, t
from app.db.models.core import Job
from app.db.models.preview import GeneratedImage, Generation, PreviewRating
from app.schemas.previews import (
    FidelityOut,
    GeneratedImageOut,
    GenerationErrorOut,
    GenerationOut,
    PreviewRatingOut,
    PromptsOut,
    RatingSummaryOut,
    ReferenceOut,
    RegionOut,
    StructureOut,
)
from app.storage import get_storage, join_key

log = logging.getLogger(__name__)

__all__ = [
    "ACTIVE_STATUSES",
    "LABEL_AI",
    "LABEL_INSPIRATION",
    "MAX_PENDING_PER_ORG",
    "PRIORITY",
    "crop_key",
    "generation_out",
    "get_generation_or_404",
    "get_image_or_404",
    "image_keys",
    "image_out",
    "images_out",
    "label_for",
    "rating_out",
    "region_mask_key",
    "sync_generation_status",
]

#: Queued + running generations allowed per organization (429 ``previews.too_many_pending`` above).
MAX_PENDING_PER_ORG = 6
#: Job priority (lower runs first): drafts before finals.
PRIORITY = {"draft": 50, "final": 100}
LABEL_AI = "AI preview"
LABEL_INSPIRATION = "AI preview · Inspiration"
ACTIVE_STATUSES = (JobStatus.queued.value, JobStatus.running.value)
_TERMINAL = (JobStatus.succeeded.value, JobStatus.failed.value, JobStatus.cancelled.value)


def label_for(mode: str | None) -> str:
    """Burned-in badge text for a generation mode (inspiration previews say so, §5.6)."""
    return LABEL_INSPIRATION if mode == "inspiration" else LABEL_AI


# ---------------------------------------------------------------------------------------------
# storage keys (never returned by the API)
# ---------------------------------------------------------------------------------------------
def image_keys(org_id: str, image_id: str) -> dict[str, str]:
    base = ("orgs", org_id, "previews", image_id)
    return {
        "image": join_key(*base, "image.jpg"),
        "clean": join_key(*base, "clean.jpg"),
        "thumb": join_key(*base, "thumb.jpg"),
    }


def crop_key(org_id: str, image_id: str, crop_id: str) -> str:
    return join_key("orgs", org_id, "previews", image_id, "zoom", f"{crop_id}.jpg")


def region_mask_key(org_id: str, generation_id: str) -> str:
    return join_key("orgs", org_id, "previews", f"gen-{generation_id}", "region_mask.png")


# ---------------------------------------------------------------------------------------------
# lookups (org-scoped; other organizations' rows are 404)
# ---------------------------------------------------------------------------------------------
def get_generation_or_404(db: Session, ctx: OrgContext, generation_id: str) -> Generation:
    gen = db.get(Generation, generation_id) if isinstance(generation_id, str) else None
    if gen is None or gen.org_id != ctx.org.id:
        raise NotFound("previews.generation_not_found")
    return gen


def get_image_or_404(db: Session, ctx: OrgContext, image_id: str) -> GeneratedImage:
    image = db.get(GeneratedImage, image_id) if isinstance(image_id, str) else None
    if image is None or image.org_id != ctx.org.id or image.deleted_at is not None:
        raise NotFound("previews.image_not_found")
    return image


def sync_generation_status(db: Session, gen: Generation) -> bool:
    """Align a generation with its job when the job ended without the handler noticing (cancelled while
    queued, failed by stale recovery …). Returns ``True`` when the row changed (caller commits)."""
    if gen.status in _TERMINAL or not gen.job_id:
        return False
    job = db.get(Job, gen.job_id)
    if job is None or job.status == gen.status:
        return False
    if job.status in (JobStatus.cancelled.value, JobStatus.failed.value):
        gen.status = job.status
        if job.status == JobStatus.failed.value and isinstance(job.error, dict):
            gen.error = {"code": str(job.error.get("code") or "job.failed"),
                         "message": str(job.error.get("message") or ""),
                         "params": job.error.get("params") if isinstance(job.error.get("params"), dict) else None}
        return True
    if job.status == JobStatus.running.value and gen.status == JobStatus.queued.value:
        gen.status = JobStatus.running.value
        return True
    return False


# ---------------------------------------------------------------------------------------------
# response builders
# ---------------------------------------------------------------------------------------------
def _url(key: str | None) -> str | None:
    if not key:
        return None
    try:
        return get_storage().url(key)
    except Exception:  # noqa: BLE001 - a broken key must not break listings
        log.warning("cannot sign preview URL", exc_info=True)
        return None


def rating_out(r: PreviewRating) -> PreviewRatingOut:
    return PreviewRatingOut(id=r.id, image_id=r.image_id, user_id=r.user_id, venue_fidelity=r.venue_fidelity,
                            buildable=r.buildable, comment=r.comment, created_at=r.created_at, updated_at=r.updated_at)


def _ratings(db: Session, image_ids: Sequence[str]) -> list[PreviewRating]:
    if not image_ids:
        return []
    return list(db.scalars(select(PreviewRating).where(PreviewRating.image_id.in_(list(image_ids)))).all())


def _summaries(ratings: Iterable[PreviewRating]) -> dict[str, RatingSummaryOut]:
    out: dict[str, RatingSummaryOut] = {}
    for r in ratings:
        s = out.setdefault(r.image_id, RatingSummaryOut())
        s.count += 1
        if r.venue_fidelity is True:
            s.venue_fidelity_yes += 1
        elif r.venue_fidelity is False:
            s.venue_fidelity_no += 1
        if r.buildable is True:
            s.buildable_yes += 1
        elif r.buildable is False:
            s.buildable_no += 1
    return out


def _image_mode(image: GeneratedImage, generation: Generation | None) -> str:
    if image.kind == "recolor":
        return "recolor"
    if generation is not None:
        return generation.mode
    return str((image.provenance or {}).get("mode") or "catalog")


def _build_image_out(image: GeneratedImage, generation: Generation | None, summary: RatingSummaryOut | None,
                     mine: PreviewRating | None) -> GeneratedImageOut:
    mode = _image_mode(image, generation)
    prov = dict(image.provenance or {})
    label = str(prov.get("label") or label_for(mode))
    return GeneratedImageOut(
        id=image.id,
        generation_id=image.generation_id,
        photo_id=image.photo_id,
        scene_id=image.scene_id,
        kind=image.kind,
        mode=mode,
        label=label,
        is_inspiration=mode == "inspiration",
        variation_index=image.variation_index,
        seed=int(image.seed or 0),
        url=_url(image.image_key) or "",
        thumb_url=_url(image.thumb_key),
        width=image.width,
        height=image.height,
        structure=StructureOut.model_validate(image.structure or {}),
        fidelity=FidelityOut.model_validate(image.fidelity or {}),
        provenance=prov,
        label_applied=bool(image.label_applied),
        ratings=summary or RatingSummaryOut(),
        my_rating=rating_out(mine) if mine is not None else None,
        created_at=image.created_at,
    )


def images_out(db: Session, images: Sequence[GeneratedImage], *, user_id: str | None) -> list[GeneratedImageOut]:
    """Response models for many images (one query for ratings and one for their generations)."""
    ratings = _ratings(db, [i.id for i in images])
    summaries = _summaries(ratings)
    mine = {r.image_id: r for r in ratings if r.user_id == user_id}
    gen_ids = {i.generation_id for i in images if i.generation_id}
    gens = {g.id: g for g in db.scalars(select(Generation).where(Generation.id.in_(gen_ids))).all()} if gen_ids else {}
    return [_build_image_out(i, gens.get(i.generation_id or ""), summaries.get(i.id), mine.get(i.id)) for i in images]


def image_out(db: Session, image: GeneratedImage, *, user_id: str | None) -> GeneratedImageOut:
    return images_out(db, [image], user_id=user_id)[0]


def _error_out(error: Any, locale: str | None) -> GenerationErrorOut | None:
    if not isinstance(error, dict) or not error.get("code"):
        return None
    code = str(error["code"])
    params = error.get("params") if isinstance(error.get("params"), dict) else None
    message = str(error.get("message") or "")
    if has_message(code) and (not message or message in (t(code, "en", **(params or {})), t(code, "en"))):
        message = t(code, locale, **(params or {}))
    return GenerationErrorOut(code=code, message=message or code, params=params)


def generation_out(db: Session, gen: Generation, *, user_id: str | None, locale: str | None) -> GenerationOut:
    req = dict(gen.request or {})
    images = [i for i in gen.images if i.deleted_at is None]
    region = req.get("region")
    prompts = req.get("prompts")
    return GenerationOut(
        id=gen.id,
        photo_id=gen.photo_id,
        scene_id=gen.scene_id,
        brief_id=gen.brief_id,
        mode=gen.mode,
        status=JobStatus(gen.status) if JobStatus.has(gen.status) else JobStatus.queued,
        quality=str(req.get("quality") or "draft"),
        variations=int(req.get("variations") or 1),
        seed=req.get("seed"),
        zone_ids=[str(z) for z in req.get("zone_ids") or []],
        region=RegionOut.model_validate(region) if isinstance(region, dict) else None,
        references=[ReferenceOut.model_validate(r) for r in req.get("references") or [] if isinstance(r, dict)],
        prompts=PromptsOut.model_validate(prompts) if isinstance(prompts, dict) else None,
        provider=gen.provider,
        model=gen.model,
        degraded=bool(req.get("degraded", False)),
        timing=dict(gen.timing or {}),
        error=_error_out(gen.error, locale),
        job_id=gen.job_id,
        images=images_out(db, sorted(images, key=lambda i: i.variation_index), user_id=user_id),
        created_by=gen.created_by,
        created_at=gen.created_at,
        updated_at=gen.updated_at,
    )
