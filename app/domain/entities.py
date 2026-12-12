"""Plain data objects shared by every layer. They know nothing about HTTP, SQLAlchemy or the LLM."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Column:
    name: str
    data_type: str
    nullable: bool = True
    description: str = ""
    examples: tuple[str, ...] = ()


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    description: str = ""


@dataclass(frozen=True)
class DatabaseSchema:
    tables: tuple[Table, ...]

    @property
    def is_empty(self) -> bool:
        return not self.tables


@dataclass(frozen=True)
class KnowledgeChunk:
    """A passage of project documentation retrieved for the prompt (RAG)."""

    source: str
    heading: str
    content: str
    score: float | None = None  # ranking score: cosine similarity, plus the keyword boost when it is on
    similarity: float | None = None  # cosine similarity alone
    keyword: float | None = None  # keyword match in [0, 1], when the boost is on


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0  # prompt tokens the provider served from its prefix cache, when it reports them


@dataclass(frozen=True)
class QueryResult:
    question: str
    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = False
    cached: bool = False
    model: str = ""
    reply: str = ""  # a plain-text answer (greetings, "what can I ask?") instead of a query
    suggestions: list[str] = field(default_factory=list)  # follow-up questions the user can click
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GenerationOptions:
    max_tokens: int = 512
    temperature: float = 0.0
    json_mode: bool = False  # ask the server for a JSON object (response_format), when it supports it
    # Reasoning-model thinking budget: "low"/"none" turns off hidden chain-of-thought (far fewer tokens,
    # lower latency). Empty string leaves the model's default on. Sent only when non-empty.
    reasoning_effort: str = ""


@dataclass(frozen=True)
class StageOptions:
    """Per-stage generation + latency cap. timeout_seconds None = use the client default."""

    max_tokens: int = 512
    temperature: float = 0.0
    timeout_seconds: float | None = None
    reasoning_effort: str = ""

    def generation(self) -> "GenerationOptions":
        return GenerationOptions(
            max_tokens=self.max_tokens, temperature=self.temperature, reasoning_effort=self.reasoning_effort
        )


@dataclass(frozen=True)
class ModelConfig:
    """Redis-seeded model settings. Empty name/api_key/base_url mean 'use the deployment's env default'.
    The client stays OpenAI-compatible (Together AI), so switching model/key here needs no redeploy."""

    name: str = ""
    api_key: str = ""
    base_url: str = ""
    # Budgets must cover this model's hidden reasoning tokens (counted inside max_tokens) PLUS the
    # visible output; too small and the model thinks past the cap and returns empty content.
    normalize: StageOptions = StageOptions(max_tokens=1024)  # short output, but leave room to think
    reason: StageOptions = StageOptions(max_tokens=4096)     # the gather-phase action turns
    answer: StageOptions = StageOptions(max_tokens=3072)     # the streamed final analysis


@dataclass(frozen=True)
class FewShotExample:
    question: str
    reasoning: str = ""
    sql: str = ""
    reply: str = ""  # set instead of sql for conversational examples
    suggestions: tuple[str, ...] = ()


@dataclass(frozen=True)
class PersonaConfig:
    """Who the assistant is. Rendered once (prompts/persona.txt) and loaded into every model call, so the
    guardrail step and the analyst speak with the same name, voice and limits."""

    name: str = ""
    tagline: str = ""                    # finishes the sentence "You are <name>, ..."
    personality: tuple[str, ...] = ()
    helps_with: tuple[str, ...] = ()
    cannot_help_with: tuple[str, ...] = ()


@dataclass(frozen=True)
class PromptConfig:
    """Everything that shapes the prompt. Loaded from Redis (or the bundled JSON file) at runtime."""

    version: str
    role: str
    reasoning_steps: tuple[str, ...]
    rules: tuple[str, ...]
    edge_cases: tuple[str, ...]
    output_format: str
    few_shots: tuple[FewShotExample, ...]
    reasoning_mode: str = "cot"  # "cot" (think, then answer in <sql>) or "direct" (SQL only)
    advisor: tuple[str, ...] = ()  # how to converse: clarify, recommend questions, suggest follow-ups
    persona: PersonaConfig = field(default_factory=PersonaConfig)


@dataclass(frozen=True)
class GateExample:
    question: str
    output: dict[str, Any]  # a GateResponse as JSON


@dataclass(frozen=True)
class GateConfig:
    """Call 1: normalize the question, check it for safety, decide its scope. Off unless the config enables it."""

    enabled: bool = False
    max_tokens: int = 500
    role: str = ""
    domain: str = ""
    instructions: tuple[str, ...] = ()
    examples: tuple[GateExample, ...] = ()


@dataclass(frozen=True)
class LandingConfig:
    """What the start page shows. A random mix is picked on every visit, so it never feels static."""

    headings: tuple[str, ...] = ()
    pinned_questions: tuple[str, ...] = ()  # always shown, first
    questions: tuple[str, ...] = ()         # a random sample of these fills the rest
    show_questions: int = 6
    loader_lines: tuple[str, ...] = ()      # the first line under a new question, picked at random


@dataclass(frozen=True)
class RateLimitConfig:
    per_ip_per_minute: int = 10
    per_ip_per_day: int = 50
    global_per_day: int = 500


@dataclass(frozen=True)
class RuntimeConfig:
    prompt: PromptConfig
    generation: GenerationOptions
    rate_limits: RateLimitConfig
    model: ModelConfig = field(default_factory=ModelConfig)
    max_result_rows: int = 200
    max_question_length: int = 500
    gate: GateConfig = field(default_factory=GateConfig)
    landing: LandingConfig = field(default_factory=LandingConfig)
