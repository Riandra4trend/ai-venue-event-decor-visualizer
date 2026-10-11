"""Float RGB canvas that remembers which pixels were modified.

All drawing goes through :class:`Canvas` methods taking a top-left offset and a patch; patches are clipped
to the image and to the optional ``limit`` mask (region edits). ``finish()`` returns the uint8 image and
the edited mask (every pixel touched by a drawing operation plus any pixel whose value changed), which the
provider reports as ``meta["edited_mask"]`` — pixels outside it are bit-identical to the input.
"""

from __future__ import annotations

import numpy as np

__all__ = ["Canvas", "smoothstep"]

_EPS_ALPHA = 0.002


def smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray) -> np.ndarray:
    """Hermite step 0→1 between ``edge0`` and ``edge1`` (edges may be arrays; edge0 > edge1 gives a falling
    step)."""
    denom = np.asarray(edge1, dtype=np.float32) - np.asarray(edge0, dtype=np.float32)
    denom = np.where(np.abs(denom) < 1e-6, np.float32(1e-6), denom)
    t = np.clip((np.asarray(x, dtype=np.float32) - edge0) / denom, 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


class Canvas:
    """Working image (float32 sRGB 0..1) plus ``touched`` / ``objects`` bookkeeping masks."""

    def __init__(self, rgb: np.ndarray) -> None:
        base = np.asarray(rgb)
        if base.ndim != 3 or base.shape[2] < 3 or base.dtype != np.uint8:
            raise ValueError("Canvas expects an HxWx3 uint8 image")
        self.base = np.ascontiguousarray(base[..., :3])
        self.h, self.w = self.base.shape[:2]
        self.img = self.base.astype(np.float32) * np.float32(1.0 / 255.0)
        self.touched = np.zeros((self.h, self.w), dtype=bool)
        self.objects = np.zeros((self.h, self.w), dtype=bool)
        #: optional float mask (0..1) multiplied into every operation (region edits stay inside it)
        self.limit: np.ndarray | None = None

    # --- clipping ----------------------------------------------------------------------------
    def window(self, x0: int, y0: int, pw: int, ph: int) -> tuple[slice, slice, slice, slice] | None:
        """Canvas and patch slices for a ``pw × ph`` patch at ``(x0, y0)``; ``None`` if fully outside."""
        xa, ya = max(0, x0), max(0, y0)
        xb, yb = min(self.w, x0 + pw), min(self.h, y0 + ph)
        if xb <= xa or yb <= ya:
            return None
        return slice(ya, yb), slice(xa, xb), slice(ya - y0, yb - y0), slice(xa - x0, xb - x0)

    def _alpha(self, ys: slice, xs: slice, alpha: np.ndarray) -> np.ndarray:
        if self.limit is not None:
            return alpha * self.limit[ys, xs]
        return alpha

    # --- drawing -----------------------------------------------------------------------------
    def blend(self, x0: int, y0: int, rgb: np.ndarray, alpha: np.ndarray, *, obj: bool = False) -> None:
        """Alpha-blend ``rgb`` (``ph×pw×3`` or a color) with ``alpha`` (``ph×pw``) at ``(x0, y0)``."""
        alpha = np.asarray(alpha, dtype=np.float32)
        ph, pw = alpha.shape[:2]
        win = self.window(int(x0), int(y0), pw, ph)
        if win is None:
            return
        ys, xs, py, px = win
        a = self._alpha(ys, xs, alpha[py, px])
        hit = a > _EPS_ALPHA
        if a.size > 4096 and not hit.any():
            return
        color = np.asarray(rgb, dtype=np.float32)
        src = color[py, px] if color.ndim == 3 else color.reshape(1, 1, 3)
        dst = self.img[ys, xs]
        dst += (src - dst) * a[..., None]  # convex combination: stays in range (finish() clips anyway)
        self.touched[ys, xs] |= hit
        if obj:
            self.objects[ys, xs] |= a > 0.08

    def multiply(self, x0: int, y0: int, factor: np.ndarray, alpha: np.ndarray, *, obj: bool = False) -> None:
        """Darken/brighten: ``img *= 1 + (factor − 1)·alpha`` (factor ``ph×pw[×3]`` or a 3-vector)."""
        alpha = np.asarray(alpha, dtype=np.float32)
        ph, pw = alpha.shape[:2]
        win = self.window(int(x0), int(y0), pw, ph)
        if win is None:
            return
        ys, xs, py, px = win
        a = self._alpha(ys, xs, alpha[py, px])
        if not (a > _EPS_ALPHA).any():
            return
        f = np.asarray(factor, dtype=np.float32)
        if f.ndim >= 2:
            f = f[py, px]
            if f.ndim == 2:
                f = f[..., None]
        else:
            f = f.reshape(1, 1, -1)
        dst = self.img[ys, xs]
        dst *= 1.0 + (f - 1.0) * a[..., None]
        np.clip(dst, 0.0, 1.0, out=dst)
        self.touched[ys, xs] |= a > _EPS_ALPHA
        if obj:
            self.objects[ys, xs] |= a > 0.08

    def light(self, x0: int, y0: int, light: np.ndarray, *, obj: bool = False) -> None:
        """Add light (``ph×pw×3``, 0..1) with a screen blend: ``img = 1 − (1 − img)(1 − light)``."""
        light = np.asarray(light, dtype=np.float32)
        ph, pw = light.shape[:2]
        win = self.window(int(x0), int(y0), pw, ph)
        if win is None:
            return
        ys, xs, py, px = win
        lit = light[py, px]
        if self.limit is not None:
            lit = lit * self.limit[ys, xs][..., None]
        strength = lit.max(axis=2)
        if not (strength > _EPS_ALPHA).any():
            return
        dst = self.img[ys, xs]
        dst[...] = 1.0 - (1.0 - dst) * (1.0 - np.clip(lit, 0.0, 1.0))
        self.touched[ys, xs] |= strength > _EPS_ALPHA
        if obj:
            self.objects[ys, xs] |= strength > 0.15

    def set_region(self, ys: slice, xs: slice, rgb: np.ndarray, alpha: np.ndarray) -> None:
        """Blend a full-resolution window ``img[ys, xs]`` toward ``rgb`` with ``alpha`` (no offset math)."""
        a = alpha.astype(np.float32)
        if self.limit is not None:
            a = a * self.limit[ys, xs]
        if not (a > _EPS_ALPHA).any():
            return
        dst = self.img[ys, xs]
        dst += (np.asarray(rgb, dtype=np.float32) - dst) * a[..., None]
        np.clip(dst, 0.0, 1.0, out=dst)
        self.touched[ys, xs] |= a > _EPS_ALPHA

    # --- output ------------------------------------------------------------------------------
    def finish(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(rgb uint8, edited_mask uint8 0/255, object_mask uint8 0/255)``."""
        out = np.clip(np.floor(self.img * 255.0 + 0.5), 0, 255).astype(np.uint8)
        changed = (out != self.base).any(axis=2)
        edited = self.touched | changed
        # Never report or keep changes on pixels that were not touched deliberately: rounding-only
        # differences (|Δ| ≤ 1 where alpha was negligible) are restored to the original.
        stray = changed & ~self.touched
        if stray.any():
            out[stray] = self.base[stray]
            edited = self.touched.copy()
        return (out, np.where(edited, np.uint8(255), np.uint8(0)),
                np.where(self.objects, np.uint8(255), np.uint8(0)))
