"""The ``compositor`` edit provider: deterministic CPU procedural decor renderer (priority 10, always available)."""

from __future__ import annotations

import time
from typing import Any

import cv2
import numpy as np

from app.ai.base import EditProvider, EditRequest, EditResult
from app.ai.edit.common import VARIATION_SEED_STRIDE
from app.ai.edit.compositor.render import build_targets, render_variation
from app.ai.edit.placement import plan_placements, prepare_references
from app.ai.edit.zones import SceneGeom
from app.ai.registry import register_provider

__all__ = ["CompositorEditProvider"]

MODEL_ID = "procedural-decor-v1"


@register_provider
class CompositorEditProvider(EditProvider):
    """Procedural renderer: drapes, florals, lighting, linens, aisle runners and catalog cut-outs (no GPU)."""

    name = "compositor"
    priority = 10
    models = ["opencv"]

    def is_available(self) -> tuple[bool, str]:
        return True, "built-in CPU procedural renderer"

    def edit(self, req: EditRequest) -> list[EditResult]:
        image = np.asarray(req.image)
        if image.ndim != 3 or image.shape[2] < 3 or image.dtype != np.uint8:
            raise ValueError("EditRequest.image must be an HxWx3 uint8 RGB image")
        image = np.ascontiguousarray(image[..., :3])
        h, w = image.shape[:2]
        edit_mask = np.asarray(req.edit_mask) if req.edit_mask is not None else np.zeros((h, w), np.uint8)
        if edit_mask.shape[:2] != (h, w):
            edit_mask = cv2.resize(edit_mask.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)
        req_local = EditRequest(**{**req.__dict__, "image": image, "edit_mask": edit_mask})
        scene = SceneGeom.from_masks(w, h, req.camera, req.zone_masks or {}, req.zone_labels or {})
        brief: dict[str, Any] = dict(req.brief or {})
        targets, region = build_targets(req_local, scene, _brief_for_targets(brief))
        refs = prepare_references(list(req.references or []))
        target_ids = {t.zone.id for t in targets}
        auto = (req.mode or "catalog") != "region_edit"
        placements = plan_placements(refs, scene, target_ids, auto=auto)
        offset = int(brief.get("variation_index_offset", 0) or 0)
        n = max(1, min(8, int(req.num_variations or 1)))
        results: list[EditResult] = []
        for i in range(n):
            seed = (int(req.seed) + i * VARIATION_SEED_STRIDE) % (2**31)
            started = time.perf_counter()
            out, meta = render_variation(req_local, scene, refs, placements, targets, region, seed=seed,
                                         style=(offset + i) % 4)
            meta["render_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
            meta.update(self.result_meta())
            results.append(EditResult(image=out, seed=seed, provider=self.name, model=MODEL_ID, meta=meta))
        return results


def _brief_for_targets(brief: dict[str, Any]) -> dict[str, Any]:
    from app.ai.edit.common import normalize_brief

    return normalize_brief(brief)
