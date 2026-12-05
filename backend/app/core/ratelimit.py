"""In-memory sliding-window rate limiting (ARCHITECTURE §2.14).

``rate_limit(bucket, per_min, key)`` returns a FastAPI dependency that raises 429 ``rate_limited`` (with a
``Retry-After`` header) when the caller exceeded *per_min* requests during the last 60 seconds::

    @router.post("/auth/login", dependencies=[Depends(rate_limit("login", lambda: get_settings().RATE_LIMIT_LOGIN_PER_MIN, client_ip))])

State is per process. With several API processes behind a load balancer each process enforces its own
window (effective limit × processes); use a shared store (e.g. Redis) for strict global limits.
Behind Cloudflare set ``TRUSTED_PROXY_IPS`` to the address range of the proxy that connects to uvicorn
(the tunnel connector): the client address then comes from ``CF-Connecting-IP`` (see
:func:`app.core.proxy.resolve_client_ip`). Behind another reverse proxy run uvicorn with
``--proxy-headers --forwarded-allow-ips=<proxy>`` so that ``request.client.host`` is the real client.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import Request

from app.core.errors import RateLimited
from app.core.proxy import resolve_client_ip

PerMin = int | Callable[[], int]


class RateLimiter:
    """Thread-safe sliding-window counter keyed by an arbitrary string."""

    def __init__(self, window_sec: float = 60.0, *, max_keys: int = 100_000) -> None:
        self.window = float(window_sec)
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._ops = 0

    def hit(self, key: str, limit: int, *, now: float | None = None) -> tuple[bool, int]:
        """Record a request for *key*. Returns ``(allowed, retry_after_seconds)``.

        Rejected requests are not recorded, so a client that waits ``retry_after`` gets through.
        """
        current = time.monotonic() if now is None else now
        cutoff = current - self.window
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                if len(self._hits) >= self.max_keys:
                    self._evict(cutoff)
                hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if limit <= 0 or len(hits) >= limit:
                oldest = hits[0] if hits else current
                retry_after = max(1, math.ceil(oldest + self.window - current))
                return False, retry_after
            hits.append(current)
            self._ops += 1
            if self._ops % 1000 == 0:
                self._evict(cutoff)
            return True, 0

    def remaining(self, key: str, limit: int) -> int:
        """Requests left in the current window for *key*."""
        cutoff = time.monotonic() - self.window
        with self._lock:
            hits = self._hits.get(key)
            count = sum(1 for t in hits if t > cutoff) if hits else 0
        return max(0, limit - count)

    def reset(self, key: str | None = None) -> None:
        """Forget one key or everything."""
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)

    def _evict(self, cutoff: float) -> None:
        for k in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
            del self._hits[k]
        if len(self._hits) >= self.max_keys:  # still full: drop the least recently used half
            ordered = sorted(self._hits.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)
            for k, _ in ordered[: len(ordered) // 2]:
                del self._hits[k]


_limiters: dict[str, RateLimiter] = {}
_registry_lock = threading.Lock()


def get_limiter(bucket: str) -> RateLimiter:
    """The process-wide limiter of *bucket* (created on first use)."""
    limiter = _limiters.get(bucket)
    if limiter is None:
        with _registry_lock:
            limiter = _limiters.setdefault(bucket, RateLimiter())
    return limiter


def reset_rate_limits() -> None:
    """Clear every bucket (tests)."""
    with _registry_lock:
        limiters = list(_limiters.values())
    for limiter in limiters:
        limiter.reset()


def client_ip(request: Request) -> str:
    """Client address: ``CF-Connecting-IP`` from a trusted proxy, else the peer (see module docs)."""
    return resolve_client_ip(request)


def check_rate_limit(bucket: str, key: str, per_min: PerMin) -> None:
    """Imperative variant: raise ``RateLimited`` when *key* exceeded *per_min* in *bucket*."""
    limit = per_min() if callable(per_min) else int(per_min)
    allowed, retry_after = get_limiter(bucket).hit(key, int(limit))
    if not allowed:
        raise RateLimited("rate_limited", retry_after=retry_after)


def rate_limit(
    bucket: str, per_min: PerMin, key: Callable[[Request], str] = client_ip
) -> Callable[[Request], None]:
    """Dependency factory: ``Depends(rate_limit("login", 10))``. *per_min* may be a callable (read at request time)."""

    def dependency(request: Request) -> None:
        check_rate_limit(bucket, key(request), per_min)

    dependency.__name__ = f"rate_limit_{bucket.replace('.', '_')}"
    return dependency


__all__ = ["RateLimiter", "check_rate_limit", "client_ip", "get_limiter", "rate_limit", "reset_rate_limits"]
