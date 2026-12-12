import httpx
import pytest

from app.core.exceptions import LLMUnavailableError
from app.domain.contracts import SchemaRules
from app.infrastructure.rag.embedder import OpenAICompatibleEmbedder, to_pgvector
from app.infrastructure.rag.indexer import KB_DIR, collect_schema_chunks
from app.infrastructure.rag.pgvector_kb import PgVectorKnowledgeBase

_RULES = {
    "schema": "healthcare",
    "tables": {
        "appointments": {
            "description": "Outpatient consultations.",
            "columns": {
                "appointment_id": {"data_type": "integer", "kind": "numeric", "nullable": False,
                                   "description": "appointment id"},
                "status": {"data_type": "text", "kind": "text", "nullable": False,
                           "description": "visit status", "examples": ["completed", "cancelled"],
                           "allowed_values": ["scheduled", "completed", "cancelled", "no_show"]},
            },
        },
        "patient_insurance": {
            "description": "Policies.",
            "columns": {
                "coverage_percent": {"data_type": "smallint", "kind": "numeric", "nullable": False,
                                     "description": "insurer share", "min": 0, "max": 100},
            },
        },
    },
}


def test_schema_chunks_are_one_per_table_and_enriched():
    chunks = collect_schema_chunks(SchemaRules.model_validate(_RULES))
    assert [c.heading for c in chunks] == ["Table appointments", "Table patient_insurance"]
    assert all(c.source == "healthcare schema" for c in chunks)
    appts = chunks[0].content
    assert "Table appointments — Outpatient consultations." in appts
    assert "status (text, not null)" in appts
    assert "allowed: scheduled, completed, cancelled, no_show" in appts
    assert "range 0..100" in chunks[1].content


def test_schema_chunks_explain_values_and_notes():
    rules = SchemaRules.model_validate(_RULES)
    status = rules.tables["appointments"].columns["status"]
    status.value_meanings = {"scheduled": "upcoming", "no_show": "a missed visit"}
    status.notes = ["a no-show rate is over past appointments"]
    status.allowed_values = ["scheduled", "no_show", "MBBS, MD"]
    appts = collect_schema_chunks(rules)[0].content
    assert "Meaning: scheduled = upcoming; no_show = a missed visit." in appts
    assert "Note: a no-show rate is over past appointments." in appts
    assert "allowed: scheduled, no_show, 'MBBS, MD'" in appts
    assert "e.g. completed" not in appts  # the allowed list already shows real values


def test_real_rules_explain_the_status_columns_the_evals_need():
    from app.core.config import PROJECT_ROOT

    rules = SchemaRules.from_file(PROJECT_ROOT / "data" / "healthcare_schema_rules.json")
    invoices = rules.tables["invoices"].columns["status"]
    assert set(invoices.value_meanings) == set(invoices.allowed_values)
    assert any("outstanding" in n for n in invoices.notes)
    assert any("now()" in n for n in rules.tables["appointments"].columns["scheduled_at"].notes)
    assert "Cardiology" in rules.tables["departments"].columns["name"].allowed_values
    for table in rules.tables.values():
        for column in table.columns.values():
            if column.value_meanings:
                allowed = {str(v).lower() for v in column.allowed_values or []}
                assert {k.lower() for k in column.value_meanings} == allowed


def test_schema_chunks_cover_every_table_in_the_real_rules():
    from app.core.config import PROJECT_ROOT

    rules = SchemaRules.from_file(PROJECT_ROOT / "data" / "healthcare_schema_rules.json")
    chunks = collect_schema_chunks(rules)
    assert len(chunks) == len(rules.tables)
    assert all(c.content.strip() and c.heading.startswith("Table ") for c in chunks)


def test_knowledge_base_docs_hold_no_secrets():
    import re

    pattern = re.compile(r"(postgres(ql)?://[^\s:]+:[^\s@]+@|sk-[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|tgp_v1_)")
    for path in KB_DIR.glob("*.md"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name


def test_pgvector_text_form():
    assert to_pgvector([0.5, 1, -2.25]) == "[0.5,1.0,-2.25]"


def _embedder(handler):
    return OpenAICompatibleEmbedder("https://emb.test/v1", "m", "key", transport=httpx.MockTransport(handler))


async def test_embedder_orders_vectors_by_index():
    def handler(request):
        assert request.headers["authorization"] == "Bearer key"
        data = [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]
        return httpx.Response(200, json={"data": data})

    assert await _embedder(handler).embed(["a", "b"]) == [[1.0], [2.0]]


async def test_embedder_rejects_a_wrong_vector_count():
    embedder = _embedder(lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1]}]}))
    with pytest.raises(LLMUnavailableError):
        await embedder.embed(["a", "b"])


async def test_search_failure_returns_nothing_instead_of_failing_the_answer():
    kb = PgVectorKnowledgeBase(engine=None, embedder=_embedder(lambda r: httpx.Response(500)))
    assert await kb.search("anything", 4) == []
    assert await kb.search("anything", 0) == []



async def test_the_answer_reports_how_many_passages_were_used():
    from app.domain.entities import KnowledgeChunk
    from app.infrastructure.cache.backends import MemoryCache
    from app.services.text_to_sql_service import TextToSQLService
    from tests.fakes import FakeExecutor, FakeLLM, FakeSchema, default_config

    class KB:
        async def search(self, question, k):
            return [KnowledgeChunk("01.md", "Overview", "The app answers questions.")]

    service = TextToSQLService(FakeLLM("<reply>It answers questions.</reply>"), FakeSchema(), FakeExecutor(),
                               MemoryCache(60), default_config(), knowledge_base=KB())
    result = await service.answer("what does this app do?")
    assert result.extra["knowledge_chunks"] == 1


def test_similarity_cut_keeps_the_best_match_and_drops_weak_ones():
    from app.domain.entities import KnowledgeChunk
    from app.infrastructure.rag.pgvector_kb import above_threshold

    chunks = [KnowledgeChunk("s", "Table a", "x", 0.41), KnowledgeChunk("s", "Table b", "y", 0.62),
              KnowledgeChunk("s", "Table c", "z", 0.55)]
    assert above_threshold(chunks, 0) == chunks
    assert [c.heading for c in above_threshold(chunks, 0.6)] == ["Table a", "Table b"]
    assert [c.heading for c in above_threshold(chunks, 0.9)] == ["Table a"]
    assert above_threshold([], 0.5) == []


def test_min_similarity_setting_must_be_between_zero_and_one():
    from pydantic import ValidationError

    from app.core.config import Settings

    assert Settings(rag_min_similarity=0.55).rag_min_similarity == 0.55
    with pytest.raises(ValidationError):
        Settings(rag_min_similarity=1.5)


def _note(table: str, columns: str, score: float, body: str = "") -> "object":
    from app.domain.entities import KnowledgeChunk

    lines = "\n".join(f"- {c} (text)." for c in columns.split())
    return KnowledgeChunk("s", f"Table {table}", f"Table {table} — {body}\nColumns:\n{lines}", score, score)


def test_keyword_terms_split_snake_case_fold_plurals_and_drop_stopwords():
    from app.infrastructure.rag.keywords import terms

    assert terms("How many lab_orders were flagged by pharmacies?") == {"lab", "order", "flagged", "pharmacy"}


def test_keyword_score_favours_the_named_table_and_ignores_words_every_note_has():
    from app.infrastructure.rag.keywords import keyword_scores

    notes = [_note("patients", "patient_id full_name", 0.6), _note("wards", "ward_id bed_count patient_id", 0.5),
             _note("payments", "payment_id patient_id amount", 0.55)]
    scores = keyword_scores("bed count per ward for each patient", notes)
    assert scores[1] == 1.0 and scores[0] < 0.1 and scores[2] < 0.1


def test_alternative_words_count_like_the_table_name(tmp_path):
    import json

    from app.infrastructure.rag.keywords import keyword_scores, load_table_keywords

    path = tmp_path / "kw.json"
    path.write_text(json.dumps({"_about": "x", "appointments": ["visit", "consultation"]}), encoding="utf-8")
    extra = load_table_keywords(path)
    notes = [_note("appointments", "appointment_id scheduled_at", 0.5), _note("patients", "patient_id", 0.6)]
    assert keyword_scores("visits last month", notes, extra) == [1.0, 0.0]
    assert keyword_scores("visits last month", notes) == [0.0, 0.0]
    assert load_table_keywords(tmp_path / "missing.json") == {}


def test_rerank_boosts_but_never_drops_a_note():
    from app.infrastructure.rag.pgvector_kb import rerank

    notes = [_note("patients", "patient_id", 0.60), _note("wards", "ward_id bed_count", 0.55)]
    ranked = rerank("bed count per ward", notes, 0.1)
    assert [c.heading for c in ranked] == ["Table wards", "Table patients"]
    assert ranked[0].score == 0.65 and ranked[0].similarity == 0.55 and ranked[0].keyword == 1.0
    assert rerank("bed count per ward", notes, 0) == notes


def test_sliding_window_size_setting():
    from app.core.config import Settings

    assert Settings().memory_window_turns == 2
    assert Settings().rag_keyword_weight == 0.2
    assert Settings(SLIDING_WINDOW_SIZE=4).memory_window_turns == 4
