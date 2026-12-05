"""Settings (ARCHITECTURE §2.1): defaults, normalisation, SECRET_KEY handling."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import BACKEND_DIR, Settings, get_settings, reset_settings


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {"ENV": "development", "DATA_DIR": str(tmp_path / "data")}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_documented_defaults(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.upper() in Settings.model_fields and name.upper() not in {"DATA_DIR"}:
            monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None, DATA_DIR=str(tmp_path / "d"))  # type: ignore[call-arg]
    assert s.ENV == "development"
    assert s.DATABASE_URL == f"sqlite:///{(BACKEND_DIR / 'data' / 'app.db').resolve().as_posix()}"
    assert s.STORAGE_BACKEND == "local"
    assert s.STORAGE_DIR == (BACKEND_DIR / "data" / "storage").resolve()
    assert s.MODELS_DIR == (BACKEND_DIR / "data" / "models").resolve()
    assert (s.ACCESS_TOKEN_TTL_MIN, s.REFRESH_TOKEN_TTL_DAYS, s.SIGNED_URL_TTL_SEC) == (720, 30, 3600)
    assert s.FILES_URL_PREFIX == "/files"
    assert s.PUBLIC_BASE_URL == "http://localhost:8100" and s.FRONTEND_BASE_URL == "http://localhost:5173"
    assert s.CORS_ORIGINS == ["http://localhost:5173", "https://localhost:5173"]
    assert (s.JOBS_EAGER, s.WORKER_IN_PROCESS, s.WORKER_CONCURRENCY) == (False, True, 2)
    assert (s.JOB_STALE_SEC, s.JOB_MAX_ATTEMPTS) == (120, 3)
    assert (s.MAX_UPLOAD_MB, s.MAX_IMAGE_SIDE, s.PREVIEW_SIZE) == (25, 2048, 1024)
    assert s.GEMINI_API_KEY == "" and s.GEMINI_TIER == "free" and s.GEMINI_TIMEOUT_SEC == 30
    assert (s.GEMINI_MODEL_FLASH, s.GEMINI_MODEL_LITE) == ("gemini-3.8-flash", "gemini-3.5-flash-lite")
    for kind in ("SEGMENTATION", "DEPTH", "EDIT", "UPSCALE", "PRIVACY", "CUTOUT", "MODEL3D", "QUALITY"):
        assert getattr(s, f"AI_{kind}") == "auto"
    assert s.GPU_SERVER_URL == "" and s.GPU_SERVER_TOKEN == "" and s.GPU_TIMEOUT_SEC == 120
    assert s.ALLOW_NONCOMMERCIAL_MODELS is False
    assert (s.STRUCTURE_SSIM_MIN, s.STRUCTURE_EDGE_F1_MIN, s.STRUCTURE_MAX_RETRIES) == (0.80, 0.55, 2)
    assert s.PRIVACY_BLUR_PERSONS is True
    assert (s.RATE_LIMIT_PUBLIC_PER_MIN, s.RATE_LIMIT_LOGIN_PER_MIN) == (120, 10)
    assert (s.DEFAULT_LOCALE, s.DEFAULT_TIMEZONE, s.DEFAULT_TAX_RATE_BP) == ("id", "Asia/Jakarta", 1100)
    assert (s.C2PA_CERT_PATH, s.C2PA_KEY_PATH, s.LOG_LEVEL, s.LOG_FORMAT) == ("", "", "DEBUG", "text")
    assert s.TRUSTED_PROXY_IPS == []


def test_logging_defaults_follow_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    production = _settings(tmp_path, ENV="production", SECRET_KEY="x" * 40)
    assert (production.LOG_LEVEL, production.LOG_FORMAT) == ("INFO", "json")
    test_env = _settings(tmp_path, ENV="test")
    assert (test_env.LOG_LEVEL, test_env.LOG_FORMAT) == ("DEBUG", "text")
    explicit = _settings(tmp_path, ENV="production", SECRET_KEY="x" * 40, LOG_LEVEL="warning", LOG_FORMAT=" TEXT ")
    assert (explicit.LOG_LEVEL, explicit.LOG_FORMAT) == ("WARNING", "text")


def test_trusted_proxy_ips_accept_addresses_ranges_and_any(tmp_path):
    s = _settings(tmp_path, TRUSTED_PROXY_IPS="127.0.0.1, 172.16.0.0/12 ,::1")
    assert s.TRUSTED_PROXY_IPS == ["127.0.0.1", "172.16.0.0/12", "::1"]
    assert _settings(tmp_path, TRUSTED_PROXY_IPS='["*"]').TRUSTED_PROXY_IPS == ["*"]


def test_env_example_documents_every_setting():
    text = (BACKEND_DIR / ".env.example").read_text(encoding="utf-8")
    documented = {line.split("=", 1)[0].strip() for line in text.splitlines() if "=" in line and not line.startswith("#")}
    assert set(Settings.model_fields) == documented


def test_test_environment_is_active():
    s = get_settings()
    assert s.ENV == "test" and s.is_test and s.JOBS_EAGER is True and s.WORKER_IN_PROCESS is False
    assert s.GEMINI_API_KEY == "" and s.GPU_SERVER_URL == ""
    assert get_settings() is s  # cached
    reset_settings()
    assert get_settings() is not s


def test_paths_and_urls_are_normalised(tmp_path):
    s = _settings(
        tmp_path,
        DATABASE_URL="sqlite:///./x/test.db",
        STORAGE_DIR="rel/storage",
        FILES_URL_PREFIX="files/",
        PUBLIC_BASE_URL="https://api.example.com/",
        CORS_ORIGINS="https://a.example, https://b.example/ ,",
        ENV=" Development ",
        LOG_LEVEL="debug",
        AI_EDIT=" GPU_HTTP ",
        AI_DEPTH="",
    )
    assert s.DATABASE_URL == f"sqlite:///{(BACKEND_DIR / 'x' / 'test.db').resolve().as_posix()}"
    assert s.STORAGE_DIR == (BACKEND_DIR / "rel" / "storage").resolve()
    assert s.FILES_URL_PREFIX == "/files" and s.PUBLIC_BASE_URL == "https://api.example.com"
    assert s.CORS_ORIGINS == ["https://a.example", "https://b.example"]
    assert s.ENV == "development" and s.LOG_LEVEL == "DEBUG"
    assert s.AI_EDIT == "gpu_http" and s.AI_DEPTH == "auto"
    assert s.ai_provider_setting("edit") == "gpu_http" and s.ai_provider_setting("unknown") == "auto"
    assert _settings(tmp_path, CORS_ORIGINS='["https://x.example"]').CORS_ORIGINS == ["https://x.example"]


def test_database_url_variants(tmp_path):
    assert _settings(tmp_path, DATABASE_URL="postgres://u:p@db/x").DATABASE_URL == "postgresql+psycopg://u:p@db/x"
    assert _settings(tmp_path, DATABASE_URL="postgresql://u:p@db/x").DATABASE_URL == "postgresql+psycopg://u:p@db/x"
    kept = "postgresql+psycopg://u:p@db:5432/x?sslmode=require"
    assert _settings(tmp_path, DATABASE_URL=kept).DATABASE_URL == kept
    assert _settings(tmp_path, DATABASE_URL="sqlite:///:memory:").DATABASE_URL == "sqlite:///:memory:"
    absolute = (tmp_path / "abs.db").as_posix()
    assert _settings(tmp_path, DATABASE_URL=f"sqlite:///{absolute}").DATABASE_URL == f"sqlite:///{absolute}"
    assert _settings(tmp_path, DATABASE_URL="postgres://u:p@db/x").is_sqlite is False
    with pytest.raises(ValidationError):
        _settings(tmp_path, DATABASE_URL="  ")


def test_secret_key_generated_and_persisted(tmp_path):
    first = _settings(tmp_path)
    key_file = tmp_path / "data" / "secret.key"
    assert key_file.exists() and len(first.secret_key) >= 43
    assert key_file.read_text(encoding="utf-8").strip() == first.SECRET_KEY
    second = _settings(tmp_path)
    assert second.SECRET_KEY == first.SECRET_KEY  # stable across restarts
    explicit = _settings(tmp_path, SECRET_KEY="  explicit-dev-key  ")
    assert explicit.SECRET_KEY == "explicit-dev-key"


def test_secret_key_required_in_production(tmp_path):
    with pytest.raises(ValidationError) as excinfo:
        _settings(tmp_path, ENV="production")
    assert "SECRET_KEY is required" in str(excinfo.value)
    assert not (tmp_path / "data" / "secret.key").exists()  # never auto-generated in production
    with pytest.raises(ValidationError):
        _settings(tmp_path, ENV="production", SECRET_KEY="too-short")
    prod = _settings(tmp_path, ENV="production", SECRET_KEY="x" * 40)
    assert prod.is_production and prod.secret_key == "x" * 40


def test_empty_secret_file_is_regenerated_safely(tmp_path):
    (tmp_path / "data").mkdir()
    key_file = tmp_path / "data" / "secret.key"
    key_file.write_text("", encoding="utf-8")  # left behind by a crashed writer
    s = _settings(tmp_path)
    assert len(s.secret_key) >= 43
    assert key_file.read_text(encoding="utf-8").strip() == s.SECRET_KEY
    assert _settings(tmp_path).SECRET_KEY == s.SECRET_KEY


def test_concurrent_secret_generation_converges(tmp_path):
    import threading

    keys: list[str] = []
    barrier = threading.Barrier(6)

    def make() -> None:
        barrier.wait()
        keys.append(_settings(tmp_path).secret_key)

    threads = [threading.Thread(target=make) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(keys)) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"ENV": "staging"},
        {"STORAGE_BACKEND": "ftp"},
        {"DEFAULT_TIMEZONE": "Mars/Base"},
        {"LOG_LEVEL": "LOUD"},
        {"LOG_FORMAT": "xml"},
        {"TRUSTED_PROXY_IPS": "cloudflare"},
        {"TRUSTED_PROXY_IPS": "10.0.0.0/33"},
        {"WORKER_CONCURRENCY": 0},
        {"DEFAULT_TAX_RATE_BP": 20000},
        {"STRUCTURE_SSIM_MIN": 1.5},
        {"GEMINI_TIER": "enterprise"},
        {"DEFAULT_LOCALE": "fr"},
        {"FILES_URL_PREFIX": "/"},
        {"CORS_ORIGINS": "[not json"},
    ],
)
def test_invalid_settings_are_rejected(tmp_path, overrides):
    with pytest.raises(ValidationError):
        _settings(tmp_path, **overrides)


def test_secrets_are_hidden_from_repr(tmp_path):
    s = _settings(tmp_path, SECRET_KEY="super-secret-value", GEMINI_API_KEY="gemini-secret", GPU_SERVER_TOKEN="gpu-secret")
    text = repr(s)
    for secret in ("super-secret-value", "gemini-secret", "gpu-secret"):
        assert secret not in text
    assert s.gemini_configured is True and s.gpu_configured is False
    assert s.max_upload_bytes == 25 * 1024 * 1024
