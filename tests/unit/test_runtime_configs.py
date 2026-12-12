"""Regression checks on the shipped prompt files, so a bad edit fails CI instead of production."""

from pathlib import Path

import pytest

from app.core.config import PROJECT_ROOT
from app.infrastructure.config.repositories import FileConfigRepository
from app.services.guardrails.sql_guard import SQLGuard

CONFIGS = ["runtime_config.json", "runtime_config.healthcare.json"]


@pytest.fixture(params=CONFIGS)
async def config(request):
    return await FileConfigRepository(Path(PROJECT_ROOT) / "config" / request.param).get_runtime_config()


async def test_output_is_capped_at_3000_tokens(config):
    assert config.generation.max_tokens == 3000


async def test_has_a_conversational_example_and_an_advisor_skill(config):
    assert any(s.reply and "ask" in s.question.lower() for s in config.prompt.few_shots)
    assert len(config.prompt.advisor) >= 5
    fmt = config.prompt.output_format
    assert all(f'"{key}"' in fmt for key in ("reasoning", "sql", "reply", "suggestions"))


async def test_every_sql_example_passes_the_guard(config):
    guard = SQLGuard(max_rows=config.max_result_rows)
    for shot in config.prompt.few_shots:
        if shot.sql:
            assert guard.sanitize(f"<sql>{shot.sql}</sql>")


async def test_rate_limits_stay_bounded(config):
    limits = config.rate_limits
    assert 0 < limits.per_ip_per_minute <= limits.per_ip_per_day <= limits.global_per_day <= 200


async def test_suggestions_are_short_questions(config):
    for shot in config.prompt.few_shots:
        assert len(shot.suggestions) <= 3
        assert all(0 < len(s) <= 200 for s in shot.suggestions)
