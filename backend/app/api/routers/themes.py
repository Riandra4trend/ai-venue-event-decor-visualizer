"""Theme studio data (package B3, ARCHITECTURE §3 "B3 Themes & briefs").

* ``GET /themes`` (presets + organization themes; ``adat``, ``q``, ``scope``), ``GET /themes/{id}`` – any member;
  ``POST /themes`` (optionally cloned via ``source_theme_id``), ``PATCH|DELETE /themes/{id}`` – ``scene.write``,
  organization themes only (presets → 409 ``themes.preset_read_only``).
* ``GET /elements/schema`` – element controls per element type & zone, zones, moods, vocabularies.
* ``POST /briefs/parse`` (Gemini + ``search_catalog`` function calling; rules fallback),
  ``POST /briefs/from-theme`` – ``scene.write``; ``GET /briefs/{id}`` – ``event.read``;
  ``PATCH /briefs/{id}`` (validated full brief, palette propagation) – ``scene.write``.
* ``POST /references`` (multipart ``file``; privacy-masked before storage) – ``scene.write``;
  ``GET /references/{id}`` – ``event.read``.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import OrgContext, Pagination, get_ctx, get_db, pagination, require
from app.core.errors import PayloadTooLarge
from app.schemas.common import OkOut, Page
from app.schemas.themes import (
    BriefFromThemeIn,
    BriefParseIn,
    BriefUpdateIn,
    DesignBriefOut,
    ElementSchemaOut,
    ReferenceImageOut,
    ThemeCreate,
    ThemeOut,
    ThemeUpdate,
)
from app.services.themes import briefs as brief_service
from app.services.themes import references as reference_service
from app.services.themes import seed as _seed  # noqa: F401  (registers the preset seeding start-up hook)
from app.services.themes import themes as theme_service
from app.services.themes.element_schema import element_schema_payload

router = APIRouter(tags=["themes"])

IdPath = Annotated[str, Path(min_length=1, max_length=64)]


# ---------------------------------------------------------------------------------------------
# themes (DV-FR-20)
# ---------------------------------------------------------------------------------------------
@router.get("/themes", response_model=Page[ThemeOut])
def list_themes(
    ctx: Annotated[OrgContext, Depends(get_ctx)],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Pagination, Depends(pagination)],
    adat: Annotated[str | None, Query(max_length=32, description="Filter by adat (jawa, sunda, minang, …)")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search in name, description, key, tags")] = None,
    scope: Annotated[Literal["all", "presets", "org"], Query(description="all | presets | org")] = "all",
) -> dict[str, Any]:
    """Global presets and the organization's own themes (own themes first, then presets by sort order)."""
    rows = theme_service.list_themes(db, ctx, adat=adat, q=q, scope=scope)
    items = [theme_service.theme_out(t, ctx.locale) for t in rows[page.offset: page.offset + page.limit]]
    return page.page(items, len(rows))


@router.get("/themes/{theme_id}", response_model=ThemeOut)
def get_theme(
    theme_id: IdPath,
    ctx: Annotated[OrgContext, Depends(get_ctx)],
    db: Annotated[Session, Depends(get_db)],
) -> ThemeOut:
    """A preset or one of the organization's themes (other organizations' themes → 404)."""
    return theme_service.theme_out(theme_service.get_theme_or_404(db, ctx, theme_id), ctx.locale)


@router.post("/themes", response_model=ThemeOut, status_code=status.HTTP_201_CREATED)
def create_theme(
    body: ThemeCreate,
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> ThemeOut:
    """Create an organization theme; with ``source_theme_id`` it starts as a copy of a preset or own theme."""
    theme = theme_service.create_theme(db, ctx, body)
    db.commit()
    db.refresh(theme)
    return theme_service.theme_out(theme, ctx.locale)


@router.patch("/themes/{theme_id}", response_model=ThemeOut)
def update_theme(
    theme_id: IdPath,
    body: ThemeUpdate,
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> ThemeOut:
    """Update an organization theme (presets are read-only → 409 ``themes.preset_read_only``)."""
    theme = theme_service.update_theme(db, ctx, theme_service.get_writable_theme(db, ctx, theme_id), body)
    db.commit()
    db.refresh(theme)
    return theme_service.theme_out(theme, ctx.locale)


@router.delete("/themes/{theme_id}", response_model=OkOut)
def delete_theme(
    theme_id: IdPath,
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> OkOut:
    """Delete an organization theme (presets → 409). Scenes and briefs keep their copied design."""
    theme_service.delete_theme(db, ctx, theme_service.get_writable_theme(db, ctx, theme_id))
    db.commit()
    return OkOut()


# ---------------------------------------------------------------------------------------------
# element controls (DV-FR-23/26)
# ---------------------------------------------------------------------------------------------
@router.get("/elements/schema", response_model=ElementSchemaOut)
def get_element_schema(ctx: Annotated[OrgContext, Depends(get_ctx)]) -> dict[str, Any]:
    """Element control definitions per element type & zone, zones, mood presets and vocabularies (en + id)."""
    return element_schema_payload()


# ---------------------------------------------------------------------------------------------
# design briefs (DV-FR-21/22)
# ---------------------------------------------------------------------------------------------
@router.post("/briefs/parse", response_model=DesignBriefOut, status_code=status.HTTP_201_CREATED)
def parse_brief(
    body: BriefParseIn,
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> DesignBriefOut:
    """Free-text brief (ID/EN) → structured design brief (Gemini with catalog search; rules fallback)."""
    brief, revision = brief_service.parse_brief(db, ctx, body)
    return brief_service.brief_out(brief, scene_revision=revision)


@router.post("/briefs/from-theme", response_model=DesignBriefOut, status_code=status.HTTP_201_CREATED)
def create_brief_from_theme(
    body: BriefFromThemeIn,
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> DesignBriefOut:
    """Structured brief built from a preset or organization theme (``corporate_brand`` uses brand colors)."""
    brief, revision = brief_service.brief_from_theme(db, ctx, body)
    return brief_service.brief_out(brief, scene_revision=revision)


@router.get("/briefs/{brief_id}", response_model=DesignBriefOut)
def get_brief(
    brief_id: IdPath,
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> DesignBriefOut:
    """A design brief of the organization."""
    return brief_service.brief_out(brief_service.get_brief_or_404(db, ctx, brief_id))


@router.patch("/briefs/{brief_id}", response_model=DesignBriefOut)
def update_brief(
    brief_id: IdPath,
    body: BriefUpdateIn,
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> DesignBriefOut:
    """Replace the structured brief (validated; palette picker DV-FR-22). Linked scenes get a new revision."""
    brief, revision = brief_service.update_brief(db, ctx, brief_service.get_brief_or_404(db, ctx, brief_id), body)
    return brief_service.brief_out(brief, scene_revision=revision)


# ---------------------------------------------------------------------------------------------
# reference images (DV-FR-27)
# ---------------------------------------------------------------------------------------------
def _read_upload(file: UploadFile) -> bytes:
    settings = get_settings()
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise PayloadTooLarge("payload_too_large", params={"max_mb": settings.MAX_UPLOAD_MB},
                              details={"max_bytes": settings.max_upload_bytes})
    return data


@router.post("/references", response_model=ReferenceImageOut, status_code=status.HTTP_201_CREATED)
def create_reference(
    file: Annotated[UploadFile, File(description="Inspiration photo (JPEG, PNG, WebP or HEIC)")],
    ctx: Annotated[OrgContext, Depends(require("scene.write"))],
    db: Annotated[Session, Depends(get_db)],
    source: Annotated[Literal["upload", "camera"], Form(description="upload | camera")] = "upload",
) -> ReferenceImageOut:
    """Inspiration image → people masked → stored → palette (k=6) and element cues (rules; Gemini when allowed)."""
    ref = reference_service.create_reference(db, ctx, _read_upload(file), source=source)
    db.commit()
    db.refresh(ref)
    return reference_service.reference_out(ref, ctx.locale)


@router.get("/references/{reference_id}", response_model=ReferenceImageOut)
def get_reference(
    reference_id: IdPath,
    ctx: Annotated[OrgContext, Depends(require("event.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> ReferenceImageOut:
    """A reference image of the organization (signed URLs, palette, cues)."""
    return reference_service.reference_out(theme_service.get_reference_or_404(db, ctx, reference_id), ctx.locale)
