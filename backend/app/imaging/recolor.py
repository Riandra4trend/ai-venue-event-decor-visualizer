"""Instant recolor — the canonical formula shared with the frontend (ARCHITECTURE §2.12, DV-FR-25).

The frontend implementation (``frontend/src/lib/recolor``, WebGL2 + Canvas2D) must match this module
within ±2/255 per channel. The formula, for one recolor layer::

    inputs: rgb uint8 HxWx3, mask (0..255 or 0..1, feathered allowed), target hex,
            strength s ∈ [0, 1], detail k (default 1.0)
    m      = mask/255 · s                                   (per-pixel blend alpha)
    lab    = oklab(linear(rgb / 255))
    Lmean  = mean(lab.L over pixels with mask ≥ 0.5)        (none → layer is a no-op)
    (Lt, at, bt) = oklab(linear(target))
    L'     = clamp(Lt + (lab.L − Lmean) · k, 0, 1);  a' = at;  b' = bt
    rec    = srgb(clamp(linear_from_oklab(L', a', b'), 0, 1))
    out    = rgb · (1 − m) + rec · m                        (rounded half-up to uint8)

Several layers (:func:`recolor_many`) are composited in list order on top of each other, and every
layer derives its shading (``lab.L`` and ``Lmean``) from the **original** image, so the result does not
depend on how overlapping layers were recolored before. A single layer is exactly the formula above.
Rounding to uint8 happens once, at the very end.

Implementation notes (DV-FR-25: < 1 s for a 2048×1536 photo; ≈ 0.4 s for a full-frame layer and
≈ 0.1–0.2 s per additional layer on one laptop core):

* ``lab.L`` is computed once for the union of the layers' bounding boxes (sRGB bytes → linear light via
  an exact 256-entry table, channel-planar arithmetic) and shared by all layers; each layer is evaluated
  densely on its own bounding box only.
* Within a layer ``a'`` and ``b'`` are constant, so ``rec`` is a function of ``L'`` alone. It is
  tabulated exactly at 16 385 points of ``L' ∈ [0, 1]`` (float64) and interpolated linearly; the
  deviation from evaluating the formula per pixel is < 0.03/255 (well inside the ±2/255 contract; the
  rounded output differs from a float64 per-pixel evaluation by at most 1 on ~0.001 % of pixels).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Any

import numpy as np

from app.imaging.color import hex_to_oklab, linear_to_srgb, normalize_hex, oklab_to_rgb, srgb_to_linear

__all__ = ["recolor", "recolor_many", "mask_alpha", "oklab_lightness_u8"]

_L_ROW = tuple(np.float32(v) for v in (0.2104542553, 0.7936177850, -0.0040720468))
_M1 = tuple(
    tuple(np.float32(v) for v in row)
    for row in (
        (0.4122214708, 0.5363325363, 0.0514459929),
        (0.2119034982, 0.6806995451, 0.1073969566),
        (0.0883024619, 0.2817188376, 0.6299787005),
    )
)
#: sRGB byte → linear light (exact: computed in float64, stored as float32).
_SRGB8_TO_LINEAR = srgb_to_linear(np.arange(256, dtype=np.float64) / 255.0).astype(np.float32)
#: Resolution of the per-layer ``L' → sRGB`` table.
_LUT_N = 16384


def _image(rgb: Any) -> np.ndarray:
    img = np.asarray(rgb)
    if img.ndim != 3 or img.shape[2] not in (3, 4):
        raise ValueError(f"recolor: expected an HxWx3 (or HxWx4) image, got shape {img.shape}")
    if img.dtype != np.uint8:
        raise ValueError(f"recolor: expected a uint8 image, got {img.dtype}")
    if img.shape[0] == 0 or img.shape[1] == 0:
        raise ValueError("recolor: empty image")
    return img


def mask_alpha(mask: Any, shape: tuple[int, int]) -> np.ndarray:
    """Normalize a mask to float32 alpha in 0..1 with the given ``(H, W)`` shape.

    Accepted: bool; uint8 (0..255, feathered values allowed); uint16 (0..65535); other integers
    (clipped to 0..255); floats in 0..1 (or 0..255 when the maximum exceeds 1). ``HxWx1`` is squeezed.
    NaNs count as 0.
    """
    m = np.asarray(mask)
    if m.ndim == 3 and m.shape[2] == 1:
        m = m[..., 0]
    if m.shape != tuple(shape):
        raise ValueError(f"mask shape {m.shape} does not match image shape {tuple(shape)}")
    if m.dtype == bool:
        return m.astype(np.float32)
    if m.dtype == np.uint8:
        return m.astype(np.float32) * np.float32(1.0 / 255.0)
    if m.dtype == np.uint16:
        return m.astype(np.float32) * np.float32(1.0 / 65535.0)
    if np.issubdtype(m.dtype, np.integer):
        return np.clip(m, 0, 255).astype(np.float32) * np.float32(1.0 / 255.0)
    if np.issubdtype(m.dtype, np.floating):
        f = np.nan_to_num(m.astype(np.float32), nan=0.0, posinf=1.0, neginf=0.0)
        if f.size and float(f.max()) > 1.0:
            f = f / np.float32(255.0)
        return np.clip(f, 0.0, 1.0)
    raise ValueError(f"unsupported mask dtype {m.dtype}")


def oklab_lightness_u8(pixels_u8: np.ndarray) -> np.ndarray:
    """OKLab lightness ``L`` (float32, 0..1) of a ``(..., 3)`` uint8 sRGB array.

    Computed channel-planar (long inner loops; ~4× faster than ``(..., 3) @ (3, 3)`` products).
    """
    p = np.asarray(pixels_u8, dtype=np.uint8)
    r = _SRGB8_TO_LINEAR[p[..., 0]]
    g = _SRGB8_TO_LINEAR[p[..., 1]]
    b = _SRGB8_TO_LINEAR[p[..., 2]]
    out = np.zeros(r.shape, dtype=np.float32)
    for row, coef in zip(_M1, _L_ROW, strict=True):
        lms = r * row[0]
        lms += g * row[1]
        lms += b * row[2]
        out += np.cbrt(lms) * coef
    return out


@lru_cache(maxsize=64)
def _rec_table(hex_color: str) -> tuple[tuple[np.ndarray, np.ndarray, np.ndarray], float]:
    """``((base_c, slope_c) per channel, Lt)``: sRGB 0..255 of ``(L', at, bt)`` sampled at ``L' = i/N``.

    ``base[i]`` is the value at ``i/N`` and ``slope[i]`` the difference to the next sample, so that
    ``rec = base[i] + slope[i]·frac`` (float32, one extra sample for ``L' = 1``).
    """
    lt, at, bt = (float(x) for x in hex_to_oklab(hex_color))
    lab = np.empty((_LUT_N + 1, 3), dtype=np.float64)
    lab[:, 0] = np.linspace(0.0, 1.0, _LUT_N + 1)
    lab[:, 1] = at
    lab[:, 2] = bt
    srgb = linear_to_srgb(np.clip(oklab_to_rgb(lab), 0.0, 1.0)) * 255.0
    srgb = np.vstack([srgb, srgb[-1:]])
    planes = []
    for c in range(3):
        base = srgb[:-1, c].astype(np.float32)
        slope = np.diff(srgb[:, c]).astype(np.float32)
        base.setflags(write=False)
        slope.setflags(write=False)
        planes.append((base, slope))
    return tuple(planes), lt  # type: ignore[return-value]


def _rec_channel(i: np.ndarray, frac: np.ndarray, base: np.ndarray, slope: np.ndarray) -> np.ndarray:
    """Linear interpolation of one channel table (``i`` int32 indices, ``frac`` float32 0..1)."""
    out = np.take(slope, i)
    out *= frac
    out += np.take(base, i)
    return out


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return None
    cols = np.flatnonzero(mask.any(axis=0))
    return int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1


def _unpack(item: Any) -> tuple[Any, str, float]:
    if isinstance(item, Mapping):
        return item["mask"], item["hex"], float(item.get("strength", 1.0))
    if isinstance(item, (tuple, list)):
        if len(item) == 2:
            return item[0], item[1], 1.0
        if len(item) == 3:
            return item[0], item[1], float(item[2])
    raise ValueError("recolor item must be (mask, hex[, strength]) or {'mask', 'hex', 'strength'}")


def _strength(value: float) -> float:
    s = float(value)
    if not np.isfinite(s):
        raise ValueError("strength must be a finite number")
    return min(1.0, max(0.0, s))


def recolor_many(rgb: Any, items: Iterable[Any], detail: float = 1.0) -> np.ndarray:
    """Apply several recolor layers ``[(mask, hex, strength), ...]`` (see module docstring).

    :param rgb: ``HxWx3`` uint8 image (``HxWx4``: the alpha channel is passed through unchanged).
    :param items: iterable of ``(mask, hex)``, ``(mask, hex, strength)`` or mapping
        ``{"mask", "hex", "strength"}``; masks must match the image size. Strength is clamped to 0..1.
    :param detail: shading factor *k* (1.0 keeps the original light/shadow; 0 = flat color).
    :returns: a new uint8 array (the input is never modified).
    :raises ValueError: invalid image, mask shape/dtype, hex or numbers.
    """
    img = _image(rgb)
    k = float(detail)
    if not np.isfinite(k) or k < 0:
        raise ValueError("detail must be a finite number ≥ 0")
    h, w = img.shape[:2]
    # Validate every layer first so that a bad hex/mask in the last layer fails before any work.
    layers = []
    for mask, hexc, s in (_unpack(item) for item in items):
        hexn = normalize_hex(hexc)  # ValueError for anything but "#RGB" / "#RRGGBB" (leading "#" optional)
        strength = _strength(s)
        a = mask_alpha(mask, (h, w))
        if strength <= 0.0:
            continue
        sel = a >= 0.5
        if not sel.any():
            continue
        m = a * np.float32(strength)
        box = _bbox(m > 0)  # ⊇ sel because strength > 0
        if box is not None:
            layers.append((hexn, m, sel, box))
    if not layers:
        return img.copy()

    r0 = min(b[0] for *_, b in layers)
    r1 = max(b[1] for *_, b in layers)
    c0 = min(b[2] for *_, b in layers)
    c1 = max(b[3] for *_, b in layers)
    region = img[r0:r1, c0:c1, :3]
    lab_l = oklab_lightness_u8(region)  # shared by all layers (always from the original image)
    # Channel-planar float32 working copy of the union box (long inner loops).
    work = [region[..., c].astype(np.float32) for c in range(3)]
    for hexn, m, sel, (y0, y1, x0, x1) in layers:
        ys, xs = slice(y0 - r0, y1 - r0), slice(x0 - c0, x1 - c0)
        ls = lab_l[ys, xs]
        lmean = float(ls[sel[y0:y1, x0:x1]].mean(dtype=np.float64))
        planes, lt = _rec_table(hexn)
        lp = ls - np.float32(lmean)
        lp *= np.float32(k)
        lp += np.float32(lt)
        np.clip(lp, 0.0, 1.0, out=lp)
        lp *= np.float32(_LUT_N)
        idx = lp.astype(np.int32)  # floor (lp ≥ 0)
        frac = lp - idx
        ma = m[y0:y1, x0:x1]
        for c in range(3):
            sub = work[c][ys, xs]
            rec = _rec_channel(idx, frac, *planes[c])
            rec -= sub
            rec *= ma
            sub += rec  # = sub·(1 − m) + rec·m; pixels with m = 0 stay exactly unchanged

    out = img.copy()
    for c in range(3):
        plane = work[c]
        plane += np.float32(0.5)
        np.floor(plane, out=plane)
        np.clip(plane, 0, 255, out=plane)
        out[r0:r1, c0:c1, c] = plane.astype(np.uint8)
    return out


def recolor(rgb: Any, mask: Any, hex: str, strength: float = 1.0, detail: float = 1.0) -> np.ndarray:  # noqa: A002
    """Recolor the masked region of ``rgb`` to ``hex`` keeping its shading (single layer).

    ``mask`` 0 everywhere (or ``strength`` 0) returns an unchanged copy. See the module docstring for the
    exact formula and :func:`recolor_many` for parameter details.
    """
    return recolor_many(rgb, [(mask, hex, strength)], detail=detail)
