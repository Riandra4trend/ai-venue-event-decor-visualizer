"""Error envelope, localization (id/en), 422 shape, hidden 500s, request ids."""

from __future__ import annotations

import pytest
from conftest import API
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.deps import get_locale
from app.core.errors import (
    AppError,
    Conflict,
    Forbidden,
    NotFound,
    ProviderUnavailable,
    RateLimited,
    Unauthorized,
    ValidationFailed,
    install_error_handlers,
)
from app.core.i18n import register_messages
from app.core.logging import RequestContextMiddleware

register_messages({"test.widget_missing": {"en": "Widget {name} not found", "id": "Widget {name} tidak ditemukan"}})


class Body(BaseModel):
    count: int


def _mini_app(*, reraise: bool = False) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware, reraise=reraise)

    @app.get("/missing")
    def missing() -> None:
        raise NotFound("test.widget_missing", params={"name": "A"}, details={"id": 7})

    @app.get("/conflict")
    def conflict() -> None:
        raise Conflict("scene.revision_conflict", details={"revision": 3})

    @app.get("/limited")
    def limited() -> None:
        raise RateLimited(retry_after=17)

    @app.get("/unknown-code")
    def unknown_code() -> None:
        raise AppError("some.unregistered_code", status=418)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("database password is hunter2")

    @app.get("/http-exc")
    def http_exc() -> None:
        raise HTTPException(status_code=403, detail="auth.forbidden")

    @app.post("/validate")
    def validate(body: Body) -> dict:
        return {"count": body.count}

    @app.get("/locale")
    def locale(loc: str = Depends(get_locale)) -> dict:
        return {"locale": loc}

    return app


@pytest.fixture
def mini() -> TestClient:
    return TestClient(_mini_app())


def test_app_error_envelope_and_localization(mini):
    default = mini.get("/missing")
    assert default.status_code == 404
    assert default.json() == {
        "error": {"code": "test.widget_missing", "message": "Widget A tidak ditemukan", "details": {"id": 7}}
    }
    english = mini.get("/missing", headers={"Accept-Language": "en-GB,en;q=0.9"})
    assert english.json()["error"]["message"] == "Widget A not found"
    query_wins = mini.get("/missing?lang=id", headers={"Accept-Language": "en"})
    assert query_wins.json()["error"]["message"] == "Widget A tidak ditemukan"
    q_values = mini.get("/missing", headers={"Accept-Language": "fr;q=1, en;q=0.4, id;q=0.8"})
    assert q_values.json()["error"]["message"] == "Widget A tidak ditemukan"


def test_status_specific_errors(mini):
    conflict = mini.get("/conflict")
    assert conflict.status_code == 409 and conflict.json()["error"]["details"] == {"revision": 3}
    limited = mini.get("/limited", headers={"Accept-Language": "en"})
    assert limited.status_code == 429 and limited.headers["retry-after"] == "17"
    assert limited.json()["error"]["message"] == "Too many requests. Please wait 17 seconds and try again."
    unknown = mini.get("/unknown-code")
    assert unknown.status_code == 418
    assert unknown.json()["error"] == {"code": "some.unregistered_code", "message": "some.unregistered_code",
                                       "details": None}
    http = mini.get("/http-exc")
    assert http.status_code == 403 and http.json()["error"]["code"] == "auth.forbidden"


def test_validation_error_shape(mini):
    response = mini.post("/validate", json={"count": "many"}, headers={"Accept-Language": "en"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["message"] == "Some fields are invalid. Please check your input."
    assert error["details"][0]["loc"] == ["body", "count"]
    assert set(error["details"][0]) == {"loc", "msg", "type"}
    malformed = mini.post("/validate", content=b"{not json", headers={"Content-Type": "application/json"})
    assert malformed.status_code == 422 and malformed.json()["error"]["code"] == "validation_error"


def test_unhandled_errors_are_hidden(caplog):
    client = TestClient(_mini_app(), raise_server_exceptions=False)
    response = client.get("/boom", headers={"Accept-Language": "en", "X-Request-ID": "req-123"})
    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "Something went wrong on our side. Please try again.",
            "details": None,
        }
    }
    assert "hunter2" not in response.text
    assert response.headers["x-request-id"] == "req-123"
    assert any("Unhandled error" in r.getMessage() and r.exc_info for r in caplog.records)
    indonesian = client.get("/boom")
    assert indonesian.json()["error"]["message"] == "Terjadi kesalahan di sistem kami. Silakan coba lagi."


def test_unhandled_errors_reraise_in_test_mode():
    client = TestClient(_mini_app(reraise=True))
    with pytest.raises(RuntimeError):
        client.get("/boom")


def test_oversized_bodies_are_rejected_with_413():
    app = _mini_app()
    app.user_middleware.clear()
    app.add_middleware(RequestContextMiddleware, max_body_bytes=1024)
    client = TestClient(app)
    declared = client.post("/validate", content=b"x" * 2048, headers={"Content-Type": "application/json",
                                                                      "Accept-Language": "en"})
    assert declared.status_code == 413
    assert declared.json()["error"]["code"] == "payload_too_large"
    assert "x-request-id" in declared.headers

    def chunks():
        for _ in range(4):
            yield b"[" + b"1," * 300 + b"1]"

    streamed = client.post("/validate", content=chunks(), headers={"Content-Type": "application/json"})
    assert streamed.status_code == 413
    assert streamed.json()["error"]["code"] == "payload_too_large"
    small = client.post("/validate", json={"count": 1})
    assert small.status_code == 200


def test_request_id_generated_or_propagated(mini):
    generated = mini.get("/locale")
    assert len(generated.headers["x-request-id"]) == 32
    propagated = mini.get("/locale", headers={"X-Request-ID": "abc-123_x.y"})
    assert propagated.headers["x-request-id"] == "abc-123_x.y"
    rejected = mini.get("/locale", headers={"X-Request-ID": "bad id with spaces"})
    assert rejected.headers["x-request-id"] != "bad id with spaces"


def test_locale_dependency(mini):
    assert mini.get("/locale").json() == {"locale": "id"}
    assert mini.get("/locale", headers={"Accept-Language": "en-US"}).json() == {"locale": "en"}
    assert mini.get("/locale?lang=xx", headers={"Accept-Language": "en"}).json() == {"locale": "en"}


def test_error_classes_defaults():
    assert Unauthorized().code == "auth.unauthorized" and Unauthorized().status == 401
    assert Unauthorized().headers["WWW-Authenticate"] == "Bearer"
    assert Forbidden("x").status == 403 and ValidationFailed("x").status == 422
    assert ProviderUnavailable("x").status == 503
    assert NotFound("x", status=410).status == 410
    err = AppError("x.y", "validation_error", 400, {"a": 1}, [1])
    assert err.to_dict("en")["message"] == "Some fields are invalid. Please check your input."


def test_real_app_unknown_route_and_method(client):
    missing = client.get(f"{API}/definitely-not-here", headers={"Accept-Language": "en"})
    assert missing.status_code == 404
    assert missing.json() == {"error": {"code": "not_found", "message": "Not found.", "details": None}}
    wrong_method = client.delete(f"{API}/auth/login")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"


def test_real_app_cors_preflight(client):
    response = client.options(
        f"{API}/auth/login",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    evil = client.options(
        f"{API}/auth/login", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in evil.headers


def test_real_app_gzip_for_api_not_files(client):
    response = client.get(f"{API}/meta/enums", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers.get("content-encoding") == "gzip"
