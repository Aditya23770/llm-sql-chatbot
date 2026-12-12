"""Turns raw result values into what a person expects to read, deterministically.

The model still sees machine values (ISO dates, status codes) so it can query with them; only the rows
shown on the page go through here. Each rule is narrow on purpose, so a name, email or code that merely
looks similar is left alone.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")
_TIME = re.compile(r"^\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")
_SNAKE_CODE = re.compile(r"^[a-z]+(?:_[a-z]+)+$")  # follow_up, no_show, left_against_advice
_ACRONYMS = {"icu": "ICU", "upi": "UPI", "opd": "OPD"}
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


def present_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: present_value(val) for key, val in row.items()} for row in rows]
