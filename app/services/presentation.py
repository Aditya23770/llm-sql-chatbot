"""Turns raw result values into what a person expects to read, deterministically.

The model still sees machine values (ISO dates, status codes) so it can query with them; only the rows
shown on the page go through here. Each rule is narrow on purpose, so a name, email or code that merely
looks similar is left alone.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from app.domain.contracts import StatsBlock, TableBlock
from app.domain.durations import humanize_seconds

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")
_TIME = re.compile(r"^\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")
_SNAKE_CODE = re.compile(r"^[a-z]+(?:_[a-z]+)+$")  # follow_up, no_show, left_against_advice
_ACRONYMS = {"icu": "ICU", "upi": "UPI", "opd": "OPD"}
# A span of time written by a machine: ISO 8601 (PT17H2M, P1DT2H) or Postgres text (1 day 02:03:04, 3 days).
_ISO_DURATION = re.compile(
    r"^(?P<sign>-)?P(?:(?P<d>\d+(?:\.\d+)?)D)?(?:T(?:(?P<h>\d+(?:\.\d+)?)H)?(?:(?P<m>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<s>\d+(?:\.\d+)?)S)?)?$"
)
_PG_INTERVAL = re.compile(
    r"^(?P<sign>-)?(?:(?P<d>\d+) days?)?,?\s*(?:(?P<hsign>-)?(?P<h>\d+):(?P<m>\d{2}):(?P<s>\d{2}(?:\.\d+)?))?$"
)
# A column that holds a number of minutes, seconds, hours or days: avg_wait_minutes, "Avg wait (mins)".
_UNIT_WORD = re.compile(
    r"(?:(?<=^)|(?<=[\s_(]))(?P<unit>minutes?|mins?|seconds?|secs?|hours?|hrs?|days?)(?=$|[\s_)])", re.IGNORECASE
)
_UNIT_SECONDS = {"min": 60, "sec": 1, "hou": 3600, "hr": 3600, "hrs": 3600, "day": 86400}
# Hours and days are also used for clock hours and calendar days (admission_hour = 14), so they count as a
# span only when the name says it is one.
_SPAN_WORDS = re.compile(r"wait|time|duration|stay|length|delay|turnaround|elapsed|spent|taken|los|gap|lag", re.I)
_COUNT_WORDS = re.compile(r"count|number|num_|per_|of_day|of_week", re.I)
_NUMBER = re.compile(r"^[-+]?\d[\d,]*(\.\d+)?$")
_HEADER_ACRONYMS = {"id": "ID", "icu": "ICU", "upi": "UPI", "opd": "OPD", "bmi": "BMI", "ot": "OT", "er": "ER"}
_ZONE = "IST"  # the hospital records are kept in Indian time, so clock times say so


def _clock(value: dt.time) -> str:
    hour = value.hour % 12 or 12
    return f"{hour}:{value.minute:02d} {'AM' if value.hour < 12 else 'PM'} {_ZONE}"


def _day(value: dt.date) -> str:
    return f"{value.day} {value.strftime('%b %Y')}"


def present_value(value: Any) -> Any:
    """One cell as a person would write it. Numbers and None pass through untouched."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if not isinstance(value, str):
        return value
    text = value.strip()
    span = _span_seconds(text)
    if span is not None:
        return humanize_seconds(span)
    try:
        if _DATE.match(text):
            return _day(dt.date.fromisoformat(text))
        if _DATETIME.match(text):
            moment = dt.datetime.fromisoformat(text)
            if moment.time() == dt.time(0, 0):
                return _day(moment.date())  # a date that came back as midnight, from DATE_TRUNC and the like
            return f"{_day(moment.date())}, {_clock(moment.time())}"
        if _TIME.match(text):
            return _clock(dt.time.fromisoformat(text))
    except ValueError:
        return value
    if text in _ACRONYMS:
        return _ACRONYMS[text]
    if _SNAKE_CODE.match(text):
        return text.replace("_", " ")
    return value


def _span_seconds(text: str) -> float | None:
    """Seconds in a machine-written span of time, or None when the text is not one."""
    match = _ISO_DURATION.match(text)
    if match and text not in ("P", "PT") and any(match.group(k) for k in "dhms"):
        total = sum(float(match.group(k) or 0) * size for k, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)))
        return -total if match.group("sign") else total
    match = _PG_INTERVAL.match(text)
    if match and match.group("d") is not None:  # a bare 09:30:00 is a clock time, so a span needs its days
        clock = 0.0
        if match.group("h") is not None:
            clock = int(match.group("h")) * 3600 + int(match.group("m")) * 60 + float(match.group("s"))
            clock = -clock if match.group("hsign") else clock
        days = int(match.group("d")) * 86400
        total = days + clock
        return -total if match.group("sign") else total
    return None


def present_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: present_value(val) for key, val in row.items()} for row in rows]


def header_label(name: str) -> str:
    """A column name as a heading: waiting_time -> Waiting time, patient_id -> Patient ID."""
    words = [w for w in re.split(r"[_\s]+", str(name).strip()) if w]
    if not words:
        return str(name)
    shown = [_HEADER_ACRONYMS.get(w.lower(), w) for w in words]
    first = shown[0]
    if first == words[0] and first.islower():
        shown[0] = first[0].upper() + first[1:]
    return " ".join(shown)


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and _NUMBER.match(value.strip()):
        return float(value.strip().replace(",", ""))
    return None


def _unit_column(name: str, values: list[Any]) -> tuple[str, int] | None:
    """(heading without the unit, seconds per unit) when a column holds a count of minutes, hours and so on.

    avg_wait_minutes -> ("avg_wait", 60); avg_hours_to_result -> ("avg time to result", 3600). Minutes,
    seconds and plural hours or days are spans; a singular hour or day (admission_hour, visit_day) is a
    clock hour or calendar day unless the name says it is a span.
    """
    text = str(name).strip()
    match = _UNIT_WORD.search(text)
    if not match or _COUNT_WORDS.search(text):
        return None
    unit = match.group("unit").lower()
    size = _UNIT_SECONDS.get(unit[:3]) or _UNIT_SECONDS.get(unit)
    before, after = text[:match.start()].rstrip(" _("), text[match.end():].lstrip(" _)")
    if unit in ("hour", "hr", "day") and not _SPAN_WORDS.search(before + " " + after):
        return None
    filled = [v for v in values if v is not None and v != ""]
    if not filled or any(_as_number(v) is None for v in filled):
        return None
    if not before and not after:
        return None  # a column called just "minutes" has nothing left to call it
    if after:  # the unit sits mid-name: say "time" in its place
        return (f"{before} time {after}" if before else f"time {after}").replace("_", " "), size
    return before, size


def present_table(columns: list[str], rows: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    """The SQL result as people read it: headings in words, spans of time in words, every value cleaned."""
    labels: list[str] = []
    spans: dict[str, int] = {}
    for column in columns:
        unit = _unit_column(column, [row.get(column) for row in rows])
        if unit:
            spans[column] = unit[1]
        label = header_label(unit[0] if unit else column)
        labels.append(label if label not in labels else header_label(column))

    def cell(column: str, value: Any) -> Any:
        if column in spans and value is not None and value != "":
            return humanize_seconds(_as_number(value) * spans[column])
        return present_value(value)

    shown = [{label: cell(column, row.get(column)) for column, label in zip(columns, labels, strict=True)}
             for row in rows]
    return labels, shown


def present_blocks(blocks: list[Any]) -> list[Any]:
    """Run the model's own tables and key figures through the same cleaning as the SQL result."""
    out = []
    for block in blocks:
        if isinstance(block, TableBlock) and len(set(block.columns)) < len(block.columns):
            cleaned = [[str(present_value(v)) for v in row] for row in block.rows]  # repeated headings: values only
            out.append(block.model_copy(update={"rows": cleaned}))
        elif isinstance(block, TableBlock):
            keys = [f"c{i}" for i in range(len(block.columns))]
            renamed = dict(zip(keys, block.columns, strict=True))
            rows = [dict(zip(keys, row, strict=True)) for row in block.rows]
            columns, shown = present_table([renamed[k] for k in keys], [{renamed[k]: r[k] for k in keys} for r in rows])
            cleaned = [["" if v is None else str(v) for v in row.values()] for row in shown]
            out.append(block.model_copy(update={"columns": columns, "rows": cleaned}))
        elif isinstance(block, StatsBlock):
            items = [item.model_copy(update={"value": str(present_value(item.value))}) for item in block.items]
            out.append(block.model_copy(update={"items": items}))
        else:
            out.append(block)
    return out
