"""Listing, soft-deleting and rating preview images."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit_ctx
from app.core.deps import OrgContext, Pagination
from app.core.errors import Conflict
from app.core.timeutil import utcnow
from app.db.models.event import Event, Scene
from app.db.models.preview import GeneratedImage, PreviewRating
from app.db.models.venue import VenuePhoto
from app.schemas.previews import RatingIn
from app.services.access import get_photo_or_404

__all__ = ["delete_image", "list_photo_images", "scenes_using_image", "upsert_rating"]


def list_photo_images(db: Session, ctx: OrgContext, photo_id: str, page: Pagination, *, scene_id: str | None = None,
                      kind: str | None = None) -> tuple[list[GeneratedImage], int]:
    """The organization's non-deleted images of a photo (newest first), optionally of one scene / kind."""
    photo = get_photo_or_404(db, ctx, photo_id, need="view")
    filters = [GeneratedImage.photo_id == photo.id, GeneratedImage.org_id == ctx.org.id,
               GeneratedImage.deleted_at.is_(None)]
    if scene_id:
        filters.append(GeneratedImage.scene_id == scene_id)
    if kind:
        filters.append(GeneratedImage.kind == kind)
    total = int(db.scalar(select(func.count(GeneratedImage.id)).where(*filters)) or 0)
    rows = db.scalars(
        select(GeneratedImage).where(*filters)
        .order_by(GeneratedImage.created_at.desc(), GeneratedImage.variation_index, GeneratedImage.id)
        .limit(page.limit).offset(page.offset)
    ).all()
    return list(rows), total


def scenes_using_image(db: Session, org_id: str, image: GeneratedImage) -> list[str]:
    """Ids of non-deleted scenes whose ``data.area_previews`` points at ``image``."""
    photo = db.get(VenuePhoto, image.photo_id)
    stmt = (
        select(Scene)
        .join(Event, Event.id == Scene.event_id)
        .where(Event.org_id == org_id, Scene.deleted_at.is_(None), Event.deleted_at.is_(None))
    )
    if photo is not None:
        stmt = stmt.where(Event.venue_id == photo.venue_id)
    out = []
    for scene in db.scalars(stmt).all():
        data = scene.data if isinstance(scene.data, dict) else {}
        previews = data.get("area_previews") if isinstance(data.get("area_previews"), dict) else {}
        for value in previews.values():
            if isinstance(value, dict) and value.get("image_id") == image.id:
                out.append(scene.id)
                break
    return out


def delete_image(db: Session, ctx: OrgContext, image: GeneratedImage) -> None:
    """Soft delete; 409 ``previews.image_in_use`` while an option shows it as an area image."""
    users = scenes_using_image(db, ctx.org.id, image)
    if users:
        raise Conflict("previews.image_in_use", details={"scene_ids": users})
    image.deleted_at = utcnow()
    audit_ctx(db, ctx, action="preview.image_delete", entity_type="generated_image", entity_id=image.id,
              data={"photo_id": image.photo_id, "generation_id": image.generation_id, "kind": image.kind})
    db.commit()


def upsert_rating(db: Session, ctx: OrgContext, image: GeneratedImage, body: RatingIn) -> PreviewRating:
    """Create or update the current user's rating (only the fields sent are changed)."""
    values: dict[str, Any] = {k: getattr(body, k) for k in body.model_fields_set}
    if "comment" in values and values["comment"] is not None:
        values["comment"] = values["comment"].strip() or None
    rating = db.scalar(select(PreviewRating).where(PreviewRating.image_id == image.id,
                                                   PreviewRating.user_id == ctx.user.id))
    if rating is None:
        rating = PreviewRating(image_id=image.id, user_id=ctx.user.id, **values)
        db.add(rating)
        try:
            db.commit()
        except IntegrityError:  # concurrent first rating by the same user: update instead
            db.rollback()
            rating = db.scalar(select(PreviewRating).where(PreviewRating.image_id == image.id,
                                                           PreviewRating.user_id == ctx.user.id))
            if rating is None:  # pragma: no cover
                raise
            for key, value in values.items():
                setattr(rating, key, value)
            db.commit()
    else:
        for key, value in values.items():
            setattr(rating, key, value)
        db.commit()
    db.refresh(rating)
    return rating
