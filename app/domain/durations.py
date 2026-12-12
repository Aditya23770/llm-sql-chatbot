"""Spans of time as people say them: '2 hours 5 minutes', never 'PT2H5M', '2:05:00' or '125 minutes'."""

from __future__ import annotations

import datetime as dt


def humanize_seconds(seconds: float) -> str:
    total = round(seconds)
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


def humanize_duration(value: dt.timedelta) -> str:
    return humanize_seconds(value.total_seconds())
