from __future__ import annotations

import logging
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any

SUPPRESSED_SUFFIX = " (%d similar message(s) suppressed)"

_throttles: weakref.WeakSet[LogThrottle] = weakref.WeakSet()


class LogThrottle:
    def __init__(self, interval_sec: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.interval = max(0.0, float(interval_sec))
        self._clock = clock
        self._lock = threading.Lock()
        self._state: dict[str, tuple[float, int]] = {}
        _throttles.add(self)

    def allow(self, key: str) -> tuple[bool, int]:
        now = self._clock()
        with self._lock:
            last = self._state.get(key)
            if last is None or now - last[0] >= self.interval:
                self._state[key] = (now, 0)
                return True, last[1] if last is not None else 0
            self._state[key] = (last[0], last[1] + 1)
            return False, last[1] + 1

    def reset(self) -> None:
        with self._lock:
            self._state.clear()


def reset_log_throttles() -> None:
    for throttle in list(_throttles):
        throttle.reset()


def log_throttled(
    logger: logging.Logger | logging.LoggerAdapter[Any],
    throttle: LogThrottle,
    key: str,
    level: int,
    msg: str,
    *args: object,
    exc_info: bool = False,
) -> bool:
    allowed, suppressed = throttle.allow(key)
    if not allowed:
        logger.debug(msg, *args)
        return False
    if suppressed:
        logger.log(level, msg + SUPPRESSED_SUFFIX, *args, suppressed, exc_info=exc_info)
    else:
        logger.log(level, msg, *args, exc_info=exc_info)
    return True


__all__ = ["LogThrottle", "log_throttled", "reset_log_throttles"]
