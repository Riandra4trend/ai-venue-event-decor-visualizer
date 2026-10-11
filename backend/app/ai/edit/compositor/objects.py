"""Free-standing objects: catalog cut-outs (with contact shadow and color harmonization) and signage."""

from __future__ import annotations

import math

import cv2
import numpy as np

from app.ai.edit.common import hex_to_rgb01
from app.ai.edit.compositor.canvas import Canvas
from app.ai.edit.compositor.florals import (
    FlowerPicker,
    arrangement,
    contact_shadow,
    metal_ellipse,
    thick_polyline,
)
from app.ai.edit.placement import Placement, render_placement

__all__ = ["harmonize_gain", "paste_reference", "signage"]


def harmonize_gain(base: np.ndarray, bbox: tuple[int, int, int, int], patch_rgba: np.ndarray,
                   mood_gain: np.ndarray | None = None) -> np.ndarray:
    """Per-channel gain that adapts a cut-out to the local scene light (mild: ±10 % brightness, ±4 % tint)."""
    h, w = base.shape[:2]
    x0, y0, x1, y1 = bbox
    pad_x, pad_y = max(4, (x1 - x0) // 2), max(4, (y1 - y0) // 4)
    xa, ya, xb, yb = max(0, x0 - pad_x), max(0, y0 - pad_y), min(w, x1 + pad_x), min(h, y1 + pad_y)
    gain = np.ones(3, np.float32)
    if xb > xa and yb > ya and float(patch_rgba[..., 3].sum()) > 255.0:
        region = base[ya:yb, xa:xb].reshape(-1, 3).astype(np.float32) / 255.0
        bg = region.mean(axis=0)
        bg_l = float(bg @ np.array([0.2126, 0.7152, 0.0722], np.float32))
        # darker surroundings dim the item a little, bright ones lift it; the scene tint is borrowed slightly
        bright = float(np.clip((max(bg_l, 0.05) / 0.5) ** 0.18, 0.9, 1.08))
        tint = (bg / max(1e-3, float(bg.mean()))) ** 0.12
        gain = np.clip(bright * tint, 0.88, 1.1).astype(np.float32)
    if mood_gain is not None:
        gain = gain * np.asarray(mood_gain, np.float32)
    return gain


def _footprint_shadow(cv: Canvas, patch: np.ndarray, x0: int, y0: int, placement: Placement) -> None:
    """Contact shadow under the parts of a cut-out that touch the floor (posts of an arch, a stand's base)."""
    alpha = patch[..., 3].astype(np.float32) / 255.0
    ph, pw = alpha.shape
    band = max(2, int(round(ph * 0.05)))
    profile = alpha[ph - band :, :].max(axis=0)
    if profile.max() < 0.3:
        return
    sigma_x = max(1.0, pw * 0.02)
    profile = cv2.GaussianBlur(profile.reshape(1, -1), (0, 0), sigma_x).ravel()
    profile = profile / max(1e-6, float(profile.max()))
    ry = max(1.5, 0.045 * placement.width_px)
    pad_x = int(math.ceil(3 * sigma_x)) + 2
    h = int(math.ceil(ry * 4))
    w = pw + 2 * pad_x
    prof = np.zeros(w, np.float32)
    prof[pad_x : pad_x + pw] = profile
    prof = cv2.GaussianBlur(prof.reshape(1, -1), (0, 0), sigma_x * 1.5).ravel()
    ys = (np.arange(h, dtype=np.float32) - h / 2.0 + 0.5) / ry
    g = np.exp(-1.6 * ys[:, None] ** 2) * prof[None, :]
    base_y = placement.base_y if placement.explicit or placement.anchor == "bottom" else y0 + ph
    cv.multiply(x0 - pad_x, int(round(base_y - h / 2.0)), np.full(3, 0.55, np.float32), g.astype(np.float32), obj=True)


def paste_reference(cv: Canvas, rgba: np.ndarray, placement: Placement, *, mood_gain: np.ndarray | None = None,
                    shadow: bool = True) -> tuple[int, int, int, int] | None:
    """Draw a catalog cut-out at its placement. Returns the drawn pixel box (clipped) or ``None``."""
    rendered = render_placement(rgba, placement)
    if rendered is None:
        return None
    patch, x0, y0 = rendered
    ph, pw = patch.shape[:2]
    if shadow and placement.anchor == "bottom" and abs(placement.rotation_deg) < 20:
        _footprint_shadow(cv, patch, x0, y0, placement)
    gain = harmonize_gain(cv.base, (x0, y0, x0 + pw, y0 + ph), patch, mood_gain)
    rgb = np.clip(patch[..., :3].astype(np.float32) / 255.0 * gain.reshape(1, 1, 3), 0.0, 1.0)
    alpha = patch[..., 3].astype(np.float32) / 255.0
    cv.blend(x0, y0, rgb, alpha, obj=True)
    return max(0, x0), max(0, y0), min(cv.w, x0 + pw), min(cv.h, y0 + ph)


def signage(cv: Canvas, bx: float, by: float, ppm: float, board_hex: str, frame_hex: str, picker: FlowerPicker,
            rng: np.random.Generator, *, text: str = "Welcome", green: str = "#4E7A45") -> None:
    """A welcome board on an easel standing at ``(bx, by)`` with a script greeting and a corner bouquet."""
    ppm = max(6.0, float(ppm))
    board_w = 0.62 * ppm
    board_h = 0.86 * ppm
    board_bottom = by - 0.62 * ppm
    board_top = board_bottom - board_h
    contact_shadow(cv, bx, by, 0.35 * ppm, max(1.5, 0.05 * ppm), 0.35)
    # easel legs
    leg_w = max(1.2, 0.025 * ppm)
    for dx_top, dx_bot in ((-0.12, -0.3), (0.12, 0.3)):
        thick_polyline(cv, np.array([[bx + dx_top * ppm, board_top + 0.1 * ppm], [bx + dx_bot * ppm, by]]),
                       leg_w, frame_hex)
    thick_polyline(cv, np.array([[bx, board_top], [bx, by - 0.05 * ppm]]), leg_w, frame_hex)
    x0, y0 = int(round(bx - board_w / 2)), int(round(board_top))
    w, h = max(4, int(round(board_w))), max(4, int(round(board_h)))
    xs = (np.arange(w, dtype=np.float32) + 0.5) / w
    ys = (np.arange(h, dtype=np.float32) + 0.5) / h
    board = hex_to_rgb01(board_hex)
    shade = 0.92 + 0.08 * (1.0 - ys[:, None]) - 0.04 * np.abs(xs[None, :] - 0.5)
    rgb = np.clip(board.reshape(1, 1, 3) * shade[..., None], 0, 1).astype(np.float32)
    frame = hex_to_rgb01(frame_hex)
    fw = max(1, int(round(0.04 * ppm)))
    edge = np.zeros((h, w), bool)
    edge[:fw, :] = edge[-fw:, :] = True
    edge[:, :fw] = edge[:, -fw:] = True
    rgb[edge] = frame
    # script greeting (Hershey script font), dark ink or gold depending on the board brightness
    text_img = np.zeros((h, w), np.uint8)
    scale = max(0.2, (w * 0.7) / 230.0)
    thickness = max(1, int(round(scale * 1.6)))
    (tw, th_), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SCRIPT_COMPLEX, scale, thickness)
    org = (max(fw + 1, (w - tw) // 2), int(h * 0.48 + th_ / 2))
    cv2.putText(text_img, text, org, cv2.FONT_HERSHEY_SCRIPT_COMPLEX, scale, 255, thickness, cv2.LINE_AA)
    lum = float(board @ np.array([0.2126, 0.7152, 0.0722], np.float32))
    ink = np.array([0.18, 0.15, 0.13], np.float32) if lum > 0.5 else hex_to_rgb01("#E8C766")
    ta = text_img.astype(np.float32) / 255.0
    rgb = rgb * (1 - ta[..., None]) + ink.reshape(1, 1, 3) * ta[..., None]
    cv.blend(x0, y0, rgb, np.ones((h, w), np.float32), obj=True)
    fsize = max(3.0, 0.08 * ppm)
    arrangement(cv, x0 + fw * 2, y0 + fw * 2, 0.17 * ppm, 0.12 * ppm, fsize, picker, rng, green=green, greenery=0.6)
    metal_ellipse(cv, bx, by - 0.01 * ppm, 0.05 * ppm, max(1.0, 0.015 * ppm), frame_hex)
