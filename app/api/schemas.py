"""HTTP request/response models (DTOs). Kept separate from domain entities on purpose."""

from typing import Any

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, examples=["Top 3 products by revenue"])


class QueryResponse(BaseModel):
    question: str
    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    cached: bool
    model: str
    notice: str | None = None
    reply: str | None = None
    suggestions: list[str] = []
    scope_note: str | None = None  # set when only part of the question was in scope
    guard: dict[str, Any] | None = None  # the gate's verdict: safe, category, scope, intent
    knowledge_chunks: int | None = None  # knowledge-base passages added to the prompt (RAG on)
    timings_ms: dict[str, int] = {}
    prompt_version: str | None = None


class ErrorResponse(BaseModel):
    error: str
    detail: str


class HealthResponse(BaseModel):
    status: str
    llm: bool
    redis: bool | None = None
