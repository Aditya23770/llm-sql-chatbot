"""Pydantic contracts for the two model calls.

Call 1 (the gate) normalizes the question, checks it for safety and decides its scope.
Call 2 (the answer) writes either one SQL query or a plain-text reply, plus follow-up questions.
Both calls must return one JSON object that validates against these models; anything else is rejected.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    def _category_matches(self) -> "SafetyCheck":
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
    def _exactly_one_answer(self) -> "AnswerResponse":
        if bool(self.sql) == bool(self.reply):
            raise ValueError("exactly one of 'sql' or 'reply' must be set")
        return self
