"""Floor surfaces: aisle runners (recolor + satin sheen + trims + scattered petals) and carpets."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from app.ai.edit.common import hex_to_rgb01
from app.ai.edit.compositor.canvas import Canvas, smoothstep
from app.ai.edit.compositor.fabric import recolor_window
from app.ai.edit.compositor.sprites import bucket, petal, stamp
from app.ai.edit.zones import SceneGeom, ZoneGeom

__all__ = ["aisle_runner", "scatter_petals"]


def aisle_runner(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, runner_hex: str, rng: np.random.Generator, *,
                 trim_hex: str | None = None, petal_hex: Sequence[str] = (), petal_density: float = 0.0,
                 edge_petals: bool = True) -> None:
    """Re-dress an aisle: canonical recolor (keeps the floor shading), a satin centre sheen, metallic trims along
    both edges and petals scattered in ground-plane density (smaller and denser towards the horizon)."""
    recolor_window(cv, zone, runner_hex, 1.0, feather=1.2)
    rows = zone.rows()
    if rows.size == 0:
        return
    x0, y0, x1, y1 = zone.bbox
    left = zone.row_left[y0:y1].astype(np.float32)
    right = zone.row_right[y0:y1].astype(np.float32) + 1.0
    valid = (zone.row_left[y0:y1] >= 0)
    centre = (left + right) / 2.0
    half = np.maximum(1.0, (right - left) / 2.0)
    xs = (np.arange(x0, x1, dtype=np.float32) + 0.5)[None, :]
    rel = (xs - centre[:, None]) / half[:, None]
    mask = zone.mask[y0:y1, x0:x1].astype(np.float32)
    sheen = 1.0 + 0.07 * np.cos(np.clip(rel, -1, 1) * math.pi / 2.0) ** 4 - 0.05 * np.abs(rel) ** 6
    cv.multiply(x0, y0, sheen.astype(np.float32), mask)
    if trim_hex:
        ppm_rows = np.array([scene.ppm(c, y0 + i) for i, c in enumerate(centre)], dtype=np.float32)
        width = np.maximum(1.0, 0.055 * ppm_rows)[:, None]
        inset = (0.05 * ppm_rows)[:, None]
        dl = xs - left[:, None] - inset
        dr = right[:, None] - inset - xs
        band = (smoothstep(-0.5, 0.5, dl) * smoothstep(width + 0.5, width - 0.5, dl)
                + smoothstep(-0.5, 0.5, dr) * smoothstep(width + 0.5, width - 0.5, dr))
        band = np.clip(band, 0.0, 1.0) * valid[:, None]
        metal = hex_to_rgb01(trim_hex)
        across = np.clip(np.where(dl < dr, dl, dr) / width, 0.0, 1.0)  # 0..1 across each trim ribbon
        spec = np.exp(-(((across - 0.4) / 0.28) ** 2))
        shade = (0.72 + 0.28 * spec)[..., None]
        rgb = np.clip(metal.reshape(1, 1, 3) * shade + 0.25 * (1.0 - metal.reshape(1, 1, 3)) * spec[..., None] ** 4,
                      0.0, 1.0).astype(np.float32)
        cv.blend(x0, y0, rgb, (band * mask).astype(np.float32))
    if petal_hex and petal_density > 0:
        scatter_petals(cv, zone, scene, petal_hex, rng, density=petal_density, edges=edge_petals)


def scatter_petals(cv: Canvas, zone: ZoneGeom, scene: SceneGeom, colors: Sequence[str], rng: np.random.Generator, *,
                   density: float = 1.0, edges: bool = False, petal_m: float = 0.045) -> int:
    """Scatter petals uniformly over the *floor area* of a zone (perspective-correct density)."""
    rows = zone.rows()
    if rows.size == 0 or not colors:
        return 0
    left = zone.row_left[rows].astype(np.float64)
    right = zone.row_right[rows].astype(np.float64) + 1.0
    width_px = np.maximum(0.0, right - left)
    ppm = np.array([scene.ppm((l + r) / 2.0, y) for l, r, y in zip(left, right, rows, strict=True)])
    area_m2 = width_px / np.maximum(ppm, 1e-3) ** 2  # ground area per row (m² ≈ px / ppm²)
    total = float(area_m2.sum())
    if total <= 0:
        return 0
    n = int(min(4000, max(0, density * 22.0 * total)))
    if n == 0:
        return 0
    p = area_m2 / total
    idx = rng.choice(len(rows), size=n, p=p)
    count = 0
    for i in idx:
        y = rows[i] + rng.uniform(0, 1)
        if edges:
            b = rng.beta(0.45, 0.45)
            x = left[i] + b * width_px[i]
        else:
            x = left[i] + rng.uniform(0, 1) * width_px[i]
        size = petal_m * ppm[i] * rng.uniform(0.75, 1.25)
        if size < 1.6:
            continue
        sprite = petal(bucket(size), colors[int(rng.integers(0, len(colors)))], int(rng.integers(0, 12)))
        stamp(cv, sprite, x, y, tint=float(rng.uniform(0.85, 1.05)), opacity=0.95, obj=False)
        count += 1
    return count
