"""Result caches. `memory` suits one serverless instance; `redis` (e.g. Upstash) shares across instances."""

import json
import logging
import time
from collections import OrderedDict
from typing import Any

from app.domain.ports import Cache

logger = logging.getLogger(__name__)


class NullCache(Cache):
    async def get(self, key: str) -> dict[str, Any] | None:
        return None

    async def set(self, key: str, value: dict[str, Any]) -> None:
        return None


class MemoryCache(Cache):
    """Bounded LRU cache with a TTL. Lost when the instance stops, which is fine for a cache."""

    def __init__(self, ttl_seconds: int, max_entries: int = 512) -> None:
        self._ttl = ttl_seconds
        self._max = max_entries
        self._items: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()

    async def get(self, key: str) -> dict[str, Any] | None:
        item = self._items.get(key)
        if item is None:
            return None
        expires_at, value = item
        if time.monotonic() > expires_at:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    async def set(self, key: str, value: dict[str, Any]) -> None:
        self._items[key] = (time.monotonic() + self._ttl, value)
        self._items.move_to_end(key)
        while len(self._items) > self._max:
            self._items.popitem(last=False)


class RedisCache(Cache):
    """Redis-backed cache that degrades to a miss instead of failing the request."""

    def __init__(self, redis_client: Any, ttl_seconds: int) -> None:
        self._client = redis_client
        self._ttl = ttl_seconds

    async def get(self, key: str) -> dict[str, Any] | None:
        try:
            raw = await self._client.get(key)
        except Exception as exc:  # cache must never break a query
            logger.warning("redis get failed: %s", exc)
            return None
        return json.loads(raw) if raw else None

    async def set(self, key: str, value: dict[str, Any]) -> None:
        try:
            await self._client.setex(key, self._ttl, json.dumps(value))
        except Exception as exc:
            logger.warning("redis set failed: %s", exc)



def build_cache(backend: str, ttl_seconds: int, redis_client: Any | None = None) -> Cache:
    """`auto` uses Redis when a client exists, else memory. `none` disables caching."""
    backend = backend.lower().strip()
    if backend == "none":
        return NullCache()
    if backend in ("redis", "auto") and redis_client is not None:
        return RedisCache(redis_client, ttl_seconds)
    if backend == "redis":
        logger.warning("CACHE_BACKEND=redis but REDIS_URL is empty; using in-memory cache")
    return MemoryCache(ttl_seconds)
