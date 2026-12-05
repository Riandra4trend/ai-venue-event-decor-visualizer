"""Meta endpoints, health, router auto-inclusion, OpenAPI export and CLI scripts."""

from __future__ import annotations

import json
import sys
import types

import pytest
from conftest import API
from fastapi import APIRouter, FastAPI
from sqlalchemy import select

from app.core.enums import ALL_ENUMS
from app.db.models import Membership, Organization, User


def test_meta_enums_is_public_and_localized(client):
    default = client.get(f"{API}/meta/enums")
    assert default.status_code == 200
    body = default.json()
    assert body["locale"] == "id"
    assert set(body["enums"]) == set(ALL_ENUMS)
    owner = next(v for v in body["enums"]["Role"] if v["value"] == "owner")
    assert owner == {"value": "owner", "label": "Pemilik", "labels": {"en": "Owner", "id": "Pemilik"}}
    english = client.get(f"{API}/meta/enums", headers={"Accept-Language": "en"}).json()
    assert english["locale"] == "en"
    assert next(v for v in english["enums"]["FlowerType"] if v["value"] == "rose")["label"] == "Rose"
    assert [v["value"] for v in body["enums"]["ZoneLabel"]] == [m.value for m in ALL_ENUMS["ZoneLabel"]]


def test_ai_status_requires_auth_and_degrades_gracefully(client, owner, make_member):
    assert client.get(f"{API}/ai/status").status_code == 401
    designer = make_member("designer")
    forbidden = client.get(f"{API}/ai/status", headers=designer.headers)
    assert forbidden.status_code == 403 and forbidden.json()["error"]["details"] == {"missing": ["org.manage"]}
    response = client.get(f"{API}/ai/status", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["env"] == "test" and body["allow_noncommercial_models"] is False
    assert isinstance(body["providers"], list) and isinstance(body["licenses"], list)
    assert body["gemini"]["configured"] is False and body["gemini"]["models"]["flash"] == "gemini-3.8-flash"
    assert body["gpu"] == {"configured": False, "timeout_sec": 120.0}
    for row in body["licenses"]:
        assert set(row) == {"model_id", "license", "commercial_ok", "notes"}


def test_ai_status_survives_broken_ai_modules(client, owner, monkeypatch):
    broken = types.ModuleType("app.ai.registry")

    def providers_status():
        raise RuntimeError("registry exploded")

    broken.providers_status = providers_status  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.ai.registry", broken)
    monkeypatch.setitem(sys.modules, "app.ai.licenses", types.ModuleType("app.ai.licenses"))  # no MODEL_LICENSES
    response = client.get(f"{API}/ai/status", headers=owner.headers)
    assert response.status_code == 200
    assert response.json()["providers"] == [] and response.json()["licenses"] == []


def test_health(client):
    from app.core.version import app_version

    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] in ("ok", "degraded") and body["db"] == "ok" and body["version"] == app_version()
    assert set(body) == {"status", "db", "version", "time", "details"}
    assert "env" not in body and "router_import_errors" not in body["details"]


def test_health_hides_failed_module_names(client, monkeypatch):
    monkeypatch.setattr(client.app.state, "router_import_errors", {"app.api.routers.venues": "ImportError: x"})
    body = client.get("/api/health").json()
    assert body["status"] == "degraded"
    assert "venues" not in str(body) and "ImportError" not in str(body)


def test_liveness_needs_no_database(client, monkeypatch):
    import app.api.routers.health as health_module
    from app.core.version import app_version

    def boom() -> bool:
        raise RuntimeError("db down")

    monkeypatch.setattr(health_module, "ping_db", boom)
    response = client.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": app_version()}


def test_health_reports_database_failure(client, monkeypatch):
    import app.api.routers.health as health_module

    def boom() -> bool:
        raise RuntimeError("db down")

    monkeypatch.setattr(health_module, "ping_db", boom)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["status"] == "error" and response.json()["db"] == "error"
    assert "db down" not in response.text


def test_include_routers_prefixes_and_import_errors(monkeypatch):
    from app import main as main_module

    package = types.ModuleType("fake_routers")
    package.__path__ = []  # type: ignore[attr-defined]
    relative, absolute, custom, broken = (types.ModuleType(n) for n in ("rel", "abs", "custom", "broken"))
    relative.router = APIRouter()
    relative.router.add_api_route("/things", lambda: {"ok": 1}, methods=["GET"], name="list_things")
    absolute.router = APIRouter(prefix="/api/v1/abs")
    absolute.router.add_api_route("/x", lambda: {"ok": 2}, methods=["GET"], name="abs_x")
    custom.API_PREFIX = "/custom"
    custom.router = APIRouter()
    custom.router.add_api_route("/y", lambda: {"ok": 3}, methods=["GET"], name="custom_y")
    modules = {"fake_routers": package, "fake_routers.a_rel": relative, "fake_routers.b_abs": absolute,
               "fake_routers.c_custom": custom}
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    class Info:
        def __init__(self, name: str) -> None:
            self.name = name

    monkeypatch.setattr(
        main_module.pkgutil, "iter_modules", lambda path: [Info("a_rel"), Info("b_abs"), Info("c_custom"), Info("d_broken")]
    )
    app = FastAPI()
    errors = main_module.include_routers(app, "fake_routers")
    paths = set(app.openapi()["paths"])
    assert {"/api/v1/things", "/api/v1/abs/x", "/custom/y"} <= paths
    assert list(errors) == ["fake_routers.d_broken"]
    with pytest.raises(ModuleNotFoundError):
        main_module.include_routers(FastAPI(), "fake_routers", strict=True)
    del broken


def test_operation_ids_are_function_names_and_unique(app):
    from app.scripts.export_openapi import duplicate_operation_ids

    spec = app.openapi()
    assert duplicate_operation_ids(spec) == []
    ops = {op["operationId"] for path in spec["paths"].values() for op in path.values()}
    assert {"register", "login", "refresh", "logout", "get_me", "update_me", "get_org", "update_org",
            "org_directory", "list_members", "add_member", "update_member", "remove_member", "get_job_status",
            "cancel_job_endpoint", "get_enums", "get_ai_status", "health", "liveness", "get_file"} <= ops
    assert "/api/health" in spec["paths"] and "/files/{key}" in spec["paths"]
    assert spec["paths"]["/api/v1/auth/me"]["get"]["security"]


def test_operation_id_generator_disambiguates_duplicates():
    from app.main import _operation_id_generator

    app = FastAPI(generate_unique_id_function=_operation_id_generator())
    first, second = APIRouter(tags=["venues"]), APIRouter(tags=["events"])

    def list_items() -> dict:
        return {}

    first.add_api_route("/venues/items", list_items, methods=["GET"])
    second.add_api_route("/events/items", list_items, methods=["GET"])
    app.include_router(first)
    app.include_router(second)
    ids = sorted(op["operationId"] for path in app.openapi()["paths"].values() for op in path.values())
    assert ids == ["events_list_items", "list_items"]


def test_export_openapi_script(tmp_path, capsys):
    from app.scripts.export_openapi import main

    out = tmp_path / "nested" / "openapi.json"
    # --allow-partial: another package's router that does not import (yet) must not fail this foundation test;
    # the refusal itself is covered by test_export_openapi_refuses_partial_schema.
    assert main([str(out), "--allow-partial"]) == 0
    spec = json.loads(out.read_text(encoding="utf-8"))
    assert spec["openapi"].startswith("3.") and "/api/v1/auth/login" in spec["paths"]
    assert "wrote" in capsys.readouterr().out


def test_export_openapi_refuses_partial_schema(tmp_path, monkeypatch):
    import app.scripts.export_openapi as export

    monkeypatch.setattr(export, "build_openapi", lambda: ({"paths": {}}, {"app.api.routers.x": "ImportError: boom"}))
    assert export.main([str(tmp_path / "o.json")]) == 1
    assert not (tmp_path / "o.json").exists()
    assert export.main([str(tmp_path / "o.json"), "--allow-partial"]) == 0


def test_init_db_script_creates_tables(tmp_path, monkeypatch, capsys):
    from sqlalchemy import inspect

    from app.core.config import reset_settings
    from app.db.session import get_engine, reset_engine
    from app.scripts.init_db import main

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}")
    reset_settings()
    reset_engine()
    assert main([]) == 0
    assert {"users", "organizations", "jobs", "scenes"} <= set(inspect(get_engine()).get_table_names())
    assert "database ready" in capsys.readouterr().out


def test_create_user_script(db, capsys, monkeypatch):
    from app.scripts.create_user import main

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert main(["--email", "Script@Example.com", "--full-name", "Script User", "--org-name", "Script Org",
                 "--password", "ScriptPass123"]) == 0
    db.expire_all()
    user = db.scalar(select(User).where(User.email == "script@example.com"))
    org = db.scalar(select(Organization).where(Organization.name == "Script Org"))
    assert user is not None and org is not None and org.slug == "script-org"
    membership = db.scalar(select(Membership).where(Membership.user_id == user.id))
    assert membership.role == "owner" and user.must_change_password is False

    # join an existing org with a generated password
    assert main(["--email", "second@example.com", "--org-id", org.id, "--role", "crew"]) == 0
    out = capsys.readouterr().out
    assert "generated password (shown once):" in out
    db.expire_all()
    second = db.scalar(select(User).where(User.email == "second@example.com"))
    assert second.must_change_password is True
    assert db.scalar(select(Membership).where(Membership.user_id == second.id)).role == "crew"

    assert main(["--email", "x@example.com", "--org-id", "missing", "--password", "Password123!"]) == 2
    assert main(["--email", "short@example.com", "--password", "short"]) == 2
