"""Remote edit provider on the GPU server (``POST /v1/edit``, ARCHITECTURE §2.10).

Model choice (PRD AI stack): region edits → ``qwen-image-edit-2511`` (instruction editing); catalog mode
with reference cut-outs → ``flux2-klein-4b`` (multi-reference); otherwise drafts → ``flux2-klein-4b`` (fast)
and finals → ``qwen-image-edit-2511``. The request carries the working image, the edit mask and the
reference cut-outs (RGBA PNG); ``params`` = ``{prompt, negative_prompt, seed, num_variations, steps,
guidance, strength, model, width, height}``. Returned images are resized back to the working size.
"""

from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np

from app.ai.base import EditProvider, EditRequest, EditResult
from app.ai.edit.common import VARIATION_SEED_STRIDE
from app.ai.edit.placement import crop_to_alpha
from app.ai.gpu_client import decode_b64_image, get_gpu_client
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.registry import register_provider
from app.core.errors import ProviderUnavailable

__all__ = ["GpuHttpEditProvider", "assemble_prompt", "choose_model", "sampler_params"]

QWEN = "qwen-image-edit-2511"
FLUX = "flux2-klein-4b"
MAX_REFS = 6
_REF_MAX_SIDE = 768


def choose_model(req: EditRequest) -> str:
    """Model id for a request (see the module docstring)."""
    if (req.mode or "") == "region_edit":
        return QWEN
    if (req.mode or "") == "catalog" and req.references:
        return FLUX
    return FLUX if (req.quality or "draft") == "draft" else QWEN


def sampler_params(model: str, quality: str) -> dict[str, Any]:
    """Steps / guidance per model and quality (FLUX.2 klein is step-distilled; Qwen uses true CFG)."""
    if model == FLUX:
        return {"steps": 4 if quality == "draft" else 8, "guidance": 1.0}
    return {"steps": 20 if quality == "draft" else 40, "guidance": 4.0}


def assemble_prompt(req: EditRequest) -> str:
    """Global prompt + per-zone prompts (+ the region instruction) as one editing instruction."""
    parts = [req.prompt.strip()] if req.prompt and req.prompt.strip() else []
    for zone_id, text in (req.zone_prompts or {}).items():
        if not text:
            continue
        label = (req.zone_labels or {}).get(zone_id) or zone_id
        parts.append(f"{label}: {text.strip()}")
    if req.region_instruction:
        parts.append(f"In the masked area only: {req.region_instruction.strip()}")
    text = ". ".join(p.rstrip(". ") for p in parts if p)
    return text[:3000]


def _ref_png(rgba: np.ndarray) -> np.ndarray:
    arr = crop_to_alpha(np.asarray(rgba))
    if max(arr.shape[:2]) > _REF_MAX_SIDE:
        scale = _REF_MAX_SIDE / float(max(arr.shape[:2]))
        arr = cv2.resize(arr, (max(1, round(arr.shape[1] * scale)), max(1, round(arr.shape[0] * scale))),
                         interpolation=cv2.INTER_AREA)
    return arr


@register_provider
class GpuHttpEditProvider(EditProvider):
    name = "gpu_http"
    priority = 100
    models = [QWEN, FLUX]

    def is_available(self) -> tuple[bool, str]:
        client = get_gpu_client()
        if not client.configured:
            return False, "GPU_SERVER_URL is not set"
        allowed = [m for m in self.models if commercial_status(m)[0]]
        if not allowed:
            return False, commercial_status(self.models[0])[1]
        return client.status()

    def edit(self, req: EditRequest) -> list[EditResult]:
        from app.services.privacy import with_people_negative

        image = np.ascontiguousarray(np.asarray(req.image)[..., :3])
        h, w = image.shape[:2]
        model = choose_model(req)
        enforce_commercial_license(model)
        n = max(1, min(4, int(req.num_variations or 1)))
        mask = np.asarray(req.edit_mask) if req.edit_mask is not None else np.zeros((h, w), np.uint8)
        mask = np.where(mask > 0, np.uint8(255), np.uint8(0))
        refs = [_ref_png(r.rgba) for r in (req.references or [])[:MAX_REFS] if r.rgba is not None]
        params = {
            "prompt": assemble_prompt(req),
            "negative_prompt": with_people_negative(req.negative_prompt),
            "seed": int(req.seed),
            "num_variations": n,
            "strength": float(req.strength),
            "model": model,
            "width": w,
            "height": h,
            **sampler_params(model, req.quality or "draft"),
        }
        files: dict[str, Any] = {"image": image, "mask": mask}
        if refs:
            files["refs[]"] = refs
        body = get_gpu_client().post("/v1/edit", files=files, data={"params": params})
        items = body.get("images")
        if not isinstance(items, list) or not items:
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "missing 'images'"})
        results: list[EditResult] = []
        meta_base = {**self.result_meta(), "timing_ms": body.get("timing_ms"), "remote_model": body.get("model") or model}
        for i, item in enumerate(items[:n]):
            if not isinstance(item, dict) or not isinstance(item.get("png_b64"), str):
                raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "image without png_b64"})
            try:
                out = decode_b64_image(item["png_b64"])
            except Exception:  # noqa: BLE001
                raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "undecodable image"}) from None
            if out.shape[:2] != (h, w):
                out = cv2.resize(out, (w, h), interpolation=cv2.INTER_AREA if out.shape[0] > h else cv2.INTER_CUBIC)
            seed = item.get("seed")
            try:
                seed_i = int(seed) if seed is not None and math.isfinite(float(seed)) else None
            except (TypeError, ValueError):
                seed_i = None
            if seed_i is None:
                seed_i = (int(req.seed) + i * VARIATION_SEED_STRIDE) % (2**31)
            results.append(EditResult(image=np.ascontiguousarray(out), seed=seed_i, provider=self.name,
                                      model=str(body.get("model") or model), meta=dict(meta_base)))
        if len(results) < n:
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": f"expected {n} images, got {len(results)}"})
        return results
