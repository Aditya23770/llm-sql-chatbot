"""Build the RAG index from docs/knowledge_base into rag.kb_chunks (pgvector), or refresh the docs.

DATABASE_URL comes from the environment or .env, never from the command line. Embeddings run locally with
fastembed (all-MiniLM-L6-v2 by default; the first run downloads the model), so no API key is needed. The
deployed app has no endpoint for this: build the index from your machine.

Usage:
    python -m scripts.build_rag_index --write-column-docs   # regenerate the column reference from the hints JSON
    python -m scripts.build_rag_index --dry-run             # show the chunks, call nothing
    python -m scripts.build_rag_index                       # embed and write the index
"""

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import Settings  # noqa: E402
from app.domain.contracts import SchemaRules  # noqa: E402
from app.infrastructure.rag.indexer import KB_DIR, collect_schema_chunks  # noqa: E402

COLUMN_DOC = KB_DIR / "04-healthcare-columns.md"
HINTS = ROOT / "data" / "healthcare_schema_hints.json"


def render_column_docs(hints: list[dict]) -> str:
    by_table: dict[str, list[dict]] = defaultdict(list)
    for hint in hints:
        by_table[hint["table"]].append(hint)
    lines = [
        "# Healthcare dataset: column reference",
        "",
        "Every column of the mock hospital dataset (schema `healthcare`), with the description the chatbot",
        "sees in its prompt. Generated from `data/healthcare_schema_hints.json` by",
        "`python -m scripts.build_rag_index --write-column-docs`; edit the JSON, not this file.",
    ]
    for table, columns in by_table.items():
        lines += ["", f"## Table {table}", ""]
        for c in columns:
            examples = c.get("example_values") or []
            sample = f" Examples: {', '.join(map(str, examples))}." if examples else ""
            lines.append(f"- `{c['column']}`: {c['description']}.{sample}".replace("..", "."))
    return "\n".join(lines) + "\n"


async def build() -> None:
    from app.container import build_embedder
    from app.infrastructure.database.engine import create_engine
    from app.infrastructure.rag.indexer import build_index

    settings = Settings()
    if not settings.db_url:
        sys.exit("DATABASE_URL (or DB_URL) is not set. Put it in .env or the environment.")
    engine, embedder = create_engine(settings.db_url), build_embedder(settings)
    try:
        report = await build_index(engine, embedder, rules_path=settings.schema_rules_path)
    finally:
        await embedder.aclose()
        await engine.dispose()
    print(f"Indexed {report.chunks} chunks from {len(report.files)} files "
          f"({report.dimensions} dimensions, {report.embedding_model}) in {report.seconds}s.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write-column-docs", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.write_column_docs:
        COLUMN_DOC.write_text(render_column_docs(json.loads(HINTS.read_text(encoding="utf-8"))), encoding="utf-8")
        print(f"Wrote {COLUMN_DOC.relative_to(ROOT)}.")
        return
    if args.dry_run:
        rules = SchemaRules.from_file(Settings().schema_rules_path)
        chunks = collect_schema_chunks(rules)
        chars = sum(len(c.heading) + len(c.content) for c in chunks)
        for c in chunks:
            print(f"{c.source:20} {len(c.content):5} chars  {c.heading}")
        print(f"{len(chunks)} chunks, about {chars // 4:,} tokens to embed.")
        return
    asyncio.run(build())


if __name__ == "__main__":
    main()
