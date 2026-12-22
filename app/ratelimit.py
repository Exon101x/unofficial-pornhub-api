"""Small in-memory sliding-window rate limiter (per key or per IP)."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit_per_minute: int) -> None:
        self.limit = max(1, limit_per_minute)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, identity: str) -> tuple[bool, int]:
        """Record a hit. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            window = self._hits[identity]
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= self.limit:
                retry_after = max(1, int(window[0] + 60 - now) + 1)
                return False, retry_after
            window.append(now)
            return True, 0
