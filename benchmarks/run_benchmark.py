"""Latency and accuracy benchmark for the text-to-SQL pipeline.

Modes
  oracle   In-process pipeline (config, prompt, guard, Postgres, cache) with the LLM replaced by the
           reference SQL. Measures everything except model time, plus the cache-hit path.
  service  In-process pipeline with the real LLM from LLM_BASE_URL / LLM_MODEL.
  http     POSTs each question to a running server (local uvicorn or the Vercel URL).

Accuracy is execution accuracy: the returned rows are compared with the rows of the reference SQL
(order-insensitive, numbers rounded to 2 places). It needs DATABASE_URL; without it only latency is reported.

Examples
  python -m benchmarks.run_benchmark --mode oracle
  python -m benchmarks.run_benchmark --mode service --repeat 2
  python -m benchmarks.run_benchmark --mode http --url https://<app>.vercel.app --delay 7
"""

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.container import Container, cache_namespace
from app.core.config import get_settings
from app.core.exceptions import ChatbotError
from app.domain.entities import Completion, GenerationOptions
from app.domain.ports import LLMClient
from app.infrastructure.cache.backends import MemoryCache
from app.services.text_to_sql_service import TextToSQLService

HERE = Path(__file__).resolve().parent


@dataclass
class Sample:
    id: str
    level: str
    passed: bool | None
    latency_ms: float
    cached: bool = False
    llm_ms: float | None = None
    db_ms: float | None = None
    output_tokens: int | None = None
    error: str | None = None
    sql: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class OracleLLM(LLMClient):
    """Answers with the reference SQL, so the run isolates everything around the model."""

    def __init__(self, questions: list[dict]) -> None:
        self._answers = {
            " ".join(q["question"].split()): (
                "<sql>SELECT 'not_allowed' AS error, 'refused' AS reason;</sql>" if q.get("expect_refusal")
                else f"<thinking>reference</thinking>\n<sql>{q['sql']};</sql>"
            )
            for q in questions
        }

    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion:
        return Completion(text=self._answers[user_message], model="oracle", input_tokens=len(system_prompt) // 4,
                          output_tokens=0)


def _normalize(rows: list[dict] | list[list]) -> list[tuple]:
    def norm(value: Any) -> Any:
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return round(float(value), 2)
        try:
            return round(float(str(value)), 2)
        except ValueError:
            return str(value).strip().lower()

    out = []
    for row in rows:
        values = row.values() if isinstance(row, dict) else row
        out.append(tuple(sorted((norm(v) for v in values), key=repr)))
    return sorted(out, key=repr)


def _matches(expected: list[tuple], actual: list[tuple]) -> bool:
    """Exact match, or the answer contains every expected value per row (extra helpful columns are fine)."""
    if expected == actual:
        return True
    if len(expected) != len(actual):
        return False
    return all(set(e) <= set(a) for e, a in zip(expected, sorted(actual, key=repr), strict=True))


async def _expected_rows(container: Container | None, questions: list[dict]) -> dict[str, list[tuple]]:
    if container is None or not get_settings().db_url:
        return {}
    expected = {}
    for q in questions:
        if q.get("sql"):
            _, rows = await container.executor.fetch(q["sql"], 1000)
            expected[q["id"]] = _normalize(rows)
    return expected


def _grade(q: dict, expected: dict, rows: list | None, notice: str | None) -> bool | None:
    if q.get("expect_refusal"):
        return notice is not None
    if q["id"] not in expected:
        return None
    return rows is not None and notice is None and _matches(expected[q["id"]], _normalize(rows))


async def _run_in_process(service: TextToSQLService, questions, expected, repeat) -> list[Sample]:
    samples = []
    for _ in range(repeat):
        for q in questions:
            started = time.perf_counter()
            try:
                result = await service.answer(q["question"])
            except ChatbotError as exc:
                samples.append(Sample(q["id"], q["level"], bool(q.get("expect_refusal")),
                                      (time.perf_counter() - started) * 1000, error=str(exc)))
                continue
            latency = (time.perf_counter() - started) * 1000
            notice = result.extra.get("notice")
            samples.append(Sample(
                q["id"], q["level"], _grade(q, expected, result.rows, notice), latency, result.cached,
                result.extra.get("llm_ms"), result.extra.get("db_ms"), result.extra.get("output_tokens"),
                sql=result.sql,
            ))
    return samples


async def _run_http(url: str, api_key: str, questions, expected, repeat, delay) -> list[Sample]:
    samples = []
    headers = {"X-API-Key": api_key} if api_key else {}
    async with httpx.AsyncClient(base_url=url.rstrip("/"), timeout=120, headers=headers) as client:
        for _ in range(repeat):
            for q in questions:
                started = time.perf_counter()
                response = await client.post("/api/query", json={"question": q["question"]})
                latency = (time.perf_counter() - started) * 1000
                body = response.json()
                if response.status_code != 200:
                    refused_ok = bool(q.get("expect_refusal")) and response.status_code == 422
                    samples.append(Sample(q["id"], q["level"], refused_ok, latency,
                                          error=f"{response.status_code}: {body.get('detail', body)}"))
                else:
                    timings = body.get("timings_ms", {})
                    samples.append(Sample(
                        q["id"], q["level"], _grade(q, expected, body["rows"], body.get("notice")), latency,
                        body.get("cached", False), timings.get("llm_ms"), timings.get("db_ms"),
                        timings.get("output_tokens"), sql=body.get("sql"),
                    ))
                if delay:
                    await asyncio.sleep(delay)
    return samples


def _pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(p / 100 * (len(ordered) - 1))))
    return ordered[index]


def _summary(samples: list[Sample], label: str) -> str:
    def row(name: str, group: list[Sample]) -> str:
        lat = [s.latency_ms for s in group]
        graded = [s for s in group if s.passed is not None]
        acc = f"{sum(s.passed for s in graded)}/{len(graded)}" if graded else "n/a"
        llm = [s.llm_ms for s in group if s.llm_ms is not None]
        db = [s.db_ms for s in group if s.db_ms is not None]
        llm_txt = f"{statistics.median(llm):.0f}" if llm else "-"
        db_txt = f"{statistics.median(db):.0f}" if db else "-"
        return (f"| {name} | {len(group)} | {acc} | {_pct(lat, 50):.0f} | {_pct(lat, 95):.0f} | "
                f"{statistics.mean(lat):.0f} | {llm_txt} | {db_txt} |")

    lines = [f"### {label}", "",
             "| Slice | Runs | Accuracy | p50 ms | p95 ms | mean ms | LLM p50 ms | DB p50 ms |",
             "|---|---|---|---|---|---|---|---|"]
    misses = [s for s in samples if not s.cached]
    hits = [s for s in samples if s.cached]
    lines.append(row("all (cache miss)", misses))
    for level in ("easy", "medium", "hard", "edge"):
        group = [s for s in misses if s.level == level]
        if group:
            lines.append(row(f"{level}", group))
    if hits:
        lines.append(row("cache hit", hits))
    failed = [s for s in misses if s.passed is False]
    if failed:
        lines += ["", "Failed: " + ", ".join(f"{s.id}" + (f" ({s.error})" if s.error else "") for s in failed)]
    return "\n".join(lines)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["oracle", "service", "http"], default="oracle")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--questions", type=Path, default=HERE / "questions.json")
    parser.add_argument("--repeat", type=int, default=2, help="2 = a cold pass and a cached pass")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between HTTP calls (rate limits)")
    args = parser.parse_args()

    settings = get_settings()
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    container = Container.build(settings) if settings.db_url or args.mode != "http" else None
    try:
        expected = await _expected_rows(container, questions)
        if args.mode == "http":
            samples = await _run_http(args.url, settings.api_key, questions, expected, args.repeat, args.delay)
            label = f"http {args.url}"
        else:
            assert container is not None
            llm = OracleLLM(questions) if args.mode == "oracle" else container.llm
            cache = container.cache if container.redis is not None else MemoryCache(settings.cache_ttl_seconds)
            service = TextToSQLService(llm, container.schema_repository, container.executor, cache,
                                       container.config_repository, cache_namespace=cache_namespace(settings))
            samples = await _run_in_process(service, questions, expected, args.repeat)
            backend = "redis" if container.redis is not None else "memory"
            label = f"{args.mode} (model={'oracle' if args.mode == 'oracle' else settings.llm_model}, cache={backend})"
    finally:
        if container is not None:
            await container.aclose()

    results_dir = HERE / "results"
    results_dir.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with (results_dir / f"{args.mode}-{stamp}.jsonl").open("w", encoding="utf-8") as fh:
        for s in samples:
            fh.write(json.dumps(s.__dict__) + "\n")
    summary = _summary(samples, label)
    (results_dir / f"{args.mode}-latest.md").write_text(summary + "\n", encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    asyncio.run(main())
