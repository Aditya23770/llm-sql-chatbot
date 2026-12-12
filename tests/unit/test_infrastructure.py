import json

import pytest

from app.core.exceptions import RateLimitExceededError
from app.infrastructure.config.repositories import REDIS_CONFIG_KEY, RedisConfigRepository
from app.infrastructure.database.engine import normalize_postgres_url
from app.infrastructure.ratelimit.limiters import MemoryRateLimiter
from tests.fakes import default_config


def test_normalizes_neon_style_urls():
    url = normalize_postgres_url("postgres://u:p@host/db?sslmode=require&channel_binding=require")
    assert url == "postgresql+asyncpg://u:p@host/db?ssl=require"


async def test_memory_rate_limiter_enforces_per_minute_limit():
    limiter = MemoryRateLimiter()
    for _ in range(3):
        await limiter.hit("1.2.3.4", 3, 0, 0)
    with pytest.raises(RateLimitExceededError):
        await limiter.hit("1.2.3.4", 3, 0, 0)
    await limiter.hit("5.6.7.8", 3, 0, 0)  # other clients are unaffected


async def test_global_daily_cap_applies_across_clients():
    limiter = MemoryRateLimiter()
    await limiter.hit("a", 0, 0, 2)
    await limiter.hit("b", 0, 0, 2)
    with pytest.raises(RateLimitExceededError, match="daily limit"):
        await limiter.hit("c", 0, 0, 2)


class FakeRedis:
    def __init__(self, store):
        self.store = store

    async def get(self, key):
        if isinstance(self.store, Exception):
            raise self.store
        return self.store.get(key)


async def test_redis_config_overrides_file_defaults():
    raw = default_config().load_raw()
    raw["prompt"]["version"] = "from-redis"
    repo = RedisConfigRepository(FakeRedis({REDIS_CONFIG_KEY: json.dumps(raw)}), default_config())
    assert (await repo.get_runtime_config()).prompt.version == "from-redis"


async def test_redis_failure_falls_back_to_file():
    repo = RedisConfigRepository(FakeRedis(ConnectionError("down")), default_config())
    assert (await repo.get_runtime_config()).prompt.few_shots


def test_each_dataset_gets_its_own_redis_config_key():
    from app.infrastructure.config.repositories import runtime_config_key

    assert runtime_config_key("public") == REDIS_CONFIG_KEY == runtime_config_key("")
    assert runtime_config_key("healthcare") == f"{REDIS_CONFIG_KEY}:healthcare"


async def test_store_prompt_in_redis_is_ignored_by_a_healthcare_deployment():
    # Regression: one shared key let a pushed store prompt override the healthcare prompt file.
    from pathlib import Path

    from app.core.config import PROJECT_ROOT
    from app.infrastructure.config.repositories import FileConfigRepository, runtime_config_key

    store = default_config().load_raw()
    healthcare_file = FileConfigRepository(Path(PROJECT_ROOT) / "config" / "runtime_config.healthcare.json")
    repo = RedisConfigRepository(FakeRedis({REDIS_CONFIG_KEY: json.dumps(store)}), healthcare_file,
                                 key=runtime_config_key("healthcare"))
    assert ".hc" in (await repo.get_runtime_config()).prompt.version  # the healthcare file, not the store prompt


@pytest.mark.parametrize("shot", [
    {"question": "q", "reasoning": "r"},
    {"question": "q", "reasoning": "r", "sql": "SELECT 1;", "reply": "hi"},
])
def test_a_few_shot_needs_exactly_one_of_sql_or_reply(shot):
    from app.infrastructure.config.repositories import parse_runtime_config

    raw = default_config().load_raw()
    raw["prompt"]["few_shots"] = [shot]
    with pytest.raises(ValueError, match="exactly one"):
        parse_runtime_config(raw)


async def test_llm_client_asks_for_json_and_retries_without_it_when_rejected():
    import httpx

    from app.domain.entities import GenerationOptions
    from app.infrastructure.llm.openai_compatible import OpenAICompatibleClient

    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "json mode not supported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    client = OpenAICompatibleClient("http://llm.invalid/v1", "m", transport=httpx.MockTransport(handler))
    await client.complete("s", "u", GenerationOptions(json_mode=True))
    await client.aclose()
    assert bodies[0]["response_format"] == {"type": "json_object"} and "response_format" not in bodies[1]


async def test_llm_client_sends_reasoning_effort_and_drops_it_when_rejected():
    import json

    import httpx

    from app.domain.entities import GenerationOptions
    from app.infrastructure.llm.openai_compatible import OpenAICompatibleClient

    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": "unknown parameter"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    client = OpenAICompatibleClient("http://llm.invalid/v1", "m", transport=httpx.MockTransport(handler))
    await client.complete("s", "u", GenerationOptions(json_mode=True, reasoning_effort="low"))
    await client.aclose()
    assert bodies[0]["reasoning_effort"] == "low" and "reasoning_effort" not in bodies[1]


def test_bundled_configs_ask_for_low_reasoning_and_short_answers():
    import json as _json

    from app.core.config import PROJECT_ROOT

    for name in ("runtime_config.json", "runtime_config.healthcare.json"):
        data = _json.loads((PROJECT_ROOT / "config" / name).read_text(encoding="utf-8"))
        assert data["generation"]["reasoning_effort"] == "low"
        assert "one short line" in data["prompt"]["output_format"]
        assert all(len(s.get("reasoning") or "") <= 170 for s in data["prompt"]["few_shots"])


async def test_llm_health_is_false_when_the_key_is_rejected():
    # Regression: health used to treat a 401 as healthy, hiding a wrong API key.
    import httpx

    from app.infrastructure.llm.openai_compatible import OpenAICompatibleClient

    for status, expected in ((200, True), (401, False), (503, False)):
        transport = httpx.MockTransport(lambda request, s=status: httpx.Response(s, json={}))
        client = OpenAICompatibleClient(base_url="https://llm.invalid/v1", model="m", api_key="k",
                                        transport=transport)
        assert await client.health() is expected
        await client.aclose()


def test_landing_block_is_parsed_and_cleaned():
    from pathlib import Path

    from app.core.config import PROJECT_ROOT
    from app.infrastructure.config.repositories import parse_runtime_config

    data = json.loads((Path(PROJECT_ROOT) / "config" / "runtime_config.healthcare.json").read_text())
    data["landing"] = {"headings": ["Hi", "  "], "questions": ["a", "b"], "show_questions": 99, "loader_lines": ["x"]}
    landing = parse_runtime_config(data).landing
    assert landing.headings == ("Hi",) and landing.questions == ("a", "b") and landing.show_questions == 12
    del data["landing"]
    assert parse_runtime_config(data).landing.headings == ()  # a config stored before landing existed still loads


async def test_persona_is_loaded_into_every_model_call():
    """The guardrail step and the analyst share one persona, so a question blocked early still gets a reply
    in the same voice that says what the assistant can help with."""
    from pathlib import Path

    from app.core.config import PROJECT_ROOT
    from app.domain.entities import DatabaseSchema
    from app.infrastructure.config.repositories import FileConfigRepository
    from app.services.agent_prompts import agent_system_prompt, normalizer_prompt
    from app.services.prompting.prompt_builder import PromptBuilder, render_persona

    config = await FileConfigRepository(Path(PROJECT_ROOT) / "config" / "runtime_config.healthcare.json") \
        .get_runtime_config()
    persona = config.prompt.persona
    block = render_persona(persona)
    assert persona.name and block.startswith("## Who you are") and persona.name in block
    assert "You can't help with:" in block and "$" not in block
    schema = DatabaseSchema(tables=())
    builder = PromptBuilder()
    for prompt in (normalizer_prompt(config.prompt), agent_system_prompt(config.prompt, schema),
                   builder.build_system_prompt(config.prompt, schema),
                   builder.build_gate_prompt(config.gate, schema, persona)):
        assert prompt.startswith(block)
    assert "in your own voice" in normalizer_prompt(config.prompt)


def test_no_persona_renders_nothing():
    from app.domain.entities import PersonaConfig
    from app.services.prompting.prompt_builder import render_persona

    assert render_persona(PersonaConfig()) == ""
