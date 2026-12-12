"""Application settings, loaded once from environment variables or a local .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Every setting can be overridden by an environment variable of the same name (case-insensitive)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- LLM: any OpenAI-compatible chat endpoint (llama.cpp server, Ollama, vLLM, Groq, ...) ---
    llm_base_url: str = "http://localhost:8080/v1"
    llm_model: str = "qwen2.5-coder-1.5b-instruct"
    llm_api_key: str = ""  # optional bearer token for the inference server
    llm_timeout_seconds: float = 60.0
    llm_max_tokens: int = Field(default=256, gt=0)
    llm_temperature: float = 0.0

    # --- Database ---
    db_url: str = ""  # postgres://, postgresql:// or postgresql+asyncpg:// all work
    db_schema: str = "public"
    db_statement_timeout_ms: int = 5_000
    max_result_rows: int = Field(default=200, gt=0)

    # --- Schema metadata ---
    schema_cache_ttl_seconds: int = 600
    schema_hints_path: Path = PROJECT_ROOT / "data" / "schema_hints.json"

    # --- Result cache: "memory" (default), "redis" or "none" ---
    cache_backend: str = "memory"
    redis_url: str = ""
    cache_ttl_seconds: int = 3_600

    # --- API protection ---
    api_key: str = ""  # when set, /api/query requires the X-API-Key header
    rate_limit_per_minute: int = 20  # per client IP, per instance; 0 disables
    cors_origins: list[str] = []  # same-origin UI needs none
    max_question_length: int = 500


@lru_cache
def get_settings() -> Settings:
    return Settings()
