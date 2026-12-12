"""Knowledge base stored in Postgres with pgvector (Neon supports it), filled by scripts/build_rag_index.py."""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain.entities import KnowledgeChunk
from app.domain.ports import KnowledgeBase
from app.infrastructure.rag.embedder import Embedder, to_pgvector
from app.infrastructure.rag.keywords import TableKeywords, keyword_scores

logger = logging.getLogger(__name__)

# With the keyword boost on, this many nearest notes are re-ranked (more than any schema here has tables).
CANDIDATE_POOL = 50

KB_TABLE = "rag.kb_chunks"
_SEARCH = text(
    f"SELECT source, heading, content, 1 - (embedding <=> CAST(:query AS vector)) AS similarity FROM {KB_TABLE} "
    "ORDER BY embedding <=> CAST(:query AS vector) LIMIT :k"
)


def rerank(question: str, chunks: list[KnowledgeChunk], keyword_weight: float,
           table_keywords: TableKeywords | None = None) -> list[KnowledgeChunk]:
    """Adds keyword_weight x keyword match to each chunk's cosine similarity and sorts by the sum.
    A boost, never a filter: every candidate stays in the ranking."""
    if keyword_weight <= 0:
        return chunks
    boosted = [
        KnowledgeChunk(c.source, c.heading, c.content, round((c.similarity or 0.0) + keyword_weight * kw, 4),
                       c.similarity, kw)
        for c, kw in zip(chunks, keyword_scores(question, chunks, table_keywords), strict=True)
    ]
    return sorted(boosted, key=lambda c: c.score or 0.0, reverse=True)


def above_threshold(chunks: list[KnowledgeChunk], min_similarity: float) -> list[KnowledgeChunk]:
    """Drop chunks scoring below min_similarity, but always keep the best one so the agent never loses all
    table notes (recall matters more than precision here). 0 turns the cut off."""
    if min_similarity <= 0:
        return chunks
    return [c for i, c in enumerate(chunks) if i == 0 or (c.score is not None and c.score >= min_similarity)]


class PgVectorKnowledgeBase(KnowledgeBase):
    def __init__(self, engine: AsyncEngine, embedder: Embedder, statement_timeout_ms: int = 3000,
                 owns_engine: bool = False, min_similarity: float = 0.0,
                 keyword_weight: float = 0.0, table_keywords: TableKeywords | None = None) -> None:
        self._engine = engine
        self._min_similarity = float(min_similarity)
        self._keyword_weight = float(keyword_weight)
        self._table_keywords = table_keywords or {}
        self._embedder = embedder
        self._timeout_ms = int(statement_timeout_ms)
        self._owns_engine = owns_engine

    async def search(self, question: str, k: int) -> list[KnowledgeChunk]:
        """Never raises: retrieval only adds context, so a failure must not stop the answer."""
        if k <= 0:
            return []
        try:
            [vector] = await self._embedder.embed([question])
            async with self._engine.connect() as conn, conn.begin():
                await conn.execute(text("SET TRANSACTION READ ONLY"))
                await conn.execute(text(f"SET LOCAL statement_timeout = {self._timeout_ms}"))
                limit = max(int(k), CANDIDATE_POOL) if self._keyword_weight > 0 else int(k)
                result = await conn.execute(_SEARCH, {"query": to_pgvector(vector), "k": limit})
                rows = result.mappings().all()
                await conn.rollback()
        except Exception as exc:
            if "dimension" in str(exc).lower():
                logger.warning("knowledge base search failed: the index was built with a different embedding size "
                               "than the current embedding model; rebuild it with POST /api/admin/rag/rebuild")
            else:
                logger.warning("knowledge base search failed (%s); answering without it", exc.__class__.__name__)
            return []
        chunks = []
        for r in rows:
            similarity = round(float(r["similarity"]), 4)
            chunks.append(KnowledgeChunk(r["source"], r["heading"], r["content"], similarity, similarity))
        ranked = rerank(question, chunks, self._keyword_weight, self._table_keywords)[: int(k)]
        return above_threshold(ranked, self._min_similarity)

    def keyword_match(self, question: str, chunks: list[KnowledgeChunk]) -> list[float]:
        """The keyword score this store would add, for the eval's offline weight sweep."""
        return keyword_scores(question, chunks, self._table_keywords)

    async def aclose(self) -> None:
        await self._embedder.aclose()
        if self._owns_engine:
            await self._engine.dispose()
