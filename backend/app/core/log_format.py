from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from types import TracebackType
from typing import Any

from app.core.format import NOT_SET
from app.core.log_redact import redact_text, redact_value

FORMAT_JSON = "json"
FORMAT_TEXT = "text"
LOG_FORMATS: tuple[str, ...] = (FORMAT_JSON, FORMAT_TEXT)
TEXT_LAYOUT = "%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s"
NO_REQUEST_ID = NOT_SET
EVENT_FIELD = "event"
IGNORED_EXTRAS: frozenset[str] = frozenset({"message", "asctime", "request_id", "color_message", EVENT_FIELD})

_RECORD_FIELDS: frozenset[str] = frozenset(vars(logging.makeLogRecord({}))) | IGNORED_EXTRAS

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]


def _timestamp(created: float) -> str:
    return datetime.fromtimestamp(created, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def record_extras(record: logging.LogRecord) -> dict[str, Any]:
    return {key: value for key, value in vars(record).items() if key not in _RECORD_FIELDS and not key.startswith("_")}


def event_name(record: logging.LogRecord) -> str:
    explicit = getattr(record, EVENT_FIELD, None)
    return str(explicit) if explicit else f"{record.name}.{record.funcName}"


class JsonFormatter(logging.Formatter):
    def __init__(self, *, service: str, version: str, env: str) -> None:
        super().__init__()
        self.base: dict[str, str] = {"service": service, "version": version, "env": env}

    def format(self, record: logging.LogRecord) -> str:
        request_id = getattr(record, "request_id", None)
        payload: dict[str, Any] = {
            "ts": _timestamp(record.created),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": event_name(record),
            "msg": redact_text(record.getMessage()),
            "request_id": None if request_id in (None, NO_REQUEST_ID) else str(request_id),
            **self.base,
        }
        for key, value in redact_value(record_extras(record)).items():
            payload.setdefault(key, value)
        if record.exc_info:
            payload["exc"] = redact_text(self.formatException(record.exc_info))
        if record.stack_info:
            payload["stack"] = redact_text(self.formatStack(record.stack_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__(TEXT_LAYOUT)

    def formatMessage(self, record: logging.LogRecord) -> str:
        return redact_text(super().formatMessage(record))

    def formatException(self, ei: ExcInfo) -> str:
        return redact_text(super().formatException(ei))

    def formatStack(self, stack_info: str) -> str:
        return redact_text(super().formatStack(stack_info))


def build_formatter(fmt: str, *, service: str, version: str, env: str) -> logging.Formatter:
    if fmt == FORMAT_JSON:
        return JsonFormatter(service=service, version=version, env=env)
    return TextFormatter()


__all__ = [
    "FORMAT_JSON",
    "FORMAT_TEXT",
    "LOG_FORMATS",
    "JsonFormatter",
    "TextFormatter",
    "build_formatter",
    "event_name",
    "record_extras",
]
