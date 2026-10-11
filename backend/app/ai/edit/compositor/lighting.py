"""Light effects: mood grade, colored uplights, glows, fairy lights, chandeliers and candles.

Lights are added with a screen blend (``1 − (1 − img)(1 − light)``) so highlights saturate gracefully;
grades multiply inside an (inward-feathered) zone alpha so nothing changes outside the edited zones.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from app.ai.edit.common import hex_to_rgb01
from app.ai.edit.compositor.canvas import Canvas, smoothstep

__all__ = ["candle", "chandelier", "fairy_lights", "glow", "grade_zone", "inward_alpha", "uplight", "warm_white"]

WARM_WHITE = "#FFE6B8"


def warm_white() -> np.ndarray:
    return hex_to_rgb01(WARM_WHITE)


def inward_alpha(mask: np.ndarray, px: float) -> np.ndarray:
    """Float alpha that is 1 deep inside ``mask`` and fades to 0 at its border (never outside it)."""
    m = mask.astype(np.float32)
    if px <= 0.5:
        return m
    k = int(max(1, round(px)))
    eroded = cv2.erode(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
    soft = cv2.GaussianBlur(eroded, (0, 0), max(0.5, px / 2.0))
    return np.clip(soft, 0.0, 1.0) * m


def grade_zone(cv: Canvas, mask_window: np.ndarray, x0: int, y0: int, factor: np.ndarray, feather_px: float = 3.0) -> None:
    """Multiply a zone window by ``factor`` (3-vector) with an inward-feathered alpha."""
    alpha = inward_alpha(mask_window, feather_px)
    cv.multiply(x0, y0, np.asarray(factor, np.float32), alpha)


def glow(cv: Canvas, cx: float, cy: float, rx: float, ry: float, color: np.ndarray, intensity: float,
         *, clip: np.ndarray | None = None, clip_origin: tuple[int, int] = (0, 0), obj: bool = False) -> None:
    """Gaussian light blob (``rx``/``ry`` = 1-sigma radii in px)."""
    rx = max(0.6, float(rx))
    ry = max(0.6, float(ry))
    w = int(math.ceil(rx * 6.0)) + 1
    h = int(math.ceil(ry * 6.0)) + 1
    x0 = int(round(cx - w / 2.0))
    y0 = int(round(cy - h / 2.0))
    xs = (np.arange(w, dtype=np.float32) + x0 + 0.5 - cx) / rx
    ys = (np.arange(h, dtype=np.float32) + y0 + 0.5 - cy) / ry
    g = np.exp(-0.5 * (xs[None, :] ** 2 + ys[:, None] ** 2)) * float(intensity)
    if clip is not None:
        g = g * _clip_window(clip, clip_origin, x0, y0, w, h)
    cv.light(x0, y0, np.clip(g[..., None] * np.asarray(color, np.float32)[None, None, :], 0.0, 1.0), obj=obj)


def _clip_window(clip: np.ndarray, origin: tuple[int, int], x0: int, y0: int, w: int, h: int) -> np.ndarray:
    """Window ``(x0, y0, w, h)`` (image coords) of a clip mask whose top-left sits at ``origin``."""
    out = np.zeros((h, w), np.float32)
    ox, oy = origin
    ch, cw = clip.shape[:2]
    xa, ya = max(x0, ox), max(y0, oy)
    xb, yb = min(x0 + w, ox + cw), min(y0 + h, oy + ch)
    if xb > xa and yb > ya:
        out[ya - y0 : yb - y0, xa - x0 : xb - x0] = clip[ya - oy : yb - oy, xa - ox : xb - ox]
    return out


def uplight(cv: Canvas, x: float, base_y: float, ppm: float, color: np.ndarray, intensity: float,
            *, clip: np.ndarray | None = None, clip_origin: tuple[int, int] = (0, 0)) -> None:
    """A wash of colored light rising from the floor at ``(x, base_y)`` up a wall (clipped to the wall)."""
    ppm = max(3.0, float(ppm))
    rx = 0.42 * ppm
    rise = 2.6 * ppm
    w = int(math.ceil(rx * 7))
    h = int(math.ceil(rise * 1.6 + 0.3 * ppm))
    x0 = int(round(x - w / 2.0))
    y0 = int(round(base_y - rise * 1.6))
    xs = (np.arange(w, dtype=np.float32) + x0 + 0.5 - x) / rx
    up = (base_y - (np.arange(h, dtype=np.float32) + y0 + 0.5)) / rise  # 0 at the floor, 1 at 2.6 m
    # cone: widens with height, bright hot-spot near the floor, long soft fade upwards
    spread = 1.0 + 1.1 * np.clip(up, 0.0, 2.0)
    lateral = np.exp(-0.5 * (xs[None, :] / spread[:, None]) ** 2)
    vertical = np.where(up >= 0, np.exp(-1.15 * up) * (0.55 + 0.45 * smoothstep(0.0, 0.12, up)), np.exp(up * 25.0))
    g = lateral * vertical[:, None] * float(intensity)
    if clip is not None:
        g = g * _clip_window(clip, clip_origin, x0, y0, w, h)
    cv.light(x0, y0, np.clip(g[..., None] * np.asarray(color, np.float32)[None, None, :], 0.0, 1.0))


def fairy_lights(cv: Canvas, pts: np.ndarray, size: float, color: np.ndarray | None = None,
                 rng: np.random.Generator | None = None, *, clip: np.ndarray | None = None,
                 clip_origin: tuple[int, int] = (0, 0), obj: bool = False) -> None:
    """Tiny warm bulbs with a halo at each point (vectorized: one light layer for all bulbs)."""
    pts = np.asarray(pts, dtype=np.float32).reshape(-1, 2)
    if len(pts) == 0:
        return
    size = max(0.8, float(size))
    color = warm_white() if color is None else np.asarray(color, np.float32)
    pad = int(math.ceil(size * 7)) + 2
    x0 = int(math.floor(pts[:, 0].min())) - pad
    y0 = int(math.floor(pts[:, 1].min())) - pad
    x1 = int(math.ceil(pts[:, 0].max())) + pad
    y1 = int(math.ceil(pts[:, 1].max())) + pad
    # keep the layer bounded to the canvas
    x0, y0 = max(x0, -pad), max(y0, -pad)
    x1, y1 = min(x1, cv.w + pad), min(y1, cv.h + pad)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    layer = np.zeros((h, w), np.float32)
    xi = np.round(pts[:, 0] - x0).astype(int)
    yi = np.round(pts[:, 1] - y0).astype(int)
    ok = (xi >= 0) & (yi >= 0) & (xi < w) & (yi < h)
    weights = np.ones(len(pts), np.float32) if rng is None else rng.uniform(0.6, 1.0, size=len(pts)).astype(np.float32)
    np.add.at(layer, (yi[ok], xi[ok]), weights[ok])
    core = cv2.GaussianBlur(layer, (0, 0), max(0.45, size * 0.45)) * (2 * math.pi * max(0.45, size * 0.45) ** 2) * 0.95
    halo = cv2.GaussianBlur(layer, (0, 0), max(1.2, size * 2.2)) * (2 * math.pi * max(1.2, size * 2.2) ** 2) * 0.16
    g = np.clip(core + halo, 0.0, 1.0)
    if clip is not None:
        g = g * _clip_window(clip, clip_origin, x0, y0, w, h)
    cv.light(x0, y0, np.clip(g[..., None] * color[None, None, :], 0.0, 1.0), obj=obj)


def candle(cv: Canvas, x: float, y: float, ppm: float) -> None:
    """A pillar candle standing at ``(x, y)`` with a warm flame glow."""
    ppm = max(4.0, float(ppm))
    w = max(1.5, 0.05 * ppm)
    h = max(2.0, 0.1 * ppm)
    xa, ya = int(round(x - w / 2)), int(round(y - h))
    cw, ch = max(1, int(round(w))), max(1, int(round(h)))
    t = (np.arange(cw, dtype=np.float32) + 0.5) / cw * 2 - 1
    shade = 0.78 + 0.22 * np.sqrt(np.clip(1 - t * t, 0, 1))
    rgb = np.broadcast_to((np.array([0.98, 0.96, 0.9], np.float32)[None, :] * shade[:, None])[None], (ch, cw, 3))
    cv.blend(xa, ya, rgb, np.ones((ch, cw), np.float32), obj=True)
    flame_y = y - h - 0.02 * ppm
    glow(cv, x, flame_y, max(0.6, 0.012 * ppm), max(0.9, 0.022 * ppm), np.array([1.0, 0.85, 0.5], np.float32), 1.0, obj=True)
    glow(cv, x, flame_y, max(2.0, 0.09 * ppm), max(2.0, 0.09 * ppm), np.array([1.0, 0.7, 0.35], np.float32), 0.22)


def chandelier(cv: Canvas, cx: float, top_y: float, size: float, metal_hex: str, rng: np.random.Generator) -> None:
    """A tiered crystal chandelier hanging from ``(cx, top_y)``, ``size`` px wide, with bloom."""
    size = max(8.0, float(size))
    metal = hex_to_rgb01(metal_hex)
    drop = size * 0.25
    # hanging chain
    from app.ai.edit.compositor.florals import metal_rod

    metal_rod(cv, cx, top_y, top_y + drop, max(1.0, size * 0.02), metal_hex)
    body_top = top_y + drop
    tiers = 3
    crystals: list[tuple[float, float]] = []
    for i in range(tiers):
        ty = body_top + (i + 0.5) * size * 0.16
        rw = size * (0.28 + 0.2 * (i / max(1, tiers - 1)))
        rh = max(1.0, rw * 0.22)
        ring_t = np.linspace(0, 2 * math.pi, 48)
        ring = np.stack([cx + rw * np.cos(ring_t), ty + rh * np.sin(ring_t)], axis=1)
        from app.ai.edit.compositor.florals import thick_polyline

        thick_polyline(cv, ring, max(1.0, size * 0.018), metal_hex, shade=False)
        n = int(10 + 6 * i)
        for k in range(n):
            a = 2 * math.pi * k / n + rng.uniform(-0.1, 0.1)
            px = cx + rw * math.cos(a)
            py = ty + rh * math.sin(a)
            length = size * rng.uniform(0.08, 0.16)
            for s in np.linspace(0, 1, 4):
                crystals.append((px, py + s * length))
    # crystals sparkle as tiny bright points, the whole fixture gets a warm bloom
    fairy_lights(cv, np.array(crystals), max(0.6, size * 0.012), np.array([1.0, 0.97, 0.88], np.float32), rng, obj=True)
    center_y = body_top + size * 0.25
    glow(cv, cx, center_y, size * 0.22, size * 0.16, np.array([1.0, 0.88, 0.62], np.float32), 0.85, obj=True)
    glow(cv, cx, center_y, size * 0.7, size * 0.5, np.array([1.0, 0.8, 0.5], np.float32), 0.22)
    _ = metal  # metal color used through the frame strokes
