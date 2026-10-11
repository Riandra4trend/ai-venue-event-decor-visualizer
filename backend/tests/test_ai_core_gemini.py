"""app.ai.gemini.client — JSON mode, function calling, retries, privacy guard (ARCHITECTURE §2.11).

The google-genai SDK client is replaced by a scripted fake (``client_factory``); responses are real
``google.genai.types`` objects. No network access.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import httpx
import numpy as np
import pytest
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from app.ai.gemini import GeminiClient, LLMUnavailable, SafeImage, ToolSpec, get_gemini, reset_gemini
from app.ai.gemini.client import _inline_refs, _json_schema
from app.core.config import reset_settings
from app.services.privacy import make_safe_image, mask_people


# ---------------------------------------------------------------------------------------------
# fakes & helpers
# ---------------------------------------------------------------------------------------------
class FakeModels:
    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        if not self.script:
            raise AssertionError("unexpected extra call to generate_content")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeClient:
    def __init__(self, script: list[Any]) -> None:
        self.models = FakeModels(script)


def text_response(text: str, finish: str = "STOP", *, thought: str | None = None) -> types.GenerateContentResponse:
    parts = [types.Part(text=thought, thought=True)] if thought else []
    parts.append(types.Part.from_text(text=text))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)]
    )


def call_response(*calls: tuple[str, dict[str, Any], str]) -> types.GenerateContentResponse:
    parts = [types.Part(function_call=types.FunctionCall(name=n, args=a, id=i)) for n, a, i in calls]
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason="STOP")]
    )


def api_error(code: int, **extra: Any) -> genai_errors.APIError:
    body = {"error": {"code": code, "message": "boom", "status": "X", **extra}}
    cls = genai_errors.ServerError if code >= 500 else genai_errors.ClientError
    return cls(code, body)


class Color(BaseModel):
    hex: str
    role: str = "primary"


class Brief(BaseModel):
    title: str
    palette: list[Color]


VALID = '{"title": "Red Romance", "palette": [{"hex": "#B3001B", "role": "primary"}]}'


@pytest.fixture
def gemini_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_TIER", "free")
    reset_settings()
    yield
    reset_gemini()


def make(script: list[Any], **kw: Any) -> tuple[GeminiClient, FakeClient, list[float]]:
    fake = FakeClient(script)
    sleeps: list[float] = []
    client = GeminiClient(client_factory=lambda key: fake, sleep=sleeps.append, backoff_s=0.5, **kw)
    return client, fake, sleeps


def gen(client: GeminiClient, **kw: Any) -> Any:
    args = {"model": "flash", "system": "You are a decor planner.", "prompt": "tema merah", "schema": Brief}
    args.update(kw)
    return client.generate_json(**args)


@pytest.fixture(scope="module")
def safe_images() -> dict[str, SafeImage]:
    from skimage import data

    yy, xx = np.mgrid[0:240, 0:320]
    venue = np.dstack([xx % 256, yy % 256, (xx + yy) % 256]).astype(np.uint8)
    masked, report = mask_people(venue)
    face, face_report = mask_people(data.astronaut())
    return {"empty": make_safe_image(masked, report), "people": make_safe_image(face, face_report)}


ALLOW = {"settings": {"gemini_mode": "auto", "allow_free_tier_photo_use": True}}


# ---------------------------------------------------------------------------------------------
# availability
# ---------------------------------------------------------------------------------------------
def test_available_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    client = GeminiClient(client_factory=lambda key: FakeClient([]))
    reset_settings()
    assert client.available() is False and client.unavailable_reason() == "no_api_key"
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("GEMINI_TIER", "free")
    reset_settings()
    assert client.available() is True
    assert client.available({"settings": {"gemini_mode": "off"}}) is False
    assert client.unavailable_reason({"gemini_mode": "OFF"}) == "disabled"  # a bare settings dict works too
    assert client.available(with_images=True) is False
    assert client.unavailable_reason(None, with_images=True) == "free_tier_photos_not_allowed"
    assert client.available(ALLOW, with_images=True) is True

    class Org:
        settings = {"allow_free_tier_photo_use": True}

    assert client.available(Org(), with_images=True) is True
    monkeypatch.setenv("GEMINI_TIER", "paid")
    reset_settings()
    assert client.available(with_images=True) is True
    assert client.available({"settings": {"gemini_mode": "off"}}, with_images=True) is False


# ---------------------------------------------------------------------------------------------
# JSON mode
# ---------------------------------------------------------------------------------------------
def test_generate_json_uses_json_mode_and_validates(gemini_env: None) -> None:
    client, fake, _ = make([text_response(VALID)])
    out = gen(client, timeout=5)
    assert isinstance(out, Brief) and out.palette[0].hex == "#B3001B"
    call = fake.models.calls[0]
    assert call["model"] == "gemini-3.8-flash"
    cfg = call["config"]
    assert cfg.response_mime_type == "application/json"
    assert "$ref" not in str(cfg.response_json_schema) and "$defs" not in cfg.response_json_schema
    assert cfg.response_json_schema["properties"]["palette"]["items"]["properties"]["hex"]["type"] == "string"
    assert cfg.system_instruction == "You are a decor planner."
    assert cfg.automatic_function_calling.disable is True
    assert cfg.http_options.timeout == 5000
    assert cfg.tools is None
    user = call["contents"][0]
    assert user.role == "user" and user.parts[-1].text == "tema merah"


def test_generate_json_default_timeout_and_model_aliases(gemini_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_TIMEOUT_SEC", "12")
    monkeypatch.setenv("GEMINI_MODEL_LITE", "gemini-lite-test")
    reset_settings()
    client, fake, _ = make([text_response(VALID), text_response(VALID), text_response(VALID)])
    gen(client, model="lite")
    gen(client, model="gemini-custom-001")
    gen(client, model="")
    assert [c["model"] for c in fake.models.calls] == ["gemini-lite-test", "gemini-custom-001", "gemini-3.8-flash"]
    assert fake.models.calls[0]["config"].http_options.timeout == 12000


def test_generate_json_strips_code_fences_and_ignores_thoughts(gemini_env: None) -> None:
    client, fake, _ = make([text_response(f"```json\n{VALID}\n```", thought="let me think about red...")])
    assert gen(client).title == "Red Romance"
    assert len(fake.models.calls) == 1


def test_invalid_json_gets_one_repair_round(gemini_env: None) -> None:
    client, fake, _ = make([text_response("Sure! Here is your brief: red."), text_response(VALID)])
    assert gen(client).title == "Red Romance"
    assert len(fake.models.calls) == 2
    repair = fake.models.calls[1]["contents"][-1]
    assert repair.role == "user" and "not valid JSON" in repair.parts[0].text
    assert fake.models.calls[1]["contents"][-2].role == "model"  # the bad answer is kept in the history


def test_schema_violation_gets_repaired(gemini_env: None) -> None:
    client, fake, _ = make([text_response('{"title": 5}'), text_response(VALID)])
    assert gen(client).title == "Red Romance"
    assert "palette" in fake.models.calls[1]["contents"][-1].parts[0].text


def test_invalid_json_twice_is_unavailable(gemini_env: None) -> None:
    client, fake, _ = make([text_response("nope"), text_response('{"title": "x"}')])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == "invalid_json" and len(fake.models.calls) == 2


def test_empty_answer_is_repaired(gemini_env: None) -> None:
    empty = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[]), finish_reason="STOP")])
    client, fake, _ = make([empty, text_response(VALID)])
    assert gen(client).title == "Red Romance"


@pytest.mark.parametrize("finish", ["SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"])
def test_blocked_answers(gemini_env: None, finish: str) -> None:
    client, _, _ = make([text_response(VALID, finish=finish)])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == "blocked"


def test_blocked_prompt_and_no_candidates(gemini_env: None) -> None:
    blocked = types.GenerateContentResponse(
        prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="SAFETY"))
    client, _, _ = make([blocked])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == "blocked"
    client2, _, _ = make([types.GenerateContentResponse(candidates=[])])
    with pytest.raises(LLMUnavailable) as exc2:
        gen(client2)
    assert exc2.value.reason == "empty"


# ---------------------------------------------------------------------------------------------
# function calling
# ---------------------------------------------------------------------------------------------
def test_tool_loop_executes_toolspec_fn(gemini_env: None) -> None:
    seen: list[dict[str, Any]] = []

    def search(args: dict[str, Any]) -> list[dict[str, Any]]:
        seen.append(args)
        return [{"item_id": "rose-arch", "name": "Red Rose Arch", "price": 2_500_000}]

    tool = ToolSpec("search_catalog", "Search the vendor catalog.",
                    {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}, search)
    client, fake, _ = make([call_response(("search_catalog", {"q": "red rose arch"}, "call-1")), text_response(VALID)])
    out = gen(client, tools=[tool])
    assert out.title == "Red Romance"
    assert seen == [{"q": "red rose arch"}]
    first, second = fake.models.calls
    decl = first["config"].tools[0].function_declarations[0]
    assert decl.name == "search_catalog" and decl.parameters_json_schema["required"] == ["q"]
    assert first["config"].tool_config.function_calling_config.mode == types.FunctionCallingConfigMode.AUTO
    history = second["contents"]
    assert [c.role for c in history] == ["user", "model", "user"]
    fr = history[2].parts[0].function_response
    assert fr.name == "search_catalog" and fr.id == "call-1"
    assert fr.response == {"result": [{"item_id": "rose-arch", "name": "Red Rose Arch", "price": 2_500_000}]}


def test_tool_errors_and_unknown_tools_are_reported_to_the_model(gemini_env: None) -> None:
    def broken(args: dict[str, Any]) -> Any:
        raise RuntimeError("db offline")

    def huge(args: dict[str, Any]) -> Any:
        return "x" * 100_000

    tools = [ToolSpec("broken", "fails", {"type": "object"}, broken), ToolSpec("huge", "big", {"type": "object"}, huge)]
    client, fake, _ = make([
        call_response(("broken", {}, "a"), ("nope", {"x": 1}, "b"), ("huge", {}, "c")),
        text_response(VALID),
    ])
    assert gen(client, tools=tools).title == "Red Romance"
    parts = fake.models.calls[1]["contents"][2].parts
    assert parts[0].function_response.response == {"error": "RuntimeError: db offline"}
    assert parts[1].function_response.response == {"error": "unknown function 'nope'"}
    assert parts[2].function_response.response["result_truncated"] is True


def test_max_tool_rounds(gemini_env: None) -> None:
    calls: list[int] = []
    tool = ToolSpec("lookup", "lookup", {"type": "object"}, lambda args: calls.append(1) or {"ok": True})
    loop = call_response(("lookup", {}, "x"))
    client, fake, _ = make([loop, loop, text_response(VALID)])
    assert gen(client, tools=[tool], max_tool_rounds=2).title == "Red Romance"
    assert len(calls) == 2 and len(fake.models.calls) == 3
    modes = [c["config"].tool_config.function_calling_config.mode for c in fake.models.calls]
    assert modes == [types.FunctionCallingConfigMode.AUTO, types.FunctionCallingConfigMode.AUTO,
                     types.FunctionCallingConfigMode.NONE]
    # a model that keeps calling functions after they were switched off ends in LLMUnavailable
    client2, fake2, _ = make([loop, loop, loop])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client2, tools=[tool], max_tool_rounds=1)
    assert exc.value.reason == "invalid_json" and len(fake2.models.calls) == 3
    # max_tool_rounds=0: tools declared but calling disabled from the start
    client3, fake3, _ = make([text_response(VALID)])
    gen(client3, tools=[tool], max_tool_rounds=0)
    assert fake3.models.calls[0]["config"].tool_config.function_calling_config.mode == types.FunctionCallingConfigMode.NONE


def test_toolspec_and_argument_validation(gemini_env: None) -> None:
    with pytest.raises(ValueError):
        ToolSpec("bad name!", "", {"type": "object"}, lambda a: a)
    with pytest.raises(ValueError):
        ToolSpec("ok", "", ["not", "a", "dict"], lambda a: a)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ToolSpec("ok", "", {"type": "object"}, "not callable")  # type: ignore[arg-type]
    tool = ToolSpec("t", "", {"type": "object"}, lambda a: a)
    client, fake, _ = make([text_response(VALID)])
    with pytest.raises(ValueError):
        gen(client, tools=[tool, tool])
    with pytest.raises(TypeError):
        gen(client, tools=[{"name": "t"}])
    with pytest.raises(TypeError):
        gen(client, schema=dict)
    assert fake.models.calls == []


# ---------------------------------------------------------------------------------------------
# errors & retries
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("code", [429, 500, 503, 504, 408])
def test_retries_on_429_and_5xx(gemini_env: None, code: int) -> None:
    client, fake, sleeps = make([api_error(code), api_error(code), text_response(VALID)])
    assert gen(client).title == "Red Romance"
    assert len(fake.models.calls) == 3 and sleeps == [0.5, 1.0]


@pytest.mark.parametrize(("code", "reason"), [(429, "rate_limited"), (503, "server_error")])
def test_exhausted_retries(gemini_env: None, code: int, reason: str) -> None:
    client, fake, sleeps = make([api_error(code)] * 3)
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == reason and len(fake.models.calls) == 3 and len(sleeps) == 2


def test_retry_delay_hint_is_honoured(gemini_env: None) -> None:
    hinted = api_error(429, details=[{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "7s"}])
    capped = api_error(429, details=[{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "60s"}])
    client, _, sleeps = make([hinted, capped, text_response(VALID)])
    gen(client)
    assert sleeps == [7.0, 10.0]


@pytest.mark.parametrize(("code", "reason"), [(404, "model_not_found"), (400, "bad_request"), (401, "auth"),
                                              (403, "auth"), (409, "api_error")])
def test_non_retryable_api_errors(gemini_env: None, code: int, reason: str) -> None:
    client, fake, sleeps = make([api_error(code)])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == reason and len(fake.models.calls) == 1 and sleeps == []


def test_timeout_is_unavailable_without_retry(gemini_env: None) -> None:
    client, fake, sleeps = make([httpx.ReadTimeout("slow")])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == "timeout" and len(fake.models.calls) == 1 and sleeps == []


def test_connection_errors_are_retried(gemini_env: None) -> None:
    client, fake, sleeps = make([httpx.ConnectError("down"), text_response(VALID)])
    assert gen(client).title == "Red Romance" and sleeps == [0.5]
    client2, fake2, _ = make([httpx.ConnectError("down")] * 3)
    with pytest.raises(LLMUnavailable) as exc:
        gen(client2)
    assert exc.value.reason == "connection_error" and len(fake2.models.calls) == 3


def test_unexpected_errors_and_client_factory_failures(gemini_env: None) -> None:
    client, _, _ = make([ValueError("sdk bug")])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client)
    assert exc.value.reason == "error"

    def failing_factory(key: str) -> Any:
        raise RuntimeError("cannot build client")

    broken = GeminiClient(client_factory=failing_factory)
    with pytest.raises(LLMUnavailable) as exc2:
        gen(broken)
    assert exc2.value.reason == "error"


def test_no_key_and_disabled_org(gemini_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    client, fake, _ = make([text_response(VALID)])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client, org={"settings": {"gemini_mode": "off"}})
    assert exc.value.reason == "disabled"
    monkeypatch.setenv("GEMINI_API_KEY", "")
    reset_settings()
    with pytest.raises(LLMUnavailable) as exc2:
        gen(client)
    assert exc2.value.reason == "no_api_key"
    with pytest.raises(LLMUnavailable):
        client.generate_text(model="lite", system="s", prompt="p")
    assert fake.models.calls == []


def test_clients_are_cached_per_key(gemini_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []

    def factory(key: str) -> Any:
        built.append(key)
        return FakeClient([text_response(VALID)] * 5)

    client = GeminiClient(client_factory=factory)
    gen(client)
    gen(client)
    assert built == ["test-key"]
    monkeypatch.setenv("GEMINI_API_KEY", "rotated-key")
    reset_settings()
    gen(client)
    assert built == ["test-key", "rotated-key"]


# ---------------------------------------------------------------------------------------------
# privacy guard
# ---------------------------------------------------------------------------------------------
def test_images_must_be_safe_images(gemini_env: None) -> None:
    client, fake, _ = make([text_response(VALID)])
    for bad in ([b"\xff\xd8\xff raw jpeg bytes"], [np.zeros((4, 4, 3), np.uint8)], ["data:image/png;base64,AAA"]):
        with pytest.raises(TypeError):
            gen(client, images=bad, org=ALLOW)
    with pytest.raises(TypeError):
        client.generate_text(model="flash", system="", prompt="x", images=[b"raw"], org=ALLOW)
    assert fake.models.calls == []
    with pytest.raises(TypeError):
        SafeImage(data=b"x", mime="image/jpeg")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        SafeImage()


def test_safe_image_is_immutable_and_not_picklable(safe_images: dict[str, SafeImage]) -> None:
    import copy
    import pickle

    img = safe_images["empty"]
    assert img.mime == "image/jpeg" and img.data[:3] == b"\xff\xd8\xff" and img.people_detected is False
    with pytest.raises(AttributeError):
        img.data = b"other"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        del img.mime
    with pytest.raises(TypeError):
        pickle.dumps(img)
    assert copy.copy(img) is img and copy.deepcopy(img) is img
    assert "bytes=" in repr(img) and str(img.data[:20]) not in repr(img)
    assert safe_images["people"].people_detected is True


def test_free_tier_photos_need_org_consent(gemini_env: None, safe_images: dict[str, SafeImage]) -> None:
    client, fake, _ = make([text_response(VALID)])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client, images=[safe_images["empty"]])
    assert exc.value.reason == "free_tier_photos_not_allowed"
    with pytest.raises(LLMUnavailable):
        gen(client, images=[safe_images["empty"]], org={"settings": {"allow_free_tier_photo_use": False}})
    assert fake.models.calls == []
    assert gen(client, images=[safe_images["empty"]], org=ALLOW).title == "Red Romance"
    part = fake.models.calls[0]["contents"][0].parts[0]
    assert part.inline_data.mime_type == "image/jpeg" and part.inline_data.data == safe_images["empty"].data


def test_free_tier_never_sends_photos_with_people(gemini_env: None, safe_images: dict[str, SafeImage],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    client, fake, _ = make([text_response(VALID)])
    with pytest.raises(LLMUnavailable) as exc:
        gen(client, images=[safe_images["empty"], safe_images["people"]], org=ALLOW)
    assert exc.value.reason == "free_tier_people" and fake.models.calls == []
    monkeypatch.setenv("GEMINI_TIER", "paid")
    reset_settings()
    assert gen(client, images=[safe_images["people"]]).title == "Red Romance"  # paid tier: masked photo is fine


def test_gemini_mode_off_blocks_everything(gemini_env: None, safe_images: dict[str, SafeImage]) -> None:
    client, fake, _ = make([text_response(VALID)])
    off = {"settings": {"gemini_mode": "off", "allow_free_tier_photo_use": True}}
    with pytest.raises(LLMUnavailable) as exc:
        gen(client, org=off, images=[safe_images["empty"]])
    assert exc.value.reason == "disabled"
    with pytest.raises(LLMUnavailable):
        client.generate_text(model="flash", system="", prompt="hi", org=off)
    assert fake.models.calls == []


def test_logs_never_contain_prompts_or_image_bytes(gemini_env: None, safe_images: dict[str, SafeImage],
                                                   caplog: pytest.LogCaptureFixture) -> None:
    secret = "Ayu & Budi, +62 812-3456-7890, Jl. Melati 1"
    client, _, _ = make([api_error(503), text_response("not json"), text_response(VALID)])
    with caplog.at_level(logging.DEBUG):
        gen(client, prompt=secret, images=[safe_images["empty"]], org=ALLOW)
    blob = "\n".join(r.getMessage() for r in caplog.records)
    assert caplog.records  # retries/repairs are logged...
    assert "812-3456" not in blob and "Melati" not in blob  # ...without personal data
    assert repr(safe_images["empty"].data[:16]) not in blob


# ---------------------------------------------------------------------------------------------
# generate_text, schema helpers, singleton
# ---------------------------------------------------------------------------------------------
def test_generate_text(gemini_env: None) -> None:
    client, fake, _ = make([text_response("  Halo! Proposal siap.  ", thought="internal reasoning")])
    assert client.generate_text(model="lite", system="Write in Indonesian.", prompt="draft") == "Halo! Proposal siap."
    cfg = fake.models.calls[0]["config"]
    assert fake.models.calls[0]["model"] == "gemini-3.5-flash-lite"
    assert cfg.response_mime_type is None and cfg.system_instruction == "Write in Indonesian."
    client2, _, _ = make([text_response("   ")])
    with pytest.raises(LLMUnavailable) as exc:
        client2.generate_text(model="lite", system="", prompt="x")
    assert exc.value.reason == "empty"


def test_json_schema_inlining() -> None:
    schema = _json_schema(Brief)
    assert "$defs" not in schema and "$ref" not in str(schema)
    assert schema["properties"]["palette"]["items"]["required"] == ["hex"]

    class Node(BaseModel):
        name: str
        children: list["Node"] = []

    recursive = Node.model_json_schema()
    assert _inline_refs(recursive) == recursive  # recursion cannot be inlined: kept as-is


def test_get_gemini_singleton() -> None:
    reset_gemini()
    first = get_gemini()
    assert get_gemini() is first
    custom = GeminiClient(client_factory=lambda key: FakeClient([]))
    reset_gemini(custom)
    assert get_gemini() is custom
    reset_gemini()
    assert get_gemini() is not custom
    reset_gemini()
