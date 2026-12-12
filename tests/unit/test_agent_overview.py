"""Questions about the tables and columns themselves ("explain all the tables") get every table, not the
random three that "what can you do?" shows; the model decides whether it needs the detailed notes from the
knowledge base. And "what can you do?" asked mid-conversation builds on what was asked, with no intro."""

import random

from app.domain.contracts import MemoryTurn
from app.domain.entities import Column, DatabaseSchema, KnowledgeChunk, Table
from app.domain.ports import KnowledgeBase, SchemaRepository
from app.infrastructure.memory.store import InMemoryConversationMemory
from app.services.agent import AgentService, _parse_normalized
from app.services.agent_prompts import render_catalog
from tests.unit.test_agent import ScriptedLLM, _service

FINAL = ("<text>There are 10 tables.</text><list>\n- t0: one row per thing\n- id: the key\n</list>"
         "<suggestions>\nq1\nq2\nq3\n</suggestions>")
WIDE = DatabaseSchema(tuple(Table(f"t{i}", (Column("id", "integer"), Column(f"col{i}", "text")),
                                  description=f"table {i}") for i in range(10)))


class WideSchema(SchemaRepository):
    async def get_schema(self):
        return WIDE


class NotesKB(KnowledgeBase):
    def __init__(self):
        self.queries: list[str] = []

    async def search(self, question, k):
        self.queries.append(question)
        name = question.removeprefix("Table ").strip()
        return [KnowledgeChunk(source="cols.md", heading=f"Table {name}", content=f"{name}: detailed column notes.")]


class BudgetLLM(ScriptedLLM):
    async def stream_messages(self, messages, options, timeout=None, model=None):
        self.answer_options = options
        async for piece in super().stream_messages(messages, options, timeout, model):
            yield piece


def _overview(turns, kb=None):
    llm = BudgetLLM(turns=["<decision>allow</decision><kind>overview</kind>"
                           "<normalized>explain all the tables and columns</normalized><message></message>",
                           *turns], final=FINAL)
    service = _service(llm)
    service._schema = WideSchema()
    service._kb = kb
    return llm, service


def test_overview_kind_is_parsed():
    assert _parse_normalized("q", "<decision>allow</decision><kind>overview</kind>").kind == "overview"


def test_catalog_lists_every_table_and_column():
    catalog = render_catalog(WIDE)
    assert all(f"t{i} -- table {i}" in catalog and f"col{i}" in catalog for i in range(10))


async def test_overview_shows_every_table_and_can_fetch_all_notes():
    kb = NotesKB()
    llm, service = _overview(["<status>Reading the details</status><fetch>all</fetch>"], kb)
    executor = service._executor
    answer = await service.run("explain me all the tables and all the columns", session_id="s1")

    assert executor.executed == [] and answer.queries == []
    prompt = " ".join(m["content"] for m in llm.last_answer_messages)
    assert all(f"t{i}: detailed column notes." in prompt for i in range(10))  # every table, not three
    assert sorted(kb.queries) == sorted(f"Table t{i}" for i in range(10))
    assert llm.answer_options.max_tokens >= 4096  # a full tour gets room to finish
    assert [b.type for b in answer.blocks] == ["text", "list"]


async def test_overview_can_skip_the_notes_when_the_catalog_is_enough():
    kb = NotesKB()
    llm, service = _overview(["<status>The list is enough</status><ready/>"], kb)
    await service.run("list the tables", session_id="s1")
    assert kb.queries == []
    assert "t9 -- table 9" in llm.last_answer_messages[1]["content"]
    assert "(10 tables" in llm.last_answer_messages[1]["content"]


async def test_overview_fetches_only_the_tables_it_names():
    kb = NotesKB()
    _, service = _overview(["<fetch>t3, t7</fetch>", "<ready/>"], kb)
    await service.run("what do t3 and t7 hold?", session_id="s1")
    assert sorted(kb.queries) == ["Table t3", "Table t7"]


def test_fetch_targets_match_loosely():
    schema = DatabaseSchema((Table("appointment_diagnoses", ()), Table("doctors", ()), Table("pharmacies", ())))
    names = lambda req: [t.name for t in AgentService.fetch_targets(req, schema)]  # noqa: E731
    assert names("appointment diagnoses and doctor") == ["appointment_diagnoses", "doctors"]
    assert names("pharmacy") == ["pharmacies"]
    assert names("everything") == ["appointment_diagnoses", "doctors", "pharmacies"]


async def test_first_explore_introduces_and_later_explore_builds_on_the_conversation():
    memory = InMemoryConversationMemory(ttl_seconds=100)
    await memory.append("s1", MemoryTurn(question="Which doctor has the most no-shows?",
                                         sql="SELECT doctor_id FROM t4 JOIN t6 USING (id);",
                                         analysis="Dr. A leads."), 3)
    llm = ScriptedLLM(turns=["<decision>allow</decision><kind>explore</kind><normalized>what else can I do"
                             "</normalized><message></message>"], final=FINAL)
    service = _service(llm, memory=memory)
    service._schema = WideSchema()
    service._rng = random.Random(1)
    await service.run("what else can you do?", session_id="s1")

    system, user = llm.last_answer_messages[0]["content"], llm.last_answer_messages[1]["content"]
    assert "Do not introduce yourself" in system and "Introduce yourself in one sentence" not in system
    assert "single <text> block, with no list" in llm.last_answer_messages[-1]["content"]
    assert "Which doctor has the most no-shows?" in user
    assert "[Table t4]" in user and "[Table t6]" in user  # the tables they already used come first


async def test_first_explore_of_a_session_still_introduces():
    llm = ScriptedLLM(turns=["<decision>allow</decision><kind>explore</kind><normalized>what can you do"
                             "</normalized><message></message>"], final=FINAL)
    await _service(llm).run("what can you do?", session_id="fresh")
    assert "Introduce yourself in one sentence" in llm.last_answer_messages[0]["content"]


def test_pick_tables_keeps_one_fresh_angle():
    service = _service(ScriptedLLM(turns=[], final=FINAL))
    service._rng = random.Random(0)
    picked = service.pick_tables(WIDE, 3, prefer=[WIDE.tables[4], WIDE.tables[6], WIDE.tables[8]])
    assert [t.name for t in picked[:2]] == ["t4", "t6"] and picked[2].name not in ("t4", "t6")


async def test_data_agent_fetch_returns_real_table_notes():
    kb = NotesKB()
    llm = ScriptedLLM(turns=["<decision>allow</decision><kind>data</kind><normalized>which tables are there"
                             "</normalized><message></message>",
                             "<status>Reading the details</status><fetch>all</fetch>",
                             "<status>All set</status><ready/>"], final=FINAL)
    service = _service(llm)
    service._schema = WideSchema()
    service._kb = kb
    await service.run("give me the full picture of the database", session_id="s1")
    observations = [m["content"] for m in llm.last_answer_messages if "Detailed notes you asked for" in m["content"]]
    assert len(observations) == 1
    assert all(f"t{i}: detailed column notes." in observations[0] for i in range(10))


async def test_data_agent_fetch_on_a_topic_searches_the_notes():
    kb = NotesKB()
    service = _service(ScriptedLLM(turns=[], final=FINAL))
    service._kb = kb
    out = await service._fetch_observation("no-show rate", WIDE)
    assert kb.queries == ["no-show rate"] and "Notes found for 'no-show rate'" in out
