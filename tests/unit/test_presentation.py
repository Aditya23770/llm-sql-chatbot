"""Rows shown on the page read as words: dates, times, yes/no and status codes, never raw machine values."""

import datetime as dt

from app.infrastructure.database.query_executor import _jsonable
from app.services.presentation import present_rows, present_value


def test_dates_and_times_read_naturally():
    assert present_value("2026-11-03") == "3 Nov 2026"
    assert present_value("2026-11-03T09:30:00") == "3 Nov 2026, 9:30 AM IST"
    assert present_value("2026-11-03T14:05:00.123") == "3 Nov 2026, 2:05 PM IST"
    assert present_value("2026-11-01T00:00:00") == "1 Nov 2026"
    assert present_value("09:00:00") == "9:00 AM IST"
    assert present_value("00:15:00") == "12:15 AM IST"


def test_values_from_the_executor_round_trip():
    assert present_value(_jsonable(dt.datetime(2026, 12, 1, 18, 45))) == "1 Dec 2026, 6:45 PM IST"
    assert present_value(_jsonable(dt.date(2026, 12, 1))) == "1 Dec 2026"
    assert present_value(_jsonable(dt.time(8, 0))) == "8:00 AM IST"


def test_status_codes_and_flags_become_words():
    assert present_value("no_show") == "no show"
    assert present_value("left_against_advice") == "left against advice"
    assert present_value("icu") == "ICU"
    assert present_value(True) == "Yes"
    assert present_value(False) == "No"


def test_other_values_are_left_alone():
    for value in ("Dr. Asha Rao", "asha_rao@example.com", "I10", "gold", "Cardiology", 1500.5, 42, None, "2026-13-40"):
        assert present_value(value) == value


def test_present_rows_keeps_keys():
    rows = [{"visit_type": "follow_up", "scheduled_at": "2026-11-03T09:30:00", "fee": 800.0}]
    assert present_rows(rows) == [{"visit_type": "follow up", "scheduled_at": "3 Nov 2026, 9:30 AM IST", "fee": 800.0}]
