"""Single-view ground-plane camera model (ARCHITECTURE §2.12, DV-FR-12).

Model
-----
Pinhole camera with the principal point at the image centre (``cx = W/2``), level except for a roll
about the optical axis (``roll_deg``), image ``y`` pointing down, horizon row ``v_h = horizon_v · H``,
camera height ``h`` above the floor and focal length ``f = max(W, H) · f35_mm / 36`` pixels.

World frame (meters): ``X`` right, ``Y`` up (floor at ``Y = 0``), ``Z`` forward (distance along the
optical axis). A world point projects to::

    u' = cx + f · X / Z
    v' = v_h + f · (h − Y) / Z

where ``(u', v')`` are *level* (un-rolled) image coordinates. The actual image coordinates are the level
ones rotated by ``roll_deg`` about the image centre: ``(u, v) = R(roll) · (u' − cx, v' − H/2) + (cx, H/2)``
with ``R(θ) = [[cos θ, −sin θ], [sin θ, cos θ]]`` (positive roll turns the picture clockwise on screen).
All functions taking image points accept *actual* image coordinates in pixels (continuous; the centre of
pixel ``(x, y)`` is ``(x + 0.5, y + 0.5)``) and un-roll them first.

Inverse for a floor point (``Y = 0``): ``Z = f·h/(v' − v_h)``, ``X = (u' − cx)·Z/f``; a pixel row ``v``
covers ``(v − v_h)/h`` pixels per meter at its depth; the floor area seen by one pixel is ``Z³/(f²·h)``.
Every relation scales linearly with ``h``, which is what the calibration functions exploit.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, TypedDict

import cv2
import numpy as np

from app.ai.base import CameraModel
from app.imaging.masks import to_binary

__all__ = [
    "CEILING_LABELS",
    "FLOOR_LABELS",
    "FOOTPRINT_LABELS",
    "PLATFORM_LABELS",
    "VERTICAL_LABELS",
    "ZoneSize",
    "calibrate_from_floor_distance",
    "calibrate_from_vertical",
    "camera_from_exif",
    "ground_area_m2",
    "ground_point",
    "object_pixel_height",
    "pixels_per_meter_at",
    "project_ground",
    "project_point",
    "unroll",
    "zone_size",
]

FLOOR_LABELS = frozenset({"floor", "carpet", "aisle"})
PLATFORM_LABELS = frozenset({"stage"})
VERTICAL_LABELS = frozenset({"wall", "backdrop", "pelaminan", "entrance", "window", "door", "pillar"})
FOOTPRINT_LABELS = frozenset({"table", "chair"})
CEILING_LABELS = frozenset({"ceiling"})

#: Elevation (m) assumed for the base of a zone when the caller does not pass ``elevation_m``.
DEFAULT_ELEVATION_M: dict[str, float] = {"stage": 0.6, "window": 0.9}

_HORIZON_MARGIN = 0.01  # ground_point: reject rows within 1 % of H below the horizon
_AREA_BAND = 0.02  # area/size integration: exclude the 2 % band nearest the horizon


class ZoneSize(TypedDict, total=False):
    """``Zone.size`` (§4.6). Sizes in meters / square meters; ``confidence`` 0..1."""

    width_m: float
    depth_m: float
    height_m: float
    area_m2: float
    length_m: float
    confidence: float
    method: str


# ---------------------------------------------------------------------------------------------
# coordinate helpers
# ---------------------------------------------------------------------------------------------
def unroll(u: Any, v: Any, cam: CameraModel) -> tuple[Any, Any]:
    """Image coordinates → level (un-rolled) coordinates. Works on scalars and arrays."""
    if cam.roll_deg == 0.0:
        return u, v
    th = math.radians(cam.roll_deg)
    c, s = math.cos(th), math.sin(th)
    du = np.asarray(u, dtype=np.float64) - cam.cx
    dv = np.asarray(v, dtype=np.float64) - cam.cy
    uu = cam.cx + du * c + dv * s
    vv = cam.cy - du * s + dv * c
    if np.ndim(uu) == 0:
        return float(uu), float(vv)
    return uu, vv


def _reroll(u: Any, v: Any, cam: CameraModel) -> tuple[Any, Any]:
    """Level coordinates → image coordinates (inverse of :func:`unroll`)."""
    if cam.roll_deg == 0.0:
        return u, v
    th = math.radians(cam.roll_deg)
    c, s = math.cos(th), math.sin(th)
    du = np.asarray(u, dtype=np.float64) - cam.cx
    dv = np.asarray(v, dtype=np.float64) - cam.cy
    uu = cam.cx + du * c - dv * s
    vv = cam.cy + du * s + dv * c
    if np.ndim(uu) == 0:
        return float(uu), float(vv)
    return uu, vv


def project_point(x: float, y: float, z: float, cam: CameraModel) -> tuple[float, float] | None:
    """Project a world point (meters; ``y`` up from the floor) to image pixels. ``None`` behind the camera."""
    if not z > 1e-9:
        return None
    f = cam.focal_px
    u = cam.cx + f * x / z
    v = cam.horizon_px + f * (cam.camera_height_m - y) / z
    return _reroll(u, v, cam)


def project_ground(x: float, z: float, cam: CameraModel) -> tuple[float, float] | None:
    """Project a floor point ``(X, Z)`` to image pixels (``None`` behind the camera)."""
    return project_point(x, 0.0, z, cam)


def ground_point(u: float, v: float, cam: CameraModel, *, elevation_m: float = 0.0) -> tuple[float, float] | None:
    """Floor point ``(X, Z)`` in meters seen at image pixel ``(u, v)``.

    ``Z = f·h/(v − v_h)``, ``X = (u − cx)·Z/f`` (``h`` = camera height above the plane at
    ``elevation_m``). ``None`` when the pixel is above the horizon or within 1 % of H below it, or when
    the plane is not below the camera.
    """
    h_eff = cam.camera_height_m - float(elevation_m)
    if h_eff <= 1e-6:
        return None
    uu, vv = unroll(u, v, cam)
    vh = cam.horizon_px
    if not vv > vh + _HORIZON_MARGIN * cam.height:
        return None
    f = cam.focal_px
    z = f * h_eff / (vv - vh)
    x = (uu - cam.cx) * z / f
    return float(x), float(z)


def pixels_per_meter_at(v: float, cam: CameraModel, u: float | None = None) -> float:
    """Pixels per meter for an object standing on the floor row ``v``: ``(v − v_h)/h``.

    With a rolled camera pass ``u`` too (otherwise the image centre column is assumed). Returns ``0.0``
    for rows above / too close to the horizon (callers must check ``> 0`` before dividing).
    """
    uu = cam.cx if u is None else u
    _, vv = unroll(uu, v, cam)
    d = vv - cam.horizon_px
    if d <= _HORIZON_MARGIN * cam.height:
        return 0.0
    return float(d / cam.camera_height_m)


def object_pixel_height(height_m: float, v_base: float, cam: CameraModel, u: float | None = None) -> float:
    """Pixel height of an object of ``height_m`` meters standing on the floor at row ``v_base``."""
    return float(height_m) * pixels_per_meter_at(v_base, cam, u)


def _pixel_centres(mask: np.ndarray, cam: CameraModel) -> tuple[np.ndarray, np.ndarray]:
    ys, xs = np.nonzero(mask)
    u = xs.astype(np.float64) + 0.5
    v = ys.astype(np.float64) + 0.5
    uu, vv = unroll(u, v, cam)
    return np.asarray(uu, dtype=np.float64), np.asarray(vv, dtype=np.float64)


def _camera_for(mask: np.ndarray, cam: CameraModel) -> CameraModel:
    h, w = mask.shape[:2]
    return cam.scaled_to(w, h)


def ground_area_m2(mask: Any, cam: CameraModel, *, elevation_m: float = 0.0) -> float:
    """Floor area (m²) covered by the mask: Σ over pixels below the horizon band of ``Z³/(f²·h)``.

    Pixels above the horizon and in the 2 % band nearest to it are excluded (depth is unreliable there).
    A mask of a different (same aspect) size than the camera image is handled by scaling the camera.
    """
    m = to_binary(mask) > 0
    if not m.any():
        return 0.0
    cam = _camera_for(m, cam)
    h_eff = cam.camera_height_m - float(elevation_m)
    if h_eff <= 1e-6:
        return 0.0
    _, vv = _pixel_centres(m, cam)
    vh = cam.horizon_px
    d = vv[vv > vh + _AREA_BAND * cam.height] - vh
    if d.size == 0:
        return 0.0
    f = cam.focal_px
    z = f * h_eff / d
    return float(np.sum(z**3) / (f * f * h_eff))


# ---------------------------------------------------------------------------------------------
# calibration
# ---------------------------------------------------------------------------------------------
def _uv(p: Sequence[float], name: str) -> tuple[float, float]:
    try:
        u, v = float(p[0]), float(p[1])
    except (TypeError, ValueError, IndexError):
        raise ValueError(f"{name} must be a (u, v) pixel pair") from None
    if not (math.isfinite(u) and math.isfinite(v)):
        raise ValueError(f"{name} must be finite")
    return u, v


def _check_length(value: float, name: str) -> float:
    x = float(value)
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"{name} must be a positive number")
    return x


def _with_height(cam: CameraModel, h: float) -> CameraModel:
    if not 0.05 <= h <= 200.0:
        raise ValueError(
            f"calibration gives an implausible camera height of {h:.2f} m; check the points and the length"
        )
    return cam.replace(camera_height_m=h, calibrated=True, source="user")


def calibrate_from_floor_distance(
    p1: Sequence[float], p2: Sequence[float], length_m: float, cam: CameraModel
) -> CameraModel:
    """Camera height from a known floor distance between two image points (pixels).

    Ground coordinates scale linearly with ``h``: ``h' = length_m / |G(p1; h=1) − G(p2; h=1)|``.
    :raises ValueError: a point at/above the horizon, coincident points or an implausible result.
    """
    length = _check_length(length_m, "length_m")
    unit = cam.replace(camera_height_m=1.0)
    g1 = ground_point(*_uv(p1, "p1"), unit)
    g2 = ground_point(*_uv(p2, "p2"), unit)
    if g1 is None or g2 is None:
        raise ValueError("both points must be on the floor, below the horizon")
    d = math.hypot(g1[0] - g2[0], g1[1] - g2[1])
    if d < 1e-9:
        raise ValueError("the two points must be different")
    return _with_height(cam, length / d)


def calibrate_from_vertical(
    base_uv: Sequence[float], top_uv: Sequence[float], height_m: float, cam: CameraModel
) -> CameraModel:
    """Camera height from an upright object of known height standing on the floor.

    ``h' = height_m · (v_b − v_h) / (v_b − v_t)`` (base row ``v_b`` below the horizon, top row ``v_t``).
    :raises ValueError: base above the horizon, top not above the base, or an implausible result.
    """
    height = _check_length(height_m, "height_m")
    bu, bv = _uv(base_uv, "base_uv")
    tu, tv = _uv(top_uv, "top_uv")
    _, vb = unroll(bu, bv, cam)
    _, vt = unroll(tu, tv, cam)
    vh = cam.horizon_px
    if not vb > vh + _HORIZON_MARGIN * cam.height:
        raise ValueError("the base point must be on the floor, below the horizon")
    if not vb - vt > 0.5:
        raise ValueError("the top point must be above the base point")
    return _with_height(cam, height * (vb - vh) / (vb - vt))


# ---------------------------------------------------------------------------------------------
# zone sizes
# ---------------------------------------------------------------------------------------------
def _main_components(mask: np.ndarray, rel: float = 0.05, near: float = 0.03) -> np.ndarray:
    """Drop isolated specks but keep fragments of the zone split by occluders (chairs, people, …).

    Components are computed after a small morphological closing (thin occluders do not split the zone);
    a component is kept when it has ≥ ``rel`` of the largest area or lies within ``near`` × image diagonal
    of the largest component. Only original mask pixels are returned.
    """
    m8 = mask.astype(np.uint8)
    closed = cv2.morphologyEx(m8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    closed &= 1  # closing must not add pixels outside the original support when re-masked below
    n, labels, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
    if n <= 2:
        return mask
    areas = stats[1:, cv2.CC_STAT_AREA].astype(np.float64)
    main = int(np.argmax(areas)) + 1
    mx, my, mw, mh = (int(v) for v in stats[main, :4])
    reach = near * math.hypot(*mask.shape[:2])
    keep = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area >= rel * areas.max():
            keep.append(i)
            continue
        gap_x = max(0, max(x, mx) - min(x + w, mx + mw))
        gap_y = max(0, max(y, my) - min(y + h, my + mh))
        if math.hypot(gap_x, gap_y) <= reach:
            keep.append(i)
    return mask & np.isin(labels, keep)


def _hull_ground(u: np.ndarray, v: np.ndarray, cam: CameraModel, h_eff: float, sign: float,
                 band: float) -> np.ndarray | None:
    """Ground (X, Z) points of the convex hull of pixel squares (centres ± 0.5 px), clamped to the band.

    ``sign`` = +1 for a plane below the camera (floor-like), −1 for a plane above (ceiling).
    """
    pts = np.stack([u, v], axis=1).astype(np.float32)
    if pts.shape[0] >= 3:
        hull = cv2.convexHull(pts).reshape(-1, 2).astype(np.float64)
    else:
        hull = pts.astype(np.float64)
    offs = np.array([[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]])
    corners = (hull[:, None, :] + offs[None, :, :]).reshape(-1, 2)
    vh = cam.horizon_px
    d = sign * (corners[:, 1] - vh)
    d = np.maximum(d, band)
    f = cam.focal_px
    z = f * abs(h_eff) / d
    x = (corners[:, 0] - cam.cx) * z / f
    return np.stack([x, z], axis=1)


def _plane_size(u: np.ndarray, v: np.ndarray, cam: CameraModel, h_eff: float, sign: float) -> dict[str, float]:
    """Area, X/Z extents and min-area-rectangle sides of a horizontal plane region."""
    vh = cam.horizon_px
    band = _AREA_BAND * cam.height
    d = sign * (v - vh)
    keep = d > band
    if not keep.any():
        return {}
    uu, vv, dd = u[keep], v[keep], d[keep]
    f = cam.focal_px
    z = f * abs(h_eff) / dd
    area = float(np.sum(z**3) / (f * f * abs(h_eff)))
    ground = _hull_ground(uu, vv, cam, h_eff, sign, band)
    if ground is None or ground.shape[0] == 0:
        return {"area_m2": area}
    width = float(ground[:, 0].max() - ground[:, 0].min())
    depth = float(ground[:, 1].max() - ground[:, 1].min())
    (_, _), (rw, rh), _ = cv2.minAreaRect(ground.astype(np.float32))
    return {
        "area_m2": area,
        "width_m": width,
        "depth_m": depth,
        "rect_long_m": float(max(rw, rh)),
        "rect_short_m": float(min(rw, rh)),
        "band_fraction": float(1.0 - keep.mean()),
    }


def _floor_size(u: np.ndarray, v: np.ndarray, cam: CameraModel, label: str, elevation: float) -> ZoneSize:
    h_eff = cam.camera_height_m - elevation
    if h_eff <= 0.05:
        return {"confidence": 0.05, "method": "ground_plane"}
    s = _plane_size(u, v, cam, h_eff, +1.0)
    if not s:
        return {"confidence": 0.05, "method": "ground_plane"}
    conf = 0.75 * (1.0 - 0.5 * s.get("band_fraction", 0.0))
    out: ZoneSize = {"area_m2": s["area_m2"], "confidence": conf, "method": "ground_plane"}
    if "width_m" in s:
        if label == "aisle":
            out["length_m"] = s["rect_long_m"]
            out["width_m"] = s["rect_short_m"]
        else:
            out["width_m"] = s["width_m"]
            out["depth_m"] = s["depth_m"]
    return out


def _column_extents(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per integer column of (un-rolled) u: column centre, max v (bottom) and min v (top)."""
    cols = np.floor(u).astype(np.int64)
    order = np.argsort(cols, kind="stable")
    cols_s, v_s = cols[order], v[order]
    uniq, start = np.unique(cols_s, return_index=True)
    vmax = np.maximum.reduceat(v_s, start)
    vmin = np.minimum.reduceat(v_s, start)
    return uniq.astype(np.float64) + 0.5, vmax, vmin


def _platform_size(u: np.ndarray, v: np.ndarray, cam: CameraModel, elevation: float, assumed: bool) -> ZoneSize:
    """Stage/platform: width from the front contact line on the floor, depth from the top surface."""
    f, h, vh = cam.focal_px, cam.camera_height_m, cam.horizon_px
    band = _AREA_BAND * cam.height
    col_u, col_vb, _ = _column_extents(u, v)
    vb_edge = col_vb + 0.5
    ok = vb_edge - vh > band
    if not ok.any():
        return {"confidence": 0.05, "method": "ground_plane"}
    zc = f * h / (vb_edge[ok] - vh)
    # Occluders in front (chairs, pillars, people) can only hide the bottom of a column, which makes its
    # contact look *farther*; the nearest contacts are the true front edge. Use a low percentile.
    z_front = float(np.percentile(zc, 15))
    width = (float(col_u[ok].max()) - float(col_u[ok].min()) + 1.0) * z_front / f
    out: ZoneSize = {"width_m": width, "height_m": float(elevation), "method": "ground_plane"}
    h_top = h - elevation
    depth = None
    if h_top > 0.05:
        # Pixels above the front face's top edge (a row, for a frontal platform) are the top surface.
        v_top_front = vh + f * h_top / z_front
        top = (v < v_top_front) & (v - vh > band)
        if top.any():
            v_far = float(v[top].min()) - 0.5
            z_far = f * h_top / max(v_far - vh, band)
            depth = max(0.0, z_far - z_front)
    if depth is not None:
        out["depth_m"] = depth
        out["area_m2"] = width * depth
    out["confidence"] = 0.35 if assumed else 0.55
    return out


def _vertical_size(u: np.ndarray, v: np.ndarray, cam: CameraModel, elevation: float, base_conf: float) -> ZoneSize:
    """Upright planar object: ppm from the bottom contact row (contract §2.12)."""
    h_eff = cam.camera_height_m - elevation
    vh = cam.horizon_px
    v_b = float(v.max()) + 0.5
    v_t = float(v.min()) - 0.5
    u0, u1 = float(u.min()) - 0.5, float(u.max()) + 0.5
    d = v_b - vh
    margin = _HORIZON_MARGIN * cam.height
    if abs(h_eff) < 1e-3 or (h_eff > 0 and d <= margin) or (h_eff < 0 and d >= -margin):
        return {"confidence": 0.05, "method": "ground_plane"}
    ppm = d / h_eff
    return {
        "width_m": (u1 - u0) / ppm,
        "height_m": (v_b - v_t) / ppm,
        "confidence": base_conf,
        "method": "ground_plane",
    }


def _footprint_size(u: np.ndarray, v: np.ndarray, cam: CameraModel) -> ZoneSize:
    """Tables/chairs: diameter of a round footprint standing on the floor.

    The lowest mask row is the footprint's nearest floor point (depth ``Z_f``); the silhouette's left and
    right edges are the tangents from the camera to the footprint circle (viewing angles ``θ₀``, ``θ₁``).
    For a circle of radius ``r`` centred at depth ``Z_f + r`` this gives exactly
    ``r = Z_f·s / (cos θ_c − s)`` with ``s = sin((θ₁ − θ₀)/2)`` and ``θ_c = (θ₀ + θ₁)/2`` (also off-axis).
    """
    f, h, vh = cam.focal_px, cam.camera_height_m, cam.horizon_px
    v_b = float(v.max()) + 0.5
    d = v_b - vh
    if d <= _HORIZON_MARGIN * cam.height:
        return {"confidence": 0.05, "method": "ground_plane"}
    z_front = f * h / d
    th0 = math.atan((float(u.min()) - 0.5 - cam.cx) / f)
    th1 = math.atan((float(u.max()) + 0.5 - cam.cx) / f)
    s = math.sin((th1 - th0) / 2.0)
    c = math.cos((th0 + th1) / 2.0)
    if c - s > 0.05:
        width = 2.0 * z_front * s / (c - s)
    else:  # extremely wide/near footprint: fall back to the width at the contact row
        width = (float(u.max() - u.min()) + 1.0) * h / d
    return {"width_m": width, "confidence": 0.5, "method": "ground_plane"}


def _ceiling_size(
    u: np.ndarray,
    v: np.ndarray,
    cam: CameraModel,
    floor_mask: Any,
    venue_dimensions: Mapping[str, Any] | None,
) -> ZoneSize:
    dims = dict(venue_dimensions or {})

    def _num(key: str) -> float | None:
        try:
            x = float(dims.get(key)) if dims.get(key) is not None else None
        except (TypeError, ValueError):
            return None
        return x if x is not None and math.isfinite(x) and x > 0 else None

    ceiling_h = _num("ceiling_height_m")
    if ceiling_h is not None and ceiling_h > cam.camera_height_m + 0.1:
        s = _plane_size(u, v, cam, ceiling_h - cam.camera_height_m, -1.0)
        if s:
            out: ZoneSize = {"area_m2": s["area_m2"], "confidence": 0.5, "method": "ground_plane",
                             "height_m": ceiling_h}
            if "width_m" in s:
                out["width_m"] = s["width_m"]
                out["depth_m"] = s["depth_m"]
            return out
    if floor_mask is not None:
        fm = to_binary(floor_mask) > 0
        if fm.any():
            fcam = _camera_for(fm, cam)
            fm = _main_components(fm)
            fu, fv = _pixel_centres(fm, fcam)
            s = _plane_size(fu, fv, fcam, fcam.camera_height_m, +1.0)
            if "width_m" in s:
                return {
                    "area_m2": s["width_m"] * s["depth_m"],
                    "width_m": s["width_m"],
                    "depth_m": s["depth_m"],
                    "confidence": 0.35,
                    "method": "ground_plane",
                }
    floor_area = _num("floor_area_m2")
    if floor_area is not None:
        return {"area_m2": floor_area, "confidence": 0.3, "method": "manual"}
    width, length = _num("width_m"), _num("length_m")
    if width is not None and length is not None:
        return {"area_m2": width * length, "width_m": width, "depth_m": length, "confidence": 0.3,
                "method": "manual"}
    return {"confidence": 0.05, "method": "ground_plane"}


def zone_size(
    mask: Any,
    label: str,
    cam: CameraModel,
    *,
    elevation_m: float | None = None,
    floor_mask: Any = None,
    venue_dimensions: Mapping[str, Any] | None = None,
) -> ZoneSize:
    """Approximate metric size of a zone (§4.6) from its mask and the camera model.

    * floor, carpet, aisle → ground projection: ``area_m2``, ``width_m`` (X extent) and ``depth_m``
      (Z extent); for the aisle ``length_m``/``width_m`` are the sides of the minimum-area rectangle;
    * stage → platform: ``width_m`` from the front contact line on the floor, ``height_m`` = elevation
      (``elevation_m`` or an assumed 0.6 m), ``depth_m`` from the top surface, ``area_m2 = width·depth``;
    * wall, backdrop, pelaminan, entrance, window, door, pillar → upright plane: ``width_m`` and
      ``height_m`` from the bottom contact row's pixels-per-meter. Objects whose base is not on the floor
      need ``elevation_m`` (a backdrop standing on a stage; windows assume a 0.9 m sill);
    * table, chair → ``width_m``: diameter of the (round) footprint from its contact row and silhouette;
    * ceiling → plane at ``venue_dimensions["ceiling_height_m"]`` when known, else the footprint of
      ``floor_mask``, else ``floor_area_m2`` / ``width_m × length_m`` of ``venue_dimensions``;
    * anything else → treated as an upright object with low confidence.

    Values are rounded to 2 decimals; ``confidence`` is lower for uncalibrated cameras and assumed
    elevations. An empty mask yields ``{"confidence": 0.0, "method": "ground_plane"}``.
    """
    m = to_binary(mask) > 0
    if m.size == 0 or not m.any():
        return {"confidence": 0.0, "method": "ground_plane"}
    cam = _camera_for(m, cam)
    lbl = (label or "other").strip().lower()
    m = _main_components(m)
    u, v = _pixel_centres(m, cam)
    assumed = elevation_m is None
    elevation = float(elevation_m) if elevation_m is not None else DEFAULT_ELEVATION_M.get(lbl, 0.0)
    if not math.isfinite(elevation):
        raise ValueError("elevation_m must be finite")

    if lbl in FLOOR_LABELS:
        out = _floor_size(u, v, cam, lbl, elevation)
    elif lbl in PLATFORM_LABELS:
        out = _platform_size(u, v, cam, elevation, assumed)
    elif lbl in CEILING_LABELS:
        out = _ceiling_size(u, v, cam, floor_mask, venue_dimensions)
    elif lbl in FOOTPRINT_LABELS:
        out = _footprint_size(u, v, cam)
    elif lbl in VERTICAL_LABELS:
        base = 0.45 if lbl == "wall" else 0.6
        if lbl in DEFAULT_ELEVATION_M and assumed:
            base *= 0.7
        out = _vertical_size(u, v, cam, elevation, base)
    else:
        out = _vertical_size(u, v, cam, elevation, 0.3)

    conf = float(out.get("confidence", 0.0))
    if not cam.calibrated:
        conf *= 0.75
    if lbl not in FLOOR_LABELS and lbl not in CEILING_LABELS:
        h, w = m.shape
        rows = np.flatnonzero(m.any(axis=1))
        cols = np.flatnonzero(m.any(axis=0))
        if rows[0] == 0 or rows[-1] == h - 1 or cols[0] == 0 or cols[-1] == w - 1:
            conf *= 0.85  # the zone is cut by the image border: extents are lower bounds
    result: ZoneSize = {}
    for key in ("width_m", "depth_m", "height_m", "area_m2", "length_m"):
        val = out.get(key)
        if val is not None and math.isfinite(float(val)):
            result[key] = round(float(val), 2)  # type: ignore[literal-required]
    result["confidence"] = round(min(1.0, max(0.0, conf)), 2)
    result["method"] = str(out.get("method", "ground_plane"))
    return result


# ---------------------------------------------------------------------------------------------
# EXIF → camera
# ---------------------------------------------------------------------------------------------
def _exif_num(exif: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key in exif and exif[key] is not None:
            raw = exif[key]
            try:
                if isinstance(raw, (tuple, list)) and len(raw) == 2:
                    val = float(raw[0]) / float(raw[1])
                else:
                    val = float(raw)
            except (TypeError, ValueError, ZeroDivisionError):
                continue
            if math.isfinite(val):
                return val
    return None


def camera_from_exif(exif: Mapping[str, Any] | None, width: int, height: int) -> CameraModel:
    """Camera model from EXIF fields (as returned in ``load_upload(...).meta["exif"]``).

    ``FocalLengthIn35mmFilm`` (10..300 mm) is used directly (``source="exif"``). Without it, a
    ``FocalLength`` ≥ 10 mm (interchangeable-lens camera) is converted with an APS-C crop factor of 1.5;
    smaller focal lengths (phones: sensor sizes vary 3.5–8× crop) fall back to the default 26 mm.
    The horizon defaults to the image centre and the camera height to 1.5 m (``calibrated=False``).
    Also accepts snake_case keys (``focal_length_35mm``, ``focal_length_mm``).
    """
    data = exif if isinstance(exif, Mapping) else {}
    f35 = _exif_num(data, "FocalLengthIn35mmFilm", "focal_length_35mm", "f35_mm")
    if f35 is not None and 10.0 <= f35 <= 300.0:
        return CameraModel(width=width, height=height, f35_mm=f35, source="exif")
    focal = _exif_num(data, "FocalLength", "focal_length_mm")
    if focal is not None and 10.0 <= focal <= 600.0:
        return CameraModel(width=width, height=height, f35_mm=min(300.0, max(10.0, focal * 1.5)), source="exif")
    return CameraModel(width=width, height=height)
