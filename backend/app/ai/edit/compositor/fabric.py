"""Fabric rendering: drapes with sinusoidal folds, swag valances, ceiling canopy and swags, table linens with
pleated skirts, pillar wraps and stage skirting.

Folds are computed in *meters along the surface* (``u_m``) so that their spacing follows perspective: on a
receding side wall the per-column pixels-per-meter (from the wall's floor-contact row) is integrated across
columns; on a frontal backdrop it is constant; on the ceiling every pixel is mapped back to the ceiling
plane through the camera. Surface treatments are clipped to their zone mask.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from app.ai.edit.common import hex_to_rgb01
from app.ai.edit.compositor.canvas import Canvas, smoothstep
from app.ai.edit.zones import SceneGeom, ZoneGeom
from app.imaging.recolor import recolor_many

__all__ = [
    "backdrop_drape",
    "ceiling_canopy",
    "ceiling_swags",
    "fold_shading",
    "pillar_wrap",
    "recolor_window",
    "stage_skirt",
    "table_linens",
    "valance",
    "wall_drape",
]

_CEILING_RISE_M = 4.2  # assumed ceiling height above the camera when nothing better is known


def fold_shading(u_m: np.ndarray, t: np.ndarray, fold_m: float, phase: float, sway: float = 0.35) -> tuple[np.ndarray, np.ndarray]:
    """Shading (≈0.65..1.0) and sheen (0..0.25) of hanging fabric with vertical folds."""
    ph = (2.0 * math.pi / max(0.05, fold_m)) * u_m + phase + sway * np.sin(2.0 * math.pi * t * 1.1 + phase * 0.7)
    f = 0.7 * np.sin(ph) + 0.3 * np.sin(2.13 * ph + 1.3 * phase)
    shade = 0.83 + 0.15 * f
    sheen = 0.2 * np.clip(f, 0.0, 1.0) ** 5
    return shade.astype(np.float32), sheen.astype(np.float32)


def _fabric_rgb(color: np.ndarray, shade: np.ndarray, sheen: np.ndarray) -> np.ndarray:
    c = np.asarray(color, np.float32).reshape(1, 1, 3)
    base = c * shade[..., None]
    return np.clip(base + (1.0 - base) * sheen[..., None], 0.0, 1.0)


def _soft(mask: np.ndarray) -> np.ndarray:
    """Mask as float alpha with 1-px anti-aliased inner edges (never grows the mask)."""
    m = mask.astype(np.float32)
    return np.minimum(m, cv2.GaussianBlur(m, (0, 0), 0.6) * 1.6)


def recolor_window(cv: Canvas, zone: ZoneGeom, hex_color: str, strength: float = 1.0, feather: float = 1.0,
                   detail: float = 1.0) -> None:
    """Canonical instant recolor (§2.12) of a zone, composited onto the canvas (surface stays shaded)."""
    x0, y0, x1, y1 = zone.bbox
    if x1 <= x0 or y1 <= y0:
        return
    pad = 2
    xa, ya, xb, yb = max(0, x0 - pad), max(0, y0 - pad), min(cv.w, x1 + pad), min(cv.h, y1 + pad)
    m = zone.mask[ya:yb, xa:xb].astype(np.float32)
    if feather > 0:
        m = np.maximum(m, cv2.GaussianBlur(m, (0, 0), feather / 2.0) * zone.mask[ya:yb, xa:xb])
    region = np.ascontiguousarray(np.clip(cv.img[ya:yb, xa:xb] * 255.0 + 0.5, 0, 255).astype(np.uint8))
    rec = recolor_many(region, [(m, hex_color, float(strength))], detail=detail).astype(np.float32) / 255.0
    cv.set_region(slice(ya, yb), slice(xa, xb), rec, (m > 0).astype(np.float32))


def _wall_coords(zone: ZoneGeom, scene: SceneGeom) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(u_m per column, top row per column, bottom row per column) for a vertical surface zone."""
    ppm = scene.column_ppm(zone)
    valid = zone.col_bottom >= 0
    inv = np.where(ppm > 0, 1.0 / np.maximum(ppm, 1e-3), 0.0) * valid
    u = np.cumsum(inv)
    return u, zone.col_top.astype(np.float32), zone.col_bottom.astype(np.float32)


def wall_drape(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, color_hex: str, rng: np.random.Generator, *,
               sheer: float = 0.0, fold_m: float = 0.32, coverage: float = 1.0, swag_hex: str | None = None) -> list[tuple[float, float]]:
    """Floor-to-ceiling fabric on a wall zone; returns attachment points (for rosettes/fairy lights)."""
    x0, y0, x1, y1 = zone.bbox
    if x1 <= x0:
        return []
    u, top, bottom = _wall_coords(zone, scene)
    m = zone.mask[y0:y1, x0:x1]
    uu = np.broadcast_to(u[x0:x1][None, :], m.shape)
    ys = np.arange(y0, y1, dtype=np.float32)[:, None]
    span = np.maximum(1.0, bottom[x0:x1] - top[x0:x1])[None, :]
    t = np.clip((ys - top[x0:x1][None, :]) / span, 0.0, 1.0)
    phase = float(rng.uniform(0, 2 * math.pi))
    shade, sheen = fold_shading(uu, t, fold_m, phase)
    # gathers under the rod and a slightly darker hem
    shade = shade * (1.0 - 0.22 * smoothstep(0.035, 0.0, t)) * (1.0 - 0.1 * smoothstep(0.95, 1.0, t))
    color = hex_to_rgb01(color_hex)
    if sheer > 0:
        sheen = sheen * (1.0 - 0.5 * sheer)
    rgb = _fabric_rgb(color, shade, sheen)
    alpha = _soft(m) * (1.0 - 0.45 * sheer)
    if coverage < 1.0:
        # tied-back panels: two curtains per bay, gathered towards the bay edges at ~60 % of the height
        bay = 2.6
        frac = np.mod(uu / bay + phase / (2 * math.pi), 1.0)
        dist = np.minimum(frac, 1.0 - frac) * 2.0  # 0 at a bay edge, 1 in the middle of the bay
        width = coverage * (1.0 - 0.55 * smoothstep(0.0, 0.62, t)) + 0.12 * smoothstep(0.62, 1.0, t)
        panel = smoothstep(width + 0.03, width - 0.03, dist)
        alpha = alpha * panel
    cv.blend(x0, y0, rgb, alpha.astype(np.float32))
    points: list[tuple[float, float]] = []
    total_u = float(u[x1 - 1]) if x1 - 1 < len(u) else float(u[-1])
    step = 1.8
    k = step / 2
    cols = np.arange(x0, x1)
    while k < total_u:
        idx = int(np.searchsorted(u[x0:x1], k))
        if idx < len(cols) and top[cols[idx]] >= 0:
            points.append((float(cols[idx]), float(top[cols[idx]])))
        k += step
    if swag_hex:
        valance(cv, zone, scene, swag_hex, rng)
    return points


def valance(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, color_hex: str, rng: np.random.Generator, *,
            span_m: float = 1.7, sag_m: float = 0.34, thick_m: float = 0.3, frontal_ppm: float | None = None) -> list[tuple[float, float]]:
    """Swag valance (scalloped fabric) hanging from the top edge of a zone. Returns the swag tips."""
    x0, y0, x1, y1 = zone.bbox
    if x1 <= x0:
        return []
    if frontal_ppm:
        ppm_col = np.full(zone.w, float(frontal_ppm))
        u = np.cumsum(np.where(zone.col_top >= 0, 1.0 / frontal_ppm, 0.0))
    else:
        ppm_col = scene.column_ppm(zone)
        u = np.cumsum(np.where((zone.col_bottom >= 0) & (ppm_col > 0), 1.0 / np.maximum(ppm_col, 1e-3), 0.0))
    top = zone.col_top.astype(np.float32)
    cols = np.arange(x0, x1)
    valid = top[cols] >= 0
    if not valid.any():
        return []
    s = np.mod(u[cols] / span_m + 0.5, 1.0)
    sag = 4.0 * s * (1.0 - s)
    p = ppm_col[cols]
    upper = top[cols] + p * sag_m * sag ** 0.9 * 0.55
    lower = top[cols] + p * (sag_m * sag + thick_m * (0.35 + 0.65 * np.sin(np.pi * s)))
    ya = int(max(0, np.floor(np.min(np.where(valid, upper, 1e9)))))
    yb = int(min(cv.h, np.ceil(np.max(np.where(valid, lower, -1e9))) + 2))
    if yb <= ya:
        return []
    ys = np.arange(ya, yb, dtype=np.float32)[:, None]
    span_px = np.maximum(1.0, lower - upper)[None, :]
    c = (ys - upper[None, :]) / span_px
    inside = smoothstep(-0.04, 0.04, c) * smoothstep(1.04, 0.96, c) * valid[None, :]
    m = zone.mask[ya:yb, x0:x1].astype(np.float32)
    folds = 0.78 + 0.22 * np.sin(2.0 * math.pi * (c * 3.2 + 0.18 * s[None, :]) + 0.5) ** 2
    shade = folds * (0.85 + 0.15 * np.sin(np.pi * np.clip(c, 0, 1)))
    sheen = 0.16 * np.clip(np.sin(2.0 * math.pi * c * 3.2), 0.0, 1.0) ** 6
    rgb = _fabric_rgb(hex_to_rgb01(color_hex), shade.astype(np.float32), sheen.astype(np.float32))
    cv.blend(x0, ya, rgb, (inside * m).astype(np.float32))
    tips = []
    attach = np.flatnonzero(np.diff(np.floor(u[cols] / span_m + 0.5)) != 0)
    for i in attach:
        if valid[i]:
            tips.append((float(cols[i]), float(top[cols[i]] + p[i] * 0.06)))
    return tips


def backdrop_drape(cv: Canvas, zone: ZoneGeom, color_hex: str, color2_hex: str, rng: np.random.Generator, *,
                   style: str = "drape", height_m: float = 3.0) -> dict[str, float]:
    """Dress a frontal backdrop zone; returns its frontal pixels-per-meter and box for florals."""
    x0, y0, x1, y1 = zone.bbox
    w, h = x1 - x0, y1 - y0
    if w <= 2 or h <= 2:
        return {}
    ppm = max(2.0, h / height_m)
    m = zone.mask[y0:y1, x0:x1]
    xs = (np.arange(w, dtype=np.float32) + 0.5)[None, :]
    ys = (np.arange(h, dtype=np.float32) + 0.5)[:, None]
    u = np.broadcast_to(xs / ppm, m.shape)
    t = np.broadcast_to(ys / h, m.shape)
    phase = float(rng.uniform(0, 2 * math.pi))
    c1 = hex_to_rgb01(color_hex)
    c2 = hex_to_rgb01(color2_hex)
    if style == "gebyok":
        wood = hex_to_rgb01("#7A4A26")
        gx = (xs / ppm) * 2 * math.pi / 0.32
        gy = (ys / ppm) * 2 * math.pi / 0.32
        lattice = np.abs(np.sin(gx) * np.sin(gy)) ** 0.5
        scroll = 0.5 + 0.5 * np.sin(gx * 0.5 + np.sin(gy * 0.5) * 2.0)
        relief = 0.62 + 0.3 * lattice * scroll + 0.08 * np.sin(gx * 3.1)
        frame = (np.minimum(np.minimum(xs, w - xs), np.minimum(ys, h - ys)) < 0.12 * ppm).astype(np.float32)
        rgb = wood.reshape(1, 1, 3) * relief[..., None]
        gold = hex_to_rgb01("#C9A227").reshape(1, 1, 3)
        accents = ((lattice > 0.93) | (frame > 0)).astype(np.float32)[..., None]
        rgb = rgb * (1 - accents * 0.7) + gold * accents * 0.7
        cv.blend(x0, y0, np.clip(rgb, 0, 1).astype(np.float32), _soft(m))
        return {"ppm": ppm}
    shade, sheen = fold_shading(u, t, 0.26, phase)
    shade = shade * (1.0 - 0.2 * smoothstep(0.04, 0.0, t))
    rgb = _fabric_rgb(c1, shade, sheen)
    alpha = _soft(m)
    cv.blend(x0, y0, rgb, alpha)
    if style == "panels":
        # centre panel in the second color with an arched top
        cx = w / 2.0
        half = 0.22 * w
        arch_top = 0.12 * h + (np.abs(xs - cx) / max(1.0, half)) ** 2 * 0.1 * h
        panel = smoothstep(half + 1.0, half - 1.0, np.abs(xs - cx)) * smoothstep(arch_top - 1.0, arch_top + 1.0, ys)
        shade2, sheen2 = fold_shading(u * 1.4, t, 0.2, phase + 1.0, sway=0.2)
        rgb2 = _fabric_rgb(c2, shade2, sheen2)
        cv.blend(x0, y0, rgb2, (panel * alpha).astype(np.float32))
    # side tie-backs: darker gathered fabric near both edges
    edge = np.minimum(xs, w - xs) / max(1.0, 0.08 * w)
    gather = (1.0 - smoothstep(0.0, 1.0, edge)) * smoothstep(0.2, 0.6, t) * 0.18
    cv.multiply(x0, y0, np.full(3, 0.85, np.float32), (gather * alpha).astype(np.float32))
    return {"ppm": ppm}


def ceiling_canopy(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, color_hex: str, rng: np.random.Generator, *,
                   spacing_m: float = 1.7, rise_m: float = _CEILING_RISE_M) -> list[tuple[float, float]] | None:
    """Fabric strips running along the room (converging to the vanishing point) with gathered swoops.

    Returns fairy-light points along the strip edges, or ``None`` when the camera horizon does not lie
    below the ceiling (caller falls back to :func:`ceiling_swags`).
    """
    x0, y0, x1, y1 = zone.bbox
    cam = scene.cam
    vh = cam.horizon_px
    if y1 <= y0 or vh - y0 < 0.06 * scene.h:
        return None
    f = cam.focal_px
    ys = np.arange(y0, y1, dtype=np.float32) + 0.5
    dv = vh - ys
    valid_rows = dv > 0.015 * scene.h
    m = zone.mask[y0:y1, x0:x1] & valid_rows[:, None]
    if m.sum() < 0.5 * zone.area:
        return None
    z = np.where(valid_rows, f * rise_m / np.maximum(dv, 1e-3), 1e6)[:, None]
    xs = (np.arange(x0, x1, dtype=np.float32) + 0.5)[None, :]
    big_x = (xs - cam.cx) * z / f
    phase = float(rng.uniform(0, 1))
    q = big_x / spacing_m + phase
    wq = q - np.round(q)
    fill = 0.64
    strip = smoothstep(0.5 * fill + 0.02, 0.5 * fill - 0.02, np.abs(wq))
    across = np.clip(np.cos(np.pi * np.clip(wq / fill, -0.5, 0.5)), 0.0, 1.0) ** 0.7
    swoop = 0.84 + 0.16 * np.sin(2 * math.pi * z / 2.3 + phase * 6.0)
    shade = (0.66 + 0.34 * across) * swoop
    sheen = 0.18 * np.clip(across - 0.6, 0, 1) ** 2 * (swoop > 0.95)
    far = smoothstep(42.0, 26.0, z)
    rgb = _fabric_rgb(hex_to_rgb01(color_hex), shade.astype(np.float32), sheen.astype(np.float32))
    alpha = (strip * far * _soft(m)).astype(np.float32)
    cv.blend(x0, y0, rgb, alpha)
    # fairy lights along both edges of each strip, every ~0.9 m
    pts = []
    zmin = float(np.min(z[valid_rows])) if valid_rows.any() else 3.0
    zs = np.arange(max(2.0, zmin), 30.0, 0.9)
    kmin = int(math.floor((-cam.cx) * 30.0 / f / spacing_m + phase)) - 2
    kmax = int(math.ceil((scene.w - cam.cx) * 30.0 / f / spacing_m + phase)) + 2
    for k in range(kmin, kmax + 1):
        for side in (-1, 1):
            xw = (k - phase + side * 0.5 * fill) * spacing_m
            for zz in zs:
                u = cam.cx + f * xw / zz
                v = vh - f * rise_m / zz
                ui, vi = int(round(u)), int(round(v))
                if 0 <= ui < scene.w and 0 <= vi < scene.h and zone.mask[vi, ui]:
                    pts.append((u, v))
    return pts


def ceiling_swags(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, color_hex: str, rng: np.random.Generator, *,
                  rows: int = 4) -> list[tuple[float, float]]:
    """Transverse swags across the ceiling at increasing depth; returns fairy-light points."""
    zrows = zone.rows()
    if zrows.size < 4:
        return []
    top, bottom = int(zrows[0]), int(zrows[-1])
    # the back of the room: the lowest ceiling row in the central third
    third = slice(zone.w // 3, 2 * zone.w // 3)
    centre_bottom = zone.col_bottom[third]
    back = int(np.median(centre_bottom[centre_bottom >= 0])) if (centre_bottom >= 0).any() else bottom
    color = hex_to_rgb01(color_hex)
    pts: list[tuple[float, float]] = []
    for i in range(rows):
        frac = ((i + 0.6) / (rows + 0.2)) ** 0.62
        y = top + frac * (back - top)
        ext = zone.row_extent(y)
        if ext is None:
            continue
        xl, xr = ext
        width = xr - xl
        if width < 12:
            continue
        scallops = 3 if width > 0.45 * scene.w else 2
        sag = 0.08 * width / scallops * 2.2
        thick = 0.35 * sag + 0.012 * width
        for s in range(scallops):
            xa = xl + width * s / scallops
            xb = xl + width * (s + 1) / scallops
            pts += _swag_band(cv, zone, xa, xb, y, sag, thick, color, rng)
    return pts


def _swag_band(cv: Canvas, zone: ZoneGeom, xa: float, xb: float, y: float, sag: float, thick: float, color: np.ndarray,
               rng: np.random.Generator) -> list[tuple[float, float]]:
    ia, ib = int(math.floor(xa)), int(math.ceil(xb))
    ya, yb = int(math.floor(y - 2)), int(math.ceil(y + sag + thick + 3))
    ia, ib = max(0, ia), min(cv.w, ib)
    ya, yb = max(0, ya), min(cv.h, yb)
    if ib <= ia or yb <= ya:
        return []
    xs = (np.arange(ia, ib, dtype=np.float32) + 0.5)[None, :]
    ys = (np.arange(ya, yb, dtype=np.float32) + 0.5)[:, None]
    s = np.clip((xs - xa) / max(1.0, xb - xa), 0.0, 1.0)
    curve = 4.0 * s * (1.0 - s)
    upper = y + sag * curve ** 0.85 * 0.5
    lower = y + sag * curve + thick * (0.3 + 0.7 * np.sin(np.pi * s))
    c = (ys - upper) / np.maximum(1.0, lower - upper)
    inside = smoothstep(-0.05, 0.05, c) * smoothstep(1.05, 0.95, c)
    folds = 0.76 + 0.24 * np.sin(2.0 * math.pi * c * 2.8 + 0.4) ** 2
    shade = folds * (0.86 + 0.14 * np.sin(np.pi * np.clip(c, 0, 1)))
    sheen = 0.14 * np.clip(np.sin(2.0 * math.pi * c * 2.8), 0.0, 1.0) ** 6
    rgb = _fabric_rgb(color, shade.astype(np.float32), sheen.astype(np.float32))
    m = zone.mask[ya:yb, ia:ib].astype(np.float32)
    cv.blend(ia, ya, rgb, (inside * m).astype(np.float32))
    pts = []
    for sv in np.linspace(0.06, 0.94, 9):
        px = xa + sv * (xb - xa)
        py = y + sag * 4 * sv * (1 - sv) + thick * (0.3 + 0.7 * math.sin(math.pi * sv)) + 1.5
        pts.append((px, py))
    return pts


def table_linens(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, linen_hex: str, rng: np.random.Generator, *,
                 topper_hex: str | None = None) -> list[tuple[float, float, float, int, int]]:
    """Recolor table cloths, add pleated skirts (cylindrical foreshortening) and an optional topper.

    Returns per table ``(cx, top_y, ppm, bottom_y, width)`` for centerpieces.
    """
    recolor_window(cv, zone, linen_hex, 1.0, feather=1.0)
    tables = []
    for comp in zone.components(0.0004):
        x0, y0, x1, y1 = comp.bbox
        w, h = x1 - x0, y1 - y0
        if w < 6 or h < 6:
            continue
        cx = (x0 + x1) / 2.0
        ppm = scene.ppm(cx, y1)
        r_px = w / 2.0
        r_m = r_px / max(1e-3, ppm)
        xs = (np.arange(x0, x1, dtype=np.float32) + 0.5)[None, :]
        ys = (np.arange(y0, y1, dtype=np.float32) + 0.5)[:, None]
        th = np.arcsin(np.clip((xs - cx) / max(1.0, r_px), -0.999, 0.999))
        arc_m = th * r_m
        top = scene.table_top_center(cx, y1)
        skirt_start = (top[1] if top else y0 + 0.3 * h)
        # pleats start below the front edge of the table top
        front_edge = skirt_start + 0.45 * max(1.0, (skirt_start - y0))
        t = np.clip((ys - front_edge) / max(1.0, y1 - front_edge), 0.0, 1.0)
        amp = smoothstep(0.0, 0.35, t) * 0.16
        pleat = 1.0 - amp * (0.5 + 0.5 * np.cos(2 * math.pi * arc_m / 0.11))
        hem = 1.0 - 0.16 * smoothstep(0.93, 1.0, t)
        cyl = 0.9 + 0.1 * np.cos(th)
        factor = (pleat * hem * cyl).astype(np.float32)
        mask = zone.mask[y0:y1, x0:x1].astype(np.float32)
        cv.multiply(x0, y0, factor, mask)
        if topper_hex:
            # a diamond topper: a square cloth over the round table, corners falling over the front
            drop = np.clip(1.0 - np.abs(xs - cx) / max(1.0, 0.55 * w), 0.0, 1.0)
            limit = front_edge + drop * 0.35 * max(1.0, y1 - front_edge)
            topper = smoothstep(limit + 1.0, limit - 1.0, ys) * (ys > y0)
            tcol = hex_to_rgb01(topper_hex)
            tshade = (0.88 + 0.12 * np.cos(th)) * (1.0 - 0.12 * smoothstep(0.7, 1.0, (ys - y0) / np.maximum(1.0, limit - y0)))
            rgb = np.clip(tcol.reshape(1, 1, 3) * tshade[..., None], 0, 1).astype(np.float32)
            cv.blend(x0, y0, rgb, (topper * mask * 0.94).astype(np.float32))
        tables.append((cx, float(top[1]) if top else float(y0 + 0.3 * h), ppm, y1, w))
    return tables


def pillar_wrap(cv: Canvas, zone: ZoneGeom, color_hex: str, color2_hex: str, rng: np.random.Generator, *,
                ribbon_hex: str | None = None) -> list[tuple[float, float, float]]:
    """Wrap each pillar in fabric: a draped sleeve (vertical folds following the cylinder) gathered under a
    swag at the top, with a thin spiral ribbon. Returns ``(cx, y, width)`` anchors for floral clusters."""
    anchors = []
    c1 = hex_to_rgb01(color_hex)
    ribbon = hex_to_rgb01(ribbon_hex or color2_hex)
    for comp in zone.components(0.0003):
        x0, y0, x1, y1 = comp.bbox
        w, h = x1 - x0, y1 - y0
        if w < 4 or h < 1.5 * w:
            continue
        cx = (x0 + x1) / 2.0
        r = w / 2.0
        xs = (np.arange(x0, x1, dtype=np.float32) + 0.5)[None, :]
        ys = (np.arange(y0, y1, dtype=np.float32) + 0.5)[:, None]
        tx = np.clip((xs - cx) / max(1.0, r), -1.0, 1.0)
        th = np.arcsin(tx)
        t = (ys - y0) / max(1.0, h)
        cyl = 0.58 + 0.42 * np.sqrt(np.clip(1.0 - tx * tx, 0.0, 1.0))
        # vertical folds around the cylinder (foreshortened towards the silhouette), gathered near the top
        gather = 1.0 + 1.6 * smoothstep(0.12, 0.0, t)
        folds = 0.86 + 0.14 * np.sin(th * 7.0 * gather + float(rng.uniform(0, 6.28)))
        sheen = 0.16 * np.clip(np.sin(th * 7.0 * gather), 0.0, 1.0) ** 6
        mask = zone.mask[y0:y1, x0:x1].astype(np.float32)
        base = c1.reshape(1, 1, 3) * (cyl * folds)[..., None]
        sleeve = np.clip(base + (1.0 - base) * sheen[..., None], 0, 1).astype(np.float32)
        cv.blend(x0, y0, sleeve, (mask * 0.93).astype(np.float32))
        # thin spiral ribbon
        pitch = max(10.0, w * 3.2)
        direction = 1 if rng.random() < 0.5 else -1
        spiral = np.mod(direction * th / (2 * math.pi) + (ys - y0) / pitch, 1.0)
        band = smoothstep(0.0, 0.025, spiral) * smoothstep(0.11, 0.085, spiral) * smoothstep(0.08, 0.14, t)
        front = np.cos(th) > 0.05
        rib = np.clip(ribbon.reshape(1, 1, 3) * (0.6 + 0.4 * cyl)[..., None] + 0.12 * cyl[..., None] ** 8, 0, 1)
        cv.blend(x0, y0, rib.astype(np.float32), (band * front * mask).astype(np.float32))
        anchors.append((cx, y0 + 0.08 * h, float(w)))
        anchors.append((cx, y0 + 0.62 * h, float(w) * 0.8))
    return anchors


def stage_skirt(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, color_hex: str, rng: np.random.Generator) -> None:
    """Pleated fabric skirting on the front face of a stage zone."""
    recolor_window(cv, zone, color_hex, 1.0)
    x0, y0, x1, y1 = zone.bbox
    if x1 <= x0 or y1 <= y0:
        return
    ppm = scene.ppm((x0 + x1) / 2.0, y1)
    xs = (np.arange(x0, x1, dtype=np.float32) + 0.5)[None, :]
    ys = (np.arange(y0, y1, dtype=np.float32) + 0.5)[:, None]
    t = (ys - y0) / max(1.0, y1 - y0)
    pleat = 1.0 - 0.14 * (0.5 + 0.5 * np.cos(2 * math.pi * xs / max(2.5, 0.12 * ppm)))
    sw = 0.92 + 0.08 * np.sin(2 * math.pi * xs / max(6.0, 0.9 * ppm))
    factor = (pleat * sw * (1.0 - 0.12 * smoothstep(0.9, 1.0, t))).astype(np.float32)
    cv.multiply(x0, y0, np.broadcast_to(factor, (y1 - y0, x1 - x0)), zone.mask[y0:y1, x0:x1].astype(np.float32))
