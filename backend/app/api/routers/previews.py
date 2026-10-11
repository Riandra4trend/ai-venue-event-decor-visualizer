"""Preview pipeline endpoints (B5; ARCHITECTURE §3 "B5 Previews", PRD DV-FR-24/25/31/40/41/70–73).

* ``POST /previews`` (``ai.generate``; photo access ≥ use) → ``{generation, job}`` (202; poll the job or
  ``GET /previews/{id}``)
* ``GET /previews/{generation_id}`` — request, status, timing and images
* ``GET /photos/{photo_id}/previews?scene_id=&kind=`` — the organization's images of a photo (paginated)
* ``GET|DELETE /images/{image_id}`` — one image (labeled URLs only) / soft delete (409 while an option uses it)
* ``POST /images/{image_id}/zoom`` — 2× upscaled, labeled detail crop (cached per rect)
* ``POST /images/{image_id}/ratings`` — the current user's rating (upsert)
* ``GET /images/{image_id}/export`` — labeled JPEG with XMP provenance (+ C2PA when configured)
* ``POST /photos/{photo_id}/recolor`` (``ai.generate`` or ``scene.write``) — instant recolor, synchronous
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.routers.jobs import job_out
from app.core.deps import OrgContext, Pagination, get_ctx, get_db, pagination, require
from app.db.models.preview import Generation
from app.files import content_disposition
from app.schemas.common import OkOut, Page
from app.schemas.previews import (
    DetailCropOut,
    GeneratedImageOut,
    GenerationOut,
    PreviewCreate,
    PreviewCreateOut,
    PreviewRatingOut,
    RatingIn,
    RecolorIn,
    RecolorOut,
    ZoomIn,
)
from app.services.previews.common import (
    generation_out,
    get_generation_or_404,
    get_image_or_404,
    image_out,
    images_out,
    rating_out,
    sync_generation_status,
)
from app.services.previews.create import create_preview as create_preview_request
from app.services.previews.export import export_image
from app.services.previews.manage import delete_image, list_photo_images, upsert_rating
from app.services.previews.recolor import recolor_photo as recolor_photo_service
from app.services.previews.zoom import crop_size, zoom_image
from app.storage import get_storage

router = APIRouter(tags=["previews"])

Ctx = Annotated[OrgContext, Depends(get_ctx)]
Db = Annotated[Session, Depends(get_db)]


@router.post("/previews", response_model=PreviewCreateOut, status_code=status.HTTP_202_ACCEPTED,
             operation_id="create_preview")
def create_preview(body: PreviewCreate, ctx: Annotated[OrgContext, Depends(require("ai.generate"))],
                   db: Db) -> PreviewCreateOut:
    """Generate 1–4 themed variations of a venue photo (catalog, inspiration or region edit).

    The job ``preview.generate`` renders, verifies (structure check), labels and stores the images; poll
    ``GET /jobs/{job.id}`` or ``GET /previews/{generation.id}``.
    """
    gen, job = create_preview_request(db, ctx, body)
    return PreviewCreateOut(generation=generation_out(db, gen, user_id=ctx.user.id, locale=ctx.locale),
                            job=job_out(job, ctx.locale))


@router.get("/previews/{generation_id}", response_model=GenerationOut, operation_id="get_preview")
def get_preview(generation_id: str, ctx: Ctx, db: Db) -> GenerationOut:
    """A preview request with its status, timing, prompts and (labeled) images."""
    gen = get_generation_or_404(db, ctx, generation_id)
    if sync_generation_status(db, gen):
        db.commit()
    return generation_out(db, gen, user_id=ctx.user.id, locale=ctx.locale)


@router.get("/photos/{photo_id}/previews", response_model=Page[GeneratedImageOut], operation_id="list_photo_previews")
def list_photo_previews(
    photo_id: str,
    ctx: Ctx,
    db: Db,
    page: Annotated[Pagination, Depends(pagination)],
    scene_id: Annotated[str | None, Query(max_length=64, description="Only images of this option")] = None,
    kind: Annotated[str | None, Query(pattern="^(preview|recolor|region_edit)$")] = None,
) -> dict[str, Any]:
    """The organization's preview / recolor / region-edit images of a photo, newest first."""
    rows, total = list_photo_images(db, ctx, photo_id, page, scene_id=scene_id, kind=kind)
    return page.page(images_out(db, rows, user_id=ctx.user.id), total)


@router.get("/images/{image_id}", response_model=GeneratedImageOut, operation_id="get_preview_image")
def get_preview_image(image_id: str, ctx: Ctx, db: Db) -> GeneratedImageOut:
    """One image: signed URLs, structure check, catalog fidelity, provenance, ratings."""
    return image_out(db, get_image_or_404(db, ctx, image_id), user_id=ctx.user.id)


@router.delete("/images/{image_id}", response_model=OkOut, operation_id="delete_preview_image")
def delete_preview_image(image_id: str, ctx: Annotated[OrgContext, Depends(require("ai.generate"))], db: Db) -> OkOut:
    """Soft-delete an image (409 ``previews.image_in_use`` while an option shows it as an area image)."""
    delete_image(db, ctx, get_image_or_404(db, ctx, image_id))
    return OkOut()


@router.post("/images/{image_id}/zoom", response_model=DetailCropOut, operation_id="zoom_preview_image")
def zoom_preview_image(image_id: str, body: ZoomIn, ctx: Ctx, db: Db) -> DetailCropOut:
    """2× upscaled, labeled detail crop of ``rect = [x, y, w, h]`` (normalized); repeated rects are cached."""
    image = get_image_or_404(db, ctx, image_id)
    detail, cached = zoom_image(db, image, body.rect)
    width, height = crop_size(detail, image)
    return DetailCropOut(id=detail.id, image_id=image.id, rect=[float(v) for v in detail.rect], scale=detail.scale,
                         url=get_storage().url(detail.image_key), width=width, height=height, cached=cached,
                         created_at=detail.created_at)


@router.post("/images/{image_id}/ratings", response_model=PreviewRatingOut, operation_id="rate_preview_image")
def rate_preview_image(image_id: str, body: RatingIn, ctx: Ctx, db: Db) -> PreviewRatingOut:
    """Rate an image ("this is our venue" / "we can build this"); one rating per user, updated in place."""
    image = get_image_or_404(db, ctx, image_id)
    return rating_out(upsert_rating(db, ctx, image, body))


@router.get(
    "/images/{image_id}/export",
    response_class=Response,
    operation_id="export_preview_image",
    responses={
        200: {
            "description": "Labeled JPEG with XMP provenance (and a C2PA manifest when configured). The header "
            "X-Content-Credentials is 'c2pa' or 'xmp'.",
            "content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def export_preview_image(image_id: str, ctx: Ctx, db: Db) -> Response:
    """Download a preview with content credentials (DV-FR-73)."""
    image = get_image_or_404(db, ctx, image_id)
    generation = db.get(Generation, image.generation_id) if image.generation_id else None
    mode = "recolor" if image.kind == "recolor" else (generation.mode if generation else "catalog")
    data, filename, signed = export_image(image, mode)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={
            "Content-Disposition": content_disposition(filename),
            "Cache-Control": "private, no-store",
            "X-Content-Credentials": "c2pa" if signed else "xmp",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/photos/{photo_id}/recolor", response_model=RecolorOut, status_code=status.HTTP_201_CREATED,
             operation_id="recolor_photo")
def recolor_photo(photo_id: str, body: RecolorIn, ctx: Ctx, db: Db) -> RecolorOut:
    """Instant recolor of zones (canonical OKLab formula, 2-px feathered masks) → labeled image (< 1 s)."""
    gen, image, elapsed = recolor_photo_service(db, ctx, photo_id, body)
    return RecolorOut(generation_id=gen.id, image=image_out(db, image, user_id=ctx.user.id), elapsed_ms=elapsed)
