"""Fixed-window rate limits: per client per minute, per client per day, and one global daily cap.

The global daily cap is what keeps a public demo inside a provider's free tier.
"""

import time
from collections import defaultdict
from typing import Any

from app.core.exceptions import RateLimitExceededError
from app.domain.ports import RateLimiter


def _windows(client_id: str, now: float) -> list[tuple[str, int, str]]:
    minute = int(now // 60)
    day = time.strftime("%Y%m%d", time.gmtime(now))
    return [
        (f"rl:min:{client_id}:{minute}", 120, "minute"),
        (f"rl:day:{client_id}:{day}", 172_800, "client_day"),
        (f"rl:day:global:{day}", 172_800, "global_day"),
    ]


def _check(kind: str, count: int, limits: dict[str, int]) -> None:
    limit = limits[kind]
    if limit and count > limit:
        message = {
            "minute": "Too many questions in a minute. Please wait a moment.",
            "client_day": "You've reached today's question limit for this demo. Come back tomorrow.",
            "global_day": "The demo has reached its daily limit. Please try again tomorrow (UTC).",
        }[kind]
        raise RateLimitExceededError(message)


class RedisRateLimiter(RateLimiter):
    """Atomic INCR + EXPIRE in one pipeline round trip; shared by every serverless instance."""

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client

    async def hit(self, client_id: str, minute_limit: int, client_day_limit: int, global_day_limit: int) -> None:
        windows = _windows(client_id, time.time())
        pipe = self._redis.pipeline(transaction=True)
        for key, ttl, _ in windows:
            pipe.incr(key)
            pipe.expire(key, ttl, nx=True)
        results = await pipe.execute()
        limits = {"minute": minute_limit, "client_day": client_day_limit, "global_day": global_day_limit}
        for (_, _, kind), count in zip(windows, results[::2], strict=True):
            _check(kind, int(count), limits)


class MemoryRateLimiter(RateLimiter):
    """Per-instance fallback when no Redis is configured (local development)."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = defaultdict(int)

    async def hit(self, client_id: str, minute_limit: int, client_day_limit: int, global_day_limit: int) -> None:
        limits = {"minute": minute_limit, "client_day": client_day_limit, "global_day": global_day_limit}
        if len(self._counts) > 10_000:
            self._counts.clear()
        for key, _, kind in _windows(client_id, time.time()):
            self._counts[key] += 1
            _check(kind, self._counts[key], limits)
