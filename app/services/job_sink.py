"""Writes the agent's progress, streamed answer and final result to the job store the browser polls."""

import time
from typing import Any

from app.domain.contracts import JobState
from app.infrastructure.jobs.store import JobStore
from app.services.agent import JobSink
from app.services.parsing.answer_blocks import blocks_as_dicts


class JobStoreSink(JobSink):
    """One writer per job. Progress and phase changes save at once; streamed text saves at most every
    `flush_seconds`, so a fast stream doesn't turn into a Redis write per token."""

    def __init__(self, store: JobStore, job_id: str, flush_seconds: float = 0.25) -> None:
        self._store = store
        self._job_id = job_id
        self._flush = flush_seconds
        self._last_save = 0.0
        self._source = ""
        self.state = JobState()

    async def start(self) -> None:
        await self._save()

    async def progress(self, line: str) -> None:
        if not self.state.progress or self.state.progress[-1] != line:
            self.state.progress.append(line)
            await self._save()

    async def set_phase(self, phase: str) -> None:
        if self.state.phase != phase:
            self.state.phase = phase
            await self._save()

    async def stream_source(self, answer_so_far: str) -> None:
        self._source = answer_so_far

    async def stream(self, analysis_so_far: str) -> None:
        self.state.analysis_so_far = analysis_so_far
        if time.monotonic() - self._last_save >= self._flush:
            self.state.blocks_so_far = blocks_as_dicts(self._source) if self._source else []
            await self._save()

    async def finish(self, result: dict[str, Any]) -> None:
        self.state.status, self.state.phase, self.state.result = "done", "done", result
        await self._save()

    async def fail(self, message: str) -> None:
        if self._source:
            self.state.blocks_so_far = blocks_as_dicts(self._source)
        self.state.status, self.state.phase, self.state.error = "error", "done", message
        await self._save()

    async def _save(self) -> None:
        self._last_save = time.monotonic()
        await self._store.save(self._job_id, self.state)
