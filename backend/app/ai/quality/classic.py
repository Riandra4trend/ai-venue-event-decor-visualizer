"""Classic (CPU) quality metrics.

Structure check (§5.7): on 512-px grayscale copies, over the *protected* pixels (``protected_mask`` — the
caller passes ``NOT dilate(edit_mask, 2 % of the width)``):

* mean SSIM (``skimage.metrics.structural_similarity(full=True)``, 7×7 window);
* edge F1: Canny edges of both images (thresholds from the original's median gradient), a generated edge
  counts as correct when an original edge lies within 3 px (precision) and vice versa (recall).

``passed = ssim ≥ STRUCTURE_SSIM_MIN and edge_f1 ≥ STRUCTURE_EDGE_F1_MIN``; a protected area below 5 % of
the image passes with a note.

Similarity (catalog fidelity): ``0.45 · color + 0.35 · shape + 0.2 · silhouette`` where color is the
intersection of OKLab histograms of the visible pixels, shape the cosine similarity of HOG descriptors of
the crops composited on mid gray, and silhouette the IoU of the alpha masks. Identical inputs score 1.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from skimage.feature import hog
from skimage.metrics import structural_similarity

from app.ai.base import QualityProvider
from app.ai.registry import register_provider
from app.core.config import get_settings
from app.imaging.color import rgb_to_oklab, srgb_to_linear

__all__ = ["ClassicQualityProvider", "edge_f1", "similarity_score", "structure_metrics"]

WORK_SIDE = 512
EDGE_TOLERANCE_PX = 3
MIN_PROTECTED_FRACTION = 0.05


def _gray(img: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    arr = np.asarray(img)
    if arr.ndim == 3:
        if arr.shape[2] == 4:
            arr = arr[..., :3]
        arr = cv2.cvtColor(np.ascontiguousarray(arr), cv2.COLOR_RGB2GRAY)
    if arr.shape[1::-1] != size:
        arr = cv2.resize(arr, size, interpolation=cv2.INTER_AREA)
    return arr


def _work_size(w: int, h: int) -> tuple[int, int]:
    scale = min(1.0, WORK_SIDE / float(max(w, h)))
    return max(8, int(round(w * scale))), max(8, int(round(h * scale)))


def edge_f1(a: np.ndarray, b: np.ndarray, region: np.ndarray, tolerance: int = EDGE_TOLERANCE_PX) -> float:
    """F1 of Canny edges of ``b`` against ``a`` inside ``region`` (bool) with a pixel ``tolerance``."""
    med = float(np.median(a))
    lo = int(np.clip(0.66 * med, 20, 120))
    hi = int(np.clip(1.33 * med, 60, 220))
    ea = (cv2.Canny(a, lo, hi) > 0) & region
    eb = (cv2.Canny(b, lo, hi) > 0) & region
    na, nb = int(ea.sum()), int(eb.sum())
    if na == 0 and nb == 0:
        return 1.0
    if na == 0 or nb == 0:
        return 0.0
    dist_a = cv2.distanceTransform(np.where(ea, 0, 255).astype(np.uint8), cv2.DIST_L2, 3)
    dist_b = cv2.distanceTransform(np.where(eb, 0, 255).astype(np.uint8), cv2.DIST_L2, 3)
    precision = float((dist_a[eb] <= tolerance).mean())
    recall = float((dist_b[ea] <= tolerance).mean())
    if precision + recall <= 0:
        return 0.0
    return 2.0 * precision * recall / (precision + recall)


def structure_metrics(original: np.ndarray, generated: np.ndarray, protected_mask: np.ndarray) -> dict[str, Any]:
    """§5.7 metrics (see the module docstring)."""
    orig = np.asarray(original)
    gen = np.asarray(generated)
    h, w = orig.shape[:2]
    size = _work_size(w, h)
    a = _gray(orig, size)
    b = _gray(gen, size)
    mask = np.asarray(protected_mask)
    if mask.ndim == 3:
        mask = mask[..., 0]
    if mask.shape[1::-1] != size:
        mask = cv2.resize((mask > 0).astype(np.uint8) * 255, size, interpolation=cv2.INTER_NEAREST)
    protected = mask > 0
    fraction = float(protected.mean()) if protected.size else 0.0
    settings = get_settings()
    if fraction < MIN_PROTECTED_FRACTION:
        return {"ssim": None, "edge_f1": None, "passed": True, "protected_fraction": round(fraction, 4),
                "note": "protected area below 5% of the image"}
    win = 7 if min(size) >= 7 else (min(size) // 2) * 2 + 1
    _, smap = structural_similarity(a, b, full=True, data_range=255, win_size=win)
    ssim = float(np.clip(smap[protected].mean(), -1.0, 1.0))
    f1 = edge_f1(a, b, protected)
    passed = ssim >= settings.STRUCTURE_SSIM_MIN and f1 >= settings.STRUCTURE_EDGE_F1_MIN
    return {"ssim": round(ssim, 4), "edge_f1": round(f1, 4), "passed": bool(passed),
            "protected_fraction": round(fraction, 4)}


def _rgba(img: np.ndarray) -> np.ndarray:
    arr = np.asarray(img)
    if arr.ndim == 2:
        arr = np.dstack([arr, arr, arr])
    if arr.shape[2] == 3:
        arr = np.dstack([arr, np.full(arr.shape[:2], 255, np.uint8)])
    return np.ascontiguousarray(arr[..., :4]).astype(np.uint8)


def _hist(rgba: np.ndarray, mask: np.ndarray) -> np.ndarray:
    px = rgba[..., :3][mask].astype(np.float64) / 255.0
    if px.size == 0:
        return np.zeros(6 * 8 * 8)
    lab = rgb_to_oklab(srgb_to_linear(px))
    hist, _ = np.histogramdd(lab, bins=(6, 8, 8), range=((0.0, 1.0), (-0.25, 0.25), (-0.25, 0.25)))
    hist = hist.ravel()
    hist = cv2.GaussianBlur(hist.reshape(6, 64).astype(np.float32), (3, 3), 0.6).ravel().astype(np.float64)
    return hist / max(1e-9, hist.sum())


def _hog(rgba: np.ndarray) -> np.ndarray:
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    gray = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    comp = gray * a[..., 0] + 0.5 * (1.0 - a[..., 0])
    return hog(comp, orientations=9, pixels_per_cell=(12, 12), cells_per_block=(2, 2), feature_vector=True)


def similarity_score(a_rgba: np.ndarray, b_rgba: np.ndarray) -> float:
    """Classic catalog-fidelity similarity in 0..1 (see the module docstring)."""
    a = _rgba(a_rgba)
    b = _rgba(b_rgba)
    size = (96, 96)
    a = cv2.resize(a, size, interpolation=cv2.INTER_AREA)
    b = cv2.resize(b, size, interpolation=cv2.INTER_AREA)
    ma = a[..., 3] > 127
    mb = b[..., 3] > 127
    if not ma.any() or not mb.any():
        return 0.0
    color = float(np.minimum(_hist(a, ma), _hist(b, mb)).sum())
    ha, hb = _hog(a), _hog(b)
    na, nb = float(np.linalg.norm(ha)), float(np.linalg.norm(hb))
    shape = float(np.clip(ha @ hb / (na * nb), 0.0, 1.0)) if na > 0 and nb > 0 else (1.0 if na == nb else 0.0)
    iou = float((ma & mb).sum() / max(1, (ma | mb).sum()))
    return float(np.clip(0.45 * color + 0.35 * shape + 0.2 * iou, 0.0, 1.0))


@register_provider
class ClassicQualityProvider(QualityProvider):
    """CPU structure check and similarity (always available)."""

    name = "classic"
    priority = 10
    models = ["opencv"]

    def is_available(self) -> tuple[bool, str]:
        return True, "scikit-image SSIM + OpenCV edges/HOG"

    def structure(self, original: np.ndarray, generated: np.ndarray, protected_mask: np.ndarray) -> dict[str, Any]:
        return structure_metrics(original, generated, protected_mask)

    def similarity(self, a_rgba: np.ndarray, b_rgba: np.ndarray) -> float:
        return similarity_score(a_rgba, b_rgba)
