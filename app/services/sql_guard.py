"""Turns raw model output into one safe, read-only SELECT statement."""

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.core.exceptions import SQLGenerationError, UnsafeSQLError

_SQL_TAG = re.compile(r"<sql>(.*?)(?:</sql>|$)", re.DOTALL | re.IGNORECASE)
_THINKING = re.compile(r"<thinking>.*?(?:</thinking>|$)", re.DOTALL | re.IGNORECASE)
_SUGGESTIONS = re.compile(r"<suggestions>.*?(?:</suggestions>|$)", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_SQL_START = re.compile(
    r"\b(WITH|SELECT|INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|COPY)\b", re.IGNORECASE
)

# Any of these nodes anywhere in the tree means the statement can change data or schema.
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    node
    for node in (
        getattr(exp, name, None)
        for name in (
            "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "TruncateTable",
            "Command", "Grant", "Revoke", "Copy", "Into", "Set", "Transaction", "Commit", "Rollback",
        )
    )
    if node is not None
)


class SQLGuard:
    """Extracts SQL from LLM text, validates it is a single read-only query and caps its row count."""

    def __init__(self, max_rows: int, dialect: str = "postgres") -> None:
        self._max_rows = max_rows
        self._dialect = dialect

    def sanitize(self, raw_output: str) -> str:
        candidate = self._extract(raw_output)
        statement = self._parse_single(candidate)
        self._assert_read_only(statement)
        return self._apply_limit(statement).sql(dialect=self._dialect)

    @staticmethod
    def _extract(raw_output: str) -> str:
        text = _SUGGESTIONS.sub("", raw_output).strip()  # follow-ups are never part of the query
        tagged = _SQL_TAG.search(text)
        # Never mistake reasoning text for the answer.
        text = tagged.group(1).strip() if tagged else _THINKING.sub("", text).strip()
        fenced = _FENCE.search(text)
        if fenced:
            text = fenced.group(1).strip()
        start = _SQL_START.search(text)
        if not start:
            raise SQLGenerationError("The model did not return a SQL query.")
        return text[start.start():].strip()

    def _parse_single(self, sql: str) -> exp.Expression:
        try:
            statements = [s for s in sqlglot.parse(sql, dialect=self._dialect) if s is not None]
        except ParseError as exc:
            raise SQLGenerationError(f"The model returned SQL that does not parse: {exc}") from exc
        if len(statements) != 1:
            raise UnsafeSQLError("Only a single SQL statement is allowed.")
        return statements[0]

    @staticmethod
    def _assert_read_only(statement: exp.Expression) -> None:
        if not isinstance(statement, exp.Query):
            raise UnsafeSQLError("Only SELECT queries are allowed.")
        if any(isinstance(node, _FORBIDDEN_NODES) for node in statement.walk()):
            raise UnsafeSQLError("The query tries to modify data or schema.")

    def _apply_limit(self, statement: exp.Expression) -> exp.Expression:
        limit = statement.args.get("limit")
        if limit is not None:
            current = limit.expression
            if isinstance(current, exp.Literal) and current.is_int and int(current.this) <= self._max_rows:
                return statement
        return statement.limit(self._max_rows, copy=True)
