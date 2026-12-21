"""In-memory request rate limits.

Two limits apply:

* Per client IP, in an ASGI middleware that runs before routing and before the
  request body is read, so floods are rejected cheaply. Requests from the
  student site's server-side relay carry ``X-Relay-Secret``; when it matches
  ``RELAY_SHARED_SECRET``, the student's IP from ``X-Client-IP`` is used and the
  higher relay limit applies (many students share a campus IP). Any other
  request is direct traffic and is keyed by the connecting IP, which uvicorn
  resolves from Caddy's ``X-Forwarded-For``.
* Per signed-in account, applied once the ID token is verified (see
  ``app.auth.dependencies``).

Counters live in each worker process, so with N workers a client can make up
to N times the configured rate. They reset when a worker restarts.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import math
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from app.config import Settings

WINDOW_SECONDS = 60.0
MAX_KEYS = 100_000
EXEMPT_PATHS = frozenset({"/health"})
RELAY_SECRET_HEADER = b"x-relay-secret"
CLIENT_IP_HEADER = b"x-client-ip"
RATE_LIMITED = "rate_limited"


@dataclass
class _Window:
    start: float
    count: int
    previous: int


class SlidingWindowLimiter:
    """Approximate sliding-window counter per key.

    The current fixed window's count is added to the previous window's count,
    weighted by how much of the previous window still overlaps the last
    ``window`` seconds. Memory is bounded: idle keys are pruned, and past
    ``max_keys`` the least recently used key is forgotten (which only ever
    makes the limit more lenient for that key).
    """

    def __init__(
        self,
        *,
        window: float = WINDOW_SECONDS,
        max_keys: int = MAX_KEYS,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._window = window
        self._max_keys = max_keys
        self._clock = clock
        self._lock = Lock()
        self._keys: OrderedDict[str, _Window] = OrderedDict()

    def __len__(self) -> int:
        return len(self._keys)

    def hit(self, key: str, limit: int) -> int | None:
        """Count one request for ``key``.

        Returns:
            None if the request is allowed, otherwise the number of seconds
            (at least 1) to wait before retrying. Rejected requests are not
            counted.
        """
        now = self._clock()
        window = self._window
        with self._lock:
            entry = self._keys.get(key)
            if entry is None:
                entry = _Window(start=now, count=0, previous=0)
                self._keys[key] = entry
            else:
                self._keys.move_to_end(key)
                elapsed_windows = int((now - entry.start) // window)
                if elapsed_windows == 1:
                    entry.previous, entry.count = entry.count, 0
                    entry.start += window
                elif elapsed_windows > 1:
                    entry.previous, entry.count = 0, 0
                    entry.start = now
            self._prune(now)

            elapsed = now - entry.start
            weight = max(0.0, 1.0 - elapsed / window)
            if entry.previous * weight + entry.count + 1 <= limit:
                entry.count += 1
                return None
            return self._retry_after(entry, limit, elapsed)

    def _retry_after(self, entry: _Window, limit: int, elapsed: float) -> int:
        window = self._window
        remaining = window - elapsed
        if entry.previous > 0 and entry.count + 1 <= limit:
            # Within this window, once enough of the previous one slides out.
            wait = window * (1.0 - (limit - entry.count - 1) / entry.previous) - elapsed
            if wait < remaining:
                return max(1, math.ceil(wait))
        # In the next window, this window's count becomes the previous one.
        into_next = 0.0
        if entry.count > limit - 1:
            into_next = window * (1.0 - (limit - 1) / entry.count)
        return max(1, math.ceil(remaining + into_next))

    def _prune(self, now: float) -> None:
        # Least recently used keys come first; drop those idle for 2 windows.
        stale_before = now - 2 * self._window
        while self._keys:
            oldest_key = next(iter(self._keys))
            if self._keys[oldest_key].start >= stale_before:
                break
            self._keys.popitem(last=False)
        while len(self._keys) > self._max_keys:
            self._keys.popitem(last=False)


def _header(scope: dict, name: bytes) -> bytes | None:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return value
    return None


def client_key(scope: dict, relay_secret: str | None) -> tuple[str, bool]:
    """Return ``(client IP, is_relay)`` for an ASGI HTTP scope."""
    if relay_secret:
        supplied = _header(scope, RELAY_SECRET_HEADER)
        if supplied is not None and hmac.compare_digest(supplied, relay_secret.encode()):
            raw_ip = _header(scope, CLIENT_IP_HEADER)
            if raw_ip is not None:
                try:
                    return str(ipaddress.ip_address(raw_ip.decode("ascii").strip())), True
                except (UnicodeDecodeError, ValueError):
                    pass
    client = scope.get("client")
    return (client[0] if client else "unknown"), False


async def _send_rate_limited(send, retry_after: int) -> None:
    body = json.dumps({"detail": RATE_LIMITED}).encode()
    await send({
        "type": "http.response.start",
        "status": 429,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"retry-after", str(retry_after).encode()),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class RateLimitMiddleware:
    """Per-IP limit applied before routing and before the body is read."""

    def __init__(self, app, *, settings: Settings, limiter: SlidingWindowLimiter) -> None:
        self.app = app
        self.settings = settings
        self.limiter = limiter

    async def __call__(self, scope, receive, send) -> None:
        settings = self.settings
        if (
            scope["type"] != "http"
            or not settings.rate_limit_enabled
            or scope.get("method") == "OPTIONS"
            or scope.get("path", "").rstrip("/") in EXEMPT_PATHS
        ):
            await self.app(scope, receive, send)
            return

        ip, is_relay = client_key(scope, settings.relay_shared_secret)
        if is_relay:
            key, limit = f"relay:{ip}", settings.rate_limit_relay_ip_per_minute
        else:
            key, limit = f"direct:{ip}", settings.rate_limit_direct_ip_per_minute
        retry_after = self.limiter.hit(key, limit)
        if retry_after is not None:
            await _send_rate_limited(send, retry_after)
            return
        await self.app(scope, receive, send)
