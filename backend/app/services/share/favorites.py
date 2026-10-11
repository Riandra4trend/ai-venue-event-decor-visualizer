"""Client favorites board (DV-FR-54).

A voter marks area preview images of visible options (with an optional note). The board lists the voter's
favorites grouped by option, then by area, in page order. Favorites whose image is no longer visible
(option hidden, preview replaced or deleted) are kept but not shown.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import ShareContext
from app.core.errors import NotFound
from app.db.models.share import Favorite, Voter
from app.schemas.share import (
    FavoriteAreaOut,
    FavoriteCreate,
    FavoriteGroupOut,
    FavoriteOut,
    FavoritesBoardOut,
)
from app.services.share.common import UrlSigner
from app.services.share.view import ShareView, build_share_view, preview_out


def _favorite_counts(db: Session, event_id: str, image_ids: list[str]) -> dict[str, int]:
    if not image_ids:
        return {}
    rows = db.execute(
        select(Favorite.image_id, func.count(Favorite.id))
        .where(Favorite.event_id == event_id, Favorite.image_id.in_(image_ids))
        .group_by(Favorite.image_id)
    ).all()
    return {image_id: int(count) for image_id, count in rows}


def _favorite_out(fav: Favorite, view: ShareView, signer: UrlSigner, count: int) -> FavoriteOut | None:
    locations = view.image_locations(fav.image_id)
    if not locations:
        return None
    scene_id, photo_id = locations[0]
    image = view.previews[(scene_id, photo_id)]
    image_out = preview_out(image, view.mode(image), signer)
    if image_out is None:
        return None
    return FavoriteOut(
        id=fav.id,
        image_id=fav.image_id,
        scene_id=scene_id,
        photo_id=photo_id,
        note=fav.note,
        created_at=fav.created_at,
        image=image_out,
        favorite_count=max(1, count),
    )


def add_favorite(db: Session, share: ShareContext, voter: Voter, body: FavoriteCreate) -> tuple[FavoriteOut, bool]:
    """Mark a visible image (upsert; the note is replaced when given). Returns ``(favorite, created)``. Commits."""
    view = build_share_view(db, share.link, share.event)
    locations = view.image_locations(body.image_id)
    if not locations:
        raise NotFound("share.image_not_found")
    scene_id = locations[0][0]
    created = False
    fav = db.scalar(select(Favorite).where(Favorite.voter_id == voter.id, Favorite.image_id == body.image_id))
    if fav is None:
        fav = Favorite(voter_id=voter.id, event_id=share.event.id, image_id=body.image_id, scene_id=scene_id,
                       note=body.note)
        try:
            with db.begin_nested():
                db.add(fav)
                db.flush()
            created = True
        except IntegrityError:  # marked concurrently by the same voter
            fav = db.scalar(select(Favorite).where(Favorite.voter_id == voter.id, Favorite.image_id == body.image_id))
            if fav is None:  # pragma: no cover
                raise
    if not created and "note" in body.model_fields_set and fav.note != body.note:
        fav.note = body.note
    if fav.scene_id != scene_id:
        fav.scene_id = scene_id
    db.commit()
    count = _favorite_counts(db, share.event.id, [fav.image_id]).get(fav.image_id, 1)
    out = _favorite_out(fav, view, UrlSigner(), count)
    assert out is not None  # the image was checked above
    return out, created


def remove_favorite(db: Session, voter: Voter, image_id: str) -> None:
    """Unmark an image (idempotent). Commits."""
    fav = db.scalar(select(Favorite).where(Favorite.voter_id == voter.id, Favorite.image_id == image_id))
    if fav is not None:
        db.delete(fav)
        db.commit()


def favorites_board(db: Session, share: ShareContext, voter: Voter) -> FavoritesBoardOut:
    """The voter's visible favorites grouped by option → area (page order)."""
    view = build_share_view(db, share.link, share.event)
    favorites = db.scalars(
        select(Favorite).where(Favorite.voter_id == voter.id).order_by(Favorite.created_at, Favorite.id)
    ).all()
    visible = [f for f in favorites if view.image_locations(f.image_id)]
    counts = _favorite_counts(db, share.event.id, [f.image_id for f in visible])
    signer = UrlSigner()
    by_area: dict[tuple[str, str], list[FavoriteOut]] = {}
    for fav in visible:
        out = _favorite_out(fav, view, signer, counts.get(fav.image_id, 1))
        if out is not None:
            by_area.setdefault((out.scene_id, out.photo_id), []).append(out)
    groups: list[FavoriteGroupOut] = []
    total = 0
    for scene in view.scenes:
        areas: list[FavoriteAreaOut] = []
        for photo in view.photos:
            items = by_area.get((scene.id, photo.id))
            if not items:
                continue
            total += len(items)
            areas.append(FavoriteAreaOut(photo_id=photo.id, shot_type=photo.shot_type, area_label=photo.area_label,
                                         favorites=items))
        if areas:
            groups.append(FavoriteGroupOut(scene_id=scene.id, label=scene.label, name=scene.name or "", areas=areas))
    return FavoritesBoardOut(groups=groups, total=total)


__all__ = ["add_favorite", "favorites_board", "remove_favorite"]
