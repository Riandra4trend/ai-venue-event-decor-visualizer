"""Venue markers (DV-FR-100/102): codes, poses in the venue frame (§5.1), the primary marker and posters.

* ``code`` is unique per venue: 0–49 for ``aruco`` (DICT_4X4_50), 0–999 for ``qr``/``image``; omitted → the
  smallest free code.
* Exactly one primary marker per venue while markers exist: the first marker becomes primary, setting
  ``is_primary`` unsets the others, unsetting it on the primary is refused (409), deleting the primary promotes
  the oldest remaining marker. Deleting the last marker resets ``frame_source="marker"`` to ``none``.
* :func:`default_pose` – wall/stand: ``[0, h, 0]`` identity (h defaults to 1.5 m); floor: ``[0, 0, 0]`` rotated
  −90° about X (printed face up, top edge toward −Z).
* The poster PNG is rendered on create/update; the A4 PDF on demand. Both are cached under fingerprinted keys
  (``poster-<fp>.png`` / ``print-<fp>.pdf``) and regenerated when missing or stale.
"""

from __future__ import annotations

import hashlib
import math

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import FrameSource, MarkerKind, MarkerMount
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.ids import slugify
from app.db.models.venue import Venue, VenueMarker
from app.schemas.venues import MarkerCreate, MarkerOut, MarkerUpdate
from app.services.venues import posters
from app.services.venues.common import delete_keys, float_list, signed_url, venue_key
from app.storage import get_storage

ARUCO_MAX_CODE = 49
QR_MAX_CODE = 999
DEFAULT_MARKER_HEIGHT_M = 1.5
_HALF_SQRT2 = math.sqrt(0.5)
IDENTITY_QUAT = (0.0, 0.0, 0.0, 1.0)
#: −90° about X: marker +Z (out of the printed face) → venue +Y, marker +Y (top edge) → venue −Z.
FLOOR_QUAT = (-_HALF_SQRT2, 0.0, 0.0, _HALF_SQRT2)


# =============================================================================================
# pure helpers
# =============================================================================================
def default_pose(mount: str, height_m: float | None = None) -> tuple[list[float], list[float]]:
    """Default ``(position, rotation)`` of a marker (§5.1)."""
    if str(mount) == MarkerMount.floor:
        return [0.0, 0.0, 0.0], list(FLOOR_QUAT)
    h = DEFAULT_MARKER_HEIGHT_M if height_m is None else float(height_m)
    return [0.0, h, 0.0], list(IDENTITY_QUAT)


def code_range(kind: str) -> tuple[int, int]:
    return (0, ARUCO_MAX_CODE) if str(kind) == MarkerKind.aruco else (0, QR_MAX_CODE)


def dictionary_for(kind: str) -> str:
    return posters.ARUCO_DICTIONARY if str(kind) == MarkerKind.aruco else posters.QR_DICTIONARY


def next_free_code(used: set[int], kind: str) -> int | None:
    low, high = code_range(kind)
    for code in range(low, high + 1):
        if code not in used:
            return code
    return None


def check_code(code: int, kind: str) -> None:
    low, high = code_range(kind)
    if not low <= int(code) <= high:
        raise ValidationFailed(
            "venue.marker_code_range", params={"min": low, "max": high}, details={"code": code, "kind": str(kind)}
        )


def target_size_m(size_m: float) -> float:
    return round(posters.TARGET_FACTOR * float(size_m), 6)


def pdf_filename(venue: Venue, marker: VenueMarker) -> str:
    return f"marker-{slugify(venue.name, fallback='venue')}-{marker.code}.pdf"


# =============================================================================================
# queries
# =============================================================================================
def list_markers(db: Session, venue: Venue) -> list[VenueMarker]:
    return list(
        db.scalars(select(VenueMarker).where(VenueMarker.venue_id == venue.id).order_by(VenueMarker.code)).all()
    )


def get_marker_or_404(db: Session, venue: Venue, marker_id: str) -> VenueMarker:
    marker = db.get(VenueMarker, marker_id) if isinstance(marker_id, str) else None
    if marker is None or marker.venue_id != venue.id:
        raise NotFound("venue.marker_not_found")
    return marker


def primary_marker(db: Session, venue_id: str) -> VenueMarker | None:
    return db.scalar(
        select(VenueMarker)
        .where(VenueMarker.venue_id == venue_id, VenueMarker.is_primary.is_(True))
        .order_by(VenueMarker.created_at)
        .limit(1)
    )


def _used_codes(db: Session, venue_id: str, *, exclude_id: str | None = None) -> set[int]:
    stmt = select(VenueMarker.code).where(VenueMarker.venue_id == venue_id)
    if exclude_id:
        stmt = stmt.where(VenueMarker.id != exclude_id)
    return {int(c) for c in db.scalars(stmt).all()}


def _unset_other_primaries(db: Session, venue_id: str, keep_id: str) -> None:
    for other in db.scalars(
        select(VenueMarker).where(
            VenueMarker.venue_id == venue_id, VenueMarker.is_primary.is_(True), VenueMarker.id != keep_id
        )
    ).all():
        other.is_primary = False


# =============================================================================================
# poster & PDF files
# =============================================================================================
def _poster_key(venue: Venue, marker: VenueMarker, fingerprint: str) -> str:
    return venue_key(venue.owner_org_id, venue.id, "markers", marker.id, f"poster-{fingerprint}.png")


def expected_poster_key(venue: Venue, marker: VenueMarker) -> str:
    payload = posters.ar_url(venue.id, marker.code)
    return _poster_key(venue, marker, posters.poster_fingerprint(venue.id, marker.code, marker.kind, payload))


def ensure_poster(venue: Venue, marker: VenueMarker, *, force: bool = False) -> tuple[bytes, list[str]]:
    """Poster PNG bytes (rendered and stored when missing/stale). Returns ``(png, obsolete_keys)``; the caller
    commits the marker and then deletes the obsolete keys."""
    storage = get_storage()
    key = expected_poster_key(venue, marker)
    if not force and marker.image_key == key and storage.exists(key):
        return storage.get(key), []
    png = posters.poster_png(venue.id, marker.code, marker.kind, posters.ar_url(venue.id, marker.code))
    storage.put(key, png, "image/png")
    obsolete = [marker.image_key] if marker.image_key and marker.image_key != key else []
    marker.image_key = key
    return png, obsolete


def _pdf_fingerprint(venue: Venue, marker: VenueMarker, poster_key: str) -> str:
    position = float_list(marker.position, 3, (0.0, 0.0, 0.0))
    text = "|".join(
        str(v)
        for v in (
            posters.POSTER_RENDER_VERSION, poster_key, f"{float(marker.size_m):.5f}", marker.label or "",
            venue.name, marker.mount, f"{position[1]:.3f}", posters.ar_url(venue.id, marker.code),
        )
    )
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def ensure_pdf(venue: Venue, marker: VenueMarker) -> tuple[bytes, list[str]]:
    """A4 print PDF (rendered and stored when missing/stale). Returns ``(pdf, obsolete_keys)``."""
    storage = get_storage()
    png, obsolete = ensure_poster(venue, marker)
    key = venue_key(
        venue.owner_org_id, venue.id, "markers", marker.id,
        f"print-{_pdf_fingerprint(venue, marker, marker.image_key or '')}.pdf",
    )
    if marker.pdf_key == key and storage.exists(key):
        return storage.get(key), obsolete
    position = float_list(marker.position, 3, (0.0, 0.0, 0.0))
    pdf = posters.render_pdf(
        poster=png,
        size_m=float(marker.size_m),
        code=int(marker.code),
        kind=marker.kind,
        label=marker.label,
        venue_name=venue.name,
        mount=marker.mount,
        height_m=position[1],
        url=posters.ar_url(venue.id, marker.code),
    )
    storage.put(key, pdf, "application/pdf")
    if marker.pdf_key and marker.pdf_key != key:
        obsolete.append(marker.pdf_key)
    marker.pdf_key = key
    return pdf, obsolete


# =============================================================================================
# create / update / delete
# =============================================================================================
def _commit_files(db: Session, marker_files_new: list[str], obsolete: list[str]) -> None:
    """Commit; on failure remove the files written for this change, on success the obsolete ones."""
    try:
        db.commit()
    except BaseException:
        db.rollback()
        delete_keys(marker_files_new)
        raise
    delete_keys(obsolete)


def _flush_or_conflict(db: Session, code: int) -> None:
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("venue.marker_code_taken", params={"code": code}, details={"code": code}) from None


def create_marker(db: Session, venue: Venue, body: MarkerCreate) -> VenueMarker:
    kind = MarkerKind(body.kind).value
    used = _used_codes(db, venue.id)
    if body.code is None:
        code = next_free_code(used, kind)
        if code is None:
            low, high = code_range(kind)
            raise Conflict("venue.marker_codes_exhausted", params={"min": low, "max": high})
    else:
        code = int(body.code)
        check_code(code, kind)
        if code in used:
            raise Conflict("venue.marker_code_taken", params={"code": code}, details={"code": code})
    mount = MarkerMount(body.mount).value
    position, rotation = default_pose(mount, body.height_m)
    if body.position is not None:
        position = [float(v) for v in body.position]
    if body.rotation is not None:
        rotation = [float(v) for v in body.rotation]
    is_first = not used
    marker = VenueMarker(
        venue_id=venue.id,
        code=code,
        kind=kind,
        dictionary=dictionary_for(kind),
        size_m=float(body.size_m),
        position=position,
        rotation=rotation,
        mount=mount,
        label=body.label,
        is_primary=bool(is_first or body.is_primary),
    )
    db.add(marker)
    _flush_or_conflict(db, code)
    if marker.is_primary:
        _unset_other_primaries(db, venue.id, marker.id)
    _, obsolete = ensure_poster(venue, marker, force=True)
    _commit_files(db, [marker.image_key or ""], obsolete)
    db.refresh(marker)
    return marker


def update_marker(db: Session, venue: Venue, marker: VenueMarker, body: MarkerUpdate) -> VenueMarker:
    data = body.model_dump(exclude_unset=True)
    kind = MarkerKind(data["kind"]).value if data.get("kind") is not None else marker.kind
    code = int(data["code"]) if data.get("code") is not None else int(marker.code)
    check_code(code, kind)
    if code != marker.code and code in _used_codes(db, venue.id, exclude_id=marker.id):
        raise Conflict("venue.marker_code_taken", params={"code": code}, details={"code": code})
    if data.get("is_primary") is False and marker.is_primary:
        raise Conflict("venue.marker_primary_required")

    position = float_list(marker.position, 3, (0.0, 0.0, 0.0))
    rotation = float_list(marker.rotation, 4, IDENTITY_QUAT)
    new_mount = MarkerMount(data["mount"]).value if data.get("mount") is not None else marker.mount
    if new_mount != marker.mount:
        # Keep the pose consistent with the new mounting unless the caller sends one explicitly.
        default_position, default_rotation = default_pose(
            new_mount, data.get("height_m") if data.get("height_m") is not None
            else (position[1] if marker.mount != MarkerMount.floor else None)
        )
        position = [position[0], default_position[1], position[2]]
        rotation = default_rotation
    elif data.get("height_m") is not None and new_mount != MarkerMount.floor:
        position = [position[0], float(data["height_m"]), position[2]]
    if data.get("position") is not None:
        position = [float(v) for v in data["position"]]
    if data.get("rotation") is not None:
        rotation = [float(v) for v in data["rotation"]]

    marker.kind = kind
    marker.dictionary = dictionary_for(kind)
    marker.code = code
    marker.mount = new_mount
    marker.position = position
    marker.rotation = rotation
    if data.get("size_m") is not None:
        marker.size_m = float(data["size_m"])
    if "label" in data:
        marker.label = data["label"]
    if data.get("is_primary") is True and not marker.is_primary:
        marker.is_primary = True
        _unset_other_primaries(db, venue.id, marker.id)
    _flush_or_conflict(db, code)
    previous_key = marker.image_key
    _, obsolete = ensure_poster(venue, marker)
    new_files = [marker.image_key or ""] if marker.image_key != previous_key else []
    _commit_files(db, new_files, obsolete)
    db.refresh(marker)
    return marker


def delete_marker(db: Session, venue: Venue, marker: VenueMarker) -> None:
    files = [marker.image_key, marker.pdf_key]
    was_primary = bool(marker.is_primary)
    db.delete(marker)
    db.flush()
    remaining = list_markers(db, venue)
    if was_primary and remaining:
        promoted = min(remaining, key=lambda m: (m.created_at, m.code))
        promoted.is_primary = True
    if not remaining and venue.frame_source == FrameSource.marker:
        venue.frame_source = FrameSource.none.value
    db.commit()
    delete_keys(files)


# =============================================================================================
# serialization
# =============================================================================================
def marker_out(venue: Venue, marker: VenueMarker) -> MarkerOut:
    size = float(marker.size_m or 0.2)
    return MarkerOut(
        id=marker.id,
        venue_id=marker.venue_id,
        code=int(marker.code),
        kind=marker.kind if MarkerKind.has(marker.kind) else MarkerKind.qr,
        dictionary=marker.dictionary or dictionary_for(marker.kind),
        size_m=size,
        target_size_m=target_size_m(size),
        position=float_list(marker.position, 3, (0.0, 0.0, 0.0)),
        rotation=float_list(marker.rotation, 4, IDENTITY_QUAT),
        mount=marker.mount if MarkerMount.has(marker.mount) else MarkerMount.wall,
        label=marker.label,
        is_primary=bool(marker.is_primary),
        poster_url=signed_url(marker.image_key),
        pdf_filename=pdf_filename(venue, marker),
        ar_url=posters.ar_url(venue.id, marker.code),
        created_at=marker.created_at,
        updated_at=marker.updated_at,
    )


__all__ = [
    "ARUCO_MAX_CODE",
    "DEFAULT_MARKER_HEIGHT_M",
    "FLOOR_QUAT",
    "IDENTITY_QUAT",
    "QR_MAX_CODE",
    "check_code",
    "code_range",
    "create_marker",
    "default_pose",
    "delete_marker",
    "dictionary_for",
    "ensure_pdf",
    "ensure_poster",
    "expected_poster_key",
    "get_marker_or_404",
    "list_markers",
    "marker_out",
    "next_free_code",
    "pdf_filename",
    "primary_marker",
    "target_size_m",
    "update_marker",
]
