"""Application settings (ARCHITECTURE §2.1).

``Settings`` is a ``pydantic_settings.BaseSettings`` read from the process environment and from
``backend/.env`` (case-insensitive, no prefix). Use :func:`get_settings` everywhere (cached) and
:func:`reset_settings` in tests after changing environment variables.

Normalisation rules (so that every consumer sees the same values):

* relative paths (``DATA_DIR``, ``STORAGE_DIR``, ``MODELS_DIR`` and the file of a relative SQLite
  ``DATABASE_URL``) are resolved against the ``backend/`` directory, never against the CWD;
* ``postgres://`` / ``postgresql://`` URLs are rewritten to the installed driver ``postgresql+psycopg://``;
* ``SECRET_KEY`` is **required** in production (≥ 32 chars). In development/test, when it is not set,
  a random key is generated once and persisted to ``DATA_DIR/secret.key`` (shared by the API process
  and a standalone worker, so signed URLs/tokens stay valid across restarts);
* ``CORS_ORIGINS`` and ``TRUSTED_PROXY_IPS`` accept a JSON list or a comma-separated string;
* an empty ``LOG_LEVEL`` means ``INFO`` in production and ``DEBUG`` elsewhere; an empty ``LOG_FORMAT``
  means ``json`` in production and ``text`` elsewhere.

When ``ENV=test`` is present in the process environment, ``backend/.env`` is ignored so that a
developer's local configuration can never leak into the test-suite.
"""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
import time
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.timeutil import is_valid_timezone

#: ``backend/`` directory (contains ``app/``, ``tests/``, ``.env``).
BACKEND_DIR: Path = Path(__file__).resolve().parents[2]
#: Repository root (contains ``backend/``, ``frontend/``, ``docs/``).
REPO_DIR: Path = BACKEND_DIR.parent

SECRET_KEY_FILENAME = "secret.key"
_MIN_PROD_SECRET_LEN = 32
_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "NOTSET"}
_LOG_FORMATS = {"json", "text"}
#: ``TRUSTED_PROXY_IPS`` entry that trusts every peer (only when the port is reachable through the proxy alone).
ANY_PROXY = "*"

Env = Literal["development", "test", "production"]


def _split_list(value: Any, name: str) -> list[str]:
    """A JSON list or a comma-separated string as a list of trimmed, non-empty strings."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:  # pragma: no cover - message only
                raise ValueError(f"{name} is not valid JSON: {exc}") from exc
            items = parsed if isinstance(parsed, list) else [parsed]
        else:
            items = text.split(",")
    else:
        items = list(value)
    return [str(item).strip() for item in items if str(item).strip()]


def _resolve_path(value: Any) -> Path:
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        path = BACKEND_DIR / path
    return path.resolve()


def _normalize_database_url(url: str) -> str:
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    if url.startswith("sqlite"):
        # sqlite:///relative/path.db | sqlite:////abs/path.db | sqlite:///C:/abs.db | sqlite:// | :memory:
        prefix, sep, rest = url.partition(":///")
        if sep and rest and not rest.startswith(":memory:") and not rest.startswith("file:"):
            path_part, qmark, query = rest.partition("?")
            path = Path(path_part)
            if not path.is_absolute() and not (len(path_part) > 1 and path_part[1] == ":"):
                path = (BACKEND_DIR / path).resolve()
            url = f"{prefix}:///{path.as_posix()}" + (f"?{query}" if qmark else "")
    return url


class Settings(BaseSettings):
    """All runtime configuration. Field names are the environment variable names."""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    # --- environment & persistence -------------------------------------------------------------
    ENV: Env = "development"
    DATABASE_URL: str = "sqlite:///./data/app.db"
    DATA_DIR: Path = Path("./data")
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    STORAGE_DIR: Path = Path("./data/storage")
    S3_BUCKET: str | None = None
    S3_REGION: str | None = None
    S3_ENDPOINT_URL: str | None = None
    S3_ACCESS_KEY: str | None = Field(default=None, repr=False)
    S3_SECRET_KEY: str | None = Field(default=None, repr=False)

    # --- security ------------------------------------------------------------------------------
    SECRET_KEY: str | None = Field(default=None, repr=False)
    ACCESS_TOKEN_TTL_MIN: int = Field(default=720, ge=1, le=60 * 24 * 30)
    REFRESH_TOKEN_TTL_DAYS: int = Field(default=30, ge=1, le=365)
    SIGNED_URL_TTL_SEC: int = Field(default=3600, ge=1, le=60 * 60 * 24 * 30)
    FILES_URL_PREFIX: str = "/files"
    PUBLIC_BASE_URL: str = "http://localhost:8100"
    FRONTEND_BASE_URL: str = "http://localhost:5173"
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "https://localhost:5173"]
    )
    #: Peers (IPs or CIDR ranges, ``*`` for any) whose ``CF-Connecting-IP`` header names the real client.
    TRUSTED_PROXY_IPS: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- jobs ----------------------------------------------------------------------------------
    JOBS_EAGER: bool = False
    WORKER_IN_PROCESS: bool = True
    WORKER_CONCURRENCY: int = Field(default=2, ge=1, le=64)
    JOB_STALE_SEC: int = Field(default=120, ge=5)
    JOB_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=50)

    # --- uploads & images ----------------------------------------------------------------------
    MAX_UPLOAD_MB: int = Field(default=25, ge=1, le=4096)
    MAX_IMAGE_SIDE: int = Field(default=2048, ge=64, le=16384)
    PREVIEW_SIZE: int = Field(default=1024, ge=64, le=8192)

    # --- Gemini --------------------------------------------------------------------------------
    GEMINI_API_KEY: str = Field(default="", repr=False)
    GEMINI_MODEL_FLASH: str = "gemini-3.8-flash"
    GEMINI_MODEL_LITE: str = "gemini-3.5-flash-lite"
    GEMINI_TIER: Literal["free", "paid"] = "free"
    GEMINI_TIMEOUT_SEC: float = Field(default=30, gt=0, le=600)

    # --- AI providers (provider name or "auto") ------------------------------------------------
    AI_SEGMENTATION: str = "auto"
    AI_DEPTH: str = "auto"
    AI_EDIT: str = "auto"
    AI_UPSCALE: str = "auto"
    AI_PRIVACY: str = "auto"
    AI_CUTOUT: str = "auto"
    AI_MODEL3D: str = "auto"
    AI_QUALITY: str = "auto"
    GPU_SERVER_URL: str = ""
    GPU_SERVER_TOKEN: str = Field(default="", repr=False)
    GPU_TIMEOUT_SEC: float = Field(default=120, gt=0, le=3600)
    MODELS_DIR: Path = Path("./data/models")
    ALLOW_NONCOMMERCIAL_MODELS: bool = False

    # --- quality & privacy ---------------------------------------------------------------------
    STRUCTURE_SSIM_MIN: float = Field(default=0.80, ge=0, le=1)
    STRUCTURE_EDGE_F1_MIN: float = Field(default=0.55, ge=0, le=1)
    STRUCTURE_MAX_RETRIES: int = Field(default=2, ge=0, le=10)
    PRIVACY_BLUR_PERSONS: bool = True

    # --- rate limits ---------------------------------------------------------------------------
    RATE_LIMIT_PUBLIC_PER_MIN: int = Field(default=120, ge=1)
    RATE_LIMIT_LOGIN_PER_MIN: int = Field(default=10, ge=1)

    # --- localisation & money ------------------------------------------------------------------
    DEFAULT_LOCALE: Literal["id", "en"] = "id"
    DEFAULT_TIMEZONE: str = "Asia/Jakarta"
    DEFAULT_TAX_RATE_BP: int = Field(default=1100, ge=0, le=10000)

    # --- provenance & logging ------------------------------------------------------------------
    C2PA_CERT_PATH: str = ""
    C2PA_KEY_PATH: str = ""
    LOG_LEVEL: str = ""
    LOG_FORMAT: str = ""

    # ------------------------------------------------------------------------------------------
    # field normalisation
    # ------------------------------------------------------------------------------------------
    @field_validator("ENV", "STORAGE_BACKEND", "GEMINI_TIER", "DEFAULT_LOCALE", mode="before")
    @classmethod
    def _lower(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator(
        "AI_SEGMENTATION",
        "AI_DEPTH",
        "AI_EDIT",
        "AI_UPSCALE",
        "AI_PRIVACY",
        "AI_CUTOUT",
        "AI_MODEL3D",
        "AI_QUALITY",
        mode="before",
    )
    @classmethod
    def _provider_name(cls, v: Any) -> Any:
        if v is None:
            return "auto"
        if isinstance(v, str):
            return v.strip().lower() or "auto"
        return v

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _log_level(cls, v: Any) -> Any:
        level = str(v or "").strip().upper()
        if level and level not in _LOG_LEVELS:
            raise ValueError(f"invalid LOG_LEVEL {v!r}")
        return level

    @field_validator("LOG_FORMAT", mode="before")
    @classmethod
    def _log_format(cls, v: Any) -> Any:
        fmt = str(v or "").strip().lower()
        if fmt and fmt not in _LOG_FORMATS:
            raise ValueError(f"invalid LOG_FORMAT {v!r} (json or text)")
        return fmt

    @field_validator("TRUSTED_PROXY_IPS", mode="before")
    @classmethod
    def _trusted_proxies(cls, v: Any) -> list[str]:
        entries = _split_list(v, "TRUSTED_PROXY_IPS")
        for entry in entries:
            if entry == ANY_PROXY:
                continue
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValueError(f"TRUSTED_PROXY_IPS entry {entry!r} is not an IP address or CIDR range") from exc
        return entries

    @field_validator("DATA_DIR", "STORAGE_DIR", "MODELS_DIR", mode="before")
    @classmethod
    def _paths(cls, v: Any) -> Path:
        if v is None or (isinstance(v, str) and not v.strip()):
            raise ValueError("path must not be empty")
        return _resolve_path(v.strip() if isinstance(v, str) else v)

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _db_url(cls, v: Any) -> str:
        if not v or not str(v).strip():
            raise ValueError("DATABASE_URL must not be empty")
        return _normalize_database_url(str(v))

    @field_validator("FILES_URL_PREFIX", mode="before")
    @classmethod
    def _files_prefix(cls, v: Any) -> str:
        prefix = "/" + str(v or "/files").strip().strip("/")
        if prefix == "/":
            raise ValueError("FILES_URL_PREFIX must not be the root path")
        return prefix

    @field_validator("PUBLIC_BASE_URL", "FRONTEND_BASE_URL", "GPU_SERVER_URL", mode="before")
    @classmethod
    def _strip_url(cls, v: Any) -> str:
        return str(v or "").strip().rstrip("/")

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _cors(cls, v: Any) -> list[str]:
        return [origin.rstrip("/") for origin in _split_list(v, "CORS_ORIGINS")]

    @field_validator("DEFAULT_TIMEZONE", mode="before")
    @classmethod
    def _tz(cls, v: Any) -> str:
        name = str(v or "").strip() or "Asia/Jakarta"
        if not is_valid_timezone(name):
            raise ValueError(f"unknown time zone {name!r}")
        return name

    @field_validator("SECRET_KEY", "GEMINI_API_KEY", "GPU_SERVER_TOKEN", mode="before")
    @classmethod
    def _strip_secret(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _logging_defaults(self) -> Settings:
        if not self.LOG_LEVEL:
            self.LOG_LEVEL = "INFO" if self.ENV == "production" else "DEBUG"
        if not self.LOG_FORMAT:
            self.LOG_FORMAT = "json" if self.ENV == "production" else "text"
        return self

    @model_validator(mode="after")
    def _secret_key(self) -> Settings:
        if self.SECRET_KEY:
            if self.ENV == "production" and len(self.SECRET_KEY) < _MIN_PROD_SECRET_LEN:
                raise ValueError(
                    f"SECRET_KEY must be at least {_MIN_PROD_SECRET_LEN} characters in production"
                )
            return self
        if self.ENV == "production":
            raise ValueError(
                "SECRET_KEY is required when ENV=production "
                "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")"
            )
        self.SECRET_KEY = _load_or_create_secret(self.DATA_DIR / SECRET_KEY_FILENAME)
        return self

    # ------------------------------------------------------------------------------------------
    # derived helpers
    # ------------------------------------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.ENV == "production"

    @property
    def is_test(self) -> bool:
        return self.ENV == "test"

    @property
    def is_development(self) -> bool:
        return self.ENV == "development"

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_MB * 1024 * 1024

    @property
    def secret_key(self) -> str:
        """The effective secret key (always set after validation)."""
        assert self.SECRET_KEY, "SECRET_KEY is resolved during validation"
        return self.SECRET_KEY

    @property
    def gemini_configured(self) -> bool:
        return bool(self.GEMINI_API_KEY)

    @property
    def gpu_configured(self) -> bool:
        return bool(self.GPU_SERVER_URL)

    def ai_provider_setting(self, kind: str) -> str:
        """Configured provider name for an AI *kind* (``"segmentation"`` → ``AI_SEGMENTATION``)."""
        return str(getattr(self, f"AI_{kind.strip().upper()}", "auto") or "auto")


def _load_or_create_secret(path: Path) -> str:
    """Read the persisted development secret or create it atomically (safe across processes)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"cannot create DATA_DIR {path.parent} to persist SECRET_KEY: {exc}") from exc
    for _ in range(20):
        try:
            existing = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            existing = None
        except OSError as exc:
            raise ValueError(f"cannot read {path}: {exc}; set SECRET_KEY explicitly") from exc
        if existing:
            return existing
        if existing is None:
            key = secrets.token_urlsafe(48)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue  # another process won the race; read its key on the next iteration
            except OSError as exc:
                raise ValueError(f"cannot write {path}: {exc}; set SECRET_KEY explicitly") from exc
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(key)
                fh.flush()
                os.fsync(fh.fileno())
            return key
        time.sleep(0.05)  # file exists but is still empty: a concurrent writer is mid-write
    # Still empty after ~1 s: left behind by a crashed writer. Replace it atomically.
    key = secrets.token_urlsafe(48)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(key, encoding="utf-8")
        os.replace(tmp, path)
        return path.read_text(encoding="utf-8").strip() or key
    except OSError as exc:
        raise ValueError(f"{path} is empty and cannot be rewritten: {exc}; set SECRET_KEY explicitly") from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached). Call :func:`reset_settings` after env changes."""
    if os.environ.get("ENV", "").strip().lower() == "test":
        return Settings(_env_file=None)  # type: ignore[call-arg]
    return Settings()


def reset_settings() -> None:
    """Clear the settings cache (tests; after changing environment variables)."""
    get_settings.cache_clear()


__all__ = ["BACKEND_DIR", "REPO_DIR", "Settings", "get_settings", "reset_settings"]
