from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from pathlib import Path

from app import __version__
from app.core.config import REPO_DIR

log = logging.getLogger(__name__)

ROOT_PACKAGE_JSON: Path = REPO_DIR / "package.json"
VERSION_ENV = "APP_VERSION"
VERSION_FIELD = "version"


def read_package_version(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("cannot read the version from %s (%s)", path.name, type(exc).__name__)
        return None
    value = data.get(VERSION_FIELD) if isinstance(data, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


@lru_cache(maxsize=1)
def app_version() -> str:
    return read_package_version(ROOT_PACKAGE_JSON) or os.environ.get(VERSION_ENV, "").strip() or __version__


def reset_app_version() -> None:
    app_version.cache_clear()


__all__ = ["ROOT_PACKAGE_JSON", "VERSION_ENV", "app_version", "read_package_version", "reset_app_version"]
