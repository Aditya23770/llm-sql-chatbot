"""Reference answers for the eval script. Off unless EVAL_REFERENCE_ENABLED is true.

Only the reference SQL stored with a checked-in benchmark question can run here, looked up by its id,
through the same read-only guard and executor as every other query. Nothing from the request becomes SQL.
"""

import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_app_settings, get_container, require_api_key
from app.container import Container
from app.core.config import Settings

router = APIRouter(prefix="/api/eval", tags=["eval"])


@lru_cache(maxsize=2)
def _questions(path: str) -> dict[str, dict]:
    return {q["id"]: q for q in json.loads(Path(path).read_text(encoding="utf-8"))}


@router.get("/reference/{question_id}", dependencies=[Depends(require_api_key)])
async def reference(question_id: str, settings: Settings = Depends(get_app_settings),
                    container: Container = Depends(get_container)) -> dict:
    if not settings.eval_reference_enabled:
        raise HTTPException(status_code=404, detail="Not found.")
    question = _questions(str(settings.eval_questions_path)).get(question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="Unknown question id.")
    if not question.get("sql"):
        return {"id": question_id, "expect_refusal": bool(question.get("expect_refusal")), "rows": []}
    columns, rows = await container.executor.fetch(question["sql"], 1000)
    return {"id": question_id, "columns": columns, "rows": rows}
