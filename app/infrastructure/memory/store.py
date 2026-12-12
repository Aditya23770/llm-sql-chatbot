"""Per-session conversation memory: a sliding window of recent exchanges.

`memory` suits one instance; `redis` shares across instances and expires idle sessions by TTL. Memory
only ever improves an answer (it resolves follow-ups), so every operation degrades to "no memory"
rather than failing the request. It never stores raw result rows - only the question, the SQL and the
short analysis - to keep the context small and avoid holding data in Redis.
"""

import json
import logging
import time
from collections import OrderedDict
from typing import Any

from app.domain.contracts import MemoryTurn
from app.domain.ports import ConversationMemory

logger = logging.getLogger(__name__)

_KEY = "sqlchat:memory:"


class NullConversationMemory(ConversationMemory):
    async def recent(self, session_id: str, limit: int) -> list[MemoryTurn]:
        return []

    async def append(self, session_id: str, turn: MemoryTurn, window: int) -> None:
        return None


class InMemoryConversationMemory(ConversationMemory):
    def __init__(self, ttl_seconds: int, max_sessions: int = 1000) -> None:
        self._ttl = ttl_seconds
        self._max = max_sessions
        self._items: OrderedDict[str, tuple[float, list[MemoryTurn]]] = OrderedDict()

    def _live(self, session_id: str) -> list[MemoryTurn] | None:
        item = self._items.get(session_id)
        if item is None:
            return None
        expires_at, turns = item
        if time.monotonic() > expires_at:
            del self._items[session_id]
            return None
        return turns

    async def recent(self, session_id: str, limit: int) -> list[MemoryTurn]:
        if not session_id or limit <= 0:
            return []
        turns = self._live(session_id) or []
        return turns[-limit:]

    async def append(self, session_id: str, turn: MemoryTurn, window: int) -> None:
        if not session_id:
            return
        turns = (self._live(session_id) or [])[:]
        turns.append(turn)
        self._items[session_id] = (time.monotonic() + self._ttl, turns[-window:])
        self._items.move_to_end(session_id)
        while len(self._items) > self._max:
            self._items.popitem(last=False)


class RedisConversationMemory(ConversationMemory):
    def __init__(self, redis_client: Any, ttl_seconds: int) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds

    async def _load(self, session_id: str) -> list[MemoryTurn]:
        try:
            raw = await self._redis.get(_KEY + session_id)
        except Exception as exc:  # memory is an enhancement; never break the request
            logger.warning("memory read failed: %s", exc.__class__.__name__)
            return []
        if not raw:
            return []
        try:
            return [MemoryTurn.model_validate(t) for t in json.loads(raw)]
        except (ValueError, TypeError):
            return []

    async def recent(self, session_id: str, limit: int) -> list[MemoryTurn]:
        if not session_id or limit <= 0:
            return []
        return (await self._load(session_id))[-limit:]

    async def append(self, session_id: str, turn: MemoryTurn, window: int) -> None:
        if not session_id:
            return
        turns = (await self._load(session_id)) + [turn]
        payload = json.dumps([t.model_dump() for t in turns[-window:]])
        try:
            await self._redis.setex(_KEY + session_id, self._ttl, payload)
        except Exception as exc:
            logger.warning("memory write failed: %s", exc.__class__.__name__)


def build_memory(redis_client: Any | None, ttl_seconds: int) -> ConversationMemory:
    return RedisConversationMemory(redis_client, ttl_seconds) if redis_client else \
        InMemoryConversationMemory(ttl_seconds)
