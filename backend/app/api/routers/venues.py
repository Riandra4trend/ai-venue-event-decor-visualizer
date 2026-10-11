"""Package B1 – venues & capture (ARCHITECTURE §3 "B1"; DV-FR-01/02/03/04/74/90/94/95/100/102).

Permissions (§2.6) + venue access levels (§2.6 ``app.services.access``):

* reads need ``venue.read`` and level ``view``; venue edits ``venue.write`` + ``edit``; delete, rights and twin
  uploads ``venue.write`` + ``owner``; shares ``venue.share`` + ``owner``;
* photo uploads ``venue.write`` + ``use``; photo edits/re-analysis ``edit`` on the photo (grantees fully manage
  their own uploads); photo delete: uploader organization or venue owner;
* markers, alignment points and the frame: ``venue.write`` + ``edit`` – on an **official** venue only the owner
  organization may change them (403 ``venue.official_read_only``); the twin of an official venue is visible
  read-only to grantees, otherwise only to the owner.

Other organizations' and deleted venues are 404 (never revealed). Uploads are checked against their size limit from
``Content-Length`` before the multipart body is parsed and again after reading (413 ``payload_too_large``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routers.jobs import job_out
from app.core.deps import OrgContext, Pagination, get_db, pagination, require
from app.core.enums import EventType, ShotType, VenueType
from app.core.errors import Forbidden, NotFound
from app.db.models.venue import Venue, VenueMarker
from app.files import content_disposition
from app.schemas.common import JobOut, OkOut, Page
from app.schemas.venues import (
    AlignmentPointIn,
    AlignmentPointOut,
    AlignmentPointUpdate,
    FrameIn,
    FrameOut,
    MarkerCreate,
    MarkerOut,
    MarkerUpdate,
    PhotoOut,
    PhotoRightsIn,
    PhotoRightsOut,
    PhotoUpdate,
    PhotoUploadOut,
    ShotListOut,
    TwinOut,
    VenueCreate,
    VenueOut,
    VenueShareIn,
    VenueShareOut,
    VenueSummaryOut,
    VenueUpdate,
)
from app.services.access import get_photo_or_404, get_venue_or_404, venue_access_level
from app.services.venues import alignment as alignment_svc
from app.services.venues import markers as marker_svc
from app.services.venues import photos as photo_svc
from app.services.venues import rights as rights_svc
from app.services.venues import sharing as sharing_svc
from app.services.venues import twins as twin_svc
from app.services.venues import venues as venue_svc
from app.services.venues.common import (
    MAX_DOCUMENT_BYTES,
    MAX_TWIN_BYTES,
    check_content_length,
    count,
    delete_keys,
    max_photo_bytes,
    read_upload,
)
from app.services.venues.shotlists import shot_list

_UPLOAD_LIMIT_ATTR = "_venues_upload_limit"


def upload_limit(limit: Callable[[], int]) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Mark an endpoint whose request body must not exceed ``limit()`` bytes (+ multipart framing)."""

    def mark(fn: Callable[..., Any]) -> Callable[..., Any]:
        setattr(fn, _UPLOAD_LIMIT_ATTR, limit)
        return fn

    return mark


class _UploadLimitRoute(APIRoute):
    """Rejects oversized uploads from ``Content-Length`` *before* FastAPI parses the multipart body."""

    def get_route_handler(self) -> Callable[[Request], Any]:
        handler = super().get_route_handler()
        limit = getattr(self.endpoint, _UPLOAD_LIMIT_ATTR, None)
        if limit is None:
            return handler

        async def guarded(request: Request) -> Response:
            check_content_length(request.headers.get("content-length"), limit())
            return await handler(request)

        return guarded


router = APIRouter(tags=["venues"], route_class=_UploadLimitRoute)

ReadCtx = Annotated[OrgContext, Depends(require("venue.read"))]
WriteCtx = Annotated[OrgContext, Depends(require("venue.write"))]
ShareCtx = Annotated[OrgContext, Depends(require("venue.share"))]
DB = Annotated[Session, Depends(get_db)]
PageDep = Annotated[Pagination, Depends(pagination)]


def _level(db: Session, ctx: OrgContext, venue: Venue) -> str:
    return venue_access_level(db, ctx.org.id, venue) or "view"


def _venue_for_structure_edit(db: Session, ctx: OrgContext, venue_id: str) -> tuple[Venue, str]:
    """Venue whose markers / alignment points / frame the caller may change (``edit``; owner if official)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="edit")
    level = _level(db, ctx, venue)
    if venue.is_official and level != "owner":
        raise Forbidden("venue.official_read_only", details={"level": level, "need": "owner"})
    return venue, level


# =============================================================================================
# shot lists
# =============================================================================================
@router.get("/shot-lists/{event_type}", response_model=ShotListOut)
def get_shot_list(event_type: EventType, ctx: ReadCtx) -> ShotListOut:
    """Guided capture shot list for an event type (DV-FR-01) with empty-venue guidance (DV-FR-03)."""
    return ShotListOut.model_validate(shot_list(event_type))


# =============================================================================================
# venues
# =============================================================================================
@router.get("/venues", response_model=Page[VenueSummaryOut])
def list_venues(
    ctx: ReadCtx,
    db: DB,
    page: PageDep,
    scope: Annotated[Literal["mine", "shared", "all"], Query(description="mine = owned, shared = shared with you")] = "all",
    q: Annotated[str | None, Query(max_length=100, description="Search name, address, city")] = None,
    city: Annotated[str | None, Query(max_length=120)] = None,
    venue_type: VenueType | None = None,
    sort: Literal["name", "updated_at"] = "updated_at",
    order: Annotated[Literal["asc", "desc"] | None, Query(description="Default: asc for name, desc for updated_at")] = None,
) -> dict[str, Any]:
    """Venue library (owned and shared venues)."""
    rows, total = venue_svc.list_venues(
        db, ctx, scope=scope, q=q, city=city, venue_type=venue_type, sort=sort, order=order,
        limit=page.limit, offset=page.offset,
    )
    return page.page(venue_svc.summaries(db, ctx, rows), total)


@router.post("/venues", response_model=VenueOut, status_code=status.HTTP_201_CREATED)
def create_venue(body: VenueCreate, ctx: WriteCtx, db: DB) -> VenueOut:
    """Create a venue owned by the current organization."""
    venue = venue_svc.create_venue(db, ctx, body)
    return venue_svc.venue_out(db, ctx, venue, "owner")


@router.get("/venues/shared-with-me", response_model=Page[VenueSummaryOut])
def list_shared_venues(
    ctx: ReadCtx,
    db: DB,
    page: PageDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    sort: Literal["name", "updated_at"] = "updated_at",
    order: Literal["asc", "desc"] | None = None,
) -> dict[str, Any]:
    """Venues other organizations shared with the current organization (active shares)."""
    rows, total = venue_svc.list_venues(
        db, ctx, scope="shared", q=q, sort=sort, order=order, limit=page.limit, offset=page.offset
    )
    return page.page(venue_svc.summaries(db, ctx, rows), total)


@router.get("/venues/{venue_id}", response_model=VenueOut)
def get_venue(venue_id: str, ctx: ReadCtx, db: DB) -> VenueOut:
    """Venue detail with access level, photo counts per shot type, markers, twin and rights summary."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    return venue_svc.venue_out(db, ctx, venue, _level(db, ctx, venue))


@router.patch("/venues/{venue_id}", response_model=VenueOut)
def update_venue(venue_id: str, body: VenueUpdate, ctx: WriteCtx, db: DB) -> VenueOut:
    """Edit venue fields, dimensions and notes (``edit`` level); visibility / is_official need the owner."""
    venue = get_venue_or_404(db, ctx, venue_id, need="edit")
    level = _level(db, ctx, venue)
    venue = venue_svc.update_venue(db, ctx, venue, level, body)
    return venue_svc.venue_out(db, ctx, venue, level)


@router.delete("/venues/{venue_id}", response_model=OkOut)
def delete_venue(venue_id: str, ctx: WriteCtx, db: DB) -> OkOut:
    """Soft-delete a venue (owner). 409 ``venue.in_use`` while upcoming events use it."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    venue_svc.delete_venue(db, ctx, venue)
    return OkOut()


# =============================================================================================
# photo rights (DV-FR-74)
# =============================================================================================
@router.patch("/venues/{venue_id}/rights", response_model=PhotoRightsOut)
def update_venue_rights(venue_id: str, body: PhotoRightsIn, ctx: WriteCtx, db: DB) -> PhotoRightsOut:
    """Record photo ownership and reuse permission (owner; audited)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    venue = rights_svc.update_rights(db, ctx, venue, body)
    return venue_svc.rights_out(venue, full=True)


@router.post("/venues/{venue_id}/rights/document", response_model=PhotoRightsOut)
@upload_limit(lambda: MAX_DOCUMENT_BYTES)
def upload_rights_document(
    venue_id: str,
    file: Annotated[UploadFile, File(description="Permission document: PDF, JPEG or PNG, max 10 MB")],
    ctx: WriteCtx,
    db: DB,
) -> PhotoRightsOut:
    """Attach the signed permission document (owner; replaces the previous one; audited)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    data = read_upload(file, MAX_DOCUMENT_BYTES)
    venue = rights_svc.upload_document(db, ctx, venue, data)
    return venue_svc.rights_out(venue, full=True)


@router.delete("/venues/{venue_id}/rights/document", response_model=PhotoRightsOut)
def delete_rights_document(venue_id: str, ctx: WriteCtx, db: DB) -> PhotoRightsOut:
    """Remove the permission document (owner; audited)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    venue = rights_svc.delete_document(db, ctx, venue)
    return venue_svc.rights_out(venue, full=True)


# =============================================================================================
# sharing (DV-FR-02/94)
# =============================================================================================
@router.get("/venues/{venue_id}/shares", response_model=Page[VenueShareOut])
def list_venue_shares(
    venue_id: str,
    ctx: ShareCtx,
    db: DB,
    page: PageDep,
    include_revoked: bool = False,
) -> dict[str, Any]:
    """Organizations this venue is shared with (owner)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    rows, total = sharing_svc.list_shares(
        db, venue, include_revoked=include_revoked, limit=page.limit, offset=page.offset
    )
    return page.page(venue_svc.shares_out(db, rows), total)


@router.post(
    "/venues/{venue_id}/shares",
    response_model=VenueShareOut,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": VenueShareOut, "description": "The active share's permission was updated"}},
)
def grant_venue_share(venue_id: str, body: VenueShareIn, response: Response, ctx: ShareCtx, db: DB) -> VenueShareOut:
    """Share the venue with another organization (201), or change the permission of an active share (200)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    share, created = sharing_svc.grant_share(db, ctx, venue, body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return venue_svc.shares_out(db, [share])[0]


@router.delete("/venues/{venue_id}/shares/{share_id}", response_model=VenueShareOut)
def revoke_venue_share(venue_id: str, share_id: str, ctx: ShareCtx, db: DB) -> VenueShareOut:
    """Revoke a share (idempotent); the grantee loses access immediately."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    share = sharing_svc.revoke_share(db, ctx, venue, share_id)
    return venue_svc.shares_out(db, [share])[0]


# =============================================================================================
# photos (DV-FR-01/03)
# =============================================================================================
@router.get("/venues/{venue_id}/photos", response_model=Page[PhotoOut])
def list_venue_photos(
    venue_id: str,
    ctx: ReadCtx,
    db: DB,
    page: PageDep,
    shot_type: ShotType | None = None,
) -> dict[str, Any]:
    """Photos of a venue visible to the current organization (by ``sort_order``, ``created_at``)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    rows, total = photo_svc.list_photos(db, ctx, venue, shot_type=shot_type, limit=page.limit, offset=page.offset)
    return page.page(photo_svc.photos_out(db, rows, ctx.org.id), total)


@router.post("/venues/{venue_id}/photos", response_model=PhotoUploadOut, status_code=status.HTTP_201_CREATED)
@upload_limit(max_photo_bytes)
def upload_venue_photo(
    venue_id: str,
    file: Annotated[UploadFile, File(description="JPEG, PNG, WebP or HEIC photo (max MAX_UPLOAD_MB)")],
    ctx: WriteCtx,
    db: DB,
    shot_type: Annotated[ShotType, Form()] = ShotType.general,
    area_label: Annotated[str | None, Form(max_length=120)] = None,
    sort_order: Annotated[int | None, Form(ge=0, le=1_000_000)] = None,
) -> PhotoUploadOut:
    """Upload a venue photo (``use`` level). People are masked before anything is stored; then the
    ``photo.analyze`` job starts (``job_id``)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="use")
    data = read_upload(file, max_photo_bytes())
    label = area_label.strip() if isinstance(area_label, str) and area_label.strip() else None
    photo, job = photo_svc.upload_photo(
        db, ctx, venue, data, shot_type=shot_type, area_label=label, sort_order=sort_order
    )
    db.refresh(photo)
    zones = photo_svc.zones_counts(db, [photo.id]).get(photo.id, 0)
    out = photo_svc.photo_out(photo, ctx.org.id, zones)
    return PhotoUploadOut(**out.model_dump(), job_id=job.id if job is not None else None)


@router.get("/photos/{photo_id}", response_model=PhotoOut)
def get_venue_photo(photo_id: str, ctx: ReadCtx, db: DB) -> PhotoOut:
    """One photo (with its zone count)."""
    photo = get_photo_or_404(db, ctx, photo_id, need="view")
    zones = photo_svc.zones_counts(db, [photo.id]).get(photo.id, 0)
    return photo_svc.photo_out(photo, ctx.org.id, zones)


@router.patch("/photos/{photo_id}", response_model=PhotoOut)
def update_venue_photo(photo_id: str, body: PhotoUpdate, ctx: WriteCtx, db: DB) -> PhotoOut:
    """Change shot type, area label or sort order (``edit`` on the photo)."""
    photo = get_photo_or_404(db, ctx, photo_id, need="edit")
    photo = photo_svc.update_photo(db, photo, body)
    zones = photo_svc.zones_counts(db, [photo.id]).get(photo.id, 0)
    return photo_svc.photo_out(photo, ctx.org.id, zones)


@router.delete("/photos/{photo_id}", response_model=OkOut)
def delete_venue_photo(photo_id: str, ctx: WriteCtx, db: DB) -> OkOut:
    """Soft-delete a photo (uploader organization or venue owner)."""
    photo = get_photo_or_404(db, ctx, photo_id, need="view")
    photo_svc.delete_photo(db, ctx, photo)
    return OkOut()


@router.post("/photos/{photo_id}/reanalyze", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def reanalyze_venue_photo(photo_id: str, ctx: WriteCtx, db: DB) -> JobOut:
    """Run ``photo.analyze`` again (returns the already queued/running job when there is one)."""
    photo = get_photo_or_404(db, ctx, photo_id, need="edit")
    job = photo_svc.reanalyze_photo(db, ctx, photo)
    return job_out(job, ctx.locale)


# =============================================================================================
# markers (DV-FR-100/102)
# =============================================================================================
@router.get("/venues/{venue_id}/markers", response_model=Page[MarkerOut])
def list_venue_markers(venue_id: str, ctx: ReadCtx, db: DB, page: PageDep) -> dict[str, Any]:
    """Alignment markers of the venue (by code)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    stmt = select(VenueMarker).where(VenueMarker.venue_id == venue.id)
    total = count(db, stmt)
    rows = db.scalars(stmt.order_by(VenueMarker.code).limit(page.limit).offset(page.offset)).all()
    return page.page([marker_svc.marker_out(venue, m) for m in rows], total)


@router.post("/venues/{venue_id}/markers", response_model=MarkerOut, status_code=status.HTTP_201_CREATED)
def create_venue_marker(venue_id: str, body: MarkerCreate, ctx: WriteCtx, db: DB) -> MarkerOut:
    """Register a marker and render its poster (the venue's first marker becomes primary)."""
    venue, _ = _venue_for_structure_edit(db, ctx, venue_id)
    marker = marker_svc.create_marker(db, venue, body)
    return marker_svc.marker_out(venue, marker)


@router.patch("/venues/{venue_id}/markers/{marker_id}", response_model=MarkerOut)
def update_venue_marker(venue_id: str, marker_id: str, body: MarkerUpdate, ctx: WriteCtx, db: DB) -> MarkerOut:
    """Update code, kind, size, pose, mount, label or primary flag (poster re-rendered when needed)."""
    venue, _ = _venue_for_structure_edit(db, ctx, venue_id)
    marker = marker_svc.get_marker_or_404(db, venue, marker_id)
    marker = marker_svc.update_marker(db, venue, marker, body)
    return marker_svc.marker_out(venue, marker)


@router.delete("/venues/{venue_id}/markers/{marker_id}", response_model=OkOut)
def delete_venue_marker(venue_id: str, marker_id: str, ctx: WriteCtx, db: DB) -> OkOut:
    """Delete a marker (a deleted primary is replaced by the oldest remaining marker)."""
    venue, _ = _venue_for_structure_edit(db, ctx, venue_id)
    marker = marker_svc.get_marker_or_404(db, venue, marker_id)
    marker_svc.delete_marker(db, venue, marker)
    return OkOut()


def _commit_regenerated(db: Session, obsolete: list[str]) -> None:
    if db.dirty:
        db.commit()
    delete_keys(obsolete)


@router.get(
    "/venues/{venue_id}/markers/{marker_id}/print",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Printable A4 PDF (attachment)"}},
)
def print_venue_marker(venue_id: str, marker_id: str, ctx: ReadCtx, db: DB) -> Response:
    """A4 PDF: poster at exact physical size (tiled when larger than a page), crop marks, 10 cm scale bar,
    label, code, venue name, mounting instructions (en + id) and the AR link."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    marker = marker_svc.get_marker_or_404(db, venue, marker_id)
    pdf, obsolete = marker_svc.ensure_pdf(venue, marker)
    _commit_regenerated(db, obsolete)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition(marker_svc.pdf_filename(venue, marker)),
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/venues/{venue_id}/markers/{marker_id}/image",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}, "description": "Square poster PNG (1.6 × the code size)"}},
)
def get_venue_marker_image(venue_id: str, marker_id: str, ctx: ReadCtx, db: DB) -> Response:
    """Poster PNG (regenerated when missing)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    marker = marker_svc.get_marker_or_404(db, venue, marker_id)
    png, obsolete = marker_svc.ensure_poster(venue, marker)
    _commit_regenerated(db, obsolete)
    filename = marker_svc.pdf_filename(venue, marker).removesuffix(".pdf") + ".png"
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Content-Disposition": content_disposition(filename, "inline"),
            "Cache-Control": "private, no-store",
        },
    )


# =============================================================================================
# alignment points & frame (DV-FR-100/102)
# =============================================================================================
@router.get("/venues/{venue_id}/alignment-points", response_model=Page[AlignmentPointOut])
def list_alignment_points(venue_id: str, ctx: ReadCtx, db: DB, page: PageDep) -> dict[str, Any]:
    """Known floor points for two-point alignment."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    points = alignment_svc.list_points(db, venue)
    window = points[page.offset : page.offset + page.limit]
    return page.page([alignment_svc.point_out(p, ctx.locale) for p in window], len(points))


@router.post(
    "/venues/{venue_id}/alignment-points", response_model=AlignmentPointOut, status_code=status.HTTP_201_CREATED
)
def create_alignment_point(venue_id: str, body: AlignmentPointIn, ctx: WriteCtx, db: DB) -> AlignmentPointOut:
    """Add an alignment point (a warning is returned when it is not on the floor, |y| > 0.05 m)."""
    venue, _ = _venue_for_structure_edit(db, ctx, venue_id)
    point = alignment_svc.create_point(db, venue, body)
    return alignment_svc.point_out(point, ctx.locale)


@router.patch("/venues/{venue_id}/alignment-points/{point_id}", response_model=AlignmentPointOut)
def update_alignment_point(
    venue_id: str, point_id: str, body: AlignmentPointUpdate, ctx: WriteCtx, db: DB
) -> AlignmentPointOut:
    venue, _ = _venue_for_structure_edit(db, ctx, venue_id)
    point = alignment_svc.get_point_or_404(db, venue, point_id)
    point = alignment_svc.update_point(db, point, body)
    return alignment_svc.point_out(point, ctx.locale)


@router.delete("/venues/{venue_id}/alignment-points/{point_id}", response_model=OkOut)
def delete_alignment_point(venue_id: str, point_id: str, ctx: WriteCtx, db: DB) -> OkOut:
    venue, _ = _venue_for_structure_edit(db, ctx, venue_id)
    point = alignment_svc.get_point_or_404(db, venue, point_id)
    alignment_svc.delete_point(db, point)
    return OkOut()


@router.put("/venues/{venue_id}/frame", response_model=FrameOut)
def set_venue_frame(venue_id: str, body: FrameIn, ctx: WriteCtx, db: DB) -> FrameOut:
    """Choose the venue coordinate frame: none | marker (needs a primary marker) | twin (needs a twin) | manual."""
    venue, level = _venue_for_structure_edit(db, ctx, venue_id)
    return alignment_svc.set_frame(db, venue, level, body)


# =============================================================================================
# twin (DV-FR-04/95, P1)
# =============================================================================================
@router.post("/venues/{venue_id}/twin", response_model=TwinOut, status_code=status.HTTP_201_CREATED)
@upload_limit(lambda: MAX_TWIN_BYTES)
def upload_venue_twin(
    venue_id: str,
    file: Annotated[UploadFile, File(description="Binary glTF 2.0 (.glb), max 100 MB")],
    ctx: WriteCtx,
    db: DB,
    metadata: Annotated[
        str | None,
        Form(description='JSON {"units": "m|cm|mm", "up_axis": "Y|Z", "to_venue": [16 numbers, row-major], '
                         '"source": "prd2_import|upload"}'),
    ] = None,
) -> TwinOut:
    """Upload (or replace) the venue's 3D twin (owner)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    meta = twin_svc.parse_metadata(metadata)
    data = read_upload(file, MAX_TWIN_BYTES)
    twin = twin_svc.upload_twin(db, ctx, venue, data, meta)
    return twin_svc.twin_out(twin, "owner")


@router.get("/venues/{venue_id}/twin", response_model=TwinOut)
def get_venue_twin(venue_id: str, ctx: ReadCtx, db: DB) -> TwinOut:
    """The venue twin (GLB URL, metadata, bounds). Grantees see it only for official venues (read-only)."""
    venue = get_venue_or_404(db, ctx, venue_id, need="view")
    level = _level(db, ctx, venue)
    twin = twin_svc.visible_twin(db, venue, level, ready_only=False)
    if twin is None:
        raise NotFound("venue.twin_not_found")
    return twin_svc.twin_out(twin, level)


@router.delete("/venues/{venue_id}/twin", response_model=OkOut)
def delete_venue_twin(venue_id: str, ctx: WriteCtx, db: DB) -> OkOut:
    """Delete the twin (owner); a ``twin`` frame falls back to ``none``."""
    venue = get_venue_or_404(db, ctx, venue_id, need="owner")
    if not twin_svc.delete_twin(db, venue):
        raise NotFound("venue.twin_not_found")
    return OkOut()


__all__ = ["router", "upload_limit"]
