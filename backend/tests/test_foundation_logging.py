from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from conftest import API
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.access_log import ACCESS_LOGGER, route_template
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.log_format import JsonFormatter, TextFormatter
from app.core.log_redact import EMAIL_MASK, PHONE_MASK, REDACTED, redact_text, redact_value
from app.core.logging import RequestContextMiddleware, setup_logging

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
SHARE_TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde"


@pytest.mark.parametrize(
    ("raw", "kept", "removed"),
    [
        (f"/api/v1/ws/scenes/s1?access_token={JWT}&share_token=abc&lang=id", "lang=id", JWT),
        ("/files/orgs/o/a.jpg?exp=1700000000&sig=AbC_-123&dl=a.jpg", "exp=1700000000", "AbC_-123"),
        (f"/api/v1/public/share/{SHARE_TOKEN}/me", "/api/v1/public/share/", SHARE_TOKEN),
        ("postgresql+psycopg://decor:hunter2@db:5432/decor", "@db:5432/decor", "hunter2"),
        ("S3_ENDPOINT_URL=https://key:secret@r2.example.com/b", "r2.example.com", "key:secret"),
        ("Authorization: Bearer abc.def.ghi", "Authorization", "abc.def.ghi"),
        ("{'password': 'hunter2', 'name': 'Rina'}", "'name': 'Rina'", "hunter2"),
        ('{"refresh_token": "r1-secret"}', "refresh_token", "r1-secret"),
        ("[SQL: SELECT 1]\n[parameters: ('rina@example.com', 3)]", "[SQL: SELECT 1]", "rina@example.com"),
    ],
)
def test_redaction_removes_credentials(raw: str, kept: str, removed: str) -> None:
    out = redact_text(raw)
    assert removed not in out and kept in out


def test_redaction_masks_personal_data_but_keeps_ordinary_numbers() -> None:
    out = redact_text("contact rina.k@example.co.id or +62 812-3456-7890 / 081234567890")
    assert out == f"contact {EMAIL_MASK} or {PHONE_MASK} / {PHONE_MASK}"
    ordinary = "took 12.3 ms, 52428800 bytes, v0.2.0, 2026-10-12 19:00:00,123, id 0123456789abcdef"
    assert redact_text(ordinary) == ordinary
    assert redact_text("GET /api/v1/public/share/{token}/me 200 3.1ms").endswith("/share/{token}/me 200 3.1ms")


def test_redaction_of_structured_values() -> None:
    value = {"Authorization": "Bearer x", "S3_SECRET_KEY": "s", "nested": {"share_token": "t", "n": 3},
             "items": ["a@b.example", 2, None]}
    assert redact_value(value) == {"Authorization": REDACTED, "S3_SECRET_KEY": REDACTED,
                                   "nested": {"share_token": REDACTED, "n": 3}, "items": [EMAIL_MASK, 2, None]}


def _record(msg: str, *args: Any, exc: BaseException | None = None, **extra: Any) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "app.test", "levelno": logging.WARNING, "levelname": "WARNING",
                                    "msg": msg, "args": args, "funcName": "probe", **extra})
    if exc is not None:
        record.exc_info = (type(exc), exc, exc.__traceback__)
    return record


def test_json_formatter_writes_one_structured_redacted_line() -> None:
    try:
        raise RuntimeError("connect to postgresql://u:hunter2@db/x failed")
    except RuntimeError as error:
        record = _record("login by %s", "rina@example.com", exc=error, request_id="req-1", event="auth.login",
                         token="t0k", status=401)
    line = JsonFormatter(service="decor-api", version="9.9.9", env="production").format(record)
    assert "\n" not in line
    payload = json.loads(line)
    assert {key: payload[key] for key in ("level", "logger", "event", "msg", "request_id", "service", "version",
                                          "env", "status", "token")} == {
        "level": "warning", "logger": "app.test", "event": "auth.login", "msg": f"login by {EMAIL_MASK}",
        "request_id": "req-1", "service": "decor-api", "version": "9.9.9", "env": "production", "status": 401,
        "token": REDACTED,
    }
    assert payload["ts"].endswith("Z") and "RuntimeError" in payload["exc"] and "hunter2" not in payload["exc"]


def test_json_formatter_defaults_event_and_hides_missing_request_id() -> None:
    payload = json.loads(JsonFormatter(service="s", version="v", env="e").format(_record("x", request_id="-")))
    assert payload["event"] == "app.test.probe" and payload["request_id"] is None


def test_text_formatter_is_readable_and_redacted() -> None:
    line = TextFormatter().format(_record("token=%s", "abc", request_id="req-2"))
    assert "WARNING" in line and "[req-2] app.test: token=[REDACTED]" in line


def _access_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/items/{item_id}")
    def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    @app.get("/api/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def test_one_access_line_per_request_with_route_template(caplog: pytest.LogCaptureFixture) -> None:
    client = TestClient(_access_app())
    with caplog.at_level(logging.DEBUG, logger=ACCESS_LOGGER):
        response = client.get("/items/abc?access_token=secret-value", headers={"X-Request-ID": "req-7"})
        client.get("/nowhere?sig=xyz")
        client.get("/api/healthz")
    lines = [r for r in caplog.records if r.name == ACCESS_LOGGER]
    assert response.status_code == 200 and len(lines) == 3
    first, missing, health = lines
    assert first.getMessage().startswith("GET /items/{item_id} 200 ") and first.levelno == logging.INFO
    assert (first.route, first.status, first.method, first.request_id) == ("/items/{item_id}", 200, "GET", "req-7")
    assert first.duration_ms >= 0 and first.event == "http.request"
    assert missing.route == "/nowhere" and missing.status == 404
    assert health.levelno == logging.DEBUG
    assert not any("secret-value" in r.getMessage() or "xyz" in r.getMessage() for r in caplog.records)


def test_real_share_routes_are_logged_as_templates(client: Any, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=ACCESS_LOGGER):
        response = client.get(f"{API}/public/share/{SHARE_TOKEN}")
    assert response.status_code == 404
    routes = [r.route for r in caplog.records if r.name == ACCESS_LOGGER]
    assert routes == [f"{API}/public/share/{{token}}"]
    assert SHARE_TOKEN not in caplog.text


def test_route_template_falls_back_to_a_redacted_path() -> None:
    assert route_template({"path": f"/api/v1/public/share/{SHARE_TOKEN}/x"}) == f"/api/v1/public/share/{REDACTED}/x"


def test_setup_logging_routes_uvicorn_through_the_app_handler() -> None:
    settings = get_settings()
    error_logger = logging.getLogger("uvicorn.error")
    error_logger.addHandler(logging.NullHandler())
    logging.getLogger("uvicorn.access").addHandler(logging.NullHandler())
    setup_logging(settings.LOG_LEVEL, settings.LOG_FORMAT, env=settings.ENV)
    access = logging.getLogger("uvicorn.access")
    assert not error_logger.handlers and error_logger.propagate is True
    assert not access.handlers and access.propagate is False and not access.hasHandlers()
