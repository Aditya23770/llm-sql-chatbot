import datetime as dt
import decimal
import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.exceptions import DatabaseUnavailableError, QueryExecutionError
from app.domain.ports import QueryExecutor

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class PostgresQueryExecutor(QueryExecutor):
    """Runs generated SQL inside a READ ONLY transaction with a statement timeout (defence in depth)."""

    def __init__(self, engine: AsyncEngine, statement_timeout_ms: int, schema: str = "public") -> None:
        if not _IDENTIFIER.match(schema):
            raise ValueError(f"Invalid schema name: {schema!r}")
        self._engine = engine
        self._timeout_ms = int(statement_timeout_ms)
        self._schema = schema

    async def fetch(self, sql: str, max_rows: int) -> tuple[list[str], list[dict[str, Any]]]:
        try:
            async with self._engine.connect() as conn, conn.begin():
                await conn.execute(text("SET TRANSACTION READ ONLY"))
                await conn.execute(text(f"SET LOCAL statement_timeout = {self._timeout_ms}"))
                # Unqualified table names in generated SQL resolve to the configured schema.
                await conn.execute(text(f'SET LOCAL search_path TO "{self._schema}"'))
                result = await conn.execute(text(sql))
                columns = list(result.keys())
                rows = [{k: _jsonable(v) for k, v in row.items()} for row in result.mappings().fetchmany(max_rows)]
                await conn.rollback()
        except OSError as exc:
            raise DatabaseUnavailableError("The database could not be reached.") from exc
        except DBAPIError as exc:
            message = str(exc.orig).splitlines()[0] if exc.orig else str(exc)
            if "statement timeout" in message:
                raise QueryExecutionError("The query took too long and was stopped.") from exc
            if exc.connection_invalidated or isinstance(exc.orig, OSError):
                raise DatabaseUnavailableError("The database could not be reached.") from exc
            raise QueryExecutionError(f"The database rejected the query: {message}") from exc
        except SQLAlchemyError as exc:
            raise QueryExecutionError(f"The database rejected the query: {exc}") from exc
        return columns, rows

    async def aclose(self) -> None:
        await self._engine.dispose()


def humanize_duration(value: dt.timedelta) -> str:
    """A Postgres interval as people say it: '2 hours 5 minutes', not 'PT2H5M' or '2:05:00'."""
    total = round(value.total_seconds())
    sign = "minus " if total < 0 else ""
    total = abs(total)
    parts = []
    for name, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        amount, total = divmod(total, size)
        if amount:
            parts.append(f"{amount} {name}{'' if amount == 1 else 's'}")
    if not parts:
        return "0 seconds"
    return sign + " ".join(parts[:2])  # the two largest units are enough to read at a glance


def _jsonable(value: Any) -> Any:
    if isinstance(value, dt.timedelta):
        return humanize_duration(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return "<binary>"
    return value
