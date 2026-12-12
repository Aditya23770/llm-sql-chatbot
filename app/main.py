"""ASGI entrypoint. Vercel detects `app` here; locally run `uvicorn app.main:app --reload`."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.error_handlers import register_error_handlers
from app.api.routes import admin, agent, evals, meta, query
from app.container import Container
from app.core.config import PROJECT_ROOT, Settings, get_settings
from app.core.logging import configure_logging

PUBLIC_DIR = PROJECT_ROOT / "public"


async def _seed_demo_data(settings: Settings) -> None:
    from app.infrastructure.database.demo_seeder import DemoSeeder
    from app.infrastructure.database.engine import create_engine

    engine = create_engine(settings.db_url)
    try:
        await DemoSeeder(engine, PROJECT_ROOT / "db" / "seed.sql").seed_if_empty()
    except Exception:
        logging.getLogger(__name__).exception("demo seeding failed")
    finally:
        await engine.dispose()


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = container or Container.build(settings)
        if settings.seed_demo_data and container is None:
            await _seed_demo_data(settings)
        yield
        await app.state.container.aclose()

    app = FastAPI(title="Data-Whisperer: LLM SQL Chatbot", version="2.0.0", lifespan=lifespan)
    app.state.settings = settings
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-API-Key"],
        )
    register_error_handlers(app)
    app.include_router(query.router)
    app.include_router(meta.router)
    app.include_router(admin.router)
    app.include_router(agent.router)
    app.include_router(evals.router)

    # On Vercel, files in public/ are served by the CDN before this app sees the request.
    # This route only matters for local development.
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(Path(PUBLIC_DIR) / "index.html")

    return app


app = create_app()
