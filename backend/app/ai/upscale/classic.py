"""CPU upscalers: ``dnn_superres`` (OpenCV FSRCNN/ESPCN ×2 model files) and ``lanczos`` (always available)."""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from app.ai.base import UpscaleProvider
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.registry import register_provider
from app.core.config import get_settings

__all__ = ["DnnSuperResUpscaler", "LanczosUpscaler", "lanczos_upscale", "superres_model"]

#: (file name in MODELS_DIR, OpenCV algorithm name, license register id)
_MODEL_FILES: tuple[tuple[str, str, str], ...] = (
    ("FSRCNN_x2.pb", "fsrcnn", "fsrcnn-x2"),
    ("ESPCN_x2.pb", "espcn", "espcn-x2"),
)


def _validate(image: np.ndarray, scale: int) -> tuple[np.ndarray, int]:
    arr = np.asarray(image)
    if arr.ndim != 3 or arr.shape[2] < 3 or arr.dtype != np.uint8:
        raise ValueError("upscale expects an HxWx3 uint8 RGB image")
    s = int(scale)
    if s < 1 or s > 4:
        raise ValueError("scale must be 1..4")
    return np.ascontiguousarray(arr[..., :3]), s


def lanczos_upscale(image: np.ndarray, scale: int = 2, *, amount: float = 0.55, sigma: float = 1.0) -> np.ndarray:
    """Lanczos resampling followed by an unsharp mask (restores perceived crispness)."""
    rgb, s = _validate(image, scale)
    h, w = rgb.shape[:2]
    up = cv2.resize(rgb, (w * s, h * s), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
    blurred = cv2.GaussianBlur(up, (0, 0), sigma * s / 2.0)
    sharp = up + amount * (up - blurred)
    return np.clip(sharp + 0.5, 0, 255).astype(np.uint8)


def superres_model() -> tuple[Path, str, str] | None:
    """The first available super-resolution model file (path, algorithm, license id)."""
    models_dir = Path(get_settings().MODELS_DIR)
    for filename, algo, license_id in _MODEL_FILES:
        path = models_dir / filename
        if path.is_file() and path.stat().st_size > 1000:
            return path, algo, license_id
    return None


@register_provider
class LanczosUpscaler(UpscaleProvider):
    name = "lanczos"
    priority = 10
    models = ["opencv"]

    def is_available(self) -> tuple[bool, str]:
        return True, "Lanczos + unsharp mask (CPU)"

    def upscale(self, image: np.ndarray, scale: int = 2) -> np.ndarray:
        return lanczos_upscale(image, scale)


@register_provider
class DnnSuperResUpscaler(UpscaleProvider):
    """OpenCV ``dnn_superres`` with an FSRCNN (or ESPCN) ×2 model from ``MODELS_DIR``."""

    name = "dnn_superres"
    priority = 50
    models = ["fsrcnn-x2"]

    def __init__(self) -> None:
        self._local = threading.local()

    def is_available(self) -> tuple[bool, str]:
        if not hasattr(cv2, "dnn_superres"):
            return False, "cv2.dnn_superres is not available (needs opencv-contrib)"
        found = superres_model()
        if found is None:
            return False, "no FSRCNN_x2.pb / ESPCN_x2.pb in MODELS_DIR (python -m app.scripts.download_models)"
        ok, reason = commercial_status(found[2])
        if not ok:
            return False, reason
        return True, f"{found[0].name}"

    def _impl(self) -> tuple[object, str]:
        found = superres_model()
        if found is None:
            from app.core.errors import ProviderUnavailable

            raise ProviderUnavailable("ai.provider_unavailable", params={"kind": "upscale"})
        path, algo, license_id = found
        enforce_commercial_license(license_id)
        key = str(path)
        cached = getattr(self._local, "impl", None)
        if cached is not None and cached[1] == key:
            return cached[0], algo
        from app.ai.privacy.detectors import quiet_opencv

        impl = cv2.dnn_superres.DnnSuperResImpl_create()
        with quiet_opencv():
            impl.readModel(key)
        impl.setModel(algo, 2)
        self._local.impl = (impl, key)
        return impl, algo

    def upscale(self, image: np.ndarray, scale: int = 2) -> np.ndarray:
        rgb, s = _validate(image, scale)
        impl, _ = self._impl()
        out = cv2.cvtColor(impl.upsample(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)), cv2.COLOR_BGR2RGB)  # type: ignore[attr-defined]
        h, w = rgb.shape[:2]
        if out.shape[:2] != (h * s, w * s):
            out = cv2.resize(out, (w * s, h * s), interpolation=cv2.INTER_CUBIC if s > 2 else cv2.INTER_AREA)
        return np.ascontiguousarray(out)
