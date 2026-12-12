"""Regression tests for the rate limiter.

The bug these pin down (Dec 12): a visitor asked 5 questions in a minute, waited 5 minutes, refreshed, and
still saw "too many questions, try again in a minute". The real cause was the per-IP DAILY limit, made
worse by three things this suite now guards against:
- the page showed the minute message for every limit (the server's own message is now passed through);
- refused retries were still counted, so retrying while blocked burned the daily and global counts;
- preview and production shared the same Redis keys, so preview tests used up production's limits.

Every behaviour is checked on both limiters: Redis (with an in-memory fake pipeline) and the memory one.
"""

import time
from collections.abc import Callable

import pytest

from app.container import rate_limit_namespace
from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError
from app.infrastructure.ratelimit.limiters import MESSAGES, MemoryRateLimiter, RedisRateLimiter

# 2026-12-12 10:00:00 UTC: a fixed start so minute and day boundaries are predictable.
START = time.mktime(time.strptime("2026-12-12 10:00:00", "%Y-%m-%d %H:%M:%S")) - time.timezone
MINUTE, DAY = 5, 20


class Clock:
    def __init__(self, now: float = START) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakePipeline:
    def __init__(self, store: dict[str, int], fail: bool) -> None:
        self._store, self._fail, self._ops = store, fail, []

    def incr(self, key):
        self._ops.append(("incr", key))

    def decr(self, key):
        self._ops.append(("decr", key))

    def expire(self, key, ttl, nx=False):
        self._ops.append(("expire", key))

    async def execute(self):
        if self._fail and any(op == "decr" for op, _ in self._ops):
            raise ConnectionError("redis went away")
        results = []
        for op, key in self._ops:
            if op == "incr":
                self._store[key] = self._store.get(key, 0) + 1
                results.append(self._store[key])
            elif op == "decr":
                self._store[key] = self._store.get(key, 0) - 1
                results.append(self._store[key])
            else:
                results.append(True)
        return results


class FakeRedis:
    def __init__(self, fail_undo: bool = False) -> None:
        self.store: dict[str, int] = {}
        self.fail_undo = fail_undo

    def pipeline(self, transaction=True):
        return FakePipeline(self.store, self.fail_undo)


def _redis(clock: Clock, namespace: str = ""):
    redis = FakeRedis()
    return RedisRateLimiter(redis, namespace, clock), redis.store


def _memory(clock: Clock, namespace: str = ""):
    limiter = MemoryRateLimiter(namespace, clock)
    return limiter, limiter._counts


FACTORIES: list[Callable] = [_redis, _memory]
ids = ["redis", "memory"]


async def ask(limiter, client="1.2.3.4", minute=MINUTE, day=DAY, global_day=80):
    await limiter.hit(client, minute, day, global_day)


async def refused(limiter, **kwargs) -> str:
    with pytest.raises(RateLimitExceededError) as caught:
        await ask(limiter, **kwargs)
    return str(caught.value)


def _day_count(store, client="1.2.3.4", prefix="rl:") -> int:
    return store.get(f"{prefix}day:{client}:20261212", 0)


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_sixth_question_in_a_minute_gets_the_minute_message(make):
    limiter, _ = make(Clock())
    for _ in range(MINUTE):
        await ask(limiter)
    assert await refused(limiter) == MESSAGES["minute"]


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_minute_limit_lifts_after_waiting(make):
    """The reported scenario: 5 in a minute, then waiting, must let the next question through."""
    clock = Clock()
    limiter, _ = make(clock)
    for _ in range(MINUTE):
        await ask(limiter)
    await refused(limiter)
    clock.advance(5 * 60)
    await ask(limiter)  # no error


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_daily_limit_gets_its_own_message_and_holds_across_minutes(make):
    clock = Clock()
    limiter, _ = make(clock)
    for i in range(DAY):
        if i and i % MINUTE == 0:
            clock.advance(60)
        await ask(limiter)
    clock.advance(60)
    assert await refused(limiter) == MESSAGES["client_day"]
    clock.advance(5 * 60)  # waiting minutes does not lift a daily limit
    assert await refused(limiter) == MESSAGES["client_day"]


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_daily_limit_resets_at_midnight_utc(make):
    clock = Clock()
    limiter, _ = make(clock)
    for i in range(DAY):
        if i and i % MINUTE == 0:
            clock.advance(60)
        await ask(limiter)
    clock.advance(60)
    await refused(limiter)
    clock.now = START + 14 * 3600  # 2026-12-13 00:00 UTC, 5:30 AM IST
    await ask(limiter)


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_refused_retries_are_not_counted(make):
    clock = Clock()
    limiter, store = make(clock)
    for _ in range(MINUTE):
        await ask(limiter)
    for _ in range(10):  # someone keeps pressing send while blocked
        await refused(limiter)
    assert _day_count(store) == MINUTE
    clock.advance(60)
    for _ in range(MINUTE):  # a fresh minute allows a full 5 again
        await ask(limiter)
    assert _day_count(store) == 2 * MINUTE


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_refused_retries_do_not_burn_the_global_cap(make):
    limiter, store = make(Clock())
    for _ in range(MINUTE):
        await ask(limiter, client="a")
    for _ in range(20):
        await refused(limiter, client="a")
    assert store.get("rl:day:global:20261212") == MINUTE
    await ask(limiter, client="b")  # other visitors are unaffected


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_global_cap_applies_across_visitors(make):
    limiter, _ = make(Clock())
    await ask(limiter, client="a", global_day=2)
    await ask(limiter, client="b", global_day=2)
    assert await refused(limiter, client="c", global_day=2) == MESSAGES["global_day"]


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_each_ip_has_its_own_limits(make):
    limiter, _ = make(Clock())
    for _ in range(MINUTE):
        await ask(limiter, client="1.1.1.1")
    await refused(limiter, client="1.1.1.1")
    await ask(limiter, client="2.2.2.2")


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_zero_means_no_limit(make):
    limiter, _ = make(Clock())
    for _ in range(100):
        await ask(limiter, minute=0, day=0, global_day=0)


@pytest.mark.parametrize("make", FACTORIES, ids=ids)
async def test_preview_and_production_do_not_share_counters(make):
    clock = Clock()
    if make is _redis:
        redis = FakeRedis()
        production = RedisRateLimiter(redis, "production", clock)
        preview = RedisRateLimiter(redis, "preview", clock)
        store = redis.store
    else:
        production, preview = MemoryRateLimiter("production", clock), MemoryRateLimiter("preview", clock)
        store = production._counts
    for _ in range(MINUTE):
        await ask(preview)
    await refused(preview)
    await ask(production)  # preview tests leave production untouched
    assert _day_count(store, prefix="rl:production:") == 1


async def test_redis_keys_carry_the_namespace_and_expire():
    redis = FakeRedis()
    await RedisRateLimiter(redis, "production", Clock()).hit("9.9.9.9", 5, 20, 80)
    assert set(redis.store) == {
        f"rl:production:min:9.9.9.9:{int(START // 60)}",
        "rl:production:day:9.9.9.9:20261212",
        "rl:production:day:global:20261212",
    }


async def test_redis_refusal_still_stands_when_the_undo_fails():
    redis = FakeRedis(fail_undo=True)
    limiter = RedisRateLimiter(redis, "", Clock())
    for _ in range(MINUTE):
        await ask(limiter)
    assert await refused(limiter) == MESSAGES["minute"]


def test_namespace_comes_from_vercel_env_and_can_be_overridden(monkeypatch):
    for key in ("RATE_LIMIT_NAMESPACE", "VERCEL_ENV"):
        monkeypatch.delenv(key, raising=False)
    assert rate_limit_namespace(Settings(_env_file=None)) == ""
    monkeypatch.setenv("VERCEL_ENV", "preview")
    assert rate_limit_namespace(Settings(_env_file=None)) == "preview"
    monkeypatch.setenv("RATE_LIMIT_NAMESPACE", " Staging 2!")
    assert rate_limit_namespace(Settings(_env_file=None)) == "staging2"


# ---- Which IP counts as the visitor -------------------------------------------------------------------

class _Req:
    def __init__(self, headers: dict[str, str], host: str | None = "10.0.0.1") -> None:
        self.headers = headers
        self.client = type("C", (), {"host": host})() if host else None


def test_vercel_header_wins_over_the_generic_forwarded_for():
    from app.api.dependencies import resolve_client_ip

    request = _Req({"x-vercel-forwarded-for": "49.36.10.20", "x-forwarded-for": "1.1.1.1, 49.36.10.20"})
    assert resolve_client_ip(request, True) == ("49.36.10.20", "x-vercel-forwarded-for")


def test_first_forwarded_for_entry_is_used_when_it_is_the_only_header():
    from app.api.dependencies import resolve_client_ip

    assert resolve_client_ip(_Req({"x-forwarded-for": "49.36.10.20, 76.76.21.21"}), True)[0] == "49.36.10.20"


def test_two_visitors_get_two_buckets_not_one():
    from app.api.dependencies import resolve_client_ip

    a = resolve_client_ip(_Req({"x-vercel-forwarded-for": "49.36.10.20"}), True)[0]
    b = resolve_client_ip(_Req({"x-vercel-forwarded-for": "103.21.5.9"}), True)[0]
    assert a != b


def test_junk_headers_fall_back_to_the_next_source():
    from app.api.dependencies import resolve_client_ip

    request = _Req({"x-vercel-forwarded-for": "not-an-ip", "x-real-ip": "2405:201:abcd::1"})
    assert resolve_client_ip(request, True) == ("2405:201:abcd::1", "x-real-ip")
    assert resolve_client_ip(_Req({}, host=None), True) == ("unknown", "socket")


def test_proxy_headers_are_ignored_when_not_trusted():
    from app.api.dependencies import resolve_client_ip

    assert resolve_client_ip(_Req({"x-forwarded-for": "49.36.10.20"}), False) == ("10.0.0.1", "socket")


def test_logs_show_only_a_masked_ip():
    from app.api.dependencies import masked_ip

    assert masked_ip("49.36.10.20") == "49.36.x.x"
    assert masked_ip("2405:201:abcd:1::5") == "2405:201::/32"


def test_day_keys_expire_when_their_utc_day_ends():
    from app.infrastructure.ratelimit.limiters import _windows

    ttls = {kind: ttl for _, ttl, kind in _windows("1.2.3.4", START)}  # 10:00 UTC
    assert ttls["minute"] == 120
    assert ttls["client_day"] == ttls["global_day"] == 14 * 3600 + 60


def test_cache_ttl_defaults_to_thirty_minutes(monkeypatch):
    monkeypatch.delenv("CACHE_TTL_SECONDS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.cache_ttl_seconds == settings.memory_ttl_seconds == 1800
