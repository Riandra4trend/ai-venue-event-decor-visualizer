"""Remote upscaler: Real-ESRGAN on the GPU server (``POST /v1/upscale``)."""

from __future__ import annotations

import cv2
import numpy as np

from app.ai.base import UpscaleProvider
from app.ai.gpu_client import decode_b64_image, get_gpu_client
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.registry import register_provider
from app.core.errors import ProviderUnavailable

__all__ = ["GpuHttpUpscaler"]


@register_provider
class GpuHttpUpscaler(UpscaleProvider):
    name = "gpu_http"
    priority = 100
    models = ["real-esrgan"]

    def is_available(self) -> tuple[bool, str]:
        client = get_gpu_client()
        if not client.configured:
            return False, "GPU_SERVER_URL is not set"
        ok, reason = commercial_status("real-esrgan")
        if not ok:
            return False, reason
        return client.status()

    def upscale(self, image: np.ndarray, scale: int = 2) -> np.ndarray:
        arr = np.asarray(image)
        if arr.ndim != 3 or arr.shape[2] < 3 or arr.dtype != np.uint8:
            raise ValueError("upscale expects an HxWx3 uint8 RGB image")
        s = int(scale)
        enforce_commercial_license("real-esrgan")
        rgb = np.ascontiguousarray(arr[..., :3])
        body = get_gpu_client().post("/v1/upscale", files={"image": rgb}, data={"scale": str(s)})
        if not isinstance(body.get("png_b64"), str):
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "missing 'png_b64'"})
        try:
            out = decode_b64_image(body["png_b64"])
        except Exception:  # noqa: BLE001
            raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "undecodable image"}) from None
        h, w = rgb.shape[:2]
        if out.shape[:2] != (h * s, w * s):
            out = cv2.resize(out, (w * s, h * s), interpolation=cv2.INTER_LANCZOS4)
        return np.ascontiguousarray(out)
