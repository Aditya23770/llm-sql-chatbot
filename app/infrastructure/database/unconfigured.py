from typing import Any

from app.core.exceptions import DatabaseUnavailableError
from app.domain.entities import DatabaseSchema
from app.domain.ports import QueryExecutor, SchemaRepository

_MESSAGE = "No database is configured. Set DATABASE_URL (or DB_URL)."


class UnconfiguredDatabase(SchemaRepository, QueryExecutor):
    """Null object so the app still boots (and /api/health works) before a database is attached."""

    async def get_schema(self) -> DatabaseSchema:
        raise DatabaseUnavailableError(_MESSAGE)

    async def fetch(self, sql: str, max_rows: int) -> tuple[list[str], list[dict[str, Any]]]:
        raise DatabaseUnavailableError(_MESSAGE)
