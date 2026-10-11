"""Model license register (ARCHITECTURE §2.9, PRD "AI stack", risk "non-commercial model sneaks into
production").

``MODEL_LICENSES`` maps a canonical model id to its license. ``commercial_ok`` is ``True`` (cleared for
commercial use), ``False`` (non-commercial / research / restrictive terms) or ``None`` (terms must be
verified per checkpoint before production use — treated like ``False`` by the enforcement).

Every heavy provider calls :func:`enforce_commercial_license` before loading or using a model: in
``ENV=production`` anything whose ``commercial_ok`` is not ``True`` (including unknown ids) raises
``ProviderUnavailable`` unless ``ALLOW_NONCOMMERCIAL_MODELS=true`` (e.g. a purchased commercial license).
Development and test environments allow everything (benchmarks).

Model ids are matched case-insensitively; Hugging Face repo ids (``"Qwen/Qwen-Image-Edit-2511"``) and
the listed aliases resolve to the canonical id.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings
from app.core.errors import ProviderUnavailable
from app.core.i18n import register_messages

__all__ = [
    "MODEL_LICENSES",
    "ModelLicense",
    "commercial_status",
    "enforce_commercial_license",
    "get_license",
    "license_register",
    "model_license_summary",
    "normalize_model_id",
]

register_messages(
    {
        "ai.license_not_commercial": {
            "en": "The AI model '{model}' is not cleared for commercial use ({license}).",
            "id": "Model AI '{model}' tidak diizinkan untuk penggunaan komersial ({license}).",
        },
    }
)


@dataclass(frozen=True)
class ModelLicense:
    license: str
    commercial_ok: bool | None
    notes: str = ""
    name: str = ""
    url: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self, model_id: str) -> dict[str, Any]:
        return {
            "id": model_id,
            "name": self.name or model_id,
            "license": self.license,
            "commercial_ok": self.commercial_ok,
            "notes": self.notes,
            "url": self.url,
        }


_VERIFY = "Terms must be verified for the exact checkpoint before production use."

MODEL_LICENSES: dict[str, ModelLicense] = {
    # --- image editing / generation ---------------------------------------------------------------
    "qwen-image-edit-2511": ModelLicense(
        "Apache-2.0", True, "Default instruction/region editor; fits a 24 GB GPU in fp8.",
        "Qwen-Image-Edit-2511", "https://huggingface.co/Qwen/Qwen-Image-Edit-2511",
        ("qwen/qwen-image-edit-2511", "qwen-image-edit"),
    ),
    "flux2-klein-4b": ModelLicense(
        "Apache-2.0", True, "Catalog-reference (multi-reference) edits and fast drafts.",
        "FLUX.2 [klein] 4B", "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B",
        ("black-forest-labs/flux.2-klein-4b", "flux.2-klein-4b", "flux-2-klein-4b"),
    ),
    "z-image-turbo": ModelLicense(
        "Apache-2.0", True, "Fast inspiration boards / mood images.", "Z-Image Turbo", "",
        ("tongyi-mai/z-image-turbo", "z-image"),
    ),
    "flux1-kontext-dev": ModelLicense(
        "FLUX.1 [dev] Non-Commercial License", False, "Benchmarks only unless a commercial license is bought.",
        "FLUX.1 Kontext [dev]", "https://huggingface.co/black-forest-labs/FLUX.1-Kontext-dev",
        ("black-forest-labs/flux.1-kontext-dev", "flux.1-kontext-dev", "flux-kontext-dev"),
    ),
    "flux2-dev": ModelLicense(
        "FLUX [dev] Non-Commercial License", False, "Benchmarks only unless a commercial license is bought.",
        "FLUX.2 [dev]", "", ("black-forest-labs/flux.2-dev", "flux.2-dev"),
    ),
    "flux2-klein-9b": ModelLicense(
        "Non-commercial", False, "Benchmarks only unless a commercial license is bought.",
        "FLUX.2 [klein] 9B", "", ("black-forest-labs/flux.2-klein-9b", "flux.2-klein-9b"),
    ),
    "qwen-image-2.1": ModelLicense(
        "Non-commercial / research", False, "Benchmarks only.", "Qwen-Image-2.1", "",
        ("qwen/qwen-image-2.1",),
    ),
    "wan2.2": ModelLicense(
        "Apache-2.0", True, "P2 image-to-video walkthroughs.", "Wan 2.2", "", ("wan-2.2", "wan2.2-i2v"),
    ),
    # --- 3D -----------------------------------------------------------------------------------------
    "trellis2": ModelLicense(
        "MIT", True, "Photo → textured GLB; needs a 24 GB GPU.", "TRELLIS.2",
        "https://github.com/microsoft/TRELLIS.2", ("trellis.2", "microsoft/trellis.2", "trellis-2"),
    ),
    "pixal3d": ModelLicense("MIT", True, "Pixel-aligned image-to-3D alternative.", "Pixal3D", "", ()),
    "hunyuan3d-2.1": ModelLicense(
        "Tencent Hunyuan 3D Community License", False,
        "Excludes the EU, UK and South Korea and caps monthly users — evaluation only.",
        "Hunyuan3D 2.1", "", ("tencent/hunyuan3d-2.1", "hunyuan3d-2", "hunyuan3d"),
    ),
    "sam3d-objects": ModelLicense(
        "SAM License", False, "Outputs Gaussian splats; evaluation only.", "SAM 3D Objects", "",
        ("sam-3d-objects", "facebook/sam-3d-objects"),
    ),
    # --- segmentation / depth / matching -----------------------------------------------------------
    "sam3": ModelLicense(
        "SAM License", None, _VERIFY + " (SAM 3 text-prompted segmentation)", "SAM 3", "",
        ("sam-3", "facebook/sam3"),
    ),
    "sam2": ModelLicense("Apache-2.0", True, "SAM 2 / 2.1 checkpoints.", "SAM 2", "", ("sam2.1", "facebook/sam2")),
    "rf-detr-seg": ModelLicense(
        "Apache-2.0", True, "Venue-element segmentation (fine-tuned); Nano for on-device live recolor.",
        "RF-DETR-Seg", "", ("rf-detr-seg-nano", "rfdetr-seg", "roboflow/rf-detr-seg"),
    ),
    "depth-anything-3": ModelLicense(
        "Varies per checkpoint", None, _VERIFY, "Depth Anything 3", "", ("depth-anything-v3", "da3"),
    ),
    "depth-anything-v2-small": ModelLicense(
        "Apache-2.0", True, "Only the Small checkpoint is Apache-2.0.", "Depth Anything V2 Small", "",
        ("depth-anything/depth-anything-v2-small", "depth-anything-v2-small-hf"),
    ),
    "depth-anything-v2-large": ModelLicense(
        "CC-BY-NC-4.0", False, "Base/Large checkpoints are non-commercial.", "Depth Anything V2 Large", "",
        ("depth-anything-v2-base", "depth-anything/depth-anything-v2-large"),
    ),
    "midas-v21-small": ModelLicense("MIT", True, "MiDaS v2.1 small (ONNX).", "MiDaS v2.1 Small", "", ("midas-small",)),
    "mapanything": ModelLicense(
        "Apache-2.0", True, "Use the Apache-2.0 checkpoint (not the CC-BY-NC variant).", "MapAnything",
        "https://github.com/facebookresearch/map-anything", ("map-anything", "facebook/map-anything-apache"),
    ),
    "lightglue": ModelLicense("Apache-2.0", True, "Matcher for visual relocalization (P1).", "LightGlue", "", ()),
    "superpoint": ModelLicense(
        "Non-commercial (Magic Leap)", False, "SuperPoint weights are non-commercial; use ALIKED/DISK.",
        "SuperPoint", "", ("superpoint-weights",),
    ),
    "aliked": ModelLicense("Varies", None, _VERIFY, "ALIKED", "", ()),
    "disk": ModelLicense("Varies", None, _VERIFY, "DISK", "", ()),
    # --- quality / upscaling / matting -------------------------------------------------------------
    "real-esrgan": ModelLicense(
        "BSD-3-Clause", True, "2× detail zoom.", "Real-ESRGAN", "https://github.com/xinntao/Real-ESRGAN",
        ("realesrgan", "real-esrgan-x2", "realesrgan-x2plus", "realesrgan_x2plus"),
    ),
    "fsrcnn-x2": ModelLicense(
        "Apache-2.0", True, "OpenCV dnn_superres FSRCNN ×2 (Saafke/FSRCNN_Tensorflow).", "FSRCNN ×2",
        "https://github.com/Saafke/FSRCNN_Tensorflow", ("fsrcnn", "fsrcnn_x2"),
    ),
    "siglip2": ModelLicense(
        "Apache-2.0", True, "Catalog-fidelity similarity.", "SigLIP 2", "", ("siglip-2", "google/siglip2"),
    ),
    "lpips": ModelLicense("BSD-2-Clause", True, "Perceptual similarity outside masks.", "LPIPS", "", ()),
    "birefnet": ModelLicense("MIT", True, "Background removal.", "BiRefNet", "", ("zhengpeng7/birefnet",)),
    "u2net": ModelLicense("Apache-2.0", True, "Background removal.", "U²-Net", "", ("u2netp", "isnet-general-use")),
    "rmbg-2.0": ModelLicense(
        "CC-BY-NC-4.0", False, "BRIA background removal; non-commercial.", "BRIA RMBG 2.0", "",
        ("briaai/rmbg-2.0", "rmbg-1.4", "briaai/rmbg-1.4"),
    ),
    # --- privacy / classical -----------------------------------------------------------------------
    "yunet": ModelLicense(
        "MIT", True, "OpenCV Zoo face detector (face_detection_yunet_2023mar.onnx).", "YuNet",
        "https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet",
        ("face_detection_yunet_2023mar", "face-detection-yunet"),
    ),
    "opencv": ModelLicense(
        "Apache-2.0", True,
        "OpenCV built-ins (HOG people detector, GrabCut, superpixels, …); bundled Haar cascades are under the "
        "BSD-style Intel License Agreement.",
        "OpenCV built-ins", "https://opencv.org/license/",
        ("opencv-builtins", "opencv-haar", "haar", "hog", "opencv-hog", "grabcut", "classical"),
    ),
    # --- hosted LLM ---------------------------------------------------------------------------------
    "gemini-3.8-flash": ModelLicense(
        "Gemini API Terms of Service", True,
        "Hosted service. Free tier: content may be used to improve Google products — only people-masked "
        "images are sent, and only with the organization's consent.",
        "Gemini 3.8 Flash", "https://ai.google.dev/gemini-api/terms", (),
    ),
    "gemini-3.5-flash-lite": ModelLicense(
        "Gemini API Terms of Service", True, "Hosted service (see gemini-3.8-flash notes).",
        "Gemini 3.5 Flash-Lite", "https://ai.google.dev/gemini-api/terms", (),
    ),
}


def _build_alias_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for model_id, lic in MODEL_LICENSES.items():
        index[model_id.lower()] = model_id
        for alias in lic.aliases:
            index[alias.lower()] = model_id
    return index


_ALIASES = _build_alias_index()


def normalize_model_id(model_id: str) -> str | None:
    """Canonical register id for ``model_id`` (case-insensitive, aliases, ``org/name`` repo ids) or None."""
    if not isinstance(model_id, str):
        return None
    key = model_id.strip().lower()
    if not key:
        return None
    if key in _ALIASES:
        return _ALIASES[key]
    if "/" in key:
        tail = key.rsplit("/", 1)[1]
        if tail in _ALIASES:
            return _ALIASES[tail]
    for suffix in (".onnx", ".pb", ".pth", ".safetensors", ".bin"):
        if key.endswith(suffix) and key[: -len(suffix)] in _ALIASES:
            return _ALIASES[key[: -len(suffix)]]
    return None


def get_license(model_id: str) -> ModelLicense | None:
    """The register entry for ``model_id`` (``None`` when unknown)."""
    canonical = normalize_model_id(model_id)
    return MODEL_LICENSES.get(canonical) if canonical else None


def commercial_status(model_id: str) -> tuple[bool, str]:
    """``(allowed_here, reason)`` under the current settings — never raises (for ``is_available``)."""
    settings = get_settings()
    lic = get_license(model_id)
    if settings.ENV != "production":
        return True, "non-production environment"
    if settings.ALLOW_NONCOMMERCIAL_MODELS:
        return True, "ALLOW_NONCOMMERCIAL_MODELS=true"
    if lic is None:
        return False, f"model '{model_id}' is not in the license register"
    if lic.commercial_ok is True:
        return True, lic.license
    if lic.commercial_ok is None:
        return False, f"license of '{model_id}' must be verified ({lic.license})"
    return False, f"'{model_id}' is not licensed for commercial use ({lic.license})"


def enforce_commercial_license(model_id: str) -> None:
    """Raise ``ProviderUnavailable("ai.license_not_commercial")`` when ``model_id`` may not be used here.

    Production (``ENV=production``) requires ``commercial_ok is True`` unless
    ``ALLOW_NONCOMMERCIAL_MODELS``; other environments allow every model.
    """
    ok, reason = commercial_status(model_id)
    if ok:
        return
    lic = get_license(model_id)
    raise ProviderUnavailable(
        "ai.license_not_commercial",
        params={"model": model_id, "license": lic.license if lic else "unknown"},
        details={"model": model_id, "reason": reason, "commercial_ok": lic.commercial_ok if lic else None},
    )


def license_register() -> list[dict[str, Any]]:
    """The whole register as JSON-able dicts (for ``GET /api/v1/ai/status``)."""
    return [lic.to_dict(model_id) for model_id, lic in MODEL_LICENSES.items()]


def model_license_summary(model_id: str) -> dict[str, Any]:
    """``{id, license, commercial_ok}`` for a provider's model (unknown ids → license "unknown")."""
    lic = get_license(model_id)
    canonical = normalize_model_id(model_id) or model_id
    if lic is None:
        return {"id": model_id, "license": "unknown", "commercial_ok": None}
    return {"id": canonical, "license": lic.license, "commercial_ok": lic.commercial_ok}
