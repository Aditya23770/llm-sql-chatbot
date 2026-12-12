import pytest

from app.core.exceptions import SQLGenerationError, UnsafeSQLError
from app.services.guardrails.sql_guard import SQLGuard

guard = SQLGuard(max_rows=100)


def test_extracts_sql_from_tags_and_ignores_thinking():
    raw = "<thinking>Maybe SELECT * FROM wrong;</thinking>\n<sql>\nSELECT name FROM customers;\n</sql>"
    assert guard.sanitize(raw) == "SELECT name FROM customers LIMIT 100"


def test_extracts_from_markdown_fence():
    assert guard.sanitize("```sql\nSELECT 1;\n```") == "SELECT 1 LIMIT 100"


def test_keeps_smaller_limit_and_caps_bigger_one():
    assert guard.sanitize("SELECT * FROM t LIMIT 5;").endswith("LIMIT 5")
    assert guard.sanitize("SELECT * FROM t LIMIT 5000;").endswith("LIMIT 100")


def test_allows_cte_queries():
    assert guard.sanitize("WITH x AS (SELECT 1 AS a) SELECT a FROM x;").startswith("WITH x AS")


@pytest.mark.parametrize("sql", [
    "DELETE FROM customers;",
    "UPDATE customers SET name = 'x';",
    "DROP TABLE customers;",
    "SELECT 1; DROP TABLE customers;",
    "WITH d AS (DELETE FROM customers RETURNING *) SELECT * FROM d;",
    "SELECT * INTO backup FROM customers;",
])
def test_rejects_writes_and_stacked_statements(sql):
    with pytest.raises((UnsafeSQLError, SQLGenerationError)):
        guard.sanitize(sql)


def test_rejects_text_without_sql():
    with pytest.raises(SQLGenerationError):
        guard.sanitize("I cannot answer that.")


def test_follow_up_suggestions_never_reach_the_query():
    # Regression: an unterminated <sql> block used to swallow the <suggestions> text that follows it.
    raw = "<sql>\nSELECT name FROM customers;\n<suggestions>\nDROP TABLE customers?\n</suggestions>"
    assert guard.sanitize(raw) == "SELECT name FROM customers LIMIT 100"
    closed = "<sql>SELECT 1;</sql>\n<suggestions>\nWhich city has most customers?\n</suggestions>"
    assert guard.sanitize(closed) == "SELECT 1 LIMIT 100"
