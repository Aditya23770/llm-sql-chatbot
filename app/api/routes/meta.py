from fastapi import APIRouter, Depends

from app.api.dependencies import get_container
from app.api.schemas import HealthResponse
from app.container import Container
from app.services.prompt_builder import PromptBuilder

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/health", response_model=HealthResponse)
async def health(container: Container = Depends(get_container)) -> HealthResponse:
    redis_ok = None
    if container.redis is not None:
        try:
            redis_ok = bool(await container.redis.ping())
        except Exception:
            redis_ok = False
    return HealthResponse(status="ok", llm=await container.llm.health(), redis=redis_ok)


@router.get("/schema")
async def schema(container: Container = Depends(get_container)) -> dict:
    """The tables the model can see, so the UI can suggest questions."""
    db_schema = await container.schema_repository.get_schema()
    return {
        "tables": [
            {"name": t.name, "columns": [{"name": c.name, "type": c.data_type} for c in t.columns]}
            for t in db_schema.tables
        ],
        "rendered": PromptBuilder().render_schema(db_schema),
    }
