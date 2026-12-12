"""One shared Redis connection for cache, config and rate limits (Upstash free tier works: rediss://...)."""

from typing import Any


def create_redis_client(url: str) -> Any | None:
    if not url:
        return None
    import redis.asyncio as aioredis

    return aioredis.from_url(url, decode_responses=True, socket_timeout=2.0, socket_connect_timeout=2.0)
