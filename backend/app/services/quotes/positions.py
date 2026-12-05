"""Human-readable item positions for the setup crew (DV-FR-63), in English and Indonesian.

* **Photo placements** (``space="photo"``, ``position=[u, v]`` = normalized base contact point, §5.3):
  horizontal fifth of the frame (``left`` … ``right``) + the zone relation found from the photo's zones
  (``near the aisle start``, ``on the stage``, ``in front of the pelaminan`` …) or a depth band, + the
  ground distance from the camera position when the photo's camera is calibrated (§2.12 geometry).
* **3D placements** (``space="venue3d"``, venue frame §5.1, meters, +Y up): offset from the primary marker
  in the marker's own axes (*right* along the printed edge, *in front* = out of the printed face for wall
  and stand markers, along the printed top edge for floor markers), else coordinates from the venue origin.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.ai.base import CameraModel
from app.core.i18n import t
from app.imaging.geometry import ground_point
from app.imaging.masks import load_mask
from app.services.quotes.labels import zone_name
from app.services.quotes.money import format_number
from app.storage.failures import log_storage_failure

log = logging.getLogger(__name__)

_LOCALES = ("en", "id")
_H_BINS = ((0.2, "left"), (0.4, "center_left"), (0.6, "center"), (0.8, "center_right"), (math.inf, "right"))
#: Containing-zone priority (base points of decor stand on these surfaces).
_CONTAIN_PRIORITY = ("aisle", "stage", "pelaminan", "entrance", "door", "carpet", "table", "backdrop", "pillar",
                     "window", "wall")
#: Zones used as landmarks when the point is not inside an informative zone.
_LANDMARKS = ("pelaminan", "backdrop", "stage", "entrance", "door", "aisle", "pillar", "window", "table")
_NEAR_DISTANCE = 0.08


@dataclass
class ZoneShape:
    """A photo zone reduced to what position descriptions need."""

    id: str
    label: str
    bbox: tuple[float, float, float, float]
    mask: np.ndarray | None = None

    def contains(self, u: float, v: float) -> bool:
        if self.mask is not None and self.mask.size:
            h, w = self.mask.shape[:2]
            x = min(w - 1, max(0, int(u * w)))
            y = min(h - 1, max(0, int(v * h)))
            return bool(self.mask[y, x] > 0)
        x0, y0, bw, bh = self.bbox
        return x0 <= u <= x0 + bw and y0 <= v <= y0 + bh

    def distance(self, u: float, v: float) -> float:
        x0, y0, bw, bh = self.bbox
        dx = max(x0 - u, 0.0, u - (x0 + bw))
        dy = max(y0 - v, 0.0, v - (y0 + bh))
        return math.hypot(dx, dy)


def _bbox(value: Any) -> tuple[float, float, float, float]:
    try:
        x, y, w, h = (float(c) for c in value)
    except (TypeError, ValueError):
        return 0.0, 0.0, 0.0, 0.0
    if not all(math.isfinite(c) for c in (x, y, w, h)):
        return 0.0, 0.0, 0.0, 0.0
    return x, y, max(0.0, w), max(0.0, h)


def zone_shapes(zones: list[Any], storage: Any, size: tuple[int, int] | None) -> list[ZoneShape]:
    """:class:`ZoneShape` per zone; masks are loaded when the storage has them (else the bbox is used)."""
    out = []
    for zone in zones:
        mask = None
        if storage is not None and size and zone.mask_key:
            try:
                mask = load_mask(storage.get(zone.mask_key), size)
            except Exception as exc:  # noqa: BLE001 - a missing/broken mask only reduces precision
                log_storage_failure("read", exc)
                mask = None
        out.append(ZoneShape(id=zone.id, label=str(zone.label), bbox=_bbox(zone.bbox), mask=mask))
    return out


def parse_uv(position: Any) -> tuple[float, float] | None:
    """``[u, v]`` clamped to 0..1, or ``None`` for invalid data."""
    if not isinstance(position, (list, tuple)) or len(position) < 2:
        return None
    try:
        u, v = float(position[0]), float(position[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(u) and math.isfinite(v)):
        return None
    return min(1.0, max(0.0, u)), min(1.0, max(0.0, v))


def parse_xyz(position: Any) -> tuple[float, float, float] | None:
    if not isinstance(position, (list, tuple)) or len(position) < 3:
        return None
    try:
        values = tuple(float(c) for c in position[:3])
    except (TypeError, ValueError):
        return None
    return values if all(math.isfinite(c) for c in values) else None  # type: ignore[return-value]


def _relation(u: float, v: float, zones: list[ZoneShape], forced: ZoneShape | None) -> tuple[str, dict[str, Any]] | None:
    """``(message key, params)`` of the most informative zone relation, or ``None``."""
    candidates = [forced] if forced is not None else [z for z in zones if z.contains(u, v)]
    candidates = [z for z in candidates if z.label in _CONTAIN_PRIORITY]
    if candidates:
        zone = min(candidates, key=lambda z: _CONTAIN_PRIORITY.index(z.label))
        if zone.label == "aisle":
            _, y0, _, bh = zone.bbox
            frac = (v - y0) / bh if bh > 0 else 0.5
            if frac >= 0.66:
                return "setup.pos.aisle_start", {}
            if frac <= 0.33:
                return "setup.pos.aisle_end", {}
            return "setup.pos.aisle_middle", {}
        if zone.label in ("stage", "pelaminan", "carpet"):
            return "setup.pos.on", {"zone": zone.label}
        if zone.label in ("entrance", "door"):
            return "setup.pos.at", {"zone": zone.label}
        if zone.label == "backdrop":
            return "setup.pos.in_front_of", {"zone": zone.label}
        if zone.label in ("pillar", "wall"):
            return "setup.pos.beside", {"zone": zone.label}
        return "setup.pos.near", {"zone": zone.label}
    near = [(z.distance(u, v), z) for z in zones if z.label in _LANDMARKS]
    near = [(d, z) for d, z in near if d <= _NEAR_DISTANCE]
    if not near:
        return None
    _, zone = min(near, key=lambda dz: (dz[0], _LANDMARKS.index(dz[1].label)))
    if zone.label in ("pelaminan", "backdrop", "stage") and v >= zone.bbox[1] + zone.bbox[3]:
        return "setup.pos.in_front_of", {"zone": zone.label}
    if zone.label == "pillar":
        return "setup.pos.beside", {"zone": zone.label}
    return "setup.pos.near", {"zone": zone.label}


def describe_photo_position(
    position: Any,
    *,
    zones: list[ZoneShape],
    camera: dict[str, Any] | None,
    width: int,
    height: int,
    zone_id: str | None = None,
) -> tuple[dict[str, str], list[float] | None]:
    """``({"en", "id"}, [u, v])`` for a photo placement (see module docs)."""
    uv = parse_uv(position)
    if uv is None:
        return {loc: t("setup.pos.unknown", loc) for loc in _LOCALES}, None
    u, v = uv
    horizontal = next(name for limit, name in _H_BINS if u < limit)
    forced = next((z for z in zones if z.id == zone_id), None) if zone_id else None
    relation = _relation(u, v, zones, forced)
    cam = None
    if width > 0 and height > 0:
        try:
            cam = CameraModel.from_dict(camera, width, height)
        except ValueError:
            cam = None
    depth_key = None
    if relation is None:
        horizon = cam.horizon_v if cam is not None else 0.5
        if v > horizon + 0.01 and horizon < 1:
            d = (v - horizon) / (1 - horizon)
            depth_key = "setup.pos.d.front" if d >= 0.6 else "setup.pos.d.middle" if d >= 0.25 else "setup.pos.d.back"
    distance = None
    if cam is not None and isinstance(camera, dict) and camera.get("calibrated"):
        ground = ground_point(u * width, v * height, cam)
        if ground is not None:
            meters = math.hypot(*ground)
            if 0.3 <= meters <= 200:
                distance = round(meters * 2) / 2
    out: dict[str, str] = {}
    for loc in _LOCALES:
        parts = [t(f"setup.pos.h.{horizontal}", loc)]
        if relation is not None:
            key, params = relation
            parts.append(t(key, loc, **{k: zone_name(p, loc) for k, p in params.items()}))
        elif depth_key:
            parts.append(t(depth_key, loc))
        if distance is not None:
            parts.append(t("setup.pos.distance", loc, distance=format_number(distance, loc, max_decimals=1)))
        out[loc] = ", ".join(parts)
    return out, [round(u, 4), round(v, 4)]


# ---------------------------------------------------------------------------------------------
# 3D placements
# ---------------------------------------------------------------------------------------------
def _quat(value: Any) -> tuple[float, float, float, float]:
    try:
        x, y, z, w = (float(c) for c in value)
    except (TypeError, ValueError):
        return 0.0, 0.0, 0.0, 1.0
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if not math.isfinite(norm) or norm < 1e-9:
        return 0.0, 0.0, 0.0, 1.0
    return x / norm, y / norm, z / norm, w / norm


def rotate(q: tuple[float, float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Rotate vector *v* by unit quaternion *q* = (x, y, z, w)."""
    qx, qy, qz, qw = q
    vx, vy, vz = v
    ix = qw * vx + qy * vz - qz * vy
    iy = qw * vy + qz * vx - qx * vz
    iz = qw * vz + qx * vy - qy * vx
    iw = -qx * vx - qy * vy - qz * vz
    return (
        ix * qw + iw * -qx + iy * -qz - iz * -qy,
        iy * qw + iw * -qy + iz * -qx - ix * -qz,
        iz * qw + iw * -qz + ix * -qy - iy * -qx,
    )


@dataclass
class MarkerRef:
    code: int
    label: str | None
    position: tuple[float, float, float]
    rotation: tuple[float, float, float, float]
    mount: str


def marker_ref(marker: Any) -> MarkerRef | None:
    if marker is None:
        return None
    pos = parse_xyz(marker.position) or (0.0, 0.0, 0.0)
    return MarkerRef(code=int(marker.code), label=(marker.label or None), position=pos,
                     rotation=_quat(marker.rotation), mount=str(marker.mount or "wall"))


def describe_venue_position(position: Any, marker: MarkerRef | None) -> tuple[dict[str, str], dict[str, Any] | None]:
    """``({"en", "id"}, coords)`` for a 3D placement (see module docs)."""
    xyz = parse_xyz(position)
    if xyz is None:
        return {loc: t("setup.pos.unknown", loc) for loc in _LOCALES}, None
    x, y, z = xyz
    coords: dict[str, Any] = {"frame": "venue", "x": round(x, 3), "y": round(y, 3), "z": round(z, 3),
                              "right_m": None, "forward_m": None, "distance_m": round(math.hypot(x, z), 2),
                              "marker_code": None, "marker_label": None}
    if marker is None:
        text = {loc: t("setup.pos.origin", loc, x=format_number(x, loc, max_decimals=1),
                       z=format_number(z, loc, max_decimals=1)) for loc in _LOCALES}
        return text, coords
    d = (x - marker.position[0], y - marker.position[1], z - marker.position[2])
    qx, qy, qz, qw = marker.rotation
    local = rotate((-qx, -qy, -qz, qw), d)
    right = local[0]
    forward = local[1] if marker.mount == "floor" else local[2]
    coords.update({"frame": "marker", "right_m": round(right, 2), "forward_m": round(forward, 2),
                   "distance_m": round(math.hypot(right, forward), 2), "marker_code": marker.code,
                   "marker_label": marker.label})
    text = {}
    for loc in _LOCALES:
        text[loc] = t(
            "setup.pos.marker",
            loc,
            right=format_number(abs(right), loc, max_decimals=1),
            right_dir=t("setup.pos.dir.right" if right >= 0 else "setup.pos.dir.left", loc),
            forward=format_number(abs(forward), loc, max_decimals=1),
            forward_dir=t("setup.pos.dir.front" if forward >= 0 else "setup.pos.dir.behind", loc),
            code=marker.code,
            label=f" ({marker.label})" if marker.label else "",
        )
    return text, coords


__all__ = [
    "MarkerRef",
    "ZoneShape",
    "describe_photo_position",
    "describe_venue_position",
    "marker_ref",
    "parse_uv",
    "parse_xyz",
    "rotate",
    "zone_shapes",
]
