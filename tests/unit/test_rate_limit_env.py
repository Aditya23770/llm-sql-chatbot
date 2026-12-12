"""Rate limits can be set from environment variables, which win over the runtime config."""

import pytest
from pydantic import ValidationError

from app.api.dependencies import effective_limits
from app.core.config import Settings
from app.domain.entities import RateLimitConfig

CONFIGURED = RateLimitConfig(per_ip_per_minute=5, per_ip_per_day=20, global_per_day=80)


def _settings(monkeypatch, **env):
    for key in ("RATE_LIMIT_PER_IP_PER_MINUTE", "RATE_LIMIT_PER_IP_PER_DAY", "RATE_LIMIT_GLOBAL_PER_DAY"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def test_runtime_config_is_used_when_no_env_is_set(monkeypatch):
    assert effective_limits(_settings(monkeypatch), CONFIGURED) == CONFIGURED


def test_env_values_win_over_the_runtime_config(monkeypatch):
    settings = _settings(monkeypatch, RATE_LIMIT_PER_IP_PER_MINUTE="8", RATE_LIMIT_GLOBAL_PER_DAY="500")
    limits = effective_limits(settings, CONFIGURED)
    assert (limits.per_ip_per_minute, limits.per_ip_per_day, limits.global_per_day) == (8, 20, 500)


def test_zero_means_no_limit_and_is_kept(monkeypatch):
    limits = effective_limits(_settings(monkeypatch, RATE_LIMIT_PER_IP_PER_DAY="0"), CONFIGURED)
    assert limits.per_ip_per_day == 0


def test_negative_limit_is_rejected(monkeypatch):
    with pytest.raises(ValidationError):
        _settings(monkeypatch, RATE_LIMIT_PER_IP_PER_MINUTE="-1")
