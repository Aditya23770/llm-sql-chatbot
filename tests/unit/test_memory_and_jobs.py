"""Unit tests for session memory and the polling job store."""

import pytest

from app.domain.contracts import JobState, MemoryTurn
from app.infrastructure.jobs.store import InMemoryJobStore, RedisJobStore, build_job_store
from app.infrastructure.memory.store import (
    InMemoryConversationMemory,
    RedisConversationMemory,
    build_memory,
)


class FakeRedis:
    def __init__(self, broken: bool = False) -> None:
        self.store: dict[str, str] = {}
        self.broken = broken

    async def get(self, key: str):
        if self.broken:
            raise RuntimeError("redis down")
        return self.store.get(key)

    async def setex(self, key: str, ttl: int, value: str):
        if self.broken:
            raise RuntimeError("redis down")
        self.store[key] = value


def _turn(q: str) -> MemoryTurn:
    return MemoryTurn(question=q, sql=f"SELECT '{q}'", analysis=f"about {q}")


# --- conversation memory ---


async def test_in_memory_keeps_only_the_window():
    mem = InMemoryConversationMemory(ttl_seconds=100)
    for q in ("q1", "q2", "q3", "q4"):
        await mem.append("s1", _turn(q), window=3)
    recent = await mem.recent("s1", limit=3)
    assert [t.question for t in recent] == ["q2", "q3", "q4"]


async def test_in_memory_recent_respects_limit_and_order():
    mem = InMemoryConversationMemory(ttl_seconds=100)
    for q in ("a", "b", "c"):
        await mem.append("s1", _turn(q), window=5)
    assert [t.question for t in await mem.recent("s1", limit=2)] == ["b", "c"]


async def test_in_memory_sessions_are_isolated_and_empty_is_safe():
    mem = InMemoryConversationMemory(ttl_seconds=100)
    await mem.append("s1", _turn("x"), window=3)
    assert await mem.recent("s2", limit=3) == []
    assert await mem.recent("", limit=3) == []


async def test_in_memory_expired_session_returns_nothing(monkeypatch):
    import app.infrastructure.memory.store as store_mod

    clock = {"t": 1000.0}
    monkeypatch.setattr(store_mod.time, "monotonic", lambda: clock["t"])
    mem = InMemoryConversationMemory(ttl_seconds=10)
    await mem.append("s1", _turn("x"), window=3)
    clock["t"] += 11
    assert await mem.recent("s1", limit=3) == []


async def test_redis_memory_roundtrip_and_window():
    mem = RedisConversationMemory(FakeRedis(), ttl_seconds=100)
    for q in ("q1", "q2", "q3", "q4"):
        await mem.append("s1", _turn(q), window=2)
    recent = await mem.recent("s1", limit=3)
    assert [t.question for t in recent] == ["q3", "q4"]
    assert recent[0].sql == "SELECT 'q3'"


async def test_redis_memory_degrades_to_empty_on_error():
    mem = RedisConversationMemory(FakeRedis(broken=True), ttl_seconds=100)
    await mem.append("s1", _turn("x"), window=3)  # must not raise
    assert await mem.recent("s1", limit=3) == []


def test_build_memory_picks_backend():
    assert isinstance(build_memory(None, 100), InMemoryConversationMemory)
    assert isinstance(build_memory(FakeRedis(), 100), RedisConversationMemory)


# --- job store ---


async def test_in_memory_job_roundtrip():
    store = InMemoryJobStore(ttl_seconds=100)
    state = JobState(progress=["Understanding your question"], phase="thinking")
    await store.save("j1", state)
    loaded = await store.load("j1")
    assert loaded is not None and loaded.progress == ["Understanding your question"]
    assert await store.load("missing") is None


async def test_job_phase_and_result_persist():
    store = InMemoryJobStore(ttl_seconds=100)
    done = JobState(status="done", phase="done", analysis_so_far="all of it",
                    result={"columns": ["x"], "rows": []})
    await store.save("j2", done)
    loaded = await store.load("j2")
    assert loaded.status == "done" and loaded.result == {"columns": ["x"], "rows": []}


async def test_redis_job_roundtrip():
    store = RedisJobStore(FakeRedis(), ttl_seconds=100)
    await store.save("j1", JobState(phase="streaming", analysis_so_far="partial"))
    loaded = await store.load("j1")
    assert loaded.phase == "streaming" and loaded.analysis_so_far == "partial"


async def test_redis_job_missing_returns_none():
    assert await RedisJobStore(FakeRedis(), ttl_seconds=100).load("nope") is None


def test_build_job_store_picks_backend():
    assert isinstance(build_job_store(None, 100), InMemoryJobStore)
    assert isinstance(build_job_store(FakeRedis(), 100), RedisJobStore)
