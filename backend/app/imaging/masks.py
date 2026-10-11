"""Binary region masks (ARCHITECTURE §2.12).

Canonical mask representation: ``uint8`` array ``HxW`` with values **0 or 255**. Helpers here accept
looser inputs (bool, 0/1, 0..255 feathered, float 0..1) through :func:`to_binary` and always return the
canonical form (except :func:`feather`, which returns float alpha). Inputs are never mutated.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from typing import Any

import cv2
import numpy as np
from PIL import Image

from app.core.errors import PayloadTooLarge, UnsupportedMedia
from app.imaging.io import MAX_PIXELS, _bomb, _too_many_pixels, sniff_format

__all__ = [
    "bbox_norm",
    "coverage",
    "dilate",
    "encode_mask",
    "feather",
    "load_mask",
    "mask_intersection",
    "mask_subtract",
    "mask_union",
    "polygon_to_mask",
    "resize_mask",
    "to_binary",
]


def _size(size: Sequence[int]) -> tuple[int, int]:
    try:
        w, h = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError):
        raise ValueError(f"size must be (width, height), got {size!r}") from None
    if w <= 0 or h <= 0:
        raise ValueError(f"size must be positive, got {(w, h)}")
    if w * h > MAX_PIXELS:
        raise ValueError(f"mask size {(w, h)} exceeds {MAX_PIXELS} pixels")
    return w, h


def to_binary(mask: Any) -> np.ndarray:
    """Normalize any mask-like array to canonical ``uint8`` 0/255 (``HxW``).

    bool → 255 where True; uint8/integers → 255 where value > 127; floats → 255 where value ≥ 0.5 (values
    are taken as 0..1, or as 0..255 when the maximum exceeds 1). ``HxWx1`` is squeezed; ``HxWx3/4`` uses
    the first channel (``HxWx4``: alpha).
    """
    m = np.asarray(mask)
    if m.ndim == 3:
        if m.shape[2] == 1:
            m = m[..., 0]
        elif m.shape[2] == 4:
            m = m[..., 3]
        elif m.shape[2] == 3:
            m = m[..., 0]
        else:
            raise ValueError(f"unsupported mask shape {m.shape}")
    if m.ndim != 2:
        raise ValueError(f"mask must be 2-D, got shape {m.shape}")
    if m.dtype == bool:
        out = m
    elif np.issubdtype(m.dtype, np.floating):
        f = np.nan_to_num(m, nan=0.0)
        thr = 0.5 if (f.size == 0 or float(f.max()) <= 1.0) else 127.5
        out = f >= thr
    elif np.issubdtype(m.dtype, np.integer):
        out = m > 127 if (m.size and int(m.max()) > 1) else m > 0
    else:
        raise ValueError(f"unsupported mask dtype {m.dtype}")
    return np.where(out, np.uint8(255), np.uint8(0))


def load_mask(data: bytes, size: Sequence[int]) -> np.ndarray:
    """Decode a mask image (PNG/WebP/JPEG…) to ``uint8`` 0/255 of exactly ``size = (width, height)``.

    The image is converted to grayscale (images with transparency are composited on **black**, so painted
    strokes on a transparent canvas become the mask), thresholded at > 127 and resized with
    nearest-neighbour when its size differs from ``size``.
    :raises UnsupportedMedia: undecodable data. :raises PayloadTooLarge: > 80 MP.
    """
    w, h = _size(size)
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) == 0:
        raise UnsupportedMedia("image.empty")
    buf = bytes(data)
    fmt = sniff_format(buf)
    if fmt not in ("png", "webp", "jpeg"):
        raise UnsupportedMedia("image.unsupported_format", params={"format": (fmt or "unknown").upper()},
                               details={"format": fmt, "accepted": ["png", "webp", "jpeg"]})
    try:
        im = Image.open(io.BytesIO(buf), formats=["PNG", "WEBP", "JPEG"])
        if im.size[0] * im.size[1] > MAX_PIXELS:
            raise _too_many_pixels(*im.size)
        im.load()
        if im.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (im.mode == "P" and "transparency" in im.info):
            rgba = np.asarray(im.convert("RGBA"), dtype=np.float32)
            gray = (0.299 * rgba[..., 0] + 0.587 * rgba[..., 1] + 0.114 * rgba[..., 2]) * (rgba[..., 3] / 255.0)
        elif im.mode in ("I;16", "I;16L", "I;16B", "I", "F"):
            arr = np.asarray(im).astype(np.float64)
            gray = arr / 257.0 if arr.size and arr.max() > 255 else arr
        else:
            gray = np.asarray(im.convert("L"), dtype=np.float32)
    except Image.DecompressionBombError as exc:
        raise _bomb(exc) from None
    except (UnsupportedMedia, PayloadTooLarge):
        raise
    except Exception:  # noqa: BLE001 - any decoder failure is a bad upload
        raise UnsupportedMedia("image.corrupt") from None
    mask = np.where(gray > 127, np.uint8(255), np.uint8(0))
    return resize_mask(mask, (w, h))


def encode_mask(mask: Any) -> bytes:
    """Encode a mask as an 8-bit grayscale PNG with values 0/255 (input normalized by :func:`to_binary`)."""
    m = to_binary(mask)
    if m.size == 0:
        raise ValueError("cannot encode an empty mask")
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(m), "L").save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def resize_mask(mask: Any, size: Sequence[int]) -> np.ndarray:
    """Resize a mask to ``(width, height)`` with nearest-neighbour (result stays binary 0/255)."""
    w, h = _size(size)
    m = to_binary(mask)
    if m.shape == (h, w):
        return m.copy()
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)


def feather(mask: Any, radius_px: float) -> np.ndarray:
    """Soft alpha (float32 0..1) from a mask: Gaussian blur with sigma = ``radius_px / 2``.

    ``radius_px <= 0`` returns the hard mask as 0/1 floats. Feathered (non-binary) uint8 or float inputs
    are respected (not thresholded).
    """
    m = np.asarray(mask)
    if m.ndim == 3 and m.shape[2] == 1:
        m = m[..., 0]
    if m.ndim != 2:
        raise ValueError(f"mask must be 2-D, got shape {m.shape}")
    if m.dtype == bool:
        alpha = m.astype(np.float32)
    elif np.issubdtype(m.dtype, np.floating):
        alpha = np.nan_to_num(m.astype(np.float32), nan=0.0)
        if alpha.size and float(alpha.max()) > 1.0:
            alpha = alpha / 255.0
        alpha = np.clip(alpha, 0.0, 1.0)
    elif np.issubdtype(m.dtype, np.integer):
        mx = int(m.max()) if m.size else 0
        alpha = m.astype(np.float32) / (255.0 if mx > 1 else 1.0)
        alpha = np.clip(alpha, 0.0, 1.0)
    else:
        raise ValueError(f"unsupported mask dtype {m.dtype}")
    r = float(radius_px)
    if not np.isfinite(r):
        raise ValueError("radius_px must be finite")
    if r <= 0 or alpha.size == 0:
        return alpha.astype(np.float32, copy=True)
    sigma = r / 2.0
    k = int(2 * np.ceil(3 * sigma) + 1)
    out = cv2.GaussianBlur(alpha, (k, k), sigmaX=sigma, sigmaY=sigma, borderType=cv2.BORDER_REPLICATE)
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def bbox_norm(mask: Any) -> list[float]:
    """Normalized bounding box ``[x, y, w, h]`` (fractions of width/height) of the mask's pixels.

    Pixel extents are inclusive of the last pixel (a single pixel at (0, 0) in a 10×10 mask gives
    ``[0, 0, 0.1, 0.1]``). An empty mask gives ``[0, 0, 0, 0]``.
    """
    m = to_binary(mask)
    h, w = m.shape
    if h == 0 or w == 0:
        return [0.0, 0.0, 0.0, 0.0]
    rows = np.flatnonzero(m.any(axis=1))
    if rows.size == 0:
        return [0.0, 0.0, 0.0, 0.0]
    cols = np.flatnonzero(m.any(axis=0))
    x0, x1 = int(cols[0]), int(cols[-1]) + 1
    y0, y1 = int(rows[0]), int(rows[-1]) + 1
    return [x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h]


def polygon_to_mask(points_norm: Any, size: Sequence[int]) -> np.ndarray:
    """Rasterize a polygon given in normalized ``[[u, v], ...]`` coordinates into a 0/255 mask.

    ``points_norm`` may also be a list of polygons (``[[[u, v], ...], ...]``), which are filled with the
    even-odd rule (inner rings become holes). Coordinates outside 0..1 are allowed (clipped by the
    raster). Sub-pixel precision is kept (4 fractional bits). Every pixel whose centre lies inside is set;
    as a closed polygon, pixels touched by the outline may be included too (at most one pixel wider).
    :raises ValueError: fewer than 3 points or non-finite coordinates.
    """
    w, h = _size(size)
    try:
        arr = np.asarray(points_norm, dtype=np.float64)
    except (TypeError, ValueError):
        # ragged list of polygons
        polys = [np.asarray(p, dtype=np.float64) for p in points_norm]
    else:
        polys = [arr] if arr.ndim == 2 else list(arr) if arr.ndim == 3 else None
        if polys is None:
            raise ValueError("points must be [[u, v], ...] or a list of such polygons")
    shift = 4
    scaled = []
    for poly in polys:
        if poly.ndim != 2 or poly.shape[1] != 2 or poly.shape[0] < 3:
            raise ValueError("each polygon needs at least 3 [u, v] points")
        if not np.all(np.isfinite(poly)):
            raise ValueError("polygon coordinates must be finite")
        px = np.empty_like(poly)
        px[:, 0] = np.clip(poly[:, 0], -4.0, 5.0) * w
        px[:, 1] = np.clip(poly[:, 1], -4.0, 5.0) * h
        # pixel (x, y) covers [x, x+1); OpenCV's fill samples pixel centres at integer coords → shift by -0.5
        scaled.append(np.round((px - 0.5) * (1 << shift)).astype(np.int32).reshape(-1, 1, 2))
    mask = np.zeros((h, w), dtype=np.uint8)
    if len(scaled) == 1:
        cv2.fillPoly(mask, scaled, 255, lineType=cv2.LINE_8, shift=shift)
    else:
        acc = np.zeros((h, w), dtype=np.uint8)
        for poly in scaled:
            layer = np.zeros((h, w), dtype=np.uint8)
            cv2.fillPoly(layer, [poly], 1, lineType=cv2.LINE_8, shift=shift)
            acc ^= layer
        mask[acc > 0] = 255
    return mask


def dilate(mask: Any, px: int) -> np.ndarray:
    """Grow (``px > 0``) or shrink (``px < 0``) a mask by ``|px|`` pixels with an elliptical kernel."""
    m = to_binary(mask)
    n = int(round(float(px)))
    if n == 0 or m.size == 0:
        return m.copy()
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * abs(n) + 1, 2 * abs(n) + 1))
    if n > 0:
        return cv2.dilate(m, k, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    return cv2.erode(m, k, borderType=cv2.BORDER_CONSTANT, borderValue=255)


def mask_union(masks: Iterable[Any], shape: tuple[int, int] | None = None) -> np.ndarray:
    """Pixel-wise OR of masks of equal shape. Empty input needs ``shape=(H, W)`` (returns zeros)."""
    out: np.ndarray | None = None
    for mask in masks:
        m = to_binary(mask)
        if out is None:
            out = m.copy()
        else:
            if m.shape != out.shape:
                raise ValueError(f"mask shapes differ: {m.shape} vs {out.shape}")
            np.maximum(out, m, out=out)
    if out is None:
        if shape is None:
            raise ValueError("mask_union of no masks needs shape=(H, W)")
        return np.zeros(tuple(int(v) for v in shape), dtype=np.uint8)
    return out


def mask_intersection(a: Any, b: Any) -> np.ndarray:
    """Pixel-wise AND of two masks of equal shape."""
    ma, mb = to_binary(a), to_binary(b)
    if ma.shape != mb.shape:
        raise ValueError(f"mask shapes differ: {ma.shape} vs {mb.shape}")
    return np.minimum(ma, mb)


def mask_subtract(a: Any, b: Any) -> np.ndarray:
    """Pixels in ``a`` that are not in ``b``."""
    ma, mb = to_binary(a), to_binary(b)
    if ma.shape != mb.shape:
        raise ValueError(f"mask shapes differ: {ma.shape} vs {mb.shape}")
    return np.where(mb > 0, np.uint8(0), ma)


def coverage(mask: Any) -> float:
    """Fraction (0..1) of pixels set in the mask; 0.0 for an empty array."""
    m = to_binary(mask)
    if m.size == 0:
        return 0.0
    return float(np.count_nonzero(m)) / float(m.size)
