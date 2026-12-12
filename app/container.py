"""Composition root: the only place that knows which concrete class implements each port."""

from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.domain.ports import (
    Cache,
    ConfigRepository,
    KnowledgeBase,
    LLMClient,
    QueryExecutor,
    RateLimiter,
    SchemaRepository,
)
from app.infrastructure.cache.backends import build_cache
from app.infrastructure.config.repositories import (
    FileConfigRepository,
    RedisConfigRepository,
    runtime_config_key,
)
from app.infrastructure.database.engine import create_engine
from app.infrastructure.database.query_executor import PostgresQueryExecutor
from app.infrastructure.database.schema_repository import PostgresSchemaRepository, SchemaHints
from app.infrastructure.database.unconfigured import UnconfiguredDatabase
from app.infrastructure.jobs.store import JobStore, build_job_store
from app.infrastructure.llm.openai_compatible import OpenAICompatibleClient
from app.infrastructure.memory.store import build_memory
from app.infrastructure.rag.embedder import OpenAICompatibleEmbedder
from app.infrastructure.rag.keywords import load_table_keywords
from app.infrastructure.rag.pgvector_kb import PgVectorKnowledgeBase
from app.infrastructure.ratelimit.limiters import MemoryRateLimiter, RedisRateLimiter
from app.infrastructure.redis.client import create_redis_client
from app.services.agent import AgentService
from app.services.sql_rule_engine import SqlRuleEngine
from app.services.text_to_sql_service import TextToSQLService


def build_embedder(settings: Settings) -> OpenAICompatibleEmbedder:
    """Embeddings default to the LLM's endpoint and key when their own are unset."""
    return OpenAICompatibleEmbedder(
        base_url=settings.embedding_base_url or settings.llm_base_url,
        model=settings.embedding_model,
        api_key=settings.embedding_api_key or settings.llm_api_key,
        dimensions=settings.embedding_dimensions,
    )


def rate_limit_namespace(settings: Settings) -> str:
    """Limit counters per deploy environment, so preview tests never count against production."""
    return "".join(ch for ch in settings.rate_limit_namespace.strip().lower() if ch.isalnum() or ch in "-_")


def cache_namespace(settings: Settings) -> str:
    """Answers are cached per model and per dataset."""
    return f"{settings.llm_model}|{settings.db_schema}"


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
    knowledge_base: KnowledgeBase | None = None
    agent: AgentService | None = None
    job_store: JobStore | None = None

    @classmethod
    def build(cls, settings: Settings) -> "Container":
        redis = create_redis_client(settings.redis_url)

        file_config = FileConfigRepository(settings.runtime_config_path)
        config_repository: ConfigRepository = (
            RedisConfigRepository(redis, file_config, settings.runtime_config_ttl_seconds,
                                  key=runtime_config_key(settings.db_schema))
            if redis else file_config
        )
        llm = OpenAICompatibleClient(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key=settings.llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
        )
        schema_repository: SchemaRepository
        executor: QueryExecutor
        knowledge_base: KnowledgeBase | None = None
        if settings.db_url:
            engine = create_engine(settings.db_url)
            schema_repository = PostgresSchemaRepository(
                engine, settings.db_schema, SchemaHints.from_file(settings.schema_hints_path),
                settings.schema_cache_ttl_seconds,
            )
            executor = PostgresQueryExecutor(engine, settings.db_statement_timeout_ms, settings.db_schema)
            # RAG is a core feature and always on. Retrieval never raises (it falls back to no context),
            # so an unbuilt index or an unreachable embedder degrades gracefully rather than breaking answers.
            knowledge_base = PgVectorKnowledgeBase(engine, build_embedder(settings),
                                                   min_similarity=settings.rag_min_similarity,
                                                   keyword_weight=settings.rag_keyword_weight,
                                                   table_keywords=load_table_keywords(settings.rag_keywords_path))
        else:
            schema_repository = executor = UnconfiguredDatabase()
        cache = build_cache(settings.cache_backend, settings.cache_ttl_seconds, redis)
        namespace = rate_limit_namespace(settings)
        rate_limiter: RateLimiter = (RedisRateLimiter(redis, namespace) if redis
                                     else MemoryRateLimiter(namespace))
        service = TextToSQLService(llm, schema_repository, executor, cache, config_repository,
                                   cache_namespace=cache_namespace(settings), knowledge_base=knowledge_base,
                                   knowledge_top_k=settings.rag_top_k)
        agent = AgentService(
            llm=llm,
            schema_repository=schema_repository,
            executor=executor,
            rule_engine=SqlRuleEngine.from_file(settings.schema_rules_path),
            config_repository=config_repository,
            memory=build_memory(redis, settings.memory_ttl_seconds),
            knowledge_base=knowledge_base,
            knowledge_top_k=settings.rag_top_k,
            max_tool_calls=settings.agent_max_tool_calls,
            result_row_cap=settings.agent_result_row_cap,
            memory_window=settings.memory_window_turns,
        )
        return cls(llm, schema_repository, executor, cache, config_repository, rate_limiter, service, redis,
                   knowledge_base, agent, build_job_store(redis, settings.job_ttl_seconds))

    async def aclose(self) -> None:
        await self.llm.aclose()
        if self.knowledge_base is not None:
            await self.knowledge_base.aclose()
        await self.executor.aclose()
        if self.redis is not None:
            await self.redis.aclose()
