"""Runtime configuration: Redis first (edit prompts live, no redeploy), bundled JSON file as the fallback."""

import json
import logging
import time
from pathlib import Path
from typing import Any

from app.domain.contracts import GateResponse
from app.domain.entities import (
    FewShotExample,
    GateConfig,
    GateExample,
    GenerationOptions,
    LandingConfig,
    ModelConfig,
    PersonaConfig,
    PromptConfig,
    RateLimitConfig,
    RuntimeConfig,
    StageOptions,
)
from app.domain.ports import ConfigRepository

logger = logging.getLogger(__name__)

REDIS_CONFIG_KEY = "sqlchat:config:runtime"


def runtime_config_key(db_schema: str = "public") -> str:
    """One Redis key per dataset, so a healthcare deployment never picks up the store's prompt."""
    return REDIS_CONFIG_KEY if db_schema in ("", "public") else f"{REDIS_CONFIG_KEY}:{db_schema}"


def parse_runtime_config(data: dict[str, Any]) -> RuntimeConfig:
    """Validate and convert the JSON document into typed config objects."""
    prompt = data["prompt"]
    return RuntimeConfig(
        prompt=PromptConfig(
            version=str(prompt["version"]),
            role=prompt["role"],
            reasoning_steps=tuple(prompt["reasoning_steps"]),
            rules=tuple(prompt["rules"]),
            edge_cases=tuple(prompt.get("edge_cases", ())),
            output_format=prompt["output_format"],
            few_shots=tuple(_few_shot(shot) for shot in prompt.get("few_shots", ())),
            reasoning_mode=prompt.get("reasoning_mode", "cot"),
            advisor=tuple(prompt.get("advisor", ())),
            persona=_persona(prompt.get("persona") or {}),
        ),
        generation=GenerationOptions(**data.get("generation", {})),
        rate_limits=RateLimitConfig(**data.get("rate_limits", {})),
        model=_model_config(data.get("model", {}),
                            str(data.get("generation", {}).get("reasoning_effort", "low") or "low")),
        max_result_rows=int(data.get("max_result_rows", 200)),
        max_question_length=int(data.get("max_question_length", 500)),
        gate=_gate(data.get("gate") or {}),
        landing=_landing(data.get("landing") or {}),
    )


def _persona(persona: dict[str, Any]) -> PersonaConfig:
    def texts(key: str) -> tuple[str, ...]:
        return tuple(str(t).strip() for t in persona.get(key, ()) if str(t).strip())

    return PersonaConfig(
        name=str(persona.get("name", "")).strip(),
        tagline=str(persona.get("tagline", "")).strip(),
        personality=texts("personality"),
        helps_with=texts("helps_with"),
        cannot_help_with=texts("cannot_help_with"),
    )


def _landing(landing: dict[str, Any]) -> LandingConfig:
    def texts(key: str) -> tuple[str, ...]:
        return tuple(str(t).strip() for t in landing.get(key, ()) if str(t).strip())

    return LandingConfig(
        headings=texts("headings"),
        pinned_questions=texts("pinned_questions"),
        questions=texts("questions"),
        show_questions=max(1, min(int(landing.get("show_questions", 6)), 12)),
        loader_lines=texts("loader_lines"),
    )


def _gate(gate: dict[str, Any]) -> GateConfig:
    examples = tuple(GateExample(question=e["question"], output=e["output"]) for e in gate.get("examples", ()))
    for example in examples:  # every example must itself satisfy the contract the model is held to
        GateResponse.model_validate(example.output)
    return GateConfig(
        enabled=bool(gate.get("enabled", False)),
        max_tokens=int(gate.get("max_tokens", 500)),
        role=gate.get("role", ""),
        domain=gate.get("domain", ""),
        instructions=tuple(gate.get("instructions", ())),
        examples=examples,
    )


def _model_config(data: dict[str, Any], default_effort: str = "low") -> ModelConfig:
    """A stage without its own reasoning_effort uses the generation default ("low" unless set), so a config
    stored before per-stage effort existed still keeps hidden reasoning short."""

    def stage(key: str, default_tokens: int) -> StageOptions:
        raw = data.get(key, {})
        return StageOptions(
            max_tokens=int(raw.get("max_tokens", default_tokens)),
            temperature=float(raw.get("temperature", 0.0)),
            timeout_seconds=(float(raw["timeout_seconds"]) if raw.get("timeout_seconds") is not None else None),
            reasoning_effort=str(raw.get("reasoning_effort", default_effort)),
        )

    return ModelConfig(
        name=str(data.get("name", "")),
        api_key=str(data.get("api_key", "")),
        base_url=str(data.get("base_url", "")),
        normalize=stage("normalize", 256),
        reason=stage("reason", 1024),
        answer=stage("answer", 900),
    )


def _few_shot(shot: dict[str, Any]) -> FewShotExample:
    shot = dict(shot)
    shot["suggestions"] = tuple(shot.get("suggestions", ()))
    example = FewShotExample(**shot)
    if bool(example.sql) == bool(example.reply):
        raise ValueError(f"few-shot {example.question!r} needs exactly one of 'sql' or 'reply'")
    return example


class FileConfigRepository(ConfigRepository):
    def __init__(self, path: Path) -> None:
        self._path = path
        self._config: RuntimeConfig | None = None

    def load_raw(self) -> dict[str, Any]:
        return json.loads(self._path.read_text(encoding="utf-8"))

    async def get_runtime_config(self) -> RuntimeConfig:
        if self._config is None:
            self._config = parse_runtime_config(self.load_raw())
        return self._config


class RedisConfigRepository(ConfigRepository):
    """Reads the JSON document from Redis, keeps it in memory for `ttl_seconds`, falls back on any problem."""

    def __init__(self, redis_client: Any, fallback: ConfigRepository, ttl_seconds: int = 60,
                 key: str = REDIS_CONFIG_KEY) -> None:
        self._redis = redis_client
        self._fallback = fallback
        self._ttl = ttl_seconds
        self._key = key
        self._cached: RuntimeConfig | None = None
        self._loaded_at = 0.0

    async def get_runtime_config(self) -> RuntimeConfig:
        if self._cached is not None and time.monotonic() - self._loaded_at < self._ttl:
            return self._cached
        config = await self._read_redis()
        if config is None:
            config = await self._fallback.get_runtime_config()
        self._cached, self._loaded_at = config, time.monotonic()
        return config

    async def _read_redis(self) -> RuntimeConfig | None:
        try:
            raw = await self._redis.get(self._key)
            return parse_runtime_config(json.loads(raw)) if raw else None
        except Exception as exc:  # bad JSON or Redis down: never take the app down with it
            logger.warning("runtime config from redis unavailable (%s); using bundled defaults", exc)
            return None
