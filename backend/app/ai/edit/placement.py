"""Where catalog reference cut-outs go on a venue photo (catalog mode, ARCHITECTURE §5.3 / §5.6).

``plan_placements`` turns the request's :class:`~app.ai.base.RefImage` list into concrete placements:

* **explicit** — a ``PlacedItem`` in photo space: ``placement = {u, v, scale, rotation_deg}`` is the
  normalized floor-contact point; the height follows the item's real height through the ground-plane
  camera (``object_pixel_height``) times ``scale``;
* **automatic** — by category and the selected zones: an arch at the far part of the aisle (or the
  entrance / stage front), flower stands in pairs along the aisle sides, a backdrop panel centred on the
  backdrop zone, centerpieces on table tops, a chandelier under the ceiling, signage beside the entrance…
  Automatic placements only use zones that are selected for editing (and the reference's target zone
  when the brief names one).
* **material** — items that dress a surface rather than stand somewhere (aisle runner, carpet, table
  linen, chair covers, ceiling drape) are not pasted; editors use their color for that zone.

Placements are deterministic (no randomness) so every editor — and the catalog-fidelity check that crops
the output at the same spots — agree on where each item is. Drawing order is ascending base row (far
items first, §5.3).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from app.ai.base import RefImage
from app.ai.edit.common import labels_for_key
from app.ai.edit.zones import SceneGeom, ZoneGeom

__all__ = [
    "DEFAULT_SIZES",
    "MATERIAL_CATEGORIES",
    "Placement",
    "crop_to_alpha",
    "dominant_hex",
    "placement_footprint",
    "plan_placements",
    "prepare_references",
    "render_placement",
]

#: Default real height / width (m) per item category when the asset has no measured size.
DEFAULT_SIZES: dict[str, tuple[float, float]] = {
    "arch": (2.4, 2.2), "gate": (2.8, 2.6), "flower_stand": (1.5, 0.6), "centerpiece": (0.45, 0.5),
    "backdrop": (2.6, 3.0), "chandelier": (1.0, 1.0), "lighting": (1.4, 0.4), "signage": (1.6, 0.7),
    "florals": (0.8, 0.9), "props": (1.0, 0.8), "furniture": (1.0, 1.6), "pelaminan": (2.4, 4.0),
    "stage": (1.0, 4.0), "chair": (0.95, 0.45), "table": (0.76, 1.6), "other": (1.0, 0.8),
}

#: Categories that dress a surface (their colour is used; the cut-out is not pasted).
MATERIAL_CATEGORIES: dict[str, tuple[str, ...]] = {
    "aisle_runner": ("aisle", "carpet", "floor"),
    "carpet": ("carpet", "floor", "aisle"),
    "table_linen": ("table",),
    "chair": ("chair",),
    "chair_cover": ("chair",),
    "ceiling_drape": ("ceiling",),
    "table": ("table",),
}

#: Zone labels where an object of a category may stand, in order of preference.
CATEGORY_ZONES: dict[str, tuple[str, ...]] = {
    "arch": ("aisle", "entrance", "stage", "pelaminan", "backdrop"),
    "gate": ("entrance", "aisle", "door"),
    "flower_stand": ("aisle", "stage", "pelaminan", "backdrop", "entrance"),
    "backdrop": ("backdrop", "pelaminan", "stage", "wall"),
    "centerpiece": ("table",),
    "chandelier": ("ceiling",),
    "lighting": ("stage", "aisle", "pelaminan", "wall"),
    "signage": ("entrance", "aisle", "carpet", "floor"),
    "florals": ("stage", "pelaminan", "backdrop", "aisle", "entrance", "table"),
    "props": ("stage", "pelaminan", "aisle", "entrance"),
    "furniture": ("pelaminan", "stage"),
    "pelaminan": ("pelaminan", "stage", "backdrop"),
    "stage": ("stage", "pelaminan"),
    "other": ("stage", "aisle", "entrance", "pelaminan"),
}

_MAX_CENTERPIECES = 12
_MAX_STANDS = 8


@dataclass
class Placement:
    """One reference drawn on the photo (``kind="object"``) or used as a surface color (``"material"``)."""

    ref_index: int
    item_id: str | None
    category: str
    kind: str  # object | material
    zone_id: str | None
    base_x: float = 0.0
    base_y: float = 0.0
    height_px: float = 0.0
    width_px: float = 0.0
    rotation_deg: float = 0.0
    anchor: str = "bottom"  # bottom (floor contact) | top (hanging)
    explicit: bool = False

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        """Unrotated pixel box ``(x0, y0, x1, y1)`` (exclusive ends, may exceed the image)."""
        x0 = int(math.floor(self.base_x - self.width_px / 2.0))
        x1 = int(math.ceil(self.base_x + self.width_px / 2.0))
        if self.anchor == "top":
            y0 = int(math.floor(self.base_y))
            y1 = int(math.ceil(self.base_y + self.height_px))
        else:
            y0 = int(math.floor(self.base_y - self.height_px))
            y1 = int(math.ceil(self.base_y))
        return x0, y0, x1, y1

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref_index": self.ref_index, "item_id": self.item_id, "category": self.category, "kind": self.kind,
            "zone_id": self.zone_id, "base": [round(self.base_x, 1), round(self.base_y, 1)],
            "size": [round(self.width_px, 1), round(self.height_px, 1)], "rotation_deg": round(self.rotation_deg, 2),
            "anchor": self.anchor, "explicit": self.explicit, "bbox": list(self.bbox),
        }


# ---------------------------------------------------------------------------------------------
# cut-out helpers
# ---------------------------------------------------------------------------------------------
def crop_to_alpha(rgba: np.ndarray, threshold: int = 8) -> np.ndarray:
    """Crop an RGBA cut-out to the bounding box of its visible pixels (unchanged if empty)."""
    arr = np.asarray(rgba)
    if arr.ndim != 3 or arr.shape[2] != 4:
        if arr.ndim == 3 and arr.shape[2] == 3:
            arr = np.dstack([arr, np.full(arr.shape[:2], 255, np.uint8)])
        else:
            raise ValueError("expected an RGBA cut-out")
    visible = arr[..., 3] > threshold
    rows = np.flatnonzero(visible.any(axis=1))
    if rows.size == 0:
        return arr.copy()
    cols = np.flatnonzero(visible.any(axis=0))
    return np.ascontiguousarray(arr[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1])


def prepare_references(refs: Sequence[RefImage], max_side: int = 900) -> list[RefImage]:
    """Cut-outs cropped to their visible pixels and limited to ``max_side`` (what every editor and the
    fidelity check use, so that placements computed anywhere agree)."""
    out = []
    for ref in refs or []:
        if ref.rgba is None:
            continue
        rgba = crop_to_alpha(np.asarray(ref.rgba))
        if max(rgba.shape[:2]) > max_side:
            scale = max_side / float(max(rgba.shape[:2]))
            rgba = cv2.resize(rgba, (max(1, round(rgba.shape[1] * scale)), max(1, round(rgba.shape[0] * scale))),
                              interpolation=cv2.INTER_AREA)
        out.append(RefImage(name=ref.name, rgba=rgba, category=ref.category, real_size=ref.real_size,
                            item_id=ref.item_id, variant_id=ref.variant_id, target_zone=ref.target_zone,
                            placement=ref.placement))
    return out


def dominant_hex(rgba: np.ndarray) -> str | None:
    """Dominant color of the visible pixels of a cut-out (``None`` when fully transparent)."""
    from app.imaging.color import extract_palette

    arr = np.asarray(rgba)
    if arr.ndim != 3 or arr.shape[2] != 4 or not (arr[..., 3] > 127).any():
        return None
    small = arr
    if max(arr.shape[:2]) > 160:
        scale = 160.0 / max(arr.shape[:2])
        small = cv2.resize(arr, (max(1, round(arr.shape[1] * scale)), max(1, round(arr.shape[0] * scale))),
                           interpolation=cv2.INTER_AREA)
    pal = extract_palette(small, k=3, mask=small[..., 3] > 127)
    return pal[0]["hex"] if pal else None


def _real_size(ref: RefImage, aspect: float) -> tuple[float, float]:
    """(height_m, width_m) of a reference from its real size, else the category default."""
    size = ref.real_size or {}
    height = _num(size.get("height_m"))
    width = _num(size.get("width_m"))
    dh, dw = DEFAULT_SIZES.get(ref.category, DEFAULT_SIZES["other"])
    if height is None and width is not None and aspect > 0:
        height = width / aspect
    if height is None:
        height = dh
    if width is None:
        width = height * aspect if aspect > 0 else dw
    return float(height), float(width)


def _num(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def render_placement(rgba: np.ndarray, placement: Placement) -> tuple[np.ndarray, int, int] | None:
    """The cut-out scaled (and rotated) for ``placement`` → ``(rgba uint8 patch, x0, y0)`` in image pixels."""
    src = np.asarray(rgba)
    h_px = max(1, int(round(placement.height_px)))
    w_px = max(1, int(round(placement.width_px)))
    if h_px < 2 or w_px < 2:
        return None
    interp = cv2.INTER_AREA if h_px < src.shape[0] else cv2.INTER_CUBIC
    # premultiply so that transparent pixels do not bleed their color into the edges
    a = src[..., 3:4].astype(np.float32) / 255.0
    pm = np.dstack([src[..., :3].astype(np.float32) * a, src[..., 3:4].astype(np.float32)])
    patch = cv2.resize(pm, (w_px, h_px), interpolation=interp)
    x0, y0, _, _ = placement.bbox
    if abs(placement.rotation_deg) > 0.25:
        pivot = (w_px / 2.0, float(h_px) if placement.anchor == "bottom" else 0.0)
        diag = int(math.ceil(math.hypot(w_px, h_px)))
        pad_x = (diag - w_px) // 2 + 2
        pad_y = (diag - h_px) // 2 + 2
        big = cv2.copyMakeBorder(patch, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
        center = (pivot[0] + pad_x, pivot[1] + pad_y)
        mat = cv2.getRotationMatrix2D(center, -placement.rotation_deg, 1.0)
        patch = cv2.warpAffine(big, mat, (big.shape[1], big.shape[0]), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
        x0 -= pad_x
        y0 -= pad_y
    alpha = np.clip(patch[..., 3], 0, 255)
    with np.errstate(divide="ignore", invalid="ignore"):
        rgb = np.where(alpha[..., None] > 1e-3, patch[..., :3] / np.maximum(alpha[..., None] / 255.0, 1e-6), 0.0)
    out = np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8)
    return out, x0, y0


def placement_footprint(rgba: np.ndarray, placement: Placement, shape: tuple[int, int]) -> np.ndarray:
    """Binary (0/255) footprint of a drawn placement in an image of ``shape = (H, W)``."""
    h, w = shape
    out = np.zeros((h, w), np.uint8)
    rendered = render_placement(rgba, placement)
    if rendered is None:
        return out
    patch, x0, y0 = rendered
    ph, pw = patch.shape[:2]
    xa, ya = max(0, x0), max(0, y0)
    xb, yb = min(w, x0 + pw), min(h, y0 + ph)
    if xb <= xa or yb <= ya:
        return out
    sub = patch[ya - y0 : yb - y0, xa - x0 : xb - x0, 3]
    out[ya:yb, xa:xb] = np.where(sub > 24, 255, 0).astype(np.uint8)
    return out


# ---------------------------------------------------------------------------------------------
# planning
# ---------------------------------------------------------------------------------------------
def _target_zones(geom: SceneGeom, targets: set[str], labels: Sequence[str]) -> list[ZoneGeom]:
    for label in labels:
        zones = geom.by_label(label, targets)
        if zones:
            return zones
    return []


def _labels_for_ref(ref: RefImage, category_labels: Sequence[str]) -> list[str]:
    if ref.target_zone:
        named = list(labels_for_key(ref.target_zone))
        # keep the category order among the zone labels the brief names
        ordered = [lab for lab in category_labels if lab in named] + [lab for lab in named if lab not in category_labels]
        return ordered or named
    return list(category_labels)


def _aisle_rows(zone: ZoneGeom) -> np.ndarray:
    rows = zone.rows()
    return rows if rows.size else np.array([zone.bbox[1]], dtype=np.int64)


def _object(ref_index: int, ref: RefImage, zone: ZoneGeom | None, x: float, y: float, h_px: float, aspect: float,
            *, anchor: str = "bottom", rotation: float = 0.0, explicit: bool = False) -> Placement:
    return Placement(ref_index, ref.item_id, ref.category, "object", zone.id if zone else None, float(x), float(y),
                     float(h_px), float(max(1.0, h_px * aspect)), rotation, anchor, explicit)


def plan_placements(
    refs: Sequence[RefImage],
    geom: SceneGeom,
    targets: Iterable[str],
    *,
    auto: bool = True,
) -> list[Placement]:
    """Placements for ``refs`` (see the module docstring), sorted far → near (ascending base row).

    :param targets: ids of the zones selected for editing (automatic placements only use these).
    :param auto: ``False`` → only explicit photo placements (region edits).
    """
    target_set = set(targets)
    out: list[Placement] = []
    used_tables: set[tuple[int, int]] = set()
    stand_slots: dict[str, int] = {}
    for index, ref in enumerate(refs):
        if ref.rgba is None or np.asarray(ref.rgba).ndim != 3:
            continue
        rgba = np.asarray(ref.rgba)
        aspect = rgba.shape[1] / max(1, rgba.shape[0])
        height_m, _ = _real_size(ref, aspect)
        if ref.placement:
            try:
                u = float(ref.placement.get("u"))
                v = float(ref.placement.get("v"))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(u) and math.isfinite(v)):
                continue
            scale = ref.placement.get("scale", 1.0)
            if isinstance(scale, (list, tuple)):
                scale = scale[0] if scale else 1.0
            scale_f = _num(scale) or 1.0
            rot = _num(abs(float(ref.placement.get("rotation_deg") or 0.0))) or 0.0
            rot = math.copysign(rot, float(ref.placement.get("rotation_deg") or 0.0))
            x, y = u * geom.w, v * geom.h
            h_px = geom.height_px(height_m, x, y) * max(0.05, min(20.0, scale_f))
            h_px = float(min(h_px, 1.5 * geom.h))
            out.append(_object(index, ref, None, x, y, h_px, aspect, rotation=rot, explicit=True))
            continue
        if not auto:
            continue
        if ref.category in MATERIAL_CATEGORIES:
            zones = _target_zones(geom, target_set, _labels_for_ref(ref, MATERIAL_CATEGORIES[ref.category]))
            if zones:
                out.append(Placement(index, ref.item_id, ref.category, "material", zones[0].id))
            continue
        labels = _labels_for_ref(ref, CATEGORY_ZONES.get(ref.category, CATEGORY_ZONES["other"]))
        zones = _target_zones(geom, target_set, labels)
        if not zones:
            continue
        zone = zones[0]
        out.extend(_auto(index, ref, zone, geom, height_m, aspect, used_tables, stand_slots))
    out.sort(key=lambda p: (p.base_y + (0 if p.anchor == "bottom" else -geom.h), p.ref_index))
    return out


def _auto(index: int, ref: RefImage, zone: ZoneGeom, geom: SceneGeom, height_m: float, aspect: float,
          used_tables: set[tuple[int, int]], stand_slots: dict[str, int]) -> list[Placement]:
    x0, y0, x1, y1 = zone.bbox
    cat = ref.category
    label = zone.label
    if cat in ("arch", "gate") or (label == "entrance" and cat in ("florals", "props", "other")):
        if label == "aisle":
            rows = _aisle_rows(zone)
            top, bottom = int(rows[0]), int(rows[-1])
            limit = top + 0.5 * (bottom - top)
            chosen = None
            for y in rows:
                if y > limit:
                    break
                ext = zone.row_extent(y)
                if ext is None:
                    continue
                cx = (ext[0] + ext[1]) / 2.0
                if geom.height_px(height_m, cx, y + 1) >= 0.24 * geom.h:
                    chosen = (cx, float(y) + 1.0)
                    break
            if chosen is None:
                y = float(rows[min(len(rows) - 1, int(0.5 * (len(rows) - 1)))])
                ext = zone.row_extent(y) or (x0, x1)
                chosen = ((ext[0] + ext[1]) / 2.0, y + 1.0)
            cx, by = chosen
        else:
            cx, by = _bottom_center(zone)
        return [_object(index, ref, zone, cx, by, geom.height_px(height_m, cx, by), aspect)]
    if cat == "flower_stand":
        slot = stand_slots.get(zone.id, 0)
        stand_slots[zone.id] = slot + 1
        if label == "aisle":
            rows = _aisle_rows(zone)
            top, bottom = int(rows[0]), int(rows[-1])
            fractions = (0.18, 0.42, 0.66, 0.85)
            pair = slot // 2
            if pair >= len(fractions) or slot >= _MAX_STANDS:
                return []
            y = top + fractions[pair] * (bottom - top)
            ext = zone.row_extent(y)
            if ext is None:
                return []
            ppm = geom.ppm((ext[0] + ext[1]) / 2.0, y)
            x = ext[0] - 0.35 * ppm if slot % 2 == 0 else ext[1] + 0.35 * ppm
            return [_object(index, ref, zone, x, y, geom.height_px(height_m, x, y), aspect)]
        if slot >= 2:
            return []
        bx, by = _bottom_center(zone)
        x = x0 + 0.08 * (x1 - x0) if slot == 0 else x1 - 0.08 * (x1 - x0)
        return [_object(index, ref, zone, x, by, geom.height_px(height_m, x, by), aspect)]
    if cat == "centerpiece":
        out = []
        for comp in zone.components(0.0004)[:_MAX_CENTERPIECES]:
            key = (comp.bbox[0], comp.bbox[1])
            if key in used_tables:
                continue
            used_tables.add(key)
            cx = (comp.bbox[0] + comp.bbox[2]) / 2.0
            top = geom.table_top_center(cx, comp.bbox[3])
            ty = top[1] if top is not None else comp.bbox[1] + 0.3 * comp.height
            ty = float(min(max(ty, comp.bbox[1] + 2), comp.bbox[3] - 2))
            h_px = min(geom.height_px(height_m, cx, comp.bbox[3]), 0.9 * comp.height)
            out.append(_object(index, ref, zone, cx, ty, h_px, aspect))
        return out
    if cat in ("backdrop", "pelaminan", "stage", "furniture") and label in ("backdrop", "pelaminan", "stage", "wall"):
        bw, bh = x1 - x0, y1 - y0
        h_px = 0.94 * bh
        if h_px * aspect > 1.05 * bw:
            h_px = 1.05 * bw / max(aspect, 1e-6)
        return [_object(index, ref, zone, (x0 + x1) / 2.0, float(y1), h_px, aspect)]
    if cat == "chandelier" and label == "ceiling":
        rows = zone.rows()
        y = float(rows[int(0.45 * (len(rows) - 1))]) if rows.size else (y0 + y1) / 2.0
        ext = zone.row_extent(y) or (x0, x1)
        h_px = float(np.clip(0.16 * geom.h, 12, 0.4 * geom.h))
        return [_object(index, ref, zone, (ext[0] + ext[1]) / 2.0, y, h_px, aspect, anchor="top")]
    if cat == "signage":
        if label == "aisle":
            rows = _aisle_rows(zone)
            y = float(rows[int(0.8 * (len(rows) - 1))])
            ext = zone.row_extent(y) or (x0, x1)
            x = ext[0] - 0.7 * geom.ppm(ext[0], y)
        else:
            x, y = x0 + 0.15 * (x1 - x0), float(y1)
        return [_object(index, ref, zone, x, y, geom.height_px(height_m, x, y), aspect)]
    # florals, props, lighting, other: a pair at the front corners of a stage-like zone, else the centre
    slot = stand_slots.get(f"{zone.id}:{cat}", 0)
    stand_slots[f"{zone.id}:{cat}"] = slot + 1
    if slot >= 2:
        return []
    if label in ("stage", "pelaminan", "backdrop"):
        x = x0 + 0.1 * (x1 - x0) if slot == 0 else x1 - 0.1 * (x1 - x0)
        y = float(y1)
    else:
        x, y = _bottom_center(zone)
        if slot == 1:
            return []
    return [_object(index, ref, zone, x, y, geom.height_px(height_m, x, y), aspect)]


def _bottom_center(zone: ZoneGeom) -> tuple[float, float]:
    x0, y0, x1, y1 = zone.bbox
    cx = (x0 + x1) / 2.0
    col = int(min(max(round(cx), 0), zone.w - 1))
    bottom = zone.col_bottom[col]
    return cx, float(bottom + 1 if bottom >= 0 else y1)
