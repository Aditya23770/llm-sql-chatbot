import random
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, Response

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


_DEFAULT_HEADING = "Ask a question about the data."


@router.get("/landing")
async def landing(response: Response, container: Container = Depends(get_container)) -> dict:
    """A fresh start page on every visit: a random heading, the pinned questions plus a random sample of the
    rest, and the loader lines in random order. All text comes from the runtime config (Redis or the file)."""
    response.headers["Cache-Control"] = "no-store"
    config = await container.config_repository.get_runtime_config()
    page = config.landing
    pool = list(page.questions) or [s.question for s in config.prompt.few_shots if s.sql and " AS error" not in s.sql]
    pinned = [q for q in page.pinned_questions if q][: page.show_questions]
    rest = [q for q in pool if q not in pinned]
    picked = pinned + random.sample(rest, min(len(rest), page.show_questions - len(pinned)))
    lines = list(page.loader_lines)
    random.shuffle(lines)
    return {
        "name": config.prompt.persona.name,
        "heading": random.choice(page.headings) if page.headings else _DEFAULT_HEADING,
        "questions": picked,
        "loader_lines": lines,
    }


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

