"""Fixed-window rate limits: per client per minute, per client per day, and one global daily cap.

The global daily cap is what keeps a public demo inside a provider's free tier.

Two rules keep the limits fair:
- A refused request is not counted. Only questions that were let through use up a window, so someone who
  keeps retrying while blocked does not push their own daily count (or the global one) further.
- Keys carry a namespace (the deploy environment, e.g. "production" or "preview"), so preview builds that
  share the same Redis never eat into production's limits.
"""

import logging
import time
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from app.core.exceptions import RateLimitExceededError
from app.domain.ports import RateLimiter

logger = logging.getLogger(__name__)

MESSAGES = {
    "minute": "Too many questions in a minute. Please wait a moment.",
    "client_day": "You've reached today's question limit for this demo. Come back tomorrow.",
    "global_day": "The demo has reached its daily limit. Please try again tomorrow (UTC).",
}


def _prefix(namespace: str) -> str:
    return f"rl:{namespace}:" if namespace else "rl:"


def _windows(client_id: str, now: float, namespace: str = "") -> list[tuple[str, int, str]]:
    """(key, ttl seconds, kind) for each window. Minute windows are clock minutes; days are UTC days."""
    minute = int(now // 60)
    day = time.strftime("%Y%m%d", time.gmtime(now))
    # A day key is only needed until its UTC day ends; a minute of slack covers clock skew.
    day_ttl = 86_400 - int(now % 86_400) + 60
    p = _prefix(namespace)
    return [
        (f"{p}min:{client_id}:{minute}", 120, "minute"),
        (f"{p}day:{client_id}:{day}", day_ttl, "client_day"),
        (f"{p}day:global:{day}", day_ttl, "global_day"),
    ]


def _first_exceeded(kinds_counts: list[tuple[str, int]], limits: dict[str, int]) -> str | None:
    """The first window whose count is over its limit (0 = no limit), or None."""
    for kind, count in kinds_counts:
        limit = limits[kind]
        if limit and count > limit:
            return kind
    return None


class RedisRateLimiter(RateLimiter):
    """Atomic INCR + EXPIRE in one pipeline round trip; shared by every serverless instance.

    When a request is refused, the windows are decremented again so the refused request leaves no trace.
    """

    def __init__(self, redis_client: Any, namespace: str = "", clock: Callable[[], float] = time.time) -> None:
        self._redis = redis_client
        self._namespace = namespace
        self._clock = clock

    async def hit(self, client_id: str, minute_limit: int, client_day_limit: int, global_day_limit: int) -> None:
        windows = _windows(client_id, self._clock(), self._namespace)
        pipe = self._redis.pipeline(transaction=True)
        for key, ttl, _ in windows:
            pipe.incr(key)
            pipe.expire(key, ttl, nx=True)
        results = await pipe.execute()
        limits = {"minute": minute_limit, "client_day": client_day_limit, "global_day": global_day_limit}
        counts = [(kind, int(count)) for (_, _, kind), count in zip(windows, results[::2], strict=True)]
        exceeded = _first_exceeded(counts, limits)
        if exceeded is None:
            return
        await self._undo(windows)
        raise RateLimitExceededError(MESSAGES[exceeded])

    async def _undo(self, windows: list[tuple[str, int, str]]) -> None:
        try:
            pipe = self._redis.pipeline(transaction=True)
            for key, _, _ in windows:
                pipe.decr(key)
            await pipe.execute()
        except Exception:  # noqa: BLE001 - the refusal still stands; a missed undo only over-counts once
            logger.warning("rate limit undo failed")


class MemoryRateLimiter(RateLimiter):
    """Per-instance fallback when no Redis is configured (local development). Same rules as Redis."""

    def __init__(self, namespace: str = "", clock: Callable[[], float] = time.time) -> None:
        self._counts: dict[str, int] = defaultdict(int)
        self._namespace = namespace
        self._clock = clock

    async def hit(self, client_id: str, minute_limit: int, client_day_limit: int, global_day_limit: int) -> None:
        limits = {"minute": minute_limit, "client_day": client_day_limit, "global_day": global_day_limit}
        if len(self._counts) > 10_000:
            self._counts.clear()
        windows = _windows(client_id, self._clock(), self._namespace)
        exceeded = _first_exceeded([(kind, self._counts[key] + 1) for key, _, kind in windows], limits)
        if exceeded is not None:
            raise RateLimitExceededError(MESSAGES[exceeded])
        for key, _, _ in windows:
            self._counts[key] += 1
