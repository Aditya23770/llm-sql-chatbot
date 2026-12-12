"""The agentic text-to-SQL pipeline (Stage 1 normalize/guardrail -> Stage 2 ReAct loop -> streamed answer).

Depends only on ports, so the model server, database, cache and stores stay swappable. The loop is our
own (no agent framework): each gather turn is parsed, its SQL is SQLGuard-checked then rule-engine-checked
then executed, and the observation is fed back. After at most `max_tool_calls` steps the final analysis is
streamed. Progress lines and the streamed answer are written to a JobSink for the polling endpoint.
"""

import logging
import re
import time
from typing import Any

from app.domain.contracts import (
    AgentAnswer,
    JobState,
    MemoryTurn,
    NormalizedQuery,
    SqlQueryUsed,
)
from app.domain.entities import ModelConfig, RuntimeConfig
from app.domain.ports import (
    ConfigRepository,
    ConversationMemory,
    KnowledgeBase,
    LLMClient,
    QueryExecutor,
    SchemaRepository,
)
from app.services.agent_prompts import ANSWER_INSTRUCTION, agent_system_prompt, normalizer_prompt
from app.services.agent_protocol import extract_analysis, extract_suggestions, parse_action
from app.services.sql_guard import SQLGuard
from app.services.sql_rule_engine import SqlRuleEngine
from app.core.exceptions import SQLGenerationError, UnsafeSQLError

logger = logging.getLogger(__name__)

# Phrases a user-facing progress line must never contain (tools, infra, models, SQL internals).
_BANNED = re.compile(
    r"\b(sql|select|insert|update|delete|join|cte|window function|pgvector|vector|embedding|together|"
    r"gemini|openai|llm|redis|httpx|sqlglot|api key|api|token|prompt|schema)\b",
    re.IGNORECASE,
)
_GENERIC_STEPS = [
    "Understanding your question",
    "Finding the right information",
    "Working through the numbers",
    "Double-checking the results",
    "Putting your answer together",
]
_MODEL_SAMPLE_ROWS = 5  # rows from a display query fed back to the model (the user sees up to the full cap)


class JobSink:
    """Where progress, the streamed answer, and the final result go. No-op by default (synchronous path)."""

    async def progress(self, line: str) -> None: ...
    async def set_phase(self, phase: str) -> None: ...
    async def stream(self, analysis_so_far: str) -> None: ...
    async def finish(self, result: dict[str, Any]) -> None: ...
    async def fail(self, message: str) -> None: ...


class AgentService:
    def __init__(
        self,
        llm: LLMClient,
        schema_repository: SchemaRepository,
        executor: QueryExecutor,
        rule_engine: SqlRuleEngine,
        config_repository: ConfigRepository,
        memory: ConversationMemory,
        knowledge_base: KnowledgeBase | None = None,
        knowledge_top_k: int = 4,
        max_tool_calls: int = 5,
        result_row_cap: int = 50,
        memory_window: int = 3,
    ) -> None:
        self._llm = llm
        self._schema = schema_repository
        self._executor = executor
        self._rules = rule_engine
        self._config = config_repository
        self._memory = memory
        self._kb = knowledge_base
        self._top_k = knowledge_top_k
        self._max_calls = max_tool_calls
        self._row_cap = result_row_cap
        self._window = memory_window

    async def run(self, question: str, session_id: str = "", sink: JobSink | None = None) -> AgentAnswer:
        sink = sink or JobSink()
        try:
            return await self._run(question, session_id, sink)
        except Exception as exc:  # the loop must fail cleanly, never leak internals
            logger.exception("agent run failed")
            await sink.fail("Something went wrong while answering. Please try again.")
            return AgentAnswer(reply="Something went wrong while answering. Please try again.")

    async def _run(self, question: str, session_id: str, sink: JobSink) -> AgentAnswer:
        config = await self._config.get_runtime_config()
        memory = await self._memory.recent(session_id, self._window)

        await sink.progress(_GENERIC_STEPS[0])
        normalized = await self._normalize(question, config, memory)
        if normalized.decision != "allow":
            answer = AgentAnswer(reply=normalized.message or "I can only answer questions about this data.")
            await self._remember(session_id, question, "", answer.reply or "")
            await self._finish(sink, question, answer)
            return answer

        answer = await self._reason(normalized.normalized, config, sink)
        await self._remember(session_id, question, _display_sql(answer), answer.analysis)
        await self._finish(sink, question, answer)
        return answer

    # -- Stage 1 -----------------------------------------------------------------------------------

    async def _normalize(self, question: str, config: RuntimeConfig, memory: list[MemoryTurn]) -> NormalizedQuery:
        model = config.model
        system = normalizer_prompt(config.prompt, memory)
        try:
            completion = await self._llm.complete_messages(
                [{"role": "system", "content": system}, {"role": "user", "content": question}],
                model.normalize.generation(), timeout=model.normalize.timeout_seconds, model=model.name or None,
            )
        except Exception:
            return NormalizedQuery(original=question, normalized=question, decision="allow")  # fail open
        return _parse_normalized(question, completion.text)

    # -- Stage 2 -----------------------------------------------------------------------------------

    async def _reason(self, normalized: str, config: RuntimeConfig, sink: JobSink) -> AgentAnswer:
        model = config.model
        schema = await self._schema.get_schema()
        knowledge = await self._kb.search(normalized, self._top_k) if self._kb else []
        messages = [
            {"role": "system", "content": agent_system_prompt(config.prompt, schema, knowledge)},
            {"role": "user", "content": f"Question: {normalized}"},
        ]

        queries: list[SqlQueryUsed] = []
        display_columns: list[str] = []
        display_rows: list[dict] = []
        truncated = False
        model_name = model.name
        guard = SQLGuard(max_rows=self._row_cap)

        for step in range(self._max_calls):
            completion = await self._llm.complete_messages(
                messages, model.reason.generation(), timeout=model.reason.timeout_seconds, model=model.name or None,
            )
            model_name = completion.model or model_name
            messages.append({"role": "assistant", "content": completion.text})
            action = parse_action(completion.text)
            await sink.progress(_safe_status(action.status, step))

            if action.kind == "ready":
                break
            if action.kind == "fetch":
                messages.append({"role": "user", "content": self._fetch_observation(action.fetch)})
                continue

            # action.kind == "sql"
            observation, cols, rows, trunc = await self._run_sql(action.sql, guard)
            messages.append({"role": "user", "content": observation})
            if cols is not None:
                queries.append(SqlQueryUsed(purpose=action.purpose, sql=action.sql.rstrip(";") + ";"))
                if action.purpose == "display":
                    display_columns, display_rows, truncated = cols, rows, trunc

        analysis, suggestions = await self._stream_answer(messages, model, sink)
        return AgentAnswer(
            analysis=analysis,
            queries=queries,
            columns=display_columns,
            rows=display_rows,
            row_count=len(display_rows),
            truncated=truncated,
            suggestions=suggestions,
            model=model_name,
        )

    async def _run_sql(self, sql: str, guard: SQLGuard):
        """Returns (observation_for_model, columns|None, rows, truncated). columns is None when it did not run."""
        try:
            safe = guard.sanitize(sql)
        except (SQLGenerationError, UnsafeSQLError) as exc:
            return f"That query was not accepted: {exc}. Write a single read-only SELECT.", None, [], False
        check = self._rules.check(safe)
        if not check.ok:
            reasons = "; ".join(check.reasons)
            return f"That query was rejected by validation: {reasons}. Fix it and try again.", None, [], False
        try:
            columns, rows = await self._executor.fetch(safe, self._row_cap)
        except Exception as exc:
            return f"The query failed to run: {exc}. Try a different query.", None, [], False
        truncated = len(rows) >= self._row_cap
        observation = _format_observation(columns, rows, truncated)
        return observation, columns, rows, truncated

    def _fetch_observation(self, topic: str) -> str:
        return (f"(No extra detail available for '{topic}'. Use the schema already given.)")

    async def _stream_answer(self, messages: list[dict], model: ModelConfig, sink: JobSink):
        await sink.set_phase("streaming")
        messages.append({"role": "user", "content": ANSWER_INSTRUCTION})
        full, buffer = "", ""
        async for piece in self._llm.stream_messages(
            messages, model.answer.generation(), timeout=model.answer.timeout_seconds, model=model.name or None,
        ):
            full += piece
            buffer += piece
            if len(buffer) >= 40:
                await sink.stream(extract_analysis(full))
                buffer = ""
        analysis = extract_analysis(full)
        await sink.stream(analysis)
        return analysis, extract_suggestions(full)

    # -- shared ------------------------------------------------------------------------------------

    async def _remember(self, session_id: str, question: str, sql: str, analysis: str) -> None:
        if session_id:
            turn = MemoryTurn(question=question, sql=sql, analysis=analysis[:500])
            await self._memory.append(session_id, turn, self._window)

    async def _finish(self, sink: JobSink, question: str, answer: AgentAnswer) -> None:
        payload = answer.model_dump()
        payload["question"] = question
        await sink.set_phase("done")
        await sink.finish(payload)


def _parse_normalized(question: str, text: str) -> NormalizedQuery:
    decision = _tag(text, "decision").lower() or "allow"
    if decision not in ("allow", "reject", "clarify"):
        decision = "allow"
    normalized = _tag(text, "normalized") or question
    message = _tag(text, "message")
    return NormalizedQuery(original=question, normalized=normalized, decision=decision, message=message)


def _tag(text: str, name: str) -> str:
    match = re.search(rf"<{name}>(.*?)(?:</{name}>|$)", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _safe_status(raw: str, step: int) -> str:
    """Keep the model's status line only if it leaks no internals; else a generic phase label."""
    if raw and not _BANNED.search(raw):
        return raw
    return _GENERIC_STEPS[min(step, len(_GENERIC_STEPS) - 1)]


def _format_observation(columns: list[str], rows: list[dict], truncated: bool, sample: int = _MODEL_SAMPLE_ROWS) -> str:
    total = len(rows)
    shown = rows[:sample]
    note = f"{total} row(s)" + (" (capped)" if truncated else "")
    import json as _json

    body = _json.dumps(shown, default=str, ensure_ascii=False)
    more = "" if total <= sample else f" Showing the first {sample}; the user sees up to the full cap."
    return f"Result: {note}. Columns: {columns}. Sample rows: {body}.{more}"


def _display_sql(answer: AgentAnswer) -> str:
    for q in answer.queries:
        if q.purpose == "display":
            return q.sql
    return answer.queries[0].sql if answer.queries else ""
