"""Deterministic synthetic test data (ARCHITECTURE §7): venues with ground-truth masks and decor items.

* :func:`synth_venue` renders a one-point-perspective event venue by **ray casting** every pixel with
  exactly the ground-plane camera model of :mod:`app.imaging.geometry` (pinhole, principal point at the
  image centre, horizon row ``horizon_v·H``, focal ``max(W, H)·f35/36``, camera height ``h``). Masks are
  therefore pixel-accurate with correct occlusion, and ``zone_size`` on the ground-truth masks recovers
  the metric sizes returned in the camera dict.

  ``variant="ballroom"``: ceiling (coffers, downlights, chandelier glows), back wall + side walls
  (wainscoting, mouldings, uplights), marble floor border + patterned carpet, aisle runner from the bottom
  centre to the stage, stage/pelaminan platform against the back wall (top + skirted front), backdrop
  above it, bridal sofa (``pelaminan``), two pillars, ≥ 2 windows, a door, 4–6 round tables with white
  linen + centrepieces, gold chairs. ``variant="garden"``: lawn, sky, hedge, wooden deck stage with a
  floral backdrop, aisle, tables and chairs.

* :func:`synth_item` renders a photographed decor item (arch with a real opening, flower stand with a
  thin stem, low centerpiece, backdrop panel, chiavari chair with see-through spindles) on a plain,
  gradient or cluttered background (clutter in the item's own colors, crossing behind it) with its
  ground-truth alpha (pixel coverage ≥ 50 % of 2×2 supersampled geometry).

Everything is seeded (``numpy.random.default_rng``) and deterministic; different seeds give different
valid layouts. Run ``python tests/synth.py <outdir>`` to write venue samples with mask overlays and item
samples with alpha previews.
"""

from __future__ import annotations

import copy
import math
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:  # allow ``python tests/synth.py`` from anywhere
    sys.path.insert(0, str(_BACKEND))

from app.ai.base import CameraModel  # noqa: E402

__all__ = ["ITEM_BACKGROUNDS", "ITEM_CATEGORY", "ITEM_KINDS", "VENUE_LABELS", "main", "synth_item", "synth_venue"]

VENUE_LABELS: tuple[str, ...] = (
    "ceiling", "wall", "floor", "carpet", "aisle", "stage", "backdrop", "pelaminan", "pillar", "window", "door",
    "table", "chair", "other",
)
_LID = {name: i + 1 for i, name in enumerate(VENUE_LABELS)}
ITEM_KINDS: tuple[str, ...] = ("arch", "flower_stand", "centerpiece", "backdrop_panel", "chair")
_INF = np.float32(np.inf)


# =============================================================================================
# ray caster
# =============================================================================================
@dataclass
class _Obj:
    """Per-object parameters used by the shaders (indexed by the ``obj`` id stored per pixel)."""

    kind: str
    params: dict[str, Any] = field(default_factory=dict)


class _Scene:
    """Vectorized ray caster: one ray per pixel centre, camera at ``(0, h, 0)`` looking down +Z."""

    def __init__(self, cam: CameraModel) -> None:
        self.cam = cam
        self.W, self.H = cam.width, cam.height
        f, vh, cx, cy = cam.focal_px, cam.horizon_px, cam.cx, cam.cy
        u, v = np.meshgrid(np.arange(self.W, dtype=np.float64) + 0.5, np.arange(self.H, dtype=np.float64) + 0.5)
        if cam.roll_deg:
            th = math.radians(cam.roll_deg)
            c, s = math.cos(th), math.sin(th)
            du, dv = u - cx, v - cy
            u, v = cx + du * c + dv * s, cy - du * s + dv * c  # un-roll (same as geometry.unroll)
        self.dx = ((u - cx) / f).ravel()
        self.dy = (-(v - vh) / f).ravel()
        n = self.W * self.H
        self.h = cam.camera_height_m
        self.t = np.full(n, np.inf)
        self.label = np.zeros(n, np.uint8)
        self.mat = np.zeros(n, np.int16)
        self.obj = np.full(n, -1, np.int32)
        self.nrm = np.zeros((n, 3), np.float32)
        self.objects: list[_Obj] = []

    # --- helpers ---------------------------------------------------------------------------
    def add_object(self, kind: str, **params: Any) -> int:
        self.objects.append(_Obj(kind, params))
        return len(self.objects) - 1

    def all_pixels(self) -> np.ndarray:
        return np.arange(self.W * self.H)

    def bbox_pixels(self, corners: list[tuple[float, float, float]]) -> np.ndarray:
        """Flat indices of the screen bounding box of 3-D points (whole image if any is behind)."""
        f, vh, cx = self.cam.focal_px, self.cam.horizon_px, self.cam.cx
        us, vs = [], []
        for x, y, z in corners:
            if z <= 0.05:
                return self.all_pixels()
            us.append(cx + f * x / z)
            vs.append(vh + f * (self.h - y) / z)
        if self.cam.roll_deg:
            return self.all_pixels()
        c0 = max(0, int(math.floor(min(us))) - 2)
        c1 = min(self.W, int(math.ceil(max(us))) + 2)
        r0 = max(0, int(math.floor(min(vs))) - 2)
        r1 = min(self.H, int(math.ceil(max(vs))) + 2)
        if c1 <= c0 or r1 <= r0:
            return np.zeros(0, dtype=np.int64)
        rows = np.arange(r0, r1)
        cols = np.arange(c0, c1)
        return (rows[:, None] * self.W + cols[None, :]).ravel()

    def commit(self, idx: np.ndarray, t: np.ndarray, label: str, mat: int, nrm: np.ndarray, obj: int = -1) -> None:
        if idx.size == self.t.size:  # full frame: boolean masks are much faster than fancy indexing
            closer = t < self.t
            if not closer.any():
                return
            self.t[closer] = t[closer]
            self.label[closer] = _LID[label]
            self.mat[closer] = mat
            self.obj[closer] = obj
            self.nrm[closer] = nrm[closer] if nrm.ndim == 2 else nrm
            return
        closer = t < self.t[idx]
        if not closer.any():
            return
        sel = idx[closer]
        self.t[sel] = t[closer]
        self.label[sel] = _LID[label]
        self.mat[sel] = mat
        self.obj[sel] = obj
        self.nrm[sel] = nrm[closer] if nrm.ndim == 2 else nrm

    # --- primitives ------------------------------------------------------------------------
    def plane_y(self, y: float) -> np.ndarray:
        """t of the horizontal plane Y = y for all pixels (inf where not hit)."""
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (y - self.h) / self.dy
        return np.where(np.isfinite(t) & (t > 1e-3), t, np.inf)

    def plane_x(self, x: float) -> np.ndarray:
        with np.errstate(divide="ignore", invalid="ignore"):
            t = x / self.dx
        return np.where(np.isfinite(t) & (t > 1e-3), t, np.inf)

    def box(self, idx: np.ndarray, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> tuple[np.ndarray, np.ndarray]:
        dx = self.dx[idx]
        dy = self.dy[idx]
        dxs = np.where(dx == 0, 1e-12, dx)
        dys = np.where(dy == 0, 1e-12, dy)
        tx0, tx1 = x0 / dxs, x1 / dxs
        ty0, ty1 = (y0 - self.h) / dys, (y1 - self.h) / dys
        tminx, tmaxx = np.minimum(tx0, tx1), np.maximum(tx0, tx1)
        tminy, tmaxy = np.minimum(ty0, ty1), np.maximum(ty0, ty1)
        tminz, tmaxz = np.full_like(dx, z0), np.full_like(dx, z1)
        tenter = np.maximum(np.maximum(tminx, tminy), tminz)
        texit = np.minimum(np.minimum(tmaxx, tmaxy), tmaxz)
        hit = (tenter <= texit) & (tenter > 1e-3)
        t = np.where(hit, tenter, np.inf)
        axis = np.argmax(np.stack([tminx, tminy, tminz]), axis=0)
        nrm = np.zeros((idx.size, 3), np.float32)
        nrm[axis == 0, 0] = -np.sign(dx[axis == 0])
        nrm[axis == 1, 1] = -np.sign(dy[axis == 1])
        nrm[axis == 2, 2] = -1.0
        return t, nrm

    def cylinder(self, idx: np.ndarray, cxw: float, czw: float, r: float, y0: float, y1: float,
                 cap: bool = True) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Vertical cylinder; returns (t, normal, is_cap)."""
        dx = self.dx[idx]
        dy = self.dy[idx]
        px, pz = -cxw, -czw
        a = dx * dx + 1.0
        b = 2.0 * (px * dx + pz)
        c = px * px + pz * pz - r * r
        disc = b * b - 4 * a * c
        sq = np.sqrt(np.maximum(disc, 0.0))
        t1 = (-b - sq) / (2 * a)
        t2 = (-b + sq) / (2 * a)
        ts = np.where(t1 > 1e-3, t1, t2)
        ys = self.h + ts * dy
        side = (disc >= 0) & (ts > 1e-3) & (ys >= y0) & (ys <= y1)
        t_side = np.where(side, ts, np.inf)
        if cap:
            with np.errstate(divide="ignore", invalid="ignore"):
                tc = (y1 - self.h) / np.where(dy == 0, 1e-12, dy)
            xc, zc = tc * dx, tc
            in_cap = (tc > 1e-3) & ((xc - cxw) ** 2 + (zc - czw) ** 2 <= r * r)
            t_cap = np.where(in_cap, tc, np.inf)
        else:
            t_cap = np.full_like(t_side, np.inf)
        t = np.minimum(t_side, t_cap)
        is_cap = t_cap < t_side
        xs, zs = t * dx, t
        nrm = np.zeros((idx.size, 3), np.float32)
        with np.errstate(invalid="ignore"):
            nrm[:, 0] = np.where(is_cap, 0.0, (xs - cxw) / r)
            nrm[:, 2] = np.where(is_cap, 0.0, (zs - czw) / r)
        nrm[:, 1] = np.where(is_cap, 1.0, 0.0)
        return t, nrm, is_cap

    def sphere(self, idx: np.ndarray, cxw: float, cyw: float, czw: float, r: float) -> tuple[np.ndarray, np.ndarray]:
        dx = self.dx[idx]
        dy = self.dy[idx]
        ox, oy, oz = -cxw, self.h - cyw, -czw
        a = dx * dx + dy * dy + 1.0
        b = 2.0 * (dx * ox + dy * oy + oz)
        c = ox * ox + oy * oy + oz * oz - r * r
        disc = b * b - 4 * a * c
        t = (-b - np.sqrt(np.maximum(disc, 0.0))) / (2 * a)
        hit = (disc >= 0) & (t > 1e-3)
        t = np.where(hit, t, np.inf)
        nrm = np.zeros((idx.size, 3), np.float32)
        with np.errstate(invalid="ignore"):
            nrm[:, 0] = (t * dx - cxw) / r
            nrm[:, 1] = (self.h + t * dy - cyw) / r
            nrm[:, 2] = (t - czw) / r
        return t, nrm

    # --- results -----------------------------------------------------------------------------
    def points(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        t = np.where(np.isfinite(self.t), self.t, 0.0)
        return t * self.dx, self.h + t * self.dy, t

    def masks(self) -> dict[str, np.ndarray]:
        lab = self.label.reshape(self.H, self.W)
        out = {}
        for name, lid in _LID.items():
            m = lab == lid
            if m.any():
                out[name] = np.where(m, np.uint8(255), np.uint8(0))
        return out


# =============================================================================================
# procedural texture helpers
# =============================================================================================
def _hash(*xs: np.ndarray) -> np.ndarray:
    """Deterministic pseudo-random 0..1 per integer cell (vectorized)."""
    acc = np.zeros_like(np.asarray(xs[0], dtype=np.float64))
    for i, x in enumerate(xs):
        acc = acc + np.asarray(x, dtype=np.float64) * (12.9898 + 61.7 * i)
    return np.mod(np.sin(acc) * 43758.5453, 1.0)


def _smooth(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _fade(footprint: np.ndarray, period: float) -> np.ndarray:
    """Pattern amplitude that vanishes when a pixel covers more than ~1/3 of the pattern period."""
    return np.clip(1.6 - footprint / (period * 0.3), 0.0, 1.0)


def _line(coord: np.ndarray, period: float, width: float, footprint: np.ndarray) -> np.ndarray:
    """Anti-aliased periodic thin lines (1 on the line)."""
    d = np.abs(np.mod(coord + period / 2, period) - period / 2)
    w = np.maximum(width, footprint * 0.75)
    return np.clip(1.0 - d / w, 0.0, 1.0) * np.clip(width / w * 1.5, 0.0, 1.0)


def _mix(a: np.ndarray, b: Any, t: np.ndarray) -> np.ndarray:
    t = np.asarray(t, dtype=np.float64)
    if t.ndim == a.ndim - 1:
        t = t[..., None]
    return a * (1 - t) + np.asarray(b, dtype=np.float64) * t


# material ids
_M_CEIL, _M_WALL, _M_MARBLE, _M_CARPET, _M_RUNNER, _M_STAGE_TOP, _M_SKIRT, _M_BACKDROP = range(1, 9)
_M_SOFA_FRAME, _M_SOFA_CUSHION, _M_PILLAR, _M_WINDOW, _M_DOOR, _M_LINEN, _M_FLOWERS, _M_GOLD = range(9, 17)
_M_CUSHION, _M_GRASS, _M_HEDGE, _M_DECK, _M_ARCH, _M_SKY = range(17, 23)

_CARPET_COLORS = [(0.42, 0.06, 0.09), (0.09, 0.13, 0.38), (0.05, 0.25, 0.18), (0.50, 0.36, 0.18), (0.30, 0.10, 0.28)]
_FLOWER_COLORS = [(0.80, 0.08, 0.14), (0.97, 0.93, 0.92), (0.96, 0.62, 0.70), (0.98, 0.78, 0.62), (0.70, 0.30, 0.55)]
_WALL_TINTS = [(0.87, 0.81, 0.71), (0.90, 0.88, 0.84), (0.84, 0.78, 0.74), (0.80, 0.82, 0.80)]


# =============================================================================================
# layouts
# =============================================================================================
def _camera(rng: np.random.Generator, width: int, height: int, roll_deg: float) -> CameraModel:
    return CameraModel(
        width=width,
        height=height,
        f35_mm=float(rng.uniform(24.0, 28.0)),
        horizon_v=float(rng.uniform(0.43, 0.50)),
        camera_height_m=float(rng.uniform(1.45, 1.65)),
        roll_deg=float(roll_deg),
        calibrated=True,
        source="user",
    )


def _place_tables(rng: np.random.Generator, cam: CameraModel, aisle: dict[str, float], x_lo: float, x_hi: float,
                  z_lo: float, z_hi: float, obstacles: list[dict[str, float]]) -> list[dict[str, Any]]:
    """4–6 round tables on both sides of the aisle, fully inside the view and the allowed area."""
    f, cx = cam.focal_px, cam.cx
    radius = 0.9
    ax = (aisle["x0"] + aisle["x1"]) / 2
    half = (aisle["x1"] - aisle["x0"]) / 2
    xs = [ax - half - 1.9 - k * 3.1 for k in range(4)] + [ax + half + 1.9 + k * 3.1 for k in range(4)]
    zs = [z_lo + k * 3.3 for k in range(8) if z_lo + k * 3.3 < z_hi]
    candidates = []
    blocked_sight = []
    for z in zs:
        for x in xs:
            inside = x_lo + 1.1 < x < x_hi - 1.1
            in_view = abs(x) + radius + 0.6 < z * cx / f
            clear = all(math.hypot(x - o["x"], z - o["z"]) > radius + o["r"] + 0.8 for o in obstacles)
            if not (inside and in_view and clear):
                continue
            # keep the camera's line of sight to the base of the last obstacle (a pillar) free
            o = obstacles[-1] if obstacles else None
            if o is None or z >= o["z"] or abs(x / z - o["x"] / o["z"]) > (radius + 0.6 + o["r"]) / z:
                candidates.append((x, z))
            else:
                blocked_sight.append((x, z))
    if len(candidates) < 4:  # not enough room: give up the free sight line rather than the tables
        candidates = sorted(candidates + blocked_sight, key=lambda c: (c[1], c[0]))
    n_tables = min(int(rng.integers(4, 7)), len(candidates))
    left = [c for c in candidates if c[0] < ax]
    right = [c for c in candidates if c[0] > ax]
    chosen: list[tuple[float, float]] = []
    per_side = (n_tables + 1) // 2
    for pool in (left, right):
        if pool:
            k = min(len(pool), per_side)
            picks = sorted(int(i) for i in rng.choice(len(pool), size=k, replace=False))
            chosen.extend(pool[i] for i in picks)
    rest = [c for c in candidates if c not in chosen]
    while len(chosen) < n_tables and rest:  # top up when one side had too few spots
        chosen.append(rest.pop(int(rng.integers(len(rest)))))
    chosen = chosen[:n_tables]
    return [
        {"x": x, "z": z, "r": radius, "h": 0.76, "n_chairs": int(rng.integers(8, 11)),
         "flower": _FLOWER_COLORS[int(rng.integers(len(_FLOWER_COLORS)))]}
        for x, z in chosen
    ]


def _ballroom_layout(rng: np.random.Generator, cam: CameraModel) -> dict[str, Any]:
    f, h, cx = cam.focal_px, cam.camera_height_m, cam.cx
    z_bottom = f * h / max(1.0, cam.height - cam.horizon_px)  # nearest visible floor depth
    room_w = float(rng.uniform(16.0, 21.0))
    off = float(rng.uniform(-0.8, 0.8))
    xl, xr = -room_w / 2 - off, room_w / 2 - off
    zb = float(rng.uniform(20.0, 26.0))
    hc = float(rng.uniform(5.2, 6.8))
    stage_cx = float(rng.uniform(-0.35, 0.35))
    sw = float(rng.uniform(6.5, min(10.0, room_w - 7.0)))
    sd = float(rng.uniform(3.0, 4.5))
    se = float(rng.uniform(0.45, 0.85))
    sx0, sx1, sz0 = stage_cx - sw / 2, stage_cx + sw / 2, zb - sd
    bw = sw * float(rng.uniform(0.72, 0.88))
    bh = float(min(rng.uniform(2.5, 3.4), hc - se - 0.7))
    backdrop = {"x0": stage_cx - bw / 2, "x1": stage_cx + bw / 2, "y0": se, "y1": se + bh, "z": zb - 0.35}
    sofa_w = float(rng.uniform(2.2, 2.7))
    sofa = {"x0": stage_cx - sofa_w / 2, "x1": stage_cx + sofa_w / 2, "y0": se, "z0": zb - 1.75, "z1": zb - 0.85}
    aw = float(rng.uniform(1.2, 1.7))
    ax = stage_cx * 0.25
    aisle = {"x0": ax - aw / 2, "x1": ax + aw / 2, "z0": z_bottom + 0.35, "z1": sz0}
    border = float(rng.uniform(1.2, 2.0))
    strip = float(rng.uniform(1.0, 1.6))
    carpet = {"x0": xl + border, "x1": xr - border, "z0": 0.0, "z1": sz0 - strip}
    pr = float(rng.uniform(0.32, 0.42))
    pillars = [{"x": sx0 - 0.9, "z": sz0 - 0.7, "r": pr}, {"x": sx1 + 0.9, "z": sz0 - 0.7, "r": pr}]
    windows: list[dict[str, Any]] = []
    for side, xw in (("left", xl), ("right", xr)):
        z_vis = abs(xw) * f / cx + 0.4  # the side wall enters the view at this depth
        room = (zb - 0.6) - z_vis
        if room >= 1.4:
            ww = float(min(rng.uniform(1.8, 2.6), room - 0.2))
            z0 = z_vis + float(rng.uniform(0.0, max(0.0, room - ww - 0.2)))
            wh = float(min(rng.uniform(2.4, 3.2), hc - 1.6))
            windows.append({"wall": side, "x": xw, "z0": z0, "z1": z0 + ww, "y0": 1.1, "y1": 1.1 + wh})
    for side, (a, b) in (("back_left", (xl + 0.6, sx0 - 1.6)), ("back_right", (sx1 + 1.6, xr - 0.6))):
        if len(windows) >= 2:
            break
        if b - a >= 1.0:
            ww = min(1.6, b - a)
            x0 = a + (b - a - ww) / 2
            windows.append({"wall": side, "z": zb, "x0": x0, "x1": x0 + ww, "y0": 1.3, "y1": min(hc - 0.8, 3.8)})
    door: dict[str, Any] | None = None
    taken = {w["wall"] for w in windows}
    left_room = (sx0 - 1.5) - (xl + 0.4)
    right_room = (xr - 0.4) - (sx1 + 1.5)
    if right_room >= 2.0 and "back_right" not in taken:
        door = {"wall": "back", "x0": xr - 0.4 - 1.8 - float(rng.uniform(0.0, right_room - 2.0))}
    elif left_room >= 2.0 and "back_left" not in taken:
        door = {"wall": "back", "x0": xl + 0.4 + float(rng.uniform(0.0, left_room - 2.0))}
    if door is not None:
        door.update({"x1": door["x0"] + 1.8, "y1": 2.6, "z": zb})
    tables = _place_tables(rng, cam, aisle, carpet["x0"], carpet["x1"], max(z_bottom + 2.4, 5.0),
                           carpet["z1"] - 1.4, pillars)
    chandeliers = [(ax, zb * 0.33), (ax, zb * 0.62)] + [(t["x"], t["z"]) for t in tables[:2]]
    return {
        "variant": "ballroom",
        "room": {"width_m": room_w, "x_left": xl, "x_right": xr, "z_back": zb, "ceiling_height_m": hc},
        "stage": {"x0": sx0, "x1": sx1, "z0": sz0, "z1": zb, "elevation": se, "cx": stage_cx},
        "backdrop": backdrop,
        "sofa": sofa,
        "aisle": aisle,
        "carpet": carpet,
        "pillars": pillars,
        "windows": windows,
        "door": door,
        "tables": tables,
        "chandeliers": chandeliers,
        "carpet_color": _CARPET_COLORS[int(rng.integers(len(_CARPET_COLORS)))],
        "stage_color": [(0.62, 0.08, 0.12), (0.93, 0.90, 0.84), (0.75, 0.62, 0.38)][int(rng.integers(3))],
        "wall_tint": _WALL_TINTS[int(rng.integers(len(_WALL_TINTS)))],
        "uplight": [(1.0, 0.62, 0.30), (0.75, 0.40, 1.0), (1.0, 0.45, 0.55), (0.55, 0.70, 1.0)][int(rng.integers(4))],
        "evening": bool(rng.random() < 0.5),
        "accent_flower": _FLOWER_COLORS[int(rng.integers(len(_FLOWER_COLORS)))],
    }


def _garden_layout(rng: np.random.Generator, cam: CameraModel) -> dict[str, Any]:
    f, h = cam.focal_px, cam.camera_height_m
    z_bottom = f * h / max(1.0, cam.height - cam.horizon_px)
    zb = float(rng.uniform(18.0, 24.0))
    hedge_h = float(rng.uniform(2.2, 3.2))
    stage_cx = float(rng.uniform(-0.3, 0.3))
    sw = float(rng.uniform(5.0, 7.0))
    sd = float(rng.uniform(2.5, 3.5))
    se = float(rng.uniform(0.25, 0.45))
    sz1 = zb - float(rng.uniform(0.8, 1.6))
    sz0 = sz1 - sd
    aw = float(rng.uniform(1.2, 1.6))
    ax = stage_cx * 0.25
    aisle = {"x0": ax - aw / 2, "x1": ax + aw / 2, "z0": z_bottom + 0.35, "z1": sz0}
    arch_w = float(rng.uniform(2.6, 3.4))
    arch = {"cx": stage_cx, "w": arch_w, "h": float(rng.uniform(2.6, 3.0)), "z": sz1 - 0.6, "y0": se, "thick": 0.32}
    tables = _place_tables(rng, cam, aisle, -12.0, 12.0, max(z_bottom + 2.4, 5.0), sz0 - 1.2, [])
    return {
        "variant": "garden",
        "room": {"z_back": zb, "hedge_height_m": hedge_h},
        "stage": {"x0": stage_cx - sw / 2, "x1": stage_cx + sw / 2, "z0": sz0, "z1": sz1, "elevation": se, "cx": stage_cx},
        "arch": arch,
        "aisle": aisle,
        "tables": tables,
        "accent_flower": _FLOWER_COLORS[int(rng.integers(len(_FLOWER_COLORS)))],
        "evening": False,
        "chandeliers": [],
    }


# =============================================================================================
# scene construction
# =============================================================================================
def _add_box(sc: _Scene, label: str, mat: int, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
             obj: int = -1, cut: Any = None) -> None:
    """Axis-aligned box; ``cut(X, Y, Z) -> bool array`` marks see-through points (gaps between spindles)."""
    idx = sc.bbox_pixels([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])
    if idx.size:
        tt, nn = sc.box(idx, x0, x1, y0, y1, z0, z1)
        if cut is not None:
            finite = np.isfinite(tt)
            tz = np.where(finite, tt, 0.0)
            tt = np.where(finite & cut(tz * sc.dx[idx], sc.h + tz * sc.dy[idx], tz), np.inf, tt)
        sc.commit(idx, tt, label, mat, nn, obj)


def _chiavari_back(lo: float, along_x: bool) -> Any:
    """See-through pattern of a Chiavari chair back: two posts, top + middle rail, slim spindles."""

    def cut(hx: np.ndarray, hy: np.ndarray, hz: np.ndarray) -> np.ndarray:
        w = (hx if along_x else hz) - lo
        solid = (w < 0.03) | (w > 0.39) | (hy > 0.93) | (np.abs(hy - 0.70) < 0.015)
        solid |= np.mod(w - 0.03, 0.072) < 0.018
        return ~solid

    return cut


def _add_tables(sc: _Scene, tables: list[dict[str, Any]]) -> None:
    for tb in tables:
        x, z, r, ht = tb["x"], tb["z"], tb["r"], tb["h"]
        oid = sc.add_object("table", **tb)
        idx = sc.bbox_pixels([(x + dx, y, z + dz) for dx in (-r, r) for dz in (-r, r) for y in (0, ht)])
        tt, nn, _ = sc.cylinder(idx, x, z, r, 0.0, ht)
        sc.commit(idx, tt, "table", _M_LINEN, nn, oid)
        idx = sc.bbox_pixels([(x + dx, y, z + dz) for dx in (-0.05, 0.05) for dz in (-0.05, 0.05) for y in (ht, ht + 0.45)])
        tt, nn, _ = sc.cylinder(idx, x, z, 0.035, ht, ht + 0.45)
        sc.commit(idx, tt, "table", _M_GOLD, nn, oid)
        fr = 0.24
        cy = ht + 0.45 + fr * 0.55
        idx = sc.bbox_pixels([(x + dx, cy + dy, z + dz) for dx in (-fr, fr) for dy in (-fr, fr) for dz in (-fr, fr)])
        tt, nn = sc.sphere(idx, x, cy, z, fr)
        sc.commit(idx, tt, "table", _M_FLOWERS, nn, oid)
        n = tb["n_chairs"]
        for k in range(n):
            ang = 2 * math.pi * (k + 0.5) / n
            ux, uz = math.cos(ang), math.sin(ang)
            px, pz = x + ux * (r + 0.32), z + uz * (r + 0.32)
            s = 0.21
            _add_box(sc, "chair", _M_CUSHION, px - s, px + s, 0.40, 0.47, pz - s, pz + s)
            for lx in (px - s + 0.02, px + s - 0.04):
                for lz in (pz - s + 0.02, pz + s - 0.04):
                    _add_box(sc, "chair", _M_GOLD, lx, lx + 0.025, 0.0, 0.40, lz, lz + 0.025)
            bx, bz = px + ux * (s - 0.03), pz + uz * (s - 0.03)
            if abs(ux) > abs(uz):
                _add_box(sc, "chair", _M_GOLD, bx - 0.02, bx + 0.02, 0.47, 0.98, pz - s, pz + s,
                         cut=_chiavari_back(pz - s, along_x=False))
            else:
                _add_box(sc, "chair", _M_GOLD, px - s, px + s, 0.47, 0.98, bz - 0.02, bz + 0.02,
                         cut=_chiavari_back(px - s, along_x=True))


def _build_ballroom(sc: _Scene, L: dict[str, Any]) -> None:
    room, st, bd, sofa = L["room"], L["stage"], L["backdrop"], L["sofa"]
    xl, xr, zb, hc = room["x_left"], room["x_right"], room["z_back"], room["ceiling_height_m"]
    allp = sc.all_pixels()
    sc.commit(allp, sc.plane_y(0.0), "floor", _M_MARBLE, np.array([0, 1, 0], np.float32))
    sc.commit(allp, sc.plane_y(hc), "ceiling", _M_CEIL, np.array([0, -1, 0], np.float32))
    sc.commit(allp, sc.plane_x(xl), "wall", _M_WALL, np.array([1, 0, 0], np.float32))
    sc.commit(allp, sc.plane_x(xr), "wall", _M_WALL, np.array([-1, 0, 0], np.float32))
    sc.commit(allp, np.full(allp.size, zb, np.float64), "wall", _M_WALL, np.array([0, 0, -1], np.float32))
    idx = sc.bbox_pixels([(x, y, z) for x in (st["x0"], st["x1"]) for y in (0, st["elevation"]) for z in (st["z0"], zb)])
    tt, nn = sc.box(idx, st["x0"], st["x1"], 0.0, st["elevation"], st["z0"], zb)
    top = nn[:, 1] > 0.5
    sc.commit(idx[top], tt[top], "stage", _M_STAGE_TOP, nn[top])
    sc.commit(idx[~top], tt[~top], "stage", _M_SKIRT, nn[~top])
    _add_box(sc, "backdrop", _M_BACKDROP, bd["x0"], bd["x1"], bd["y0"], bd["y1"], bd["z"] - 0.06, bd["z"])
    _add_box(sc, "pelaminan", _M_SOFA_CUSHION, sofa["x0"], sofa["x1"], sofa["y0"], sofa["y0"] + 0.48, sofa["z0"], sofa["z1"])
    _add_box(sc, "pelaminan", _M_SOFA_FRAME, sofa["x0"], sofa["x1"], sofa["y0"], sofa["y0"] + 1.25, sofa["z1"] - 0.14, sofa["z1"])
    _add_box(sc, "pelaminan", _M_SOFA_FRAME, sofa["x0"], sofa["x0"] + 0.14, sofa["y0"], sofa["y0"] + 0.75, sofa["z0"], sofa["z1"])
    _add_box(sc, "pelaminan", _M_SOFA_FRAME, sofa["x1"] - 0.14, sofa["x1"], sofa["y0"], sofa["y0"] + 0.75, sofa["z0"], sofa["z1"])
    for p in L["pillars"]:
        corners = [(p["x"] + dx, y, p["z"] + dz) for dx in (-p["r"], p["r"]) for dz in (-p["r"], p["r"]) for y in (0, hc)]
        idx = sc.bbox_pixels(corners)
        tt, nn, _ = sc.cylinder(idx, p["x"], p["z"], p["r"], 0.0, hc, cap=False)
        sc.commit(idx, tt, "pillar", _M_PILLAR, nn, sc.add_object("pillar", **p))
    _add_tables(sc, L["tables"])
    # floor plan: carpet and aisle are regions of the floor plane
    X, Y, Z = sc.points()
    floor = sc.mat == _M_MARBLE
    cp, ai = L["carpet"], L["aisle"]
    on_carpet = floor & (X >= cp["x0"]) & (X <= cp["x1"]) & (Z <= cp["z1"])
    sc.label[on_carpet] = _LID["carpet"]
    sc.mat[on_carpet] = _M_CARPET
    on_aisle = (floor | on_carpet) & (X >= ai["x0"]) & (X <= ai["x1"]) & (Z >= ai["z0"]) & (Z <= ai["z1"])
    sc.label[on_aisle] = _LID["aisle"]
    sc.mat[on_aisle] = _M_RUNNER
    # windows and the door are regions of the wall planes
    wall = sc.mat == _M_WALL
    side = np.abs(sc.nrm[:, 0]) > 0.5
    for w in L["windows"]:
        if w["wall"] in ("left", "right"):
            on_this = side & (np.abs(X - w["x"]) < 0.01)
            sel = wall & on_this & (Z >= w["z0"]) & (Z <= w["z1"]) & (Y >= w["y0"]) & (Y <= w["y1"])
        else:
            sel = wall & ~side & (X >= w["x0"]) & (X <= w["x1"]) & (Y >= w["y0"]) & (Y <= w["y1"])
        sc.label[sel] = _LID["window"]
        sc.mat[sel] = _M_WINDOW
    d = L["door"]
    if d is not None:
        sel = wall & ~side & (X >= d["x0"]) & (X <= d["x1"]) & (Y <= d["y1"])
        sc.label[sel] = _LID["door"]
        sc.mat[sel] = _M_DOOR


def _build_garden(sc: _Scene, L: dict[str, Any]) -> None:
    zb, hedge_h = L["room"]["z_back"], L["room"]["hedge_height_m"]
    st, arch = L["stage"], L["arch"]
    allp = sc.all_pixels()
    sc.commit(allp, sc.plane_y(0.0), "floor", _M_GRASS, np.array([0, 1, 0], np.float32))
    # hedge: plane Z = zb with a wavy top edge (label "other")
    t = np.full(allp.size, zb, np.float64)
    X = t * sc.dx
    Y = sc.h + t * sc.dy
    top = hedge_h + 0.35 * np.sin(X * 0.9) + 0.25 * np.sin(X * 2.3 + 1.0)
    t = np.where((Y >= 0) & (Y <= top), t, np.inf)
    sc.commit(allp, t, "other", _M_HEDGE, np.array([0, 0, -1], np.float32))
    idx = sc.bbox_pixels([(x, y, z) for x in (st["x0"], st["x1"]) for y in (0, st["elevation"]) for z in (st["z0"], st["z1"])])
    tt, nn = sc.box(idx, st["x0"], st["x1"], 0.0, st["elevation"], st["z0"], st["z1"])
    sc.commit(idx, tt, "stage", _M_DECK, nn)
    # floral arch on the stage: plane with an arch-shaped silhouette (label "backdrop")
    w, hgt, thick = arch["w"], arch["h"], arch["thick"]
    x0, x1, y0 = arch["cx"] - w / 2, arch["cx"] + w / 2, arch["y0"]
    idx = sc.bbox_pixels([(x, y, arch["z"]) for x in (x0 - thick, x1 + thick) for y in (y0, y0 + hgt + thick)])
    t = np.full(idx.size, arch["z"], np.float64)
    ax_, ay_ = t * sc.dx[idx] - arch["cx"], sc.h + t * sc.dy[idx] - y0
    r_out = w / 2 + thick / 2
    r_in = w / 2 - thick / 2
    yc = hgt - w / 2
    ring = (ay_ > yc) & (np.hypot(ax_, ay_ - yc) <= r_out) & (np.hypot(ax_, ay_ - yc) >= r_in)
    posts = (ay_ >= 0) & (ay_ <= yc) & (np.abs(np.abs(ax_) - w / 2) <= thick / 2)
    t = np.where(ring | posts, t, np.inf)
    sc.commit(idx, t, "backdrop", _M_ARCH, np.array([0, 0, -1], np.float32))
    _add_tables(sc, L["tables"])
    X, Y, Z = sc.points()
    ai = L["aisle"]
    on_aisle = (sc.mat == _M_GRASS) & (X >= ai["x0"]) & (X <= ai["x1"]) & (Z >= ai["z0"]) & (Z <= ai["z1"])
    sc.label[on_aisle] = _LID["aisle"]
    sc.mat[on_aisle] = _M_RUNNER
    sky = ~np.isfinite(sc.t)
    sc.mat[sky] = _M_SKY


# =============================================================================================
# shading
# =============================================================================================
_LIGHT = np.array([0.22, 0.82, -0.52]) / np.linalg.norm([0.22, 0.82, -0.52])
_GOLD = (0.80, 0.64, 0.32)


def _footprint(sc: _Scene, sel: np.ndarray) -> np.ndarray:
    """Approximate size (m) of the surface patch seen by one pixel (for anti-aliasing patterns)."""
    t = sc.t[sel]
    n = sc.nrm[sel].astype(np.float64)
    view = np.stack([sc.dx[sel], sc.dy[sel], np.ones(sel.size)], axis=1)
    view /= np.linalg.norm(view, axis=1, keepdims=True)
    cos = np.abs(np.sum(n * view, axis=1))
    return t / sc.cam.focal_px / np.maximum(cos, 0.08)


def _lambert(sc: _Scene, sel: np.ndarray, ambient: float = 0.5, k: float = 0.55) -> np.ndarray:
    return ambient + k * np.clip(sc.nrm[sel].astype(np.float64) @ _LIGHT, 0.0, 1.0)


def _flowers_tex(a: np.ndarray, b: np.ndarray, color: Any, fp: np.ndarray, scale: float = 0.07) -> np.ndarray:
    """Clustered blossoms (radial petals, dark gaps, a few leaves) in local surface coordinates."""
    ca, cb = np.floor(a / scale), np.floor(b / scale)
    ja, jb = _hash(ca, cb), _hash(cb, ca + 7.0)
    fa, fb = (a / scale - ca) - (0.3 + 0.4 * ja), (b / scale - cb) - (0.3 + 0.4 * jb)
    r = np.sqrt(fa * fa + fb * fb)
    petals = 0.5 + 0.5 * np.cos(np.arctan2(fb, fa) * 5 + ja * 6.28)
    amp = _fade(fp, scale)
    shade = 1.0 - amp * (0.42 * np.clip(r * 1.6, 0, 1) - 0.16 * petals * (r < 0.45))
    tint = 0.9 + 0.2 * _hash(ca + 3.0, cb + 5.0)
    rgb = np.asarray(color, dtype=np.float64)[None, :] * (shade * tint)[:, None]
    leaf = (_hash(ca + 11.0, cb + 13.0) > 0.86) & (amp > 0.2)
    rgb[leaf] = np.array([0.18, 0.36, 0.16]) * (0.8 + 0.3 * petals[leaf])[:, None]
    return rgb


def _shade(sc: _Scene, L: dict[str, Any]) -> np.ndarray:
    n = sc.W * sc.H
    rgb = np.zeros((n, 3), np.float64)
    X, Y, Z = sc.points()
    evening = bool(L.get("evening"))
    chand = L.get("chandeliers", [])
    hc = L.get("room", {}).get("ceiling_height_m", 6.0)

    def glow(xx: np.ndarray, zz: np.ndarray, sigma: float) -> np.ndarray:
        g = np.zeros_like(xx)
        for cxw, czw in chand:
            g += np.exp(-((xx - cxw) ** 2 + (zz - czw) ** 2) / (2 * sigma * sigma))
        return g

    def mat(m: int) -> np.ndarray:
        return np.flatnonzero(sc.mat == m)

    # ceiling: coffers, downlights, chandelier glow + sparkle
    sel = mat(_M_CEIL)
    if sel.size:
        fp = _footprint(sc, sel)
        x, z = X[sel], Z[sel]
        col = np.tile([0.92, 0.90, 0.85], (sel.size, 1))
        beams = np.maximum(_line(x, 3.0, 0.12, fp), _line(z, 3.0, 0.12, fp))
        col *= (1.0 - 0.30 * beams)[:, None]
        dl = np.hypot(np.mod(x, 3.0) - 1.5, np.mod(z, 3.0) - 1.5)
        col = _mix(col, [1.0, 0.98, 0.9], np.clip(1.0 - (dl - 0.08) / np.maximum(fp, 0.02), 0, 1) * 0.9)
        g = glow(x, z, 1.1)
        sparkle = (_hash(np.floor(x / 0.08), np.floor(z / 0.08)) > 0.72) * np.clip(g - 0.25, 0, 1) * _fade(fp, 0.08)
        col += np.array([1.0, 0.86, 0.6])[None, :] * (0.55 * g + 0.6 * sparkle)[:, None]
        col *= (0.78 + 0.22 * np.exp(-z / 30.0))[:, None] * (0.72 if evening else 0.95)
        rgb[sel] = col
    # walls: wainscoting, chair rail, panel mouldings, cornice, uplights, ambient occlusion
    sel = mat(_M_WALL)
    if sel.size:
        fp = _footprint(sc, sel)
        x, y, z = X[sel], Y[sel], Z[sel]
        s = np.where(np.abs(sc.nrm[sel, 2]) > 0.5, x, z)
        col = np.tile(L["wall_tint"], (sel.size, 1)).astype(np.float64)
        wains = y < 1.0
        col[wains] *= 0.86
        col = _mix(col, [0.80, 0.66, 0.36], np.clip((0.045 - np.abs(y - 1.02)) / np.maximum(fp, 0.01), 0, 1) * 0.9)
        panels = np.where(wains, _line(s, 1.6, 0.02, fp), _line(s, 2.4, 0.025, fp) * ((y > 1.35) & (y < hc - 0.7)))
        hl = np.maximum(_line(y - 0.14, 100.0, 0.015, fp) * wains, _line(y - 1.35, 100.0, 0.02, fp))
        col *= (1.0 - 0.22 * np.maximum(panels, hl))[:, None]
        col[y > hc - 0.45] *= 1.06
        col = _mix(col, [0.85, 0.70, 0.38], _line(y - (hc - 0.45), 100.0, 0.03, fp) * 0.8)
        up = np.exp(-(((np.mod(s, 3.0) - 1.5) / 0.55) ** 2))  # one uplight every 3 m (periodic Gaussian)
        up *= np.exp(-y / 2.3) * (0.75 if evening else 0.30)
        col += np.asarray(L["uplight"])[None, :] * up[:, None]
        ao = (1 - 0.25 * np.exp(-y / 0.35)) * (1 - 0.3 * np.exp(-(hc - y) / 0.5))
        col *= (ao * _lambert(sc, sel, 0.62, 0.35) * (0.80 + 0.2 * np.exp(-z / 25.0)))[:, None]
        rgb[sel] = col * (0.80 if evening else 1.0)
    # marble floor border
    sel = mat(_M_MARBLE)
    if sel.size:
        fp = _footprint(sc, sel)
        x, z = X[sel], Z[sel]
        col = np.tile([0.86, 0.84, 0.80], (sel.size, 1))
        vein = np.abs(np.sin(x * 2.3 + 1.7 * np.sin(z * 1.3) + 0.8 * np.sin(x * 0.7 + z)))
        col *= (1.0 - 0.10 * _fade(fp, 0.5) * np.clip(1 - vein / 0.12, 0, 1))[:, None]
        col *= (1.0 - 0.18 * np.maximum(_line(x, 1.0, 0.006, fp), _line(z, 1.0, 0.006, fp)))[:, None]
        col += np.array([1.0, 0.88, 0.7])[None, :] * (0.25 * glow(x, z, 2.2))[:, None]
        rgb[sel] = col * (0.72 + 0.28 * np.exp(-z / 22.0))[:, None]
    # carpet with medallion pattern
    sel = mat(_M_CARPET)
    if sel.size:
        fp = _footprint(sc, sel)
        x, z = X[sel], Z[sel]
        # medallions (rings + rosette centres) on a diagonal lattice, woven fine texture
        lx, lz = np.mod(x, 1.2) - 0.6, np.mod(z, 1.2) - 0.6
        rad = np.hypot(lx, lz)
        petals = np.cos(np.arctan2(lz, lx) * 8)
        ring = np.clip(1.0 - np.abs(rad - (0.36 + 0.03 * petals)) / np.maximum(0.025, fp * 0.7), 0, 1)
        rosette = np.clip(1.0 - (rad - (0.12 + 0.04 * petals)) / np.maximum(0.02, fp * 0.7), 0, 1)
        lattice = np.maximum(_line(x + z, 1.2, 0.02, fp), _line(x - z, 1.2, 0.02, fp)) * (rad > 0.42)
        motif = np.cos(2 * np.pi * x / 1.2) * np.cos(2 * np.pi * z / 1.2)
        fine = np.cos(2 * np.pi * (x + z) / 0.4) * np.cos(2 * np.pi * (x - z) / 0.4)
        amp, amp2 = _fade(fp, 1.2), _fade(fp, 0.4)
        col = np.asarray(L["carpet_color"])[None, :] * (1.0 + 0.10 * amp * motif + 0.08 * amp2 * fine)[:, None]
        accent = np.clip(np.maximum(np.maximum(ring, rosette * 0.9), lattice * 0.6), 0, 1) * amp
        col = _mix(col, [0.72, 0.56, 0.26], accent * 0.7)
        col *= (0.96 + 0.08 * _hash(np.floor(x / 0.01), np.floor(z / 0.01)) * amp2)[:, None]
        col += np.array([0.9, 0.7, 0.5])[None, :] * (0.12 * glow(x, z, 2.5))[:, None]
        rgb[sel] = col * (0.70 + 0.30 * np.exp(-z / 20.0))[:, None]
    # grass (garden)
    sel = mat(_M_GRASS)
    if sel.size:
        fp = _footprint(sc, sel)
        x, z = X[sel], Z[sel]
        blades = _hash(np.floor(x / 0.02), np.floor(z / 0.02)) * _fade(fp, 0.04)
        patches = 0.5 + 0.5 * np.sin(x * 0.7 + np.sin(z * 0.5) * 2.0) * np.sin(z * 0.45)
        col = np.array([0.20, 0.42, 0.14])[None, :] * (0.85 + 0.25 * patches + 0.18 * (blades - 0.5))[:, None]
        rgb[sel] = col * (0.85 + 0.15 * np.exp(-z / 25.0))[:, None]
    # aisle runner with gold trim and petals along the edges
    sel = mat(_M_RUNNER)
    if sel.size:
        fp = _footprint(sc, sel)
        x, z = X[sel], Z[sel]
        ai = L["aisle"]
        col = np.tile([0.95, 0.93, 0.89], (sel.size, 1))
        edge = np.minimum(x - ai["x0"], ai["x1"] - x)
        col = _mix(col, [0.80, 0.66, 0.36], np.clip(1 - np.abs(edge - 0.06) / np.maximum(0.015, fp), 0, 1) * 0.8)
        right = x > (ai["x0"] + ai["x1"]) / 2
        cell = np.floor(z / 0.18)
        jx = _hash(cell, np.where(right, 1.0, 2.0))
        petal_x = np.where(right, ai["x1"] - 0.08 - 0.25 * jx, ai["x0"] + 0.08 + 0.25 * jx)
        petal_z = (cell + 0.2 + 0.6 * _hash(cell + 5.0, jx)) * 0.18
        petal = (np.hypot((x - petal_x) / 1.4, z - petal_z) < 0.045) & (_fade(fp, 0.09) > 0.1)
        col[petal] = np.asarray(L["accent_flower"]) * 0.9
        col *= (0.96 + 0.04 * np.sin(x * 120.0) * _fade(fp, 0.05))[:, None]
        col += np.array([1.0, 0.9, 0.75])[None, :] * (0.10 * glow(x, z, 2.5))[:, None]
        rgb[sel] = col * (0.74 + 0.26 * np.exp(-z / 20.0))[:, None]
    # stage top and pleated skirt
    st = L["stage"]
    sel = mat(_M_STAGE_TOP)
    if sel.size:
        fp = _footprint(sc, sel)
        rgb[sel] = np.tile(L["stage_color"], (sel.size, 1)) * (1.0 + 0.05 * _fade(fp, 0.3) * np.sin(X[sel] * 20))[:, None]
    sel = mat(_M_SKIRT)
    if sel.size:
        fp = _footprint(sc, sel)
        coord = np.where(np.abs(sc.nrm[sel, 2]) > 0.5, X[sel], Z[sel])
        pleat = 0.86 + 0.14 * np.cos(2 * np.pi * coord / 0.14) * _fade(fp, 0.14)
        col = np.tile([0.95, 0.94, 0.92], (sel.size, 1)) * pleat[:, None]
        col[Y[sel] > st["elevation"] - 0.09] = _GOLD
        rgb[sel] = col * _lambert(sc, sel, 0.6, 0.45)[:, None]
    # wooden deck (garden stage)
    sel = mat(_M_DECK)
    if sel.size:
        fp = _footprint(sc, sel)
        planks = np.where(sc.nrm[sel, 1] > 0.5, Z[sel], Y[sel])
        grain = 0.9 + 0.1 * np.sin(X[sel] * 25 + np.sin(planks * 3) * 2) * _fade(fp, 0.06)
        col = np.array([0.55, 0.38, 0.22])[None, :] * grain[:, None]
        col *= (1 - 0.25 * _line(planks, 0.15, 0.006, fp))[:, None]
        rgb[sel] = col * _lambert(sc, sel, 0.55, 0.5)[:, None]
    # backdrop (carved panel with arch motif and flower clusters)
    if "backdrop" in L:
        bd = L["backdrop"]
        sel = mat(_M_BACKDROP)
        if sel.size:
            fp = _footprint(sc, sel)
            s, y = X[sel] - bd["x0"], Y[sel] - bd["y0"]
            bw, bh = bd["x1"] - bd["x0"], bd["y1"] - bd["y0"]
            col = np.tile([0.96, 0.95, 0.92], (sel.size, 1))
            col[np.minimum(np.minimum(s, bw - s), np.minimum(y, bh - y)) < 0.09] = _GOLD
            carve = (np.sin(s * 9.0) * np.sin(y * 9.0 + np.sin(s * 3.0)) > 0.86) * _fade(fp, 0.35)
            col = _mix(col, [0.84, 0.70, 0.40], carve * 0.8)
            acx, acy, ar = bw / 2, bh * 0.52, bw * 0.24
            dist = np.hypot(s - acx, y - acy)
            arch = ((np.abs(dist - ar) < 0.045) & (y > acy)) | ((np.abs(np.abs(s - acx) - ar) < 0.045) & (y <= acy) & (y > 0.1))
            col[arch] = (0.80, 0.63, 0.30)
            fl = (y > bh - 0.55) | ((np.minimum(s, bw - s) < 0.75) & (y < 0.9 + 0.5 * np.sin(s * 2.0)))
            col[fl] = _flowers_tex(s, y, L["accent_flower"], fp, 0.08)[fl]
            rgb[sel] = col * _lambert(sc, sel, 0.75, 0.3)[:, None]
    sel = mat(_M_ARCH)
    if sel.size:
        fp = _footprint(sc, sel)
        rgb[sel] = _flowers_tex(X[sel], Y[sel], L["accent_flower"], fp, 0.07) * 1.05
    # gold metal + sofa (specular highlight)
    for m, color in ((_M_SOFA_FRAME, _GOLD), (_M_SOFA_CUSHION, L.get("accent_flower", (0.8, 0.1, 0.15))), (_M_GOLD, _GOLD)):
        sel = mat(m)
        if sel.size:
            spec = np.clip(sc.nrm[sel].astype(np.float64) @ np.array([0.0, 0.6, -0.8]), 0, 1) ** 8
            rgb[sel] = np.asarray(color)[None, :] * _lambert(sc, sel, 0.55, 0.5)[:, None] + 0.35 * spec[:, None]
    # pillars: marble with gold rings
    sel = mat(_M_PILLAR)
    if sel.size:
        fp = _footprint(sc, sel)
        y = Y[sel]
        ang = np.arctan2(sc.nrm[sel, 2], sc.nrm[sel, 0])
        col = np.tile([0.93, 0.92, 0.89], (sel.size, 1))
        vein = np.abs(np.sin(y * 3.0 + 2.0 * np.sin(ang * 3)))
        col *= (1 - 0.08 * (vein < 0.08) * _fade(fp, 0.4))[:, None]
        col[((y > 0.15) & (y < 0.35)) | ((y > hc - 0.65) & (y < hc - 0.35))] = _GOLD
        col += np.asarray(L["uplight"])[None, :] * (0.4 * np.exp(-y / 1.8) * (1.0 if evening else 0.4))[:, None]
        shade = 0.45 + 0.6 * np.clip(sc.nrm[sel].astype(np.float64) @ np.array([0.45, 0.0, -0.89]), 0, 1)
        rgb[sel] = col * shade[:, None]
    # windows: sky glass with mullions (evening: city lights)
    sel = mat(_M_WINDOW)
    if sel.size:
        fp = _footprint(sc, sel)
        y = Y[sel]
        s = np.where(np.abs(sc.nrm[sel, 0]) > 0.5, Z[sel], X[sel])
        if evening:
            top, bottom = np.array([0.10, 0.12, 0.30]), np.array([0.35, 0.22, 0.45])
        else:
            top, bottom = np.array([0.55, 0.72, 0.92]), np.array([0.92, 0.95, 0.98])
        tt = np.clip((y - 1.0) / 3.0, 0, 1)
        col = bottom[None, :] * (1 - tt)[:, None] + top[None, :] * tt[:, None]
        if evening:
            col[(_hash(np.floor(s / 0.15), np.floor(y / 0.15)) > 0.93) & (y < 2.0)] = (1.0, 0.85, 0.55)
        col = _mix(col, [0.95, 0.94, 0.92], np.maximum(_line(s, 0.8, 0.03, fp), _line(y - 2.2, 100.0, 0.035, fp)))
        rgb[sel] = col
    # door: dark wood double door with insets and handles
    sel = mat(_M_DOOR)
    if sel.size and L.get("door") is not None:
        fp = _footprint(sc, sel)
        s, y = X[sel] - L["door"]["x0"], Y[sel]
        col = np.tile([0.36, 0.22, 0.12], (sel.size, 1)) * (0.92 + 0.08 * np.sin(y * 40 + s * 3) * _fade(fp, 0.1))[:, None]
        leaf = np.mod(s, 0.9)
        col[(leaf > 0.12) & (leaf < 0.78) & (((y > 0.25) & (y < 1.1)) | ((y > 1.3) & (y < 2.4)))] *= 0.82
        col = _mix(col, [0.05, 0.03, 0.02], _line(s - 0.9, 100.0, 0.01, fp))
        col[(np.abs(s - 0.9) < 0.12) & (np.abs(s - 0.9) > 0.04) & (np.abs(y - 1.05) < 0.12)] = (0.85, 0.70, 0.35)
        rgb[sel] = col
    # hedge + sky (garden)
    sel = mat(_M_HEDGE)
    if sel.size:
        fp = _footprint(sc, sel)
        leaves = _hash(np.floor(X[sel] / 0.05), np.floor(Y[sel] / 0.05)) * _fade(fp, 0.1)
        col = np.array([0.12, 0.30, 0.12])[None, :] * (0.75 + 0.5 * leaves)[:, None]
        rgb[sel] = col * (0.7 + 0.3 * np.clip(Y[sel] / 3.0, 0, 1))[:, None]
    sel = mat(_M_SKY)
    if sel.size:
        elev = np.clip(sc.dy[sel] * 2.0, 0, 1)
        col = np.array([0.88, 0.92, 0.97])[None, :] * (1 - elev)[:, None] + np.array([0.45, 0.65, 0.92])[None, :] * elev[:, None]
        clouds = np.clip(np.sin(sc.dx[sel] * 9 + np.sin(sc.dy[sel] * 21) * 2) * np.sin(sc.dy[sel] * 17 + 1.3) - 0.35, 0, 1)
        rgb[sel] = _mix(col, [0.98, 0.98, 0.98], clouds * 0.8)
    # round tables: linen with pleats, flower centrepieces, chair cushions
    sel = mat(_M_LINEN)
    if sel.size:
        fp = _footprint(sc, sel)
        is_top = sc.nrm[sel, 1] > 0.5
        ang = np.arctan2(sc.nrm[sel, 2], sc.nrm[sel, 0])
        pleat = 0.9 + 0.1 * np.cos(ang * 44) * _fade(fp * 6, 0.12) * (Y[sel] < 0.62)
        col = np.tile([0.97, 0.97, 0.96], (sel.size, 1)) * np.where(is_top, 1.0, pleat)[:, None]
        shade = np.where(is_top, 1.0, 0.55 + 0.5 * np.clip(sc.nrm[sel].astype(np.float64) @ np.array([0.35, 0.0, -0.94]), 0, 1))
        rgb[sel] = col * shade[:, None] * (0.82 if evening else 0.95)
    sel = mat(_M_FLOWERS)
    if sel.size:
        fp = _footprint(sc, sel)
        colors = np.array([sc.objects[o].params["flower"] for o in sc.obj[sel]])
        nx, ny = sc.nrm[sel, 0], sc.nrm[sel, 1]
        tex = 0.78 + 0.22 * np.cos(nx * 40) * np.cos(ny * 40) * _fade(fp, 0.03)
        rgb[sel] = colors * (tex * _lambert(sc, sel, 0.5, 0.6))[:, None]
    sel = mat(_M_CUSHION)
    if sel.size:
        rgb[sel] = np.array([0.95, 0.94, 0.92]) * _lambert(sc, sel, 0.6, 0.4)[:, None]
    return rgb


def _finish(rgb: np.ndarray, sc: _Scene, rng: np.random.Generator, warm: float) -> np.ndarray:
    """Vignetting, white balance, highlight roll-off, slight optical blur and sensor noise → uint8."""
    H, W = sc.H, sc.W
    img = rgb.reshape(H, W, 3).astype(np.float32)
    xs = ((np.arange(W, dtype=np.float32) + 0.5 - W / 2) / (W / 2)) ** 2 * 0.6
    ys = ((np.arange(H, dtype=np.float32) + 0.5 - H / 2) / (H / 2)) ** 2 * 0.4
    vignette = 1.0 - 0.30 * (ys[:, None] + xs[None, :])
    img *= vignette[..., None]
    img *= np.array([1.0 + 0.04 * warm, 1.0, 1.0 - 0.05 * warm], np.float32)
    np.clip(img, 0.0, 1.3, out=img)
    img /= 1.0 + 0.2 * np.maximum(img - 0.85, 0.0)
    img = cv2.GaussianBlur(img, (0, 0), 0.6)
    img += rng.normal(0.0, 0.010, img.shape).astype(np.float32)
    return np.clip(np.floor(img * 255.0 + 0.5), 0, 255).astype(np.uint8)


# =============================================================================================
# public API: venues
# =============================================================================================
def _ground_truth(L: dict[str, Any], cam: CameraModel) -> dict[str, Any]:
    st, ai = L["stage"], L["aisle"]
    gt: dict[str, Any] = {
        "aisle": {**ai, "length_m": ai["z1"] - ai["z0"], "width_m": ai["x1"] - ai["x0"]},
        "stage": {**st, "width_m": st["x1"] - st["x0"], "depth_m": st["z1"] - st["z0"], "height_m": st["elevation"]},
        "tables": [{"x": t["x"], "z": t["z"], "radius_m": t["r"], "diameter_m": 2 * t["r"], "height_m": t["h"],
                    "n_chairs": t["n_chairs"]} for t in L["tables"]],
    }
    if L["variant"] == "ballroom":
        room, bd, cp = L["room"], L["backdrop"], L["carpet"]
        gt["room"] = {**room, "length_m": room["z_back"]}
        gt["backdrop"] = {**bd, "width_m": bd["x1"] - bd["x0"], "height_m": bd["y1"] - bd["y0"], "bottom_m": bd["y0"]}
        gt["carpet"] = dict(cp)
        gt["pelaminan"] = {**L["sofa"], "width_m": L["sofa"]["x1"] - L["sofa"]["x0"], "height_m": 1.25}
        gt["pillars"] = [{**p, "diameter_m": 2 * p["r"], "height_m": room["ceiling_height_m"]} for p in L["pillars"]]
        gt["windows"] = [dict(w) for w in L["windows"]]
        gt["door"] = None if L["door"] is None else {**L["door"], "width_m": 1.8, "height_m": L["door"]["y1"]}
    else:
        gt["room"] = dict(L["room"])
        arch = L["arch"]
        gt["backdrop"] = {"width_m": arch["w"] + arch["thick"], "height_m": arch["h"] + arch["thick"] / 2,
                          "bottom_m": arch["y0"], "z": arch["z"], "cx": arch["cx"]}
    return gt


def _project_polys(cam: CameraModel, faces: list[list[tuple[float, float, float]]]) -> np.ndarray:
    """Rasterize projected planar 3-D faces (all in front of the camera) into one 0/255 mask."""
    mask = np.zeros((cam.height, cam.width), np.uint8)
    shift = 4
    for face in faces:
        pts = []
        for x, y, z in face:
            u = cam.cx + cam.focal_px * x / z
            v = cam.horizon_px + cam.focal_px * (cam.camera_height_m - y) / z
            if cam.roll_deg:
                th = math.radians(cam.roll_deg)
                du, dv = u - cam.cx, v - cam.cy
                u = cam.cx + du * math.cos(th) - dv * math.sin(th)
                v = cam.cy + du * math.sin(th) + dv * math.cos(th)
            pts.append([(u - 0.5) * (1 << shift), (v - 0.5) * (1 << shift)])
        cv2.fillPoly(mask, [np.round(np.array(pts)).astype(np.int32)], 255, lineType=cv2.LINE_8, shift=shift)
    return mask


def _amodal_masks(cam: CameraModel, L: dict[str, Any]) -> dict[str, np.ndarray]:
    """Unoccluded masks of the main zones (what the zone would cover if nothing stood in front of it)."""
    st = L["stage"]
    x0, x1, z0, z1, e = st["x0"], st["x1"], st["z0"], st["z1"], st["elevation"]
    out = {
        "stage": _project_polys(cam, [
            [(x0, 0.0, z0), (x1, 0.0, z0), (x1, e, z0), (x0, e, z0)],  # front face
            [(x0, e, z0), (x1, e, z0), (x1, e, z1), (x0, e, z1)],  # top face
        ]),
    }
    if "backdrop" in L:
        bd = L["backdrop"]
        out["backdrop"] = _project_polys(cam, [[(bd["x0"], bd["y0"], bd["z"] - 0.06), (bd["x1"], bd["y0"], bd["z"] - 0.06),
                                                (bd["x1"], bd["y1"], bd["z"] - 0.06), (bd["x0"], bd["y1"], bd["z"] - 0.06)]])
    return out


def synth_venue(
    width: int = 1280,
    height: int = 960,
    seed: int = 0,
    variant: str = "ballroom",
    return_camera: bool = False,
    *,
    roll_deg: float = 0.0,
) -> tuple[np.ndarray, dict[str, np.ndarray]] | tuple[np.ndarray, dict[str, np.ndarray], dict[str, Any]]:
    """Render a synthetic venue photo with pixel-accurate ground-truth masks.

    :returns: ``(rgb, masks)`` — ``rgb`` HxWx3 uint8, ``masks`` ``{ZoneLabel: uint8 0/255}`` (mutually
        exclusive, only labels that are visible). With ``return_camera=True`` a third element:
        ``{"camera": CameraModel, "camera_dict", "focal_px", "depth_m" (HxW float32, inf = sky),
        "layout", "gt": metric ground truth (aisle length/width, stage width/depth/height, backdrop,
        tables, room …), "seed", "variant"}``.
    """
    if not (isinstance(width, int) and isinstance(height, int)) or width < 64 or height < 64:
        raise ValueError("width and height must be integers ≥ 64")
    if variant not in ("ballroom", "garden"):
        raise ValueError("variant must be 'ballroom' or 'garden'")
    rgb, masks, info = _render_venue(width, height, int(seed), variant, float(roll_deg))
    # Fresh copies: callers may modify the arrays without affecting the cache.
    rgb = rgb.copy()
    masks = {k: v.copy() for k, v in masks.items()}
    if not return_camera:
        return rgb, masks
    info = copy.deepcopy(info)
    return rgb, masks, info


@lru_cache(maxsize=6)
def _render_venue(width: int, height: int, seed: int, variant: str, roll_deg: float) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, Any]]:
    rng = np.random.default_rng(seed)
    cam = _camera(rng, width, height, roll_deg)
    if variant == "ballroom":
        layout = _ballroom_layout(rng, cam)
        sc = _Scene(cam)
        _build_ballroom(sc, layout)
    else:
        layout = _garden_layout(rng, cam)
        sc = _Scene(cam)
        _build_garden(sc, layout)
    rgb = _finish(_shade(sc, layout), sc, rng, warm=1.0 if layout.get("evening") else 0.3)
    masks = sc.masks()
    amodal = _amodal_masks(cam, layout)
    visible_fraction = {
        k: float(np.count_nonzero(masks.get(k, np.zeros(1)) & m) / max(1, np.count_nonzero(m)))
        for k, m in amodal.items()
    }
    instances: dict[str, list[dict[str, Any]]] = {}
    lab = sc.label.reshape(height, width)
    obj = sc.obj.reshape(height, width)
    for oid, o in enumerate(sc.objects):
        m = (obj == oid) & (lab == _LID[o.kind])
        if not m.any():
            continue
        params = {k: v for k, v in o.params.items() if isinstance(v, (int, float))}
        entry: dict[str, Any] = {"mask": np.where(m, np.uint8(255), np.uint8(0)), "params": params}
        if "z" in params and "x" in params:
            # is the object's floor contact (front of its base) visible, i.e. measurable from one view?
            base = (params["x"], 0.0, params["z"] - params.get("r", 0.0))
            v_base = cam.horizon_px + cam.focal_px * cam.camera_height_m / base[2]
            entry["base_visible"] = bool(np.nonzero(m)[0].max() + 1.5 >= v_base)
        instances.setdefault(o.kind, []).append(entry)
    info = {
        "instances": instances,
        "amodal": amodal,
        "visible_fraction": visible_fraction,
        "camera": cam,
        "camera_dict": {**cam.to_dict(), "width": width, "height": height},
        "focal_px": cam.focal_px,
        "depth_m": sc.t.reshape(height, width).astype(np.float32),
        "layout": layout,
        "gt": _ground_truth(layout, cam),
        "seed": seed,
        "variant": variant,
    }
    return rgb, masks, info


# =============================================================================================
# decor items
# =============================================================================================
ITEM_BACKGROUNDS: tuple[str, ...] = ("plain", "gradient", "cluttered")
#: ItemCategory of each synthetic kind.
ITEM_CATEGORY: dict[str, str] = {
    "arch": "arch", "flower_stand": "flower_stand", "centerpiece": "centerpiece", "backdrop_panel": "backdrop",
    "chair": "chair",
}
_ITEM_SALT = {"arch": 11, "flower_stand": 23, "centerpiece": 37, "backdrop_panel": 41, "chair": 53}
_BG_SALT = {"plain": 3, "gradient": 5, "cluttered": 7}
_ITEM_SS = 2  # supersampling per axis; ground-truth alpha = coverage ≥ 50 %

#: (name, display RGB 0..1, flower type)
_BLOOMS: tuple[tuple[str, tuple[float, float, float], str], ...] = (
    ("red", (0.74, 0.05, 0.10), "rose"),
    ("white", (0.95, 0.94, 0.92), "rose"),
    ("blush", (0.95, 0.67, 0.71), "peony"),
    ("peach", (0.98, 0.71, 0.54), "rose"),
    ("purple", (0.55, 0.30, 0.64), "hydrangea"),
    ("pink", (0.90, 0.35, 0.56), "carnation"),
)
_METALS: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gold", (0.80, 0.63, 0.30)), ("silver", (0.77, 0.78, 0.80)), ("white", (0.93, 0.92, 0.90)),
    ("black", (0.13, 0.13, 0.14)), ("rose gold", (0.82, 0.58, 0.52)),
)
_GREENS = ((0.20, 0.38, 0.17), (0.31, 0.45, 0.30), (0.42, 0.52, 0.40), (0.16, 0.30, 0.14))
#: Fixed 64×64 noise tile (cheap deterministic speckle).
_NOISE64 = np.random.default_rng(20261005).random((64, 64)).astype(np.float32)


def _hex(rgb: Any) -> str:
    r, g, b = (int(np.clip(round(float(c) * 255), 0, 255)) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


class _ItemCanvas:
    """Supersampled drawing surface in item space: meters, ``x`` right of the item axis, ``y`` up from the
    floor contact. Parts are painted back to front; coverage is tracked per sample."""

    def __init__(self, width: int, height: int, ppm: float, u0: float, v_floor: float, ss: int = _ITEM_SS) -> None:
        self.W, self.H, self.ss = width, height, ss
        self.ppm, self.u0, self.vf = ppm, u0, v_floor
        self.cov = np.zeros((height * ss, width * ss), bool)
        self.rgb = np.zeros((height * ss, width * ss, 3), np.float32)

    def grid(self, x0: float, x1: float, y0: float, y1: float) -> tuple[tuple[slice, slice], np.ndarray, np.ndarray] | None:
        ss, ppm = self.ss, self.ppm
        c0 = max(0, int(math.floor((self.u0 + x0 * ppm) * ss)) - 1)
        c1 = min(self.W * ss, int(math.ceil((self.u0 + x1 * ppm) * ss)) + 1)
        r0 = max(0, int(math.floor((self.vf - y1 * ppm) * ss)) - 1)
        r1 = min(self.H * ss, int(math.ceil((self.vf - y0 * ppm) * ss)) + 1)
        if c1 <= c0 or r1 <= r0:
            return None
        xs = ((np.arange(c0, c1) + 0.5) / ss - self.u0) / ppm
        ys = (self.vf - (np.arange(r0, r1) + 0.5) / ss) / ppm
        X, Y = np.meshgrid(xs, ys)
        return (slice(r0, r1), slice(c0, c1)), X, Y

    def paint(self, bbox: tuple[float, float, float, float], fn: Any) -> None:
        """``fn(X, Y) -> (mask, rgb)`` evaluated on the samples inside ``bbox = (x0, x1, y0, y1)``."""
        g = self.grid(*bbox)
        if g is None:
            return
        sl, X, Y = g
        m, col = fn(X, Y)
        if not m.any():
            return
        self.cov[sl] |= m
        sub = self.rgb[sl]
        sub[m] = np.broadcast_to(np.asarray(col, np.float32), X.shape + (3,))[m]

    def resolve(self) -> tuple[np.ndarray, np.ndarray]:
        """``(item color HxWx3, coverage HxW in 0..1)`` at pixel resolution (exact box filter)."""
        # rgb is 0 wherever nothing was painted, so box means of rgb and of the coverage give the
        # premultiplied color; INTER_AREA with an integer factor is an exact box average.
        size = (self.W, self.H)
        cov = cv2.resize(self.cov.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        s = cv2.resize(self.rgb, size, interpolation=cv2.INTER_AREA)
        color = s / np.maximum(cov, 1e-6)[..., None]
        return np.where(cov[..., None] > 0, color, 0.0).astype(np.float32), cov


# --- shading helpers ------------------------------------------------------------------------
def _tube(t: np.ndarray, color: Any, *, spec: float = 0.45, ambient: float = 0.42) -> np.ndarray:
    """A cylinder seen side-on; ``t`` ∈ [−1, 1] is the offset from its axis (−1 = edge towards the light)."""
    t = np.clip(t, -1.0, 1.0)
    nz = np.sqrt(1.0 - t * t)
    lam = ambient + (1.0 - ambient) * np.clip(0.85 * nz - 0.45 * t, 0.0, 1.0)
    hl = spec * np.clip(1.0 - np.abs(t + 0.38) / 0.22, 0.0, 1.0) ** 2
    return (np.asarray(color, np.float32) * lam[..., None] + hl[..., None]).astype(np.float32)


def _slab(X: np.ndarray, Y: np.ndarray, color: Any, x0: float, x1: float, y0: float, y1: float,
          bevel: float = 0.012) -> np.ndarray:
    """A flat front face lit from the upper left with bevelled edges."""
    col = np.asarray(color, np.float32)
    grad = (0.92 + 0.10 * np.clip((Y - y0) / max(1e-6, y1 - y0), 0.0, 1.0)
            - 0.04 * np.clip((X - x0) / max(1e-6, x1 - x0), 0.0, 1.0))
    if bevel > 0:
        edge_tl = np.minimum(X - x0, y1 - Y) < bevel
        edge_br = np.minimum(x1 - X, Y - y0) < bevel
        grad = np.where(edge_tl, 1.12, np.where(edge_br, 0.72, grad))
    return (col * grad[..., None]).astype(np.float32)


def _in_discs(x: np.ndarray, y: np.ndarray, discs: np.ndarray, shrink: float = 0.0) -> np.ndarray:
    inside = np.zeros(np.shape(x), bool)
    for cx, cy, r in discs:
        rr = r - shrink
        if rr > 0:
            inside |= (x - cx) ** 2 + (y - cy) ** 2 < rr * rr
    return inside


def _leaf(cv: _ItemCanvas, x: float, y: float, ang: float, length: float, width: float, color: Any) -> None:
    """A pointed leaf from ``(x, y)`` along ``ang`` with a midrib and two-tone halves."""
    ca, sa = math.cos(ang), math.sin(ang)
    ex, ey = x + ca * length, y + sa * length
    col = np.asarray(color, np.float32)

    def fn(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        dx, dy = X - x, Y - y
        u = (dx * ca + dy * sa) / length
        v = (-dx * sa + dy * ca) / (width / 2.0)
        half = np.sin(np.clip(u, 0.0, 1.0) * math.pi) ** 0.75
        m = (u >= 0.0) & (u <= 1.0) & (np.abs(v) <= half)
        rib = np.clip(1.0 - np.abs(v) / 0.10, 0.0, 1.0) * 0.30
        side = np.where(v > 0, 1.0, 0.80)
        shade = (0.72 + 0.30 * u) * side * (1.0 - rib)
        return m, col * shade[..., None]

    cv.paint((min(x, ex) - width, max(x, ex) + width, min(y, ey) - width, max(y, ey) + width), fn)


def _segment(ax: float, ay: float, bx: float, by: float, half_width: float, color: Any) -> Any:
    def fn(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        vx, vy = bx - ax, by - ay
        t = np.clip(((X - ax) * vx + (Y - ay) * vy) / max(1e-12, vx * vx + vy * vy), 0.0, 1.0)
        return np.hypot(X - (ax + t * vx), Y - (ay + t * vy)) < half_width, np.asarray(color, np.float32)

    return fn


def _vine(cv: _ItemCanvas, rng: np.random.Generator, x: float, y: float, length: float, color: Any) -> None:
    """Trailing greenery hanging down from ``(x, y)``: a thin stem with alternating leaves."""
    sway = rng.uniform(-0.06, 0.06)
    n = max(3, int(length / 0.045))
    pts = [(x + sway * math.sin(k / n * 2.6) + 0.02 * math.sin(k * 1.7), y - length * k / n) for k in range(n + 1)]
    for k in range(n):
        (ax, ay), (bx, by) = pts[k], pts[k + 1]
        cv.paint((min(ax, bx) - 0.01, max(ax, bx) + 0.01, min(ay, by) - 0.01, max(ay, by) + 0.01),
                 _segment(ax, ay, bx, by, 0.004, (0.25, 0.30, 0.16)))
    for k in range(1, n + 1):
        px, py = pts[k]
        side = 1.0 if k % 2 else -1.0
        ang = -math.pi / 2 + side * rng.uniform(0.6, 1.1)
        shade = 0.85 + 0.3 * rng.random()
        _leaf(cv, px, py, ang, rng.uniform(0.035, 0.06), rng.uniform(0.018, 0.03), np.asarray(color) * shade)


class _BlossomGrid:
    """Blossoms on a jittered grid (centre, radius, tint hash, depth priority) covering a rectangle.

    Centres are jittered within [0.2, 0.8] of their cell and radii are ≤ 0.65 cell, so a point can only be
    covered by blossoms of the 2×2 block of cells around it (4 lookups per point). Where blossoms
    overlap, the one with the highest priority is in front and is drawn complete, like real flowers.
    ``exists(px, py) -> bool`` selects the blossoms that belong to the arrangement.
    """

    def __init__(self, x0: float, x1: float, y0: float, y1: float, cell: float, salt: float, exists: Any) -> None:
        self.cell = cell
        self.gx0, self.gy0 = int(math.floor(x0 / cell)) - 2, int(math.floor(y0 / cell)) - 2
        gx = np.arange(self.gx0, int(math.floor(x1 / cell)) + 3, dtype=np.float64)
        gy = np.arange(self.gy0, int(math.floor(y1 / cell)) + 3, dtype=np.float64)
        self.nx = len(gx)
        GX, GY = np.meshgrid(gx, gy)
        px = (GX + 0.2 + 0.6 * _hash(GX + salt, GY)) * cell
        py = (GY + 0.2 + 0.6 * _hash(GY + 0.37 * salt, GX + 3.7)) * cell
        self.PX = px.astype(np.float32).ravel()
        self.PY = py.astype(np.float32).ravel()
        self.PR2 = ((cell * (0.50 + 0.15 * _hash(GX * 1.3 + 9.1, GY - salt))) ** 2).astype(np.float32).ravel()
        self.H = _hash(GX + 5.5, GY * 0.7 + salt).astype(np.float32).ravel()
        self.PRI = _hash(GX * 0.71 + 2.3, GY * 1.9 + salt).astype(np.float32).ravel()
        self.EX = np.asarray(exists(px, py), bool).ravel()

    def lookup(self, X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """``(covered, rho 0..1, theta, hash 0..1)`` of the front blossom at each point (float32 in/out)."""
        fx, fy = X / np.float32(self.cell), Y / np.float32(self.cell)
        ix, iy = np.floor(fx), np.floor(fy)
        bx = (ix - (fx - ix < 0.5)).astype(np.int64) - self.gx0
        by = (iy - (fy - iy < 0.5)).astype(np.int64) - self.gy0
        base = by * self.nx + bx
        best_pri = np.full(X.shape, -1.0, np.float32)
        best_d2 = np.ones(X.shape, np.float32)
        bk = np.full(X.shape, -1, np.int64)
        for off in (0, 1, self.nx, self.nx + 1):
            flat = base + off
            dx = X - self.PX[flat]
            dy = Y - self.PY[flat]
            d2 = (dx * dx + dy * dy) / self.PR2[flat]
            pri = self.PRI[flat]
            ok = self.EX[flat] & (d2 < 1.0) & (pri > best_pri)
            best_pri = np.where(ok, pri, best_pri)
            best_d2 = np.where(ok, d2, best_d2)
            bk = np.where(ok, flat, bk)
        covered = bk >= 0
        safe = np.where(covered, bk, 0)
        theta = np.arctan2(Y - self.PY[safe], X - self.PX[safe])
        return covered, np.sqrt(best_d2), theta, np.where(covered, self.H[safe], np.float32(0.0))


def _blossom_shade(rho: np.ndarray, theta: np.ndarray, bh: np.ndarray, petals: str) -> np.ndarray:
    """Per-blossom shading: a rose spiral or 5-lobed florets, darker centre and rim."""
    if petals == "rose":
        pattern = 0.5 + 0.5 * np.cos(2.0 * theta + 16.0 * rho + 6.28 * bh)
        ring = np.clip(1.0 - np.abs(np.sin(rho * math.pi * 3.2 + bh * 3.0)), 0.0, 1.0)
        dome = np.sqrt(np.clip(1.0 - rho * rho, 0.0, 1.0))
        shade = (0.58 + 0.42 * dome) * (0.84 + 0.16 * pattern) * (1.0 - 0.16 * ring)
    else:
        lobes = 0.5 + 0.5 * np.cos(5.0 * theta + bh * 6.0)
        pattern = np.clip(1.0 - (rho - 0.55 - 0.35 * lobes) * 6.0, 0.0, 1.0)  # scalloped petal edges
        shade = (0.60 + 0.40 * np.sqrt(np.clip(1.0 - rho * rho, 0.0, 1.0))) * (0.72 + 0.28 * pattern)
    return np.where(rho < 0.12, shade * 0.78, shade).astype(np.float32)


def _flower_cluster(cv: _ItemCanvas, rng: np.random.Generator, discs: Any, colors: list[tuple[float, float, float]],
                    *, cell: float = 0.07, leaves: int = 0, leaf_len: tuple[float, float] = (0.07, 0.14),
                    green: Any = _GREENS[0], salt: float = 0.0, petals: str = "rose", chunked: bool = False) -> None:
    """Paint an arrangement of blossoms filling the union of ``discs`` ``[(cx, cy, r), ...]`` (meters).

    Only blossoms whose centre lies inside the union are drawn, so the silhouette is bumpy like a real
    arrangement; dark filler closes the gaps inside. Leaves are painted first and stick out of the
    outline. ``chunked`` (garlands along a frame) paints groups of consecutive discs separately so that
    each evaluates only its own bounding box (the blossom grid is shared, so chunks join seamlessly).
    """
    D = np.asarray(discs, np.float64).reshape(-1, 3)
    for _ in range(int(leaves)):
        cx, cy, r = D[int(rng.integers(len(D)))]
        ang = rng.uniform(0.0, 2.0 * math.pi)
        bx, by = cx + 0.8 * r * math.cos(ang), cy + 0.8 * r * math.sin(ang)
        _leaf(cv, bx, by, ang + rng.normal(0.0, 0.35), rng.uniform(*leaf_len), rng.uniform(0.03, 0.055),
              np.asarray(green) * (0.8 + 0.4 * rng.random()))
    x0, x1 = float((D[:, 0] - D[:, 2]).min()) - cell, float((D[:, 0] + D[:, 2]).max()) + cell
    y0, y1 = float((D[:, 1] - D[:, 2]).min()) - cell, float((D[:, 1] + D[:, 2]).max()) + cell
    w = D[:, 2] ** 2
    gcx, gcy = float((D[:, 0] * w).sum() / w.sum()), float((D[:, 1] * w).sum() / w.sum())
    g_r = float(np.max(np.hypot(D[:, 0] - gcx, D[:, 1] - gcy) + D[:, 2]))
    grid = _BlossomGrid(x0, x1, y0, y1, cell, salt, lambda px, py: _in_discs(px, py, D))
    palette = [np.asarray(c, np.float32) for c in colors]
    shrink = 0.5 * cell

    def make_fn(near: np.ndarray) -> Any:
        def fn(X64: np.ndarray, Y64: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            X, Y = X64.astype(np.float32), Y64.astype(np.float32)
            blossom, rho, theta, bh = grid.lookup(X, Y)
            # dome of the arrangement (union of the nearby discs) for shading + dark filler between
            # blossoms that keeps the arrangement opaque; each disc only touches its own sub-block
            z = np.zeros(X.shape, np.float32)
            filler = np.zeros(X.shape, bool)
            xs, ys = X[0, :], Y[:, 0]  # ascending x, descending y (meshgrid of the canvas)
            for cx, cy, r in near:
                c0, c1 = np.searchsorted(xs, cx - r), np.searchsorted(xs, cx + r, side="right")
                r0, r1 = np.searchsorted(-ys, -(cy + r)), np.searchsorted(-ys, -(cy - r), side="right")
                if c1 <= c0 or r1 <= r0:
                    continue
                d2c = (X[r0:r1, c0:c1] - np.float32(cx)) ** 2 + (Y[r0:r1, c0:c1] - np.float32(cy)) ** 2
                zs = z[r0:r1, c0:c1]
                np.maximum(zs, 1.0 - d2c / np.float32(r * r), out=zs)
                if r > shrink:
                    filler[r0:r1, c0:c1] |= d2c < np.float32((r - shrink) ** 2)
            z = np.sqrt(np.clip(z, 0.0, 1.0))
            shade = _blossom_shade(rho, theta, bh, petals)
            base = np.empty(X.shape + (3,), np.float32)
            base[:] = palette[0]
            for k, col in enumerate(palette[1:], start=1):  # ~30 % accent blossoms
                base[bh > 1.0 - 0.3 * k / max(1, len(palette) - 1)] = col
            tint = np.float32(0.90) + np.float32(0.20) * np.mod(bh * np.float32(91.7), np.float32(1.0))
            light = (0.64 + 0.36 * z
                     + 0.08 * np.clip(0.6 * (Y - gcy) / g_r - 0.4 * (X - gcx) / g_r, -1.0, 1.0)).astype(np.float32)
            col = base * (shade * tint * light)[..., None]
            gx = np.floor(X / np.float32(0.012)).astype(np.int64) & 63
            gy = np.floor(Y / np.float32(0.012)).astype(np.int64) & 63
            speck = np.float32(0.6) + np.float32(0.8) * _NOISE64[gy, gx]
            gaps = np.asarray((0.08, 0.13, 0.06), np.float32) * (speck * light)[..., None]
            col = np.where(blossom[..., None], col, gaps)
            return blossom | filler, np.clip(col, 0.0, 1.2)

        return fn

    step = 6 if chunked and len(D) > 8 else len(D)
    for i in range(0, len(D), step):
        chunk = D[i : i + step]
        bx0, bx1 = float((chunk[:, 0] - chunk[:, 2]).min()) - cell, float((chunk[:, 0] + chunk[:, 2]).max()) + cell
        by0, by1 = float((chunk[:, 1] - chunk[:, 2]).min()) - cell, float((chunk[:, 1] + chunk[:, 2]).max()) + cell
        near = D[(D[:, 0] + D[:, 2] > bx0) & (D[:, 0] - D[:, 2] < bx1) & (D[:, 1] + D[:, 2] > by0)
                 & (D[:, 1] - D[:, 2] < by1)]
        cv.paint((bx0, bx1, by0, by1), make_fn(near))


def _path_discs(rng: np.random.Generator, pts: np.ndarray, normals: np.ndarray, r_min: float,
                r_max: float) -> list[tuple[float, float, float]]:
    """Discs along a sampled path with a bulge in the middle (an arrangement following a frame)."""
    n = len(pts)
    out = []
    for k in range(n):
        frac = k / max(1, n - 1)
        r = r_min + (r_max - r_min) * math.sin(math.pi * frac) ** 0.8 * (0.85 + 0.3 * rng.random())
        off = rng.uniform(-0.25, 0.25) * r
        out.append((float(pts[k, 0] + normals[k, 0] * off), float(pts[k, 1] + normals[k, 1] * off), float(r)))
    return out


def _petals_for(bloom: tuple[str, tuple[float, float, float], str]) -> str:
    return "rose" if bloom[2] == "rose" else "lobed"


def _palette_info(*entries: tuple[str, tuple[float, float, float], str]) -> list[dict[str, str]]:
    return [{"name": name, "hex": _hex(rgb), "role": role} for name, rgb, role in entries]


# --- item builders: each returns (params, draw(cv, rng)) ------------------------------------
def _item_arch(rng: np.random.Generator) -> tuple[dict[str, Any], Any]:
    W, Ht = rng.uniform(1.9, 2.5), rng.uniform(2.25, 2.65)
    R, tube = W / 2.0, rng.uniform(0.035, 0.05)
    metal = _METALS[int(rng.integers(4))]
    bloom = _BLOOMS[int(rng.integers(len(_BLOOMS)))]
    accent = _BLOOMS[1] if bloom[0] != "white" else _BLOOMS[2]
    full = bool(rng.random() < 0.4)
    base_w, base_h = 0.34, 0.16
    base_col = ((0.94, 0.93, 0.90), (0.62, 0.60, 0.57), (0.45, 0.31, 0.20))[int(rng.integers(3))]
    yc = Ht - R
    l_post, l_arc = yc - base_h, math.pi * R
    total = 2 * l_post + l_arc

    def path(s: float) -> tuple[float, float, float, float]:
        if s < l_post:
            return -R, base_h + s, -1.0, 0.0
        if s < l_post + l_arc:
            th = math.pi - (s - l_post) / R
            return R * math.cos(th), yc + R * math.sin(th), math.cos(th), math.sin(th)
        return R, yc - (s - l_post - l_arc), 1.0, 0.0

    spans = [(0.15, total - 0.15)] if full else [
        (l_post * rng.uniform(0.3, 0.6), l_post + l_arc * rng.uniform(0.35, 0.55)),
        (l_post + l_arc * rng.uniform(0.82, 0.95), total - rng.uniform(0.05, 0.35)),
    ]
    r_lo, r_hi = (0.13, 0.21) if full else (0.10, rng.uniform(0.24, 0.32))
    clusters = []
    for a, b in spans:
        smp = np.array([path(s) for s in np.arange(a, b, 0.07)])
        clusters.append(_path_discs(rng, smp[:, :2], smp[:, 2:], r_lo, r_hi))
    max_r = max(r for c in clusters for _, _, r in c)
    params = {
        "x_min": -R - max_r - 0.15, "x_max": R + max_r + 0.15, "y_max": Ht + max_r + 0.15, "depth_m": 0.5,
        "colors": _palette_info((bloom[0], bloom[1], "primary"), (accent[0], accent[1], "secondary"),
                                (metal[0], metal[1], "metallic")),
        "flower_types": sorted({bloom[2], accent[2]}), "materials": ["metal frame", "fresh flowers", "greenery"],
        "style": "full floral arch" if full else "asymmetric floral arch", "has_hole": True,
    }

    def draw(cv: _ItemCanvas, rng: np.random.Generator) -> None:
        for sx in (-1.0, 1.0):
            bx = sx * R

            def planter(X: np.ndarray, Y: np.ndarray, bx: float = bx) -> tuple[np.ndarray, np.ndarray]:
                m = (np.abs(X - bx) <= base_w / 2) & (Y >= 0) & (Y <= base_h)
                return m, _slab(X, Y, base_col, bx - base_w / 2, bx + base_w / 2, 0.0, base_h)

            cv.paint((bx - base_w / 2, bx + base_w / 2, 0.0, base_h), planter)

        spec = 0.5 if metal[0] != "black" else 0.25

        def frame(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            left = np.abs(X + R) < np.abs(X - R)
            off = np.where(left, X + R, X - R)
            post = (np.abs(off) < tube / 2) & (Y >= base_h) & (Y <= yc)
            rho = np.hypot(X, Y - yc)
            ring = (np.abs(rho - R) < tube / 2) & (Y > yc)
            t = np.where(post, off, rho - R) / (tube / 2)
            return post | ring, _tube(t, metal[1], spec=spec)

        for sx in (-1.0, 1.0):  # posts, then the ring in short arcs (tight bounding boxes)
            cv.paint((sx * R - tube, sx * R + tube, base_h, yc), frame)
        n_seg = 18
        for k in range(n_seg):
            a0, a1 = math.pi * k / n_seg, math.pi * (k + 1) / n_seg
            xs_ = [R * math.cos(a) for a in (a0, a1)]
            ys_ = [yc + R * math.sin(a) for a in (a0, a1)]
            cv.paint((min(xs_) - tube, max(xs_) + tube, max(yc, min(ys_) - tube), max(ys_) + tube), frame)
        greens = _GREENS[int(rng.integers(len(_GREENS)))]
        for k, discs in enumerate(clusters):
            length = len(discs) * 0.07
            _flower_cluster(cv, rng, discs, [bloom[1], accent[1]], cell=0.065, leaves=int(10 + 9 * length),
                            green=greens, salt=17.0 * k + 3.0, petals=_petals_for(bloom), chunked=True)

    return params, draw


def _item_flower_stand(rng: np.random.Generator) -> tuple[dict[str, Any], Any]:
    stem_top = rng.uniform(0.75, 1.2)
    stem_w = rng.uniform(0.018, 0.026)
    base_w, base_h = rng.uniform(0.26, 0.34), 0.035
    bowl_h, bowl_top, bowl_bot = rng.uniform(0.08, 0.13), rng.uniform(0.18, 0.26), 0.07
    rb = rng.uniform(0.24, 0.32)
    metal = _METALS[int(rng.integers(len(_METALS)))]
    bloom = _BLOOMS[int(rng.integers(len(_BLOOMS)))]
    accent = _BLOOMS[1] if bloom[0] != "white" else _BLOOMS[3]
    cy = stem_top + bowl_h + rb * 0.55
    discs = [(0.0, cy, rb)]
    n = int(rng.integers(7, 11))
    for k in range(n):
        ang = 2 * math.pi * k / n + rng.uniform(-0.2, 0.2)
        rr = rng.uniform(0.07, 0.13)
        discs.append((math.cos(ang) * (rb - rr * 0.35), cy + math.sin(ang) * (rb - rr * 0.35), rr))
    for sx in (-1.0, 1.0):
        discs.append((sx * rb * rng.uniform(0.55, 0.75), cy - rb * rng.uniform(0.55, 0.75), rng.uniform(0.08, 0.12)))
    vines = [(rng.uniform(-bowl_top / 2, bowl_top / 2), stem_top + bowl_h * 0.8, rng.uniform(0.18, 0.42))
             for _ in range(int(rng.integers(2, 5)))]
    params = {
        "x_min": -rb - 0.2, "x_max": rb + 0.2, "y_max": cy + rb + 0.12, "depth_m": round(2 * rb, 2),
        "colors": _palette_info((bloom[0], bloom[1], "primary"), (accent[0], accent[1], "secondary"),
                                (metal[0], metal[1], "metallic")),
        "flower_types": sorted({bloom[2], accent[2]}), "materials": ["metal stand", "fresh flowers", "greenery"],
        "style": "standing flower", "has_hole": False,
    }

    def draw(cv: _ItemCanvas, rng: np.random.Generator) -> None:
        def base(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            ell = ((X / (base_w / 2)) ** 2 + ((Y - base_h / 2) / (base_h / 2)) ** 2) <= 1.0
            return ell, _tube(X / (base_w / 2), metal[1], spec=0.35)

        cv.paint((-base_w / 2, base_w / 2, 0.0, base_h), base)

        def stem(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            m = (np.abs(X) <= stem_w / 2) & (Y >= base_h * 0.5) & (Y <= stem_top)
            return m, _tube(X / (stem_w / 2), metal[1])

        cv.paint((-stem_w, stem_w, 0.0, stem_top), stem)

        def bowl(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            t = np.clip((Y - stem_top) / bowl_h, 0.0, 1.0)
            half = (bowl_bot + (bowl_top - bowl_bot) * t ** 0.7) / 2
            m = (Y >= stem_top) & (Y <= stem_top + bowl_h) & (np.abs(X) <= half)
            return m, _tube(X / np.maximum(half, 1e-6), metal[1], spec=0.4)

        cv.paint((-bowl_top / 2, bowl_top / 2, stem_top, stem_top + bowl_h), bowl)
        greens = _GREENS[int(rng.integers(len(_GREENS)))]
        for vx, vy, vl in vines:
            _vine(cv, rng, vx, vy, vl, greens)
        _flower_cluster(cv, rng, discs, [bloom[1], accent[1]], cell=0.06, leaves=int(rng.integers(10, 18)),
                        green=greens, salt=5.0, petals=_petals_for(bloom))

    return params, draw


def _item_centerpiece(rng: np.random.Generator) -> tuple[dict[str, Any], Any]:
    foot_w, foot_h = 0.13, 0.018
    stem_h, stem_w = rng.uniform(0.04, 0.11), 0.028
    bowl_w, bowl_h = rng.uniform(0.20, 0.28), rng.uniform(0.06, 0.08)
    wd, hd = rng.uniform(0.46, 0.62), rng.uniform(0.16, 0.24)
    metal = _METALS[int(rng.integers(len(_METALS)))]
    bloom = _BLOOMS[int(rng.integers(len(_BLOOMS)))]
    accent = _BLOOMS[1] if bloom[0] != "white" else _BLOOMS[2]
    candles = bool(rng.random() < 0.5)
    y_b = foot_h + stem_h + bowl_h * 0.55
    discs = []
    n = 9
    for k in range(n):
        x = (-wd / 2 + 0.07) + (wd - 0.14) * k / (n - 1)
        r = rng.uniform(0.065, 0.095)
        top = hd * math.sqrt(max(0.0, 1.0 - (x / (wd / 2)) ** 2))
        discs.append((x, y_b + max(r * 0.6, top - r * 0.7), r))
        if top > 0.12:
            discs.append((x + rng.uniform(-0.02, 0.02), y_b + r * 0.6, r))
    cand_x = wd / 2 + 0.08
    cand_h = rng.uniform(0.18, 0.26)
    extent = cand_x + 0.05 if candles else wd / 2 + 0.12
    params = {
        "x_min": -extent, "x_max": extent, "y_max": max(y_b + hd + 0.1, (0.03 + cand_h + 0.05) if candles else 0.0),
        "depth_m": round(wd * 0.8, 2),
        "colors": _palette_info((bloom[0], bloom[1], "primary"), (accent[0], accent[1], "secondary"),
                                (metal[0], metal[1], "metallic")),
        "flower_types": sorted({bloom[2], accent[2]}),
        "materials": ["metal compote", "fresh flowers"] + (["candles"] if candles else []),
        "style": "low centerpiece with candles" if candles else "low centerpiece", "has_hole": candles,
    }

    def draw(cv: _ItemCanvas, rng: np.random.Generator) -> None:
        if candles:
            for sx in (-1.0, 1.0):
                cx = sx * cand_x

                def holder(X: np.ndarray, Y: np.ndarray, cx: float = cx) -> tuple[np.ndarray, np.ndarray]:
                    return (np.abs(X - cx) <= 0.028) & (Y <= 0.03), _tube((X - cx) / 0.028, metal[1])

                def candle(X: np.ndarray, Y: np.ndarray, cx: float = cx) -> tuple[np.ndarray, np.ndarray]:
                    m = (np.abs(X - cx) <= 0.011) & (Y >= 0.03) & (Y <= 0.03 + cand_h)
                    return m, _tube((X - cx) / 0.011, (0.96, 0.94, 0.88), spec=0.2, ambient=0.6)

                fy = 0.03 + cand_h + 0.018

                def flame(X: np.ndarray, Y: np.ndarray, cx: float = cx, fy: float = fy) -> tuple[np.ndarray, np.ndarray]:
                    m = ((X - cx) / 0.006) ** 2 + ((Y - fy) / 0.016) ** 2 <= 1.0
                    return m, np.asarray((1.0, 0.86, 0.48), np.float32)

                cv.paint((cx - 0.03, cx + 0.03, 0.0, 0.03), holder)
                cv.paint((cx - 0.012, cx + 0.012, 0.03, 0.03 + cand_h), candle)
                cv.paint((cx - 0.01, cx + 0.01, fy - 0.02, fy + 0.02), flame)

        def foot(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return (np.abs(X) <= foot_w / 2) & (Y <= foot_h), _tube(X / (foot_w / 2), metal[1], spec=0.3)

        def stem(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            m = (np.abs(X) <= stem_w / 2) & (Y >= foot_h) & (Y <= foot_h + stem_h + 0.005)
            return m, _tube(X / (stem_w / 2), metal[1])

        y0 = foot_h + stem_h

        def bowl(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            m = (Y >= y0) & (((X / (bowl_w / 2)) ** 2 + ((Y - y0 - bowl_h) / bowl_h) ** 2) <= 1.0) & (Y <= y0 + bowl_h)
            return m, _tube(X / (bowl_w / 2), metal[1], spec=0.45)

        cv.paint((-foot_w / 2, foot_w / 2, 0.0, foot_h), foot)
        cv.paint((-stem_w / 2, stem_w / 2, foot_h, foot_h + stem_h + 0.005), stem)
        cv.paint((-bowl_w / 2, bowl_w / 2, y0, y0 + bowl_h), bowl)
        greens = _GREENS[int(rng.integers(len(_GREENS)))]
        for sx in (-1.0, 1.0):
            for _ in range(3):
                _leaf(cv, sx * wd * 0.35, y_b + rng.uniform(-0.02, 0.04),
                      (0.0 if sx > 0 else math.pi) + rng.normal(0, 0.3), rng.uniform(0.06, 0.1),
                      rng.uniform(0.025, 0.04), np.asarray(greens) * (0.8 + 0.4 * rng.random()))
        _flower_cluster(cv, rng, discs, [bloom[1], accent[1]], cell=0.045, leaves=8, leaf_len=(0.05, 0.09),
                        green=greens, salt=9.0, petals=_petals_for(bloom))

    return params, draw


def _item_backdrop_panel(rng: np.random.Generator) -> tuple[dict[str, Any], Any]:
    wp, hp, feet_h = rng.uniform(1.0, 1.6), rng.uniform(1.9, 2.4), 0.06
    shape = ("rect", "arched", "moongate")[int(rng.integers(3))]
    panels = (("ivory", (0.94, 0.92, 0.86)), ("sage", (0.60, 0.68, 0.57)), ("blush", (0.92, 0.79, 0.77)),
              ("navy", (0.16, 0.21, 0.36)), ("terracotta", (0.74, 0.47, 0.38)))
    panel = panels[int(rng.integers(len(panels)))]
    frame = _METALS[int(rng.integers(3))] if rng.random() < 0.7 else ("wood", (0.47, 0.32, 0.20))
    pattern = ("grooves", "cane", "plain")[int(rng.integers(3))]
    bloom = _BLOOMS[int(rng.integers(len(_BLOOMS)))]
    accent = _BLOOMS[1] if bloom[0] != "white" else _BLOOMS[2]
    top = feet_h + hp
    hole_cy, hole_r = feet_h + hp * 0.52, wp * 0.3
    arch_c = top - wp / 2
    fw = 0.045

    def inside(X: np.ndarray, Y: np.ndarray) -> np.ndarray:
        m = (np.abs(X) <= wp / 2) & (Y >= feet_h) & (Y <= top)
        if shape == "arched":
            m &= (Y <= arch_c) | (np.hypot(X, Y - arch_c) <= wp / 2)
        if shape == "moongate":
            m &= np.hypot(X, Y - hole_cy) >= hole_r
        return m

    c1 = [(-wp / 2 + rng.uniform(0.0, 0.12), top - rng.uniform(0.05, 0.25) - k * 0.1, rng.uniform(0.12, 0.22))
          for k in range(4)]
    c1 += [(-wp / 2 + 0.15 + k * 0.12, top - rng.uniform(0.0, 0.1), rng.uniform(0.08, 0.15)) for k in range(3)]
    c2 = [(wp / 2 - rng.uniform(0.0, 0.15) - k * 0.12, rng.uniform(0.12, 0.25), rng.uniform(0.12, 0.2)) for k in range(4)]
    if shape == "arched":  # keep the flowers on the panel's curved top
        c1 = [(x, min(y, arch_c + math.sqrt(max(0.0, (wp / 2) ** 2 - x * x)) - 0.05), r) for x, y, r in c1]
    params = {
        "x_min": -wp / 2 - 0.3, "x_max": wp / 2 + 0.3, "y_max": top + 0.3, "depth_m": 0.25,
        "colors": _palette_info((panel[0], panel[1], "primary"), (bloom[0], bloom[1], "accent"),
                                (frame[0], frame[1], "metallic" if frame[0] != "wood" else "neutral")),
        "flower_types": sorted({bloom[2], accent[2]}),
        "materials": ["painted panel", f"{frame[0]} frame", "fresh flowers"],
        "style": f"{shape} backdrop panel", "has_hole": shape == "moongate",
    }

    def draw(cv: _ItemCanvas, rng: np.random.Generator) -> None:
        for sx in (-1.0, 1.0):
            fx = sx * wp * 0.3

            def foot(X: np.ndarray, Y: np.ndarray, fx: float = fx) -> tuple[np.ndarray, np.ndarray]:
                m = (np.abs(X - fx) <= 0.06 + 0.02 * (1 - Y / feet_h)) & (Y <= feet_h + 0.005)
                return m, _slab(X, Y, frame[1], fx - 0.08, fx + 0.08, 0.0, feet_h)

            cv.paint((fx - 0.08, fx + 0.08, 0.0, feet_h + 0.01), foot)

        def body(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            m = inside(X, Y)
            col = _slab(X, Y, panel[1], -wp / 2, wp / 2, feet_h, top, bevel=0.0)
            if pattern == "grooves":
                g = np.abs(np.mod(X + wp / 2, 0.09) - 0.045) < 0.006
                col = np.where(g[..., None], col * 0.82, col)
            elif pattern == "cane":
                a = np.abs(np.sin((X + Y) * 140.0)) * np.abs(np.sin((X - Y) * 140.0))
                col = col * (0.88 + 0.12 * a)[..., None]
            edge = ~inside(X - fw, Y) | ~inside(X + fw, Y) | ~inside(X, Y - fw) | ~inside(X, Y + fw)
            framed = _slab(X, Y, frame[1], -wp / 2, wp / 2, feet_h, top, bevel=0.0) * 1.05
            col = np.where((edge & m)[..., None], framed, col)
            return m, col

        cv.paint((-wp / 2, wp / 2, feet_h, top), body)
        greens = _GREENS[int(rng.integers(len(_GREENS)))]
        _flower_cluster(cv, rng, c1, [bloom[1], accent[1]], cell=0.065, leaves=14, green=greens, salt=2.0,
                        petals=_petals_for(bloom))
        _flower_cluster(cv, rng, c2, [bloom[1], accent[1]], cell=0.065, leaves=10, green=greens, salt=8.0,
                        petals=_petals_for(bloom))

    return params, draw


def _item_chair(rng: np.random.Generator) -> tuple[dict[str, Any], Any]:
    metal = (_METALS[0], _METALS[1], _METALS[2], ("wood", (0.46, 0.29, 0.16)), _METALS[3])[int(rng.integers(5))]
    cushions = (("ivory", (0.94, 0.92, 0.86)), ("white", (0.96, 0.96, 0.95)), ("red", (0.66, 0.08, 0.12)),
                ("blush", (0.92, 0.75, 0.74)))
    cushion = cushions[int(rng.integers(len(cushions)))]
    n_sp = int(rng.integers(4, 6))
    back_h, seat_y = rng.uniform(0.9, 0.95), 0.45
    leg_w, post_x, front_x = 0.026, 0.165, 0.185
    params = {
        "x_min": -0.3, "x_max": 0.3, "y_max": back_h + 0.08, "depth_m": 0.42,
        "colors": _palette_info((metal[0], metal[1], "primary"), (cushion[0], cushion[1], "secondary")),
        "flower_types": [], "materials": ["wood" if metal[0] == "wood" else "resin", "cushion"],
        "style": "chiavari chair", "has_hole": True,
    }
    spec = 0.35 if metal[0] != "wood" else 0.12

    def bar(x0: float, x1: float, y0: float, y1: float, horizontal: bool) -> Any:
        def fn(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            m = (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)
            if horizontal:
                t = ((y1 + y0) / 2 - Y) / max(1e-6, (y1 - y0) / 2)
            else:
                t = (X - (x0 + x1) / 2) / max(1e-6, (x1 - x0) / 2)
            return m, _tube(t, metal[1], spec=spec)
        return fn

    def node(x: float, y: float) -> Any:
        def fn(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return ((X - x) / 0.0085) ** 2 + ((Y - y) / 0.007) ** 2 <= 1.0, _tube((X - x) / 0.0085, metal[1], spec=spec)
        return fn

    def draw(cv: _ItemCanvas, rng: np.random.Generator) -> None:
        for sx in (-1.0, 1.0):  # back posts run from the floor to the top rail
            x = sx * post_x
            cv.paint((x - leg_w, x + leg_w, 0.0, back_h), bar(x - leg_w / 2, x + leg_w / 2, 0.0, back_h, False))
        cv.paint((-post_x, post_x, 0.2, 0.215), bar(-post_x, post_x, 0.2, 0.214, True))  # back stretcher
        for y in (0.52, 0.69):
            cv.paint((-post_x, post_x, y, y + 0.016), bar(-post_x, post_x, y, y + 0.016, True))
        cv.paint((-post_x - leg_w / 2, post_x + leg_w / 2, back_h - 0.05, back_h),
                 bar(-post_x - leg_w / 2, post_x + leg_w / 2, back_h - 0.05, back_h, True))
        for k in range(n_sp):
            x = -post_x + 2 * post_x * (k + 1) / (n_sp + 1)
            cv.paint((x - 0.01, x + 0.01, 0.52, back_h - 0.05), bar(x - 0.0055, x + 0.0055, 0.52, back_h - 0.05, False))
            for y in (0.60, 0.79):  # bamboo-style nodes on the spindles
                cv.paint((x - 0.012, x + 0.012, y - 0.008, y + 0.008), node(x, y))
        for sx in (-1.0, 1.0):  # front legs
            x = sx * front_x
            cv.paint((x - leg_w, x + leg_w, 0.0, seat_y),
                     bar(x - leg_w / 2 - 0.002, x + leg_w / 2 + 0.002, 0.0, seat_y - 0.02, False))
        cv.paint((-front_x, front_x, 0.15, 0.165), bar(-front_x, front_x, 0.15, 0.163, True))  # front stretcher
        cv.paint((-0.2, 0.2, 0.41, 0.445), bar(-0.2, 0.2, 0.41, 0.445, True))  # seat frame

        def cushion_fn(X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            cx = np.clip(X, -0.2 + 0.02, 0.2 - 0.02)
            cy = np.clip(Y, 0.445 + 0.015, 0.49 - 0.015)
            m = np.hypot(X - cx, Y - cy) <= 0.02
            return m, _tube((0.4675 - Y) / 0.0225, cushion[1], spec=0.12, ambient=0.6)

        cv.paint((-0.21, 0.21, 0.44, 0.495), cushion_fn)

    return params, draw


_ITEM_BUILDERS = {
    "arch": _item_arch, "flower_stand": _item_flower_stand, "centerpiece": _item_centerpiece,
    "backdrop_panel": _item_backdrop_panel, "chair": _item_chair,
}


# --- backgrounds --------------------------------------------------------------------------------
_PLAIN_TONES = ((0.92, 0.92, 0.91), (0.86, 0.86, 0.85), (0.93, 0.91, 0.87), (0.82, 0.84, 0.87), (0.80, 0.80, 0.79))
_WALL_TONES = ((0.55, 0.62, 0.72), (0.60, 0.66, 0.56), (0.62, 0.56, 0.50), (0.32, 0.33, 0.35), (0.72, 0.49, 0.41),
               (0.90, 0.86, 0.78), (0.78, 0.74, 0.70))
_FLOOR_TONES = ((0.55, 0.40, 0.28), (0.56, 0.56, 0.54), (0.70, 0.66, 0.60), (0.36, 0.26, 0.19))


def _bg_rect(img: np.ndarray, x0: float, y0: float, x1: float, y1: float, color: Any, shade: float = 0.0) -> None:
    H, W = img.shape[:2]
    a0, a1 = max(0, int(round(x0))), min(W, int(round(x1)))
    b0, b1 = max(0, int(round(y0))), min(H, int(round(y1)))
    if a1 <= a0 or b1 <= b0:
        return
    col = np.asarray(color, np.float32)
    if shade:
        img[b0:b1, a0:a1] = col * np.linspace(1.0 + shade, 1.0 - shade, b1 - b0, dtype=np.float32)[:, None, None]
    else:
        img[b0:b1, a0:a1] = col


def _bg_disc(img: np.ndarray, cx: float, cy: float, r: float, color: Any) -> None:
    """A shaded ball (vase, balloon, leaf clump) in pixel space."""
    H, W = img.shape[:2]
    a0, a1 = max(0, int(cx - r - 1)), min(W, int(cx + r + 2))
    b0, b1 = max(0, int(cy - r - 1)), min(H, int(cy + r + 2))
    if a1 <= a0 or b1 <= b0:
        return
    yy, xx = np.mgrid[b0:b1, a0:a1].astype(np.float32) + 0.5
    d = np.hypot(xx - cx, yy - cy) / r
    m = d <= 1.0
    col = np.asarray(color, np.float32) * (0.75 + 0.25 * np.sqrt(np.clip(1 - d * d, 0, 1)))[..., None]
    sub = img[b0:b1, a0:a1]
    sub[m] = col[m]


def _bg_flower_ball(img: np.ndarray, cx: float, cy: float, r: float, colors: list[Any], salt: float) -> None:
    """A ball of blossoms (pixel space) — background decoys in the item's own colors."""
    H, W = img.shape[:2]
    a0, a1 = max(0, int(cx - r - 1)), min(W, int(cx + r + 2))
    b0, b1 = max(0, int(cy - r - 1)), min(H, int(cy + r + 2))
    if a1 <= a0 or b1 <= b0:
        return
    yy, xx = np.mgrid[b0:b1, a0:a1].astype(np.float32) + np.float32(0.5)
    cell = max(4.0, r / 3.2)
    grid = _BlossomGrid(cx - r - cell, cx + r + cell, cy - r - cell, cy + r + cell, cell, salt,
                        lambda px, py: (px - cx) ** 2 + (py - cy) ** 2 < (r - 0.3 * cell) ** 2)
    blossom, rho, theta, bh = grid.lookup(xx, yy)
    d = np.hypot(xx - cx, yy - cy) / r
    base = np.empty(xx.shape + (3,), np.float32)
    base[:] = np.asarray(colors[0], np.float32)
    base[bh > 0.7] = np.asarray(colors[-1], np.float32)
    dome = (0.65 + 0.35 * np.sqrt(np.clip(1.0 - d * d, 0.0, 1.0))).astype(np.float32)
    col = base * (_blossom_shade(rho, theta, bh, "rose") * dome)[..., None]
    gaps = np.asarray((0.07, 0.12, 0.05), np.float32) * dome[..., None]
    m = blossom | (d < 1.0 - 0.5 * cell / r)
    sub = img[b0:b1, a0:a1]
    sub[m] = np.where(blossom[..., None], col, gaps)[m]


def _bg_plain(rng: np.random.Generator, W: int, H: int, v_floor: float) -> np.ndarray:
    tone = np.asarray(_PLAIN_TONES[int(rng.integers(len(_PLAIN_TONES)))], np.float32)
    y = ((np.arange(H, dtype=np.float32) + 0.5) / H)[:, None]
    x = ((np.arange(W, dtype=np.float32) + 0.5) / W)[None, :]
    sweep = 1.04 - 0.08 * y - 0.05 * np.clip((y - v_floor / H) * 6.0, 0.0, 1.0)
    light = 1.0 - 0.08 * (x - rng.uniform(0.25, 0.75)) ** 2
    return (tone[None, None, :] * (sweep * light)[..., None]).astype(np.float32)


def _bg_gradient(rng: np.random.Generator, W: int, H: int, v_h: float) -> np.ndarray:
    wall = np.asarray(_WALL_TONES[int(rng.integers(len(_WALL_TONES)))], np.float32)
    floor = np.asarray(_FLOOR_TONES[int(rng.integers(len(_FLOOR_TONES)))], np.float32)
    y = (np.arange(H, dtype=np.float32) + 0.5)[:, None]
    x = ((np.arange(W, dtype=np.float32) + 0.5) / W)[None, :]
    light = 1.0 - 0.22 * (x - rng.uniform(0.2, 0.8)) ** 2
    wall_img = wall[None, None, :] * ((0.80 + 0.28 * np.clip(1.0 - y / v_h, 0, 1)) * light)[..., None]
    t = np.clip((y - v_h) / max(1.0, H - v_h), 0.0, 1.0)
    floor_img = floor[None, None, :] * ((0.95 - 0.25 * t) * light)[..., None]
    if floor[0] > 0.5 and floor[2] < 0.35:  # wooden boards converging to the vanishing point
        vx = W * (0.5 + rng.uniform(-0.2, 0.2))
        xs = (np.arange(W, dtype=np.float32) + 0.5)[None, :]
        u = (xs - vx) / np.maximum(y - v_h + 40.0, 1.0)
        boards = np.abs(np.mod(u * 9.0, 1.0) - 0.5) < 0.04
        floor_img = floor_img * np.where(boards, 0.8, 1.0)[..., None]
    blend = np.clip((y - (v_h - 1.5)) / 3.0, 0.0, 1.0)[..., None]
    img = wall_img * (1 - blend) + floor_img * blend
    base_band = (y > v_h - 0.018 * H) & (y <= v_h)
    img = np.where(base_band[..., None], img * 0.75, img)
    return img.astype(np.float32)


def _bg_cluttered(rng: np.random.Generator, W: int, H: int, v_h: float, item_colors: list[Any]) -> np.ndarray:
    img = _bg_gradient(rng, W, H, v_h)
    y = (np.arange(H, dtype=np.float32) + 0.5)[:, None]
    x = (np.arange(W, dtype=np.float32) + 0.5)[None, :]
    wall_rows = y < v_h
    if rng.random() < 0.5:  # brick wall
        bh_px, bw_px = H * 0.035, W * 0.11
        row = np.floor(y / bh_px)
        off = np.where(np.mod(row, 2) == 0, 0.0, bw_px / 2)
        bx = np.floor((x + off) / bw_px)
        tint = 0.82 + 0.3 * _hash(bx, row)
        mortar = (np.mod(y, bh_px) < bh_px * 0.12) | (np.mod(x + off, bw_px) < bw_px * 0.04)
        brick = np.asarray((0.60, 0.33, 0.25), np.float32) * tint[..., None]
        brick = np.where(mortar[..., None], np.asarray((0.78, 0.76, 0.72), np.float32), brick)
        img = np.where(wall_rows[..., None], brick, img)
    else:  # damask-like wallpaper
        p = W * 0.09
        motif = np.cos(2 * np.pi * x / p) * np.cos(2 * np.pi * y / p) + 0.5 * np.cos(4 * np.pi * (x + y) / p)
        img = np.where(wall_rows[..., None], img * (0.9 + 0.12 * np.tanh(2 * motif))[..., None], img)
    own = [np.asarray(c, np.float32) for c in item_colors]
    palette = own + [np.asarray(c, np.float32) for c in
                     ((0.85, 0.78, 0.60), (0.35, 0.45, 0.62), (0.75, 0.25, 0.20), (0.92, 0.92, 0.90), (0.30, 0.28, 0.25))]
    # shelving units with boxes, rolls and vases (some in the item's own colors)
    for _ in range(int(rng.integers(1, 3))):
        sx0 = rng.uniform(-0.1, 0.75) * W
        sw = rng.uniform(0.25, 0.45) * W
        top = rng.uniform(0.05, 0.25) * H
        wood = np.asarray((0.42, 0.30, 0.20) if rng.random() < 0.5 else (0.55, 0.56, 0.58), np.float32)
        for px in (sx0, sx0 + sw):
            _bg_rect(img, px - 0.008 * W, top, px + 0.008 * W, v_h + 0.02 * H, wood * 0.9)
        n_boards = int(rng.integers(2, 4))
        for k in range(n_boards):
            by = top + (v_h - top) * (k + 0.3) / n_boards
            _bg_rect(img, sx0, by, sx0 + sw, by + 0.012 * H, wood, shade=0.15)
            cx = sx0 + 0.02 * W
            while cx < sx0 + sw - 0.05 * W:
                bw = rng.uniform(0.04, 0.10) * W
                bh = rng.uniform(0.04, 0.12) * H
                col = palette[int(rng.integers(len(palette)))] * rng.uniform(0.75, 1.05)
                kind = rng.random()
                if kind < 0.6:
                    _bg_rect(img, cx, by - bh, cx + bw, by, col, shade=0.12)
                elif kind < 0.85:
                    _bg_disc(img, cx + bw / 2, by - bw / 2, bw / 2, col)
                else:
                    _bg_rect(img, cx + bw * 0.35, by - bh, cx + bw * 0.65, by, col * 0.9)
                    _bg_disc(img, cx + bw / 2, by - bh, bw * 0.35, palette[0])
                cx += bw + rng.uniform(0.005, 0.03) * W
    # greenery and flower balls standing around (colors similar to the item)
    for _ in range(int(rng.integers(3, 7))):
        cx, cy = rng.uniform(0, W), rng.uniform(0.15 * H, v_h)
        r = rng.uniform(0.03, 0.09) * min(W, H)
        if rng.random() < 0.5:
            cols = [own[int(rng.integers(len(own)))] if own else palette[0], palette[int(rng.integers(len(palette)))]]
            _bg_flower_ball(img, cx, cy, r, cols, salt=float(rng.uniform(0, 100)))
        else:
            g = np.asarray(_GREENS[int(rng.integers(len(_GREENS)))], np.float32)
            for _ in range(40):
                a = rng.uniform(0, 2 * np.pi)
                rr = r * math.sqrt(rng.random())
                _bg_disc(img, cx + rr * math.cos(a), cy + rr * math.sin(a), r * rng.uniform(0.12, 0.25),
                         g * rng.uniform(0.6, 1.2))
    # poles and frames crossing the scene behind the item
    for _ in range(int(rng.integers(1, 4))):
        px = rng.uniform(0, W)
        _bg_rect(img, px - 0.006 * W, rng.uniform(0.0, 0.4) * H, px + 0.006 * W, v_h + 0.03 * H,
                 palette[int(rng.integers(len(palette)))])
    for _ in range(int(rng.integers(1, 3))):
        fx, fy = rng.uniform(0, W), rng.uniform(0.05, 0.5) * H
        fw, fh = rng.uniform(0.1, 0.25) * W, rng.uniform(0.1, 0.25) * H
        col = palette[int(rng.integers(len(palette)))]
        for a0, b0, a1, b1 in ((fx, fy, fx + fw, fy + 0.012 * H), (fx, fy + fh, fx + fw, fy + fh + 0.012 * H),
                               (fx, fy, fx + 0.012 * W, fy + fh), (fx + fw, fy, fx + fw + 0.012 * W, fy + fh + 0.012 * H)):
            _bg_rect(img, a0, b0, a1, b1, col)
    # floor tiles in perspective and boxes standing on the floor
    floor_rows = y >= v_h
    vx = W * rng.uniform(0.3, 0.7)
    u = (x - vx) / np.maximum(y - v_h + 30.0, 1.0)
    depth = 1.0 / np.maximum(y - v_h + 30.0, 1.0)
    lines = (np.abs(np.mod(u * 6.0, 1.0) - 0.5) < 0.03) | (np.abs(np.mod(depth * 900.0, 1.0) - 0.5) < 0.04)
    img = np.where((floor_rows & lines)[..., None], img * 0.78, img)
    for _ in range(int(rng.integers(1, 4))):
        bx0 = rng.uniform(0, W)
        bw = rng.uniform(0.06, 0.15) * W
        bh = rng.uniform(0.05, 0.15) * H
        base = v_h + rng.uniform(0.0, 0.05) * H
        _bg_rect(img, bx0, base - bh, bx0 + bw, base, palette[int(rng.integers(len(palette)))] * 0.9, shade=0.1)
    return np.clip(img, 0.0, 1.2).astype(np.float32)


# --- public API: items --------------------------------------------------------------------------
def synth_item(
    kind: str = "arch",
    size: int | tuple[int, int] = 768,
    seed: int = 0,
    background: str = "plain",
    *,
    return_info: bool = False,
) -> tuple[np.ndarray, np.ndarray] | tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Render a photographed decor item with its ground-truth alpha.

    :param kind: ``arch`` (floral arch with a real opening), ``flower_stand`` (thin stem + bouquet),
        ``centerpiece`` (low arrangement on a compote, some seeds with candles), ``backdrop_panel`` (framed
        panel with florals; rectangular, arched or with a moon-gate hole) or ``chair`` (chiavari chair with
        see-through spindles).
    :param size: image side (square) or ``(width, height)``; ≥ 64.
    :param background: ``plain`` (studio sweep), ``gradient`` (wall + floor) or ``cluttered`` (shelves,
        boxes, greenery and flowers in the item's own colors, poles and frames crossing behind the item).
    :returns: ``(rgb, alpha)`` — ``rgb`` HxWx3 uint8, ``alpha`` HxW uint8 0/255 (255 where the item
        covers ≥ 50 % of the pixel, computed from 2×2 supersampled geometry; openings are 0). With
        ``return_info=True`` a third element: ``{kind, category, background, seed, size, bbox (normalized
        [x, y, w, h]), bbox_px, pixels_per_meter, floor_v, real_size {width_m, height_m, depth_m},
        colors [{name, hex, role}], flower_types, materials, style, has_hole}``. Deterministic per
        ``(kind, size, seed, background)``; the item itself does not depend on the background.
    """
    if kind not in _ITEM_BUILDERS:
        raise ValueError(f"kind must be one of {', '.join(ITEM_KINDS)}")
    if background not in ITEM_BACKGROUNDS:
        raise ValueError(f"background must be one of {', '.join(ITEM_BACKGROUNDS)}")
    if isinstance(size, (tuple, list)):
        width, height = (int(v) for v in size)
    else:
        width = height = int(size)
    if width < 64 or height < 64:
        raise ValueError("size must be ≥ 64 pixels")
    rgb, alpha, info = _render_item(kind, width, height, int(seed), background)
    if return_info:
        return rgb.copy(), alpha.copy(), copy.deepcopy(info)
    return rgb.copy(), alpha.copy()


@lru_cache(maxsize=8)
def _render_item_layer(kind: str, width: int, height: int, seed: int) -> tuple[np.ndarray, np.ndarray, dict[str, Any], float, float, float]:
    """The item alone: ``(color, coverage, params, ppm, v_floor, ext_h)`` (independent of the background)."""
    rng = np.random.default_rng([seed, _ITEM_SALT[kind]])
    params, draw = _ITEM_BUILDERS[kind](rng)
    ext_w = params["x_max"] - params["x_min"]
    ext_h = params["y_max"]
    v_floor = height * (rng.uniform(0.66, 0.76) if kind == "centerpiece" else rng.uniform(0.88, 0.93))
    fill = rng.uniform(0.70, 0.84)
    ppm = min(fill * width / ext_w, (v_floor - 0.05 * height) / ext_h)
    u0 = width / 2 - (params["x_min"] + params["x_max"]) / 2 * ppm + rng.uniform(-0.04, 0.04) * width
    u0 = float(np.clip(u0, -params["x_min"] * ppm + 0.02 * width, width * 0.98 - params["x_max"] * ppm))
    cv = _ItemCanvas(width, height, ppm, u0, v_floor)
    draw(cv, rng)
    item_rgb, cov = cv.resolve()
    item_rgb.setflags(write=False)
    cov.setflags(write=False)
    return item_rgb, cov, params, float(ppm), float(v_floor), float(ext_h)


@lru_cache(maxsize=16)
def _render_item(kind: str, width: int, height: int, seed: int, background: str) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    item_rgb, cov, params, ppm, v_floor, ext_h = _render_item_layer(kind, width, height, seed)
    bg_rng = np.random.default_rng([seed, _ITEM_SALT[kind], _BG_SALT[background]])
    v_h = v_floor - height * bg_rng.uniform(0.05, 0.12)
    item_colors = [tuple(int(c["hex"][i:i + 2], 16) / 255.0 for i in (1, 3, 5)) for c in params["colors"]]
    if background == "plain":
        bg = _bg_plain(bg_rng, width, height, v_floor)
    elif background == "gradient":
        bg = _bg_gradient(bg_rng, width, height, v_h)
    else:
        bg = _bg_cluttered(bg_rng, width, height, v_h, item_colors)
    # shadows of the item on its surroundings (part of the background: alpha stays 0 there)
    dx, dy = int(round(0.03 * width)), int(round(0.012 * height))
    drop = np.zeros_like(cov)
    drop[dy:, dx:] = cov[: height - dy, : width - dx]
    drop = cv2.GaussianBlur(drop, (0, 0), 0.012 * width)
    rows = (np.arange(height, dtype=np.float32) + 0.5)[:, None]
    foot = cov * ((rows >= v_floor - 0.05 * ext_h * ppm) & (rows <= v_floor + 2))
    contact = cv2.GaussianBlur(foot, (0, 0), 0.01 * width + 2.0, sigmaY=0.004 * height + 1.0)
    contact = cv2.GaussianBlur(np.roll(contact, int(0.006 * height), axis=0), (0, 0), 2.0)
    shade = (1.0 - (0.18 if background != "cluttered" else 0.12) * np.clip(drop * 1.4, 0, 1)
             - 0.45 * np.clip(contact * 2.5, 0, 1) * (rows >= v_floor - 0.03 * height))
    bg = bg * shade[..., None]
    c = cov[..., None]
    img = item_rgb * c + bg * (1.0 - c)
    # camera: vignetting, white balance, highlight roll-off, slight optical blur, sensor noise
    ys = ((np.arange(height, dtype=np.float32) + 0.5 - height / 2) / (height / 2)) ** 2
    xs = ((np.arange(width, dtype=np.float32) + 0.5 - width / 2) / (width / 2)) ** 2
    img = img * (1.0 - 0.12 * (ys[:, None] + xs[None, :]))[..., None]
    warm = bg_rng.uniform(-1.0, 1.0)
    img = img * np.asarray((1.0 + 0.03 * warm, 1.0, 1.0 - 0.04 * warm), np.float32)
    img = np.clip(img, 0.0, 1.25)
    img = img / (1.0 + 0.25 * np.maximum(img - 0.9, 0.0))
    img = cv2.GaussianBlur(img.astype(np.float32), (0, 0), 0.55)
    img = img + bg_rng.normal(0.0, 0.008, img.shape).astype(np.float32)
    rgb = np.clip(np.floor(img * 255.0 + 0.5), 0, 255).astype(np.uint8)
    alpha = np.where(cov >= 0.5, np.uint8(255), np.uint8(0))

    ys_, xs_ = np.nonzero(alpha)
    x0, x1, y0, y1 = int(xs_.min()), int(xs_.max()) + 1, int(ys_.min()), int(ys_.max()) + 1
    info = {
        "kind": kind,
        "category": ITEM_CATEGORY[kind],
        "background": background,
        "seed": seed,
        "size": [width, height],
        "bbox": [x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height],
        "bbox_px": [x0, y0, x1 - x0, y1 - y0],
        "pixels_per_meter": float(ppm),
        "floor_v": float(v_floor / height),
        "real_size": {
            "width_m": round((x1 - x0) / ppm, 3),
            "height_m": round((v_floor - y0) / ppm, 3),
            "depth_m": float(params["depth_m"]),
        },
        "colors": params["colors"],
        "flower_types": params["flower_types"],
        "materials": params["materials"],
        "style": params["style"],
        "has_hole": bool(params["has_hole"]),
    }
    rgb.setflags(write=False)
    alpha.setflags(write=False)
    return rgb, alpha, info


# =============================================================================================
# CLI: python tests/synth.py <outdir> [--seeds N] [--size W H] [--item-size S]
# =============================================================================================
_OVERLAY_COLORS = {
    "ceiling": (200, 200, 255), "wall": (255, 200, 120), "floor": (120, 120, 120), "carpet": (200, 40, 40),
    "aisle": (255, 255, 255), "stage": (0, 200, 0), "backdrop": (255, 0, 255), "pelaminan": (255, 128, 0),
    "pillar": (0, 255, 255), "window": (0, 0, 255), "door": (128, 64, 0), "table": (255, 255, 0),
    "chair": (0, 128, 255), "other": (40, 160, 40),
}


def _write_png(path: Path, rgb: np.ndarray) -> None:
    ok, buf = cv2.imencode(".png", cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2BGR))
    if not ok:  # pragma: no cover
        raise RuntimeError(f"cannot encode {path}")
    path.write_bytes(buf.tobytes())  # (cv2.imwrite cannot handle '&' / non-ASCII paths on Windows)


def _mask_overlay(rgb: np.ndarray, masks: dict[str, np.ndarray]) -> np.ndarray:
    out = rgb.astype(np.float32) * 0.35
    for name, m in masks.items():
        out[m > 0] += np.asarray(_OVERLAY_COLORS.get(name, (255, 255, 255)), np.float32) * 0.65
    edges = np.zeros(rgb.shape[:2], bool)
    for m in masks.values():
        edges |= cv2.morphologyEx(m, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    out[edges] = (0, 0, 0)
    return np.clip(out, 0, 255).astype(np.uint8)


def _alpha_preview(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """The cut-out over a checkerboard (holes show the checkerboard) next to the alpha matte."""
    h, w = alpha.shape
    yy, xx = np.mgrid[0:h, 0:w]
    checker = np.where(((yy // 16) + (xx // 16)) % 2 == 0, 205, 150).astype(np.uint8)
    board = np.repeat(checker[..., None], 3, axis=2)
    a = (alpha > 0)[..., None]
    cut = np.where(a, rgb, board)
    matte = np.repeat(alpha[..., None], 3, axis=2)
    return np.concatenate([cut, matte], axis=1)


def main(argv: list[str] | None = None) -> int:
    """Write venue samples (+ mask overlays) and item samples (+ alpha previews) to ``outdir``."""
    import argparse
    import time

    parser = argparse.ArgumentParser(description="Render deterministic synthetic test images.")
    parser.add_argument("outdir", type=Path)
    parser.add_argument("--seeds", type=int, default=2, help="seeds per venue variant / item kind (default 2)")
    parser.add_argument("--size", type=int, nargs=2, default=(1280, 960), metavar=("W", "H"))
    parser.add_argument("--item-size", type=int, default=768)
    args = parser.parse_args(argv)
    out: Path = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    width, height = args.size
    for variant in ("ballroom", "garden"):
        for seed in range(args.seeds):
            t = time.perf_counter()
            rgb, masks, info = synth_venue(width, height, seed=seed, variant=variant, return_camera=True)
            _write_png(out / f"venue_{variant}_{seed}.png", rgb)
            _write_png(out / f"venue_{variant}_{seed}_masks.png", _mask_overlay(rgb, masks))
            gt = info["gt"]
            print(f"venue {variant} seed={seed}: {time.perf_counter() - t:.2f}s  labels={sorted(masks)}  "
                  f"aisle={gt['aisle']['length_m']:.2f}x{gt['aisle']['width_m']:.2f} m  "
                  f"stage={gt['stage']['width_m']:.2f}x{gt['stage']['depth_m']:.2f} m")
    for kind in ITEM_KINDS:
        for seed in range(args.seeds):
            for background in ITEM_BACKGROUNDS:
                t = time.perf_counter()
                rgb, alpha, info = synth_item(kind, args.item_size, seed=seed, background=background, return_info=True)
                _write_png(out / f"item_{kind}_{seed}_{background}.png", rgb)
                _write_png(out / f"item_{kind}_{seed}_{background}_alpha.png", _alpha_preview(rgb, alpha))
                size = info["real_size"]
                print(f"item {kind} seed={seed} {background}: {time.perf_counter() - t:.2f}s  "
                      f"{size['width_m']:.2f}x{size['height_m']:.2f} m  {info['style']}  "
                      f"coverage={np.count_nonzero(alpha) / alpha.size:.3f}")
    print(f"wrote samples to {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
