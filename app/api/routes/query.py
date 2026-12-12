from fastapi import APIRouter, Depends

from app.api.dependencies import enforce_rate_limit, get_container, require_api_key
from app.api.schemas import ErrorResponse, QueryRequest, QueryResponse
from app.container import Container

router = APIRouter(prefix="/api", tags=["query"])


@router.post(
    "/query",
    response_model=QueryResponse,
    responses={422: {"model": ErrorResponse}, 429: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    dependencies=[Depends(require_api_key), Depends(enforce_rate_limit)],
)
async def query(body: QueryRequest, container: Container = Depends(get_container)) -> QueryResponse:
    result = await container.service.answer(body.question)
    extra = dict(result.extra)
    return QueryResponse(
        question=result.question,
        sql=result.sql,
        columns=result.columns,
        rows=result.rows,
        row_count=len(result.rows),
        truncated=result.truncated,
        cached=result.cached,
        model=result.model,
        notice=extra.pop("notice", None),
        reply=result.reply or None,
        suggestions=list(result.suggestions),
        scope_note=extra.pop("scope_note", None),
        guard=extra.pop("guard", None),
        knowledge_chunks=extra.pop("knowledge_chunks", None),
        prompt_version=extra.pop("prompt_version", None),
        timings_ms={k: int(v) for k, v in extra.items() if k.endswith("_ms")},
    )
