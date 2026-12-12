"""Builds the RAG index: markdown in docs/knowledge_base -> chunks -> embeddings -> rag.kb_chunks (pgvector).

Run on demand only, from POST /api/admin/rag/rebuild or `python -m scripts.build_rag_index`.
The table is rebuilt in one transaction after every embedding succeeded, so a failed run leaves
the previous index in place.
"""

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import PROJECT_ROOT
from app.infrastructure.rag.embedder import OpenAICompatibleEmbedder, to_pgvector

KB_DIR = PROJECT_ROOT / "docs" / "knowledge_base"
MAX_CHUNK_CHARS = 1500
BATCH_SIZE = 32

_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")


@dataclass(frozen=True)
class Chunk:
    source: str
    heading: str
    content: str


@dataclass
class IndexReport:
    chunks: int
    files: list[str]
    dimensions: int
    embedding_model: str
    seconds: float = 0.0
    extra: dict = field(default_factory=dict)


def chunk_markdown(source: str, markdown: str, max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    """One chunk per section (# to ###), long sections split on blank lines. The heading stays with its text."""
    title, heading, buffer, sections = "", "", [], []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append((heading or title or source, body))
        buffer.clear()

    for line in markdown.splitlines():
        match = _HEADING.match(line)
        if match:
            flush()
            if len(match.group(1)) == 1 and not title:
                title = match.group(2).strip()
                heading = title
            else:
                heading = f"{title}: {match.group(2).strip()}" if title else match.group(2).strip()
            continue
        buffer.append(line)
    flush()

    chunks: list[Chunk] = []
    for name, body in sections:
        piece = ""
        for paragraph in re.split(r"\n\s*\n", body):
            paragraph = paragraph.strip()
            if piece and len(piece) + len(paragraph) + 2 > max_chars:
                chunks.append(Chunk(source, name, piece))
                piece = ""
            piece = f"{piece}\n\n{paragraph}" if piece else paragraph[: max_chars * 2]
        if piece:
            chunks.append(Chunk(source, name, piece))
    return chunks


def collect_chunks(kb_dir: Path = KB_DIR) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(kb_dir.glob("*.md")):
        chunks.extend(chunk_markdown(path.name, path.read_text(encoding="utf-8")))
    return chunks


async def embed_chunks(embedder: OpenAICompatibleEmbedder, chunks: list[Chunk]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start:start + BATCH_SIZE]
        vectors += await embedder.embed([f"{c.heading}\n\n{c.content}" for c in batch])
    return vectors


async def build_index(engine: AsyncEngine, embedder: OpenAICompatibleEmbedder, kb_dir: Path = KB_DIR) -> IndexReport:
    started = time.perf_counter()
    chunks = collect_chunks(kb_dir)
    if not chunks:
        raise ValueError(f"No markdown found in {kb_dir.name}/.")
    vectors = await embed_chunks(embedder, chunks)  # before touching the database: a failure changes nothing
    dimensions = len(vectors[0])
    if any(len(v) != dimensions for v in vectors):
        raise ValueError("The embedding model returned vectors of different sizes.")

    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS rag"))
        await conn.execute(text("DROP TABLE IF EXISTS rag.kb_chunks"))
        await conn.execute(text(
            "CREATE TABLE rag.kb_chunks ("
            " id serial PRIMARY KEY, source text NOT NULL, heading text NOT NULL, content text NOT NULL,"
            f" embedding vector({int(dimensions)}) NOT NULL, built_at timestamptz NOT NULL DEFAULT now())"
        ))
        await conn.execute(
            text("INSERT INTO rag.kb_chunks (source, heading, content, embedding) "
                 "VALUES (:source, :heading, :content, CAST(:embedding AS vector))"),
            [{"source": c.source, "heading": c.heading, "content": c.content, "embedding": to_pgvector(v)}
             for c, v in zip(chunks, vectors, strict=True)],
        )
    files = sorted({c.source for c in chunks})
    return IndexReport(len(chunks), files, dimensions, embedder.model, round(time.perf_counter() - started, 2))
