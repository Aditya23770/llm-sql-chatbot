"""Knowledge base stored in Postgres with pgvector (Neon supports it), filled by scripts/build_rag_index.py."""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain.entities import KnowledgeChunk
from app.domain.ports import KnowledgeBase
from app.infrastructure.rag.embedder import Embedder, to_pgvector

logger = logging.getLogger(__name__)

KB_TABLE = "rag.kb_chunks"
_SEARCH = text(
    f"SELECT source, heading, content FROM {KB_TABLE} "
    "ORDER BY embedding <=> CAST(:query AS vector) LIMIT :k"
)


class PgVectorKnowledgeBase(KnowledgeBase):
    def __init__(self, engine: AsyncEngine, embedder: Embedder, statement_timeout_ms: int = 3000,
                 owns_engine: bool = False) -> None:
        self._engine = engine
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
                result = await conn.execute(_SEARCH, {"query": to_pgvector(vector), "k": int(k)})
                rows = result.mappings().all()
                await conn.rollback()
        except Exception as exc:
            if "dimension" in str(exc).lower():
                logger.warning("knowledge base search failed: the index was built with a different embedding size "
                               "than the current embedding model; rebuild it with POST /api/admin/rag/rebuild")
            else:
                logger.warning("knowledge base search failed (%s); answering without it", exc.__class__.__name__)
            return []
        return [KnowledgeChunk(r["source"], r["heading"], r["content"]) for r in rows]

    async def aclose(self) -> None:
        await self._embedder.aclose()
        if self._owns_engine:
            await self._engine.dispose()
