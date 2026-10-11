"""Vanishing point, horizon and box-room layout of a venue photo (heuristic segmentation, step 1).

Vanishing point
---------------
Line segments come from OpenCV's LSD detector (``cv2.createLineSegmentDetector``; Hough on Canny edges
when LSD is unavailable). Near-horizontal and near-vertical segments are dropped (they belong to vanishing
points at infinity for a level camera); a length-weighted RANSAC over pairwise intersections finds the point
most segments converge to (angular tolerance 1.5°), refined by weighted least squares on the inliers. For a
level camera the horizon is the vanishing point's row (fallback: the image centre, ``horizon_v = 0.5``).

Box layout
----------
Event rooms are boxes seen in (roughly) one-point perspective: the side-wall/ceiling and side-wall/floor
edges are lines through the vanishing point ``(u0, v0)`` and the back wall is a fronto-parallel rectangle
whose corners lie on those lines. With the vanishing point fixed the layout has five parameters::

    t          back-wall top row
    θcl, θcr   angles of the left/right ceiling edges (image angles, y down: 180° = left, 270° = up)
    θfl, θfr   angles of the left/right floor edges (90° = down)

    ceiling = {θcl < angle(p) < θcr} ∩ {y < t}
    floor   = {θfr < angle(p) < θfl} ∩ {y > back-wall bottom line}
    walls   = everything else (left wall x < x_l, back wall, right wall x > x_r)

The parameters maximise summed colour log-likelihood ratios (smoothed 3-D OKLab histograms):
``ceiling vs. rest of the upper half`` and ``floor vs. walls``. Both sums are evaluated for *all* parameter
values at once with cumulative histograms over (row × angle bin), so the global optimum is exact and cheap.
Three EM rounds re-estimate the colour models from the fitted regions. The fit runs on a ≤ 160 px copy.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any

import cv2
import numpy as np

from app.ai.segmentation.common import WorkImage, cell_index, clamp, llr_table

__all__ = [
    "BoxLayout",
    "HorizonEstimate",
    "LayoutFit",
    "VanishingPoint",
    "detect_line_segments",
    "estimate_horizon",
    "estimate_vanishing_point",
    "fit_box_layout",
]

_BIN = 0.25  # degrees per angle bin
_NB = int(360 / _BIN)
_TINY_MAX_SIDE = 160


# ---------------------------------------------------------------------------------------------
# line segments & vanishing point
# ---------------------------------------------------------------------------------------------
def detect_line_segments(gray: np.ndarray) -> np.ndarray:
    """``(N, 4)`` float32 segments ``x1, y1, x2, y2`` in continuous pixel coordinates (centre = +0.5)."""
    g = np.ascontiguousarray(gray)
    if g.ndim != 2 or min(g.shape) < 8:
        return np.zeros((0, 4), np.float32)
    lines = None
    try:
        lsd = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
        lines = lsd.detect(g)[0]
    except Exception:  # noqa: BLE001 - LSD missing in some OpenCV builds: Hough fallback
        lines = None
        edges = cv2.Canny(g, 50, 150)
        hough = cv2.HoughLinesP(edges, 1, np.pi / 360, 40, minLineLength=max(12, g.shape[1] // 40), maxLineGap=4)
        if hough is not None:
            lines = hough.astype(np.float32)
    if lines is None or len(lines) == 0:
        return np.zeros((0, 4), np.float32)
    return lines.reshape(-1, 4).astype(np.float32) + 0.5


@dataclass(frozen=True)
class VanishingPoint:
    x: float
    y: float
    support: float  # inlier length / total length of the candidate segments
    inliers: int


def estimate_vanishing_point(lines: np.ndarray, width: int, height: int, *, iterations: int = 500,
                             seed: int = 0) -> VanishingPoint | None:
    """Dominant finite vanishing point of non-horizontal, non-vertical segments (``None`` if too few)."""
    if lines is None or len(lines) < 4:
        return None
    x1, y1, x2, y2 = (lines[:, i].astype(np.float64) for i in range(4))
    dx, dy = x2 - x1, y2 - y1
    length = np.hypot(dx, dy)
    ang = np.degrees(np.arctan2(dy, dx)) % 180.0
    keep = (length > 0.02 * math.hypot(width, height)) & (np.minimum(ang, 180.0 - ang) > 6.0) & (np.abs(ang - 90.0) > 6.0)
    if int(keep.sum()) < 4:
        return None
    x1, y1, x2, y2, dx, dy, length = (a[keep] for a in (x1, y1, x2, y2, dx, dy, length))
    n = int(length.size)
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    hom = np.cross(np.stack([x1, y1, np.ones(n)], 1), np.stack([x2, y2, np.ones(n)], 1))
    rng = np.random.default_rng(seed)
    prob = length / length.sum()
    cos_tol = math.cos(math.radians(1.5))
    best_inl, best_score = None, -1.0
    for _ in range(iterations):
        i, j = rng.choice(n, 2, replace=False, p=prob)
        v = np.cross(hom[i], hom[j])
        if abs(v[2]) < 1e-9:
            continue
        vx, vy = v[0] / v[2], v[1] / v[2]
        if not (-0.25 * width < vx < 1.25 * width and -0.25 * height < vy < 1.25 * height):
            continue
        tx, ty = vx - mx, vy - my
        cosang = np.abs(dx * tx + dy * ty) / (length * np.hypot(tx, ty) + 1e-9)
        inl = cosang > cos_tol
        score = float((length * inl).sum())
        if score > best_score:
            best_score, best_inl = score, inl
    if best_inl is None or int(best_inl.sum()) < 4:
        return None
    A = hom[best_inl][:, :2]
    b = -hom[best_inl][:, 2]
    norm = np.hypot(A[:, 0], A[:, 1])
    w = np.sqrt(length[best_inl])
    sol, *_ = np.linalg.lstsq(A / norm[:, None] * w[:, None], b / norm * w, rcond=None)
    vx, vy = float(sol[0]), float(sol[1])
    if not (math.isfinite(vx) and math.isfinite(vy)):
        return None
    return VanishingPoint(vx, vy, best_score / float(length.sum()), int(best_inl.sum()))


@dataclass(frozen=True)
class HorizonEstimate:
    """``horizon_v`` = horizon row / image height (camera §4.5); ``confidence`` 0..1."""

    horizon_v: float
    confidence: float
    vanishing_point: tuple[float, float] | None  # normalized (u, v)


def horizon_from_vp(vp: VanishingPoint | None, width: int, height: int) -> HorizonEstimate:
    if vp is None:
        return HorizonEstimate(0.5, 0.0, None)
    hv = vp.y / float(height)
    if not -0.5 <= hv <= 1.5:
        return HorizonEstimate(0.5, 0.0, None)
    conf = clamp(0.25 + 0.6 * vp.support + 0.01 * min(vp.inliers, 15), 0.0, 0.95)
    return HorizonEstimate(round(hv, 5), round(conf, 3), (round(vp.x / width, 5), round(vp.y / height, 5)))


def estimate_horizon(image: Any) -> HorizonEstimate:
    """Horizon of a (level) photo from its dominant vanishing point; ``0.5`` with confidence 0 otherwise."""
    from app.ai.segmentation.common import prepare_work_image

    work = prepare_work_image(image)
    vp = estimate_vanishing_point(detect_line_segments(work.gray), work.width, work.height)
    return horizon_from_vp(vp, work.width, work.height)


# ---------------------------------------------------------------------------------------------
# box layout
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class BoxLayout:
    """Box-room layout in the coordinates of an image of ``width × height`` (see the module docstring)."""

    width: int
    height: int
    u0: float
    v0: float
    t: float
    tcl: float
    tcr: float
    tfl: float
    tfr: float

    # -- derived geometry -------------------------------------------------------------------
    @property
    def x_left(self) -> float:
        return self.u0 + (self.t - self.v0) / math.tan(math.radians(self.tcl))

    @property
    def x_right(self) -> float:
        return self.u0 + (self.t - self.v0) / math.tan(math.radians(self.tcr))

    @property
    def y_bottom_left(self) -> float:
        return self.v0 + (self.x_left - self.u0) * math.tan(math.radians(self.tfl))

    @property
    def y_bottom_right(self) -> float:
        return self.v0 + (self.x_right - self.u0) * math.tan(math.radians(self.tfr))

    def back_bottom_row(self, x: Any) -> Any:
        """Row of the back wall's bottom edge at column(s) *x* (a line between the bottom corners)."""
        xl, xr = self.x_left, self.x_right
        ybl, ybr = self.y_bottom_left, self.y_bottom_right
        if abs(xr - xl) < 1e-6:
            return np.full_like(np.asarray(x, np.float64), ybl) if np.ndim(x) else ybl
        return ybl + (np.asarray(x, np.float64) - xl) * (ybr - ybl) / (xr - xl)

    def ceiling_row(self, x: Any) -> Any:
        """Lowest ceiling row at column(s) *x* (the ceiling boundary)."""
        xs = np.asarray(x, np.float64)
        left = self.v0 + (xs - self.u0) * math.tan(math.radians(self.tcl))
        right = self.v0 + (xs - self.u0) * math.tan(math.radians(self.tcr))
        out = np.minimum(self.t, np.where(xs < self.u0, left, right))
        return float(out) if np.ndim(x) == 0 else out

    def scaled(self, width: int, height: int) -> BoxLayout:
        """The same layout for a resized copy of the image."""
        sx, sy = width / float(self.width), height / float(self.height)
        if abs(sx - sy) > 0.02 * max(sx, sy):
            raise ValueError("aspect ratio differs")
        return replace(self, width=width, height=height, u0=self.u0 * sx, v0=self.v0 * sy, t=self.t * sy)

    def labels(self) -> np.ndarray:
        """``HxW`` int map: 0 ceiling, 1 left wall, 2 back wall, 3 right wall, 4 floor."""
        H, W = self.height, self.width
        ys, xs = np.mgrid[0:H, 0:W].astype(np.float64)
        X, Y = xs + 0.5, ys + 0.5
        ang = (np.degrees(np.arctan2(Y - self.v0, X - self.u0)) + 360.0) % 360.0
        ceiling = (ang > self.tcl) & (ang < self.tcr) & (Y < self.t)
        floor = (ang > self.tfr) & (ang < self.tfl) & (Y > self.back_bottom_row(X))
        lab = np.full((H, W), 2, np.int8)
        lab[X < self.x_left] = 1
        lab[X > self.x_right] = 3
        lab[ceiling] = 0
        lab[floor] = 4
        return lab

    def to_dict(self) -> dict[str, float]:
        return {
            "vp": [round(self.u0 / self.width, 5), round(self.v0 / self.height, 5)],
            "back_wall": [round(self.x_left / self.width, 4), round(self.t / self.height, 4),
                          round(self.x_right / self.width, 4),
                          round(float(self.back_bottom_row(self.u0)) / self.height, 4)],
            "angles": [round(self.tcl, 2), round(self.tcr, 2), round(self.tfl, 2), round(self.tfr, 2)],
        }


@dataclass
class LayoutFit:
    """Fitted layout (work resolution) and the colour models of the final EM round (per-cell LLR tables)."""

    layout: BoxLayout
    ceiling_llr: np.ndarray
    floor_llr: np.ndarray
    wall_llr: np.ndarray
    agreement: float  # fraction of pixels whose colour evidence agrees with the layout region
    meta: dict[str, Any] = field(default_factory=dict)


class _Grid:
    def __init__(self, H: int, W: int, u0: float, v0: float) -> None:
        ys, xs = np.mgrid[0:H, 0:W].astype(np.float64)
        self.X = xs + 0.5
        self.Y = ys + 0.5
        self.H, self.W, self.u0, self.v0 = H, W, u0, v0
        self.ang = (np.degrees(np.arctan2(self.Y - v0, self.X - u0)) + 360.0) % 360.0
        self.abin = np.minimum((self.ang / _BIN).astype(np.int64), _NB - 1)
        self.row = ys.astype(np.int64)


def _fit_ceiling(g: _Grid, Lc: np.ndarray) -> tuple[float, float, float]:
    H = g.H
    up = g.Y < g.v0
    left, right = up & (g.X < g.u0), up & (g.X >= g.u0)
    HL = np.zeros((H, _NB))
    HR = np.zeros((H, _NB))
    np.add.at(HL, (g.row[left], g.abin[left]), Lc[left])
    np.add.at(HR, (g.row[right], g.abin[right]), Lc[right])
    # CL[t, a] = sum over rows < t and bins >= a; CR[t, a] = rows < t and bins < a
    CL = np.zeros((H + 1, _NB + 1))
    CR = np.zeros((H + 1, _NB + 1))
    CL[1:, :_NB] = np.cumsum(np.cumsum(HL[:, ::-1], axis=1)[:, ::-1], axis=0)
    CR[1:, 1:] = np.cumsum(np.cumsum(HR, axis=1), axis=0)
    lo_l, hi_l = int(180.5 / _BIN), int(269.5 / _BIN)
    lo_r, hi_r = int(270.5 / _BIN), int(359.5 / _BIN)
    t_max = max(2, int(math.floor(g.v0)))
    rows = np.arange(1, t_max)
    if rows.size == 0:
        return max(1.0, g.v0 / 2.0), 225.0, 315.0
    al = lo_l + np.argmax(CL[rows, lo_l:hi_l], axis=1)
    ar = lo_r + np.argmax(CR[rows, lo_r:hi_r], axis=1)
    score = CL[rows, al] + CR[rows, ar]
    j = int(np.argmax(score))
    return float(rows[j]), float(al[j] * _BIN), float(ar[j] * _BIN)


def _fit_floor_side(g: _Grid, Lf: np.ndarray, xc: float, side: str) -> float:
    H = g.H
    low = g.Y > g.v0
    if side == "L":
        half = low & (g.X < g.u0)
        A, B = half & (g.X < xc), half & (g.X >= xc)
        lo, hi = int(90.5 / _BIN), int(179.5 / _BIN)
    else:
        half = low & (g.X >= g.u0)
        A, B = half & (g.X > xc), half & (g.X <= xc)
        lo, hi = int(0.5 / _BIN), int(89.5 / _BIN)
    hA = np.bincount(g.abin[A], weights=Lf[A], minlength=_NB)
    if side == "L":
        cumA = np.concatenate([[0.0], np.cumsum(hA)])
    else:
        cumA = np.concatenate([np.cumsum(hA[::-1])[::-1], [0.0]])
    hB = np.bincount(g.row[B], weights=Lf[B], minlength=H)
    RB = np.concatenate([np.cumsum(hB[::-1])[::-1], [0.0]])
    a = np.arange(lo, hi)
    th = a * _BIN
    with np.errstate(over="ignore", invalid="ignore"):
        yb = g.v0 + (xc - g.u0) * np.tan(np.radians(th))
    yb = np.nan_to_num(yb, nan=float(H), posinf=float(H), neginf=0.0)
    r = np.clip(np.ceil(yb - 0.5), 0, H).astype(np.int64)
    score = cumA[a] + RB[r]
    return float(th[int(np.argmax(score))])


def _erode(mask: np.ndarray, k: int = 5) -> np.ndarray:
    if min(mask.shape) <= k:
        return mask.astype(bool)
    return cv2.erode(mask.astype(np.uint8), np.ones((k, k), np.uint8)) > 0


def fit_box_layout(work: WorkImage, vp: VanishingPoint | None, *, rounds: int = 3) -> LayoutFit:
    """Fit the box layout to *work* (see the module docstring). Never raises for valid images."""
    H, W = work.height, work.width
    if vp is not None and 0.0 <= vp.x <= W:
        u0, v0 = vp.x, vp.y
    else:
        u0, v0 = W / 2.0, vp.y if vp is not None else H / 2.0
    v0 = clamp(v0, 0.08 * H, 0.92 * H)
    u0 = clamp(u0, 0.05 * W, 0.95 * W)
    # tiny copy for the fit
    ts = min(1.0, _TINY_MAX_SIDE / float(max(H, W)))
    if min(H, W) * ts < 16:
        ts = min(1.0, 16.0 / float(min(H, W)))
    Wt, Ht = max(1, round(W * ts)), max(1, round(H * ts))
    if (Wt, Ht) != (W, H):
        from app.imaging.color import srgb_to_oklab

        tiny = cv2.resize(cv2.GaussianBlur(work.rgb, (0, 0), 1.5), (Wt, Ht), interpolation=cv2.INTER_AREA)
        lab = srgb_to_oklab(tiny.astype(np.float32) / 255.0)
    else:
        lab = work.lab
    sx, sy = Wt / float(W), Ht / float(H)
    g = _Grid(Ht, Wt, u0 * sx, v0 * sy)
    cells = cell_index(lab)
    up = g.Y < g.v0
    top_band = g.Y < 0.08 * Ht
    pos_c, neg_c = top_band, up & ~top_band
    pos_f = g.Y > 0.9 * Ht
    neg_f: np.ndarray | None = None
    params = (max(1.0, g.v0 * 0.55), 215.0, 325.0, 150.0, 30.0)
    tc = tf = tw = np.zeros(1)
    lab_map = None
    for _ in range(max(1, rounds)):
        tc = llr_table(cells, pos_c, neg_c)
        Lc = tc[cells]
        t, tcl, tcr = _fit_ceiling(g, Lc)
        ceiling = (g.ang > tcl) & (g.ang < tcr) & (g.Y < t)
        if neg_f is None:
            neg_f = _erode(up & ~ceiling & (g.Y > t + 1) & (g.Y < g.v0 - 1))
            if neg_f.sum() < 20:
                neg_f = ~pos_f
        tf = llr_table(cells, pos_f, neg_f)
        Lf = tf[cells]
        probe = BoxLayout(Wt, Ht, g.u0, g.v0, t, tcl, tcr, 150.0, 30.0)
        tfl = _fit_floor_side(g, Lf, probe.x_left, "L")
        tfr = _fit_floor_side(g, Lf, probe.x_right, "R")
        params = (t, tcl, tcr, tfl, tfr)
        lay_t = BoxLayout(Wt, Ht, g.u0, g.v0, *params)
        lab_map = lay_t.labels()
        walls = _erode((lab_map >= 1) & (lab_map <= 3))
        ceil_e, floor_e = _erode(lab_map == 0), _erode(lab_map == 4)
        tw = llr_table(cells, walls, ceil_e | floor_e) if walls.any() else np.zeros_like(tc)
        if ceil_e.sum() < 10 or floor_e.sum() < 10 or walls.sum() < 10:
            break
        pos_c, neg_c = ceil_e, walls & up
        pos_f, neg_f = floor_e, walls
    t, tcl, tcr, tfl, tfr = params
    layout = BoxLayout(W, H, u0, v0, t / sy, tcl, tcr, tfl, tfr)
    agreement = 0.0
    if lab_map is not None:
        Lc, Lf = tc[cells], tf[cells]
        agree = ((lab_map == 0) & (Lc > 0)) | ((lab_map == 4) & (Lf > 0)) | (
            (lab_map >= 1) & (lab_map <= 3) & (Lc <= 0) & (Lf <= 0))
        agreement = float(agree.mean())
    return LayoutFit(layout=layout, ceiling_llr=tc, floor_llr=tf, wall_llr=tw, agreement=round(agreement, 4),
                     meta={"vanishing_point": None if vp is None else [vp.x, vp.y, vp.support, vp.inliers]})
