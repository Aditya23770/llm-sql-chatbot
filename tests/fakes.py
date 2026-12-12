"""In-memory test doubles for every port."""

from dataclasses import replace
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT
from app.domain.entities import Column, Completion, DatabaseSchema, GenerationOptions, RuntimeConfig, Table
from app.domain.ports import ConfigRepository, LLMClient, QueryExecutor, SchemaRepository
from app.infrastructure.config.repositories import FileConfigRepository

DEMO_SCHEMA = DatabaseSchema((
    Table("customers", (Column("customer_id", "integer"), Column("name", "text"), Column("location", "text"))),
))


class FakeLLM(LLMClient):
    """Returns `reply` for every call, or each item of a list in turn (gate first, then answer)."""

    def __init__(self, reply: str | list[str]) -> None:
        self.replies = list(reply) if isinstance(reply, list) else None
        self.reply = reply if isinstance(reply, str) else ""
        self.calls: list[tuple[str, str, GenerationOptions]] = []

    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion:
        self.calls.append((system_prompt, user_message, options))
        text = self.replies.pop(0) if self.replies is not None else self.reply
        return Completion(text=text, model="fake-model", input_tokens=10, output_tokens=5)


class FakeSchema(SchemaRepository):
    async def get_schema(self) -> DatabaseSchema:
        return DEMO_SCHEMA


class FakeExecutor(QueryExecutor):
    def __init__(self, columns: list[str] | None = None, rows: list[dict[str, Any]] | None = None) -> None:
        self.columns = columns or ["name"]
        self.rows = rows if rows is not None else [{"name": "Aisha Khan"}]
        self.executed: list[str] = []

    async def fetch(self, sql: str, max_rows: int):
        self.executed.append(sql)
        return self.columns, self.rows[:max_rows]


class _GateSwitch(ConfigRepository):
    def __init__(self, inner: ConfigRepository, gate: bool) -> None:
        self._inner, self._gate = inner, gate

    def __getattr__(self, name: str):  # load_raw and friends come from the wrapped repository
        return getattr(self._inner, name)

    async def get_runtime_config(self) -> RuntimeConfig:
        config = await self._inner.get_runtime_config()
        return replace(config, gate=replace(config.gate, enabled=self._gate))


def default_config(gate: bool = False, name: str = "runtime_config.json") -> ConfigRepository:
    """The bundled config. The gate is off unless asked for, so answer-path tests need one fake reply."""
    return _GateSwitch(FileConfigRepository(Path(PROJECT_ROOT) / "config" / name), gate)
