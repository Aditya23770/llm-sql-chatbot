"""Unit tests for the agentic orchestrator, driven by a scripted fake LLM (no network)."""

from collections.abc import AsyncIterator

from app.domain.contracts import SchemaRules
from app.domain.entities import (
    Column,
    Completion,
    DatabaseSchema,
    GenerationOptions,
    ModelConfig,
    PromptConfig,
    RateLimitConfig,
    RuntimeConfig,
    Table,
)
from app.domain.ports import ConfigRepository, LLMClient, QueryExecutor, SchemaRepository
from app.infrastructure.memory.store import InMemoryConversationMemory
from app.services.agent import AgentService, JobSink
from app.services.sql_rule_engine import SqlRuleEngine

RULES = {
    "schema": "healthcare",
    "tables": {
        "appointments": {
            "description": "Visits.",
            "columns": {
                "appointment_id": {"data_type": "integer", "kind": "numeric", "nullable": False},
                "status": {"data_type": "text", "kind": "text", "nullable": False,
                           "allowed_values": ["scheduled", "completed", "cancelled", "no_show"]},
            },
        },
    },
}

SCHEMA = DatabaseSchema((
    Table("appointments", (Column("appointment_id", "integer"), Column("status", "text"))),
))


class ScriptedLLM(LLMClient):
    def __init__(self, turns: list[str], final: str) -> None:
        self.turns = list(turns)
        self.final = final
        self.message_log: list[list[dict]] = []
        self.last_answer_messages: list[dict] = []

    async def complete(self, system_prompt, user_message, options):  # pragma: no cover - unused
        return Completion(text="", model="scripted")

    async def complete_messages(self, messages, options, timeout=None, model=None):
        self.message_log.append(messages)
        return Completion(text=self.turns.pop(0), model="scripted-model", input_tokens=10, output_tokens=5,
                          cached_tokens=4)

    async def stream_messages(self, messages, options, timeout=None, model=None) -> AsyncIterator[str]:
        self.last_answer_messages = list(messages)
        for i in range(0, len(self.final), 8):
            yield self.final[i:i + 8]


class FakeSchema(SchemaRepository):
    async def get_schema(self):
        return SCHEMA


class FakeExecutor(QueryExecutor):
    def __init__(self):
        self.executed: list[str] = []

    async def fetch(self, sql, max_rows):
        self.executed.append(sql)
        return ["appointment_id"], [{"appointment_id": 1}, {"appointment_id": 2}]


class FakeConfig(ConfigRepository):
    async def get_runtime_config(self):
        return RuntimeConfig(
            prompt=PromptConfig(version="t", role="Hospital data.", reasoning_steps=(), rules=("Read only.",),
                                edge_cases=(), output_format="", few_shots=(), advisor=("Be helpful.",)),
            generation=GenerationOptions(),
            rate_limits=RateLimitConfig(),
            model=ModelConfig(),
        )


class CapturingSink(JobSink):
    def __init__(self):
        self.lines: list[str] = []
        self.phases: list[str] = []
        self.analysis: str | None = None
        self.result: dict | None = None
        self.failed: str | None = None

    async def progress(self, line): self.lines.append(line)
    async def set_phase(self, phase): self.phases.append(phase)
    async def stream(self, analysis_so_far): self.analysis = analysis_so_far
    async def finish(self, result): self.result = result
    async def fail(self, message): self.failed = message


def _service(llm, executor=None, memory=None):
    return AgentService(
        llm=llm,
        schema_repository=FakeSchema(),
        executor=executor or FakeExecutor(),
        rule_engine=SqlRuleEngine(SchemaRules.model_validate(RULES)),
        config_repository=FakeConfig(),
        memory=memory or InMemoryConversationMemory(ttl_seconds=100),
        knowledge_base=None,
        knowledge_top_k=0,
        max_tool_calls=5,
        result_row_cap=50,
        memory_window=3,
    )


FINAL = "Here is what the data shows.\n<suggestions>\nq one\nq two\nq three\n</suggestions>"


async def test_happy_path_runs_display_query_then_streams_answer():
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>list completed appointments</normalized><message></message>",
            '<status>Looking at visits</status><sql purpose="display">'
            "SELECT appointment_id FROM appointments WHERE status = 'completed';</sql>",
            "<status>All set</status><ready/>",
        ],
        final=FINAL,
    )
    executor = FakeExecutor()
    sink = CapturingSink()
    answer = await _service(llm, executor).run("show completed ones", session_id="s1", sink=sink)

    assert answer.analysis == "Here is what the data shows."
    assert answer.suggestions == ["q one", "q two", "q three"]
    assert [q.purpose for q in answer.queries] == ["display"]
    assert answer.row_count == 2 and answer.columns == ["appointment_id"]
    assert len(executor.executed) == 1
    assert sink.phases[-1] == "done" and "streaming" in sink.phases
    assert sink.result is not None and sink.result["question"] == "show completed ones"
    assert sink.failed is None


async def test_stage1_reject_returns_reply_without_sql():
    llm = ScriptedLLM(
        turns=["<decision>reject</decision><normalized>delete data</normalized>"
               "<message>I can only read data.</message>"],
        final=FINAL,
    )
    executor = FakeExecutor()
    answer = await _service(llm, executor).run("delete all appointments", session_id="s1")
    assert answer.reply == "I can only read data."
    assert answer.queries == [] and executor.executed == []


async def test_rule_violation_is_fed_back_and_bad_query_not_executed():
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>completed appointments</normalized><message></message>",
            '<sql purpose="display">SELECT appointment_id FROM appointments WHERE status = \'done\';</sql>',
            '<sql purpose="display">SELECT appointment_id FROM appointments WHERE status = \'completed\';</sql>',
            "<ready/>",
        ],
        final=FINAL,
    )
    executor = FakeExecutor()
    answer = await _service(llm, executor).run("completed ones", session_id="s1")
    # Only the corrected query runs; the bad-enum one is rejected before execution.
    assert len(executor.executed) == 1
    assert "'completed'" in answer.queries[0].sql


async def test_memory_is_written_after_a_turn():
    memory = InMemoryConversationMemory(ttl_seconds=100)
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>completed appointments</normalized><message></message>",
            '<sql purpose="display">SELECT appointment_id FROM appointments;</sql>',
            "<ready/>",
        ],
        final=FINAL,
    )
    await _service(llm, memory=memory).run("show them", session_id="s42")
    recent = await memory.recent("s42", 3)
    assert len(recent) == 1 and recent[0].question == "show them"
    assert recent[0].analysis.startswith("Here is what the data shows")


async def test_empty_reasoning_reply_is_retried_not_treated_as_done():
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>completed appointments</normalized><message></message>",
            "",  # a reasoning model that spent its budget thinking
            '<sql purpose="display">SELECT appointment_id FROM appointments;</sql>',
            "<ready/>",
        ],
        final=FINAL,
    )
    executor = FakeExecutor()
    answer = await _service(llm, executor).run("show them", session_id="s1")
    assert len(executor.executed) == 1
    assert answer.usage["tool_calls"] == 1
    assert "stalled" not in answer.usage


async def test_two_empty_replies_stop_without_inventing_figures():
    llm = ScriptedLLM(
        turns=["<decision>allow</decision><normalized>busiest doctor</normalized><message></message>", "", ""],
        final=FINAL,
    )
    executor = FakeExecutor()
    answer = await _service(llm, executor).run("who is busiest", session_id="s1")
    assert executor.executed == [] and answer.queries == []
    assert answer.usage["stalled"] is True
    # The answer stage is told no data came back, so it must not state numbers.
    assert "Do not state any figures" in llm.last_answer_messages[-2]["content"]


async def test_usage_reports_latency_and_tokens_per_stage():
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>completed appointments</normalized><message></message>",
            '<sql purpose="display">SELECT appointment_id FROM appointments;</sql>',
            "<ready/>",
        ],
        final=FINAL,
    )
    answer = await _service(llm).run("show them", session_id="s1")
    for key in ("normalize_ms", "reason_ms", "sql_ms", "answer_ms", "total_ms", "first_token_ms"):
        assert key in answer.usage
    assert answer.usage["llm_calls"] == 3
    assert answer.usage["input_tokens"] == 30 and answer.usage["cached_tokens"] == 12


async def test_system_prompts_are_identical_across_questions_for_prefix_caching():
    def turns():
        return ["<decision>allow</decision><normalized>q</normalized><message></message>", "<ready/>"]

    first, second = ScriptedLLM(turns(), FINAL), ScriptedLLM(turns(), FINAL)
    memory = InMemoryConversationMemory(ttl_seconds=100)
    await _service(first, memory=memory).run("first question", session_id="s1")
    await _service(second, memory=memory).run("a different follow-up", session_id="s1")
    for a, b in zip(first.message_log, second.message_log, strict=True):
        assert a[0] == b[0]  # system turn byte-identical; history and knowledge live in the user turn


async def test_repeated_query_ends_the_search_instead_of_running_again():
    sql = '<sql purpose="display">SELECT appointment_id FROM appointments;</sql>'
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>completed appointments</normalized><message></message>",
            sql,
            '<sql purpose="display">select  appointment_id from appointments</sql>',  # same query, new spacing
            sql,
        ],
        final=FINAL,
    )
    executor = FakeExecutor()
    answer = await _service(llm, executor).run("show them", session_id="s1")
    assert len(executor.executed) == 1
    assert answer.usage["tool_calls"] == 1
    assert answer.analysis == "Here is what the data shows."


async def test_answer_carries_typed_blocks_and_one_sql_block_per_query():
    final = ("<text>Two visits were completed.</text>\n<stats>\nCompleted: 2\n</stats>\n"
             "<suggestions>\nq one\n</suggestions>")
    llm = ScriptedLLM(
        turns=[
            "<decision>allow</decision><normalized>completed visits</normalized><message></message>",
            '<status>Counting</status><sql purpose="display">'
            "SELECT appointment_id FROM appointments WHERE status = 'completed';</sql>",
            "<ready/>",
        ],
        final=final,
    )
    sink = CapturingSink()
    answer = await _service(llm).run("how many completed?", session_id="s9", sink=sink)
    assert [b.type for b in answer.blocks] == ["text", "stats", "sql"]
    assert answer.blocks[2].purpose == "display" and answer.blocks[2].sql.startswith("SELECT appointment_id")
    assert answer.analysis.startswith("Two visits were completed.") and "<" not in answer.analysis
    assert [b["type"] for b in sink.result["blocks"]] == ["text", "stats", "sql"]


async def test_a_turned_away_question_still_gets_a_text_block():
    llm = ScriptedLLM(
        turns=["<decision>reject</decision><normalized></normalized>"
               "<message>I can't give medical advice. Try asking how many visits cardiology had.</message>"],
        final="",
    )
    answer = await _service(llm).run("should I stop my tablets?", sink=CapturingSink())
    assert [b.type for b in answer.blocks] == ["text"] and "medical advice" in answer.blocks[0].text
