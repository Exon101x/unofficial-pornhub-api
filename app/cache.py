"""Bounded resolve cache with in-flight dedup and negative caching.

Without this, every distinct viewkey added a cache entry forever and
concurrent resolves of the same URL each ran yt-dlp. Entries are
LRU-evicted at ``max_entries``, expire after their TTL, failures are
cached briefly (so repeated bad viewkeys don't each cost a full
extraction), and concurrent resolves of one URL share a single task.
"""
from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable


class ResolveCache:
    def __init__(
        self,
        *,
        ttl_seconds: float,
        max_entries: int,
        negative_ttl_seconds: float,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self.negative_ttl_seconds = negative_ttl_seconds
        # url -> (expires_at, info or exception)
        self._entries: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[str, asyncio.Task] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def _lookup(self, url: str) -> Any | None:
        entry = self._entries.get(url)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            del self._entries[url]
            return None
        self._entries.move_to_end(url)
        return value

    def _store(self, url: str, value: Any, ttl: float) -> None:
        if ttl <= 0 or self.max_entries <= 0:
            return
        self._entries[url] = (time.monotonic() + ttl, value)
        self._entries.move_to_end(url)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    async def get_or_resolve(
        self, url: str, factory: Callable[[], Awaitable[dict[str, Any]]]
    ) -> dict[str, Any]:
        cached = self._lookup(url)
        if isinstance(cached, Exception):
            raise cached
        if cached is not None:
            return cached
        task = self._inflight.get(url)
        if task is None:
            task = asyncio.ensure_future(self._resolve_and_store(url, factory))
            self._inflight[url] = task
        # Shield so one caller disconnecting doesn't cancel the shared
        # extraction for the others.
        return await asyncio.shield(task)

    async def _resolve_and_store(
        self, url: str, factory: Callable[[], Awaitable[dict[str, Any]]]
    ) -> dict[str, Any]:
        try:
            info = await factory()
        except Exception as exc:
            self._store(url, exc, self.negative_ttl_seconds)
            raise
        finally:
            self._inflight.pop(url, None)
        self._store(url, info, self.ttl_seconds)
        return info
