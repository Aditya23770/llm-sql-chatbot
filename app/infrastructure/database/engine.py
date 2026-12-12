"""Creates the async SQLAlchemy engine from whatever Postgres URL the host gives us."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.exceptions import DatabaseUnavailableError


def normalize_postgres_url(url: str) -> str:
    """Accept postgres://, postgresql:// or postgresql+asyncpg:// and libpq's sslmode (Neon, Supabase)."""
    if not url:
        raise DatabaseUnavailableError("DB_URL is not set.")
    parts = urlsplit(url)
    scheme = parts.scheme
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    query = dict(parse_qsl(parts.query))
    if "sslmode" in query and scheme == "postgresql+asyncpg":
        query["ssl"] = query.pop("sslmode")
    query.pop("channel_binding", None)  # libpq-only option asyncpg rejects
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def create_engine(url: str) -> AsyncEngine:
    # NullPool: serverless instances are short-lived, and Neon pools connections on its side.
    return create_async_engine(normalize_postgres_url(url), poolclass=NullPool)
