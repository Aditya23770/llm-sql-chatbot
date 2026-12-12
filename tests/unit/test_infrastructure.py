import json

import pytest

from app.core.exceptions import RateLimitExceededError
from app.infrastructure.config.repositories import REDIS_CONFIG_KEY, RedisConfigRepository
from app.infrastructure.database.engine import normalize_postgres_url
from app.infrastructure.ratelimit.limiters import MemoryRateLimiter
from tests.fakes import default_config


def test_normalizes_neon_style_urls():
    url = normalize_postgres_url("postgres://u:p@host/db?sslmode=require&channel_binding=require")
    assert url == "postgresql+asyncpg://u:p@host/db?ssl=require"


async def test_memory_rate_limiter_enforces_per_minute_limit():
    limiter = MemoryRateLimiter()
    for _ in range(3):
        await limiter.hit("1.2.3.4", 3, 0, 0)
    with pytest.raises(RateLimitExceededError):
        await limiter.hit("1.2.3.4", 3, 0, 0)
    await limiter.hit("5.6.7.8", 3, 0, 0)  # other clients are unaffected


async def test_global_daily_cap_applies_across_clients():
    limiter = MemoryRateLimiter()
    await limiter.hit("a", 0, 0, 2)
    await limiter.hit("b", 0, 0, 2)
    with pytest.raises(RateLimitExceededError, match="daily limit"):
        await limiter.hit("c", 0, 0, 2)


class FakeRedis:
    def __init__(self, store):
        self.store = store

    async def get(self, key):
        if isinstance(self.store, Exception):
            raise self.store
        return self.store.get(key)


async def test_redis_config_overrides_file_defaults():
    raw = default_config().load_raw()
    raw["prompt"]["version"] = "from-redis"
    repo = RedisConfigRepository(FakeRedis({REDIS_CONFIG_KEY: json.dumps(raw)}), default_config())
    assert (await repo.get_runtime_config()).prompt.version == "from-redis"


async def test_redis_failure_falls_back_to_file():
    repo = RedisConfigRepository(FakeRedis(ConnectionError("down")), default_config())
    assert (await repo.get_runtime_config()).prompt.few_shots
