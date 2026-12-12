"""Values and names reach people as words: intervals as '2 hours 5 minutes', columns without snake_case."""

import datetime as dt
from pathlib import Path

from app.infrastructure.database.query_executor import _jsonable, humanize_duration

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"


def test_interval_becomes_words():
    assert humanize_duration(dt.timedelta(hours=2, minutes=5)) == "2 hours 5 minutes"
    assert humanize_duration(dt.timedelta(minutes=37, seconds=12.4)) == "37 minutes 12 seconds"
    assert humanize_duration(dt.timedelta(days=1, hours=3, minutes=20)) == "1 day 3 hours"
    assert humanize_duration(dt.timedelta(seconds=45)) == "45 seconds"
    assert humanize_duration(dt.timedelta(0)) == "0 seconds"
    assert humanize_duration(dt.timedelta(minutes=-90)) == "minus 1 hour 30 minutes"


def test_jsonable_turns_intervals_into_words_not_iso_codes():
    value = _jsonable(dt.timedelta(hours=2, minutes=5))
    assert value == "2 hours 5 minutes"
    assert "PT" not in value


def test_prompts_ask_for_plain_names_and_spoken_time_spans():
    agent = (PROMPTS / "agent_system.txt").read_text(encoding="utf-8")
    overview = (PROMPTS / "overview_system.txt").read_text(encoding="utf-8")
    assert "never write a snake_case name" in agent
    assert "2 hours 5 minutes" in agent
    assert "Never write a snake_case name" in overview
    assert '"column_name: what it means"' not in overview
