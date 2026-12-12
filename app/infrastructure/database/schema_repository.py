"""Reads the schema from Postgres itself, so the prompt always matches the real tables."""

import json
import logging
import time
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.exceptions import DatabaseUnavailableError
from app.domain.entities import Column, DatabaseSchema, Table
from app.domain.ports import SchemaRepository

logger = logging.getLogger(__name__)

_COLUMNS_SQL = text(
    """
    SELECT c.table_name, c.column_name, c.data_type, c.is_nullable
    FROM information_schema.columns c
    JOIN information_schema.tables t
      ON t.table_schema = c.table_schema AND t.table_name = c.table_name
    WHERE c.table_schema = :schema AND t.table_type IN ('BASE TABLE', 'VIEW')
    ORDER BY c.table_name, c.ordinal_position
    """
)


class SchemaHints:
    """Optional human-written descriptions and example values, keyed by "table.column"."""

    def __init__(self, hints: dict[str, dict[str, Any]] | None = None) -> None:
        self._hints = hints or {}

    @classmethod
    def from_file(cls, path: Path) -> "SchemaHints":
        if not path.exists():
            return cls()
        entries = json.loads(path.read_text(encoding="utf-8"))
        return cls({f"{e['table']}.{e['column']}": e for e in entries})

    def for_column(self, table: str, column: str) -> tuple[str, tuple[str, ...]]:
        hint = self._hints.get(f"{table}.{column}", {})
        return hint.get("description", ""), tuple(str(v) for v in hint.get("example_values", ()))


class PostgresSchemaRepository(SchemaRepository):
    """Introspects information_schema and caches the result for `ttl_seconds`."""

    def __init__(self, engine: AsyncEngine, schema_name: str, hints: SchemaHints, ttl_seconds: int) -> None:
        self._engine = engine
        self._schema_name = schema_name
        self._hints = hints
        self._ttl = ttl_seconds
        self._cached: DatabaseSchema | None = None
        self._loaded_at = 0.0

    async def get_schema(self) -> DatabaseSchema:
        if self._cached is not None and time.monotonic() - self._loaded_at < self._ttl:
            return self._cached
        self._cached = await self._load()
        self._loaded_at = time.monotonic()
        return self._cached

    async def _load(self) -> DatabaseSchema:
        try:
            async with self._engine.connect() as conn:
                rows = (await conn.execute(_COLUMNS_SQL, {"schema": self._schema_name})).all()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("Could not read the database schema.") from exc

        grouped: dict[str, list[Column]] = {}
        for table_name, column_name, data_type, is_nullable in rows:
            description, examples = self._hints.for_column(table_name, column_name)
            grouped.setdefault(table_name, []).append(
                Column(column_name, data_type, is_nullable == "YES", description, examples)
            )
        schema = DatabaseSchema(tuple(Table(name, tuple(cols)) for name, cols in grouped.items()))
        logger.info("loaded schema: %d tables", len(schema.tables))
        return schema
