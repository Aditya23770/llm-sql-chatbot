"""The one use case of this app: answer a natural-language question with SQL and its results."""

import hashlib
import logging
import time

from app.core.exceptions import InvalidQuestionError
from app.domain.entities import QueryResult, RuntimeConfig
from app.domain.ports import Cache, ConfigRepository, KnowledgeBase, LLMClient, QueryExecutor, SchemaRepository
from app.services.prompt_builder import PromptBuilder
from app.services.reply_parser import extract_reply, extract_suggestions
from app.services.sql_guard import SQLGuard

logger = logging.getLogger(__name__)

_REFUSALS = {"not_allowed", "unanswerable"}


class TextToSQLService:
    """Orchestrates config -> cache -> schema -> prompt -> LLM -> guard -> database. Depends only on ports."""

    def __init__(
        self,
        llm: LLMClient,
        schema_repository: SchemaRepository,
        executor: QueryExecutor,
        cache: Cache,
        config_repository: ConfigRepository,
        prompt_builder: PromptBuilder | None = None,
        cache_namespace: str = "",
        knowledge_base: KnowledgeBase | None = None,
        knowledge_top_k: int = 4,
    ) -> None:
        self._llm = llm
        self._schema_repository = schema_repository
        self._executor = executor
        self._cache = cache
        self._config_repository = config_repository
        self._prompt_builder = prompt_builder or PromptBuilder()
        # Model and dataset go into the cache key, so switching either never serves the other's answers.
        self._cache_namespace = cache_namespace
        self._knowledge_base = knowledge_base
        self._knowledge_top_k = knowledge_top_k

    async def answer(self, question: str) -> QueryResult:
        started = time.perf_counter()
        config = await self._config_repository.get_runtime_config()
        question = self._validate(question, config)
        key = self._cache_key(question, config)

        cached = await self._cache.get(key)
        if cached is not None:
            logger.info("cache hit for %r", question)
            return QueryResult(question=question, cached=True, extra=_timing(started), **cached)

        schema = await self._schema_repository.get_schema()
        knowledge = (await self._knowledge_base.search(question, self._knowledge_top_k)
                     if self._knowledge_base is not None else [])
        system_prompt = self._prompt_builder.build_system_prompt(config.prompt, schema, knowledge)

        llm_started = time.perf_counter()
        completion = await self._llm.complete(system_prompt, question, config.generation)
        llm_ms = _ms(llm_started)
        usage = {
            "llm_ms": round(llm_ms),
            "input_tokens": completion.input_tokens,
            "output_tokens": completion.output_tokens,
            "prompt_version": config.prompt.version,
        }

        suggestions = extract_suggestions(completion.text)
        reply = extract_reply(completion.text)
        if reply is not None:  # a conversational answer: nothing to run against the database
            logger.info("question=%r reply model=%s llm_ms=%.0f", question, completion.model, llm_ms)
            payload = {"sql": "", "columns": [], "rows": [], "truncated": False, "model": completion.model,
                       "reply": reply, "suggestions": suggestions}
            await self._cache.set(key, payload)
            return QueryResult(question=question, extra={**_timing(started), **usage}, **payload)

        sql = SQLGuard(max_rows=config.max_result_rows).sanitize(completion.text)
        logger.info("question=%r sql=%r model=%s llm_ms=%.0f", question, sql, completion.model, llm_ms)

        db_started = time.perf_counter()
        columns, rows = await self._executor.fetch(sql, config.max_result_rows)
        db_ms = _ms(db_started)

        payload = {
            "sql": sql,
            "columns": columns,
            "rows": rows,
            "truncated": len(rows) >= config.max_result_rows,
            "model": completion.model,
            "suggestions": suggestions,
        }
        notice = _refusal_notice(columns, rows)
        if notice is None:  # never cache a refusal: the next phrasing may be answerable
            await self._cache.set(key, payload)
        extra = {**_timing(started), **usage, "db_ms": round(db_ms)}
        if notice:
            extra["notice"] = notice
        return QueryResult(question=question, extra=extra, **payload)

    @staticmethod
    def _validate(question: str, config: RuntimeConfig) -> str:
        cleaned = " ".join(question.split())
        if not cleaned:
            raise InvalidQuestionError("Please type a question.")
        if len(cleaned) > config.max_question_length:
            raise InvalidQuestionError(f"Questions are limited to {config.max_question_length} characters.")
        return cleaned

    def _cache_key(self, question: str, config: RuntimeConfig) -> str:
        # The prompt version is part of the key, so editing the prompt in Redis invalidates old answers.
        raw = f"{self._cache_namespace}:{config.prompt.version}:{question.lower()}"
        return "sqlchat:answer:" + hashlib.sha256(raw.encode()).hexdigest()


def _refusal_notice(columns: list[str], rows: list[dict]) -> str | None:
    if columns[:1] == ["error"] and len(rows) == 1 and rows[0].get("error") in _REFUSALS:
        return str(rows[0].get("reason") or rows[0]["error"])
    return None


def _ms(since: float) -> float:
    return (time.perf_counter() - since) * 1000


def _timing(started: float) -> dict:
    return {"total_ms": round(_ms(started))}
