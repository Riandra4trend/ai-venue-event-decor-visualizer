"""Remote privacy provider: people/face segmentation on the GPU server (``POST /v1/segment``).

The GPU server segments the text prompts ``person`` and ``human face`` (SAM 3); every connected
component of a returned mask becomes a :class:`Detection` box. Faces found by the local CPU detector are
added as well (defense in depth: a face missed by one model is still masked). Errors propagate as
``ProviderUnavailable`` so that :func:`app.services.privacy.mask_people` falls back to a CPU provider.
"""

from __future__ import annotations

import cv2
import numpy as np

from app.ai.base import Detection, PrivacyProvider
from app.ai.gpu_client import decode_b64_mask, get_gpu_client
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.privacy.detectors import (
    detect_faces_haar,
    detect_faces_yunet,
    log_yunet_fallback,
    merge_detections,
    yunet_model_path,
)
from app.ai.registry import register_provider
from app.core.errors import ProviderUnavailable

_SEND_MAX_SIDE = 1536
_PROMPTS = ["person", "human face"]
_THRESHOLD = 0.35


def _local_faces(image: np.ndarray) -> list[Detection]:
    if yunet_model_path() is not None:
        try:
            return detect_faces_yunet(image)
        except Exception as exc:  # noqa: BLE001 - fall back to Haar
            log_yunet_fallback(exc)
    return detect_faces_haar(image)


@register_provider
class GpuHttpPrivacyProvider(PrivacyProvider):
    name = "gpu_http"
    priority = 100
    models = ["sam3"]

    def is_available(self) -> tuple[bool, str]:
        client = get_gpu_client()
        if not client.configured:
            return False, "GPU_SERVER_URL is not set"
        ok, reason = commercial_status("sam3")
        if not ok:
            return False, reason
        return client.status()

    def detect(self, image: np.ndarray) -> list[Detection]:
        enforce_commercial_license("sam3")
        img = np.asarray(image)
        if img.ndim != 3 or img.dtype != np.uint8:
            raise ValueError("expected an HxWx3 uint8 image")
        rgb = np.ascontiguousarray(img[..., :3])
        height, width = rgb.shape[:2]
        scale = min(1.0, _SEND_MAX_SIDE / float(max(height, width)))
        small = rgb if scale == 1.0 else cv2.resize(
            rgb, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA
        )
        sh, sw = small.shape[:2]
        body = get_gpu_client().post(
            "/v1/segment", files={"image": small}, data={"classes": _PROMPTS, "threshold": _THRESHOLD}
        )
        masks = body.get("masks")
        if not isinstance(masks, list):
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "missing 'masks' list"})
        dets: list[Detection] = []
        min_area = max(16, int(0.00005 * sw * sh))
        for item in masks:
            if not isinstance(item, dict) or not item.get("mask_png_b64"):
                continue
            label = str(item.get("label", "")).lower()
            kind = "face" if "face" in label else "person" if any(t in label for t in ("person", "people", "human")) else None
            if kind is None:
                continue
            try:
                score = float(item.get("score", 0.5))
            except (TypeError, ValueError):
                score = 0.5
            mask = decode_b64_mask(str(item["mask_png_b64"]), size=(sw, sh))
            n, _, stats, _ = cv2.connectedComponentsWithStats((mask > 0).astype(np.uint8), connectivity=8)
            for i in range(1, n):
                x, y, w, h, area = (int(v) for v in stats[i])
                if area < min_area:
                    continue
                box = (
                    int(np.floor(x / scale)),
                    int(np.floor(y / scale)),
                    max(1, int(np.ceil(w / scale))),
                    max(1, int(np.ceil(h / scale))),
                )
                dets.append(Detection(kind, box, max(0.0, min(1.0, score))))
        dets.extend(_local_faces(rgb))
        return merge_detections(dets)
