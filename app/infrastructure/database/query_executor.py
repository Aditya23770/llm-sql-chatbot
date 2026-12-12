import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.exceptions import DatabaseUnavailableError, QueryExecutionError
from app.domain.ports import QueryExecutor


class PostgresQueryExecutor(QueryExecutor):
    """Runs generated SQL inside a READ ONLY transaction with a statement timeout (defence in depth)."""

    def __init__(self, engine: AsyncEngine, statement_timeout_ms: int) -> None:
        self._engine = engine
        self._timeout_ms = int(statement_timeout_ms)

    async def fetch(self, sql: str, max_rows: int) -> tuple[list[str], list[dict[str, Any]]]:
        try:
            async with self._engine.connect() as conn:
                async with conn.begin():
                    await conn.execute(text("SET TRANSACTION READ ONLY"))
                    await conn.execute(text(f"SET LOCAL statement_timeout = {self._timeout_ms}"))
                    result = await conn.execute(text(sql))
                    columns = list(result.keys())
                    rows = [{k: _jsonable(v) for k, v in row.items()} for row in result.mappings().fetchmany(max_rows)]
                    await conn.rollback()
        except OperationalError as exc:
            raise DatabaseUnavailableError("The database could not be reached.") from exc
        except (DBAPIError, SQLAlchemyError) as exc:
            message = str(getattr(exc, "orig", exc)).splitlines()[0]
            raise QueryExecutionError(f"The database rejected the query: {message}") from exc
        return columns, rows

    async def aclose(self) -> None:
        await self._engine.dispose()


def _jsonable(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return "<binary>"
    return value
