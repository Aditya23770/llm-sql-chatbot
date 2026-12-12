"""Builds the RAG index: the schema rules config -> one enriched chunk per table -> embeddings ->
rag.kb_chunks (pgvector).

The index holds ONLY schema knowledge (every table with its columns: type, nullability, description,
examples, allowed values with their meanings, ranges and filtering notes), read from
data/healthcare_schema_rules.json - the same source of truth the deterministic rule engine uses.
Project prose (overview, architecture, dataset notes, evals) and persona are deliberately NOT indexed:
persona is a prompt skill, and retrieval exists to feed the model the exact columns a question touches.

Run on demand only, locally: `python -m scripts.build_rag_index`.
The table is rebuilt in one transaction after every embedding succeeded, so a failed run leaves
the previous index in place.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import PROJECT_ROOT
from app.domain.contracts import ColumnRule, SchemaRules
from app.infrastructure.rag.embedder import Embedder, OpenAICompatibleEmbedder, to_pgvector

KB_DIR = PROJECT_ROOT / "docs" / "knowledge_base"
DEFAULT_RULES_PATH = PROJECT_ROOT / "data" / "healthcare_schema_rules.json"
BATCH_SIZE = 32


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


def _fmt_num(value: float | None) -> str:
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else str(value)


def _fmt_value(value: object) -> str:
    """Quote a value that holds a comma ('MBBS, MD') so the list stays readable."""
    return f"'{value}'" if isinstance(value, str) and "," in value else str(value)


def _render_column(name: str, rule: ColumnRule) -> str:
    not_null = "" if rule.nullable else ", not null"
    line = f"- {name} ({rule.data_type}{not_null})"
    if rule.description.strip():
        line += f": {rule.description.strip()}"
    extra: list[str] = []
    if rule.examples and rule.allowed_values is None:  # the allowed list already shows real values
        extra.append("e.g. " + ", ".join(rule.examples[:5]))
    if rule.allowed_values is not None:
        extra.append("allowed: " + ", ".join(map(_fmt_value, rule.allowed_values)))
    if rule.min is not None or rule.max is not None:
        extra.append(f"range {_fmt_num(rule.min)}..{_fmt_num(rule.max)}")
    if extra:
        line += ". " + "; ".join(extra)
    line = line.rstrip(".") + "."
    if rule.value_meanings:
        meanings = "; ".join(f"{value} = {meaning.strip().rstrip('.')}"
                             for value, meaning in rule.value_meanings.items())
        line += f" Meaning: {meanings}."
    for note in rule.notes:
        if note.strip():
            line += f" Note: {note.strip().rstrip('.')}."
    return line


def collect_schema_chunks(rules: SchemaRules) -> list[Chunk]:
    """One chunk per table: the table's purpose and every column with its type, constraints and examples."""
    source = f"{rules.schema_name} schema"
    chunks: list[Chunk] = []
    for table, table_rule in rules.tables.items():
        heading = f"Table {table}"
        first = f"{heading} — {table_rule.description}".rstrip(" —") if table_rule.description else heading
        lines = [first, "Columns:"]
        lines += [_render_column(name, rule) for name, rule in table_rule.columns.items()]
        chunks.append(Chunk(source=source, heading=heading, content="\n".join(lines)))
    return chunks


async def embed_chunks(embedder: Embedder, chunks: list[Chunk]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start:start + BATCH_SIZE]
        vectors += await embedder.embed([f"{c.heading}\n\n{c.content}" for c in batch])
    return vectors


async def build_index(engine: AsyncEngine, embedder: OpenAICompatibleEmbedder, *,
                      chunks: list[Chunk] | None = None, rules_path: Path | None = None) -> IndexReport:
    started = time.perf_counter()
    if chunks is None:
        rules = SchemaRules.from_file(rules_path or DEFAULT_RULES_PATH)
        chunks = collect_schema_chunks(rules)
    if not chunks:
        raise ValueError("No schema chunks to index.")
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
