"""Maintenance endpoints, off unless ADMIN_TOKEN is set. They return counts only, never content or secrets."""

import hmac
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import APIKeyHeader

from app.api.dependencies import UnauthorizedError, client_id, get_app_settings, get_container
from app.container import Container, build_embedder
from app.core.config import Settings
from app.infrastructure.database.engine import create_engine
from app.infrastructure.rag.indexer import build_index

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"], include_in_schema=False)
_admin_header = APIKeyHeader(name="X-Admin-Token", auto_error=False)


async def require_admin(
    request: Request,
    token: str | None = Depends(_admin_header),
    settings: Settings = Depends(get_app_settings),
    container: Container = Depends(get_container),
) -> None:
    if not settings.admin_token:
        raise HTTPException(status_code=404, detail="Not Found")  # looks like the route does not exist
    # Throttle before checking the token, so guessing is slow: 3 tries a minute, 20 a day per client.
    await container.rate_limiter.hit(f"admin:{client_id(request, settings)}", 3, 20, 0)
    if not token or not hmac.compare_digest(token.encode(), settings.admin_token.encode()):
        raise UnauthorizedError("Invalid or missing admin token.")


@router.post("/rag/rebuild", dependencies=[Depends(require_admin)])
async def rebuild_rag_index(settings: Settings = Depends(get_app_settings)) -> dict:
    """Re-embed the schema rules into rag.kb_chunks. Run once after the schema (or its rules) change."""
    if not settings.db_url:
        raise HTTPException(status_code=503, detail="The database is not configured.")
    engine = create_engine(settings.db_url)
    embedder = build_embedder(settings)
    try:
        report = await build_index(engine, embedder, rules_path=settings.schema_rules_path)
    except Exception as exc:
        logger.error("rag rebuild failed: %s", exc.__class__.__name__)
        raise HTTPException(status_code=502, detail="The index could not be built. See the server logs.") from None
    finally:
        await embedder.aclose()
        await engine.dispose()
    return {"status": "ok", "chunks": report.chunks, "files": report.files, "dimensions": report.dimensions,
            "embedding_model": report.embedding_model, "seconds": report.seconds}
