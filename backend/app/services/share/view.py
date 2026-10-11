"""What a share link exposes, and the public share page (DV-FR-51, NFR "share link opens ≤ 3 s on 4G").

Visibility rules (single source of truth for every public endpoint):

* **options** = non-deleted scenes of the link's event whose status is ``client_visible``,
  ``client_selected`` or ``approved``, restricted to ``link.scene_ids`` when set. Draft / internal-review /
  archived scenes are never exposed.
* **photos (areas)** = non-deleted photos of the event's venue that the event's organization may see
  (owner photos + its own uploads; nothing when its venue access ended).
* **images** = for each visible option and area, the option's current area preview
  (``Scene.data.area_previews[photo_id].image_id``) when that labeled ``GeneratedImage`` exists, is not
  deleted, belongs to the event's organization and was made from that photo. Older/other variations are
  never exposed; ``clean_key`` (unlabeled) is never used. Unlike the vendor compare view (B6), there is no
  fallback to the latest generated image: a designer's new generations on a client-visible option reach the
  client only once they are selected as the area preview ("decorator approves before the client sees it").

Everything is loaded with a fixed number of queries (no N+1).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.deps import ShareContext
from app.core.enums import VoterRole
from app.core.timeutil import utcnow
from app.db.models.event import Event, PlacedItem, Scene
from app.db.models.preview import GeneratedImage, Generation
from app.db.models.share import Comment, Favorite, ShareLink, Vote, Voter
from app.db.models.theme import Theme
from app.db.models.venue import Venue, VenuePhoto
from app.schemas.share import (
    ShareAreaOut,
    ShareEventOut,
    ShareImageOut,
    ShareOptionOut,
    ShareOut,
    SharePreviewOut,
    ShareVendorOut,
    ShareVenueOut,
    ShareVoterOut,
    VoteOut,
)
from app.services.access import venue_access_level, visible_photos_query
from app.services.share.common import (
    ACCESS_TOUCH_INTERVAL_SEC,
    VISIBLE_SCENE_STATUSES,
    UrlSigner,
    area_previews,
    localized,
    scene_palette,
)
from app.services.share.links import link_permissions, link_scene_ids
from app.services.share.proposal import find_shared_proposal

#: GeneratedImage.kind → mode when the image has no Generation row.
_KIND_MODE = {"recolor": "recolor", "region_edit": "region_edit", "preview": "catalog"}


@dataclass
class ShareView:
    """Options, areas and preview images visible through one share link."""

    link: ShareLink
    event: Event
    venue: Venue | None
    scenes: list[Scene]
    photos: list[VenuePhoto]
    #: (scene_id, photo_id) → current area preview image
    previews: dict[tuple[str, str], GeneratedImage] = field(default_factory=dict)
    #: image_id → generation mode
    modes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._scenes = {s.id: s for s in self.scenes}
        self._photos = {p.id: p for p in self.photos}
        self._image_locations: dict[str, list[tuple[str, str]]] = {}
        scene_order = {s.id: i for i, s in enumerate(self.scenes)}
        photo_order = {p.id: i for i, p in enumerate(self.photos)}
        for (scene_id, photo_id), image in sorted(
            self.previews.items(), key=lambda kv: (scene_order[kv[0][0]], photo_order[kv[0][1]])
        ):
            self._image_locations.setdefault(image.id, []).append((scene_id, photo_id))

    @property
    def scene_ids(self) -> list[str]:
        return [s.id for s in self.scenes]

    @property
    def photo_ids(self) -> list[str]:
        return [p.id for p in self.photos]

    def scene(self, scene_id: str | None) -> Scene | None:
        return self._scenes.get(scene_id) if scene_id else None

    def photo(self, photo_id: str | None) -> VenuePhoto | None:
        return self._photos.get(photo_id) if photo_id else None

    def preview(self, scene_id: str, photo_id: str) -> GeneratedImage | None:
        return self.previews.get((scene_id, photo_id))

    def image_locations(self, image_id: str | None) -> list[tuple[str, str]]:
        """``[(scene_id, photo_id), …]`` where *image_id* is the visible area preview (page order)."""
        return list(self._image_locations.get(image_id or "", []))

    def image(self, image_id: str | None) -> GeneratedImage | None:
        locations = self.image_locations(image_id)
        return self.previews[locations[0]] if locations else None

    def mode(self, image: GeneratedImage) -> str:
        return self.modes.get(image.id) or _KIND_MODE.get(image.kind or "", "catalog")


# ---------------------------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------------------------
def visible_scenes(db: Session, link: ShareLink) -> list[Scene]:
    """Client-visible scenes of the link's event (∩ ``link.scene_ids``), ordered by label."""
    stmt = select(Scene).where(
        Scene.event_id == link.event_id,
        Scene.deleted_at.is_(None),
        Scene.status.in_(VISIBLE_SCENE_STATUSES),
    )
    restricted = link_scene_ids(link)
    if restricted is not None:
        if not restricted:
            return []
        stmt = stmt.where(Scene.id.in_(restricted))
    return list(db.scalars(stmt.order_by(Scene.label, Scene.created_at, Scene.id)).all())


def visible_scene(db: Session, link: ShareLink, scene_id: str) -> Scene | None:
    """One client-visible scene of the link (``None`` when hidden, deleted or of another event)."""
    if not scene_id:
        return None
    restricted = link_scene_ids(link)
    if restricted is not None and scene_id not in restricted:
        return None
    scene = db.get(Scene, scene_id)
    if (
        scene is None
        or scene.event_id != link.event_id
        or scene.deleted_at is not None
        or scene.status not in VISIBLE_SCENE_STATUSES
    ):
        return None
    return scene


def event_photos(db: Session, event: Event, venue: Venue | None) -> list[VenuePhoto]:
    """Photos of the event's venue visible to the event's organization (empty when access ended)."""
    if venue is None or venue.deleted_at is not None:
        return []
    if venue_access_level(db, event.org_id, venue) is None:
        return []
    return list(db.scalars(visible_photos_query(event.org_id, venue)).all())


def build_share_view(db: Session, link: ShareLink, event: Event) -> ShareView:
    """Load everything a link exposes (≈ 5 queries regardless of the number of options/areas)."""
    scene_rows = visible_scenes(db, link)
    venue = db.get(Venue, event.venue_id) if event.venue_id else None
    photos = event_photos(db, event, venue)
    photo_ids = {p.id for p in photos}
    wanted: dict[tuple[str, str], str] = {}
    for scene in scene_rows:
        for photo_id, image_id in area_previews(scene.data).items():
            if photo_id in photo_ids:
                wanted[(scene.id, photo_id)] = image_id
    images: dict[str, GeneratedImage] = {}
    if wanted:
        images = {
            img.id: img
            for img in db.scalars(
                select(GeneratedImage).where(
                    GeneratedImage.id.in_(set(wanted.values())),
                    GeneratedImage.deleted_at.is_(None),
                    GeneratedImage.org_id == event.org_id,
                )
            ).all()
        }
    previews: dict[tuple[str, str], GeneratedImage] = {}
    for key, image_id in wanted.items():
        image = images.get(image_id)
        if image is not None and image.photo_id == key[1] and image.image_key:
            previews[key] = image
    generation_ids = {img.generation_id for img in previews.values() if img.generation_id}
    modes: dict[str, str] = {}
    if generation_ids:
        generation_modes = dict(
            db.execute(select(Generation.id, Generation.mode).where(Generation.id.in_(generation_ids))).all()
        )
        for img in previews.values():
            mode = generation_modes.get(img.generation_id) if img.generation_id else None
            if mode:
                modes[img.id] = mode
    return ShareView(link=link, event=event, venue=venue, scenes=scene_rows, photos=photos, previews=previews,
                     modes=modes)


# ---------------------------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------------------------
def original_out(photo: VenuePhoto, signer: UrlSigner) -> ShareImageOut | None:
    url = signer(photo.image_key)
    if not url:
        return None
    return ShareImageOut(url=url, thumb_url=signer(photo.thumb_key) or url, width=photo.width or None,
                         height=photo.height or None)


def preview_out(image: GeneratedImage, mode: str, signer: UrlSigner) -> SharePreviewOut | None:
    url = signer(image.image_key)  # labeled image only; clean_key is never exposed
    if not url:
        return None
    return SharePreviewOut(
        image_id=image.id,
        url=url,
        thumb_url=signer(image.thumb_key) or url,
        mode=mode,  # type: ignore[arg-type]
        width=image.width or None,
        height=image.height or None,
    )


def vendor_out(org: object, signer: UrlSigner) -> ShareVendorOut:
    return ShareVendorOut(name=getattr(org, "name", ""), logo_url=signer(getattr(org, "logo_key", None)))


def voter_out(voter: Voter) -> ShareVoterOut:
    role = voter.role if VoterRole.has(voter.role) else VoterRole.other.value
    return ShareVoterOut(id=voter.id, name=voter.name, role=role, created_at=voter.created_at)  # type: ignore[arg-type]


def load_themes(db: Session, theme_ids: Iterable[str | None]) -> dict[str, Theme]:
    ids = {t for t in theme_ids if t}
    if not ids:
        return {}
    return {t.id: t for t in db.scalars(select(Theme).where(Theme.id.in_(ids))).all()}


def comment_counts(db: Session, event_id: str, scene_ids: list[str]) -> dict[tuple[str, str | None], int]:
    """Comments (incl. replies) per ``(scene_id, photo_id)`` of the given options (``photo_id`` may be ``None``)."""
    if not scene_ids:
        return {}
    rows = db.execute(
        select(Comment.scene_id, Comment.photo_id, func.count(Comment.id))
        .where(Comment.event_id == event_id, Comment.scene_id.in_(scene_ids))
        .group_by(Comment.scene_id, Comment.photo_id)
    ).all()
    return {(scene_id, photo_id): int(count) for scene_id, photo_id, count in rows}


def voter_votes(db: Session, voter: Voter, scene_ids: list[str]) -> list[VoteOut]:
    """The voter's votes on *scene_ids* (in that order)."""
    if not scene_ids:
        return []
    order = {sid: i for i, sid in enumerate(scene_ids)}
    votes = db.scalars(select(Vote).where(Vote.voter_id == voter.id, Vote.scene_id.in_(scene_ids))).all()
    return [VoteOut.model_validate(v) for v in sorted(votes, key=lambda v: order.get(v.scene_id, 0))]


def voter_favorite_ids(db: Session, voter: Voter, view: ShareView) -> list[str]:
    """Image ids the voter marked as favorite that are visible through the link (oldest first)."""
    image_ids = db.scalars(
        select(Favorite.image_id).where(Favorite.voter_id == voter.id).order_by(Favorite.created_at, Favorite.id)
    ).all()
    return [image_id for image_id in image_ids if view.image(image_id) is not None]


def scenes_with_3d_items(db: Session, scene_ids: list[str]) -> set[str]:
    if not scene_ids:
        return set()
    return set(
        db.scalars(
            select(PlacedItem.scene_id).where(PlacedItem.scene_id.in_(scene_ids), PlacedItem.space == "venue3d")
            .group_by(PlacedItem.scene_id)
        ).all()
    )


def build_share_page(db: Session, share: ShareContext) -> ShareOut:
    """The whole public share page in one response."""
    link, event = share.link, share.event
    view = build_share_view(db, link, event)
    signer = UrlSigner()
    themes = load_themes(db, (s.theme_id for s in view.scenes))
    counts = comment_counts(db, event.id, view.scene_ids)
    ar_allowed = link.allows("view_ar")
    with_3d = scenes_with_3d_items(db, view.scene_ids) if ar_allowed else set()
    originals = {p.id: original_out(p, signer) for p in view.photos}

    options: list[ShareOptionOut] = []
    for scene in view.scenes:
        theme = themes.get(scene.theme_id or "")
        areas: list[ShareAreaOut] = []
        for photo in view.photos:
            original = originals.get(photo.id)
            if original is None:
                continue
            image = view.preview(scene.id, photo.id)
            areas.append(
                ShareAreaOut(
                    photo_id=photo.id,
                    shot_type=photo.shot_type,
                    area_label=photo.area_label,
                    original=original,
                    preview=preview_out(image, view.mode(image), signer) if image is not None else None,
                    comments_count=counts.get((scene.id, photo.id), 0),
                )
            )
        options.append(
            ShareOptionOut(
                id=scene.id,
                label=scene.label,
                name=scene.name or "",
                status=scene.status,  # type: ignore[arg-type]
                theme_name=localized(theme.name, share.locale) if theme is not None else None,
                palette=scene_palette(scene.data, theme.palette if theme is not None else None),
                version_number=int(scene.current_version_number or 0),
                ar_available=ar_allowed and scene.id in with_3d,
                comments_count=sum(n for (scene_id, _photo), n in counts.items() if scene_id == scene.id),
                areas=areas,
            )
        )

    venue = view.venue
    proposal_available = link.allows("view_proposal") and find_shared_proposal(db, link) is not None
    voter = share.voter
    return ShareOut(
        vendor=vendor_out(share.org, signer),
        event=ShareEventOut(
            name=event.name,
            event_type=event.event_type,
            event_date=event.event_date,
            venue=ShareVenueOut(name=venue.name, city=venue.city) if venue is not None else None,
            guest_count=int(event.guest_count or 0),
        ),
        locale=share.locale,
        permissions=link_permissions(link),
        pin_required=share.pin_required,
        voter=voter_out(voter) if voter is not None else None,
        voter_token_invalid=share.voter_token_invalid,
        my_votes=voter_votes(db, voter, view.scene_ids) if voter is not None else [],
        my_favorite_image_ids=voter_favorite_ids(db, voter, view) if voter is not None else [],
        options=options,
        proposal_available=proposal_available,
        ar_available=any(o.ar_available for o in options),
    )


# ---------------------------------------------------------------------------------------------
# access bookkeeping
# ---------------------------------------------------------------------------------------------
def touch_access(db: Session, share: ShareContext) -> bool:
    """Count a visit: ``access_count += 1`` / ``last_accessed_at`` at most once per minute per link (also
    ``Voter.last_seen_at``). Atomic conditional UPDATEs; ``updated_at`` is left untouched. Commits."""
    now = utcnow()
    threshold = now - timedelta(seconds=ACCESS_TOUCH_INTERVAL_SEC)
    result = db.execute(
        update(ShareLink)
        .where(
            ShareLink.id == share.link.id,
            or_(ShareLink.last_accessed_at.is_(None), ShareLink.last_accessed_at <= threshold),
        )
        .values(access_count=ShareLink.access_count + 1, last_accessed_at=now, updated_at=ShareLink.updated_at)
        .execution_options(synchronize_session=False)
    )
    counted = bool(result.rowcount)
    if share.voter is not None:
        db.execute(
            update(Voter)
            .where(Voter.id == share.voter.id, or_(Voter.last_seen_at.is_(None), Voter.last_seen_at <= threshold))
            .values(last_seen_at=now, updated_at=Voter.updated_at)
            .execution_options(synchronize_session=False)
        )
    db.commit()
    return counted


__all__ = [
    "ShareView",
    "comment_counts",
    "build_share_page",
    "build_share_view",
    "event_photos",
    "load_themes",
    "original_out",
    "preview_out",
    "scenes_with_3d_items",
    "touch_access",
    "vendor_out",
    "visible_scene",
    "visible_scenes",
    "voter_favorite_ids",
    "voter_out",
    "voter_votes",
]
