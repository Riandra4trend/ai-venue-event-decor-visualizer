"""app.ai.registry: provider registration, selection, fallback and status (ARCHITECTURE §2.9)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from app.ai import registry as R
from app.ai.base import PROVIDER_KINDS, Detection, PrivacyProvider, Provider, UpscaleProvider
from app.core.config import reset_settings
from app.core.errors import ProviderUnavailable

KIND = "regtest"


@pytest.fixture
def make_provider() -> Iterator[Callable[..., type[Provider]]]:
    """Factory for throw-away providers of the private kind ``regtest`` (unregistered afterwards)."""
    created: list[tuple[str, str]] = []

    def make(name: str, priority: int, *, available: bool = True, reason: str = "ok", kind: str = KIND,
             raises: bool = False, init_raises: bool = False, models: tuple[str, ...] = ()) -> type[Provider]:
        def is_available(self: Provider) -> tuple[bool, str]:
            if raises:
                raise RuntimeError("probe exploded")
            return available, reason

        attrs: dict[str, Any] = {"kind": kind, "name": name, "priority": priority, "models": list(models),
                                 "is_available": is_available}
        if init_raises:
            def __init__(self: Provider) -> None:  # noqa: N807
                raise OSError("weights missing")

            attrs["__init__"] = __init__
        cls = type(f"Fake_{name.replace('-', '_')}", (Provider,), attrs)
        R.register_provider(cls)
        created.append((kind, name))
        return cls

    yield make
    for kind, name in created:
        R.unregister_provider(kind, name)


def _set_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    reset_settings()


# ---------------------------------------------------------------------------------------------
# selection
# ---------------------------------------------------------------------------------------------
def test_auto_selects_highest_priority_available(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("cpu", 10)
    make_provider("local", 50)
    make_provider("gpu", 100, available=False, reason="GPU_SERVER_URL is not set")
    sel = R.select_provider(KIND)
    assert sel.provider.name == "local" and sel.requested == "auto" and sel.degraded is False and sel.reason is None
    assert R.get_provider(KIND).name == "local"
    assert R.get_provider(KIND).degraded is False


def test_priority_ties_are_broken_by_name(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("zeta", 10)
    make_provider("alpha", 10)
    assert R.select_provider(KIND).provider.name == "alpha"


def test_named_provider_is_used_when_available(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("cpu", 10)
    make_provider("local", 50)
    sel = R.select_provider(KIND, "cpu")
    assert sel.provider.name == "cpu" and sel.degraded is False and sel.requested == "cpu"
    assert R.select_provider(KIND, " CPU ").provider.name == "cpu"  # normalized


def test_named_unavailable_falls_back_with_degraded_flag(make_provider: Callable[..., type[Provider]],
                                                         caplog: pytest.LogCaptureFixture) -> None:
    make_provider("cpu", 10)
    make_provider("gpu", 100, available=False, reason="server down")
    with caplog.at_level(logging.WARNING, logger="app.ai.registry"):
        sel = R.select_provider(KIND, "gpu")
    assert sel.provider.name == "cpu" and sel.degraded is True and sel.requested == "gpu"
    assert sel.reason == "gpu: server down"
    assert any("falling back" in r.getMessage() for r in caplog.records)
    provider = R.get_provider(KIND, "gpu")
    assert provider.name == "cpu" and provider.degraded is True
    assert provider.result_meta() == {"provider": "cpu", "degraded": True}
    # a later normal selection in the same context clears the flag again
    assert R.get_provider(KIND).degraded is False


def test_unknown_named_provider_falls_back(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("cpu", 10)
    sel = R.select_provider(KIND, "does-not-exist")
    assert sel.provider.name == "cpu" and sel.degraded and "unknown provider" in (sel.reason or "")


def test_no_available_provider_raises_503(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("gpu", 100, available=False, reason="not configured")
    make_provider("broken", 10, raises=True)
    with pytest.raises(ProviderUnavailable) as exc:
        R.select_provider(KIND)
    err = exc.value
    assert err.code == "ai.provider_unavailable" and err.status == 503
    reasons = {p["name"]: p["reason"] for p in err.details["providers"]}
    assert reasons == {"gpu": R.REASON_NOT_CONFIGURED, "broken": R.REASON_CHECK_FAILED}
    assert "probe exploded" not in str(err.details)
    with pytest.raises(ProviderUnavailable):
        R.get_provider(KIND, "gpu")
    with pytest.raises(ProviderUnavailable):
        R.select_provider("kind-without-providers")


def test_failing_constructor_is_reported_not_raised(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("heavy", 50, init_raises=True)
    make_provider("cpu", 10)
    assert R.select_provider(KIND).provider.name == "cpu"
    rows = [p for p in R.providers_status() if p["kind"] == KIND]
    heavy = next(p for p in rows if p["name"] == "heavy")
    assert heavy["available"] is False and heavy["reason"] == R.REASON_INIT_FAILED


def test_instances_are_shared_and_listed(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("cpu", 10)
    make_provider("off", 20, available=False)
    a, b = R.get_provider(KIND), R.get_provider(KIND)
    assert a is b
    assert [p.name for p in R.list_providers(KIND)] == ["off", "cpu"]
    assert [p.name for p in R.list_providers(KIND, available_only=True)] == ["cpu"]
    R.reset_instances()
    assert R.get_provider(KIND) is not a


def test_degraded_flag_is_per_thread(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("cpu", 10)
    make_provider("gpu", 100, available=False)
    barrier = threading.Barrier(2)
    results: dict[str, Any] = {}

    def worker(label: str, name: str | None) -> None:
        provider = R.get_provider(KIND, name)
        barrier.wait()  # both threads hold the same shared instance now
        results[label] = (provider.name, provider.degraded, provider.result_meta())

    threads = [threading.Thread(target=worker, args=("degraded", "gpu")), threading.Thread(target=worker, args=("auto", None))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert results["degraded"] == ("cpu", True, {"provider": "cpu", "degraded": True})
    assert results["auto"] == ("cpu", False, {"provider": "cpu", "degraded": False})


# ---------------------------------------------------------------------------------------------
# registration rules
# ---------------------------------------------------------------------------------------------
def test_register_provider_validation(make_provider: Callable[..., type[Provider]]) -> None:
    with pytest.raises(TypeError):
        R.register_provider(object)  # type: ignore[arg-type]

    class Abstract(UpscaleProvider):  # missing upscale()
        name = "abstract-one"
        priority = 1

        def is_available(self) -> tuple[bool, str]:
            return True, "ok"

    with pytest.raises(TypeError):
        R.register_provider(Abstract)
    for bad_name in ("Bad Name", "", "x" * 80, None):
        bad = type("BadName", (Provider,), {"kind": KIND, "name": bad_name, "priority": 1,
                                            "is_available": lambda self: (True, "")})
        with pytest.raises(ValueError):
            R.register_provider(bad)
    bad_priority = type("BadPriority", (Provider,), {"kind": KIND, "name": "p", "priority": "high",
                                                     "is_available": lambda self: (True, "")})
    with pytest.raises(ValueError):
        R.register_provider(bad_priority)
    bad_kind = type("BadKind", (Provider,), {"kind": "Bad Kind", "name": "p", "priority": 1,
                                             "is_available": lambda self: (True, "")})
    with pytest.raises(ValueError):
        R.register_provider(bad_kind)
    first = make_provider("dup", 10)
    assert R.register_provider(first) is first  # same class again: fine
    reloaded = type("Fake_dup", (Provider,), {"kind": KIND, "name": "dup", "priority": 15,
                                              "is_available": lambda self: (True, "")})
    assert R.register_provider(reloaded) is reloaded  # same module + qualname: a module reload replaces it
    assert R.select_provider(KIND, "dup").provider.priority == 15
    other = type("SomethingElse", (Provider,), {"kind": KIND, "name": "dup", "priority": 20,
                                                "is_available": lambda self: (True, "")})
    with pytest.raises(ValueError):
        R.register_provider(other)  # a different class claiming the same kind/name


def test_kind_subclass_registration_and_detection_type() -> None:
    @R.register_provider
    class TinyPrivacy(PrivacyProvider):
        name = "tiny-test-privacy"
        priority = 1

        def is_available(self) -> tuple[bool, str]:
            return True, "ok"

        def detect(self, image: Any) -> list[Detection]:
            return [Detection("face", (1, 2, 3, 4), 0.9)]

    try:
        assert TinyPrivacy.kind == "privacy"
        provider = R.get_provider("privacy", "tiny-test-privacy")
        assert provider.detect(None)[0].to_dict(10, 10) == {"kind": "face", "box": [0.1, 0.2, 0.3, 0.4], "score": 0.9}
        assert provider.describe() == {"kind": "privacy", "name": "tiny-test-privacy", "priority": 1, "models": []}
    finally:
        R.unregister_provider("privacy", "tiny-test-privacy")
    R.unregister_provider("privacy", "never-registered")  # unknown names are ignored


# ---------------------------------------------------------------------------------------------
# settings-driven selection with the real privacy providers
# ---------------------------------------------------------------------------------------------
def test_ai_setting_selects_real_privacy_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    # tests run with GPU_SERVER_URL="" and an empty MODELS_DIR: only the bundled Haar provider is available
    assert R.requested_provider("privacy") == "auto"
    assert R.select_provider("privacy").provider.name == "haar"
    _set_env(monkeypatch, AI_PRIVACY="yunet")
    assert R.requested_provider("privacy") == "yunet"
    sel = R.select_provider("privacy")
    assert sel.provider.name == "haar" and sel.degraded and sel.requested == "yunet"
    assert "face_detection_yunet_2023mar.onnx" in (sel.reason or "")
    _set_env(monkeypatch, AI_PRIVACY="HAAR")
    sel = R.select_provider("privacy")
    assert sel.provider.name == "haar" and not sel.degraded
    _set_env(monkeypatch, AI_PRIVACY="gpu_http")
    sel = R.select_provider("privacy")
    assert sel.degraded and "GPU_SERVER_URL" in (sel.reason or "")


# ---------------------------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------------------------
def test_providers_status_shape(make_provider: Callable[..., type[Provider]]) -> None:
    make_provider("cpu", 10, models=("opencv",))
    make_provider("gpu", 100, available=False, reason="down", models=("sam3", "made-up-model"))
    status = R.providers_status()
    keys = {"kind", "name", "priority", "available", "reason", "selected", "requested", "degraded", "models"}
    assert status and all(set(row) == keys for row in status)
    kinds = [row["kind"] for row in status]
    assert kinds == sorted(kinds)
    for kind in {row["kind"] for row in status}:
        prios = [row["priority"] for row in status if row["kind"] == kind]
        assert prios == sorted(prios, reverse=True)
    mine = {row["name"]: row for row in status if row["kind"] == KIND}
    assert mine["cpu"]["selected"] is True and mine["gpu"]["selected"] is False
    assert mine["gpu"]["available"] is False and mine["gpu"]["reason"] == R.REASON_UNAVAILABLE
    assert mine["cpu"]["reason"] == R.REASON_OK
    assert mine["cpu"]["models"] == [{"id": "opencv", "license": "Apache-2.0", "commercial_ok": True}]
    assert mine["gpu"]["models"] == [{"id": "sam3", "license": "SAM License", "commercial_ok": None},
                                     {"id": "made-up-model", "license": "unknown", "commercial_ok": None}]
    privacy = {row["name"]: row for row in status if row["kind"] == "privacy"}
    assert {"haar", "yunet", "gpu_http"} <= set(privacy)
    assert privacy["haar"]["selected"] and privacy["haar"]["priority"] == 10
    assert privacy["yunet"]["priority"] == 50 and privacy["gpu_http"]["priority"] == 100


def test_kinds_status_and_discovery() -> None:
    status = R.kinds_status()
    assert set(PROVIDER_KINDS) <= set(status)
    assert status["privacy"]["available"] is True and status["privacy"]["selected"] == "haar"
    assert set(status["privacy"]) == {"requested", "selected", "degraded", "available", "reason"}
    assert R.discover_providers() == []  # already imported: idempotent
    assert isinstance(R.discovery_errors(), dict)
    assert not any(name.startswith(("app.ai.privacy", "app.ai.gemini", "app.ai.gpu_client"))
                   for name in R.discovery_errors())


def test_ai_status_endpoint(client: Any, owner: Any) -> None:
    response = client.get("/api/v1/ai/status", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    names = {(p["kind"], p["name"]) for p in body["providers"]}
    assert ("privacy", "haar") in names and ("privacy", "yunet") in names
    licenses = {row["model_id"]: row for row in body["licenses"]}
    assert licenses["qwen-image-edit-2511"]["commercial_ok"] is True
    assert licenses["flux1-kontext-dev"]["commercial_ok"] is False
    assert body["env"] == "test"
    reasons = {(p["kind"], p["name"]): p["reason"] for p in body["providers"]}
    assert reasons[("privacy", "yunet")] == R.REASON_MODEL_MISSING
    assert reasons[("privacy", "gpu_http")] == R.REASON_NOT_CONFIGURED
    assert "GPU_SERVER_URL" not in response.text and "download_models" not in response.text
    assert client.get("/api/v1/ai/status").status_code == 401


@pytest.mark.parametrize(
    ("available", "reason", "code"),
    [
        (True, "anything", R.REASON_OK),
        (False, "GPU_SERVER_URL is not set", R.REASON_NOT_CONFIGURED),
        (False, "face_detection_yunet_2023mar.onnx not found in MODELS_DIR (run app.scripts.download_models)",
         R.REASON_MODEL_MISSING),
        (False, "'flux1-kontext-dev' is not licensed for commercial use (FLUX.1 [dev] Non-Commercial)",
         R.REASON_LICENSE_RESTRICTED),
        (False, "initialisation failed: OSError", R.REASON_INIT_FAILED),
        (False, "availability check failed: RuntimeError", R.REASON_CHECK_FAILED),
        (False, "unknown provider", R.REASON_UNKNOWN_PROVIDER),
        (False, "HTTP 503", R.REASON_UNAVAILABLE),
    ],
)
def test_reason_codes_never_carry_operator_text(available: bool, reason: str, code: str) -> None:
    assert R.reason_code(available, reason) == code


def test_repeated_fallback_warnings_are_throttled(make_provider: Callable[..., type[Provider]],
                                                  caplog: pytest.LogCaptureFixture) -> None:
    make_provider("cpu", 10)
    make_provider("gpu", 100, available=False, reason="server down")
    with caplog.at_level(logging.DEBUG, logger="app.ai.registry"):
        for _ in range(5):
            R.select_provider(KIND, "gpu")
    fallbacks = [r for r in caplog.records if "falling back" in r.getMessage()]
    assert [r.levelno for r in fallbacks] == [logging.WARNING] + [logging.DEBUG] * 4
