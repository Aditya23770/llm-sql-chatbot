from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends

from app.api.dependencies import get_app_settings, get_container
from app.api.schemas import HealthResponse
from app.container import Container
from app.core.config import Settings
from app.domain.contracts import SchemaRules
from app.services.prompting.prompt_builder import PromptBuilder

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


@router.get("/examples")
async def examples(container: Container = Depends(get_container)) -> dict:
    """Answerable example questions from the runtime config, so the UI fits whichever dataset is loaded."""
    config = await container.config_repository.get_runtime_config()
    questions = [s.question for s in config.prompt.few_shots if s.sql and " AS error" not in s.sql]
    return {"examples": questions[:6]}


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


@router.get("/datamap")
async def datamap(settings: Settings = Depends(get_app_settings)) -> dict:
    """A plain description of each table, for the page's data map. Names and descriptions only."""
    rules = _rules(str(settings.schema_rules_path))
    return {
        "tables": [
            {"name": name, "description": rule.description.split(" Joins:")[0].strip(),
             "columns": len(rule.columns)}
            for name, rule in rules.tables.items()
        ]
    }


@lru_cache(maxsize=2)
def _rules(path: str) -> SchemaRules:
    return SchemaRules.from_file(Path(path))

