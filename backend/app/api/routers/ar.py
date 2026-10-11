"""AR scenes, live sync, placement assist, offline manifests, captures and pilot metrics (package B9).

* ``GET /scenes/{id}/ar`` (``event.read``) – AR package (§4.17); ``can_edit`` = ``ar.edit``
* ``GET /public/share/{token}/scenes/{scene_id}/ar`` – AR package for share viewers (link permission
  ``view_ar``; the scene must be client-visible and allowed by the link; ``can_edit`` is always false)
* ``WS /ws/scenes/{scene_id}`` – live sync (§5.9; protocol and close codes in ``app/services/ar/live.py``)
* ``POST /scenes/{id}/assist`` (``ar.edit``) – placement request → proposed ops (Gemini, rules fallback)
* ``GET /scenes/{id}/offline-manifest`` (``event.read``) and ``GET /public/share/{token}/scenes/{scene_id}/
  offline-manifest`` (``view_ar``) – URLs to pre-cache before a venue visit (24 h signed URLs)
* ``POST|GET /scenes/{id}/captures`` (``event.read``), ``DELETE /scenes/{id}/captures/{capture_id}`` (the
  author or ``scene.write``) – "AR preview" screenshots (people masked before storage)
* ``GET /metrics/pilot?from=&to=`` (``metrics.read``) – PRD goal metrics
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile, WebSocket, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import OrgContext, Pagination, ShareContext, get_db, get_share_ctx, pagination, require
from app.core.errors import Forbidden, NotFound, PayloadTooLarge, ValidationFailed
from app.db.models.event import Event, Scene, SceneCapture
from app.schemas.ar import ArPackageOut, AssistIn, AssistOut, CaptureOut, OfflineManifestOut, PilotMetricsOut
from app.schemas.common import OkOut, Page
from app.services.access import get_scene_or_404
from app.services.ar.assist import assist
from app.services.ar.captures import delete_capture, store_capture
from app.services.ar.common import share_scene_visible
from app.services.ar.live import serve_socket
from app.services.ar.manifest import build_manifest
from app.services.ar.metrics import compute_pilot_metrics
from app.services.ar.package import build_package
from app.storage import get_storage

router = APIRouter(tags=["ar"])

SceneId = Annotated[str, Path(min_length=1, max_length=64, description="Scene (option) id")]


def _vendor_scene(db: Session, ctx: OrgContext, scene_id: str) -> tuple[Scene, Event]:
    scene = get_scene_or_404(db, ctx, scene_id)
    event = db.get(Event, scene.event_id)
    if event is None:  # pragma: no cover - FK guarantees existence
        raise NotFound("scene.not_found")
    return scene, event


def _shared_scene(db: Session, share: ShareContext, scene_id: str) -> Scene:
    share.require("view_ar")
    scene = db.get(Scene, scene_id)
    if scene is None or not share_scene_visible(share.link, scene):
        raise NotFound("scene.not_found")
    return scene


def _capture_out(capture: SceneCapture, privacy: dict[str, int] | None = None) -> CaptureOut:
    return CaptureOut(
        id=capture.id,
        scene_id=capture.scene_id,
        kind=capture.kind,  # type: ignore[arg-type]
        url=get_storage().url(capture.image_key),
        created_at=capture.created_at,
        created_by=capture.created_by,
        privacy=privacy,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------------------------
# AR package
# ---------------------------------------------------------------------------------------------
@router.get("/scenes/{scene_id}/ar", response_model=ArPackageOut)
def get_scene_ar_package(
    scene_id: SceneId,
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """AR package of an option: items in venue coordinates, markers, alignment points, twin, lighting."""
    scene, event = _vendor_scene(db, ctx, scene_id)
    return build_package(db, scene, event, org_id=ctx.org.id, can_edit=ctx.can("ar.edit"), public=False)


@router.get("/public/share/{token}/scenes/{scene_id}/ar", response_model=ArPackageOut)
def get_shared_scene_ar_package(
    scene_id: SceneId,
    share: Annotated[ShareContext, Depends(get_share_ctx)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """AR package for share viewers (view only; link permission ``view_ar``)."""
    scene = _shared_scene(db, share, scene_id)
    return build_package(db, scene, share.event, org_id=share.org.id, can_edit=False, public=True, link=share.link)


@router.websocket("/ws/scenes/{scene_id}")
async def scene_live_sync(websocket: WebSocket, scene_id: str) -> None:
    """Live multi-device sync of a scene (ARCHITECTURE §5.9)."""
    await serve_socket(websocket, scene_id)


# ---------------------------------------------------------------------------------------------
# placement assist
# ---------------------------------------------------------------------------------------------
@router.post("/scenes/{scene_id}/assist", response_model=AssistOut)
def assist_scene_placement(
    scene_id: SceneId,
    body: AssistIn,
    ctx: Annotated[OrgContext, Depends(require("ar.edit"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    """Map a typed/spoken placement request to **proposed** ops (nothing is applied)."""
    scene, event = _vendor_scene(db, ctx, scene_id)
    return assist(db, scene=scene, event=event, org=ctx.org, text=body.text, locale=body.locale or ctx.locale)


# ---------------------------------------------------------------------------------------------
# offline manifest
# ---------------------------------------------------------------------------------------------
@router.get("/scenes/{scene_id}/offline-manifest", response_model=OfflineManifestOut)
def get_scene_offline_manifest(
    scene_id: SceneId,
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
    include_options: Annotated[bool, Query(description="Also cache the other options (A/B/C switcher)")] = False,
) -> dict[str, Any]:
    """URLs (AR package + GLB/USDZ/cut-outs/marker posters/twin) to pre-cache before a venue visit."""
    scene, event = _vendor_scene(db, ctx, scene_id)
    return build_manifest(db, scene, event, org_id=ctx.org.id, public=False, include_options=include_options)


@router.get("/public/share/{token}/scenes/{scene_id}/offline-manifest", response_model=OfflineManifestOut)
def get_shared_scene_offline_manifest(
    scene_id: SceneId,
    share: Annotated[ShareContext, Depends(get_share_ctx)],
    db: Annotated[Session, Depends(get_db)],
    include_options: Annotated[bool, Query(description="Also cache the other visible options")] = False,
) -> dict[str, Any]:
    """Offline manifest for share viewers (link permission ``view_ar``)."""
    scene = _shared_scene(db, share, scene_id)
    return build_manifest(db, scene, share.event, org_id=share.org.id, public=True, link=share.link,
                          include_options=include_options)


# ---------------------------------------------------------------------------------------------
# captures
# ---------------------------------------------------------------------------------------------
@router.post("/scenes/{scene_id}/captures", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
def create_scene_capture(
    scene_id: SceneId,
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File(description="JPEG/PNG/WebP/HEIC screenshot")],
    kind: Annotated[Literal["ar_screenshot", "3d_screenshot"], Form()] = "ar_screenshot",
) -> CaptureOut:
    """Store an AR / 3D screenshot: people are masked first, then the "AR preview" badge is burned in."""
    scene, event = _vendor_scene(db, ctx, scene_id)
    settings = get_settings()
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise PayloadTooLarge("payload_too_large", params={"max_mb": settings.MAX_UPLOAD_MB})
    capture, privacy = store_capture(db, scene=scene, event=event, org_id=ctx.org.id, user_id=ctx.user.id, data=data,
                                     kind=kind)
    return _capture_out(capture, privacy)


@router.get("/scenes/{scene_id}/captures", response_model=Page[CaptureOut])
def list_scene_captures(
    scene_id: SceneId,
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Pagination, Depends(pagination)],
) -> dict[str, Any]:
    """Captures of an option, newest first."""
    scene, _event = _vendor_scene(db, ctx, scene_id)
    base = select(SceneCapture).where(SceneCapture.scene_id == scene.id, SceneCapture.org_id == ctx.org.id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(
        base.order_by(SceneCapture.created_at.desc(), SceneCapture.id.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return page.page([_capture_out(c) for c in rows], total)


@router.delete("/scenes/{scene_id}/captures/{capture_id}", response_model=OkOut)
def delete_scene_capture(
    scene_id: SceneId,
    capture_id: Annotated[str, Path(min_length=1, max_length=64)],
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> OkOut:
    """Delete a capture (its author, or members with ``scene.write``)."""
    scene, _event = _vendor_scene(db, ctx, scene_id)
    capture = db.get(SceneCapture, capture_id)
    if capture is None or capture.scene_id != scene.id or capture.org_id != ctx.org.id:
        raise NotFound("ar.capture_not_found")
    if capture.created_by != ctx.user.id and not ctx.can("scene.write"):
        raise Forbidden("auth.forbidden", details={"missing": ["scene.write"]})
    delete_capture(db, capture)
    return OkOut()


# ---------------------------------------------------------------------------------------------
# pilot metrics
# ---------------------------------------------------------------------------------------------
@router.get("/metrics/pilot", response_model=PilotMetricsOut)
def get_pilot_metrics(
    ctx: Annotated[OrgContext, Depends(require("metrics.read"))],
    db: Annotated[Session, Depends(get_db)],
    date_from: Annotated[date | None, Query(alias="from", description="First day (inclusive, org time zone)")] = None,
    date_to: Annotated[date | None, Query(alias="to", description="Last day (inclusive, org time zone)")] = None,
) -> dict[str, Any]:
    """PRD pilot goal metrics with their targets (empty data → nulls)."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationFailed("ar.metrics_invalid_period", details={"from": str(date_from), "to": str(date_to)})
    return compute_pilot_metrics(db, ctx.org.id, date_from=date_from, date_to=date_to, tz_name=ctx.org.timezone)
