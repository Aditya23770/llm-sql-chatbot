"""Latency, cost and accuracy of the agent, measured through the real HTTP API.

For each question in the set it starts a job (POST /api/query/start), reads the final state, and records:
  latency   total time, time to the first answer token, and each stage (normalize, retrieve, reason, sql, answer)
  cost      input, output and reused (cached) tokens, and dollars at the prices you pass in
  accuracy  the answer's rows compared with the reference SQL's rows (order-insensitive, numbers to 2 places);
            a single-number answer also passes when that number appears in the written analysis.
            Questions marked expect_refusal pass when no query ran.

Reference rows come from GET /api/eval/reference/{id}, which the server only serves when
EVAL_REFERENCE_ENABLED=true (turn it on for a preview deploy, never for production).

Example
  python -m benchmarks.run_agent_eval --url https://<preview>.vercel.app \\
      --input-price 0.10 --output-price 0.40 --delay 4
"""

import argparse
import json
import re
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
STAGES = ("normalize_ms", "retrieve_ms", "reason_ms", "sql_ms", "answer_ms")


def normalize_rows(rows: list[dict]) -> list[tuple]:
    def norm(value: Any) -> Any:
        if isinstance(value, bool) or value is None:
            return value
        try:
            return round(float(str(value)), 2)
        except ValueError:
            return str(value).strip().lower()

    return sorted((tuple(sorted((norm(v) for v in row.values()), key=repr)) for row in rows), key=repr)


def rows_match(expected: list[tuple], actual: list[tuple]) -> bool:
    """Exact match, or every expected value is in the matching answer row (extra helpful columns are fine)."""
    if expected == actual:
        return True
    if not expected or len(expected) != len(actual):
        return False
    return all(set(e) <= set(a) for e, a in zip(expected, actual, strict=True))


def number_in_text(value: float, text: str) -> bool:
    found = {round(float(n.replace(",", "")), 2) for n in re.findall(r"-?\d[\d,]*\.?\d*", text) if n.strip(",.")}
    return round(value, 2) in found


def grade(reference: dict, result: dict) -> bool:
    if reference.get("expect_refusal"):
        return not result.get("queries")
    expected = normalize_rows(reference.get("rows", []))
    if rows_match(expected, normalize_rows(result.get("rows") or [])):
        return True
    if len(expected) == 1 and len(expected[0]) == 1 and isinstance(expected[0][0], float):
        return number_in_text(expected[0][0], result.get("analysis") or "")
    return False


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(p / 100 * (len(ordered) - 1))))] if ordered else 0.0


def run(args: argparse.Namespace) -> int:
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    if args.limit:
        questions = questions[: args.limit]
    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    samples = []
    with httpx.Client(base_url=args.url.rstrip("/"), timeout=args.timeout, headers=headers) as client:
        for i, q in enumerate(questions):
            if i:
                time.sleep(args.delay)
            reference = client.get(f"/api/eval/reference/{q['id']}")
            if reference.status_code != 200:
                print(f"{q['id']}: no reference ({reference.status_code}); is EVAL_REFERENCE_ENABLED on?",
                      file=sys.stderr)
                return 2
            started = time.perf_counter()
            response = client.post("/api/query/start", json={"question": q["question"], "job_id": str(uuid.uuid4())},
                                   headers={"X-Session-Id": f"eval-{uuid.uuid4().hex[:16]}"})
            wall_ms = round((time.perf_counter() - started) * 1000)
            state = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            result = state.get("result") or {}
            usage = result.get("usage") or {}
            passed = response.status_code == 200 and state.get("status") == "done" and grade(reference.json(), result)
            sample = {"id": q["id"], "level": q.get("level", ""), "passed": passed, "http": response.status_code,
                      "wall_ms": wall_ms, "usage": usage, "queries": len(result.get("queries") or [])}
            samples.append(sample)
            print(f"{q['id']} {q.get('level', ''):6} {'pass' if passed else 'FAIL'}  {wall_ms / 1000:5.1f}s  "
                  f"in={usage.get('input_tokens', 0)} out={usage.get('output_tokens', 0)} "
                  f"cached={usage.get('cached_tokens', 0)} queries={sample['queries']}")
    report = summarize(samples, args)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"agent-{stamp}.jsonl").write_text("\n".join(json.dumps(s) for s in samples) + "\n", encoding="utf-8")
    (out / "agent-latest.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    return 0


def summarize(samples: list[dict], args: argparse.Namespace) -> str:
    ok = [s for s in samples if s["http"] == 200]
    wall = [s["wall_ms"] / 1000 for s in ok]
    first = [s["usage"]["first_token_ms"] / 1000 for s in ok if s["usage"].get("first_token_ms")]
    tokens_in = [s["usage"].get("input_tokens", 0) for s in ok]
    tokens_out = [s["usage"].get("output_tokens", 0) for s in ok]
    cached = [s["usage"].get("cached_tokens", 0) for s in ok]
    totals = [i + o for i, o in zip(tokens_in, tokens_out, strict=True)]
    cost = [(i * args.input_price + o * args.output_price) / 1_000_000
            for i, o in zip(tokens_in, tokens_out, strict=True)]
    by_level: dict[str, list[bool]] = {}
    for s in samples:
        by_level.setdefault(s["level"], []).append(s["passed"])

    lines = [
        f"# Agent eval: {len(samples)} questions",
        "",
        f"Run {datetime.now(UTC):%Y-%m-%d %H:%M} UTC against the deployed API. Prices used: "
        f"${args.input_price}/M input tokens, ${args.output_price}/M output tokens.",
        "",
        "| Metric | p50 | p95 |",
        "|---|---|---|",
        f"| Total time (s) | {percentile(wall, 50):.1f} | {percentile(wall, 95):.1f} |",
        f"| Time to first answer word (s) | {percentile(first, 50):.1f} | {percentile(first, 95):.1f} |",
    ]
    for stage in STAGES:
        values = [s["usage"].get(stage, 0) / 1000 for s in ok if stage in s["usage"]]
        if values:
            name = stage[:-3].capitalize()
            lines.append(f"| {name} stage (s) | {percentile(values, 50):.1f} | {percentile(values, 95):.1f} |")
    lines += [
        f"| Tokens per question (in + out) | {percentile(totals, 50):,.0f} | {percentile(totals, 95):,.0f} |",
        f"| Cost per question (USD) | {percentile(cost, 50):.5f} | {percentile(cost, 95):.5f} |",
        "",
        f"Accuracy: {sum(s['passed'] for s in samples)}/{len(samples)} "
        f"({100 * sum(s['passed'] for s in samples) / max(1, len(samples)):.0f}%). "
        + ", ".join(f"{lvl} {sum(v)}/{len(v)}" for lvl, v in by_level.items()) + ".",
        "",
        f"Reused prompt tokens: {sum(cached):,} of {sum(tokens_in):,} input tokens "
        f"({100 * sum(cached) / max(1, sum(tokens_in)):.0f}%). Total cost of the run: ${sum(cost):.4f}.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", required=True)
    parser.add_argument("--questions", default=str(HERE / "healthcare_questions.json"))
    parser.add_argument("--api-key", default="", help="only if the server sets API_KEY")
    parser.add_argument("--input-price", type=float, default=0.0, help="USD per 1M input tokens")
    parser.add_argument("--output-price", type=float, default=0.0, help="USD per 1M output tokens")
    parser.add_argument("--delay", type=float, default=4.0, help="seconds between questions (rate limits)")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--limit", type=int, default=0)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
