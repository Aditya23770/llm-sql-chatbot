"""Eval endpoints. Off (404) unless EVAL_REFERENCE_ENABLED is true, which is meant for previews only.

Only checked-in benchmark questions can be used, looked up by id. Their reference SQL runs through the same
read-only executor as every other query, and nothing from the request becomes SQL or a question.
"""

import json
import time
import uuid
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_app_settings, get_container, require_api_key
from app.container import Container
from app.core.config import Settings
from app.infrastructure.rag.pgvector_kb import CANDIDATE_POOL
from app.services.evals.grading import grade
from app.services.evals.retrieval import KS, expected_tables, retrieval_metrics, table_from_heading
from app.services.job_sink import JobStoreSink

router = APIRouter(prefix="/api/eval", tags=["eval"])


@lru_cache(maxsize=2)
def _questions(path: str) -> dict[str, dict]:
    return {q["id"]: q for q in json.loads(Path(path).read_text(encoding="utf-8"))}


def _question(settings: Settings, question_id: str) -> dict:
    if not settings.eval_reference_enabled:
        raise HTTPException(status_code=404, detail="Not found.")
    question = _questions(str(settings.eval_questions_path)).get(question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="Unknown question id.")
    return question


async def _reference(question: dict, container: Container) -> dict:
    if not question.get("sql"):
        return {"id": question["id"], "expect_refusal": bool(question.get("expect_refusal")), "rows": []}
    columns, rows = await container.executor.fetch(question["sql"], 1000)
    return {"id": question["id"], "columns": columns, "rows": rows}


@router.get("/reference/{question_id}", dependencies=[Depends(require_api_key)])
async def reference(question_id: str, settings: Settings = Depends(get_app_settings),
                    container: Container = Depends(get_container)) -> dict:
    return await _reference(_question(settings, question_id), container)


@router.get("/run/{question_id}", dependencies=[Depends(require_api_key)])
async def run(question_id: str, settings: Settings = Depends(get_app_settings),
              container: Container = Depends(get_container)) -> dict:
    """Asks one benchmark question through the full agent path (job store included) and grades it."""
    question = _question(settings, question_id)
    if container.agent is None or container.job_store is None:
        raise HTTPException(status_code=503, detail="The assistant is not configured.")
    expected = await _reference(question, container)
    job_id = str(uuid.uuid4())
    sink = JobStoreSink(container.job_store, job_id)
    await sink.start()
    started = time.perf_counter()
    answer = await container.agent.run(question["question"], session_id="", sink=sink)
    wall_ms = round((time.perf_counter() - started) * 1000)
    result = answer.model_dump()
    return {
        "id": question_id, "level": question.get("level", ""), "job_id": job_id,
        "status": sink.state.status, "passed": sink.state.status == "done" and grade(expected, result),
        "wall_ms": wall_ms, "usage": answer.usage, "queries": [q.sql for q in answer.queries],
        "analysis": answer.analysis or answer.reply or "", "progress": sink.state.progress,
    }



@router.get("/retrieval/{question_id}", dependencies=[Depends(require_api_key)])
async def retrieval(question_id: str, settings: Settings = Depends(get_app_settings),
                    container: Container = Depends(get_container)) -> dict:
    """Searches the knowledge base with one benchmark question and scores the top chunks against the tables
    its reference SQL reads (recall@k, precision@k, hit@k for k = 1, 3, 5, and MRR)."""
    question = _question(settings, question_id)
    if not question.get("sql"):
        raise HTTPException(status_code=404, detail="This question has no reference SQL to score against.")
    if container.knowledge_base is None:
        raise HTTPException(status_code=503, detail="The knowledge base is not configured.")
    started = time.perf_counter()
    pool = await container.knowledge_base.search(question["question"], CANDIDATE_POOL)
    search_ms = round((time.perf_counter() - started) * 1000)
    chunks = pool[: max(KS)]
    expected = expected_tables(question["sql"])
    retrieved = [table_from_heading(c.heading) for c in chunks]
    # Every candidate with its similarity and keyword match, so the benchmark can try boost weights offline.
    match = getattr(container.knowledge_base, "keyword_match", None)
    keywords = match(question["question"], pool) if match else [None] * len(pool)
    candidates = [{"table": table_from_heading(c.heading), "similarity": c.similarity, "keyword": kw}
                  for c, kw in zip(pool, keywords, strict=True)]
    return {"id": question_id, "level": question.get("level", ""), "expected": expected, "retrieved": retrieved,
            "scores": [c.score for c in chunks], "search_ms": search_ms, "candidates": candidates,
            "metrics": retrieval_metrics(expected, retrieved)}
