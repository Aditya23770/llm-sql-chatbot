"""Pydantic contracts validated at module boundaries.

Domain entities (app/domain/entities.py) stay as plain dataclasses for the core flow. These models are
used where data crosses a seam that benefits from validation: the config files on disk, the agentic
loop's internal messages, and the final answer shape. A break then localises to the exact boundary.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    def from_file(cls, path: Path) -> "SchemaRules":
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
    def passed(cls) -> "RuleCheckResult":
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
    model: str = ""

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
    result: dict[str, Any] | None = None  # final answer payload when status == done
    error: str | None = None
