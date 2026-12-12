import httpx
import pytest

from app.core.exceptions import LLMUnavailableError
from app.infrastructure.rag.embedder import OpenAICompatibleEmbedder, to_pgvector
from app.infrastructure.rag.indexer import KB_DIR, chunk_markdown, collect_chunks
from app.infrastructure.rag.pgvector_kb import PgVectorKnowledgeBase


def test_chunks_follow_headings_and_keep_the_title():
    md = "# Guide\nintro\n## Setup\nstep one\n\nstep two\n## Usage\nrun it\n"
    chunks = chunk_markdown("guide.md", md)
    assert [(c.heading, c.content) for c in chunks] == [
        ("Guide", "intro"), ("Guide: Setup", "step one\n\nstep two"), ("Guide: Usage", "run it"),
    ]


def test_long_sections_are_split_on_paragraphs():
    md = "# T\n" + "\n\n".join(["word " * 60] * 10)
    chunks = chunk_markdown("t.md", md, max_chars=700)
    assert len(chunks) > 1 and all(len(c.content) <= 700 for c in chunks)


def test_every_knowledge_base_file_is_indexed():
    chunks = collect_chunks()
    files = {p.name for p in KB_DIR.glob("*.md")}
    assert files and {c.source for c in chunks} == files
    assert all(c.content.strip() for c in chunks)


def test_knowledge_base_holds_no_secrets():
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
