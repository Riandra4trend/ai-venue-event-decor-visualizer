"""Shared helpers of the segmentation providers (no providers are registered here).

* :class:`SegmentedZone` — a :class:`~app.ai.base.ZoneMask` with a ``meta`` dict (instance geometry,
  estimated stage elevation, detector scores …).
* :class:`WorkImage` / :func:`prepare_work_image` — the downscaled working copy (long side ≤ 640 px) with its
  OKLab representation; every heuristic detector works at this resolution and masks are upscaled at the end.
* Colour likelihoods: OKLab values are quantised into a 40×20×20 grid; :func:`colour_density` builds a
  Gaussian-smoothed histogram of a pixel set and :func:`llr_table` the clipped log-likelihood ratio of two
  pixel sets, looked up per pixel with :func:`cell_index`.
* Small mask utilities (:func:`fill_holes`, :func:`runs`, :func:`polygon_mask`, :func:`upscale_mask`).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter

from app.ai.base import ZoneMask
from app.imaging.color import srgb_to_oklab

__all__ = [
    "LAB_WEIGHTS",
    "SegmentedZone",
    "WorkImage",
    "cell_index",
    "colour_density",
    "fill_holes",
    "lab_distance",
    "llr_table",
    "polygon_mask",
    "prepare_work_image",
    "runs",
    "upscale_mask",
]

#: Channel weights for OKLab distances (chroma differences matter as much as lightness differences).
LAB_WEIGHTS = np.array([1.0, 2.0, 2.0], np.float32)

WORK_MAX_SIDE = 640

_NL, _NA = 40, 20
_N_CELLS = _NL * _NA * _NA


@dataclass
class SegmentedZone(ZoneMask):
    """A segmented zone with extra metadata (kept JSON-serialisable)."""

    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class WorkImage:
    """Working copy of an image for the heuristic detectors."""

    rgb: np.ndarray  # HxWx3 uint8 (work resolution)
    lab: np.ndarray  # HxWx3 float32 OKLab of a lightly blurred copy
    gray: np.ndarray  # HxW uint8
    scale: float  # work / original
    orig_width: int
    orig_height: int

    @property
    def height(self) -> int:
        return int(self.rgb.shape[0])

    @property
    def width(self) -> int:
        return int(self.rgb.shape[1])


def _as_rgb(image: Any) -> np.ndarray:
    img = np.asarray(image)
    if img.ndim == 2:
        img = np.repeat(img[..., None], 3, axis=2)
    if img.ndim != 3 or img.shape[2] not in (3, 4):
        raise ValueError(f"expected an HxWx3 image, got shape {img.shape}")
    if img.shape[2] == 4:
        img = img[..., :3]
    if img.dtype != np.uint8:
        if np.issubdtype(img.dtype, np.floating):
            peak = float(np.nanmax(img)) if img.size else 0.0
            img = np.nan_to_num(img) * (255.0 if peak <= 1.0 else 1.0)
        img = np.clip(img, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(img)


def prepare_work_image(image: Any, max_side: int = WORK_MAX_SIDE) -> WorkImage:
    """Downscale (``INTER_AREA``, never upscale) and compute OKLab / gray working arrays."""
    rgb = _as_rgb(image)
    h0, w0 = rgb.shape[:2]
    if h0 == 0 or w0 == 0:
        raise ValueError("empty image")
    scale = min(1.0, float(max_side) / float(max(h0, w0)))
    if scale < 1.0:
        w, h = max(1, round(w0 * scale)), max(1, round(h0 * scale))
        work = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)
        scale = w / float(w0)
    else:
        work = rgb.copy()
    blurred = cv2.GaussianBlur(work, (0, 0), 1.0) if min(work.shape[:2]) >= 8 else work
    lab = srgb_to_oklab(blurred.astype(np.float32) / 255.0).astype(np.float32)
    gray = cv2.cvtColor(work, cv2.COLOR_RGB2GRAY)
    return WorkImage(rgb=work, lab=lab, gray=gray, scale=scale, orig_width=w0, orig_height=h0)


# ---------------------------------------------------------------------------------------------
# colour likelihoods
# ---------------------------------------------------------------------------------------------
def cell_index(lab: np.ndarray) -> np.ndarray:
    """Quantised OKLab cell of every pixel (L in 40 bins of 0.025, a/b in 20 bins over ±0.25)."""
    L = np.clip((lab[..., 0] * _NL).astype(np.int64), 0, _NL - 1)
    a = np.clip(((lab[..., 1] + 0.25) / 0.5 * _NA).astype(np.int64), 0, _NA - 1)
    b = np.clip(((lab[..., 2] + 0.25) / 0.5 * _NA).astype(np.int64), 0, _NA - 1)
    return (L * _NA + a) * _NA + b


def colour_density(cells: np.ndarray, select: np.ndarray, sigma: float = 1.0) -> np.ndarray:
    """Smoothed, normalised colour histogram (flat array over all cells) of the selected pixels."""
    picked = cells[select] if select is not None else cells.ravel()
    hist = np.bincount(picked.ravel(), minlength=_N_CELLS).astype(np.float64).reshape(_NL, _NA, _NA)
    if sigma > 0:
        hist = gaussian_filter(hist, sigma=sigma, mode="constant")
    total = max(1.0, float(hist.sum()))
    return ((hist + 0.5 / hist.size) / (total + 0.5)).ravel()


def llr_table(cells: np.ndarray, positive: np.ndarray, negative: np.ndarray, clip: float = 4.0) -> np.ndarray:
    """Per-cell clipped log-likelihood ratio ``log p(c|positive) − log p(c|negative)``."""
    table = np.log(colour_density(cells, positive)) - np.log(colour_density(cells, negative))
    return np.clip(table, -clip, clip)


def lab_distance(a: np.ndarray, b: Any) -> np.ndarray:
    """Weighted OKLab distance between pixel arrays (``...x3``) and a colour (or array)."""
    return np.linalg.norm((np.asarray(a, np.float32) - np.asarray(b, np.float32)) * LAB_WEIGHTS, axis=-1)


# ---------------------------------------------------------------------------------------------
# masks
# ---------------------------------------------------------------------------------------------
def fill_holes(mask: np.ndarray) -> np.ndarray:
    """Fill enclosed holes of a boolean mask (background = pixels connected to the image border)."""
    m = mask.astype(np.uint8)
    h, w = m.shape
    if h < 3 or w < 3:
        return mask.astype(bool)
    padded = np.zeros((h + 2, w + 2), np.uint8)
    padded[1:-1, 1:-1] = m
    ff = np.zeros((h + 4, w + 4), np.uint8)
    cv2.floodFill(padded, ff, (0, 0), 1)
    holes = padded[1:-1, 1:-1] == 0
    return mask.astype(bool) | holes


def runs(flags: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """Runs ``(start, end)`` (inclusive) of True values in a 1-D array, merging gaps ≤ *gap*."""
    idx = np.flatnonzero(flags)
    if idx.size == 0:
        return []
    out: list[tuple[int, int]] = []
    start = prev = int(idx[0])
    for c in idx[1:]:
        c = int(c)
        if c - prev > gap:
            out.append((start, prev))
            start = c
        prev = c
    out.append((start, prev))
    return out


def polygon_mask(points: Sequence[Sequence[float]], height: int, width: int) -> np.ndarray:
    """Boolean mask of a polygon given in (continuous) pixel coordinates."""
    pts = np.asarray(points, np.float64)
    mask = np.zeros((height, width), np.uint8)
    if pts.ndim != 2 or pts.shape[0] < 3 or not np.all(np.isfinite(pts)):
        return mask.astype(bool)
    pts = np.clip(pts, -4 * max(height, width), 5 * max(height, width))
    cv2.fillPoly(mask, [np.round((pts - 0.5) * 16).astype(np.int32)], 1, lineType=cv2.LINE_8, shift=4)
    return mask > 0


def upscale_mask(mask: np.ndarray, width: int, height: int) -> np.ndarray:
    """Boolean work-resolution mask → uint8 0/255 mask of ``width × height`` (nearest neighbour)."""
    m = mask.astype(np.uint8) * 255
    if m.shape != (height, width):
        m = cv2.resize(m, (width, height), interpolation=cv2.INTER_NEAREST)
    return m


def clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def finite(value: float, default: float = 0.0) -> float:
    return value if math.isfinite(value) else default
