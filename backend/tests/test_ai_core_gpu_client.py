"""app.ai.gpu_client — HTTP client for the optional GPU inference server (ARCHITECTURE §2.10).

Every test uses ``httpx.MockTransport``: no network access.
"""

from __future__ import annotations

import base64
import io
import json
from collections.abc import Callable
from typing import Any

import httpx
import numpy as np
import pytest
from PIL import Image

from app.ai.gpu_client import (
    GpuClient,
    b64_png,
    decode_b64_bytes,
    decode_b64_image,
    decode_b64_mask,
    decode_b64_png16,
    decode_b64_rgba,
    get_gpu_client,
    reset_gpu_client,
)
from app.core.config import reset_settings
from app.core.errors import ProviderUnavailable
from app.imaging.io import encode_png

URL = "http://gpu.test:9000"
TOKEN = "s3cret-token"


class Recorder:
    """A scripted handler: each entry is a response, an exception to raise, or a callable(request)."""

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return item(request)
        return item


def make_client(handler: Callable[[httpx.Request], httpx.Response], **kw: Any) -> tuple[GpuClient, list[float]]:
    sleeps: list[float] = []
    client = GpuClient(URL, TOKEN, 30.0, transport=httpx.MockTransport(handler), sleep=sleeps.append,
                       backoff_s=0.5, **kw)
    return client, sleeps


def ok(body: Any, status: int = 200, **headers: str) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers)


# ---------------------------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------------------------
def test_post_sends_bearer_multipart_and_json_form() -> None:
    rec = Recorder(ok({"masks": []}))
    client, _ = make_client(rec)
    img = np.zeros((8, 12, 3), np.uint8)
    body = client.post("/v1/segment", files={"image": img, "refs[]": [b"\x89PNG\r\n\x1a\n" + b"0" * 10, ("a.webp", b"RIFF0000WEBP")]},
                       data={"classes": ["wall", "floor"], "threshold": 0.4, "note": "plain", "skip": None})
    assert body == {"masks": []}
    req = rec.requests[0]
    assert req.method == "POST" and str(req.url) == URL + "/v1/segment"
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert req.headers["content-type"].startswith("multipart/form-data")
    content = req.read()
    assert b'name="image"; filename="image0.png"' in content and b"Content-Type: image/png" in content
    assert content.count(b'name="refs[]"') == 2 and b'filename="a.webp"' in content
    assert b'name="classes"\r\n\r\n["wall","floor"]' in content
    assert b'name="threshold"\r\n\r\n0.4' in content and b'name="note"\r\n\r\nplain' in content
    assert b'name="skip"' not in content
    # the PNG part decodes to the array that was sent
    start = content.index(b"\x89PNG")
    end = content.index(b"\r\n--", start)
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(content[start:end]))), img)


def test_no_token_means_no_auth_header() -> None:
    rec = Recorder(ok({"ok": True}))
    client = GpuClient(URL, "", 10.0, transport=httpx.MockTransport(rec))
    client.get("/v1/health")
    assert "authorization" not in rec.requests[0].headers


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429, 408])
def test_retries_retryable_statuses_then_succeeds(status: int) -> None:
    rec = Recorder(ok({"error": "busy"}, status), ok({"error": "busy"}, status), ok({"png_b64": "x"}))
    client, sleeps = make_client(rec)
    assert client.post("/v1/upscale", files={"image": b"\xff\xd8\xff\xe0"}, data={"scale": 2}) == {"png_b64": "x"}
    assert len(rec.requests) == 3
    assert sleeps == [0.5, 1.0]  # exponential backoff


def test_retries_connection_errors() -> None:
    rec = Recorder(httpx.ConnectError("refused"), httpx.ReadError("reset"), ok({"score": 0.9}))
    client, sleeps = make_client(rec)
    assert client.post("/v1/similarity", files={"image_a": b"a", "image_b": b"b"})["score"] == 0.9
    assert len(rec.requests) == 3 and len(sleeps) == 2


def test_gives_up_after_max_retries() -> None:
    rec = Recorder(ok({}, 503))
    client, sleeps = make_client(rec, max_retries=2)
    with pytest.raises(ProviderUnavailable) as exc:
        client.post("/v1/edit", data={"params": {"prompt": "x"}})
    assert exc.value.code == "ai.gpu_unavailable" and exc.value.status == 503
    assert exc.value.details["reason"] == "HTTP 503"
    assert len(rec.requests) == 3 and len(sleeps) == 2
    rec2 = Recorder(httpx.ConnectError("refused"))
    client2, _ = make_client(rec2, max_retries=1)
    with pytest.raises(ProviderUnavailable) as exc2:
        client2.post("/v1/edit")
    assert exc2.value.details["reason"] == "ConnectError" and len(rec2.requests) == 2


def test_honours_retry_after_capped() -> None:
    rec = Recorder(ok({}, 429, **{"Retry-After": "3"}), ok({}, 503, **{"Retry-After": "120"}), ok({"ok": 1}))
    client, sleeps = make_client(rec)
    client.post("/v1/depth", files={"image": b"x"})
    assert sleeps == [3.0, 10.0]


def test_read_timeout_is_not_retried() -> None:
    rec = Recorder(httpx.ReadTimeout("slow"))
    client, sleeps = make_client(rec)
    with pytest.raises(ProviderUnavailable) as exc:
        client.post("/v1/image-to-3d", files={"images[]": [b"a"]})
    assert exc.value.code == "ai.gpu_timeout"
    assert len(rec.requests) == 1 and sleeps == []


def test_client_errors_are_not_retried() -> None:
    rec = Recorder(ok({"detail": "bad params"}, 422))
    client, sleeps = make_client(rec)
    with pytest.raises(ProviderUnavailable) as exc:
        client.post("/v1/edit", data={"params": {}})
    assert exc.value.code == "ai.gpu_error" and exc.value.params == {"status": 422}
    assert exc.value.details["error"] == {"detail": "bad params"}
    assert len(rec.requests) == 1 and sleeps == []
    rec401 = Recorder(httpx.Response(401, text="nope"))
    client401, _ = make_client(rec401)
    with pytest.raises(ProviderUnavailable) as exc401:
        client401.post("/v1/edit")
    assert exc401.value.details["error"] == "nope"


def test_bad_responses() -> None:
    client, _ = make_client(Recorder(httpx.Response(200, text="<html>oops</html>")))
    with pytest.raises(ProviderUnavailable) as exc:
        client.post("/v1/cutout", files={"image": b"x"})
    assert exc.value.code == "ai.gpu_bad_response"
    client2, _ = make_client(Recorder(ok([1, 2, 3])))
    with pytest.raises(ProviderUnavailable) as exc2:
        client2.post("/v1/cutout")
    assert exc2.value.details["reason"] == "JSON is not an object"


def test_path_validation_and_repr() -> None:
    client, _ = make_client(Recorder(ok({})))
    for bad in ("v1/health", "http://evil/v1", "/v1/../admin", 42):
        with pytest.raises(ValueError):
            client.post(bad)  # type: ignore[arg-type]
    assert TOKEN not in repr(client) and URL in repr(client)
    with pytest.raises(TypeError):
        client.post("/v1/segment", files={"image": 3.14})
    with pytest.raises(ValueError):
        GpuClient(URL, TOKEN, 0.0)


def test_timeout_is_passed_per_request() -> None:
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions.get("timeout"))
        return ok({"ok": True})

    client, _ = make_client(handler)
    client.post("/v1/depth", timeout=7.5)
    client.get("/v1/health")
    assert seen[0]["read"] == 7.5
    assert seen[1]["read"] == 30.0


# ---------------------------------------------------------------------------------------------
# configuration & health
# ---------------------------------------------------------------------------------------------
def test_unconfigured_client() -> None:
    client = GpuClient("", TOKEN, 10.0)
    assert client.configured is False and client.available() is False
    assert client.status() == (False, "GPU_SERVER_URL is not set")
    with pytest.raises(ProviderUnavailable) as exc:
        client.post("/v1/segment")
    assert exc.value.code == "ai.gpu_unavailable"


def test_health_and_cached_status(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ai.gpu_client as gc

    now = [1000.0]
    monkeypatch.setattr(gc.time, "monotonic", lambda: now[0])
    health = {"ok": True, "models": {"edit": ["qwen-image-edit-2511", "flux2-klein-4b"]}, "gpu": {"name": "L4", "vram_gb": 24}}
    rec = Recorder(ok(health))
    client, _ = make_client(rec, health_ttl_s=30.0)
    assert client.health() == health
    assert client.available() is True and client.status() == (True, "ok")
    assert client.server_models("edit") == ["qwen-image-edit-2511", "flux2-klein-4b"]
    assert client.server_models("depth") == []
    assert len(rec.requests) == 1  # cached
    now[0] += 31
    client.status()
    assert len(rec.requests) == 2  # refreshed after the TTL
    assert rec.requests[0].url.path == "/v1/health" and rec.requests[0].method == "GET"


def test_unhealthy_server_is_rechecked_sooner(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ai.gpu_client as gc

    now = [0.0]
    monkeypatch.setattr(gc.time, "monotonic", lambda: now[0])
    rec = Recorder(httpx.ConnectError("down"), ok({"ok": False}), ok({"ok": True}))
    client, sleeps = make_client(rec, health_ttl_s=60.0)
    ok_, reason = client.status()
    assert ok_ is False and reason == "ConnectError"
    assert sleeps == []  # health checks are not retried
    now[0] += 5
    assert client.status()[0] is False and len(rec.requests) == 1  # still cached
    now[0] += 6
    assert client.status() == (False, "server reports not ok")
    now[0] += 11
    assert client.available() is True
    assert client.available(check_health=False) is True


def test_singleton_follows_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_gpu_client()
    try:
        first = get_gpu_client()
        assert first.configured is False and get_gpu_client() is first
        monkeypatch.setenv("GPU_SERVER_URL", URL + "/")
        monkeypatch.setenv("GPU_SERVER_TOKEN", "tok")
        monkeypatch.setenv("GPU_TIMEOUT_SEC", "12")
        reset_settings()
        second = get_gpu_client()
        assert second is not first and second.base_url == URL and second.timeout == 12.0
        assert get_gpu_client() is second
    finally:
        reset_gpu_client()


# ---------------------------------------------------------------------------------------------
# base64 helpers
# ---------------------------------------------------------------------------------------------
def test_base64_image_helpers_round_trip() -> None:
    rgb = (np.arange(4 * 5 * 3) % 256).astype(np.uint8).reshape(4, 5, 3)
    assert np.array_equal(decode_b64_image(b64_png(rgb)), rgb)
    rgba = np.dstack([rgb, np.full((4, 5), 128, np.uint8)])
    assert np.array_equal(decode_b64_rgba(b64_png(rgba)), rgba)
    assert np.array_equal(decode_b64_image("data:image/png;base64," + b64_png(rgb)), rgb)
    spaced = b64_png(rgb)
    assert np.array_equal(decode_b64_image(spaced[:10] + "\n" + spaced[10:]), rgb)


def test_base64_mask_and_depth_helpers() -> None:
    mask = np.zeros((6, 8), np.uint8)
    mask[1:4, 2:6] = 200
    out = decode_b64_mask(b64_png(mask))
    assert out.shape == (6, 8) and set(np.unique(out)) == {0, 255} and out[2, 3] == 255
    assert decode_b64_mask(b64_png(mask), size=(16, 12)).shape == (12, 16)
    depth = (np.arange(48, dtype=np.uint16) * 1300).reshape(6, 8)
    assert np.array_equal(decode_b64_png16(base64.b64encode(encode_png(depth)).decode()), depth)
    eight = decode_b64_png16(b64_png(np.full((2, 2), 255, np.uint8)))
    assert eight.dtype == np.uint16 and (eight == 65535).all()


def test_base64_errors() -> None:
    for bad in ("", "!!!notbase64!!!", "abc", None):
        with pytest.raises(ValueError):
            decode_b64_bytes(bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        decode_b64_mask(base64.b64encode(b"not an image").decode())
    with pytest.raises(ValueError):
        decode_b64_png16(base64.b64encode(b"\x89PNG\r\n\x1a\nbroken").decode())
    assert decode_b64_bytes(base64.b64encode(b"hello").decode()) == b"hello"
    payload = json.dumps({"png_b64": b64_png(np.zeros((2, 2, 3), np.uint8))})
    assert decode_b64_image(json.loads(payload)["png_b64"]).shape == (2, 2, 3)
