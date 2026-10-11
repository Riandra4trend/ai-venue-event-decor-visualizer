"""HTTP client for the optional GPU inference server (ARCHITECTURE §2.10).

The server (``gpu_server/``) is optional: when ``GPU_SERVER_URL`` is empty every ``gpu_http`` provider
reports itself unavailable and the registry falls back to CPU providers.

* Bearer auth with ``GPU_SERVER_TOKEN`` (never logged).
* ``post()`` retries connection errors, 429 and 5xx responses (``max_retries`` times, exponential backoff,
  honouring ``Retry-After`` up to 10 s). Read timeouts are **not** retried (inference is slow; retrying
  would multiply the latency) and 4xx responses are not retried either.
* Every failure is raised as ``ProviderUnavailable`` (503) with a specific code
  (``ai.gpu_unavailable``, ``ai.gpu_timeout``, ``ai.gpu_error``, ``ai.gpu_bad_response``) so providers can
  catch it and fall back.
* ``available()`` is cheap: it checks the configuration and a cached ``GET /v1/health`` result (30 s TTL
  when healthy, 10 s when not).
* Images travel as PNG (multipart) and come back as base64 PNG; see the ``b64_*``/``decode_b64_*`` helpers.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx
import numpy as np
from PIL import Image

from app.core.config import get_settings
from app.core.errors import ProviderUnavailable
from app.core.i18n import register_messages
from app.imaging.io import decode_image, decode_rgba, encode_png, sniff_format
from app.imaging.masks import to_binary

log = logging.getLogger(__name__)

__all__ = [
    "GpuClient",
    "b64_png",
    "decode_b64_bytes",
    "decode_b64_image",
    "decode_b64_mask",
    "decode_b64_png16",
    "decode_b64_rgba",
    "get_gpu_client",
    "reset_gpu_client",
]

register_messages(
    {
        "ai.gpu_unavailable": {
            "en": "The GPU server is not available right now.",
            "id": "Server GPU sedang tidak tersedia.",
        },
        "ai.gpu_timeout": {
            "en": "The GPU server took too long to respond.",
            "id": "Server GPU terlalu lama merespons.",
        },
        "ai.gpu_error": {
            "en": "The GPU server rejected the request ({status}).",
            "id": "Server GPU menolak permintaan ({status}).",
        },
        "ai.gpu_bad_response": {
            "en": "The GPU server returned an invalid response.",
            "id": "Server GPU mengirim respons yang tidak valid.",
        },
    }
)

_MAX_RETRY_AFTER_S = 10.0
_HEALTH_TIMEOUT_S = 5.0
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def _sniff_mime(data: bytes) -> tuple[str, str]:
    fmt = sniff_format(data)
    return {
        "png": ("image/png", ".png"),
        "jpeg": ("image/jpeg", ".jpg"),
        "webp": ("image/webp", ".webp"),
    }.get(fmt or "", ("application/octet-stream", ".bin"))


class GpuClient:
    """Synchronous, thread-safe client for the GPU server contract (§2.10)."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 2,
        backoff_s: float = 0.5,
        health_ttl_s: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        settings = get_settings() if (base_url is None or token is None or timeout is None) else None
        self.base_url = str(base_url if base_url is not None else settings.GPU_SERVER_URL).strip().rstrip("/")  # type: ignore[union-attr]
        self._token = str(token if token is not None else settings.GPU_SERVER_TOKEN)  # type: ignore[union-attr]
        self.timeout = float(timeout if timeout is not None else settings.GPU_TIMEOUT_SEC)  # type: ignore[union-attr]
        if self.timeout <= 0:
            raise ValueError("timeout must be positive")
        self.max_retries = max(0, int(max_retries))
        self.backoff_s = max(0.0, float(backoff_s))
        self.health_ttl_s = max(0.0, float(health_ttl_s))
        self._transport = transport
        self._sleep = sleep
        self._client: httpx.Client | None = None
        self._lock = threading.Lock()
        self._health: tuple[float, bool, str, dict[str, Any] | None] | None = None

    def __repr__(self) -> str:  # never show the token
        return f"GpuClient(base_url={self.base_url!r})"

    # --- connection --------------------------------------------------------------------------
    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _http(self) -> httpx.Client:
        if not self.configured:
            raise ProviderUnavailable("ai.gpu_unavailable", details={"reason": "GPU_SERVER_URL is not set"})
        with self._lock:
            if self._client is None:
                headers = {"Accept": "application/json", "User-Agent": "decor-visualizer-backend"}
                if self._token:
                    headers["Authorization"] = f"Bearer {self._token}"
                self._client = httpx.Client(
                    base_url=self.base_url,
                    headers=headers,
                    timeout=httpx.Timeout(self.timeout, connect=min(10.0, self.timeout)),
                    transport=self._transport,
                    follow_redirects=False,
                )
            return self._client

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    # --- health ----------------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        """``GET /v1/health`` → ``{ok, models: {kind: [ids]}, gpu: {...}}`` (refreshes the cache).

        :raises ProviderUnavailable: not configured, unreachable or invalid response.
        """
        try:
            body = self._request("GET", "/v1/health", timeout=min(_HEALTH_TIMEOUT_S, self.timeout), retries=0)
        except ProviderUnavailable as exc:
            self._remember_health(False, str((exc.details or {}).get("reason") or exc.code), None)
            raise
        ok = bool(body.get("ok", False))
        self._remember_health(ok, "ok" if ok else "server reports not ok", body)
        return body

    def _remember_health(self, ok: bool, reason: str, body: dict[str, Any] | None) -> None:
        with self._lock:
            self._health = (time.monotonic(), ok, reason, body)

    def status(self) -> tuple[bool, str]:
        """``(ok, reason)`` from a cached health check (cheap; never raises)."""
        if not self.configured:
            return False, "GPU_SERVER_URL is not set"
        with self._lock:
            cached = self._health
        if cached is not None:
            age = time.monotonic() - cached[0]
            ttl = self.health_ttl_s if cached[1] else min(10.0, self.health_ttl_s)
            if age < ttl:
                return cached[1], cached[2]
        try:
            self.health()
        except ProviderUnavailable:
            pass
        with self._lock:
            cached = self._health
        return (cached[1], cached[2]) if cached else (False, "health check failed")

    def available(self, *, check_health: bool = True) -> bool:
        """Configured (and, by default, healthy according to the cached health check)."""
        if not self.configured:
            return False
        return self.status()[0] if check_health else True

    def server_models(self, kind: str) -> list[str]:
        """Model ids the server reports for ``kind`` in its (cached) health response."""
        self.status()
        with self._lock:
            body = self._health[3] if self._health else None
        models = (body or {}).get("models") or {}
        value = models.get(kind) if isinstance(models, Mapping) else None
        return [str(m) for m in value] if isinstance(value, list) else []

    # --- requests --------------------------------------------------------------------------
    @staticmethod
    def _check_path(path: str) -> str:
        if not isinstance(path, str) or not path.startswith("/") or "://" in path or ".." in path:
            raise ValueError(f"invalid GPU server path {path!r}")
        return path

    @staticmethod
    def _files(files: Mapping[str, Any] | None) -> list[tuple[str, tuple[str, bytes, str]]]:
        out: list[tuple[str, tuple[str, bytes, str]]] = []
        for key, value in (files or {}).items():
            values = value if isinstance(value, list) else [value]
            for i, item in enumerate(values):
                if item is None:
                    continue
                base = key.replace("[]", "") or "file"
                if isinstance(item, np.ndarray):
                    out.append((key, (f"{base}{i}.png", encode_png(item), "image/png")))
                elif isinstance(item, (bytes, bytearray, memoryview)):
                    data = bytes(item)
                    mime, ext = _sniff_mime(data)
                    out.append((key, (f"{base}{i}{ext}", data, mime)))
                elif isinstance(item, tuple) and len(item) in (2, 3):
                    fname, data = str(item[0]), bytes(item[1])
                    mime = str(item[2]) if len(item) == 3 else _sniff_mime(data)[0]
                    out.append((key, (fname, data, mime)))
                else:
                    raise TypeError(f"unsupported file value for {key!r}: {type(item).__name__}")
        return out

    @staticmethod
    def _data(data: Mapping[str, Any] | None) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, value in (data or {}).items():
            if value is None:
                continue
            out[key] = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
        return out

    def _retry_delay(self, attempt: int, response: httpx.Response | None) -> float:
        delay = self.backoff_s * (2**attempt)
        if response is not None:
            header = response.headers.get("Retry-After")
            if header:
                try:
                    delay = max(delay, min(_MAX_RETRY_AFTER_S, float(header)))
                except ValueError:
                    pass
        return delay

    def _request(self, method: str, path: str, *, files: Any = None, data: Any = None,
                 timeout: float | None = None, retries: int | None = None) -> dict[str, Any]:
        path = self._check_path(path)
        client = self._http()
        attempts = 1 + (self.max_retries if retries is None else max(0, retries))
        req_timeout = httpx.Timeout(timeout or self.timeout, connect=min(10.0, timeout or self.timeout))
        last_reason = "unknown error"
        for attempt in range(attempts):
            response: httpx.Response | None = None
            try:
                response = client.request(method, path, files=files or None, data=data or None, timeout=req_timeout)
            except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as exc:
                log.warning("GPU server %s %s timed out after %.0fs", method, path, timeout or self.timeout)
                raise ProviderUnavailable("ai.gpu_timeout", details={"path": path, "reason": type(exc).__name__}) from None
            except httpx.TransportError as exc:  # connect errors, resets, protocol errors
                last_reason = f"{type(exc).__name__}"
                log.warning("GPU server %s %s connection error (%s), attempt %d/%d", method, path, last_reason,
                            attempt + 1, attempts)
            else:
                code = response.status_code
                if code < 400:
                    try:
                        body = response.json()
                    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                        raise ProviderUnavailable("ai.gpu_bad_response", details={"path": path, "reason": "invalid JSON"}) from None
                    if not isinstance(body, dict):
                        raise ProviderUnavailable("ai.gpu_bad_response", details={"path": path, "reason": "JSON is not an object"})
                    return body
                if code in _RETRYABLE_STATUS:
                    last_reason = f"HTTP {code}"
                    log.warning("GPU server %s %s returned %d, attempt %d/%d", method, path, code, attempt + 1, attempts)
                else:
                    detail: Any
                    try:
                        detail = response.json()
                    except Exception:  # noqa: BLE001
                        detail = response.text[:500]
                    raise ProviderUnavailable(
                        "ai.gpu_error", params={"status": code},
                        details={"path": path, "status": code, "reason": f"HTTP {code}", "error": detail},
                    )
            if attempt + 1 < attempts:
                self._sleep(self._retry_delay(attempt, response))
        raise ProviderUnavailable("ai.gpu_unavailable", details={"path": path, "reason": last_reason})

    def post(self, path: str, files: Mapping[str, Any] | None = None, data: Mapping[str, Any] | None = None,
             *, timeout: float | None = None) -> dict[str, Any]:
        """POST multipart ``files`` + form ``data`` and return the JSON object.

        ``files`` values: ``np.ndarray`` (sent as PNG), ``bytes`` (type sniffed), ``(filename, bytes[, mime])``
        or a list of those (repeated field, e.g. ``"refs[]"``). ``data`` values that are not strings are
        JSON-encoded (``classes``, ``params``). :raises ProviderUnavailable: see the module docstring.
        """
        return self._request("POST", path, files=self._files(files), data=self._data(data), timeout=timeout)

    def get(self, path: str, *, timeout: float | None = None) -> dict[str, Any]:
        """GET a JSON object (same error handling as :meth:`post`)."""
        return self._request("GET", path, timeout=timeout)


# ---------------------------------------------------------------------------------------------
# singleton
# ---------------------------------------------------------------------------------------------
_singleton_lock = threading.Lock()
_singleton: tuple[tuple[str, str, float], GpuClient] | None = None


def get_gpu_client() -> GpuClient:
    """Process-wide client for the configured server (re-created when the settings change)."""
    global _singleton
    s = get_settings()
    key = (s.GPU_SERVER_URL, s.GPU_SERVER_TOKEN, float(s.GPU_TIMEOUT_SEC))
    with _singleton_lock:
        if _singleton is not None and _singleton[0] == key:
            return _singleton[1]
        if _singleton is not None:
            _singleton[1].close()
        client = GpuClient(*key)
        _singleton = (key, client)
        return client


def reset_gpu_client() -> None:
    """Close and forget the singleton (tests)."""
    global _singleton
    with _singleton_lock:
        if _singleton is not None:
            _singleton[1].close()
        _singleton = None


# ---------------------------------------------------------------------------------------------
# base64 helpers
# ---------------------------------------------------------------------------------------------
_MAX_B64_BYTES = 200 * 1024 * 1024


def decode_b64_bytes(value: str) -> bytes:
    """Strict base64 → bytes (accepts a ``data:...;base64,`` prefix). :raises ValueError: invalid data."""
    if not isinstance(value, str) or not value:
        raise ValueError("expected a non-empty base64 string")
    text = value.split(",", 1)[1] if value.startswith("data:") and "," in value else value
    text = "".join(text.split())
    if len(text) > _MAX_B64_BYTES * 4 // 3 + 4:
        raise ValueError("base64 payload too large")
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"invalid base64: {exc}") from None


def b64_png(arr: Any) -> str:
    """Encode an image/mask array as base64 PNG text."""
    return base64.b64encode(encode_png(arr)).decode("ascii")


def decode_b64_image(value: str) -> np.ndarray:
    """base64 image → ``HxWx3`` uint8 RGB."""
    return decode_image(decode_b64_bytes(value))


def decode_b64_rgba(value: str) -> np.ndarray:
    """base64 image → ``HxWx4`` uint8 RGBA."""
    return decode_rgba(decode_b64_bytes(value))


def decode_b64_mask(value: str, size: tuple[int, int] | None = None) -> np.ndarray:
    """base64 mask PNG → uint8 0/255 (resized nearest to ``size=(w, h)`` when given)."""
    from app.imaging.masks import load_mask

    data = decode_b64_bytes(value)
    if size is not None:
        return load_mask(data, size)
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "WEBP", "JPEG"]) as im:
            w, h = im.size
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid mask image: {exc}") from None
    return load_mask(data, (w, h))


def decode_b64_png16(value: str) -> np.ndarray:
    """base64 16-bit grayscale PNG (depth) → ``HxW`` uint16."""
    data = decode_b64_bytes(value)
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
            im.load()
            arr = np.asarray(im)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid 16-bit PNG: {exc}") from None
    if arr.ndim == 3:
        arr = arr[..., 0]
    if arr.dtype == np.uint8:
        return arr.astype(np.uint16) * 257
    return np.clip(arr, 0, 65535).astype(np.uint16)


def mask_bool(mask: Any) -> np.ndarray:
    """Convenience: any mask → bool array."""
    return to_binary(mask) > 0
