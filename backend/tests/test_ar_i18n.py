"""Every message key / error code used by package B9 is registered in English and Indonesian."""

from __future__ import annotations

import ast
from pathlib import Path
from string import Formatter

from app.core.i18n import load_message_modules, messages_snapshot
from app.services.ar.assist import ANCHOR_KEYS

BACKEND = Path(__file__).resolve().parents[1]
SOURCES = [*(BACKEND / "app" / "services" / "ar").glob("*.py"), BACKEND / "app" / "api" / "routers" / "ar.py"]
ERROR_CLASSES = {"AppError", "BadRequest", "Unauthorized", "Forbidden", "NotFound", "Conflict", "Gone",
                 "ValidationFailed", "PayloadTooLarge", "UnsupportedMedia", "RateLimited", "ProviderUnavailable"}
MESSAGE_FUNCTIONS = {"t", "error_payload", "warn", "labels"}


def _used_keys() -> set[str]:
    keys: set[str] = set()
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name not in ERROR_CLASSES | MESSAGE_FUNCTIONS:
                continue
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                keys.add(node.args[0].value)
    # dynamic families (f-strings)
    keys |= {f"ar.assist.where.{key}" for key in ANCHOR_KEYS}
    keys |= {"ar.assist.preset.day", "ar.assist.preset.evening", "ar.assist.dir.left", "ar.assist.dir.right",
             "ar.assist.dir.forward", "ar.assist.dir.back"}
    return keys


def _placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in Formatter().parse(text) if field}


def test_every_b9_message_is_bilingual() -> None:
    load_message_modules()
    catalogue = messages_snapshot()
    keys = _used_keys()
    assert len(keys) > 40
    assert {"ar.invalid_op", "ar.room_full", "ar.assist.add", "ar.metrics_invalid_period"} <= keys
    missing = sorted(k for k in keys if k not in catalogue)
    assert not missing, f"unregistered message keys: {missing}"
    for key in keys:
        translations = catalogue[key]
        assert translations.get("en", "").strip() and translations.get("id", "").strip(), key
        assert _placeholders(translations["en"]) == _placeholders(translations["id"]), key


def test_b9_catalogue_has_no_stray_placeholders() -> None:
    from app.i18n.ar import MESSAGES

    for key, translations in MESSAGES.items():
        assert set(translations) == {"en", "id"}, key
        assert _placeholders(translations["en"]) == _placeholders(translations["id"]), key
