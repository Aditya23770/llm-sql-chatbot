"""Retrieval quality of the knowledge base: recall@k, precision@k, F1@k, hit@k (k = 1, 3, 4, 5) and MRR.

For each benchmark question that has reference SQL, it calls GET /api/eval/retrieval/{id}. The server searches
the knowledge base with the question and scores the top chunks against the tables the reference SQL reads, so
no hand labels are needed. Questions with no reference SQL (refusals) are skipped.

The endpoint only answers when EVAL_REFERENCE_ENABLED=true (a preview deploy, never production), and the
index must be built first (POST /api/admin/rag/rebuild).

Example
  python -m benchmarks.run_retrieval_eval --url https://<preview>.vercel.app
"""

import argparse
import json
import math
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.services.evals.grading import percentile
from app.services.evals.retrieval import KS, average

HERE = Path(__file__).resolve().parent


def run(args: argparse.Namespace) -> int:
    questions = [q for q in json.loads(Path(args.questions).read_text(encoding="utf-8")) if q.get("sql")]
    if args.limit:
        questions = questions[: args.limit]
    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    samples = []
    with httpx.Client(base_url=args.url.rstrip("/"), timeout=args.timeout, headers=headers) as client:
        for i, q in enumerate(questions):
            if i:
                time.sleep(args.delay)
            response = client.get(f"/api/eval/retrieval/{q['id']}")
            if response.status_code != 200:
                print(f"{q['id']}: HTTP {response.status_code}; is EVAL_REFERENCE_ENABLED on and the index built?",
                      file=sys.stderr)
                return 2
            sample = response.json()
            samples.append(sample)
            m = sample["metrics"]
            print(f"{q['id']} recall@5={m['recall@5']:.2f} precision@5={m['precision@5']:.2f} mrr={m['mrr']:.2f} "
                  f"expected={','.join(sample['expected'])}")
    report = summarize(samples)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"retrieval-{stamp}.jsonl").write_text("\n".join(json.dumps(s) for s in samples) + "\n",
                                                  encoding="utf-8")
    (out / "retrieval-latest.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    return 0


def _with_scores(sample: dict) -> str:
    scores = sample.get("scores") or []
    parts = []
    for i, table in enumerate(sample["retrieved"][:5]):
        score = scores[i] if i < len(scores) else None
        parts.append(f"{table} ({score:.2f})" if isinstance(score, int | float) else table)
    return ", ".join(parts)


def threshold_hint(samples: list[dict]) -> list[str]:
    """Scores of needed vs. not-needed tables, to choose RAG_MIN_SIMILARITY without losing recall."""
    needed, other = [], []
    for s in samples:
        for table, score in zip(s["retrieved"], s.get("scores") or [], strict=False):
            if isinstance(score, int | float):
                (needed if table in s["expected"] else other).append(score)
    if not needed:
        return []
    lines = [
        f"Similarity of needed tables: lowest {min(needed):.2f}, median {percentile(needed, 50):.2f}. "
        + (f"Other retrieved tables: highest {max(other):.2f}, median {percentile(other, 50):.2f}." if other else ""),
        f"A RAG_MIN_SIMILARITY at or below {min(needed):.2f} keeps every needed table in this set.",
    ]
    return lines


SWEEP = (0.55, 0.60, 0.65, 0.70, 0.75, 0.80)
SWEEP_K = 4  # the app's RAG_TOP_K


def threshold_sweep(samples: list[dict], thresholds: tuple[float, ...] = SWEEP, k: int = SWEEP_K) -> list[str]:
    """Recall@k and precision@k if RAG_MIN_SIMILARITY were each threshold (best match always kept), worked out
    from the scores of one search with the cut off, so the sweep costs no extra embedding calls."""
    usable = [s for s in samples if s.get("scores")]
    if not usable:
        return []
    lines = ["", f"Threshold sweep at k = {k} (RAG_MIN_SIMILARITY; the best match is always kept):", "",
             f"| Threshold | Recall@{k} | Precision@{k} | Tables kept (avg) | Questions missing a table |",
             "|---|---|---|---|---|"]
    for t in (0.0, *thresholds):
        recalls, precisions, kept, misses = [], [], [], 0
        for s in usable:
            top = list(zip(s["retrieved"][:k], s["scores"][:k], strict=False))
            keep = [tbl for i, (tbl, sc) in enumerate(top) if i == 0 or t <= 0 or sc >= t]
            needed = set(s["expected"])
            found = needed.intersection(keep)
            recalls.append(len(found) / len(needed) if needed else 0.0)
            precisions.append(len(found) / len(keep) if keep else 0.0)
            kept.append(len(keep))
            misses += found != needed
        n = len(usable)
        label = "off" if t == 0 else f"{t:.2f}"
        lines.append(f"| {label} | {sum(recalls) / n:.2f} | {sum(precisions) / n:.2f} | {sum(kept) / n:.1f} | "
                     f"{misses} of {n} |")
    lines.append("")
    lines.append(f"Precision here is over the tables actually kept, not over a fixed {k}.")
    return lines


BOOST_WEIGHTS = (0.0, 0.05, 0.10, 0.15, 0.20, 0.30)


def boost_sweep(samples: list[dict], weights: tuple[float, ...] = BOOST_WEIGHTS, k: int = SWEEP_K) -> list[str]:
    """What RAG_KEYWORD_WEIGHT would do: re-ranks every candidate by similarity + weight x keyword match,
    worked out offline from one search. For each weight it also finds the highest RAG_MIN_SIMILARITY that
    still keeps every needed table, and how many tables that cut leaves in the prompt."""
    usable = [s for s in samples if s.get("candidates")]
    if not usable:
        return []
    lines = ["", f"Keyword boost sweep at k = {k} (RAG_KEYWORD_WEIGHT; score = similarity + weight x keyword):", "",
             f"| Weight | Recall@{k} | Precision@{k} | MRR | Highest safe cut | Tables kept at that cut (avg) |",
             "|---|---|---|---|---|---|"]
    for w in weights:
        recalls, precisions, rrs, needed_low, ranked_all = [], [], [], [], []
        for s in usable:
            ranked = sorted(((c["similarity"] or 0.0) + w * (c["keyword"] or 0.0), c["table"])
                            for c in s["candidates"])[::-1]
            ranked_all.append(ranked)
            top = [t for _, t in ranked[:k]]
            needed = set(s["expected"])
            found = needed.intersection(top)
            recalls.append(len(found) / len(needed))
            precisions.append(len(found) / k)
            rrs.append(next((1 / (i + 1) for i, (_, t) in enumerate(ranked) if t in needed), 0.0))
            needed_low.append(min((sc for i, (sc, t) in enumerate(ranked[:k]) if t in needed and i > 0),
                                  default=None))
        n = len(usable)
        recall = sum(recalls) / n
        if recall < 1.0:
            cut_text, kept_text = "none", "-"
        else:
            lows = [x for x in needed_low if x is not None]
            cut = math.floor(min(lows) * 100) / 100 if lows else 1.0
            kept = [sum(1 for i, (sc, _) in enumerate(r[:k]) if i == 0 or sc >= cut) for r in ranked_all]
            cut_text, kept_text = f"{cut:.2f}", f"{sum(kept) / n:.1f}"
        lines.append(f"| {w:.2f} | {recall:.2f} | {sum(precisions) / n:.2f} | {sum(rrs) / n:.2f} | {cut_text} | "
                     f"{kept_text} |")
    lines.append("")
    lines.append("A higher safe cut with fewer tables kept means the boost pushes needed tables clear of the rest.")
    return lines


def summarize(samples: list[dict]) -> str:
    mean = average([s["metrics"] for s in samples])
    search = [s.get("search_ms", 0) for s in samples]
    lines = [
        f"# Retrieval eval: {len(samples)} questions",
        "",
        f"Run {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. The right answer for each question is the set of tables its",
        "reference SQL reads; the knowledge base holds one chunk per table.",
        "",
        "| k | Recall@k | Precision@k | F1@k | Hit@k |",
        "|---|---|---|---|---|",
    ]
    lines += [f"| {k} | {mean.get(f'recall@{k}', 0):.2f} | {mean.get(f'precision@{k}', 0):.2f} | "
              f"{mean.get(f'f1@{k}', 0):.2f} | {mean.get(f'hit@{k}', 0):.2f} |" for k in KS]
    lines += [
        "",
        f"MRR: {mean.get('mrr', 0):.2f}. Search time p50 {percentile(search, 50):.0f} ms, "
        f"p95 {percentile(search, 95):.0f} ms.",
        "",
        "Precision@k is capped by how many tables a question needs: a one-table question scores at most 1/k.",
        "The app fetches k = 4 (RAG_TOP_K). A missed table breaks the SQL while an extra one only costs tokens,",
        "so recall@4 matters more than F1@4 here.",
        "",
    ]
    lines += threshold_hint(samples)
    lines += threshold_sweep(samples)
    lines += boost_sweep(samples)
    lines += [
        "",
        "| Question | Needed tables | Top 5 retrieved (similarity) | Recall@5 |",
        "|---|---|---|---|",
    ]
    lines += [f"| {s['id']} | {', '.join(s['expected'])} | {_with_scores(s)} | "
              f"{s['metrics']['recall@5']:.2f} |" for s in samples]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", required=True)
    parser.add_argument("--questions", default=str(HERE / "healthcare_questions.json"))
    parser.add_argument("--api-key", default="", help="only if the server sets API_KEY")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between questions (rate limits)")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--limit", type=int, default=0)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
