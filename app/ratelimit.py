"""Small in-memory sliding-window rate limiter (per key or per IP).

Identity is the client IP as seen by the server (or a hash of the API
key). ``X-Forwarded-For`` is deliberately ignored: trusting it without
a known proxy would let clients spoof identities. Behind a reverse
proxy, unauthenticated clients therefore share the proxy's IP bucket —
set ``API_KEY`` there so limiting is per key instead.
"""
from __future__ import annotations

import threading
import time
from collections import deque

# Sweep expired identities once the table grows past this, so memory
# stays bounded no matter how many distinct IPs show up.
_SWEEP_THRESHOLD = 1024


class RateLimiter:
    def __init__(self, limit_per_minute: int) -> None:
        self.limit = max(1, limit_per_minute)
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _sweep(self, now: float) -> None:
        expired = [
            identity
            for identity, window in self._hits.items()
            if not window or window[-1] <= now - 60
        ]
        for identity in expired:
            del self._hits[identity]

    def allow(self, identity: str) -> tuple[bool, int]:
        """Record a hit. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > _SWEEP_THRESHOLD:
                self._sweep(now)
            window = self._hits.setdefault(identity, deque())
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= self.limit:
                retry_after = max(1, int(window[0] + 60 - now) + 1)
                return False, retry_after
            window.append(now)
            return True, 0
