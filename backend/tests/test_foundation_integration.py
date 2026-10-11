"""Regression tests for the foundation integration-gate fixes.

* JSON columns mutated in place are reported (``app.db.json_guard``),
* job handlers raising ``AppError`` fail with the error's own code (4xx permanent, 429/5xx retried) and
  messages with parameters are localized by the jobs API,
* job-handler and AI-provider discovery never expose a half-populated registry to concurrent callers,
* ``/files`` responses are sandboxed (CSP) and active content is always downloaded,
* wildcard CORS origins never allow credentials,
* ``t()`` accepts placeholders named ``key`` / ``locale``.
"""

from __future__ import annotations

import logging
import threading
import time
import types
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from conftest import API, orm_event, orm_scene
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import reset_settings
from app.db.json_guard import JsonMutationError
from app.db.models import Job, Organization, Scene
from app.db.session import SessionLocal

# ---------------------------------------------------------------------------------------------
# JSON in-place mutation guard
# ---------------------------------------------------------------------------------------------


@pytest.fixture
def org_id(db: Any) -> str:
    org = Organization(name="Guard Org", slug="guard-org")
    db.add(org)
    db.commit()
    return org.id


def test_in_place_mutation_is_reported_at_commit(org_id: str) -> None:
    with SessionLocal() as db:
        org = db.get(Organization, org_id)
        org.settings["quote_valid_days"] = 99  # lost without the guard
        with pytest.raises(JsonMutationError, match=r"Organization\.settings"):
            db.commit()
        db.rollback()
    with SessionLocal() as db:
        assert db.get(Organization, org_id).settings["quote_valid_days"] == 14


def test_self_assignment_after_in_place_mutation_is_still_reported(org_id: str) -> None:
    with SessionLocal() as db:
        org = db.get(Organization, org_id)
        org.brand_colors.append("#FFFFFF")
        org.brand_colors = org.brand_colors  # same object: SQLAlchemy sees no change
        with pytest.raises(JsonMutationError, match="brand_colors"):
            db.commit()


def test_mutation_with_other_dirty_changes_is_reported_at_flush(org_id: str) -> None:
    with SessionLocal() as db:
        org = db.get(Organization, org_id)
        org.name = "Renamed"
        org.settings["gemini_mode"] = "off"
        with pytest.raises(JsonMutationError):
            db.flush()


def test_correct_patterns_pass_and_persist(org_id: str) -> None:
    with SessionLocal() as db:
        org = db.get(Organization, org_id)
        org.settings = {**org.settings, "quote_valid_days": 20}
        db.commit()
        org.settings["quote_valid_days"] = 21
        flag_modified(org, "settings")
        db.commit()
        org.brand_colors = [*org.brand_colors, "#B3001B"]
        db.commit()
        # later in-place edits after a commit are still detected (snapshot refreshed after the flush)
        org.brand_colors.append("#000000")
        with pytest.raises(JsonMutationError):
            db.commit()
        db.rollback()
    with SessionLocal() as db:
        org = db.get(Organization, org_id)
        assert org.settings["quote_valid_days"] == 21 and org.brand_colors == ["#B3001B"]


def test_pending_objects_deleted_objects_and_refresh_are_fine(org_id: str) -> None:
    with SessionLocal() as db:
        new = Organization(name="Fresh", slug="fresh-org", settings={})
        db.add(new)
        new.settings["x"] = 1  # not persisted yet: the insert writes the current value
        db.commit()
        db.expire_all()
        assert db.get(Organization, new.id).settings == {"x": 1}
        doomed = db.get(Organization, org_id)
        doomed.settings["x"] = 2
        db.delete(doomed)
        db.commit()
    with SessionLocal() as db:
        org = db.get(Organization, new.id)
        org.settings["y"] = 1
        db.refresh(org)  # reloading discards the in-place edit and re-snapshots
        db.commit()


def test_scene_data_guard_through_orm_helpers(db: Any, org_id: str) -> None:
    scene = orm_scene(db, orm_event(db, org_id))
    db.commit()
    scene.data["notes"] = "in place"
    with pytest.raises(JsonMutationError, match=r"Scene\.data"):
        db.commit()
    db.rollback()
    scene = db.get(Scene, scene.id)
    scene.data = {**scene.data, "notes": "assigned"}
    db.commit()


def test_guard_warns_in_development_and_is_off_in_production(
    org_id: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("SECRET_KEY", "d" * 40)
    reset_settings()
    try:
        with SessionLocal() as db, caplog.at_level(logging.WARNING, logger="app.db.json_guard"):
            org = db.get(Organization, org_id)
            org.settings["quote_valid_days"] = 50
            db.commit()  # warning only
        assert "modified in place" in caplog.text
        monkeypatch.setenv("ENV", "production")
        reset_settings()
        caplog.clear()
        with SessionLocal() as db:
            org = db.get(Organization, org_id)
            org.settings["quote_valid_days"] = 51
            db.commit()
        assert "modified in place" not in caplog.text
    finally:
        monkeypatch.setenv("ENV", "test")
        monkeypatch.delenv("SECRET_KEY", raising=False)
        reset_settings()


# ---------------------------------------------------------------------------------------------
# jobs: AppError mapping, params, discovery
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def handlers() -> Iterator[Callable[[str, Callable[..., object]], str]]:
    from app.jobs.registry import register_handler, unregister_handler

    registered: list[str] = []

    def add(name: str, fn: Callable[..., object]) -> str:
        job_type = f"gate.{name}.{len(registered)}.{time.monotonic_ns()}"[:64]
        register_handler(job_type, fn)
        registered.append(job_type)
        return job_type

    yield add
    for job_type in registered:
        unregister_handler(job_type)


def test_handler_client_errors_fail_permanently_with_their_code(db: Any, handlers: Any) -> None:
    from app.core.errors import NotFound
    from app.jobs import enqueue

    calls: list[int] = []

    def handler(ctx: Any) -> None:
        calls.append(ctx.attempt)
        raise NotFound("photo.not_found", details={"photo_id": "p1"})

    job = enqueue(db, handlers("notfound", handler), {}, org_id=None)
    assert job.status == "failed" and calls == [1]  # not retried
    assert job.error["code"] == "photo.not_found" and job.error["message"] == "Photo not found."
    assert job.error["details"] == {"photo_id": "p1"}


def test_handler_provider_errors_are_retried(db: Any, handlers: Any) -> None:
    from app.core.errors import ProviderUnavailable
    from app.jobs import enqueue

    calls: list[int] = []

    def handler(ctx: Any) -> dict[str, bool]:
        calls.append(ctx.attempt)
        if ctx.attempt < 2:
            raise ProviderUnavailable("ai.provider_unavailable", params={"kind": "edit"})
        return {"ok": True}

    job = enqueue(db, handlers("retry", handler), {}, org_id=None)
    assert job.status == "succeeded" and calls == [1, 2]


def test_job_failure_params_are_localized_by_the_api(client: Any, db: Any, owner: Any, handlers: Any) -> None:
    from app.core.i18n import register_messages
    from app.jobs import JobFailure, enqueue

    register_messages({"gate.too_many": {"en": "At most {max} images.", "id": "Maksimal {max} gambar."}})

    def handler(ctx: Any) -> None:
        raise JobFailure("gate.too_many", params={"max": 4})

    job = enqueue(db, handlers("params", handler), {}, org_id=owner.org_id, created_by=owner.user_id)
    assert job.error["message"] == "At most 4 images." and job.error["params"] == {"max": 4}
    en = client.get(f"{API}/jobs/{job.id}", headers={**owner.headers, "Accept-Language": "en"}).json()
    idn = client.get(f"{API}/jobs/{job.id}", headers={**owner.headers, "Accept-Language": "id"}).json()
    assert en["error"]["message"] == "At most 4 images."
    assert idn["error"]["message"] == "Maksimal 4 gambar."


def test_job_handler_discovery_blocks_concurrent_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    """While discovery is importing modules, a concurrent get_handler waits instead of returning None
    (which would fail the job permanently with job.no_handler)."""
    from app.jobs import registry

    job_type = f"gate.slow.{time.monotonic_ns()}"
    started = threading.Event()

    def slow_handler(ctx: Any) -> None:  # registered by the fake module import
        return None

    def fake_import(name: str) -> Any:
        if name == "fake_handlers_pkg":
            return types.SimpleNamespace(__path__=["unused"])
        started.set()
        time.sleep(0.3)
        registry.register_handler(job_type, slow_handler)
        return types.SimpleNamespace()

    fake_pkgutil = types.SimpleNamespace(
        walk_packages=lambda path, prefix="": [types.SimpleNamespace(name=f"{prefix}slow")]
    )
    monkeypatch.setattr(registry, "importlib", types.SimpleNamespace(import_module=fake_import))
    monkeypatch.setattr(registry, "pkgutil", fake_pkgutil)
    monkeypatch.setattr(registry, "_discovered", False)
    real_autodiscover = registry.autodiscover
    monkeypatch.setattr(registry, "autodiscover", lambda package="fake_handlers_pkg", force=False:
                        real_autodiscover(package, force=force))
    try:
        discoverer = threading.Thread(target=registry.autodiscover)
        discoverer.start()
        assert started.wait(5)
        assert registry.get_handler(job_type) is slow_handler  # waited for the running discovery
        discoverer.join(5)
        assert registry._discovered is True
    finally:
        registry.unregister_handler(job_type)


def test_ai_provider_discovery_blocks_concurrent_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai import registry
    from app.ai.base import Provider

    started = threading.Event()

    class SlowProvider(Provider):
        kind = "gatekind"
        name = "slow_cpu"
        priority = 10

        def is_available(self) -> tuple[bool, str]:
            return True, "ok"

    def fake_walk(path: Any, prefix: str = "", onerror: Any = None) -> list[Any]:
        return [types.SimpleNamespace(name=f"{prefix}gate_slow")]

    def fake_import(name: str) -> Any:
        started.set()
        time.sleep(0.3)
        registry.register_provider(SlowProvider)
        return types.SimpleNamespace()

    # patch the module attributes (not the global importlib/pkgutil functions)
    monkeypatch.setattr(registry, "pkgutil", types.SimpleNamespace(walk_packages=fake_walk))
    monkeypatch.setattr(registry, "importlib", types.SimpleNamespace(import_module=fake_import))
    monkeypatch.setattr(registry, "_discovered", False)
    try:
        discoverer = threading.Thread(target=registry.discover_providers)
        discoverer.start()
        assert started.wait(5)
        selection = registry.select_provider("gatekind")  # must not raise ProviderUnavailable
        assert selection.provider.name == "slow_cpu"
        discoverer.join(5)
        assert registry._discovered is True
    finally:
        registry.unregister_provider("gatekind", "slow_cpu")


def test_register_provider_never_waits_for_a_running_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Another thread's module import that registers a provider must not deadlock with discovery."""
    from app.ai import registry
    from app.ai.base import Provider

    class Other(Provider):
        kind = "gatekind2"
        name = "other_cpu"
        priority = 10

        def is_available(self) -> tuple[bool, str]:
            return True, "ok"

    registered = threading.Event()

    def register_from_other_thread() -> None:
        registry.register_provider(Other)
        registered.set()

    def fake_import(name: str) -> Any:
        worker = threading.Thread(target=register_from_other_thread)
        worker.start()
        assert registered.wait(5), "register_provider blocked by discovery"
        worker.join(5)
        return types.SimpleNamespace()

    monkeypatch.setattr(registry, "pkgutil", types.SimpleNamespace(
        walk_packages=lambda path, prefix="", onerror=None: [types.SimpleNamespace(name=f"{prefix}gate_other")]))
    monkeypatch.setattr(registry, "importlib", types.SimpleNamespace(import_module=fake_import))
    monkeypatch.setattr(registry, "_discovered", False)
    try:
        registry.discover_providers()
        assert registered.is_set()
    finally:
        registry.unregister_provider("gatekind2", "other_cpu")


# ---------------------------------------------------------------------------------------------
# /files hardening
# ---------------------------------------------------------------------------------------------
def _stored_url(key: str, data: bytes, content_type: str, download_name: str | None = None) -> str:
    from app.storage import get_storage

    storage = get_storage()
    storage.put(key, data, content_type)
    return storage.url(key, 60, download_name)


def test_files_are_sandboxed(client: Any) -> None:
    from app.files import SANDBOX_CSP

    png = client.get(_stored_url("orgs/o1/previews/i1/image.png", b"\x89PNG\r\n\x1a\nxx", "image/png"))
    assert png.status_code == 200 and png.headers["content-security-policy"] == SANDBOX_CSP
    assert "content-disposition" not in png.headers
    pdf = client.get(_stored_url("orgs/o1/quotes/q1/proposal.pdf", b"%PDF-1.7 x", "application/pdf"))
    assert pdf.status_code == 200 and "content-security-policy" not in pdf.headers


@pytest.mark.parametrize("name", ["page.html", "drawing.svg", "data.xml", "script.js"])
def test_active_content_is_always_downloaded(client: Any, name: str) -> None:
    response = client.get(_stored_url(f"orgs/o1/events/e1/{name}", b"<x/>", "text/plain"))
    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment;")
    assert name in response.headers["content-disposition"]
    assert "sandbox" in response.headers["content-security-policy"]


def test_explicit_download_name_is_kept_for_active_content(client: Any) -> None:
    response = client.get(_stored_url("orgs/o1/events/e1/x.html", b"<p>", "text/html", "laporan.html"))
    assert 'filename="laporan.html"' in response.headers["content-disposition"]


# ---------------------------------------------------------------------------------------------
# CORS / i18n
# ---------------------------------------------------------------------------------------------
def test_cors_explicit_origins_allow_credentials_and_wildcard_does_not(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    preflight = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization,x-org-id"}
    explicit = TestClient(create_app())
    ok = explicit.options(f"{API}/auth/login", headers=preflight)
    assert ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert ok.headers.get("access-control-allow-credentials") == "true"
    evil = explicit.options(f"{API}/auth/login", headers={**preflight, "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers

    monkeypatch.setenv("CORS_ORIGINS", "*")
    reset_settings()
    try:
        wildcard = TestClient(create_app())
        response = wildcard.options(f"{API}/auth/login", headers={**preflight, "Origin": "https://evil.example"})
        assert response.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in response.headers
    finally:
        monkeypatch.delenv("CORS_ORIGINS")
        reset_settings()


def test_translation_placeholders_may_be_named_key_or_locale() -> None:
    from app.core.errors import BadRequest
    from app.core.i18n import register_messages, t

    register_messages({"gate.key_param": {"en": "Bad key {key} ({locale})", "id": "Kunci {key} salah ({locale})"}})
    assert t("gate.key_param", "id", key="k1", locale="xx") == "Kunci k1 salah (xx)"
    error = BadRequest("gate.key_param", params={"key": "k2", "locale": "en"})
    assert error.to_dict("en")["message"] == "Bad key k2 (en)"


def test_job_rows_store_utc_datetimes(db: Any, handlers: Any) -> None:
    from app.jobs import enqueue

    job = enqueue(db, handlers("tz", lambda ctx: {"ok": 1}), {}, org_id=None)
    db.expire_all()
    fresh = db.get(Job, job.id)
    for value in (fresh.created_at, fresh.started_at, fresh.finished_at):
        assert value is not None and value.utcoffset().total_seconds() == 0
