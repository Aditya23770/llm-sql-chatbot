"""Interfaces (ports) the services depend on. Infrastructure provides the implementations.

Services only ever see these abstractions, so swapping the model server, the database
or the cache never touches business logic (dependency inversion).
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from app.domain.contracts import MemoryTurn
from app.domain.entities import Completion, DatabaseSchema, GenerationOptions, KnowledgeChunk, RuntimeConfig


class LLMClient(ABC):
    @abstractmethod
    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion: ...

    async def complete_messages(self, messages: list[dict[str, str]], options: GenerationOptions,
                                timeout: float | None = None, model: str | None = None) -> Completion:
        """Multi-turn completion. Default adapter so simple doubles only need `complete`."""
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
        return await self.complete(system, user, options)

    async def stream_messages(self, messages: list[dict[str, str]], options: GenerationOptions,
                              timeout: float | None = None, model: str | None = None) -> AsyncIterator[str]:
        """Yield the final answer in pieces. Default yields it whole (non-streaming doubles)."""
        completion = await self.complete_messages(messages, options, timeout, model)
        yield completion.text

    async def health(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class SchemaRepository(ABC):
    @abstractmethod
    async def get_schema(self) -> DatabaseSchema: ...


class QueryExecutor(ABC):
    @abstractmethod
    async def fetch(self, sql: str, max_rows: int) -> tuple[list[str], list[dict[str, Any]]]:
        """Run a read-only query and return (column names, rows)."""

    async def aclose(self) -> None:
        return None


class Cache(ABC):
    @abstractmethod
    async def get(self, key: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def set(self, key: str, value: dict[str, Any]) -> None: ...

    async def aclose(self) -> None:
        return None


class ConfigRepository(ABC):
    """Source of runtime configuration (prompt, generation options, limits)."""

    @abstractmethod
    async def get_runtime_config(self) -> RuntimeConfig: ...


class RateLimiter(ABC):
    @abstractmethod
    async def hit(self, client_id: str, minute_limit: int, client_day_limit: int, global_day_limit: int) -> None:
        """Count one request; raise RateLimitExceededError if any limit is passed. 0 disables a limit."""


class KnowledgeBase(ABC):
    """Project documentation the model can draw on for questions about the app itself (RAG)."""

    @abstractmethod
    async def search(self, question: str, k: int) -> list[KnowledgeChunk]: ...

    async def aclose(self) -> None:
        return None


class ConversationMemory(ABC):
    """Per-session sliding-window memory of recent exchanges. Lives only while the session does."""

    @abstractmethod
    async def recent(self, session_id: str, limit: int) -> list[MemoryTurn]:
        """Most recent turns, oldest first, at most `limit`."""

    @abstractmethod
    async def append(self, session_id: str, turn: MemoryTurn, window: int) -> None:
        """Add a turn and keep only the last `window`."""
