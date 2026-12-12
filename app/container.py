"""Composition root: the only place that knows which concrete class implements each port."""

from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.domain.ports import Cache, ConfigRepository, LLMClient, QueryExecutor, RateLimiter, SchemaRepository
from app.infrastructure.cache.backends import build_cache
from app.infrastructure.config.repositories import FileConfigRepository, RedisConfigRepository
from app.infrastructure.database.engine import create_engine
from app.infrastructure.database.query_executor import PostgresQueryExecutor
from app.infrastructure.database.schema_repository import PostgresSchemaRepository, SchemaHints
from app.infrastructure.database.unconfigured import UnconfiguredDatabase
from app.infrastructure.llm.openai_compatible import OpenAICompatibleClient
from app.infrastructure.ratelimit.limiters import MemoryRateLimiter, RedisRateLimiter
from app.infrastructure.redis_client import create_redis_client
from app.services.text_to_sql_service import TextToSQLService


@dataclass
class Container:
    llm: LLMClient
    schema_repository: SchemaRepository
    executor: QueryExecutor
    cache: Cache
    config_repository: ConfigRepository
    rate_limiter: RateLimiter
    service: TextToSQLService
    redis: Any | None = None

    @classmethod
    def build(cls, settings: Settings) -> "Container":
        redis = create_redis_client(settings.redis_url)

        file_config = FileConfigRepository(settings.runtime_config_path)
        config_repository: ConfigRepository = (
            RedisConfigRepository(redis, file_config, settings.runtime_config_ttl_seconds) if redis else file_config
        )
        llm = OpenAICompatibleClient(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key=settings.llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
        )
        schema_repository: SchemaRepository
        executor: QueryExecutor
        if settings.db_url:
            engine = create_engine(settings.db_url)
            schema_repository = PostgresSchemaRepository(
                engine, settings.db_schema, SchemaHints.from_file(settings.schema_hints_path),
                settings.schema_cache_ttl_seconds,
            )
            executor = PostgresQueryExecutor(engine, settings.db_statement_timeout_ms, settings.db_schema)
        else:
            schema_repository = executor = UnconfiguredDatabase()
        cache = build_cache(settings.cache_backend, settings.cache_ttl_seconds, redis)
        rate_limiter: RateLimiter = RedisRateLimiter(redis) if redis else MemoryRateLimiter()
        service = TextToSQLService(llm, schema_repository, executor, cache, config_repository)
        return cls(llm, schema_repository, executor, cache, config_repository, rate_limiter, service, redis)

    async def aclose(self) -> None:
        await self.llm.aclose()
        await self.executor.aclose()
        if self.redis is not None:
            await self.redis.aclose()
