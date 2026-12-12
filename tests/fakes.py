"""In-memory test doubles for every port."""

from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT
from app.domain.entities import Column, Completion, DatabaseSchema, GenerationOptions, Table
from app.domain.ports import LLMClient, QueryExecutor, SchemaRepository
from app.infrastructure.config.repositories import FileConfigRepository

DEMO_SCHEMA = DatabaseSchema((
    Table("customers", (Column("customer_id", "integer"), Column("name", "text"), Column("location", "text"))),
))


class FakeLLM(LLMClient):
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str, GenerationOptions]] = []

    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion:
        self.calls.append((system_prompt, user_message, options))
        return Completion(text=self.reply, model="fake-model", input_tokens=10, output_tokens=5)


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


def default_config() -> FileConfigRepository:
    return FileConfigRepository(Path(PROJECT_ROOT) / "config" / "runtime_config.json")
