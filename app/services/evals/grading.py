"""Grades an agent answer against a reference result. Shared by the eval endpoint and the eval script."""

import re
from typing import Any

from app.services.presentation import present_table, present_value


def normalize_rows(rows: list[dict]) -> list[tuple]:
    def norm(value: Any) -> Any:
        value = present_value(value)  # answers show dates and codes as words, so compare in that form
        if isinstance(value, bool) or value is None:
            return value
        try:
            return round(float(str(value)), 2)
        except ValueError:
            return str(value).strip().lower()

    if rows:  # answers show spans like avg_wait_minutes as words, so the reference is shown the same way
        rows = present_table(list(rows[0].keys()), rows)[1]
    return sorted((tuple(sorted((norm(v) for v in row.values()), key=repr)) for row in rows), key=repr)


def rows_match(expected: list[tuple], actual: list[tuple]) -> bool:
    """Exact match, or every expected value is in the matching answer row (extra helpful columns are fine)."""
    if expected == actual:
        return True
    if not expected or len(expected) != len(actual):
        return False
    # Extra columns change how rows sort, so pair each expected row with any unused answer row that holds it.
    unused = [set(a) for a in actual]
    for row in expected:
        match = next((i for i, a in enumerate(unused) if set(row) <= a), None)
        if match is None:
            return False
        unused.pop(match)
    return True


def number_in_text(value: float, text: str) -> bool:
    found = {round(float(n.replace(",", "")), 2) for n in re.findall(r"-?\d[\d,]*\.?\d*", text) if n.strip(",.")}
    return round(value, 2) in found


def grade(reference: dict, result: dict) -> bool:
    if reference.get("expect_refusal"):
        return not result.get("queries")
    expected = normalize_rows(reference.get("rows", []))
    if rows_match(expected, normalize_rows(result.get("rows") or [])):
        return True
    if len(expected) == 1 and len(expected[0]) == 1 and isinstance(expected[0][0], float):
        return number_in_text(expected[0][0], result.get("analysis") or "")
    return False


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(p / 100 * (len(ordered) - 1))))] if ordered else 0.0
