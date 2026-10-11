"""Procedural floristry: arrangements, garlands, flower stands, floral arches, centerpieces, flower walls.

Sizes are given in pixels by the caller (derived from the ground-plane camera: one blossom ≈ 0.1 m).
Every function draws through :class:`~app.ai.edit.compositor.canvas.Canvas` and marks its pixels as an
object footprint. Randomness comes only from the ``rng`` argument (deterministic per seed).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence

import cv2
import numpy as np

from app.ai.edit.common import FlowerSpec, hex_to_rgb01
from app.ai.edit.compositor.canvas import Canvas, smoothstep
from app.ai.edit.compositor.sprites import STYLE_OF, bloom, bucket, leaf, stamp

__all__ = [
    "FlowerPicker",
    "arrangement",
    "centerpiece",
    "contact_shadow",
    "fill_mask",
    "floral_arch",
    "flower_stand",
    "garland",
    "metal_ellipse",
    "metal_rod",
    "thick_polyline",
]

_GREENS = ("#4E7A45", "#3F6B3A", "#6B8F5E", "#56794A")


class FlowerPicker:
    """Weighted random choice of :class:`FlowerSpec` (plus sprite style/variant) for one arrangement."""

    def __init__(self, specs: Sequence[FlowerSpec], rng: np.random.Generator) -> None:
        specs = [s for s in specs if s.weight > 0] or [FlowerSpec("rose", "#F4F1EA", 1.0)]
        self.specs = list(specs)
        w = np.array([s.weight for s in self.specs], dtype=np.float64)
        self.p = w / w.sum()
        self._cum = [float(c) for c in np.cumsum(self.p)]
        self.rng = rng

    def pick(self) -> FlowerSpec:
        r = float(self.rng.random())
        return self.specs[min(len(self.specs) - 1, bisect.bisect_right(self._cum, r))]

    def sprite(self, spec: FlowerSpec, size: float) -> tuple[np.ndarray, np.ndarray]:
        style = STYLE_OF.get(spec.type, "rose")
        return bloom(style, bucket(size), spec.hex, int(self.rng.integers(0, 3)))


def _greens(base: str) -> list[str]:
    return [base] + [g for g in _GREENS if g != base][:2]


def _leaf_at(cv: Canvas, x: float, y: float, angle: float, length: float, green: str, rng: np.random.Generator,
             obj: bool = True) -> None:
    idx = int(round(angle / (2 * math.pi) * 24)) % 24
    sprite = leaf(bucket(2.0 * length), green, idx, int(rng.integers(0, 3)))
    stamp(cv, sprite, x, y, tint=float(rng.uniform(0.85, 1.08)), obj=obj)


def contact_shadow(cv: Canvas, cx: float, cy: float, rx: float, ry: float, strength: float = 0.45) -> None:
    """Soft elliptical darkening on the floor below an object."""
    rx = max(2.0, rx)
    ry = max(1.0, ry)
    w = int(math.ceil(rx * 3.2))
    h = int(math.ceil(ry * 4.0))
    x0 = int(round(cx - w / 2))
    y0 = int(round(cy - h / 2))
    xs = (np.arange(w, dtype=np.float32) + x0 + 0.5 - cx) / rx
    ys = (np.arange(h, dtype=np.float32) + y0 + 0.5 - cy) / ry
    g = np.exp(-1.6 * (xs[None, :] ** 2 + ys[:, None] ** 2)).astype(np.float32)
    cv.multiply(x0, y0, np.full(3, 1.0 - strength, np.float32), g, obj=True)


def metal_rod(cv: Canvas, x: float, y0: float, y1: float, width: float, metal_hex: str, *, obj: bool = True) -> None:
    """A vertical metal rod/pole (cylindrical shading with a specular stripe) from row ``y0`` to ``y1``."""
    width = max(1.2, float(width))
    xa = int(math.floor(x - width / 2.0 - 1))
    xb = int(math.ceil(x + width / 2.0 + 1))
    ya, yb = int(math.floor(min(y0, y1))), int(math.ceil(max(y0, y1)))
    if yb <= ya or xb <= xa:
        return
    cols = np.arange(xa, xb, dtype=np.float32) + 0.5
    t = (cols - x) / (width / 2.0)
    cover = np.clip(1.0 - (np.abs(t) - 1.0) * (width / 2.0), 0.0, 1.0)  # 1-px anti-aliased edges
    shade = 0.5 + 0.5 * np.sqrt(np.clip(1.0 - t * t, 0.0, 1.0))
    spec = np.exp(-(((t + 0.35) / 0.2) ** 2))
    metal = hex_to_rgb01(metal_hex)
    col = metal[None, :] * shade[:, None] + (1.0 - metal[None, :]) * spec[:, None] * 0.55
    rgb = np.broadcast_to(col[None, :, :], (yb - ya, xb - xa, 3))
    alpha = np.broadcast_to(cover[None, :], (yb - ya, xb - xa)).astype(np.float32)
    cv.blend(xa, ya, rgb, alpha, obj=obj)


def metal_ellipse(cv: Canvas, cx: float, cy: float, rx: float, ry: float, metal_hex: str, *, obj: bool = True) -> None:
    rx = max(1.0, rx)
    ry = max(0.8, ry)
    x0 = int(math.floor(cx - rx - 1))
    y0 = int(math.floor(cy - ry - 1))
    w = int(math.ceil(2 * rx + 3))
    h = int(math.ceil(2 * ry + 3))
    xs = (np.arange(w, dtype=np.float32) + x0 + 0.5 - cx) / rx
    ys = (np.arange(h, dtype=np.float32) + y0 + 0.5 - cy) / ry
    d = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2)
    alpha = smoothstep(1.0 + 1.0 / max(rx, 1.0), 1.0 - 1.0 / max(rx, 1.0), d)
    shade = 0.62 + 0.38 * (1.0 - ys[:, None]) * 0.5 + 0.12 * np.exp(-(((xs[None, :] + 0.4) / 0.25) ** 2))
    metal = hex_to_rgb01(metal_hex)
    rgb = np.clip(metal[None, None, :] * shade[..., None], 0.0, 1.0)
    cv.blend(x0, y0, rgb, alpha, obj=obj)


def thick_polyline(cv: Canvas, pts: np.ndarray, width: float, color_hex: str, *, shade: bool = True,
                   obj: bool = True) -> None:
    """Anti-aliased thick polyline (arch frames, easel legs) with a soft cylindrical highlight."""
    pts = np.asarray(pts, dtype=np.float32)
    if len(pts) < 2:
        return
    pad = int(math.ceil(width)) + 3
    x0 = int(math.floor(pts[:, 0].min())) - pad
    y0 = int(math.floor(pts[:, 1].min())) - pad
    x1 = int(math.ceil(pts[:, 0].max())) + pad
    y1 = int(math.ceil(pts[:, 1].max())) + pad
    ss = 4
    w, h = (x1 - x0) * ss, (y1 - y0) * ss
    if w <= 0 or h <= 0 or w * h > 40_000_000:
        return
    canvas = np.zeros((h, w), np.uint8)
    p = np.round((pts - np.array([x0, y0], np.float32)) * ss * 16).astype(np.int32).reshape(-1, 1, 2)
    cv2.polylines(canvas, [p], False, 255, thickness=max(1, int(round(width * ss))), lineType=cv2.LINE_AA, shift=4)
    alpha = cv2.resize(canvas.astype(np.float32) / 255.0, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
    color = hex_to_rgb01(color_hex)
    if shade:
        inner = cv2.GaussianBlur(alpha, (0, 0), max(0.6, width / 4.0))
        lum = (0.62 + 0.38 * np.clip(inner * 1.3, 0.0, 1.0))[..., None]
        rgb = np.clip(color[None, None, :] * lum + 0.12 * (1.0 - color[None, None, :]) * (inner[..., None] ** 3), 0, 1)
    else:
        rgb = np.broadcast_to(color[None, None, :], (y1 - y0, x1 - x0, 3))
    cv.blend(x0, y0, rgb, alpha, obj=obj)


def _ellipse_points(rx: float, ry: float, spacing: float, rng: np.random.Generator, edge_noise: float = 0.12) -> np.ndarray:
    spacing = max(1.0, spacing)
    nx = int(math.ceil(rx / spacing)) + 1
    ny = int(math.ceil(ry / (spacing * 0.866))) + 1
    j, i = np.mgrid[-ny : ny + 1, -nx : nx + 1]
    x = i * spacing + 0.5 * spacing * (np.abs(j) % 2)
    y = j * spacing * 0.866
    x = x + rng.uniform(-0.28, 0.28, size=x.shape) * spacing
    y = y + rng.uniform(-0.28, 0.28, size=y.shape) * spacing
    d = (x / max(rx, 1e-3)) ** 2 + (y / max(ry, 1e-3)) ** 2
    keep = d <= (1.0 - edge_noise * rng.random(size=d.shape)) ** 2
    return np.stack([x[keep], y[keep]], axis=1)


def arrangement(
    cv: Canvas,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    fsize: float,
    picker: FlowerPicker,
    rng: np.random.Generator,
    *,
    green: str = "#4E7A45",
    greenery: float = 0.35,
    filler: float = 0.18,
    dome: float = 0.26,
    obj: bool = True,
) -> None:
    """A dome-shaped flower arrangement filling the ellipse ``(cx, cy, rx, ry)`` (front view)."""
    fsize = max(3.0, float(fsize))
    rx = max(fsize * 0.6, float(rx))
    ry = max(fsize * 0.6, float(ry))
    greens = _greens(green)
    if greenery > 0:
        n_leaves = max(3, int(2 * math.pi * math.sqrt((rx * rx + ry * ry) / 2) / (fsize * 0.85) * greenery * 1.6))
        for _ in range(n_leaves):
            th = rng.uniform(0, 2 * math.pi)
            px, py = rx * math.cos(th), ry * math.sin(th)
            normal = math.atan2(math.sin(th) / ry, math.cos(th) / rx)
            ang = normal + rng.normal(0, 0.35)
            length = fsize * rng.uniform(1.0, 1.7)
            _leaf_at(cv, cx + px * 0.82, cy + py * 0.82, ang, length, greens[int(rng.integers(0, len(greens)))], rng, obj)
    pts = _ellipse_points(rx, ry, fsize * 0.78, rng)
    if len(pts) == 0:
        pts = np.zeros((1, 2), np.float32)
    d = np.sqrt((pts[:, 0] / rx) ** 2 + (pts[:, 1] / ry) ** 2)
    order = np.argsort(-(d + rng.uniform(0, 0.15, size=len(d))))
    for k in order:
        px, py = pts[k]
        dk = float(min(1.0, d[k]))
        spec = picker.pick()
        size = fsize * rng.uniform(0.84, 1.18) * (1.1 - 0.18 * dk)
        sprite = picker.sprite(spec, size)
        lum = (1.0 - dome) + dome * math.sqrt(max(0.0, 1.0 - dk * dk))
        lum *= 1.0 + 0.07 * (-0.55 * px / rx - 0.85 * py / ry)
        stamp(cv, sprite, cx + px, cy + py, tint=lum * rng.uniform(0.95, 1.05), obj=obj)
    if filler > 0:
        n_fill = int(len(pts) * filler)
        if n_fill:
            fill_pts = _ellipse_points(rx * 1.02, ry * 1.02, fsize * 0.9, rng, 0.05)
            if len(fill_pts):
                sel = rng.choice(len(fill_pts), size=min(n_fill, len(fill_pts)), replace=False)
                for k in sel:
                    sprite = bloom("filler", bucket(fsize * 0.85), "#F7F4EE", int(rng.integers(0, 3)))
                    stamp(cv, sprite, cx + fill_pts[k, 0], cy + fill_pts[k, 1], tint=float(rng.uniform(0.9, 1.0)),
                          opacity=0.92, obj=obj)


def _resample(pts: np.ndarray, sizes: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Points every ``step × local size`` along a polyline → (points, sizes, unit tangents)."""
    pts = np.asarray(pts, dtype=np.float64)
    sizes = np.asarray(sizes, dtype=np.float64)
    seg = np.hypot(*np.diff(pts, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = cum[-1]
    if total <= 1e-6:
        return pts[:1], sizes[:1], np.array([[1.0, 0.0]])
    out_p, out_s, out_t = [], [], []
    s = 0.0
    while s <= total:
        x = np.interp(s, cum, pts[:, 0])
        y = np.interp(s, cum, pts[:, 1])
        size = float(np.interp(s, cum, sizes))
        i = min(len(seg) - 1, int(np.searchsorted(cum, s, side="right") - 1))
        d = pts[i + 1] - pts[i]
        n = math.hypot(d[0], d[1]) or 1.0
        out_p.append((x, y))
        out_s.append(size)
        out_t.append((d[0] / n, d[1] / n))
        s += max(1.0, step * size)
    return np.array(out_p), np.array(out_s), np.array(out_t)


def garland(
    cv: Canvas,
    pts: Sequence[Sequence[float]] | np.ndarray,
    sizes: Sequence[float] | np.ndarray | float,
    picker: FlowerPicker,
    rng: np.random.Generator,
    *,
    green: str = "#4E7A45",
    thickness: float = 1.6,
    greenery: float = 0.5,
    step: float = 0.55,
    filler: float = 0.12,
    obj: bool = True,
) -> None:
    """Flowers and leaves along a polyline; ``sizes`` = blossom size (px) per point (or one value)."""
    p = np.asarray(pts, dtype=np.float64)
    if len(p) < 2:
        return
    s = np.full(len(p), float(sizes)) if np.isscalar(sizes) else np.asarray(sizes, dtype=np.float64)
    s = np.maximum(s, 3.0)
    q, qs, qt = _resample(p, s, step)
    greens = _greens(green)
    if greenery > 0:
        for k in range(len(q)):
            if rng.random() > greenery:
                continue
            tx, ty = qt[k]
            base = math.atan2(ty, tx)
            side = 1 if rng.random() < 0.5 else -1
            ang = base + side * rng.uniform(0.5, 1.2)
            off = rng.uniform(0.1, 0.5) * thickness * qs[k] * side
            _leaf_at(cv, q[k, 0] - ty * off, q[k, 1] + tx * off, ang, qs[k] * rng.uniform(1.0, 1.6),
                     greens[int(rng.integers(0, len(greens)))], rng, obj)
    order = []
    for k in range(len(q)):
        tx, ty = qt[k]
        for _ in range(1 + int(rng.random() < 0.6)):
            off = rng.uniform(-0.5, 0.5) * thickness * qs[k]
            order.append((q[k, 0] - ty * off, q[k, 1] + tx * off, qs[k], abs(off)))
    order.sort(key=lambda t: -t[3])
    for x, y, size, off in order:
        spec = picker.pick()
        sz = size * rng.uniform(0.85, 1.15)
        lum = 1.0 - 0.18 * min(1.0, off / max(1.0, thickness * size * 0.5))
        stamp(cv, picker.sprite(spec, sz), x, y, tint=lum * rng.uniform(0.94, 1.05), obj=obj)
    if filler > 0:
        for k in range(len(q)):
            if rng.random() < filler:
                tx, ty = qt[k]
                off = rng.uniform(-0.6, 0.6) * thickness * qs[k]
                sprite = bloom("filler", bucket(qs[k] * 0.8), "#F7F4EE", int(rng.integers(0, 3)))
                stamp(cv, sprite, q[k, 0] - ty * off, q[k, 1] + tx * off, opacity=0.9, obj=obj)


def flower_stand(
    cv: Canvas,
    bx: float,
    by: float,
    ppm: float,
    picker: FlowerPicker,
    metal_hex: str,
    rng: np.random.Generator,
    *,
    green: str = "#4E7A45",
    style: str = "ball",
    height_m: float | None = None,
    density: float = 1.0,
) -> tuple[int, int, int, int]:
    """A flower stand standing on the floor at ``(bx, by)``. Returns its approximate pixel bbox."""
    ppm = max(4.0, float(ppm))
    base_h = {"tall": 1.55, "cascade": 1.2, "ball": 1.08}.get(style, 1.15)
    stand_h = (height_m or base_h * rng.uniform(0.95, 1.06)) * ppm
    rod_w = max(1.5, (0.045 if style != "pedestal" else 0.16) * ppm)
    fsize = max(3.0, 0.1 * ppm)
    contact_shadow(cv, bx, by, 0.22 * ppm, max(1.5, 0.05 * ppm), 0.42)
    metal_ellipse(cv, bx, by - 0.012 * ppm, 0.16 * ppm, max(1.0, 0.035 * ppm), metal_hex)
    top = by - stand_h
    metal_rod(cv, bx, top + 0.03 * ppm, by - 0.02 * ppm, rod_w, metal_hex)
    metal_ellipse(cv, bx, top + 0.02 * ppm, 0.11 * ppm, max(1.0, 0.03 * ppm), metal_hex)
    bouquet = 0.24 if style == "tall" else 0.28
    rx, ry = bouquet * ppm * density ** 0.3, 0.86 * bouquet * ppm * density ** 0.3
    cy = top - ry * 0.72
    arrangement(cv, bx, cy, rx, ry, fsize, picker, rng, green=green, greenery=0.45, filler=0.15)
    if style == "cascade":
        side = -1 if rng.random() < 0.5 else 1
        n = 7
        path = np.array([[bx + side * rx * (0.55 + 0.1 * i / n) + side * 0.02 * ppm * math.sin(i),
                          cy + ry * 0.3 + i * 0.075 * ppm] for i in range(n)])
        garland(cv, path, np.linspace(fsize * 0.95, fsize * 0.6, n), picker, rng, green=green, thickness=1.1,
                greenery=0.8)
    return int(bx - rx), int(cy - ry), int(bx + rx), int(by)


def floral_arch(
    cv: Canvas,
    bx: float,
    by: float,
    width: float,
    height: float,
    picker: FlowerPicker,
    metal_hex: str,
    rng: np.random.Generator,
    *,
    green: str = "#4E7A45",
    density: float = 1.0,
    fabric_hex: str | None = None,
    coverage: tuple[float, float] | None = None,
) -> None:
    """A round-top floral arch standing at ``(bx, by)`` (front view) of ``width × height`` px."""
    width = max(12.0, float(width))
    height = max(width * 0.6, float(height))
    r = width / 2.0
    spring = by - (height - r)
    left = np.stack([np.full(12, bx - r), np.linspace(by, spring, 12)], axis=1)
    th = np.linspace(math.pi, 2 * math.pi, 40)
    arc = np.stack([bx + r * np.cos(th), spring + r * np.sin(th)], axis=1)
    right = np.stack([np.full(12, bx + r), np.linspace(spring, by, 12)], axis=1)
    path = np.concatenate([left, arc[1:], right[1:]])
    ppm_like = width / 2.3
    fsize = max(3.0, 0.1 * ppm_like) * (0.9 + 0.2 * density)
    for x in (bx - r, bx + r):
        contact_shadow(cv, x, by, 0.2 * ppm_like, max(1.2, 0.045 * ppm_like), 0.4)
    thick_polyline(cv, path, max(1.5, 0.035 * ppm_like), metal_hex)
    for x in (bx - r, bx + r):
        metal_ellipse(cv, x, by - 0.015 * ppm_like, 0.14 * ppm_like, max(1.0, 0.03 * ppm_like), metal_hex)
    if fabric_hex:
        _arch_fabric(cv, bx, spring, r, by, fabric_hex, rng)
    seg = np.hypot(*np.diff(path, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)]) / max(1e-6, seg.sum())
    t0, t1 = coverage or (rng.choice([0.08, 0.22, 0.3]), rng.choice([0.62, 0.78, 0.94]))
    sel = (cum >= t0) & (cum <= t1)
    if sel.sum() >= 2:
        sub = path[sel]
        ss = np.full(len(sub), fsize)
        mid = np.linspace(0, 1, len(sub))
        thick = 1.7 + 1.3 * density * np.sin(np.pi * mid) ** 0.7
        garland(cv, sub, ss, picker, rng, green=green, thickness=float(np.mean(thick)), greenery=0.6, step=0.42)
    # base arrangements at the foot of both posts (asymmetric sizes)
    big = rng.random() < 0.5
    for i, x in enumerate((bx - r, bx + r)):
        scale = 1.0 if (i == 0) == big else 0.7
        arrangement(cv, x, by - 0.2 * ppm_like * scale, 0.32 * ppm_like * scale, 0.22 * ppm_like * scale, fsize, picker,
                    rng, green=green, greenery=0.5, filler=0.12, dome=0.2)


def _arch_fabric(cv: Canvas, bx: float, spring: float, r: float, by: float, fabric_hex: str,
                 rng: np.random.Generator) -> None:
    """A sheer fabric panel draped from the arch top down one post."""
    side = -1 if rng.random() < 0.5 else 1
    x0 = int(bx - r - 0.3 * r) if side < 0 else int(bx + 0.2 * r)
    x1 = int(bx - 0.2 * r) if side < 0 else int(bx + r + 0.3 * r)
    y0, y1 = int(spring - r * 0.95), int(by)
    w, h = max(2, x1 - x0), max(2, y1 - y0)
    xs = (np.arange(w, dtype=np.float32) + 0.5) / w
    ys = (np.arange(h, dtype=np.float32) + 0.5) / h
    t = ys[:, None]
    # panel narrows to a gathered tail near the post
    center = 0.5 + side * 0.25 * t
    half = 0.5 - 0.32 * t
    inside = smoothstep(half + 0.03, half - 0.03, np.abs(xs[None, :] - center))
    folds = 0.82 + 0.18 * np.sin(xs[None, :] * 18.0 + t * 4.0)
    color = hex_to_rgb01(fabric_hex)
    rgb = np.clip(color[None, None, :] * folds[..., None] + 0.08, 0.0, 1.0)
    cv.blend(x0, y0, rgb, (inside * 0.55).astype(np.float32), obj=True)


def centerpiece(
    cv: Canvas,
    tx: float,
    ty: float,
    ppm: float,
    picker: FlowerPicker,
    rng: np.random.Generator,
    *,
    green: str = "#4E7A45",
    metal_hex: str = "#D4AF37",
    style: str = "low",
    candles: bool = False,
) -> None:
    """A table centerpiece standing on the table-top point ``(tx, ty)``."""
    ppm = max(4.0, float(ppm))
    fsize = max(3.0, 0.085 * ppm)
    if style == "tall":
        stem_h = 0.55 * ppm
        metal_ellipse(cv, tx, ty, 0.09 * ppm, max(1.0, 0.02 * ppm), metal_hex)
        metal_rod(cv, tx, ty - stem_h, ty, max(1.2, 0.03 * ppm), metal_hex)
        arrangement(cv, tx, ty - stem_h - 0.12 * ppm, 0.26 * ppm, 0.2 * ppm, fsize, picker, rng, green=green,
                    greenery=0.5, filler=0.18)
    else:
        metal_ellipse(cv, tx, ty, 0.1 * ppm, max(1.0, 0.025 * ppm), metal_hex)
        metal_rod(cv, tx, ty - 0.07 * ppm, ty, max(1.5, 0.05 * ppm), metal_hex)
        arrangement(cv, tx, ty - 0.13 * ppm, 0.27 * ppm, 0.15 * ppm, fsize, picker, rng, green=green, greenery=0.45,
                    filler=0.2, dome=0.22)
    if candles:
        from app.ai.edit.compositor.lighting import candle

        for dx in (-0.36, 0.36):
            candle(cv, tx + dx * ppm, ty + 0.01 * ppm, ppm)


def fill_mask(
    cv: Canvas,
    mask: np.ndarray,
    fsize: float,
    picker: FlowerPicker,
    rng: np.random.Generator,
    *,
    green: str = "#4E7A45",
    density: float = 1.0,
    greenery: float = 0.25,
    bbox: tuple[int, int, int, int] | None = None,
) -> None:
    """Cover a mask with flowers (flower wall / "more flowers here"); centres stay inside the mask."""
    m = np.asarray(mask) > 0
    if bbox is None:
        rows = np.flatnonzero(m.any(axis=1))
        if rows.size == 0:
            return
        cols = np.flatnonzero(m.any(axis=0))
        bbox = (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)
    x0, y0, x1, y1 = bbox
    fsize = max(3.0, float(fsize))
    spacing = fsize * (0.82 / max(0.4, density) ** 0.5)
    w, h = x1 - x0, y1 - y0
    ny = int(h / (spacing * 0.866)) + 2
    nx = int(w / spacing) + 2
    j, i = np.mgrid[0:ny, 0:nx]
    px = x0 + i * spacing + 0.5 * spacing * (j % 2) + rng.uniform(-0.3, 0.3, size=i.shape) * spacing
    py = y0 + j * spacing * 0.866 + rng.uniform(-0.3, 0.3, size=j.shape) * spacing
    px, py = px.ravel(), py.ravel()
    xi = np.clip(np.round(px).astype(int), 0, m.shape[1] - 1)
    yi = np.clip(np.round(py).astype(int), 0, m.shape[0] - 1)
    inside = m[yi, xi] & (px >= 0) & (py >= 0) & (px < m.shape[1]) & (py < m.shape[0])
    px, py = px[inside], py[inside]
    if px.size == 0:
        return
    greens = _greens(green)
    if greenery > 0:
        for k in rng.choice(px.size, size=max(1, int(px.size * greenery)), replace=True):
            _leaf_at(cv, px[k], py[k], rng.uniform(0, 2 * math.pi), fsize * rng.uniform(1.0, 1.5),
                     greens[int(rng.integers(0, len(greens)))], rng)
    order = np.argsort(py + rng.uniform(0, spacing, size=py.size))
    for k in order:
        spec = picker.pick()
        sz = fsize * rng.uniform(0.85, 1.2)
        stamp(cv, picker.sprite(spec, sz), px[k], py[k], tint=float(rng.uniform(0.86, 1.06)))
