"""Messages that need no data (what can you do? / hi / thanks) are answered by the persona, without a query
and without the robotic "no data was found" line. Explore replies are grounded in a few tables picked at
random, so two visitors asking the same thing see different ideas."""

import random

from app.domain.entities import Column, DatabaseSchema, KnowledgeChunk, Table
from app.domain.ports import KnowledgeBase
from app.services.agent import _parse_normalized
from tests.unit.test_agent import FINAL, CapturingSink, FakeExecutor, ScriptedLLM, _service

BLOCK_FINAL = ("<text>I'm Vaidya. Here are a few places to start.</text>"
               "<list>\n- Billing: which payment mode is most common?\n</list>"
               "<suggestions>\nWhich department bills the most?\nHow many no-shows last month?\nTop doctors?\n"
               "</suggestions>")

WIDE = DatabaseSchema(tuple(Table(f"t{i}", (Column("id", "integer"),), description=f"table {i}")
                            for i in range(10)))


class NotesKB(KnowledgeBase):
    def __init__(self):
        self.queries: list[str] = []

    async def search(self, question, k):
        self.queries.append(question)
        name = question.removeprefix("Table ").strip()
        return [KnowledgeChunk(source="04-healthcare-columns.md", heading=f"Table {name}",
                               content=f"{name} holds visit records.")]


def _explore_llm(kind="explore", final=BLOCK_FINAL):
    return ScriptedLLM(
        turns=[f"<decision>allow</decision><kind>{kind}</kind><normalized>what can you do</normalized>"
               "<message></message>"],
        final=final,
    )


def test_kind_is_parsed_and_defaults_to_data():
    assert _parse_normalized("q", "<decision>allow</decision><kind>explore</kind>").kind == "explore"
    assert _parse_normalized("q", "<decision>allow</decision><kind>Chat</kind>").kind == "chat"
    assert _parse_normalized("q", "<decision>allow</decision>").kind == "data"
    assert _parse_normalized("q", "<decision>allow</decision><kind>weird</kind>").kind == "data"


async def test_explore_answers_without_any_query_or_no_data_line():
    executor = FakeExecutor()
    llm = _explore_llm()
    sink = CapturingSink()
    answer = await _service(llm, executor).run("what can you do?", session_id="s1", sink=sink)

    assert executor.executed == [] and answer.queries == []
    assert len(llm.message_log) == 1  # only the normalizer call; no reasoning loop ran
    assert [b.type for b in answer.blocks] == ["text", "list"]  # no SQL block
    assert answer.suggestions[0] == "Which department bills the most?"
    prompt = " ".join(m["content"] for m in llm.last_answer_messages)
    assert "No query returned data" not in prompt
    assert "Never say that no query ran" in prompt
    assert sink.lines[-1] == "Picking a few things worth exploring"


async def test_chat_gets_a_natural_reply_too():
    executor = FakeExecutor()
    llm = _explore_llm(kind="chat", final=FINAL)
    answer = await _service(llm, executor).run("thanks!", session_id="s1")
    assert executor.executed == [] and answer.queries == []
    assert "Reply naturally" in llm.last_answer_messages[0]["content"]


async def test_explore_uses_table_notes_from_the_knowledge_base():
    llm = _explore_llm()
    service = _service(llm)
    kb = NotesKB()
    service._kb = kb
    await service.run("what data do you have?", session_id="s1")
    user_turn = llm.last_answer_messages[1]["content"]
    assert kb.queries == ["Table appointments"]
    assert "appointments holds visit records." in user_turn


async def test_explore_falls_back_to_the_live_schema_without_a_knowledge_base():
    llm = _explore_llm()
    await _service(llm).run("what can I ask?", session_id="s1")
    assert "appointments" in llm.last_answer_messages[1]["content"]


def test_random_tables_differ_between_visitors():
    service = _service(_explore_llm())
    picks = set()
    for seed in range(6):
        service._rng = random.Random(seed)
        picks.add(tuple(t.name for t in service.pick_tables(WIDE, 3)))
    assert len(picks) > 1
    assert all(len(set(p)) == 3 for p in picks)


async def test_data_question_where_model_needs_no_query_gets_the_soft_note():
    llm = ScriptedLLM(
        turns=["<decision>allow</decision><kind>data</kind><normalized>hello</normalized><message></message>",
               "<status>All set</status><ready/>"],
        final=FINAL,
    )
    await _service(llm).run("hello", session_id="s1")
    notes = " ".join(m["content"] for m in llm.last_answer_messages)
    assert "No data was needed" in notes and "No query returned data" not in notes


async def test_failed_queries_still_get_the_strict_no_figures_note():
    class FailingExecutor(FakeExecutor):
        async def fetch(self, sql, max_rows):
            raise RuntimeError("boom")

    llm = ScriptedLLM(
        turns=["<decision>allow</decision><kind>data</kind><normalized>visits</normalized><message></message>",
               '<sql purpose="display">SELECT appointment_id FROM appointments;</sql>',
               "<ready/>"],
        final=FINAL,
    )
    await _service(llm, FailingExecutor()).run("visits", session_id="s1")
    assert "Do not state any figures" in llm.last_answer_messages[-2]["content"]
