"""Rule-based region edits (DV-FR-24) for the CPU compositor.

The instruction is interpreted by :func:`app.ai.edit.common.parse_instruction` (EN/ID keywords) and
rendered strictly inside the brushed region (the canvas ``limit`` is the region grown by ~1 %):

* ``recolor`` — "make the carpet white", "jadikan karpet putih": canonical recolor of the region;
* ``arch`` — "add a red rose arch here", "tambahkan gapura bunga mawar merah": a catalog arch of a
  matching color when one is among the references, else a procedural floral arch fitted to the region;
* ``flowers`` — "more flowers here", "lebih banyak bunga": dense florals covering the region;
* ``stand`` — flower stand(s) standing at the bottom of the region;
* ``drape`` — fabric with folds (tirai/kain); ``lights`` — fairy lights and a warm glow (lampu);
* ``remove`` — "remove …", "hapus/buang …": ``cv2.inpaint`` (downscaled for larger regions) with grain.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import cv2
import numpy as np

from app.ai.base import RefImage
from app.ai.edit.common import DecorPalette, RegionAction, parse_instruction
from app.ai.edit.compositor.canvas import Canvas, smoothstep
from app.ai.edit.compositor.fabric import fold_shading, recolor_window, _fabric_rgb
from app.ai.edit.compositor.florals import FlowerPicker, fill_mask, floral_arch, flower_stand
from app.ai.edit.compositor.lighting import fairy_lights, glow, warm_white
from app.ai.edit.compositor.objects import paste_reference
from app.ai.edit.placement import Placement, dominant_hex
from app.ai.edit.zones import SceneGeom, ZoneGeom
from app.imaging.color import delta_e

__all__ = ["region_limit", "render_region"]


def region_limit(region: ZoneGeom, grow_px: int) -> np.ndarray:
    """Float limit mask: the region grown by ``grow_px`` with a soft outer edge."""
    m = region.u8
    if grow_px > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow_px + 1, 2 * grow_px + 1))
        m = cv2.dilate(m, k)
    soft = cv2.GaussianBlur(m.astype(np.float32) / 255.0, (0, 0), max(0.8, grow_px / 3.0))
    return np.clip(np.maximum(soft * 1.4, region.mask.astype(np.float32)), 0.0, 1.0) * (m > 0)


def _matching_arch(refs: Sequence[RefImage], colors: Sequence[str]) -> int | None:
    best, best_d = None, 1e9
    for i, ref in enumerate(refs):
        if ref.category not in ("arch", "gate") or ref.rgba is None:
            continue
        if not colors:
            return i
        dom = dominant_hex(ref.rgba)
        if dom is None:
            continue
        d = min(delta_e(dom, c) for c in colors)
        if d < best_d:
            best, best_d = i, d
    return best if best is not None and best_d < 0.2 else None


def render_region(cv: Canvas, region: ZoneGeom, instruction: str, pal: DecorPalette, scene: SceneGeom,
                  refs: Sequence[RefImage], rng: np.random.Generator) -> dict[str, Any]:
    """Apply one region instruction; returns ``{"action", "colors", ...}`` for result metadata."""
    action: RegionAction = parse_instruction(instruction)
    info: dict[str, Any] = {"action": action.kind, "colors": list(action.colors), "flower_types": list(action.flower_types)}
    if region.empty:
        return info
    x0, y0, x1, y1 = region.bbox
    w, h = x1 - x0, y1 - y0
    cx = (x0 + x1) / 2.0
    grow = max(2, int(round(0.012 * max(scene.w, scene.h))))
    previous = cv.limit
    cv.limit = region_limit(region, grow)
    try:
        ppm = scene.ppm(cx, y1)
        picker = FlowerPicker(pal.flower_mix(action.colors, action.flower_types), rng)
        if action.kind == "recolor":
            recolor_window(cv, region, action.colors[0], 1.0, feather=2.0)
        elif action.kind == "remove":
            _inpaint(cv, region, rng)
        elif action.kind == "arch":
            idx = _matching_arch(refs, action.colors)
            if idx is not None:
                ref = refs[idx]
                aspect = ref.rgba.shape[1] / max(1, ref.rgba.shape[0])
                height = 0.96 * h
                if height * aspect > 0.98 * w:
                    height = 0.98 * w / aspect
                placement = Placement(idx, ref.item_id, ref.category, "object", region.id, cx, float(y1), height,
                                      height * aspect)
                paste_reference(cv, ref.rgba, placement)
                info["item_id"] = ref.item_id
            else:
                width = min(0.92 * w, 0.95 * h)
                floral_arch(cv, cx, float(y1) - 0.01 * h, width, 0.96 * h, picker, pal.metal, rng, green=pal.greenery,
                            density=1.25 if action.dense else 1.0)
        elif action.kind == "stand":
            stand_ppm = max(4.0, min(ppm, h / 1.9))
            if w > 1.4 * h:
                for x in (x0 + 0.2 * w, x1 - 0.2 * w):
                    flower_stand(cv, x, float(y1) - 1, stand_ppm, picker, pal.metal, rng, green=pal.greenery)
            else:
                flower_stand(cv, cx, float(y1) - 1, stand_ppm, picker, pal.metal, rng, green=pal.greenery)
        elif action.kind == "drape":
            _drape(cv, region, action.colors[0] if action.colors else pal.fabric, rng)
        elif action.kind == "lights":
            _lights(cv, region, rng, action.colors[0] if action.colors else None)
        else:  # flowers
            fsize = float(np.clip(0.1 * ppm, 4.0, max(5.0, 0.12 * min(w, h))))
            fill_mask(cv, region.mask, fsize, picker, rng, green=pal.greenery,
                      density=1.35 if action.dense else 1.0, bbox=region.bbox)
    finally:
        cv.limit = previous
    return info


def _drape(cv: Canvas, region: ZoneGeom, color_hex: str, rng: np.random.Generator) -> None:
    x0, y0, x1, y1 = region.bbox
    w, h = x1 - x0, y1 - y0
    ppm = max(3.0, h / 2.8)
    xs = (np.arange(w, dtype=np.float32) + 0.5)[None, :]
    ys = (np.arange(h, dtype=np.float32) + 0.5)[:, None]
    u = np.broadcast_to(xs / ppm, (h, w))
    t = np.broadcast_to(ys / max(1, h), (h, w))
    shade, sheen = fold_shading(u, t, 0.24, float(rng.uniform(0, 2 * math.pi)))
    shade = shade * (1.0 - 0.18 * smoothstep(0.04, 0.0, t))
    from app.ai.edit.common import hex_to_rgb01

    rgb = _fabric_rgb(hex_to_rgb01(color_hex), shade, sheen)
    cv.blend(x0, y0, rgb, region.mask[y0:y1, x0:x1].astype(np.float32), obj=True)


def _lights(cv: Canvas, region: ZoneGeom, rng: np.random.Generator, color_hex: str | None) -> None:
    from app.ai.edit.common import hex_to_rgb01

    x0, y0, x1, y1 = region.bbox
    w, h = x1 - x0, y1 - y0
    spacing = max(4.0, 0.06 * max(w, h))
    n = int(region.area / (spacing * spacing)) + 4
    ys, xs = np.nonzero(region.mask)
    if ys.size == 0:
        return
    sel = rng.choice(ys.size, size=min(n, ys.size), replace=False)
    pts = np.stack([xs[sel] + rng.uniform(0, 1, sel.size), ys[sel] + rng.uniform(0, 1, sel.size)], axis=1)
    color = hex_to_rgb01(color_hex) if color_hex else warm_white()
    glow(cv, (x0 + x1) / 2.0, (y0 + y1) / 2.0, w * 0.3, h * 0.3, color * 0.8, 0.12)
    fairy_lights(cv, pts, max(0.8, spacing * 0.09), color, rng)


def _shift_fill(img: np.ndarray, m: np.ndarray) -> np.ndarray | None:
    """Texture-preserving fill: copy the region from a horizontally (or vertically) shifted neighbourhood whose
    boundary matches best (horizontal shifts keep the same floor depth). ``None`` when nothing fits."""
    h, w = m.shape
    ys, xs = np.nonzero(m)
    if ys.size == 0:
        return None
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    bw, bh = x1 - x0, y1 - y0
    ring = (cv2.dilate(m, np.ones((7, 7), np.uint8)) > 0) & (m == 0)
    ry, rx = np.nonzero(ring)
    if ry.size == 0:
        return None
    best, best_score = None, 1e9
    shifts = [(sx * k, 0) for k in (1.15, 1.6, 2.2) for sx in (-bw, bw)] + [(0, sy * k) for k in (1.15, 1.6) for sy in (-bh, bh)]
    for dx, dy in shifts:
        dx, dy = int(round(dx)), int(round(dy))
        if x0 + dx < 0 or x1 + dx > w or y0 + dy < 0 or y1 + dy > h:
            continue
        src_mask = np.roll(np.roll(m, dx, axis=1), dy, axis=0)
        if np.count_nonzero(src_mask & m) > 0.02 * ys.size:  # the source overlaps what we remove
            continue
        sy, sx = ry - dy, rx - dx
        ok = (sy >= 0) & (sy < h) & (sx >= 0) & (sx < w)
        if ok.mean() < 0.9:
            continue
        diff = np.abs(img[ry[ok], rx[ok]].astype(np.float32) - img[sy[ok], sx[ok]].astype(np.float32)).mean()
        penalty = 1.0 + 0.15 * (dy != 0)
        if diff * penalty < best_score:
            best, best_score = (dx, dy), diff * penalty
    if best is None or best_score > 0.12:
        return None
    dx, dy = best
    out = img.copy()
    out[ys, xs] = img[ys - dy, xs - dx]
    return out


def _inpaint(cv: Canvas, region: ZoneGeom, rng: np.random.Generator) -> None:
    """Remove what is inside the region: a texture-preserving shift fill when a matching neighbourhood exists,
    otherwise Telea inpainting (downscaled for large regions) with matched grain."""
    grow = 3
    mask = cv2.dilate(region.u8, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
    x0, y0, x1, y1 = region.bbox
    pad = max(8, int(1.3 * max(x1 - x0, y1 - y0)))
    xa, ya, xb, yb = max(0, x0 - pad), max(0, y0 - pad), min(cv.w, x1 + pad), min(cv.h, y1 + pad)
    src = np.clip(cv.img[ya:yb, xa:xb] * 255.0 + 0.5, 0, 255).astype(np.uint8)
    m = mask[ya:yb, xa:xb]
    frac = float(np.count_nonzero(m)) / float(cv.w * cv.h)
    filled_f = None
    if frac > 0.002:
        shifted = _shift_fill(src.astype(np.float32) / 255.0, (m > 0).astype(np.uint8))
        if shifted is not None:
            filled_f = shifted
    if filled_f is None:
        scale = 1.0 if frac < 0.015 else (0.5 if frac < 0.06 else 0.25)
        if scale < 1.0:
            small = cv2.resize(src, (max(2, int((xb - xa) * scale)), max(2, int((yb - ya) * scale))),
                               interpolation=cv2.INTER_AREA)
            sm = cv2.resize(m, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
            filled = cv2.inpaint(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), sm, max(2.0, 5.0 * scale), cv2.INPAINT_TELEA)
            filled = cv2.resize(cv2.cvtColor(filled, cv2.COLOR_BGR2RGB), (xb - xa, yb - ya), interpolation=cv2.INTER_CUBIC)
        else:
            filled = cv2.cvtColor(cv2.inpaint(cv2.cvtColor(src, cv2.COLOR_RGB2BGR), m, 5.0, cv2.INPAINT_TELEA),
                                  cv2.COLOR_BGR2RGB)
        filled_f = filled.astype(np.float32) / 255.0
        ring = cv2.dilate(m, np.ones((9, 9), np.uint8)) & ~m
        if ring.any():
            detail = src.astype(np.float32) / 255.0 - cv2.GaussianBlur(src, (0, 0), 2.0).astype(np.float32) / 255.0
            sigma = float(np.std(detail[ring > 0]))
            if sigma > 0.002:
                filled_f = filled_f + rng.normal(0.0, min(sigma, 0.05), size=filled_f.shape[:2]).astype(np.float32)[..., None]
    alpha = cv2.GaussianBlur(m.astype(np.float32) / 255.0, (0, 0), 1.2) * (m > 0)
    cv.blend(xa, ya, np.clip(filled_f, 0.0, 1.0).astype(np.float32), alpha.astype(np.float32))
