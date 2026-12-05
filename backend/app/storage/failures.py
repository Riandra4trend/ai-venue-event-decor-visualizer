from __future__ import annotations

import logging

from app.core.errors import NotFound
from app.core.log_throttle import LogThrottle, log_throttled

STORAGE_LOGGER = "app.storage"

log = logging.getLogger(STORAGE_LOGGER)
_FAILURES = LogThrottle(60.0)


def log_storage_failure(action: str, exc: BaseException) -> None:
    if isinstance(exc, NotFound):
        log.debug("storage %s: object not found", action)
        return
    log_throttled(log, _FAILURES, f"{action}:{type(exc).__name__}", logging.WARNING, "storage %s failed (%s)",
                  action, type(exc).__name__, exc_info=True)


__all__ = ["log_storage_failure"]
