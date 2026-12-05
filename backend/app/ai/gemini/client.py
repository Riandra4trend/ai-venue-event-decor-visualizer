"""Gemini client (ARCHITECTURE §2.11) on ``google-genai`` 2.x.

Gemini plans and writes; it never draws, never prices and never sees unmasked photos.

* **Availability**: :meth:`GeminiClient.available` is ``False`` when there is no ``GEMINI_API_KEY``, when
  the organization set ``settings.gemini_mode = "off"``, or for image requests on the **free tier**
  unless the organization allowed it (``settings.allow_free_tier_photo_use``). Every generate call
  enforces the same rules and raises :class:`LLMUnavailable`; callers catch it and use their
  deterministic rule-based fallback.
* **Privacy guard**: images must be :class:`SafeImage` objects, which only
  ``app.services.privacy.make_safe_image()`` creates (after people/face masking). On the free tier, images
  in which people were detected (even masked) are never sent (PRD: "photos with guests are never sent").
  Prompts, responses and image bytes are never logged.
* **JSON mode**: ``response_mime_type="application/json"`` with ``response_json_schema`` derived from the
  Pydantic model (``$ref`` s inlined); the answer is validated with the model; one repair round-trip on
  invalid JSON, then :class:`LLMUnavailable`.
* **Function calling**: automatic function calling is disabled; a manual loop executes
  :class:`ToolSpec` functions (``fn(args: dict) -> JSON-able``) for up to ``max_tool_rounds`` rounds, then
  asks for the final answer with function calling switched off.
* **Errors**: 429/5xx and connection errors are retried twice with exponential backoff; 400/404 (bad
  request / unknown model), 401/403, timeouts, safety blocks and exhausted retries → :class:`LLMUnavailable`.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import get_settings

log = logging.getLogger(__name__)

try:  # the SDK is a hard dependency, but keep the app importable without it
    from google.genai import errors as genai_errors
    from google.genai import types as genai_types
except Exception:  # noqa: BLE001  # pragma: no cover
    genai_errors = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]

try:  # newer SDK versions may use httpx2
    import httpx2  # type: ignore[import-not-found]

    _TIMEOUT_EXC: tuple[type[BaseException], ...] = (httpx.TimeoutException, httpx2.TimeoutException)
    _TRANSPORT_EXC: tuple[type[BaseException], ...] = (httpx.TransportError, httpx2.TransportError)
except Exception:  # noqa: BLE001
    _TIMEOUT_EXC = (httpx.TimeoutException,)
    _TRANSPORT_EXC = (httpx.TransportError,)

__all__ = [
    "GeminiClient",
    "LLMUnavailable",
    "SafeImage",
    "ToolSpec",
    "get_gemini",
    "reset_gemini",
]

M = TypeVar("M", bound=BaseModel)

_SAFE_IMAGE_MIMES = ("image/jpeg", "image/png", "image/webp")
_MAX_INLINE_BYTES = 18 * 1024 * 1024  # Gemini inline request limit is 20 MB in total
_MAX_TOOL_RESULT_CHARS = 60_000
_MAX_RETRY_DELAY_S = 10.0
_BLOCK_FINISH = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT"}
_FN_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:\-]{0,63}$")


class LLMUnavailable(Exception):
    """Gemini cannot be used for this request; ``reason`` is a short machine-readable code.

    Reasons: ``no_api_key``, ``disabled``, ``free_tier_photos_not_allowed``, ``free_tier_people``,
    ``sdk_missing``, ``timeout``, ``rate_limited``, ``server_error``, ``connection_error``,
    ``model_not_found``, ``bad_request``, ``auth``, ``api_error``, ``blocked``, ``empty``, ``invalid_json``,
    ``error``.
    """

    def __init__(self, reason: str, message: str | None = None) -> None:
        self.reason = reason
        super().__init__(message or reason)


@dataclass(frozen=True)
class ToolSpec:
    """A function Gemini may call. ``parameters`` is a JSON schema (``{"type": "object", ...}``)."""

    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[[dict[str, Any]], Any]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _FN_NAME_RE.match(self.name):
            raise ValueError(f"invalid tool name {self.name!r}")
        if not isinstance(self.parameters, dict):
            raise ValueError("tool parameters must be a JSON-schema dict")
        if not callable(self.fn):
            raise ValueError("tool fn must be callable")


class SafeImage:
    """An immutable image that passed people/face masking (``data: bytes``, ``mime: str``,
    ``people_detected: bool``).

    Create it **only** via ``app.services.privacy.make_safe_image()``: the constructor always raises
    ``TypeError`` and instances cannot be modified or re-built with other bytes.
    """

    __slots__ = ("data", "mime", "people_detected")

    data: bytes
    mime: str
    people_detected: bool

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("SafeImage can only be created by app.services.privacy.make_safe_image()")

    @classmethod
    def _issue(cls, data: bytes, mime: str, people_detected: bool) -> SafeImage:
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise ValueError("SafeImage data must be non-empty bytes")
        if len(data) > _MAX_INLINE_BYTES:
            raise ValueError("SafeImage is too large for an inline Gemini request")
        if mime not in _SAFE_IMAGE_MIMES:
            raise ValueError(f"unsupported SafeImage mime {mime!r}")
        obj = object.__new__(cls)
        object.__setattr__(obj, "data", bytes(data))
        object.__setattr__(obj, "mime", str(mime))
        object.__setattr__(obj, "people_detected", bool(people_detected))
        return obj

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("SafeImage is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("SafeImage is immutable")

    def __reduce__(self) -> Any:  # no pickling/copying into a forgeable form
        raise TypeError("SafeImage cannot be pickled")

    def __copy__(self) -> SafeImage:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> SafeImage:
        return self

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SafeImage) and (self.data, self.mime) == (other.data, other.mime)

    def __hash__(self) -> int:
        return hash((self.mime, len(self.data), self.data[:64]))

    def __repr__(self) -> str:  # never print image bytes
        return f"SafeImage(mime={self.mime!r}, bytes={len(self.data)}, people_detected={self.people_detected})"


def _issue_safe_image(data: bytes, mime: str, *, people_detected: bool = False) -> SafeImage:
    """Private factory used by ``app.services.privacy.make_safe_image`` only."""
    return SafeImage._issue(data, mime, people_detected)


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def _org_settings(org: Any) -> Mapping[str, Any]:
    """OrgSettings (§4.1) from an Organization ORM object, a dict with ``settings`` or the settings dict."""
    if org is None:
        return {}
    settings = org.get("settings", org) if isinstance(org, Mapping) else getattr(org, "settings", None)
    return settings if isinstance(settings, Mapping) else {}


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Inline ``$ref`` → ``$defs`` (Gemini handles flat schemas best). Recursive schemas are returned as-is."""
    defs = {**schema.get("definitions", {}), **schema.get("$defs", {})}

    def resolve(node: Any, depth: int, stack: tuple[str, ...]) -> Any:
        if depth > 40:
            raise RecursionError
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str):
                name = ref.rsplit("/", 1)[-1]
                if name in stack or name not in defs:
                    raise RecursionError
                base = resolve(defs[name], depth + 1, stack + (name,))
                extra = {k: resolve(v, depth + 1, stack) for k, v in node.items() if k != "$ref"}
                return {**base, **extra}
            return {k: resolve(v, depth + 1, stack) for k, v in node.items() if k not in ("$defs", "definitions")}
        if isinstance(node, list):
            return [resolve(x, depth + 1, stack) for x in node]
        return node

    try:
        return resolve(schema, 0, ())
    except RecursionError:
        return schema


def _json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    return _inline_refs(schema.model_json_schema())


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


_FENCE_RE = re.compile(r"^\s*```(?:json|JSON)?\s*(.*?)\s*```\s*$", re.DOTALL)


def _strip_fences(text: str) -> str:
    m = _FENCE_RE.match(text)
    return m.group(1) if m else text.strip()


def _validation_summary(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:8]:
        loc = ".".join(str(p) for p in err.get("loc", ())) or "(root)"
        parts.append(f"{loc}: {err.get('msg', '')}")
    return "; ".join(parts)


def _retry_hint_seconds(exc: Any) -> float | None:
    """Server-suggested delay (Retry-After header or RetryInfo.retryDelay '12s')."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if headers is not None:
        try:
            value = headers.get("Retry-After")
            if value:
                return float(value)
        except (TypeError, ValueError):
            pass
    details = getattr(exc, "details", None)
    try:
        text = json.dumps(details, default=str)
    except (TypeError, ValueError):
        return None
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', text)
    return float(m.group(1)) if m else None


def _default_factory(api_key: str) -> Any:
    from google import genai

    timeout_ms = int(float(get_settings().GEMINI_TIMEOUT_SEC) * 1000)
    return genai.Client(api_key=api_key, http_options=genai_types.HttpOptions(timeout=timeout_ms))


# ---------------------------------------------------------------------------------------------
# client
# ---------------------------------------------------------------------------------------------
class GeminiClient:
    """Thread-safe Gemini wrapper. ``client_factory(api_key)`` returns an object exposing
    ``.models.generate_content(model=..., contents=..., config=...)`` (dependency injection for tests)."""

    def __init__(
        self,
        *,
        client_factory: Callable[[str], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 2,
        backoff_s: float = 1.0,
    ) -> None:
        self._factory = client_factory or _default_factory
        self._sleep = sleep
        self.max_retries = max(0, int(max_retries))
        self.backoff_s = max(0.0, float(backoff_s))
        self._lock = threading.Lock()
        self._clients: dict[str, Any] = {}

    # --- availability --------------------------------------------------------------------------
    def unavailable_reason(self, org: Any = None, *, with_images: bool = False) -> str | None:
        """``None`` when usable, else the :class:`LLMUnavailable` reason code."""
        if genai_types is None:
            return "sdk_missing"
        settings = get_settings()
        if not settings.GEMINI_API_KEY:
            return "no_api_key"
        org_settings = _org_settings(org)
        if str(org_settings.get("gemini_mode", "auto") or "auto").strip().lower() == "off":
            return "disabled"
        if with_images and settings.GEMINI_TIER == "free" and not bool(org_settings.get("allow_free_tier_photo_use", False)):
            return "free_tier_photos_not_allowed"
        return None

    def available(self, org: Any = None, *, with_images: bool = False) -> bool:
        """Whether a request (optionally with images) may be sent for ``org`` (see module docstring)."""
        return self.unavailable_reason(org, with_images=with_images) is None

    # --- public API ----------------------------------------------------------------------------
    def generate_json(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        images: Sequence[SafeImage] = (),
        schema: type[M],
        tools: Sequence[ToolSpec] = (),
        max_tool_rounds: int = 3,
        timeout: float | None = None,
        org: Any = None,
        temperature: float | None = None,
    ) -> M:
        """Structured generation validated against ``schema`` (a Pydantic model class).

        :param model: model id, or ``"flash"`` / ``"lite"`` for ``GEMINI_MODEL_FLASH`` / ``GEMINI_MODEL_LITE``.
        :param images: :class:`SafeImage` objects only (``TypeError`` otherwise).
        :param tools: functions Gemini may call (executed locally, results fed back).
        :param org: Organization (or its settings dict) for ``gemini_mode`` / free-tier photo consent.
        :raises LLMUnavailable: whenever no valid answer can be produced.
        """
        if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
            raise TypeError("schema must be a pydantic BaseModel subclass")
        tool_list = list(tools or ())
        for tool in tool_list:
            if not isinstance(tool, ToolSpec):
                raise TypeError("tools must be ToolSpec instances")
        if len({t.name for t in tool_list}) != len(tool_list):
            raise ValueError("tool names must be unique")
        image_list = self._check_images(images, org)
        model_id = self._model(model)
        client = self._client()
        contents: list[Any] = [self._user_content(prompt, image_list)]
        json_schema = _json_schema(schema)
        declarations = [
            genai_types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)
            for t in tool_list
        ]
        tool_map = {t.name: t for t in tool_list}
        rounds = 0
        repaired = False
        max_rounds = max(0, int(max_tool_rounds))
        while True:
            allow_calls = bool(tool_list) and rounds < max_rounds
            config = self._config(
                system=system,
                timeout=timeout,
                temperature=temperature,
                json_schema=json_schema,
                declarations=declarations,
                allow_calls=allow_calls,
            )
            response = self._call(client, model_id, contents, config)
            content = self._candidate_content(response)
            calls = [p.function_call for p in (content.parts or []) if getattr(p, "function_call", None)]
            if calls and allow_calls:
                rounds += 1
                contents.append(content)
                contents.append(genai_types.Content(role="user", parts=[self._run_tool(c, tool_map) for c in calls]))
                continue
            text = self._text(content)
            try:
                if not text:
                    raise ValueError("empty answer")
                return schema.model_validate_json(_strip_fences(text))
            except (ValidationError, ValueError) as exc:
                if repaired:
                    log.warning("Gemini %s returned invalid JSON twice; giving up", model_id)
                    raise LLMUnavailable("invalid_json") from None
                repaired = True
                rounds = max_rounds  # no more tool calls during the repair
                problem = _validation_summary(exc) if isinstance(exc, ValidationError) else str(exc)
                log.info("Gemini %s returned invalid JSON; requesting one repair", model_id)
                if content.parts:
                    contents.append(content)
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[
                            genai_types.Part.from_text(
                                text=(
                                    "Your previous answer was not valid JSON for the required schema "
                                    f"({problem}). Reply again with only the corrected JSON object that "
                                    "matches the schema exactly, with no prose and no markdown."
                                )
                            )
                        ],
                    )
                )

    def generate_text(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        timeout: float | None = None,
        org: Any = None,
        images: Sequence[SafeImage] = (),
        temperature: float | None = None,
    ) -> str:
        """Free-text generation. :raises LLMUnavailable: on any failure or an empty answer."""
        image_list = self._check_images(images, org)
        model_id = self._model(model)
        client = self._client()
        config = self._config(system=system, timeout=timeout, temperature=temperature, json_schema=None,
                              declarations=[], allow_calls=False)
        response = self._call(client, model_id, [self._user_content(prompt, image_list)], config)
        text = self._text(self._candidate_content(response)).strip()
        if not text:
            raise LLMUnavailable("empty")
        return text

    # --- internals -----------------------------------------------------------------------------
    def _check_images(self, images: Iterable[Any], org: Any) -> list[SafeImage]:
        image_list = list(images or ())
        for img in image_list:
            if not isinstance(img, SafeImage):
                raise TypeError(
                    "Gemini images must be SafeImage objects from app.services.privacy.make_safe_image() "
                    "(people/face masking is mandatory)"
                )
        reason = self.unavailable_reason(org, with_images=bool(image_list))
        if reason:
            raise LLMUnavailable(reason)
        if image_list and get_settings().GEMINI_TIER == "free" and any(i.people_detected for i in image_list):
            raise LLMUnavailable("free_tier_people")
        if sum(len(i.data) for i in image_list) > _MAX_INLINE_BYTES:
            raise LLMUnavailable("bad_request", "images too large for one request")
        return image_list

    @staticmethod
    def _model(model: str) -> str:
        settings = get_settings()
        name = (model or "").strip()
        aliases = {"": settings.GEMINI_MODEL_FLASH, "flash": settings.GEMINI_MODEL_FLASH,
                   "lite": settings.GEMINI_MODEL_LITE, "flash-lite": settings.GEMINI_MODEL_LITE}
        return aliases.get(name.lower(), name)

    def _client(self) -> Any:
        key = get_settings().GEMINI_API_KEY
        if not key:
            raise LLMUnavailable("no_api_key")
        with self._lock:
            client = self._clients.get(key)
            if client is None:
                try:
                    client = self._factory(key)
                except Exception as exc:  # noqa: BLE001
                    log.warning("cannot create Gemini client: %s", type(exc).__name__)
                    raise LLMUnavailable("error") from None
                self._clients = {key: client}  # drop clients of rotated keys
            return client

    @staticmethod
    def _user_content(prompt: str, images: list[SafeImage]) -> Any:
        parts = [genai_types.Part.from_bytes(data=img.data, mime_type=img.mime) for img in images]
        parts.append(genai_types.Part.from_text(text=str(prompt or "")))
        return genai_types.Content(role="user", parts=parts)

    @staticmethod
    def _config(*, system: str, timeout: float | None, temperature: float | None,
                json_schema: dict[str, Any] | None, declarations: list[Any], allow_calls: bool) -> Any:
        seconds = float(timeout) if timeout is not None else float(get_settings().GEMINI_TIMEOUT_SEC)
        kwargs: dict[str, Any] = {
            "system_instruction": system or None,
            "automatic_function_calling": genai_types.AutomaticFunctionCallingConfig(disable=True),
            "http_options": genai_types.HttpOptions(timeout=max(1000, int(seconds * 1000))),
        }
        if temperature is not None:
            kwargs["temperature"] = float(temperature)
        if json_schema is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_json_schema"] = json_schema
        if declarations:
            kwargs["tools"] = [genai_types.Tool(function_declarations=declarations)]
            mode = genai_types.FunctionCallingConfigMode.AUTO if allow_calls else genai_types.FunctionCallingConfigMode.NONE
            kwargs["tool_config"] = genai_types.ToolConfig(
                function_calling_config=genai_types.FunctionCallingConfig(mode=mode)
            )
        return genai_types.GenerateContentConfig(**kwargs)

    def _backoff(self, attempt: int, exc: Any) -> float:
        delay = self.backoff_s * (2**attempt)
        hint = _retry_hint_seconds(exc) if exc is not None else None
        if hint is not None:
            delay = max(delay, hint)
        return min(delay, _MAX_RETRY_DELAY_S)

    def _call(self, client: Any, model: str, contents: list[Any], config: Any) -> Any:
        attempts = 1 + self.max_retries
        for attempt in range(attempts):
            last_attempt = attempt + 1 >= attempts
            try:
                return client.models.generate_content(model=model, contents=contents, config=config)
            except LLMUnavailable:
                raise
            except _TIMEOUT_EXC:
                log.warning("Gemini %s timed out", model)
                raise LLMUnavailable("timeout") from None
            except _TRANSPORT_EXC as exc:
                log.warning("Gemini %s connection error (%s), attempt %d/%d", model, type(exc).__name__,
                            attempt + 1, attempts)
                if last_attempt:
                    raise LLMUnavailable("connection_error") from None
                self._sleep(self._backoff(attempt, None))
            except Exception as exc:  # noqa: BLE001
                if genai_errors is not None and isinstance(exc, genai_errors.APIError):
                    code = int(getattr(exc, "code", 0) or 0)
                    status = getattr(exc, "status", None)
                    log.warning("Gemini %s API error %s %s, attempt %d/%d", model, code, status, attempt + 1, attempts)
                    if code == 429 or code == 408 or code >= 500:
                        if last_attempt:
                            raise LLMUnavailable("rate_limited" if code == 429 else "server_error") from None
                        self._sleep(self._backoff(attempt, exc))
                        continue
                    if code == 404:
                        raise LLMUnavailable("model_not_found") from None
                    if code == 400:
                        raise LLMUnavailable("bad_request") from None
                    if code in (401, 403):
                        raise LLMUnavailable("auth") from None
                    raise LLMUnavailable("api_error") from None
                log.warning("Gemini %s call failed: %s", model, type(exc).__name__)
                raise LLMUnavailable("error") from None
        raise LLMUnavailable("error")  # pragma: no cover - loop always returns or raises

    @staticmethod
    def _candidate_content(response: Any) -> Any:
        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            raise LLMUnavailable("blocked")
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise LLMUnavailable("empty")
        cand = candidates[0]
        finish = getattr(cand, "finish_reason", None)
        finish_name = getattr(finish, "value", finish)
        if finish_name and str(finish_name).upper() in _BLOCK_FINISH:
            raise LLMUnavailable("blocked")
        content = getattr(cand, "content", None)
        if content is None:
            content = genai_types.Content(role="model", parts=[])
        if content.parts is None:
            content.parts = []
        return content

    @staticmethod
    def _text(content: Any) -> str:
        texts = []
        for part in content.parts or []:
            text = getattr(part, "text", None)
            if isinstance(text, str) and not getattr(part, "thought", False):
                texts.append(text)
        return "".join(texts)

    @staticmethod
    def _run_tool(call: Any, tool_map: Mapping[str, ToolSpec]) -> Any:
        name = str(getattr(call, "name", "") or "")
        spec = tool_map.get(name)
        args = getattr(call, "args", None)
        args = dict(args) if isinstance(args, Mapping) else {}
        if spec is None:
            response: dict[str, Any] = {"error": f"unknown function '{name}'"}
        else:
            try:
                result = _jsonable(spec.fn(args))
                encoded = json.dumps(result, ensure_ascii=False)
                if len(encoded) > _MAX_TOOL_RESULT_CHARS:
                    response = {"result_truncated": True, "result_json": encoded[:_MAX_TOOL_RESULT_CHARS]}
                else:
                    response = {"result": result}
            except Exception as exc:  # noqa: BLE001 - report to the model, keep the loop alive
                log.warning("Gemini tool %s failed: %s", name, type(exc).__name__)
                response = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        return genai_types.Part(
            function_response=genai_types.FunctionResponse(id=getattr(call, "id", None), name=name, response=response)
        )


_singleton: GeminiClient | None = None
_singleton_lock = threading.Lock()


def get_gemini() -> GeminiClient:
    """Process-wide :class:`GeminiClient` (reads settings on every call, so key changes apply)."""
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = GeminiClient()
        return _singleton


def reset_gemini(client: GeminiClient | None = None) -> None:
    """Replace (tests: inject a client with a fake factory) or drop the singleton."""
    global _singleton
    with _singleton_lock:
        _singleton = client
