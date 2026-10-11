"""Venue 3D twins (DV-FR-04/95): GLB validation, bounds in the venue frame, replace / read / delete.

Validation of an uploaded GLB (binary glTF):

* ≤ 100 MB (413), magic ``glTF`` (415 ``venue.twin_invalid``), container version 2 (415
  ``venue.twin_unsupported_version``), declared length = actual length (422 ``venue.twin_length_mismatch``);
* ``trimesh.load`` must read it (422 ``venue.twin_unreadable``) and it must contain geometry (422
  ``venue.twin_empty``).

Metadata (``TwinMetadataIn``): ``units`` m|cm|mm, ``up_axis`` Y|Z, ``to_venue`` row-major 4×4 that maps the twin –
scaled to meters and converted to +Y up – into the venue frame, ``source`` prd2_import|upload. Stored as
``Twin.meta = {units, up_axis, to_venue, bounds: {min, max, size} (venue frame, m), model_bounds}``.

Visibility: the owner organization always sees the twin; grantee organizations only when the venue is official
(read-only). A new upload replaces the previous twin (its file is deleted).
"""

from __future__ import annotations

import io
import json
import logging
import struct
from typing import Any

import numpy as np
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import FrameSource
from app.core.errors import UnsupportedMedia, ValidationFailed
from app.core.ids import new_id
from app.db.models.venue import Twin, Venue
from app.schemas.venues import TwinBounds, TwinMetadataIn, TwinMetadataOut, TwinOut
from app.services.venues.common import MAX_TWIN_BYTES, delete_keys, signed_url, too_large, venue_key
from app.storage import get_storage

log = logging.getLogger("app.venues.twins")

GLB_MAGIC = b"glTF"
GLB_HEADER_BYTES = 12
_UNIT_SCALE = {"m": 1.0, "cm": 0.01, "mm": 0.001}


# =============================================================================================
# validation & geometry
# =============================================================================================
def parse_glb_header(data: bytes) -> tuple[int, int]:
    """``(version, declared_length)`` of a GLB container (415 when it is not one)."""
    if len(data) < GLB_HEADER_BYTES or data[:4] != GLB_MAGIC:
        raise UnsupportedMedia("venue.twin_invalid")
    version, length = struct.unpack("<II", data[4:12])
    return int(version), int(length)


def validate_glb(data: bytes) -> tuple[list[float], list[float]]:
    """Validate a GLB and return its raw axis-aligned bounds ``(min, max)`` in file units."""
    if len(data) > MAX_TWIN_BYTES:
        raise too_large(MAX_TWIN_BYTES, len(data))
    version, declared = parse_glb_header(data)
    if version != 2:
        raise UnsupportedMedia("venue.twin_unsupported_version", params={"version": version})
    if declared != len(data):
        raise ValidationFailed(
            "venue.twin_length_mismatch",
            params={"declared": declared, "actual": len(data)},
            details={"declared": declared, "actual": len(data)},
        )
    try:
        import trimesh

        scene = trimesh.load(io.BytesIO(data), file_type="glb", force="scene")
        bounds = scene.bounds
    except Exception as exc:  # noqa: BLE001 - any parser error means the file is unusable
        log.info("GLB could not be read: %s", type(exc).__name__)
        raise ValidationFailed("venue.twin_unreadable") from None
    if bounds is None:
        raise ValidationFailed("venue.twin_empty")
    arr = np.asarray(bounds, dtype=np.float64)
    if arr.shape != (2, 3) or not np.all(np.isfinite(arr)):
        raise ValidationFailed("venue.twin_empty")
    return [float(v) for v in arr[0]], [float(v) for v in arr[1]]


def parse_metadata(raw: str | None) -> TwinMetadataIn:
    """Parse the ``metadata`` form field (JSON object; empty → defaults). 422 ``venue.twin_invalid_metadata``."""
    if raw is None or not raw.strip():
        return TwinMetadataIn()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationFailed(
            "venue.twin_invalid_metadata", params={"reason": "not valid JSON"}, details={"error": exc.msg}
        ) from None
    if not isinstance(data, dict):
        raise ValidationFailed("venue.twin_invalid_metadata", params={"reason": "expected a JSON object"})
    try:
        return TwinMetadataIn.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"loc": [str(p) for p in e.get("loc", ())], "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))}
            for e in exc.errors()
        ]
        reason = "; ".join(f"{'.'.join(e['loc']) or 'metadata'}: {e['msg']}" for e in errors)[:300]
        raise ValidationFailed("venue.twin_invalid_metadata", params={"reason": reason}, details=errors) from None


def _normalize_points(points: np.ndarray, units: str, up_axis: str) -> np.ndarray:
    """File units → meters, Z-up → Y-up (``(x, y, z) → (x, z, −y)``)."""
    pts = points * _UNIT_SCALE[units]
    if up_axis == "Z":
        pts = np.stack([pts[:, 0], pts[:, 2], -pts[:, 1]], axis=1)
    return pts


def venue_bounds(raw_min: list[float], raw_max: list[float], meta: TwinMetadataIn) -> dict[str, list[float]]:
    """Axis-aligned bounds (venue frame, meters) of the 8 transformed corners of the raw bounding box."""
    lo, hi = np.asarray(raw_min, np.float64), np.asarray(raw_max, np.float64)
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    pts = _normalize_points(corners, meta.units, meta.up_axis)
    matrix = np.asarray(meta.to_venue, np.float64).reshape(4, 4)
    homo = np.hstack([pts, np.ones((pts.shape[0], 1))]) @ matrix.T
    out = homo[:, :3]
    vmin, vmax = out.min(axis=0), out.max(axis=0)
    return _bounds(vmin, vmax)


def _bounds(vmin: Any, vmax: Any) -> dict[str, list[float]]:
    lo = [round(float(v), 4) for v in vmin]
    hi = [round(float(v), 4) for v in vmax]
    return {"min": lo, "max": hi, "size": [round(b - a, 4) for a, b in zip(lo, hi, strict=True)]}


# =============================================================================================
# persistence
# =============================================================================================
def twin_visible(venue: Venue, level: str | None) -> bool:
    """Owners always; grantees only for official venues (DV-FR-95)."""
    return level == "owner" or (level is not None and bool(venue.is_official))


def current_twin(db: Session, venue_id: str) -> Twin | None:
    return db.scalar(
        select(Twin).where(Twin.venue_id == venue_id).order_by(Twin.created_at.desc(), Twin.id).limit(1)
    )


def visible_twin(db: Session, venue: Venue, level: str | None, *, ready_only: bool = True) -> Twin | None:
    if not twin_visible(venue, level):
        return None
    twin = current_twin(db, venue.id)
    if twin is None or (ready_only and twin.status != "ready"):
        return None
    return twin


def upload_twin(db: Session, ctx: OrgContext, venue: Venue, data: bytes, metadata: TwinMetadataIn) -> Twin:
    """Validate and store a GLB as the venue's twin, replacing any previous twin."""
    raw_min, raw_max = validate_glb(data)
    twin_id = new_id()
    key = venue_key(venue.owner_org_id, venue.id, "twin", f"{twin_id}.glb")
    get_storage().put(key, data, "model/gltf-binary")
    old = list(db.scalars(select(Twin).where(Twin.venue_id == venue.id)).all())
    old_keys = [t.glb_key for t in old]
    try:
        for previous in old:
            db.delete(previous)
        twin = Twin(
            id=twin_id,
            venue_id=venue.id,
            glb_key=key,
            meta={
                "units": metadata.units,
                "up_axis": metadata.up_axis,
                "to_venue": [float(v) for v in metadata.to_venue],
                "bounds": venue_bounds(raw_min, raw_max, metadata),
                "model_bounds": _bounds(raw_min, raw_max),
                "size_bytes": len(data),
            },
            source=metadata.source,
            status="ready",
            created_by=ctx.user.id,
        )
        db.add(twin)
        db.commit()
    except BaseException:
        db.rollback()
        delete_keys([key])
        raise
    delete_keys(k for k in old_keys if k != key)
    db.refresh(twin)
    return twin


def delete_twin(db: Session, venue: Venue) -> int:
    """Delete every twin of *venue* (and its files); a ``twin`` frame falls back to ``none``."""
    twins = list(db.scalars(select(Twin).where(Twin.venue_id == venue.id)).all())
    keys = [t.glb_key for t in twins]
    for twin in twins:
        db.delete(twin)
    if venue.frame_source == FrameSource.twin:
        venue.frame_source = FrameSource.none.value
    db.commit()
    delete_keys(keys)
    return len(twins)


def twin_out(twin: Twin, level: str | None) -> TwinOut:
    meta = twin.meta if isinstance(twin.meta, dict) else {}

    def _b(value: Any) -> TwinBounds | None:
        if isinstance(value, dict) and all(isinstance(value.get(k), list) for k in ("min", "max", "size")):
            return TwinBounds(min=value["min"], max=value["max"], size=value["size"])
        return None

    units = meta.get("units") if meta.get("units") in _UNIT_SCALE else "m"
    up_axis = meta.get("up_axis") if meta.get("up_axis") in ("Y", "Z") else "Y"
    to_venue = meta.get("to_venue")
    if not (isinstance(to_venue, list) and len(to_venue) == 16):
        to_venue = list(TwinMetadataIn().to_venue)
    size = meta.get("size_bytes")
    return TwinOut(
        id=twin.id,
        venue_id=twin.venue_id,
        glb_url=signed_url(twin.glb_key) or "",
        metadata=TwinMetadataOut(
            units=units, up_axis=up_axis, to_venue=[float(v) for v in to_venue],
            bounds=_b(meta.get("bounds")), model_bounds=_b(meta.get("model_bounds")),
        ),
        source=twin.source if twin.source in ("prd2_import", "upload") else "upload",
        status=twin.status if twin.status in ("ready", "processing", "failed") else "ready",
        size_bytes=int(size) if isinstance(size, int) else None,
        read_only=level != "owner",
        created_at=twin.created_at,
        updated_at=twin.updated_at,
    )


__all__ = [
    "GLB_MAGIC",
    "current_twin",
    "delete_twin",
    "parse_glb_header",
    "parse_metadata",
    "twin_out",
    "twin_visible",
    "upload_twin",
    "validate_glb",
    "venue_bounds",
    "visible_twin",
]
