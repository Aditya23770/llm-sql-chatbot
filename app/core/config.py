"""Infrastructure settings from environment variables (or a local .env file).

Behaviour that you tune often (prompt, few-shots, generation options, rate limits, row caps) is
NOT here: it lives in config/runtime_config.json and can be overridden live in Redis.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM: any OpenAI-compatible endpoint (llama.cpp server, Ollama, vLLM, Groq, Together, ...)
    llm_base_url: str = "http://localhost:8080/v1"
    llm_model: str = "qwen2.5-coder-1.5b-instruct"
    llm_api_key: str = ""
    llm_timeout_seconds: float = 60.0

    # Database. Vercel's Neon integration sets DATABASE_URL; DB_URL also works.
    db_url: str = Field(default="", validation_alias=AliasChoices("DB_URL", "DATABASE_URL"))
    seed_demo_data: bool = False  # create the demo tables on startup if they don't exist yet
    db_schema: str = "public"
    db_statement_timeout_ms: int = 5_000
    schema_cache_ttl_seconds: int = 600
    schema_hints_path: Path = PROJECT_ROOT / "data" / "schema_hints.json"

    # Redis. Vercel's Upstash integration sets REDIS_URL. Used for cache, runtime config and rate limits.
    redis_url: str = Field(default="", validation_alias=AliasChoices("REDIS_URL", "KV_URL"))
    cache_backend: str = "auto"  # auto | redis | memory | none
    cache_ttl_seconds: int = 3_600

    # Runtime config (prompt etc.): bundled defaults, overridable in Redis
    runtime_config_path: Path = PROJECT_ROOT / "config" / "runtime_config.json"
    runtime_config_ttl_seconds: int = 60

    # RAG over the project docs in docs/knowledge_base (build the index with scripts/build_rag_index.py).
    # The embedding endpoint and key default to the LLM's, so Together needs no extra settings.
    rag_enabled: bool = False
    rag_top_k: int = 4
    embedding_model: str = "BAAI/bge-base-en-v1.5"
    embedding_base_url: str = ""
    embedding_api_key: str = ""

    # API protection
    admin_token: str = ""  # enables POST /api/admin/* when set; send it as the X-Admin-Token header
    api_key: str = ""  # optional: when set, /api/query also requires the X-API-Key header
    trust_proxy_headers: bool = True  # read the client IP from x-forwarded-for (true on Vercel)
    cors_origins: list[str] = []  # the bundled UI is same-origin and needs none

    @field_validator("schema_hints_path", "runtime_config_path")
    @classmethod
    def _relative_to_project(cls, value: Path) -> Path:
        # SCHEMA_HINTS_PATH=data/x.json means the same file locally and on Vercel.
        return value if value.is_absolute() else PROJECT_ROOT / value


@lru_cache
def get_settings() -> Settings:
    return Settings()
