"""AR package of a scene (ARCHITECTURE §4.17, DV-FR-100..105, 108, 110).

``build_package(db, scene, event, org_id=..., can_edit=..., public=..., link=None)`` returns the JSON consumed
by the AR / 3D viewers:

* ``scene`` + ``options`` (the other options of the event the caller may see: vendors get every
  non-archived option, share viewers only client-visible options allowed by the link);
* ``venue`` (frame source, dimensions, frame meta), ``twin`` (when a twin is ``ready``), ``markers`` (pose,
  printed ``size_m`` and ``target_size_m = 1.6 × size_m`` – the tracked poster includes a white border –
  and the signed poster ``image_url``), ``alignment_points``;
* ``items`` – placed items in venue coordinates (see :func:`app.services.ar.common.ar_item`);
* ``lighting_presets`` (day / evening; the evening uplight colour comes from the design brief's
  ``lighting.uplight_hex``) and the scene's current ``lighting_preset``;
* ``can_edit`` (vendor with ``ar.edit``; always ``False`` for share viewers) and ``ws_path``.

Venue details (markers, alignment points, twin, dimensions) are only included while the event's
organization still has access to the venue (shared venues can be revoked).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.event import Event, Scene
from app.db.models.share import ShareLink
from app.db.models.theme import DesignBrief
from app.db.models.venue import AlignmentPoint, Twin, Venue, VenueMarker
from app.services.access import venue_access_level
from app.services.ar.common import (
    ar_items,
    long_ttl,
    safe_hex,
    share_scene_visible,
    signed_url,
    vec,
    ws_path,
)

#: Printed posters carry a quiet-zone border: the tracked image target is 1.6 × the marker size.
MARKER_TARGET_FACTOR = 1.6

DAY_PRESET: dict[str, Any] = {"ambient": 0.9, "sun": 1.0, "color": "#ffffff"}
EVENING_PRESET: dict[str, Any] = {"ambient": 0.35, "sun": 0.2, "color": "#ffd8a8"}


def visible_options(db: Session, scene: Scene, *, public: bool, link: ShareLink | None = None) -> list[Scene]:
    """Other options of the scene's event the caller may switch to (DV-FR-105)."""
    rows = db.scalars(
        select(Scene)
        .where(Scene.event_id == scene.event_id, Scene.deleted_at.is_(None), Scene.id != scene.id)
        .order_by(Scene.label, Scene.created_at, Scene.id)
    ).all()
    if public:
        assert link is not None
        return [s for s in rows if share_scene_visible(link, s)]
    return [s for s in rows if s.status != "archived"]


def brief_lighting(db: Session, scene: Scene, event: Event) -> dict[str, Any]:
    """``DesignBrief.structured.lighting`` of the scene's brief (``{}`` when absent or foreign)."""
    if not scene.brief_id:
        return {}
    brief = db.get(DesignBrief, scene.brief_id)
    if brief is None or brief.org_id != event.org_id:
        return {}
    structured = brief.structured if isinstance(brief.structured, dict) else {}
    lighting = structured.get("lighting")
    return lighting if isinstance(lighting, dict) else {}


def lighting_presets(db: Session, scene: Scene, event: Event) -> dict[str, dict[str, Any]]:
    """Day / evening presets; evening carries the brief's uplight colour when present."""
    uplight = safe_hex(brief_lighting(db, scene, event).get("uplight_hex"))
    return {"day": {**DAY_PRESET, "uplight_hex": None}, "evening": {**EVENING_PRESET, "uplight_hex": uplight}}


def current_preset(scene: Scene) -> str:
    data = scene.data if isinstance(scene.data, dict) else {}
    preset = data.get("lighting_preset")
    return preset if preset in ("day", "evening") else "evening"


def latest_ready_twin(db: Session, venue_id: str) -> Twin | None:
    """Most recent twin of the venue with status ``ready`` and a GLB."""
    return db.scalars(
        select(Twin)
        .where(Twin.venue_id == venue_id, Twin.status == "ready", Twin.glb_key.is_not(None))
        .order_by(Twin.created_at.desc(), Twin.id.desc())
        .limit(1)
    ).first()


def venue_markers(db: Session, venue_id: str) -> list[VenueMarker]:
    """Markers of the venue (primary first, then by code)."""
    return list(
        db.scalars(
            select(VenueMarker)
            .where(VenueMarker.venue_id == venue_id)
            .order_by(VenueMarker.is_primary.desc(), VenueMarker.code, VenueMarker.id)
        )
    )


def venue_alignment_points(db: Session, venue_id: str) -> list[AlignmentPoint]:
    return list(
        db.scalars(
            select(AlignmentPoint)
            .where(AlignmentPoint.venue_id == venue_id)
            .order_by(AlignmentPoint.created_at, AlignmentPoint.id)
        )
    )


def accessible_venue(db: Session, event: Event, org_id: str) -> tuple[Venue | None, bool]:
    """``(venue, visible)``: *visible* is ``False`` when the organization lost access (revoked share)."""
    venue = db.get(Venue, event.venue_id)
    if venue is None:
        return None, False
    return venue, venue_access_level(db, org_id, venue) is not None


def marker_dict(marker: VenueMarker, *, ttl: int | None = None) -> dict[str, Any]:
    size = float(marker.size_m or 0.2)
    return {
        "id": marker.id,
        "code": int(marker.code),
        "kind": marker.kind,
        "dictionary": marker.dictionary,
        "size_m": size,
        "target_size_m": round(size * MARKER_TARGET_FACTOR, 4),
        "position": vec(marker.position, 3, (0.0, 0.0, 0.0)),
        "rotation": vec(marker.rotation, 4, (0.0, 0.0, 0.0, 1.0)),
        "mount": marker.mount,
        "label": marker.label,
        "is_primary": bool(marker.is_primary),
        "image_url": signed_url(marker.image_key, ttl),
    }


def build_package(
    db: Session,
    scene: Scene,
    event: Event,
    *,
    org_id: str,
    can_edit: bool,
    public: bool,
    link: ShareLink | None = None,
) -> dict[str, Any]:
    """The AR package of *scene* (see module docs)."""
    ttl = long_ttl()
    venue, visible = accessible_venue(db, event, org_id)
    venue_out: dict[str, Any] = {
        "id": venue.id if venue is not None else event.venue_id,
        "name": venue.name if venue is not None else "",
        "frame_source": "none",
        "dimensions": {},
        "frame_meta": {},
    }
    markers: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    twin_out: dict[str, Any] | None = None
    if venue is not None and visible:
        venue_out.update(
            frame_source=venue.frame_source or "none",
            dimensions=dict(venue.dimensions or {}),
            frame_meta=dict(venue.frame_meta or {}),
        )
        markers = [marker_dict(m, ttl=ttl) for m in venue_markers(db, venue.id)]
        points = [
            {
                "id": p.id,
                "label": p.label,
                "position": vec(p.position, 3, (0.0, 0.0, 0.0)),
                "description": p.description,
            }
            for p in venue_alignment_points(db, venue.id)
        ]
        twin = latest_ready_twin(db, venue.id)
        if twin is not None:
            glb_url = signed_url(twin.glb_key, ttl)
            if glb_url:
                twin_out = {"glb_url": glb_url, "metadata": dict(twin.meta or {})}

    options = [
        {"id": s.id, "label": s.label, "name": s.name, "status": s.status}
        for s in visible_options(db, scene, public=public, link=link)
    ]
    return {
        "scene": {
            "id": scene.id,
            "label": scene.label,
            "name": scene.name,
            "status": scene.status,
            "revision": int(scene.revision or 0),
            "event_id": scene.event_id,
        },
        "options": options,
        "venue": venue_out,
        "twin": twin_out,
        "markers": markers,
        "alignment_points": points,
        "items": ar_items(db, scene.id, public=public, ttl=ttl),
        "lighting_presets": lighting_presets(db, scene, event),
        "lighting_preset": current_preset(scene),
        "can_edit": bool(can_edit) and not public,
        "ws_path": ws_path(scene.id),
    }


__all__ = [
    "DAY_PRESET",
    "EVENING_PRESET",
    "MARKER_TARGET_FACTOR",
    "accessible_venue",
    "brief_lighting",
    "build_package",
    "current_preset",
    "latest_ready_twin",
    "lighting_presets",
    "marker_dict",
    "venue_alignment_points",
    "venue_markers",
    "visible_options",
]
