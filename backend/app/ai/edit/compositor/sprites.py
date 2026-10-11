"""Cached procedural sprites: blossoms, leaves and petals (straight alpha, float32 sRGB 0..1).

Blossoms are rendered 3× supersampled in polar coordinates with radial shading (dark cup, bright petal
edges, top-left light) and cached per ``(style, size bucket, color, variant)``; drawing an arrangement is
then a matter of stamping hundreds of small arrays, which keeps four 1024-px variations well within the
preview time budget on a CPU.
"""

from __future__ import annotations

import math
from functools import lru_cache

import cv2
import numpy as np

from app.ai.edit.common import hex_to_rgb01
from app.ai.edit.compositor.canvas import Canvas, smoothstep

__all__ = ["STYLE_OF", "bloom", "bucket", "leaf", "petal", "stamp"]

#: flower type → rendering style
STYLE_OF: dict[str, str] = {
    "rose": "rose", "ranunculus": "rose", "lisianthus": "rose", "peony": "peony", "carnation": "peony",
    "hydrangea": "hydrangea", "baby_breath": "filler", "orchid": "orchid", "lily": "star6", "calla_lily": "tulip",
    "tulip": "tulip", "frangipani": "star5", "jasmine": "star5", "gerbera": "daisy", "sunflower": "daisy",
    "chrysanthemum": "daisy", "dried": "daisy", "pampas": "pampas", "eucalyptus": "leafy", "mixed_greenery": "leafy",
}
_BUCKETS = (3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 21, 24, 28, 32, 37, 43, 50, 58, 67, 78, 90, 104, 120, 140)
_SS = 3
_ANGLES = 24


def bucket(size: float) -> int:
    """Nearest cached sprite size (px)."""
    s = float(size)
    if s <= _BUCKETS[0]:
        return _BUCKETS[0]
    if s >= _BUCKETS[-1]:
        return _BUCKETS[-1]
    i = int(np.searchsorted(_BUCKETS, s))
    lo, hi = _BUCKETS[i - 1], _BUCKETS[i]
    return lo if s - lo < hi - s else hi


def _grid(n: int) -> tuple[np.ndarray, np.ndarray]:
    c = (np.arange(n, dtype=np.float32) + 0.5) / n * 2.0 - 1.0
    return np.meshgrid(c, c)


def _down(rgb: np.ndarray, alpha: np.ndarray, size: int) -> tuple[np.ndarray, np.ndarray]:
    pm = np.dstack([rgb * alpha[..., None], alpha]).astype(np.float32)
    small = cv2.resize(pm, (size, size), interpolation=cv2.INTER_AREA)
    a = np.clip(small[..., 3], 0.0, 1.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        col = np.where(a[..., None] > 1e-4, small[..., :3] / np.maximum(a[..., None], 1e-4), 0.0)
    col = np.clip(col, 0.0, 1.0).astype(np.float32)
    a = a.astype(np.float32)
    col.setflags(write=False)
    a.setflags(write=False)
    return col, a


def _hash01(*vals: np.ndarray) -> np.ndarray:
    h = np.zeros_like(vals[0], dtype=np.float64)
    for i, v in enumerate(vals):
        h = h + np.asarray(v, dtype=np.float64) * (12.9898 + 78.233 * i)
    return np.modf(np.abs(np.sin(h) * 43758.5453))[0].astype(np.float32)


def _shade_color(color: np.ndarray, shade: np.ndarray, highlight: np.ndarray | float = 0.0) -> np.ndarray:
    """Color × shading, with highlights pushing towards white (keeps whites white, darks rich)."""
    base = color.reshape(1, 1, 3) * shade[..., None]
    hl = np.asarray(highlight, dtype=np.float32)
    if hl.ndim:
        hl = hl[..., None]
    return np.clip(base + (1.0 - base) * hl, 0.0, 1.0)


def _render_bloom(style: str, n: int, color: np.ndarray, variant: int) -> tuple[np.ndarray, np.ndarray]:
    x, y = _grid(n)
    r = np.hypot(x, y)
    th = np.arctan2(y, x)
    phase = variant * 1.618 + 0.3
    light = 1.0 + 0.17 * (-0.55 * x - 0.85 * y)
    if style == "rose":
        edge = 0.84 + 0.07 * np.cos(5 * th + phase) + 0.035 * np.cos(9 * th + 2.1 * phase)
        alpha = smoothstep(edge + 0.035, edge - 0.035, r)
        s = np.mod(th / (2 * math.pi) * 2.0 + r * 2.7 + phase * 0.11, 1.0)
        petal = 0.6 + 0.4 * np.power(s, 0.55)
        cup = 0.55 + 0.45 * smoothstep(0.0, 0.6, r)
        rim = 1.0 - 0.2 * smoothstep(0.72, 1.0, r / np.maximum(edge, 1e-3))
        shade = petal * cup * rim * light
        hl = np.clip((s - 0.84) / 0.16, 0.0, 1.0) * smoothstep(0.2, 0.75, r) * 0.28
        return _shade_color(color, shade, hl), alpha
    if style == "peony":
        edge = 0.9 + 0.05 * np.cos(7 * th + phase) + 0.035 * np.cos(13 * th + 2 * phase)
        alpha = smoothstep(edge + 0.04, edge - 0.04, r)
        layers = np.mod(r * 4.2 + 0.18 * np.sin(6 * th + phase), 1.0)
        ruffle = 0.5 + 0.5 * np.sin(17 * th + 8 * r + phase) * np.sin(6.0 * r * math.pi + phase)
        petal = 0.66 + 0.34 * np.power(layers, 0.6) * (0.78 + 0.22 * ruffle)
        cup = 0.6 + 0.4 * smoothstep(0.0, 0.5, r)
        shade = petal * cup * light * (1.0 - 0.18 * smoothstep(0.75, 1.0, r))
        hl = np.clip((layers - 0.88) / 0.12, 0.0, 1.0) * 0.22
        return _shade_color(color, shade, hl), alpha
    if style == "hydrangea":
        edge = 0.9 + 0.06 * np.cos(5 * th + phase) + 0.03 * np.cos(11 * th)
        alpha = smoothstep(edge + 0.05, edge - 0.05, r)
        p = 0.27
        gy = y / (p * 0.866)
        row = np.round(gy)
        odd = np.mod(row, 2.0)
        col = np.round(x / p - 0.5 * odd)
        cx = (col + 0.5 * odd) * p
        cy = row * p * 0.866
        dx, dy = x - cx, y - cy
        rr = np.hypot(dx, dy) / (p * 0.56)
        tt = np.arctan2(dy, dx)
        hsh = _hash01(row + variant, col)
        petal_r = 0.72 + 0.28 * np.abs(np.cos(2 * tt + hsh * 3.0))
        floret = smoothstep(petal_r + 0.08, petal_r - 0.08, rr)
        dome = 0.68 + 0.32 * np.sqrt(np.clip(1.0 - r * r, 0.0, 1.0))
        tint = 0.88 + 0.16 * hsh
        shade = (0.55 + 0.45 * floret) * (0.82 + 0.18 * (1.0 - rr)) * dome * light * tint
        center = smoothstep(0.22, 0.1, rr) * floret
        shade = shade * (1.0 - 0.25 * center)
        return _shade_color(color, shade, 0.1 * floret * (1.0 - rr)), alpha
    if style in ("star5", "star6", "orchid"):
        k = 6 if style == "star6" else 5
        petal_shape = np.abs(np.cos(k * th / 2.0 + phase))
        edge = 0.28 + 0.68 * np.power(petal_shape, 0.75)
        alpha = smoothstep(edge + 0.04, edge - 0.04, r)
        t = smoothstep(0.05, 0.55, r)
        crease = 1.0 - 0.18 * (1.0 - petal_shape) * smoothstep(0.1, 0.6, r)
        shade = (0.78 + 0.22 * t) * crease * light
        rgb = _shade_color(color, shade, 0.12 * petal_shape * t)
        center_col = np.array([0.98, 0.84, 0.35], np.float32) if style != "orchid" else color * 0.55
        cmix = smoothstep(0.42, 0.08, r)[..., None] * (0.85 if style == "star5" else 0.55)
        rgb = rgb * (1.0 - cmix) + center_col.reshape(1, 1, 3) * cmix
        return np.clip(rgb, 0.0, 1.0), alpha
    if style == "daisy":
        k = 20 + (variant % 3) * 2
        petal_shape = np.power(np.abs(np.cos(k * th / 2.0 + phase)), 0.35)
        edge = 0.58 + 0.38 * petal_shape
        alpha = smoothstep(edge + 0.03, edge - 0.03, r)
        shade = (0.75 + 0.25 * petal_shape) * light * (0.85 + 0.15 * smoothstep(0.3, 0.9, r))
        rgb = _shade_color(color, shade, 0.08)
        disc = smoothstep(0.32, 0.26, r)
        dots = 0.75 + 0.25 * _hash01(np.floor(x * 18), np.floor(y * 18))
        disc_col = np.array([0.36, 0.22, 0.08], np.float32).reshape(1, 1, 3) * dots[..., None] * light[..., None]
        rgb = rgb * (1.0 - disc[..., None]) + disc_col * disc[..., None]
        return np.clip(rgb, 0.0, 1.0), alpha
    if style == "tulip":
        yy = (y + 0.08) / 0.92
        half = 0.62 * np.sqrt(np.clip(1.0 - yy * yy, 0.0, 1.0)) * (1.0 + 0.12 * np.cos(yy * 3.0))
        top_scallop = 0.12 * np.abs(np.sin(x * 4.2 + phase))
        inside = (np.abs(x) < half) & (y > -0.82 + top_scallop)
        alpha = cv2.GaussianBlur(inside.astype(np.float32), (0, 0), 1.0)
        folds = 0.78 + 0.22 * np.cos(x / np.maximum(half, 0.05) * math.pi * 1.5)
        shade = folds * light * (0.8 + 0.2 * smoothstep(0.9, -0.5, y))
        return _shade_color(color, shade, 0.1 * smoothstep(0.3, -0.8, y)), alpha
    if style == "filler":
        rng = np.random.default_rng(1000 + variant)
        alpha = np.zeros((n, n), np.float32)
        shade = np.ones((n, n), np.float32)
        for _ in range(11):
            cx_, cy_ = rng.uniform(-0.62, 0.62, size=2)
            rad = rng.uniform(0.13, 0.2)
            d = np.hypot(x - cx_, y - cy_) / rad
            dot = smoothstep(1.05, 0.85, d)
            alpha = np.maximum(alpha, dot)
            shade = np.where(dot > 0.01, np.minimum(shade, 0.82 + 0.18 * (1.0 - d)), shade)
        return _shade_color(color, shade * light, 0.05), alpha
    if style == "pampas":
        yy = y
        half = 0.32 * np.power(np.clip(1.0 - yy * yy, 0.0, 1.0), 0.7)
        fuzz = 0.75 + 0.25 * _hash01(np.floor(x * 40), np.floor(y * 40))
        d = np.abs(x + 0.08 * np.sin(yy * 3.0 + phase)) / np.maximum(half, 1e-3)
        alpha = smoothstep(1.1, 0.6, d) * (0.65 + 0.35 * fuzz)
        shade = (0.78 + 0.22 * (1.0 - d)) * light
        return _shade_color(color, shade * fuzz, 0.05), alpha.astype(np.float32)
    # "leafy": a small sprig of three leaves
    alpha = np.zeros((n, n), np.float32)
    rgb = np.zeros((n, n, 3), np.float32)
    for k, ang in enumerate((-1.9, -1.2, -0.5)):
        lc, la = _leaf_shape(x, y, ang + 0.15 * variant, 0.0, 0.0, 0.95, color, k)
        alpha, rgb = _over(rgb, alpha, lc, la)
    return rgb, alpha


def _leaf_shape(x: np.ndarray, y: np.ndarray, ang: float, ox: float, oy: float, length: float, color: np.ndarray,
                tone: int = 0) -> tuple[np.ndarray, np.ndarray]:
    c, s = math.cos(ang), math.sin(ang)
    u = ((x - ox) * c + (y - oy) * s) / length * 2.0 - 1.0
    v = (-(x - ox) * s + (y - oy) * c) / length * 2.0
    half = 0.36 * np.power(np.clip(1.0 - u, 0.0, 2.0) / 2.0, 0.85) * np.power(np.clip(1.0 + u, 0.0, 2.0) / 2.0, 0.55) * 2.0
    inside = smoothstep(half + 0.05, half - 0.05, np.abs(v)) * (u > -1.0) * (u < 1.0)
    side = np.where(v > 0, 0.82, 1.0)
    rib = 1.0 - 0.3 * smoothstep(0.05, 0.0, np.abs(v)) * (u > -0.95)
    shade = side * rib * (0.82 + 0.18 * smoothstep(1.0, -0.6, u)) * (1.0 - 0.06 * tone)
    return _shade_color(color, shade, 0.06 * (1.0 - np.abs(u))), inside.astype(np.float32)


def _over(rgb: np.ndarray, alpha: np.ndarray, top: np.ndarray, top_a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    out_a = top_a + alpha * (1.0 - top_a)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(out_a[..., None] > 1e-5,
                       (top * top_a[..., None] + rgb * (alpha * (1.0 - top_a))[..., None]) / np.maximum(out_a[..., None], 1e-5),
                       0.0)
    return out_a.astype(np.float32), out.astype(np.float32)


_MASTER_SMALL = 48
_MASTER_LARGE = 112
_VARIANTS = 3


@lru_cache(maxsize=512)
def _bloom_master(style: str, master: int, hex_color: str, variant: int) -> tuple[np.ndarray, np.ndarray]:
    color = hex_to_rgb01(hex_color)
    rgb, alpha = _render_bloom(style, master * 2, color, variant)
    return _down(rgb.astype(np.float32), alpha.astype(np.float32), master)


def _resize_sprite(sprite: tuple[np.ndarray, np.ndarray], size: int) -> tuple[np.ndarray, np.ndarray]:
    rgb, alpha = sprite
    if alpha.shape[0] == size:
        return sprite
    pm = np.dstack([rgb * alpha[..., None], alpha])
    small = cv2.resize(pm, (size, size), interpolation=cv2.INTER_AREA if size < alpha.shape[0] else cv2.INTER_LINEAR)
    a = np.clip(small[..., 3], 0.0, 1.0).astype(np.float32)
    with np.errstate(divide="ignore", invalid="ignore"):
        col = np.where(a[..., None] > 1e-4, small[..., :3] / np.maximum(a[..., None], 1e-4), 0.0)
    col = np.clip(col, 0.0, 1.0).astype(np.float32)
    col.setflags(write=False)
    a.setflags(write=False)
    return col, a


@lru_cache(maxsize=4096)
def bloom(style: str, size: int, hex_color: str, variant: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """``(rgb s×s×3, alpha s×s)`` of one blossom (``style`` from :data:`STYLE_OF` values).

    Each ``(style, color, variant)`` is rendered once at a master size and resized per size bucket.
    """
    size = max(2, int(size))
    master = _MASTER_LARGE if size > _MASTER_SMALL else _MASTER_SMALL
    return _resize_sprite(_bloom_master(style, master, hex_color, int(variant) % _VARIANTS), size)


@lru_cache(maxsize=256)
def _leaf_master(hex_color: str, angle_idx: int, tone: int) -> tuple[np.ndarray, np.ndarray]:
    n = _MASTER_SMALL * 2
    x, y = _grid(n)
    ang = (angle_idx % _ANGLES) * 2 * math.pi / _ANGLES
    color = hex_to_rgb01(hex_color) * (1.0 - 0.08 * (tone % 3))
    rgb, alpha = _leaf_shape(x, y, ang, 0.0, 0.0, 0.98, color.astype(np.float32), tone)
    return _down(rgb.astype(np.float32), alpha, _MASTER_SMALL)


@lru_cache(maxsize=4096)
def leaf(size: int, hex_color: str, angle_idx: int, tone: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """A pointed leaf of length ``size`` px pointing at ``angle_idx·360/24`` degrees (from its stem at the centre)."""
    size = max(3, int(size))
    return _resize_sprite(_leaf_master(hex_color, int(angle_idx) % _ANGLES, int(tone) % 3), size)


@lru_cache(maxsize=1024)
def petal(size: int, hex_color: str, angle_idx: int) -> tuple[np.ndarray, np.ndarray]:
    """A loose petal (curved ellipse) of ``size`` px for scattering on runners."""
    size = max(2, int(size))
    n = size * _SS
    x, y = _grid(n)
    ang = (angle_idx % 12) * math.pi / 12
    c, s = math.cos(ang), math.sin(ang)
    u = x * c + y * s
    v = -x * s + y * c + 0.18 * u * u
    d = np.hypot(u / 0.95, v / 0.55)
    alpha = smoothstep(1.0, 0.8, d)
    shade = 0.8 + 0.2 * (1.0 - d) + 0.08 * u
    color = hex_to_rgb01(hex_color)
    return _down(_shade_color(color, shade.astype(np.float32), 0.06), alpha.astype(np.float32), size)


def stamp(cv: Canvas, sprite: tuple[np.ndarray, np.ndarray], cx: float, cy: float, *, tint: float | np.ndarray = 1.0,
          opacity: float = 1.0, obj: bool = True) -> None:
    """Draw a cached sprite centred at ``(cx, cy)`` with a brightness/colour ``tint``."""
    rgb, alpha = sprite
    s = alpha.shape[0]
    x0 = int(round(cx - s / 2.0))
    y0 = int(round(cy - s / 2.0))
    if isinstance(tint, (int, float)):
        col = rgb if tint == 1.0 else rgb * np.float32(tint)  # values slightly above 1 are clipped at the end
    else:
        col = rgb * np.asarray(tint, dtype=np.float32)
    cv.blend(x0, y0, col, alpha if opacity >= 0.999 else alpha * opacity, obj=obj)
