"""Deterministic, config-driven validation of generated SQL against the schema rules.

Runs AFTER SQLGuard (which already proved the statement is a single read-only query) and BEFORE
execution. It parses the SQL with sqlglot and strictly checks every reference that resolves to a real
BASE table/column:

  * unknown_table     - a FROM/JOIN names a table that is not in the schema (and is not a CTE);
  * unknown_column    - a qualified column, or an unqualified column that exists in none of the
                        queried base tables, does not exist;
  * type_mismatch     - a literal is compared to a column of an incompatible kind that Postgres
                        could not implicitly cast (e.g. an integer column against the text 'tuesday');
  * not_allowed_value - an equality/IN against an enum column uses a value outside allowed_values
                        (case-sensitive, like the data);
  * out_of_range      - a numeric literal (=, IN, BETWEEN) falls outside a column's [min, max].

Validation is strict on everything it CAN attribute to a base column. What it deliberately skips are
names that are not base columns at all - CTE outputs, sub-query columns, window/computed values and
SELECT aliases - because those are valid SQL the schema says nothing about; flagging them would be a
wrong rejection, not strictness. It never raises: an internal error degrades to "passed".
"""

from __future__ import annotations

import logging
from pathlib import Path

import sqlglot
from sqlglot import exp

from app.domain.contracts import ColumnRule, RuleCheckResult, RuleViolation, SchemaRules

logger = logging.getLogger(__name__)

_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)
# Strings Postgres accepts as a boolean literal, so `bool_col = 'yes'` is valid rather than a type error.
_BOOLISH = {"t", "true", "y", "yes", "1", "on", "f", "false", "n", "no", "0", "off"}


class SqlRuleEngine:
    def __init__(self, rules: SchemaRules, dialect: str = "postgres") -> None:
        self._rules = rules
        self._dialect = dialect

    @classmethod
    def from_file(cls, path: Path, dialect: str = "postgres") -> "SqlRuleEngine":
        return cls(SchemaRules.from_file(path), dialect)

    def check(self, sql: str) -> RuleCheckResult:
        try:
            return self._check(sql)
        except Exception as exc:  # never block a query because the engine tripped over something
            logger.warning("rule engine error (%s); passing the query", exc.__class__.__name__)
            return RuleCheckResult.passed()

    # ----------------------------------------------------------------------------------------------

    def _columns(self, table: str) -> dict[str, ColumnRule]:
        return self._rules.tables[table].columns

    def _check(self, sql: str) -> RuleCheckResult:
        expr = sqlglot.parse_one(sql, read=self._dialect)
        schema_tables = set(self._rules.tables)  # already lower-case (from the DB)

        # Postgres folds unquoted identifiers to lower case; we compare case-insensitively throughout.
        cte_names = {_low(c.alias) for c in expr.find_all(exp.CTE) if c.alias}
        derived_aliases = {_low(s.alias) for s in expr.find_all(exp.Subquery) if s.alias}
        output_aliases = {_low(a.alias) for a in expr.find_all(exp.Alias) if a.alias}
        has_derived = bool(cte_names or derived_aliases)

        alias_to_base: dict[str, str] = {}
        base_tables: list[str] = []
        violations: list[RuleViolation] = []
        for table in expr.find_all(exp.Table):
            name = _low(table.name)
            if name in cte_names:
                continue
            if name in schema_tables:
                alias_to_base[_low(table.alias) or name] = name
                base_tables.append(name)
            elif not table.db and not table.catalog and name not in derived_aliases:
                violations.append(RuleViolation(
                    code="unknown_table",
                    message=f"table '{table.name}' does not exist in the schema.",
                ))

        single_base = base_tables[0] if len(base_tables) == 1 else None

        # 1) Column existence (strict).
        for col in expr.find_all(exp.Column):
            name = _low(col.name)
            qualifier = _low(col.table)
            if qualifier:
                table = alias_to_base.get(qualifier)
                if table and name not in self._columns(table):
                    violations.append(RuleViolation(
                        code="unknown_column",
                        message=f"column '{col.name}' does not exist in table '{table}'.",
                    ))
            elif name in output_aliases or has_derived:
                continue  # derived/aliased names are not base columns
            elif base_tables and not any(name in self._columns(t) for t in base_tables):
                where = f"table '{single_base}'" if single_base else "any of the queried tables"
                violations.append(RuleViolation(
                    code="unknown_column",
                    message=f"column '{col.name}' does not exist in {where}.",
                ))

        # 2) Value constraints (type / allowed_values / range) on predicates against base columns.
        #    Value checks attribute a column to a single table, so they only run when there is exactly
        #    one base table and no derived scopes (otherwise we cannot be sure which table a column is).
        unambiguous = single_base is not None and not has_derived
        self._check_predicates(expr, alias_to_base, single_base, unambiguous, output_aliases, violations)

        return RuleCheckResult(ok=not violations, violations=violations)

    def _resolve(self, col: exp.Column, alias_to_base: dict[str, str], single_base: str | None,
                 unambiguous: bool, output_aliases: set[str]) -> ColumnRule | None:
        name = _low(col.name)
        qualifier = _low(col.table)
        if qualifier:
            table = alias_to_base.get(qualifier)
            return self._rules.column(table, name) if table else None
        if unambiguous and name not in output_aliases:
            return self._rules.column(single_base, name)
        return None

    def _check_predicates(self, expr: exp.Expression, alias_to_base: dict[str, str],
                          single_base: str | None, unambiguous: bool, output_aliases: set[str],
                          violations: list[RuleViolation]) -> None:
        def resolve(node: exp.Expression) -> tuple[exp.Column, ColumnRule] | None:
            if isinstance(node, exp.Column):
                rule = self._resolve(node, alias_to_base, single_base, unambiguous, output_aliases)
                if rule is not None:
                    return node, rule
            return None

        # Binary comparisons: for each side that is a base column, check the OTHER side's literal.
        for node in expr.find_all(*_COMPARISONS):
            allow = isinstance(node, exp.EQ)  # allowed_values/range only make sense for equality
            for side, other in ((node.left, node.right), (node.right, node.left)):
                resolved = resolve(side)
                if resolved is not None:
                    col, rule = resolved
                    self._check_literal(rule, col, other, violations, check_allowed=allow, check_range=allow)

        for node in expr.find_all(exp.In):
            if node.args.get("query") is not None:
                continue  # IN (subquery): nothing to validate as a literal
            resolved = resolve(node.this)
            if resolved is None:
                continue
            col, rule = resolved
            for value in node.expressions:
                self._check_literal(rule, col, value, violations, check_allowed=True, check_range=True)

        for node in expr.find_all(exp.Between):
            resolved = resolve(node.this)
            if resolved is None:
                continue
            col, rule = resolved
            for bound in (node.args.get("low"), node.args.get("high")):
                if bound is not None:
                    self._check_literal(rule, col, bound, violations, check_allowed=False, check_range=True)

    def _check_literal(self, rule: ColumnRule, col: exp.Column, node: exp.Expression,
                       violations: list[RuleViolation], check_allowed: bool, check_range: bool) -> None:
        kind, value = _literal(node)
        if kind in ("other", "null"):
            return
        ref = _ref(col)

        type_bad = _type_mismatch(rule.kind, kind, value)
        if type_bad:
            violations.append(RuleViolation(
                code="type_mismatch",
                message=f"{ref} is {rule.data_type}; comparing it to {type_bad} will not work.",
            ))
            return  # a type mismatch makes the allowed/range checks meaningless

        if check_allowed and rule.allowed_values is not None and not _in_allowed(value, rule.allowed_values):
            allowed = ", ".join(map(str, rule.allowed_values))
            violations.append(RuleViolation(
                code="not_allowed_value",
                message=f"{ref} only takes one of: {allowed} (got {value!r}).",
            ))

        if check_range and kind == "number" and (rule.min is not None or rule.max is not None):
            lo = rule.min if rule.min is not None else float("-inf")
            hi = rule.max if rule.max is not None else float("inf")
            if not (lo <= value <= hi):
                violations.append(RuleViolation(
                    code="out_of_range",
                    message=f"{ref} must be between {rule.min} and {rule.max} (got {value}).",
                ))


def _low(value: str) -> str:
    return value.lower() if value else ""


def _ref(col: exp.Column) -> str:
    return f"{col.table}.{col.name}" if col.table else f"column '{col.name}'"


def _in_allowed(value: object, allowed: list) -> bool:
    if value in allowed:
        return True
    # Match booleans written as strings/ints against boolean allowed-sets, and vice versa.
    return str(value) in {str(a) for a in allowed}


def _literal(node: exp.Expression) -> tuple[str, object]:
    """Classify a node as number / string / boolean / null / other and return its python value."""
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal) and not node.this.is_string:
        kind, value = _literal(node.this)
        return ("number", -value) if kind == "number" else ("other", None)
    if isinstance(node, exp.Null):
        return "null", None
    if isinstance(node, exp.Boolean):
        return "boolean", bool(node.this)
    if isinstance(node, exp.Literal):
        if node.is_string:
            return "string", node.this
        try:
            text = str(node.this)
            return "number", int(text) if "." not in text else float(text)
        except (TypeError, ValueError):
            return "other", None
    return "other", None


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except (TypeError, ValueError):
        return False


def _type_mismatch(kind: str, lit_kind: str, value: object) -> str | None:
    """Describe the literal if it is incompatible with the column kind (and Postgres could not cast it)."""
    if kind == "numeric":
        if lit_kind == "string" and not _is_number(str(value)):
            return f"the text {value!r}"  # '5' would cast fine; 'tuesday' would not
        if lit_kind == "boolean":
            return "a boolean"
    elif kind == "text":
        if lit_kind == "number":
            return f"the number {value}"  # Postgres has no implicit number->text equality
    elif kind == "boolean":
        if lit_kind == "string" and str(value).lower() not in _BOOLISH:
            return f"{value!r}"
        if lit_kind == "number" and value not in (0, 1):
            return str(value)
    # date / time / timestamp / other: string literals are usually valid, so do not type-check.
    return None
