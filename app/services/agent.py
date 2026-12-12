"""The agentic text-to-SQL pipeline (Stage 1 normalize/guardrail -> Stage 2 ReAct loop -> streamed answer).

Depends only on ports, so the model server, database, cache and stores stay swappable. The loop is our
own (no agent framework): each gather turn is parsed, its SQL is SQLGuard-checked then rule-engine-checked
then executed, and the observation is fed back. After at most `max_tool_calls` steps the final analysis is
streamed. Progress lines and the streamed answer are written to a JobSink for the polling endpoint.
"""

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import replace
from typing import Any

from app.core.exceptions import SQLGenerationError, UnsafeSQLError
from app.domain.contracts import (
    AgentAnswer,
    MemoryTurn,
    NormalizedQuery,
    SqlBlock,
    SqlQueryUsed,
)
from app.domain.entities import Completion, DatabaseSchema, ModelConfig, RuntimeConfig, Table
from app.domain.ports import (
    ConfigRepository,
    ConversationMemory,
    KnowledgeBase,
    LLMClient,
    QueryExecutor,
    SchemaRepository,
)
from app.services.agent_prompts import (
    ANSWER_INSTRUCTION,
    CONVERSATION_INSTRUCTION,
    FOLLOWUP_INSTRUCTION,
    OVERVIEW_INSTRUCTION,
    agent_system_prompt,
    agent_user_message,
    conversation_system_prompt,
    conversation_user_message,
    normalizer_prompt,
    normalizer_user_message,
    overview_notes_message,
    overview_system_prompt,
    overview_user_message,
    render_catalog,
)
from app.services.agent_protocol import answer_source, extract_analysis, extract_suggestions, parse_action
from app.services.guardrails.sql_guard import SQLGuard
from app.services.parsing.answer_blocks import parse_blocks
from app.services.presentation import present_blocks, present_table
from app.services.prompting.prompt_builder import PromptBuilder
from app.services.sql_rule_engine import SqlRuleEngine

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
_STREAM_FLUSH_CHARS = 40
# Queries were tried but none returned data: say what could not be found, without figures.
_NO_DATA_NOTE = (
    "No query returned data for this question. Do not state any figures. Say plainly what you could not find, "
    "and ask one short question that would help, then give the suggestions block."
)
# The model decided no data was needed: reply naturally, never "no data was found".
_NO_QUERY_NOTE = (
    "No data was needed for this message. Reply naturally in your own voice, do not state figures from the "
    "data, and do not say that nothing was found or that no query ran. Then give the suggestions block."
)
_CONVERSATION_TABLES = 3  # tables picked at random to ground explore / chat replies
_CONVERSATION_STATUS = {
    "explore": "Picking a few things worth exploring",
    "chat": "Thinking about that",
    "overview": "Gathering every table and column",
}
_CONVERSATION_KINDS = ("explore", "chat", "overview")
# A full tour of the schema runs longer than an ordinary answer, so it gets a bigger output budget.
_OVERVIEW_FETCH_TURNS = 2   # lookups the model may make for detailed table notes before it explains
_OVERVIEW_NOTE_CHARS = 1500  # per table, so all 19 notes still fit comfortably
_NOTHING_NEW_NOTE = "(You already have the detail for those tables. Explain now.)"
_OVERVIEW_MAX_TOKENS = 4096
_OVERVIEW_TIMEOUT_SECONDS = 120.0
_WHOLE_SCHEMA_WORDS = re.compile(r"\b(all|every|each|whole|entire|full|complete)\b", re.IGNORECASE)
def _sql_key(sql: str) -> str:
    """Whitespace-, case- and semicolon-insensitive form of a query, used to spot repeats."""
    return " ".join(sql.strip().rstrip(";").split()).lower()


_EMPTY_ANSWER = "I couldn't put an answer together for that. Could you rephrase or narrow the question?"


class JobSink:
    """Where progress, the streamed answer, and the final result go. No-op by default (synchronous path)."""

    async def progress(self, line: str) -> None: ...
    async def set_phase(self, phase: str) -> None: ...
    async def stream_source(self, answer_so_far: str) -> None:
        """The answer with its block tags, sent just before stream(); the job sink turns it into blocks."""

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
        memory_window: int = 2,
        rng: random.Random | None = None,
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
        self._rng = rng or random.Random()

    async def run(self, question: str, session_id: str = "", sink: JobSink | None = None) -> AgentAnswer:
        sink = sink or JobSink()
        try:
            return await self._run(question, session_id, sink)
        except Exception:  # the loop must fail cleanly, never leak internals
            logger.exception("agent run failed")
            await sink.fail("Something went wrong while answering. Please try again.")
            return AgentAnswer(reply="Something went wrong while answering. Please try again.")

    async def _run(self, question: str, session_id: str, sink: JobSink) -> AgentAnswer:
        started = time.perf_counter()
        usage = _Usage()
        config = await self._config.get_runtime_config()
        memory = await self._memory.recent(session_id, self._window)

        await sink.progress(_opening_line(config.landing.loader_lines))
        normalized = await self._normalize(question, config, memory, usage)
        if normalized.decision != "allow":
            reply = normalized.message or "I can only answer questions about this data."
            answer = _with_blocks(AgentAnswer(reply=reply, usage=usage.report(started)))
            await self._remember(session_id, question, "", answer.reply or "")
            await self._finish(sink, question, answer)
            return answer

        if normalized.kind in _CONVERSATION_KINDS:
            answer = await self._converse(normalized.normalized, normalized.kind, config, sink, usage, memory)
            answer = _with_blocks(answer.model_copy(update={"usage": usage.report(started)}))
            await self._remember(session_id, question, "", answer.analysis)
            await self._finish(sink, question, answer)
            return answer

        answer = await self._reason(normalized.normalized, config, sink, usage)
        answer = _with_blocks(answer.model_copy(update={"usage": usage.report(started)}))
        await self._remember(session_id, question, _display_sql(answer), answer.analysis)
        await self._finish(sink, question, answer)
        return answer

    # -- Stage 1 -----------------------------------------------------------------------------------

    async def _normalize(self, question: str, config: RuntimeConfig, memory: list[MemoryTurn],
                         usage: "_Usage") -> NormalizedQuery:
        model = config.model
        messages = [{"role": "system", "content": normalizer_prompt(config.prompt)},
                    {"role": "user", "content": normalizer_user_message(question, memory)}]
        started = time.perf_counter()
        try:
            completion = await self._llm.complete_messages(
                messages, model.normalize.generation(), timeout=model.normalize.timeout_seconds,
                model=model.name or None,
            )
        except Exception:
            usage.add("normalize", started)
            return NormalizedQuery(original=question, normalized=question, decision="allow")  # fail open
        usage.add("normalize", started, completion)
        return _parse_normalized(question, completion.text)

    # -- Conversation (explore / chat: nothing is queried) -----------------------------------------

    async def _converse(self, message: str, kind: str, config: RuntimeConfig, sink: JobSink,
                        usage: "_Usage", memory: list[MemoryTurn] | None = None) -> AgentAnswer:
        await sink.progress(_CONVERSATION_STATUS.get(kind, _CONVERSATION_STATUS["chat"]))
        schema = await self._schema.get_schema()
        if kind == "overview":
            return await self._tour(message, schema, config, sink, usage)
        memory = memory or []
        # Mid-conversation, "what can you do?" builds on what they already asked; a newcomer gets the tour.
        followup = kind == "explore" and bool(memory)
        guide = "explore_followup" if followup else kind
        started = time.perf_counter()
        related = await self.related_tables(schema, memory) if followup else []
        tables = self.pick_tables(schema, _CONVERSATION_TABLES, prefer=related)
        notes = await asyncio.gather(*(self._table_note(table) for table in tables))
        usage.add("retrieve", started)
        messages = [
            {"role": "system", "content": conversation_system_prompt(config.prompt, guide)},
            {"role": "user", "content": conversation_user_message(message, list(zip(
                [t.name for t in tables], notes, strict=True)), memory=memory, related=bool(related))},
        ]
        instruction = FOLLOWUP_INSTRUCTION if followup else CONVERSATION_INSTRUCTION
        analysis, suggestions, blocks = await self._stream_answer(messages, config.model, sink, usage,
                                                                  instruction=instruction)
        return AgentAnswer(analysis=analysis, blocks=blocks, suggestions=suggestions, model=config.model.name)

    async def _tour(self, message: str, schema: DatabaseSchema, config: RuntimeConfig, sink: JobSink,
                    usage: "_Usage") -> AgentAnswer:
        """A question about the tables and columns themselves (not the data in them). The model sees a short
        catalog of every table and its column names, then decides whether it needs the detailed notes from
        the knowledge base (column meanings, example values) and for which tables, before it explains."""
        model = config.model
        messages = [
            {"role": "system", "content": overview_system_prompt(config.prompt)},
            {"role": "user", "content": overview_user_message(message, render_catalog(schema), len(schema.tables))},
        ]
        by_name = {t.name.lower(): t for t in schema.tables}
        fetched: set[str] = set()
        for step in range(_OVERVIEW_FETCH_TURNS):
            completion = await self._gather_turn(messages, model, usage)
            if completion is None:
                break
            messages.append({"role": "assistant", "content": completion.text})
            action = parse_action(completion.text)
            await sink.progress(_safe_status(action.status, step))
            if action.kind != "fetch":
                break
            wanted = self.fetch_targets(action.fetch, schema) or []
            wanted = [t for t in wanted if t.name.lower() not in fetched]
            if not wanted:
                messages.append({"role": "user", "content": _NOTHING_NEW_NOTE})
                break
            started = time.perf_counter()
            notes = await asyncio.gather(*(self._table_note(table, limit=_OVERVIEW_NOTE_CHARS) for table in wanted))
            usage.add("retrieve", started)
            usage.knowledge_chunks += len(wanted)
            fetched.update(t.name.lower() for t in wanted)
            messages.append({"role": "user", "content": overview_notes_message(
                [(t.name, note) for t, note in zip(wanted, notes, strict=True)])})
            if len(fetched) >= len(by_name):
                break
        model = replace(model, answer=replace(
            model.answer,
            max_tokens=max(model.answer.max_tokens, _OVERVIEW_MAX_TOKENS),
            timeout_seconds=max(model.answer.timeout_seconds or 0, _OVERVIEW_TIMEOUT_SECONDS),
        ))
        analysis, suggestions, blocks = await self._stream_answer(messages, model, sink, usage,
                                                                  instruction=OVERVIEW_INSTRUCTION)
        return AgentAnswer(analysis=analysis, blocks=blocks, suggestions=suggestions, model=config.model.name)

    @staticmethod
    def fetch_targets(request: str, schema: DatabaseSchema) -> list[Table]:
        """Which tables a <fetch> asks for: "all" (or every, everything) means every table; otherwise the
        tables it names, matched loosely (spaces for underscores, singular forms)."""
        tables = list(schema.tables)
        if _WHOLE_SCHEMA_WORDS.search(request) or "everything" in request.lower():
            return tables
        text = f" {re.sub(r'[^a-z0-9]+', ' ', request.lower())} "
        return [t for t in tables if any(f" {form} " in text for form in _table_forms(t.name))]

    def pick_tables(self, schema: DatabaseSchema, count: int, prefer: list[Table] | None = None) -> list[Table]:
        """A different handful of tables each time, so replies to "what can you do?" never read the same.
        Tables in `prefer` (related to what they already asked) come first, leaving room for one fresh angle."""
        tables = list(schema.tables)
        count = min(count, len(tables))
        chosen = list((prefer or [])[: max(count - 1, 0)])
        rest = [t for t in tables if t not in chosen]
        return chosen + self._rng.sample(rest, count - len(chosen))

    async def related_tables(self, schema: DatabaseSchema, memory: list[MemoryTurn]) -> list[Table]:
        """Tables the earlier questions touched, read from their queries, else found through the knowledge base."""
        by_name = {t.name.lower(): t for t in schema.tables}
        found: list[Table] = []
        for turn in reversed(memory):
            for word in re.findall(r"[a-z_][a-z0-9_]*", turn.sql.lower()):
                table = by_name.get(word)
                if table is not None and table not in found:
                    found.append(table)
        if found or self._kb is None:
            return found
        try:
            chunks = await self._kb.search(" ".join(t.question for t in memory), 4)
        except Exception:  # retrieval is best effort
            return []
        for chunk in chunks:
            for name, table in by_name.items():
                if name in chunk.heading.lower() and table not in found:
                    found.append(table)
        return found

    async def _table_note(self, table: Table, limit: int = 1200) -> str:
        """The table's note from the knowledge base (the RAG index), else its columns from the live schema."""
        if self._kb is not None:
            try:
                chunks = await self._kb.search(f"Table {table.name}", 3)
            except Exception:  # retrieval is best effort; the schema is always there
                chunks = []
            for chunk in chunks:
                if table.name.lower() in chunk.heading.lower():
                    return chunk.content[:limit]
        return PromptBuilder().render_schema(DatabaseSchema((table,)))[:limit]

    # -- Stage 2 -----------------------------------------------------------------------------------

    async def _reason(self, normalized: str, config: RuntimeConfig, sink: JobSink, usage: "_Usage") -> AgentAnswer:
        model = config.model
        schema = await self._schema.get_schema()
        started = time.perf_counter()
        knowledge = await self._kb.search(normalized, self._top_k) if self._kb else []
        usage.add("retrieve", started)
        usage.knowledge_chunks = len(knowledge)
        messages = [
            {"role": "system", "content": agent_system_prompt(config.prompt, schema)},
            {"role": "user", "content": agent_user_message(normalized, knowledge)},
        ]

        queries: list[SqlQueryUsed] = []
        display_columns: list[str] = []
        display_rows: list[dict] = []
        truncated = False
        model_name = model.name
        guard = SQLGuard(max_rows=self._row_cap)
        seen_sql: set[str] = set()
        attempted_sql = False

        for step in range(self._max_calls):
            completion = await self._gather_turn(messages, model, usage)
            if completion is None:  # the model returned nothing twice: stop rather than pretend it finished
                usage.stalled = True
                break
            model_name = completion.model or model_name
            messages.append({"role": "assistant", "content": completion.text})
            action = parse_action(completion.text)
            await sink.progress(_safe_status(action.status, step))

            if action.kind == "ready":
                break
            if action.kind == "fetch":
                started = time.perf_counter()
                messages.append({"role": "user", "content": await self._fetch_observation(action.fetch, schema)})
                usage.add("retrieve", started)
                continue

            # action.kind == "sql"
            key = _sql_key(action.sql)
            if key in seen_sql and queries:  # the model is repeating itself: it already has this result, so answer
                break
            seen_sql.add(key)
            attempted_sql = True
            usage.tool_calls += 1
            observation, cols, rows, trunc = await self._run_sql(action.sql, guard, usage)
            messages.append({"role": "user", "content": observation})
            if cols is not None:
                queries.append(SqlQueryUsed(purpose=action.purpose, sql=action.sql.rstrip(";") + ";"))
                if action.purpose == "display":
                    display_columns, display_rows, truncated = cols, rows, trunc

        if not queries:
            # Only a deliberate <ready/> with no query attempt means "no data needed"; a stall or failed
            # queries on a data question still must not invent figures.
            no_data_needed = not attempted_sql and not usage.stalled
            messages.append({"role": "user", "content": _NO_QUERY_NOTE if no_data_needed else _NO_DATA_NOTE})
        analysis, suggestions, blocks = await self._stream_answer(messages, model, sink, usage)
        shown_columns, shown_rows = present_table(display_columns, display_rows)
        return AgentAnswer(
            analysis=analysis,
            blocks=blocks,
            queries=queries,
            columns=shown_columns,
            rows=shown_rows,
            row_count=len(display_rows),
            truncated=truncated,
            suggestions=suggestions,
            model=model_name,
        )

    async def _gather_turn(self, messages: list[dict], model: ModelConfig, usage: "_Usage") -> Completion | None:
        """One Phase A turn. An empty reply (a reasoning model that spent its budget thinking) is retried once;
        a second empty reply returns None so the loop never mistakes silence for 'done'."""
        for _ in range(2):
            started = time.perf_counter()
            completion = await self._llm.complete_messages(
                messages, model.reason.generation(), timeout=model.reason.timeout_seconds, model=model.name or None,
            )
            usage.add("reason", started, completion)
            if completion.text.strip():
                return completion
        return None

    async def _run_sql(self, sql: str, guard: SQLGuard, usage: "_Usage | None" = None):
        """Returns (observation_for_model, columns|None, rows, truncated). columns is None when it did not run."""
        try:
            safe = guard.sanitize(sql)
        except (SQLGenerationError, UnsafeSQLError) as exc:
            return f"That query was not accepted: {exc}. Write a single read-only SELECT.", None, [], False
        check = self._rules.check(safe)
        if not check.ok:
            reasons = "; ".join(check.reasons)
            return f"That query was rejected by validation: {reasons}. Fix it and try again.", None, [], False
        started = time.perf_counter()
        try:
            columns, rows = await self._executor.fetch(safe, self._row_cap)
        except Exception as exc:
            if usage is not None:
                usage.add("sql", started)
            return f"The query failed to run: {exc}. Try a different query.", None, [], False
        if usage is not None:
            usage.add("sql", started)
        truncated = len(rows) >= self._row_cap
        observation = _format_observation(columns, rows, truncated)
        return observation, columns, rows, truncated

    async def _fetch_observation(self, topic: str, schema: DatabaseSchema) -> str:
        """The lookup tool for the data agent: detailed notes (column meanings, typical values) for the tables
        it names, or for every table on "all"; any other topic is searched in the knowledge base."""
        tables = self.fetch_targets(topic, schema)
        if tables:
            notes = await asyncio.gather(*(self._table_note(t, limit=_OVERVIEW_NOTE_CHARS) for t in tables))
            return overview_notes_message([(t.name, note) for t, note in zip(tables, notes, strict=True)])
        if self._kb is not None:
            try:
                chunks = await self._kb.search(topic, max(self._top_k, 4))
            except Exception:  # retrieval is best effort
                chunks = []
            if chunks:
                body = "\n\n".join(f"[{c.heading}]\n{c.content[:_OVERVIEW_NOTE_CHARS]}" for c in chunks)
                return f"## Notes found for '{topic}'\n{body}"
        return f"(No extra detail available for '{topic}'. Use the schema already given.)"

    async def _stream_answer(self, messages: list[dict], model: ModelConfig, sink: JobSink, usage: "_Usage",
                             instruction: str = ANSWER_INSTRUCTION):
        messages.append({"role": "user", "content": instruction})
        full, buffer, first = "", "", True
        started = time.perf_counter()
        async for piece in self._llm.stream_messages(
            messages, model.answer.generation(), timeout=model.answer.timeout_seconds, model=model.name or None,
        ):
            if first and piece.strip():
                # The progress banner stops at the first answer token, not before.
                usage.first_token_ms = _ms(usage.started)
                await sink.set_phase("streaming")
                first = False
            full += piece
            buffer += piece
            if len(buffer) >= _STREAM_FLUSH_CHARS:
                await sink.stream_source(answer_source(full))
                await sink.stream(extract_analysis(full))
                buffer = ""
        usage.add("answer", started)
        analysis = extract_analysis(full) or _EMPTY_ANSWER
        blocks = parse_blocks(answer_source(full)) if extract_analysis(full) else parse_blocks(_EMPTY_ANSWER)
        if first:
            await sink.set_phase("streaming")
        await sink.stream_source(answer_source(full) or _EMPTY_ANSWER)
        await sink.stream(analysis)
        return analysis, extract_suggestions(full), blocks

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


def _with_blocks(answer: AgentAnswer) -> AgentAnswer:
    """The answer's typed blocks: the model's own (or the reply's), then one SQL block per query that ran."""
    blocks = present_blocks(list(answer.blocks) or parse_blocks(answer.reply or answer.analysis or _EMPTY_ANSWER))
    blocks += [SqlBlock(sql=q.sql, purpose=q.purpose) for q in answer.queries]
    return answer.model_copy(update={"blocks": blocks})


def _parse_normalized(question: str, text: str) -> NormalizedQuery:
    decision = _tag(text, "decision").lower() or "allow"
    if decision not in ("allow", "reject", "clarify"):
        decision = "allow"
    kind = _tag(text, "kind").lower() or "data"
    if kind not in ("data", *_CONVERSATION_KINDS):
        kind = "data"  # unsure means look it up: a wrong "chat" would skip real data
    normalized = _tag(text, "normalized") or question
    message = _tag(text, "message")
    return NormalizedQuery(original=question, normalized=normalized, decision=decision, kind=kind, message=message)


def _table_forms(name: str) -> set[str]:
    """How a table might be named in a message: appointment_diagnoses, appointment diagnoses, singular."""
    spaced = name.lower().replace("_", " ")
    forms = {spaced}
    if spaced.endswith("ies"):
        forms.add(spaced[:-3] + "y")
    elif spaced.endswith("s"):
        forms.add(spaced[:-1])
    return forms


def _tag(text: str, name: str) -> str:
    match = re.search(rf"<{name}>(.*?)(?:</{name}>|$)", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _opening_line(lines: tuple[str, ...]) -> str:
    """A random first loader line from the config, so the wait reads differently each time."""
    return random.choice(lines) if lines else _GENERIC_STEPS[0]


def _safe_status(raw: str, step: int) -> str:
    """Keep the model's status line only if it leaks no internals; else a generic phase label."""
    if raw and not _BANNED.search(raw):
        return raw
    return _GENERIC_STEPS[min(step, len(_GENERIC_STEPS) - 1)]


def _format_observation(columns: list[str], rows: list[dict], truncated: bool, sample: int = _MODEL_SAMPLE_ROWS) -> str:
    total = len(rows)
    shown = rows[:sample]
    note = f"{total} row(s)" + (" (capped)" if truncated else "")
    body = json.dumps(shown, default=str, ensure_ascii=False)
    more = "" if total <= sample else f" Showing the first {sample}; the user sees up to the full cap."
    return f"Result: {note}. Columns: {columns}. Sample rows: {body}.{more}"


def _display_sql(answer: AgentAnswer) -> str:
    for q in answer.queries:
        if q.purpose == "display":
            return q.sql
    return answer.queries[0].sql if answer.queries else ""


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


class _Usage:
    """Per-question cost and latency, reported on every answer (and in the evals)."""

    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.stages: dict[str, int] = {}
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cached_tokens = 0
        self.tool_calls = 0
        self.knowledge_chunks = 0
        self.first_token_ms: int | None = None
        self.stalled = False

    def add(self, stage: str, started: float, completion: Completion | None = None) -> None:
        self.stages[f"{stage}_ms"] = self.stages.get(f"{stage}_ms", 0) + _ms(started)
        if completion is not None:
            self.calls += 1
            self.input_tokens += completion.input_tokens
            self.output_tokens += completion.output_tokens
            self.cached_tokens += completion.cached_tokens

    def report(self, started: float) -> dict[str, Any]:
        report: dict[str, Any] = {
            **self.stages,
            "total_ms": _ms(started),
            "llm_calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "tool_calls": self.tool_calls,
            "knowledge_chunks": self.knowledge_chunks,
        }
        if self.first_token_ms is not None:
            report["first_token_ms"] = self.first_token_ms
        if self.stalled:
            report["stalled"] = True
        return report
