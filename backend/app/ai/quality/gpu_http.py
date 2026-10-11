"""Remote quality provider: SigLIP 2 similarity on the GPU server (``POST /v1/similarity``).

The structure check always runs locally (classic SSIM + edge F1 — cheap and deterministic). Errors raise
``ProviderUnavailable`` so callers fall back to the classic similarity.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from app.ai.base import QualityProvider
from app.ai.gpu_client import get_gpu_client
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.quality.classic import structure_metrics
from app.ai.registry import register_provider
from app.core.errors import ProviderUnavailable

__all__ = ["GpuHttpQualityProvider"]

_MAX_SIDE = 512


def _prep(img: np.ndarray) -> np.ndarray:
    import cv2

    arr = np.asarray(img)
    if arr.ndim == 3 and arr.shape[2] == 3:
        arr = np.dstack([arr, np.full(arr.shape[:2], 255, np.uint8)])
    if max(arr.shape[:2]) > _MAX_SIDE:
        scale = _MAX_SIDE / float(max(arr.shape[:2]))
        arr = cv2.resize(arr, (max(1, round(arr.shape[1] * scale)), max(1, round(arr.shape[0] * scale))),
                         interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(arr.astype(np.uint8))


@register_provider
class GpuHttpQualityProvider(QualityProvider):
    name = "gpu_http"
    priority = 100
    models = ["siglip2"]

    def is_available(self) -> tuple[bool, str]:
        client = get_gpu_client()
        if not client.configured:
            return False, "GPU_SERVER_URL is not set"
        ok, reason = commercial_status("siglip2")
        if not ok:
            return False, reason
        return client.status()

    def structure(self, original: np.ndarray, generated: np.ndarray, protected_mask: np.ndarray) -> dict[str, Any]:
        return structure_metrics(original, generated, protected_mask)

    def similarity(self, a_rgba: np.ndarray, b_rgba: np.ndarray) -> float:
        enforce_commercial_license("siglip2")
        body = get_gpu_client().post("/v1/similarity", files={"image_a": _prep(a_rgba), "image_b": _prep(b_rgba)})
        try:
            score = float(body.get("score"))
        except (TypeError, ValueError):
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "missing 'score'"}) from None
        if not math.isfinite(score):
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "score is not finite"})
        return float(min(1.0, max(0.0, score)))
