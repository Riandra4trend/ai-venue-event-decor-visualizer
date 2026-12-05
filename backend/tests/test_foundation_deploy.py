from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import API
from starlette.requests import Request

from app.core import version as version_module
from app.core.config import get_settings, reset_settings
from app.core.log_throttle import LogThrottle
from app.core.logging import setup_logging
from app.core.proxy import resolve_client_ip


def _request(peer: str, cf_ip: str | None) -> Request:
    headers = [(b"cf-connecting-ip", cf_ip.encode())] if cf_ip else []
    return Request({"type": "http", "client": (peer, 5000), "headers": headers})


def test_client_ip_comes_from_cloudflare_only_through_a_trusted_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve_client_ip(_request("172.18.0.5", "203.0.113.9")) == "172.18.0.5"
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,172.16.0.0/12")
    reset_settings()
    assert resolve_client_ip(_request("172.18.0.5", "203.0.113.9")) == "203.0.113.9"
    assert resolve_client_ip(_request("198.51.100.4", "203.0.113.9")) == "198.51.100.4"
    assert resolve_client_ip(_request("172.18.0.5", "not-an-ip")) == "172.18.0.5"
    assert resolve_client_ip(_request("::1", "2001:db8::1")) == "::1"


def test_login_rate_limit_is_per_cloudflare_client(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "*")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MIN", "2")
    reset_settings()
    body = {"email": "nobody@example.com", "password": "wrong-password"}
    first = {"CF-Connecting-IP": "203.0.113.1"}
    assert [client.post(f"{API}/auth/login", json=body, headers=first).status_code for _ in range(3)] == [401, 401, 429]
    assert client.post(f"{API}/auth/login", json=body, headers={"CF-Connecting-IP": "203.0.113.2"}).status_code == 401


def test_version_prefers_package_json_then_env_then_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package_json = tmp_path / "package.json"
    monkeypatch.setattr(version_module, "ROOT_PACKAGE_JSON", package_json)
    monkeypatch.setenv(version_module.VERSION_ENV, "7.7.7")
    try:
        package_json.write_text(json.dumps({"version": "1.2.3"}), encoding="utf-8")
        version_module.reset_app_version()
        assert version_module.app_version() == "1.2.3"
        package_json.write_text("{broken", encoding="utf-8")
        version_module.reset_app_version()
        assert version_module.app_version() == "7.7.7"
        monkeypatch.delenv(version_module.VERSION_ENV)
        version_module.reset_app_version()
        assert version_module.app_version() == version_module.__version__
    finally:
        version_module.reset_app_version()


def test_throttle_allows_one_message_per_interval() -> None:
    now = [0.0]
    throttle = LogThrottle(60.0, clock=lambda: now[0])
    assert [throttle.allow("k") for _ in range(3)] == [(True, 0), (False, 1), (False, 2)]
    now[0] = 61.0
    assert throttle.allow("k") == (True, 2) and throttle.allow("other") == (True, 0)


def test_docs_are_disabled_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings
    from app.main import create_app

    settings = Settings(_env_file=None, ENV="production", SECRET_KEY="x" * 40,  # type: ignore[call-arg]
                        DATA_DIR=get_settings().DATA_DIR)
    try:
        production_app = create_app(settings)
        assert production_app.docs_url is None and production_app.openapi_url is None
        assert "/api/v1/auth/login" in production_app.openapi()["paths"]
    finally:
        current = get_settings()
        setup_logging(current.LOG_LEVEL, current.LOG_FORMAT, env=current.ENV)


def test_the_api_is_never_indexed(client: Any) -> None:
    robots = client.get("/robots.txt")
    assert robots.status_code == 200 and robots.text == "User-agent: *\nDisallow: /\n"
    assert client.get("/api/healthz").headers["x-robots-tag"] == "noindex, nofollow"
    assert client.get(f"{API}/definitely-not-here").headers["x-robots-tag"] == "noindex, nofollow"
    assert "/robots.txt" not in client.app.openapi()["paths"]
