"""Compose one decorated variation from the zone plan (the heart of the ``compositor`` edit provider).

Order of drawing (back to front): surface treatments (floors, walls, backdrops, ceiling, tables, pillars,
chairs) → mood grade on lit surfaces → light effects (uplights, canopy fairy lights, chandeliers) →
free-standing objects sorted by their floor-contact row (far first; flower stands, arches, centerpieces,
signage, catalog cut-outs) → region edit → small lights (candles). Finally every change is confined to the
edit mask plus the drawn object footprints (soft inward edge on surfaces, crisp edges on objects) and the
edited pixels are reported in ``meta["edited_mask"]``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from app.ai.base import EditRequest, RefImage
from app.ai.edit.common import (
    DEFAULT_ELEMENTS,
    DecorPalette,
    element_color,
    element_colors,
    element_density,
    element_flower_types,
    hex_to_rgb01,
    normalize_brief,
    parse_element,
    zone_match_rank,
)
from app.ai.edit.compositor import fabric, florals, lighting, objects, surfaces
from app.ai.edit.compositor.canvas import Canvas
from app.ai.edit.compositor.florals import FlowerPicker
from app.ai.edit.compositor.region import render_region
from app.ai.edit.placement import Placement, dominant_hex
from app.ai.edit.zones import SceneGeom, ZoneGeom

__all__ = ["Target", "build_targets", "render_variation"]

#: element → catalog categories whose cut-outs replace the procedural stand-in in the same zone
ELEMENT_CATEGORIES: dict[str, frozenset[str]] = {
    "flowers": frozenset({"flower_stand", "florals"}),
    "entrance_gate": frozenset({"arch", "gate"}),
    "centerpiece": frozenset({"centerpiece"}),
    "backdrop": frozenset({"backdrop", "pelaminan"}),
    "signage": frozenset({"signage"}),
    "lighting": frozenset({"chandelier"}),
    "photo_booth": frozenset({"backdrop"}),
}
#: element → material category whose catalog color dresses the procedural element
ELEMENT_MATERIAL: dict[str, str] = {
    "aisle_runner": "aisle_runner", "carpet": "carpet", "table_linen": "table_linen", "chair": "chair",
    "ceiling_drapery": "ceiling_drape",
}
_SURFACE_ORDER = {"carpet": 0, "floor": 0, "aisle": 1, "wall": 2, "window": 2, "door": 2, "backdrop": 3,
                  "pelaminan": 4, "stage": 4, "ceiling": 5, "pillar": 6, "table": 7, "chair": 8, "entrance": 9,
                  "other": 10}
_DENSITY = {"low": 0.75, "medium": 1.0, "high": 1.3}


@dataclass
class Target:
    """A zone selected for editing and the elements to render on it."""

    zone: ZoneGeom
    key: str
    elements: list[dict[str, Any]] = field(default_factory=list)
    explicit: bool = True  # elements came from the brief / request (not label defaults)


def build_targets(req: EditRequest, scene: SceneGeom, brief: Mapping[str, Any]) -> tuple[list[Target], ZoneGeom | None]:
    """Targets from ``brief["zone_plan"]`` (set by the pipeline) or derived from the edit mask + brief zones."""
    region = scene.zones.get("region")
    plan = req.brief.get("zone_plan") if isinstance(req.brief, Mapping) else None
    targets: list[Target] = []
    if (req.mode or "") == "region_edit" and not isinstance(plan, Mapping):
        plan = {}  # a region edit never decorates other zones unless the plan names them
    if isinstance(plan, Mapping):
        for zid, entry in plan.items():
            zone = scene.zones.get(str(zid))
            if zone is None or zone.empty or zid == "region":
                continue
            entry = entry if isinstance(entry, Mapping) else {}
            elements = [e for e in (parse_element(x) for x in entry.get("elements") or []) if e]
            targets.append(Target(zone, str(entry.get("key") or zone.label), elements, bool(elements)))
    else:
        edit = np.asarray(req.edit_mask) > 0 if req.edit_mask is not None else None
        zones_brief = brief.get("zones") or {}
        for zone in scene.zones.values():
            if zone.id == "region" or zone.empty:
                continue
            if edit is not None and edit.shape == zone.mask.shape:
                inside = np.count_nonzero(edit & zone.mask) / max(1, zone.area)
                if inside < 0.5:
                    continue
            elements: list[dict[str, Any]] = []
            best = 0
            for key, entry in zones_brief.items():
                rank = zone_match_rank(key, zone.label, None)
                if rank and rank >= best:
                    if rank > best:
                        elements = []
                    best = rank
                    elements += list(entry.get("elements") or [])
            targets.append(Target(zone, zone.label, elements, bool(elements)))
    return targets, (region if region is not None and not region.empty else None)


@dataclass
class _Ctx:
    req: EditRequest
    scene: SceneGeom
    cv: Canvas
    pal: DecorPalette
    rng: np.random.Generator
    brief: dict[str, Any]
    style: int
    mode: str
    refs: list[RefImage]
    placements: list[Placement]
    density: float
    deferred: list[tuple[float, Callable[[], None]]] = field(default_factory=list)
    small_lights: list[Callable[[], None]] = field(default_factory=list)
    lights: list[Callable[[], None]] = field(default_factory=list)
    fairy: list[tuple[np.ndarray, float, ZoneGeom | None]] = field(default_factory=list)
    lit_zones: list[ZoneGeom] = field(default_factory=list)
    drawn: list[dict[str, Any]] = field(default_factory=list)
    table_tops: dict[str, list[tuple[float, float, float, int, int]]] = field(default_factory=dict)

    @property
    def evening(self) -> bool:
        return self.brief.get("mood") == "evening"

    def picker(self, el: Mapping[str, Any] | None = None) -> FlowerPicker:
        colors = [c for c in element_colors(el)] if el else []
        types = element_flower_types(el) if el else []
        return FlowerPicker(self.pal.flower_mix(colors, types), self.rng)

    def material_color(self, zone_id: str, category: str) -> str | None:
        for p in self.placements:
            if p.kind == "material" and p.zone_id == zone_id and p.category == category:
                ref = self.refs[p.ref_index]
                return dominant_hex(ref.rgba)
        return None

    def zone_has_objects(self, zone_id: str, categories: frozenset[str]) -> bool:
        return any(p.kind == "object" and p.zone_id == zone_id and p.category in categories for p in self.placements)

    def defer(self, base_y: float, fn: Callable[[], None]) -> None:
        self.deferred.append((float(base_y), fn))


def render_variation(
    req: EditRequest,
    scene: SceneGeom,
    refs: Sequence[RefImage],
    placements: Sequence[Placement],
    targets: Sequence[Target],
    region: ZoneGeom | None,
    *,
    seed: int,
    style: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Render one variation → ``(rgb uint8, meta)``."""
    brief = normalize_brief(req.brief)
    if req.palette:
        from app.ai.edit.common import apply_overrides

        brief = apply_overrides(brief, palette=req.palette)
    rng = np.random.default_rng(int(seed) % (2**32))
    pal = DecorPalette.build(brief, style)
    densities = [_DENSITY.get(f.get("density"), 1.0) for f in brief.get("flowers") or []]
    ctx = _Ctx(req=req, scene=scene, cv=Canvas(req.image), pal=pal, rng=rng, brief=brief, style=style,
               mode=req.mode or "catalog", refs=list(refs), placements=list(placements),
               density=float(np.mean(densities)) if densities else 1.0)
    for target in sorted(targets, key=lambda t: _SURFACE_ORDER.get(t.zone.label, 10)):
        elements = list(target.elements)
        if not elements:
            covered = any(p.zone_id == target.zone.id for p in ctx.placements)
            if ctx.mode == "catalog" and covered:
                elements = []
            else:
                elements = [{"element": e, "params": {}, "catalog_item_ids": [], "notes": ""}
                            for e in DEFAULT_ELEMENTS.get(target.zone.label, ("flowers",))]
        names = {e["element"] for e in elements}
        for el in sorted(elements, key=lambda e: _ELEMENT_ORDER.get(e["element"], 50)):
            handler = _HANDLERS.get(el["element"])
            if handler is None:
                continue
            if ctx.zone_has_objects(target.zone.id, ELEMENT_CATEGORIES.get(el["element"], frozenset())):
                continue  # the vendor's catalog item stands in for the procedural element
            handler(ctx, target, el, names)
            ctx.drawn.append({"zone_id": target.zone.id, "label": target.zone.label, "element": el["element"]})
    _mood_and_lights(ctx)
    # catalog cut-outs join the free-standing objects, ordered by their floor-contact row
    mood_gain = np.array([0.95, 0.93, 0.9], np.float32) if ctx.evening else None
    for p in ctx.placements:
        if p.kind != "object":
            continue
        ref = ctx.refs[p.ref_index]
        ctx.defer(p.base_y if p.anchor == "bottom" else p.base_y - scene.h,
                  lambda ref=ref, p=p: objects.paste_reference(ctx.cv, ref.rgba, p, mood_gain=mood_gain))
    for _, fn in sorted(ctx.deferred, key=lambda t: t[0]):
        fn()
    region_info = None
    if region is not None and req.region_instruction:
        region_info = render_region(ctx.cv, region, req.region_instruction, pal, scene, ctx.refs, rng)
    for fn in ctx.small_lights:
        fn()
    _confine(ctx, region)
    out, edited, obj = ctx.cv.finish()
    meta = {
        "edited_mask": edited,
        "object_mask": obj,
        "placements": [p.to_dict() for p in ctx.placements],
        "elements": ctx.drawn,
        "style": style,
        "palette": {"fabric": pal.fabric, "fabric2": pal.fabric2, "metal": pal.metal, "linen": pal.linen,
                    "runner": pal.runner, "uplight": pal.uplight, "flowers": [f.hex for f in pal.flowers]},
    }
    if region_info is not None:
        meta["region"] = region_info
    return out, meta


def _confine(ctx: _Ctx, region: ZoneGeom | None) -> None:
    """Keep every change inside (edit mask ∪ drawn objects); surfaces fade over ~3 px at the mask border."""
    cv = ctx.cv
    edit = np.asarray(ctx.req.edit_mask) if ctx.req.edit_mask is not None else None
    if edit is None or edit.shape[:2] != (cv.h, cv.w):
        return
    edit_u8 = np.where(edit > 0, np.uint8(255), np.uint8(0))
    if region is not None:
        edit_u8 = np.maximum(edit_u8, region.u8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    grown = cv2.dilate(edit_u8, k)
    allowed = lighting.inward_alpha(grown > 0, 3.0)
    allowed = np.maximum(allowed, cv.objects.astype(np.float32))
    base = cv.base.astype(np.float32) * np.float32(1.0 / 255.0)
    cv.img = base + (cv.img - base) * allowed[..., None]
    cv.touched &= allowed > 0


# ---------------------------------------------------------------------------------------------
# element handlers
# ---------------------------------------------------------------------------------------------
_ELEMENT_ORDER = {"carpet": 0, "aisle_runner": 1, "wall_drape": 2, "backdrop": 3, "photo_booth": 3,
                  "ceiling_drapery": 4, "table_linen": 5, "pillar_wrap": 6, "chair": 7, "lighting": 8,
                  "flowers": 9, "centerpiece": 10, "entrance_gate": 11, "signage": 12}


def _h_carpet(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    color = ctx.material_color(t.zone.id, "carpet") or element_color(el, ctx.pal.fabric2 if ctx.style % 2 else ctx.pal.linen)
    fabric.recolor_window(ctx.cv, t.zone, color, 0.85, feather=1.5)


def _h_runner(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    color = ctx.material_color(zone.id, "aisle_runner") or element_color(el, ctx.pal.runner)
    params = el.get("params") or {}
    material = str(params.get("material") or params.get("style") or "").lower()
    petals = material in ("petals", "petal", "kelopak", "rose_petals") or (ctx.style in (1, 3) and ctx.mode != "catalog")
    petal_colors = [f.hex for f in ctx.pal.flowers][:3] or [ctx.pal.fabric2]
    density = 2.2 if material in ("petals", "petal", "kelopak", "rose_petals") else 0.9
    surfaces.aisle_runner(ctx.cv, zone, ctx.scene, color, ctx.rng, trim_hex=ctx.pal.metal if ctx.style != 2 else None,
                          petal_hex=petal_colors if petals else (), petal_density=density * ctx.density,
                          edge_petals=material not in ("petals", "petal", "kelopak", "rose_petals"))


def _h_wall_drape(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    params = el.get("params") or {}
    material = str(params.get("material") or "").lower()
    sheer = 0.6 if material in ("sheer", "chiffon", "tulle", "voile", "sifon") or ctx.style in (0, 2) else 0.0
    coverage = 1.0 if ctx.style in (0, 3) else 0.62
    color = element_color(el, ctx.pal.fabric)
    swag = element_colors(el)[1] if len(element_colors(el)) > 1 else (ctx.pal.fabric2 if ctx.style in (1, 3) else None)
    points = fabric.wall_drape(ctx.cv, t.zone, ctx.scene, color, ctx.rng, sheer=sheer,
                               fold_m=float(ctx.rng.uniform(0.26, 0.38)), coverage=coverage, swag_hex=swag)
    if points and ("flowers" in names or ctx.style == 1):
        picker = ctx.picker()
        for x, y in points[:: 2 if len(points) > 8 else 1]:
            ppm = ctx.scene.ppm(x, float(t.zone.col_bottom[int(min(max(x, 0), ctx.scene.w - 1))]))
            size = max(3.0, 0.08 * ppm)
            ctx.defer(y - ctx.scene.h, lambda x=x, y=y, ppm=ppm, size=size, picker=picker: florals.arrangement(
                ctx.cv, x, y + 0.12 * ppm, 0.2 * ppm, 0.16 * ppm, size, picker, ctx.rng, green=ctx.pal.greenery))


def _h_backdrop(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    params = el.get("params") or {}
    style = str(params.get("style") or "").lower()
    colors = element_colors(el)
    if "gebyok" in style or "carved" in style or "ukir" in style:
        bstyle = "gebyok"
    elif "flower" in style or "bunga" in style or el["element"] == "photo_booth":
        bstyle = "flower_wall"
    elif "panel" in style:
        bstyle = "panels"
    else:
        bstyle = "panels" if ctx.style in (1, 3) else "drape"
    if zone.label in ("stage",):
        fabric.stage_skirt(ctx.cv, zone, ctx.scene, colors[0] if colors else ctx.pal.fabric, ctx.rng)
        return
    if zone.label == "pelaminan" and bstyle not in ("flower_wall", "gebyok"):
        # the bridal seat itself: re-upholster it (metallic or the second color); florals frame it
        fabric.recolor_window(ctx.cv, zone, colors[0] if colors else (ctx.pal.metal if ctx.style % 2 == 0 else ctx.pal.fabric2),
                              0.9, feather=1.0)
        if "flowers" not in names:
            _frame_flowers(ctx, zone, ctx.picker(el), ctx.density, heavy=True)
        return
    if bstyle == "flower_wall":
        x0, y0, x1, y1 = zone.bbox
        ppm = max(2.0, (y1 - y0) / 2.8)
        fabric.backdrop_drape(ctx.cv, zone, colors[0] if colors else ctx.pal.fabric, ctx.pal.fabric2, ctx.rng)
        picker = FlowerPicker(ctx.pal.flower_mix(colors[1:] if len(colors) > 1 else (), element_flower_types(el)), ctx.rng)
        ctx.defer(y1, lambda: florals.fill_mask(ctx.cv, zone.mask, max(3.0, 0.11 * ppm), picker, ctx.rng,
                                                green=ctx.pal.greenery, density=1.05 * ctx.density, bbox=zone.bbox))
        return
    info = fabric.backdrop_drape(ctx.cv, zone, colors[0] if colors else ctx.pal.fabric,
                                 colors[1] if len(colors) > 1 else ctx.pal.fabric2, ctx.rng, style=bstyle)
    if info and bstyle != "gebyok":
        fabric.valance(ctx.cv, zone, ctx.scene, colors[1] if len(colors) > 1 else ctx.pal.fabric2, ctx.rng,
                       span_m=1.3, sag_m=0.28, thick_m=0.24, frontal_ppm=info["ppm"])


def _h_ceiling(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    color = ctx.material_color(zone.id, "ceiling_drape") or element_color(el, ctx.pal.fabric)
    lit = ctx.brief.get("lighting") or {}
    pts = None
    if ctx.style % 2 == 0:
        pts = fabric.ceiling_canopy(ctx.cv, zone, ctx.scene, color, ctx.rng, spacing_m=float(ctx.rng.uniform(1.4, 2.0)))
    if pts is None:
        pts = fabric.ceiling_swags(ctx.cv, zone, ctx.scene, color, ctx.rng, rows=int(ctx.rng.integers(3, 5)))
    ctx.lit_zones.append(zone)
    if pts and (lit.get("fairy_lights") or "lighting" in names or ctx.evening):
        size = max(0.7, 0.0016 * max(ctx.scene.w, ctx.scene.h))
        pts_arr = np.asarray(pts, np.float32)
        if len(pts_arr) > 420:
            pts_arr = pts_arr[ctx.rng.choice(len(pts_arr), size=420, replace=False)]
        ctx.fairy.append((pts_arr, size, zone))


def _h_linen(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    color = ctx.material_color(t.zone.id, "table_linen") or element_color(el, ctx.pal.linen)
    colors = element_colors(el)
    topper = colors[1] if len(colors) > 1 else (ctx.pal.fabric2 if ctx.style in (1, 2) else None)
    if topper and topper == color:
        topper = ctx.pal.accent if ctx.pal.accent != color else None
    ctx.table_tops[t.zone.id] = fabric.table_linens(ctx.cv, t.zone, ctx.scene, color, ctx.rng, topper_hex=topper)


def _tables(ctx: _Ctx, zone: ZoneGeom) -> list[tuple[float, float, float, int, int]]:
    if zone.id in ctx.table_tops:
        return ctx.table_tops[zone.id]
    out = []
    for comp in zone.components(0.0004):
        x0, y0, x1, y1 = comp.bbox
        cx = (x0 + x1) / 2.0
        top = ctx.scene.table_top_center(cx, y1)
        ty = top[1] if top else y0 + 0.3 * comp.height
        out.append((cx, float(min(max(ty, y0 + 2), y1 - 2)), ctx.scene.ppm(cx, y1), y1, comp.width))
    ctx.table_tops[zone.id] = out
    return out


def _h_centerpiece(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    if t.zone.label != "table":
        _h_flowers(ctx, t, el, names)
        return
    lit = ctx.brief.get("lighting") or {}
    candles = bool(lit.get("candles")) or (ctx.evening and ctx.style in (0, 2))
    style = str((el.get("params") or {}).get("style") or "").lower()
    tall = "tall" in style or "tinggi" in style or ctx.style == 3
    picker = ctx.picker(el)
    for cx, ty, ppm, y1, width in _tables(ctx, t.zone)[:16]:
        ppm_eff = min(ppm, width / 1.7)
        ctx.defer(y1 - 0.5, lambda cx=cx, ty=ty, ppm=ppm_eff: florals.centerpiece(
            ctx.cv, cx, ty, ppm, picker, ctx.rng, green=ctx.pal.greenery, metal_hex=ctx.pal.metal,
            style="tall" if tall else "low", candles=candles))


def _h_pillar(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    colors = element_colors(el)
    sleeve = colors[0] if colors else (ctx.pal.fabric if ctx.style % 2 == 0 else ctx.pal.fabric2)
    anchors = fabric.pillar_wrap(ctx.cv, t.zone, sleeve, colors[1] if len(colors) > 1 else ctx.pal.fabric2,
                                 ctx.rng, ribbon_hex=ctx.pal.metal)
    picker = ctx.picker()
    for cx, y, w in anchors:
        size = max(3.0, w * 0.18)
        ctx.defer(y + ctx.scene.h * 0.0, lambda cx=cx, y=y, w=w, size=size: florals.arrangement(
            ctx.cv, cx, y, 0.85 * w, 0.55 * w, size, picker, ctx.rng, green=ctx.pal.greenery, greenery=0.55))


def _h_chair(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    default = ctx.pal.metal if ctx.style % 2 == 0 else ctx.pal.linen
    color = ctx.material_color(t.zone.id, "chair") or element_color(el, default)
    fabric.recolor_window(ctx.cv, t.zone, color, 0.9, feather=0.8)


def _h_lighting(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    lit = {**(ctx.brief.get("lighting") or {}), **(el.get("params") or {})}
    uplight_hex = element_color(el, None) if element_colors(el) else None
    color = hex_to_rgb01(uplight_hex or lit.get("uplight_hex") or ctx.pal.uplight)
    intensity = {"low": 0.55, "medium": 0.75, "high": 0.95}.get(str(lit.get("intensity") or "medium"), 0.75)
    label = zone.label
    if label in ("wall", "backdrop", "pelaminan", "stage", "pillar", "window", "door", "entrance"):
        ctx.lit_zones.append(zone)
        ctx.lights.append(lambda: _uplights(ctx, zone, color, intensity))
    elif label == "ceiling":
        ctx.lit_zones.append(zone)
        if lit.get("chandeliers") or ctx.style in (1, 2):
            _chandeliers(ctx, zone)
        if lit.get("fairy_lights", True) and "ceiling_drapery" not in names:
            _ceiling_fairy(ctx, zone)
    elif label == "table":
        for cx, ty, ppm, y1, width in _tables(ctx, zone)[:16]:
            ppm_eff = min(ppm, width / 1.7)
            for dx in (-0.45, 0.45):
                ctx.small_lights.append(lambda cx=cx, ty=ty, ppm=ppm_eff, dx=dx: lighting.candle(
                    ctx.cv, cx + dx * ppm, ty + 0.02 * ppm, ppm))
    elif label in ("aisle", "carpet", "floor"):
        _aisle_candles(ctx, zone)


def _uplights(ctx: _Ctx, zone: ZoneGeom, color: np.ndarray, intensity: float) -> None:
    ppm_col = ctx.scene.column_ppm(zone)
    valid = zone.col_bottom >= 0
    u = np.cumsum(np.where(valid & (ppm_col > 0), 1.0 / np.maximum(ppm_col, 1e-3), 0.0))
    spacing = 2.6 if zone.label == "wall" else 1.4
    x0, y0, x1, y1 = zone.bbox
    clip = zone.mask[y0:y1, x0:x1].astype(np.float32)
    k = spacing * float(ctx.rng.uniform(0.3, 0.7))
    while k < u[-1]:
        x = int(np.searchsorted(u, k))
        k += spacing
        if x >= zone.w or not valid[x]:
            continue
        base_y = float(zone.col_bottom[x]) + 1.0
        lighting.uplight(ctx.cv, float(x), base_y, ppm_col[x], color, intensity, clip=clip, clip_origin=(x0, y0))


def _chandeliers(ctx: _Ctx, zone: ZoneGeom) -> None:
    rows = zone.rows()
    if rows.size < 4:
        return
    third = slice(zone.w // 3, 2 * zone.w // 3)
    cb = zone.col_bottom[third]
    back = int(np.median(cb[cb >= 0])) if (cb >= 0).any() else int(rows[-1])
    top = int(rows[0])
    for frac, scale in ((0.25, 1.0), (0.62, 0.55)):
        y = top + frac * (back - top)
        ext = zone.row_extent(y)
        if ext is None:
            continue
        cx = (ext[0] + ext[1]) / 2.0
        size = float(np.clip((ext[1] - ext[0]) * 0.11 * scale, 10, 0.3 * ctx.scene.w))
        ctx.defer(y - ctx.scene.h, lambda cx=cx, y=y, size=size: lighting.chandelier(
            ctx.cv, cx, y, size, ctx.pal.metal, ctx.rng))


def _ceiling_fairy(ctx: _Ctx, zone: ZoneGeom) -> None:
    ys, xs = np.nonzero(zone.mask[::7, ::7])
    if ys.size == 0:
        return
    n = min(260, ys.size)
    sel = ctx.rng.choice(ys.size, size=n, replace=False)
    pts = np.stack([xs[sel] * 7 + ctx.rng.uniform(0, 7, n), ys[sel] * 7 + ctx.rng.uniform(0, 7, n)], axis=1)
    ctx.fairy.append((pts.astype(np.float32), max(0.7, 0.0018 * max(ctx.scene.w, ctx.scene.h)), zone))


def _aisle_candles(ctx: _Ctx, zone: ZoneGeom) -> None:
    rows = zone.rows()
    if rows.size < 4:
        return
    top, bottom = int(rows[0]), int(rows[-1])
    for frac in np.linspace(0.12, 0.92, 6):
        y = top + frac * (bottom - top)
        ext = zone.row_extent(y)
        if ext is None:
            continue
        ppm = ctx.scene.ppm((ext[0] + ext[1]) / 2, y)
        for x in (ext[0] - 0.12 * ppm, ext[1] + 0.12 * ppm):
            ctx.small_lights.append(lambda x=x, y=y, ppm=ppm: lighting.candle(ctx.cv, x, y, ppm))


def _h_flowers(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    label = zone.label
    picker = ctx.picker(el)
    density = _DENSITY.get(element_density(el, "medium"), 1.0) * ctx.density
    x0, y0, x1, y1 = zone.bbox
    if label == "aisle":
        _aisle_flowers(ctx, zone, picker, density)
    elif label == "stage":
        _stage_flowers(ctx, zone, picker, density)
    elif label in ("backdrop", "pelaminan", "photo_booth"):
        _frame_flowers(ctx, zone, picker, density, heavy=label == "pelaminan")
    elif label == "table":
        if "centerpiece" not in names:
            _h_centerpiece(ctx, t, el, names | {"centerpiece"})
    elif label in ("entrance", "door", "window"):
        _frame_flowers(ctx, zone, picker, density, heavy=False, top_only=label != "entrance")
    elif label == "pillar":
        if "pillar_wrap" not in names:
            for comp in zone.components(0.0003):
                cx = (comp.bbox[0] + comp.bbox[2]) / 2.0
                y = comp.bbox[1] + 0.32 * comp.height
                w = comp.width
                ctx.defer(y, lambda cx=cx, y=y, w=w: florals.arrangement(
                    ctx.cv, cx, y, 0.9 * w, 0.6 * w, max(3.0, 0.2 * w), picker, ctx.rng, green=ctx.pal.greenery))
    elif label == "ceiling":
        _hanging_florals(ctx, zone, picker)
    elif label in ("carpet", "floor"):
        surfaces.scatter_petals(ctx.cv, zone, ctx.scene, [f.hex for f in picker.specs][:3], ctx.rng,
                                density=0.6 * density)
    elif label == "wall":
        top = zone.col_top
        xs = np.linspace(x0 + 0.06 * (x1 - x0), x1 - 0.06 * (x1 - x0), 6)
        for x in xs:
            xi = int(x)
            if top[xi] < 0:
                continue
            ppm = ctx.scene.ppm(x, float(zone.col_bottom[xi]))
            y = float(top[xi]) + 0.25 * ppm
            ctx.defer(y - ctx.scene.h, lambda x=x, y=y, ppm=ppm: florals.arrangement(
                ctx.cv, x, y, 0.3 * ppm, 0.22 * ppm, max(3.0, 0.09 * ppm), picker, ctx.rng, green=ctx.pal.greenery))
    elif label == "chair":
        for comp in zone.components(0.0002)[:40]:
            cx = (comp.bbox[0] + comp.bbox[2]) / 2.0
            y = comp.bbox[1] + 0.2 * comp.height
            s = max(3.0, comp.width * 0.18)
            ctx.defer(comp.bbox[3], lambda cx=cx, y=y, s=s: florals.arrangement(
                ctx.cv, cx, y, s * 1.4, s, s, picker, ctx.rng, green=ctx.pal.greenery, greenery=0.3, filler=0.0))
    else:
        ppm = max(2.0, (y1 - y0) / 2.5)
        ctx.defer(y1, lambda: florals.fill_mask(ctx.cv, zone.mask, max(3.0, 0.1 * ppm), picker, ctx.rng,
                                                green=ctx.pal.greenery, density=density, bbox=zone.bbox))


def _aisle_flowers(ctx: _Ctx, zone: ZoneGeom, picker: FlowerPicker, density: float) -> None:
    rows = zone.rows()
    if rows.size < 4:
        return
    top, bottom = int(rows[0]), int(rows[-1])
    stands = ctx.style != 2
    fractions = (0.12, 0.3, 0.5, 0.7) if stands else (0.08, 0.22, 0.38, 0.55, 0.74, 0.94)
    stand_style = ("ball", "cascade", "low", "tall")[ctx.style % 4]
    for frac in fractions:
        y = top + frac * (bottom - top)
        ext = zone.row_extent(y)
        if ext is None:
            continue
        ppm = ctx.scene.ppm((ext[0] + ext[1]) / 2.0, y)
        for side, x in ((-1, ext[0] - (0.38 if stands else 0.12) * ppm), (1, ext[1] + (0.38 if stands else 0.12) * ppm)):
            if stands:
                ctx.defer(y, lambda x=x, y=y, ppm=ppm: florals.flower_stand(
                    ctx.cv, x, y, ppm, picker, ctx.pal.metal, ctx.rng, green=ctx.pal.greenery, style=stand_style,
                    density=density))
            else:
                ctx.defer(y, lambda x=x, y=y, ppm=ppm: (
                    florals.contact_shadow(ctx.cv, x, y, 0.3 * ppm, max(1.2, 0.05 * ppm), 0.35),
                    florals.arrangement(ctx.cv, x, y - 0.14 * ppm, 0.34 * ppm * density ** 0.3, 0.17 * ppm,
                                        max(3.0, 0.095 * ppm), picker, ctx.rng, green=ctx.pal.greenery,
                                        greenery=0.55, filler=0.2, dome=0.2)))
                inner = x + side * -0.3 * ppm
                ctx.small_lights.append(lambda x=inner, y=y, ppm=ppm: lighting.candle(ctx.cv, x, y + 0.02 * ppm, ppm))


def _stage_flowers(ctx: _Ctx, zone: ZoneGeom, picker: FlowerPicker, density: float) -> None:
    x0, y0, x1, y1 = zone.bbox
    ppm = ctx.scene.ppm((x0 + x1) / 2.0, y1)
    size = max(3.0, 0.1 * ppm)
    cols = np.arange(x0, x1, max(1, int(size * 0.5)))
    tops = zone.col_top[cols]
    ok = tops >= 0
    if ok.sum() < 2:
        return
    path = np.stack([cols[ok].astype(np.float64), tops[ok].astype(np.float64) + 0.15 * size], axis=1)
    ctx.defer(float(y1), lambda: florals.garland(ctx.cv, path, size, picker, ctx.rng, green=ctx.pal.greenery,
                                                 thickness=1.4 + 0.6 * density, greenery=0.55))
    for x in (x0 + 0.02 * (x1 - x0), x1 - 0.02 * (x1 - x0)):
        ctx.defer(float(y1) + 0.5, lambda x=x: florals.arrangement(
            ctx.cv, x, float(y0) + 0.1 * ppm, 0.45 * ppm, 0.32 * ppm, size, picker, ctx.rng, green=ctx.pal.greenery))


def _frame_flowers(ctx: _Ctx, zone: ZoneGeom, picker: FlowerPicker, density: float, *, heavy: bool,
                   top_only: bool = False) -> None:
    """Asymmetric florals on a frontal zone: a big top-corner cluster, a top garland and base clusters."""
    x0, y0, x1, y1 = zone.bbox
    w, h = x1 - x0, y1 - y0
    if w < 8 or h < 8:
        return
    ppm = max(2.0, h / (2.4 if zone.label == "pelaminan" else 3.0))
    size = float(np.clip(0.1 * ppm, 3.0, 0.12 * min(w, h) + 3))
    left_heavy = ctx.style % 2 == 0
    corner_x = x0 + 0.08 * w if left_heavy else x1 - 0.08 * w
    span = (x0 + 0.04 * w, x0 + (0.55 if heavy else 0.4) * w) if left_heavy else (x1 - (0.55 if heavy else 0.4) * w, x1 - 0.04 * w)
    gx = np.linspace(span[0], span[1], 12)
    tops = zone.col_top[np.clip(gx.astype(int), 0, zone.w - 1)]
    gy = np.where(tops >= 0, tops, y0).astype(np.float64) + 0.25 * size
    path = np.stack([gx, gy], axis=1)
    thick = (2.0 if heavy else 1.5) * density
    ctx.defer(float(y1) - 0.5, lambda: florals.garland(ctx.cv, path, size, picker, ctx.rng, green=ctx.pal.greenery,
                                                       thickness=thick, greenery=0.6))
    ctx.defer(float(y1) - 0.4, lambda: florals.arrangement(
        ctx.cv, corner_x, y0 + 0.12 * h, 0.16 * w + 0.2 * ppm, 0.1 * h + 0.15 * ppm, size, picker, ctx.rng,
        green=ctx.pal.greenery, greenery=0.5))
    if top_only:
        return
    other_x = x1 - 0.1 * w if left_heavy else x0 + 0.1 * w
    ctx.defer(float(y1) - 0.3, lambda: florals.arrangement(
        ctx.cv, other_x, y1 - 0.12 * h, 0.12 * w + 0.15 * ppm, 0.08 * h + 0.12 * ppm, size, picker, ctx.rng,
        green=ctx.pal.greenery, greenery=0.5))
    if heavy:
        for x in (x0 - 0.02 * w, x1 + 0.02 * w):
            ctx.defer(float(y1) + 0.2, lambda x=x: florals.arrangement(
                ctx.cv, x, y1 - 0.25 * h, 0.12 * w + 0.15 * ppm, 0.22 * h, size, picker, ctx.rng,
                green=ctx.pal.greenery, greenery=0.45))


def _hanging_florals(ctx: _Ctx, zone: ZoneGeom, picker: FlowerPicker) -> None:
    rows = zone.rows()
    if rows.size < 4:
        return
    top, bottom = int(rows[0]), int(rows[-1])
    for frac in (0.2, 0.45, 0.7):
        y = top + frac * (bottom - top)
        ext = zone.row_extent(y)
        if ext is None:
            continue
        width = ext[1] - ext[0]
        for xf in (0.3, 0.5, 0.7):
            x = ext[0] + xf * width
            r = 0.035 * width
            ctx.defer(y - ctx.scene.h, lambda x=x, y=y, r=r: florals.arrangement(
                ctx.cv, x, y + r, r * 1.2, r, max(3.0, r * 0.45), picker, ctx.rng, green=ctx.pal.greenery,
                greenery=0.6, dome=0.3))


def _h_gate(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    picker = ctx.picker(el)
    x0, y0, x1, y1 = zone.bbox
    if zone.label == "aisle":
        rows = zone.rows()
        y = float(rows[int(0.35 * (len(rows) - 1))]) if rows.size else float(y1)
        ext = zone.row_extent(y) or (x0, x1)
        bx = (ext[0] + ext[1]) / 2.0
    else:
        bx = (x0 + x1) / 2.0
        y = float(y1)
    ppm = ctx.scene.ppm(bx, y)
    width = 2.5 * ppm
    if zone.label != "aisle":
        width = min(width, 1.05 * (x1 - x0))
    height = max(2.6 * ppm, 1.05 * width)
    fabric_hex = ctx.pal.fabric if ctx.style in (1, 3) else None
    ctx.defer(y, lambda: florals.floral_arch(ctx.cv, bx, y, width, height, picker, ctx.pal.metal, ctx.rng,
                                             green=ctx.pal.greenery, density=ctx.density, fabric_hex=fabric_hex))


def _h_signage(ctx: _Ctx, t: Target, el: Mapping[str, Any], names: set[str]) -> None:
    zone = t.zone
    x0, y0, x1, y1 = zone.bbox
    if zone.label == "aisle":
        rows = zone.rows()
        y = float(rows[int(0.82 * (len(rows) - 1))]) if rows.size else float(y1)
        ext = zone.row_extent(y) or (x0, x1)
        ppm = ctx.scene.ppm(ext[0], y)
        x = ext[0] - 0.9 * ppm
    else:
        y = float(y1)
        x = x0 + 0.12 * (x1 - x0)
        ppm = ctx.scene.ppm(x, y)
    text = str((el.get("params") or {}).get("text") or "Welcome")[:24]
    picker = ctx.picker(el)
    board = ctx.pal.linen if ctx.style % 2 == 0 else ctx.pal.fabric2
    ctx.defer(y, lambda: objects.signage(ctx.cv, x, y, ppm, board, ctx.pal.metal, picker, ctx.rng, text=text,
                                         green=ctx.pal.greenery))


def _mood_and_lights(ctx: _Ctx) -> None:
    """Evening grade on lit surfaces, then fairy lights (drawn before the objects that stand in front)."""
    if ctx.evening and ctx.lit_zones:
        temp = (ctx.brief.get("lighting") or {}).get("temperature", "warm")
        factor = np.array([0.84, 0.8, 0.76] if temp != "cool" else [0.78, 0.8, 0.86], np.float32)
        seen = set()
        for zone in ctx.lit_zones:
            if zone.id in seen:
                continue
            seen.add(zone.id)
            x0, y0, x1, y1 = zone.bbox
            lighting.grade_zone(ctx.cv, zone.mask[y0:y1, x0:x1], x0, y0, factor)
    for fn in ctx.lights:
        fn()
    for pts, size, zone in ctx.fairy:
        clip = None
        origin = (0, 0)
        if zone is not None:
            x0, y0, x1, y1 = zone.bbox
            clip = zone.mask[y0:y1, x0:x1].astype(np.float32)
            origin = (x0, y0)
        lighting.fairy_lights(ctx.cv, pts, size, None, ctx.rng, clip=clip, clip_origin=origin)


_HANDLERS: dict[str, Callable[[_Ctx, Target, Mapping[str, Any], set[str]], None]] = {
    "carpet": _h_carpet,
    "aisle_runner": _h_runner,
    "wall_drape": _h_wall_drape,
    "backdrop": _h_backdrop,
    "photo_booth": _h_backdrop,
    "ceiling_drapery": _h_ceiling,
    "table_linen": _h_linen,
    "centerpiece": _h_centerpiece,
    "pillar_wrap": _h_pillar,
    "chair": _h_chair,
    "lighting": _h_lighting,
    "flowers": _h_flowers,
    "entrance_gate": _h_gate,
    "signage": _h_signage,
}
