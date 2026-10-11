"""Alignment points (two-point fallback alignment, §5.2) and the venue coordinate frame (DV-FR-100).

Alignment points are known floor points in venue coordinates; a response carries a warning when ``|y| > 0.05``
(two-point alignment uses floor hit-tests). ``PUT /venues/{id}/frame`` selects the frame source: ``marker`` needs a
primary marker (409 ``venue.no_primary_marker``), ``twin`` a ready twin the caller can see (409 ``venue.no_twin``).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import FrameSource
from app.core.errors import Conflict, NotFound
from app.core.i18n import t
from app.db.models.venue import AlignmentPoint, Venue
from app.schemas.venues import AlignmentPointIn, AlignmentPointOut, AlignmentPointUpdate, FrameIn, FrameOut, WarningOut
from app.services.venues.common import float_list
from app.services.venues.markers import primary_marker
from app.services.venues.twins import visible_twin

OFF_FLOOR_TOLERANCE_M = 0.05


def point_warnings(position: list[float], locale: str | None) -> list[WarningOut]:
    y = float(position[1]) if len(position) > 1 else 0.0
    if abs(y) <= OFF_FLOOR_TOLERANCE_M:
        return []
    params = {"y": round(y, 3)}
    return [
        WarningOut(
            code="venue.alignment_point_off_floor",
            message=t("venue.alignment_point_off_floor", locale, **params),
            params=params,
        )
    ]


def point_out(point: AlignmentPoint, locale: str | None) -> AlignmentPointOut:
    position = float_list(point.position, 3, (0.0, 0.0, 0.0))
    return AlignmentPointOut(
        id=point.id,
        venue_id=point.venue_id,
        label=point.label,
        position=position,
        description=point.description,
        warnings=point_warnings(position, locale),
        created_at=point.created_at,
        updated_at=point.updated_at,
    )


def list_points(db: Session, venue: Venue) -> list[AlignmentPoint]:
    return list(
        db.scalars(
            select(AlignmentPoint)
            .where(AlignmentPoint.venue_id == venue.id)
            .order_by(AlignmentPoint.created_at, AlignmentPoint.id)
        ).all()
    )


def get_point_or_404(db: Session, venue: Venue, point_id: str) -> AlignmentPoint:
    point = db.get(AlignmentPoint, point_id) if isinstance(point_id, str) else None
    if point is None or point.venue_id != venue.id:
        raise NotFound("venue.alignment_point_not_found")
    return point


def create_point(db: Session, venue: Venue, body: AlignmentPointIn) -> AlignmentPoint:
    point = AlignmentPoint(
        venue_id=venue.id,
        label=body.label,
        position=[float(v) for v in body.position],
        description=body.description,
    )
    db.add(point)
    db.commit()
    db.refresh(point)
    return point


def update_point(db: Session, point: AlignmentPoint, body: AlignmentPointUpdate) -> AlignmentPoint:
    data = body.model_dump(exclude_unset=True)
    if data.get("label") is not None:
        point.label = data["label"]
    if data.get("position") is not None:
        point.position = [float(v) for v in data["position"]]
    if "description" in data:
        point.description = data["description"]
    db.commit()
    db.refresh(point)
    return point


def delete_point(db: Session, point: AlignmentPoint) -> None:
    db.delete(point)
    db.commit()


# ---------------------------------------------------------------------------------------------
# frame
# ---------------------------------------------------------------------------------------------
def frame_out(db: Session, venue: Venue, level: str) -> FrameOut:
    primary = primary_marker(db, venue.id)
    twin = visible_twin(db, venue, level)
    return FrameOut(
        venue_id=venue.id,
        frame_source=venue.frame_source if FrameSource.has(venue.frame_source) else FrameSource.none,
        frame_meta=dict(venue.frame_meta) if isinstance(venue.frame_meta, dict) else {},
        primary_marker_id=primary.id if primary is not None else None,
        twin_id=twin.id if twin is not None else None,
    )


def set_frame(db: Session, venue: Venue, level: str, body: FrameIn) -> FrameOut:
    source = FrameSource(body.frame_source)
    if source == FrameSource.marker and primary_marker(db, venue.id) is None:
        raise Conflict("venue.no_primary_marker")
    if source == FrameSource.twin and visible_twin(db, venue, level) is None:
        raise Conflict("venue.no_twin")
    venue.frame_source = source.value
    venue.frame_meta = dict(body.frame_meta or {})
    db.commit()
    db.refresh(venue)
    return frame_out(db, venue, level)


__all__ = [
    "OFF_FLOOR_TOLERANCE_M",
    "create_point",
    "delete_point",
    "frame_out",
    "get_point_or_404",
    "list_points",
    "point_out",
    "point_warnings",
    "set_frame",
    "update_point",
]
