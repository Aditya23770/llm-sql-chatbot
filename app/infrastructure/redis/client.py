"""One shared Redis connection for cache, config, memory, jobs and rate limits (Upstash free tier: rediss://...)."""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_URL = re.compile(r"rediss?://\S+")


def normalize_redis_url(raw: str) -> str:
    """Accept what people actually paste: surrounding quotes or spaces, or Upstash's whole
    `redis-cli --tls -u redis://...` line. Returns "" when no Redis URL can be found."""
    text = raw.strip().strip("'\"").strip()
    if text.startswith(("redis://", "rediss://", "unix://")):
        return text
    match = _URL.search(text)
    if not match:
        return ""
    url = match.group(0).strip("'\"")
    if "--tls" in text and url.startswith("redis://"):
        url = "rediss://" + url[len("redis://"):]
    return url


def create_redis_client(url: str) -> Any | None:
    """A bad REDIS_URL must not take the whole app down: log it (never the value) and run without Redis."""
    if not url:
        return None
    import redis.asyncio as aioredis

    cleaned = normalize_redis_url(url)
    if not cleaned:
        logger.error("REDIS_URL is set but is not a redis:// or rediss:// URL; running without Redis")
        return None
    try:
        return aioredis.from_url(cleaned, decode_responses=True, socket_timeout=2.0, socket_connect_timeout=2.0)
    except ValueError:
        logger.error("REDIS_URL could not be parsed; running without Redis")
        return None
