"""Polling job store for the async query flow.

A job has one writer (the background task running the pipeline) and many readers (the browser polling
GET /api/query/status/{id}), so a plain load/save of a single JSON record is race-free. `memory` suits
one instance; `redis` lets the poller reach a job started on another instance. Jobs expire by TTL.
"""

import json
import logging
import time
from collections import OrderedDict
from typing import Any

from app.domain.contracts import JobState

logger = logging.getLogger(__name__)

_KEY = "sqlchat:job:"


class JobStore:
    async def load(self, job_id: str) -> JobState | None:  # pragma: no cover - interface
        raise NotImplementedError

    async def save(self, job_id: str, state: JobState) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class InMemoryJobStore(JobStore):
    def __init__(self, ttl_seconds: int, max_jobs: int = 500) -> None:
        self._ttl = ttl_seconds
        self._max = max_jobs
        self._items: OrderedDict[str, tuple[float, str]] = OrderedDict()

    async def load(self, job_id: str) -> JobState | None:
        item = self._items.get(job_id)
        if item is None:
            return None
        expires_at, raw = item
        if time.monotonic() > expires_at:
            del self._items[job_id]
            return None
        return JobState.model_validate_json(raw)

    async def save(self, job_id: str, state: JobState) -> None:
        self._items[job_id] = (time.monotonic() + self._ttl, state.model_dump_json())
        self._items.move_to_end(job_id)
        while len(self._items) > self._max:
            self._items.popitem(last=False)


class RedisJobStore(JobStore):
    def __init__(self, redis_client: Any, ttl_seconds: int) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds

    async def load(self, job_id: str) -> JobState | None:
        try:
            raw = await self._redis.get(_KEY + job_id)
        except Exception as exc:
            logger.warning("job read failed: %s", exc.__class__.__name__)
            return None
        return JobState.model_validate_json(raw) if raw else None

    async def save(self, job_id: str, state: JobState) -> None:
        try:
            await self._redis.setex(_KEY + job_id, self._ttl, state.model_dump_json())
        except Exception as exc:
            logger.warning("job write failed: %s", exc.__class__.__name__)


def build_job_store(redis_client: Any | None, ttl_seconds: int) -> JobStore:
    return RedisJobStore(redis_client, ttl_seconds) if redis_client else InMemoryJobStore(ttl_seconds)
