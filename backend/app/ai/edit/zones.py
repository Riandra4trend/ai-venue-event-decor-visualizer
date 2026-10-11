"""Zone-mask geometry shared by the preview editors (B5).

:class:`ZoneGeom` analyses one zone mask lazily (bounding box, connected components, per-column
top/bottom rows, per-row left/right extents); :class:`SceneGeom` combines the zones of a photo with the
single-view camera model of :mod:`app.imaging.geometry` and answers "how many pixels is one meter here",
with a plausible fallback when the camera is unknown or a row lies above the horizon.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import cv2
import numpy as np

from app.ai.base import CameraModel
from app.imaging.geometry import ground_point, pixels_per_meter_at, project_point

__all__ = ["Component", "SceneGeom", "ZoneGeom"]


@dataclass(frozen=True)
class Component:
    """A connected part of a zone mask: ``bbox = (x0, y0, x1, y1)`` (exclusive ends), pixel area, centroid."""

    bbox: tuple[int, int, int, int]
    area: int
    centroid: tuple[float, float]

    @property
    def width(self) -> int:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> int:
        return self.bbox[3] - self.bbox[1]


class ZoneGeom:
    """Lazy geometry of one zone mask (``HxW``; anything > 0 / True is inside)."""

    def __init__(self, zone_id: str, label: str, mask: np.ndarray) -> None:
        m = np.asarray(mask)
        if m.ndim == 3:
            m = m[..., 0]
        self.id = zone_id
        self.label = str(label or "other")
        self.mask: np.ndarray = m > (127 if m.dtype == np.uint8 and m.max(initial=0) > 1 else 0)
        self.h, self.w = self.mask.shape

    @cached_property
    def area(self) -> int:
        return int(np.count_nonzero(self.mask))

    @property
    def empty(self) -> bool:
        return self.area == 0

    @cached_property
    def bbox(self) -> tuple[int, int, int, int]:
        rows = np.flatnonzero(self.mask.any(axis=1))
        if rows.size == 0:
            return (0, 0, 0, 0)
        cols = np.flatnonzero(self.mask.any(axis=0))
        return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1

    @cached_property
    def centroid(self) -> tuple[float, float]:
        ys, xs = np.nonzero(self.mask)
        if ys.size == 0:
            return (self.w / 2.0, self.h / 2.0)
        return float(xs.mean()), float(ys.mean())

    @cached_property
    def u8(self) -> np.ndarray:
        return np.where(self.mask, np.uint8(255), np.uint8(0))

    def components(self, min_frac: float = 0.0005) -> list[Component]:
        """Connected components larger than ``min_frac`` of the image, biggest first."""
        key = round(float(min_frac), 6)
        cache: dict[float, list[Component]] = self.__dict__.setdefault("_components", {})
        if key in cache:
            return cache[key]
        if self.empty:
            cache[key] = []
            return []
        n, _, stats, cents = cv2.connectedComponentsWithStats(self.mask.astype(np.uint8), connectivity=8)
        min_area = max(4, int(min_frac * self.h * self.w))
        out = []
        for i in range(1, n):
            x, y, w, h, area = (int(v) for v in stats[i])
            if area < min_area:
                continue
            out.append(Component((x, y, x + w, y + h), area, (float(cents[i][0]), float(cents[i][1]))))
        out.sort(key=lambda c: -c.area)
        cache[key] = out
        return out

    @cached_property
    def col_bottom(self) -> np.ndarray:
        """Per column the last mask row (−1 where the column is empty)."""
        any_col = self.mask.any(axis=0)
        last = self.h - 1 - np.argmax(self.mask[::-1, :], axis=0)
        return np.where(any_col, last, -1).astype(np.int32)

    @cached_property
    def col_top(self) -> np.ndarray:
        any_col = self.mask.any(axis=0)
        first = np.argmax(self.mask, axis=0)
        return np.where(any_col, first, -1).astype(np.int32)

    @cached_property
    def row_left(self) -> np.ndarray:
        any_row = self.mask.any(axis=1)
        first = np.argmax(self.mask, axis=1)
        return np.where(any_row, first, -1).astype(np.int32)

    @cached_property
    def row_right(self) -> np.ndarray:
        any_row = self.mask.any(axis=1)
        last = self.w - 1 - np.argmax(self.mask[:, ::-1], axis=1)
        return np.where(any_row, last, -1).astype(np.int32)

    def row_extent(self, y: float) -> tuple[float, float] | None:
        """Left/right mask columns on row ``y`` (nearest non-empty row within ±3 px)."""
        yi = int(round(y))
        for dy in (0, 1, -1, 2, -2, 3, -3):
            r = yi + dy
            if 0 <= r < self.h and self.row_left[r] >= 0:
                return float(self.row_left[r]), float(self.row_right[r] + 1)
        return None

    def rows(self) -> np.ndarray:
        return np.flatnonzero(self.row_left >= 0)


class SceneGeom:
    """Zones of one image + the camera; pixel ↔ meter helpers with robust fallbacks."""

    def __init__(self, width: int, height: int, camera: CameraModel | None, zones: Mapping[str, ZoneGeom]) -> None:
        self.w = int(width)
        self.h = int(height)
        cam = camera
        if cam is not None and (cam.width, cam.height) != (self.w, self.h):
            try:
                cam = cam.scaled_to(self.w, self.h)
            except ValueError:
                cam = None
        self.cam: CameraModel = cam or CameraModel(width=self.w, height=self.h)
        self.zones: dict[str, ZoneGeom] = dict(zones)

    @classmethod
    def from_masks(cls, width: int, height: int, camera: CameraModel | None, masks: Mapping[str, np.ndarray],
                   labels: Mapping[str, str]) -> SceneGeom:
        zones = {}
        for zid, mask in masks.items():
            m = np.asarray(mask)
            if m.shape[:2] != (int(height), int(width)):
                m = cv2.resize(m.astype(np.uint8), (int(width), int(height)), interpolation=cv2.INTER_NEAREST)
            zones[zid] = ZoneGeom(zid, labels.get(zid, "other"), m)
        return cls(width, height, camera, zones)

    # --- zones ---------------------------------------------------------------------------------
    def by_label(self, label: str, ids: Iterable[str] | None = None) -> list[ZoneGeom]:
        allowed = set(ids) if ids is not None else None
        out = [z for z in self.zones.values()
               if z.label == label and not z.empty and (allowed is None or z.id in allowed)]
        out.sort(key=lambda z: -z.area)
        return out

    # --- metric helpers ------------------------------------------------------------------------
    def _fallback_ppm(self, y: float) -> float:
        t = min(1.0, max(0.0, y / max(1.0, self.h)))
        return self.h * (0.035 + 0.13 * t * t)

    def ppm(self, x: float, y: float) -> float:
        """Pixels per meter for something standing on the floor at image point ``(x, y)``."""
        value = pixels_per_meter_at(float(y), self.cam, float(x))
        lo, hi = 0.012 * self.h, 0.65 * self.h
        if not value > lo:
            return max(lo, self._fallback_ppm(y))
        return float(min(hi, value))

    def height_px(self, height_m: float, x: float, y: float, *, lo: float = 0.02, hi: float = 0.92) -> float:
        """Pixel height of an object ``height_m`` tall standing at ``(x, y)`` (clamped to the image)."""
        return float(np.clip(height_m * self.ppm(x, y), lo * self.h, hi * self.h))

    def table_top_center(self, x: float, y_bottom: float, *, table_height_m: float = 0.76,
                         radius_m: float = 0.85) -> tuple[float, float] | None:
        """Image point of the centre of a round table top whose skirt touches the floor at ``(x, y_bottom)``."""
        gp = ground_point(float(x), float(y_bottom), self.cam)
        if gp is None:
            return None
        gx, gz = gp
        projected = project_point(gx, table_height_m, gz + radius_m, self.cam)
        if projected is None:
            return None
        u, v = projected
        if not (0 <= v < self.h):
            return None
        return float(u), float(v)

    def column_ppm(self, zone: ZoneGeom) -> np.ndarray:
        """Per-column pixels per meter of a vertical surface from its floor-contact row (smoothed)."""
        bottom = zone.col_bottom.astype(np.float64)
        valid = bottom >= 0
        out = np.zeros(self.w, dtype=np.float64)
        if not valid.any():
            return out
        xs = np.arange(self.w, dtype=np.float64)
        ppm = np.array([self.ppm(x, b + 1.0) if v else 0.0 for x, b, v in zip(xs, bottom, valid, strict=True)])
        idx = np.flatnonzero(valid)
        # Occluded bases (tables in front) give rows that are too high → too few px/m; take a running max.
        filled = np.interp(xs, idx, ppm[idx])
        k = max(3, (self.w // 40) | 1)
        smoothed = cv2.dilate(filled.reshape(1, -1).astype(np.float32), np.ones((1, k), np.uint8)).ravel()
        smoothed = cv2.blur(smoothed.reshape(1, -1), (k, 1)).ravel()
        return smoothed.astype(np.float64)

    def describe(self) -> dict[str, Any]:
        return {"width": self.w, "height": self.h, "camera": self.cam.to_dict(),
                "zones": {z.id: {"label": z.label, "area": z.area} for z in self.zones.values()}}
