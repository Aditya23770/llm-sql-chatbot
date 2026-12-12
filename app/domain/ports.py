"""Interfaces (ports) the services depend on. Infrastructure provides the implementations.

Services only ever see these abstractions, so swapping the model server, the database
or the cache never touches business logic (dependency inversion).
"""

from abc import ABC, abstractmethod
from typing import Any

from app.domain.entities import Completion, DatabaseSchema, GenerationOptions, KnowledgeChunk, RuntimeConfig


class LLMClient(ABC):
    @abstractmethod
    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion: ...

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
