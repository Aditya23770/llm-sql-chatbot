"""Retrieval metrics for the knowledge base (one chunk per table, headed "Table <name>").

The right answer for a question is the set of tables its checked-in reference SQL reads, so the metrics need
no hand labels:
  recall@k     share of the needed tables that appear in the top k chunks
  precision@k  share of the top k chunks that are needed tables
  f1@k         harmonic mean of recall@k and precision@k for that question
  hit@k        1 if at least one needed table is in the top k, else 0
  mrr          1 / rank of the first needed table (0 if none is retrieved)
"""

import sqlglot
from sqlglot import exp

KS = (1, 3, 4, 5)  # 4 is the app's default RAG_TOP_K


def expected_tables(sql: str) -> list[str]:
    """Real tables a query reads (CTE names excluded), lower-cased and sorted."""
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    return sorted({t.name.lower() for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in ctes})


def table_from_heading(heading: str) -> str:
    text = heading.strip()
    return text[len("Table "):].strip().lower() if text.lower().startswith("table ") else text.lower()


def retrieval_metrics(expected: list[str], retrieved: list[str], ks: tuple[int, ...] = KS) -> dict[str, float]:
    needed = set(expected)
    metrics: dict[str, float] = {}
    for k in ks:
        top = retrieved[:k]
        found = needed.intersection(top)
        metrics[f"recall@{k}"] = round(len(found) / len(needed), 3) if needed else 0.0
        recall = len(found) / len(needed) if needed else 0.0
        precision = sum(1 for t in top if t in needed) / k
        metrics[f"precision@{k}"] = round(precision, 3)
        metrics[f"f1@{k}"] = round(2 * precision * recall / (precision + recall), 3) if precision + recall else 0.0
        metrics[f"hit@{k}"] = 1.0 if found else 0.0
    rank = next((i for i, t in enumerate(retrieved, start=1) if t in needed), 0)
    metrics["mrr"] = round(1 / rank, 3) if rank else 0.0
    return metrics


def average(samples: list[dict[str, float]]) -> dict[str, float]:
    if not samples:
        return {}
    return {key: round(sum(s[key] for s in samples) / len(samples), 3) for key in samples[0]}
