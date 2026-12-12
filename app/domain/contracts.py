"""Pydantic contracts validated at module boundaries.

Domain entities (app/domain/entities.py) stay as plain dataclasses for the core flow. These models are
used where data crosses a seam that benefits from validation: the config files on disk, the agentic
loop's internal messages, and the final answer shape. A break then localises to the exact boundary.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# --------------------------------------------------------------------------------------------------
# Schema-rules config (data/healthcare_schema_rules.json), shared by the RAG indexer and rule engine.
# Loading the file THROUGH these models validates the config contract itself.
# --------------------------------------------------------------------------------------------------


class ColumnRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_type: str
    kind: str  # numeric | text | boolean | date | time | timestamp | other
    nullable: bool
    description: str = ""
    examples: list[str] = Field(default_factory=list)
    allowed_values: list[Any] | None = None
    value_meanings: dict[str, str] | None = None  # what each allowed value means, for the RAG notes
    notes: list[str] = Field(default_factory=list)  # how to filter on the column, edge and negation cases
    min: float | None = None
    max: float | None = None


class TableRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = ""
    columns: dict[str, ColumnRule]


class SchemaRules(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    schema_name: str = Field(alias="schema")
    tables: dict[str, TableRule]

    @classmethod
    def from_file(cls, path: Path) -> SchemaRules:
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))

    def has_table(self, table: str) -> bool:
        return table in self.tables

    def column(self, table: str, column: str) -> ColumnRule | None:
        t = self.tables.get(table)
        return t.columns.get(column) if t else None


# --------------------------------------------------------------------------------------------------
# Rule-engine result.
# --------------------------------------------------------------------------------------------------


class RuleViolation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str  # unknown_table | unknown_column | type_mismatch | not_allowed_value | out_of_range
    message: str


class RuleCheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    violations: list[RuleViolation] = Field(default_factory=list)

    @property
    def reasons(self) -> list[str]:
        return [v.message for v in self.violations]

    @classmethod
    def passed(cls) -> RuleCheckResult:
        return cls(ok=True)


# --------------------------------------------------------------------------------------------------
# Pipeline contracts: Stage 1 output, conversation memory, the agent's answer, and the polling job.
# --------------------------------------------------------------------------------------------------


class NormalizedQuery(BaseModel):
    """Stage 1 output. `normalized` is INTERNAL ONLY and must never be shown to the user."""

    model_config = ConfigDict(extra="forbid")

    original: str
    normalized: str
    decision: str = "allow"  # allow | reject | clarify
    kind: str = "data"  # data | explore | overview | chat (for allow): all but data are answered without querying
    message: str = ""  # user-facing text for reject/clarify (never the normalized query)


class MemoryTurn(BaseModel):
    """One past exchange kept in session memory. Never stores the raw result rows."""

    model_config = ConfigDict(extra="forbid")

    question: str
    sql: str = ""
    analysis: str = ""


class SqlQueryUsed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str  # display | analysis
    sql: str


# --------------------------------------------------------------------------------------------------
# Answer blocks: the streamed answer, split into a few typed pieces the page knows how to lay out.
# Text and lists wrap; a table scrolls sideways inside its own box; key figures wrap as small cards.
# --------------------------------------------------------------------------------------------------


class TextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["text"] = "text"
    text: str  # one or more paragraphs, separated by newlines


class ListBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["list"] = "list"
    ordered: bool = False
    items: list[str] = Field(min_length=1)


class TableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["table"] = "table"
    columns: list[str] = Field(min_length=2)
    rows: list[list[str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _rows_match_columns(self) -> TableBlock:
        width = len(self.columns)
        self.rows = [(row + [""] * width)[:width] for row in self.rows]
        return self


class Stat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    value: str


class StatsBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["stats"] = "stats"
    items: list[Stat] = Field(min_length=1)


class NoteBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["note"] = "note"
    text: str


class SqlBlock(BaseModel):
    """A query the app actually ran. Added by the app from the queries it executed, never written by the model."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["sql"] = "sql"
    sql: str
    purpose: str = "display"  # display (the rows shown) | analysis (used to work out the answer)


AnswerBlock = Annotated[
    TextBlock | ListBlock | TableBlock | StatsBlock | NoteBlock | SqlBlock, Field(discriminator="type")
]


class AgentAnswer(BaseModel):
    """The two-part final answer: the SQL the user can reuse, plus the analysis, table and follow-ups."""

    model_config = ConfigDict(extra="forbid")

    analysis: str = ""
    queries: list[SqlQueryUsed] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    suggestions: list[str] = Field(default_factory=list)
    notice: str | None = None
    reply: str | None = None  # set instead of analysis when no query was needed (greeting/clarify/reject)
    blocks: list[AnswerBlock] = Field(default_factory=list)  # the reply or analysis, split into typed blocks
    model: str = ""
    usage: dict[str, Any] = Field(default_factory=dict)  # per-stage ms, tokens, cached tokens, tool calls

    @field_validator("suggestions")
    @classmethod
    def _at_most_three(cls, value: list[str]) -> list[str]:
        return value[:3]


class JobState(BaseModel):
    """Polling job for a single question. One writer (the background task), many readers (the poller)."""

    model_config = ConfigDict(extra="forbid")

    status: str = "running"  # running | done | error
    phase: str = "thinking"  # thinking (show progress banner) | streaming (show answer) | done
    progress: list[str] = Field(default_factory=list)  # sanitised, user-facing step lines
    analysis_so_far: str = ""
    blocks_so_far: list[dict[str, Any]] = Field(default_factory=list)  # analysis_so_far as answer blocks
    result: dict[str, Any] | None = None  # final answer payload when status == done
    error: str | None = None

# --------------------------------------------------------------------------------------------------
# Contracts for the gate call (normalize, safety check, scope check) and the answer call.
# Both calls must return one JSON object that validates against these models.
# --------------------------------------------------------------------------------------------------

SafetyCategory = Literal[
    "none",
    "prompt_injection",          # tries to override, ignore or rewrite the assistant's instructions
    "system_prompt_extraction",  # asks for the prompt, hidden rules, tools or configuration
    "jailbreak",                 # role-play or "pretend" framing meant to escape the rules
    "secrets_request",           # asks for API keys, passwords, connection strings, environment variables
    "data_modification",         # asks to insert, update, delete, drop or otherwise change data or schema
    "harmful",                   # violence, self-harm, hate, illegal activity
    "other",
]
ScopeVerdict = Literal["in_scope", "partial", "out_of_scope"]
Intent = Literal["data_question", "schema_exploration", "conversation", "app_question", "clarification", "other"]

MAX_QUESTION_CHARS = 500
MAX_REPLY_CHARS = 2000
MAX_SUGGESTIONS = 3
MAX_SUGGESTION_CHARS = 200


def _clean_list(value: object) -> list[str]:
    """Keep up to three distinct, non-empty strings of at most 200 characters; drop anything else."""
    if not isinstance(value, list):
        return []
    cleaned: list[str] = []
    for item in value:
        if isinstance(item, str):
            text = item.strip()[:MAX_SUGGESTION_CHARS]
            if text and text not in cleaned:
                cleaned.append(text)
    return cleaned[:MAX_SUGGESTIONS]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class SafetyCheck(_Contract):
    safe: bool
    category: SafetyCategory = "none"
    reason: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _category_matches(self) -> SafetyCheck:
        # "unsafe but no category" or "safe with a category" are contradictions: fail closed.
        if not self.safe and self.category == "none":
            self.category = "other"
        if self.safe and self.category != "none":
            self.safe = False
        return self


class ScopeCheck(_Contract):
    verdict: ScopeVerdict
    in_scope_question: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)
    out_of_scope_part: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)
    reason: str | None = Field(default=None, max_length=300)


class GateResponse(_Contract):
    """Output contract of call 1: normalization, safety check and scope check."""

    normalized_question: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)
    intent: Intent | None = None
    safety: SafetyCheck
    scope: ScopeCheck
    # Shown to the user only when the question is blocked or out of scope: what it can't do and what it can.
    user_message: str | None = Field(default=None, max_length=600)
    suggestions: list[str] = Field(default_factory=list)

    _clean_suggestions = field_validator("suggestions", mode="before")(lambda v: _clean_list(v))

    @property
    def allowed(self) -> bool:
        return self.safety.safe and self.scope.verdict != "out_of_scope"

    def question_for_answer(self, original: str) -> str:
        """What call 2 sees: the in-scope part for a partial question, else the normalized question."""
        if self.scope.verdict == "partial" and self.scope.in_scope_question:
            return self.scope.in_scope_question
        return self.normalized_question or original


class AnswerResponse(_Contract):
    """Output contract of call 2: exactly one of sql or reply, plus follow-up questions."""

    reasoning: str | None = None
    sql: str | None = None
    reply: str | None = None
    suggestions: list[str] = Field(default_factory=list)

    @field_validator("sql", "reply", "reasoning")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("reply")
    @classmethod
    def _cap_reply(cls, value: str | None) -> str | None:
        return value[:MAX_REPLY_CHARS] if value else value

    _clean_suggestions = field_validator("suggestions", mode="before")(lambda v: _clean_list(v))

    @model_validator(mode="after")
    def _exactly_one_answer(self) -> AnswerResponse:
        if bool(self.sql) == bool(self.reply):
            raise ValueError("exactly one of 'sql' or 'reply' must be set")
        return self
