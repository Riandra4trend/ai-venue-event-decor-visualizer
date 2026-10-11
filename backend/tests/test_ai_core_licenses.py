"""app.ai.licenses — model license register and commercial-use enforcement (ARCHITECTURE §2.9)."""

from __future__ import annotations

import pytest

from app.ai.licenses import (
    MODEL_LICENSES,
    commercial_status,
    enforce_commercial_license,
    get_license,
    license_register,
    model_license_summary,
    normalize_model_id,
)
from app.core.config import reset_settings
from app.core.errors import ProviderUnavailable

# Every model named in the PRD/architecture with its expected commercial status.
EXPECTED = {
    "qwen-image-edit-2511": True,
    "flux2-klein-4b": True,
    "z-image-turbo": True,
    "flux1-kontext-dev": False,
    "flux2-dev": False,
    "flux2-klein-9b": False,
    "qwen-image-2.1": False,
    "trellis2": True,
    "pixal3d": True,
    "hunyuan3d-2.1": False,
    "sam3d-objects": False,
    "sam3": None,
    "rf-detr-seg": True,
    "depth-anything-3": None,
    "mapanything": True,
    "real-esrgan": True,
    "siglip2": True,
    "lpips": True,
    "wan2.2": True,
    "yunet": True,
    "opencv": True,
    "superpoint": False,
    "aliked": None,
    "disk": None,
    "fsrcnn-x2": True,
    "gemini-3.8-flash": True,
    "gemini-3.5-flash-lite": True,
}


def _env(monkeypatch: pytest.MonkeyPatch, env: str, allow: bool = False) -> None:
    monkeypatch.setenv("ENV", env)
    monkeypatch.setenv("ALLOW_NONCOMMERCIAL_MODELS", "true" if allow else "false")
    if env == "production":
        monkeypatch.setenv("SECRET_KEY", "x" * 48)
    reset_settings()


def test_register_covers_every_named_model() -> None:
    for model_id, commercial_ok in EXPECTED.items():
        lic = get_license(model_id)
        assert lic is not None, model_id
        assert lic.commercial_ok is commercial_ok, model_id
        assert lic.license and lic.name
    assert MODEL_LICENSES["trellis2"].license == "MIT"
    assert MODEL_LICENSES["real-esrgan"].license.startswith("BSD-3")
    assert MODEL_LICENSES["lpips"].license.startswith("BSD-2")
    assert MODEL_LICENSES["qwen-image-edit-2511"].license == "Apache-2.0"


@pytest.mark.parametrize(
    ("alias", "canonical"),
    [
        ("Qwen/Qwen-Image-Edit-2511", "qwen-image-edit-2511"),
        ("black-forest-labs/FLUX.2-klein-4B", "flux2-klein-4b"),
        ("FLUX.1-Kontext-dev", "flux1-kontext-dev"),
        ("microsoft/TRELLIS.2", "trellis2"),
        ("face_detection_yunet_2023mar.onnx", "yunet"),
        ("FSRCNN_x2.pb", "fsrcnn-x2"),
        ("  SAM3  ", "sam3"),
        ("facebook/sam3", "sam3"),
        ("realesrgan_x2plus", "real-esrgan"),
        ("haar", "opencv"),
    ],
)
def test_normalize_model_id_aliases(alias: str, canonical: str) -> None:
    assert normalize_model_id(alias) == canonical


def test_normalize_model_id_unknown() -> None:
    assert normalize_model_id("totally-unknown") is None
    assert normalize_model_id("") is None
    assert normalize_model_id(None) is None  # type: ignore[arg-type]
    assert get_license("totally-unknown") is None


@pytest.mark.parametrize("env", ["development", "test"])
def test_non_production_allows_everything(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    _env(monkeypatch, env)
    for model_id in ("flux1-kontext-dev", "sam3", "hunyuan3d-2.1", "unknown-model"):
        enforce_commercial_license(model_id)  # does not raise
        ok, reason = commercial_status(model_id)
        assert ok and "non-production" in reason


def test_production_blocks_non_commercial_and_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, "production")
    for model_id in ("qwen-image-edit-2511", "Qwen/Qwen-Image-Edit-2511", "trellis2", "yunet", "opencv"):
        enforce_commercial_license(model_id)
        assert commercial_status(model_id)[0] is True
    for model_id, fragment in (("flux1-kontext-dev", "not licensed for commercial use"),
                               ("FLUX.2-dev", "not licensed for commercial use"),
                               ("sam3", "must be verified"),
                               ("depth-anything-3", "must be verified"),
                               ("unknown-model", "not in the license register")):
        ok, reason = commercial_status(model_id)
        assert not ok and fragment in reason, (model_id, reason)
        with pytest.raises(ProviderUnavailable) as exc:
            enforce_commercial_license(model_id)
        assert exc.value.code == "ai.license_not_commercial" and exc.value.status == 503
        assert exc.value.details["model"] == model_id


def test_production_override_allows_noncommercial(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, "production", allow=True)
    for model_id in ("flux1-kontext-dev", "sam3", "unknown-model"):
        enforce_commercial_license(model_id)
        ok, reason = commercial_status(model_id)
        assert ok and "ALLOW_NONCOMMERCIAL_MODELS" in reason


def test_license_error_is_localized(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, "production")
    with pytest.raises(ProviderUnavailable) as exc:
        enforce_commercial_license("flux2-klein-9b")
    assert "flux2-klein-9b" in exc.value.message("en")
    assert "komersial" in exc.value.message("id")


def test_production_hides_unlicensed_privacy_gpu_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """The GPU privacy provider uses SAM 3 (terms unverified): unavailable in production even when configured."""
    from app.ai.registry import select_provider

    _env(monkeypatch, "production")
    monkeypatch.setenv("GPU_SERVER_URL", "http://gpu.invalid:9000")
    reset_settings()
    from app.ai.gpu_client import reset_gpu_client

    reset_gpu_client()
    try:
        sel = select_provider("privacy", "gpu_http")
        assert sel.provider.name == "haar" and sel.degraded
        assert "sam3" in (sel.reason or "")
    finally:
        reset_gpu_client()


def test_license_register_and_summary() -> None:
    rows = license_register()
    assert len(rows) == len(MODEL_LICENSES)
    assert set(rows[0]) == {"id", "name", "license", "commercial_ok", "notes", "url"}
    assert {r["id"] for r in rows} >= set(EXPECTED)
    assert model_license_summary("Qwen/Qwen-Image-Edit-2511") == {
        "id": "qwen-image-edit-2511", "license": "Apache-2.0", "commercial_ok": True}
    assert model_license_summary("mystery") == {"id": "mystery", "license": "unknown", "commercial_ok": None}
