"""The one use case of this app: answer a natural-language question with SQL and its results."""

import hashlib
import logging

from app.core.exceptions import InvalidQuestionError
from app.domain.entities import QueryResult
from app.domain.ports import Cache, LLMClient, QueryExecutor, SchemaRepository
from app.services.prompt_builder import PromptBuilder
from app.services.sql_guard import SQLGuard

logger = logging.getLogger(__name__)


class TextToSQLService:
    """Orchestrates cache -> schema -> prompt -> LLM -> guard -> database. Depends only on ports."""

    def __init__(
        self,
        llm: LLMClient,
        schema_repository: SchemaRepository,
        executor: QueryExecutor,
        cache: Cache,
        prompt_builder: PromptBuilder,
        sql_guard: SQLGuard,
        max_rows: int,
        max_question_length: int,
    ) -> None:
        self._llm = llm
        self._schema_repository = schema_repository
        self._executor = executor
        self._cache = cache
        self._prompt_builder = prompt_builder
        self._sql_guard = sql_guard
        self._max_rows = max_rows
        self._max_question_length = max_question_length

    async def answer(self, question: str) -> QueryResult:
        question = self._validate(question)
        key = self._cache_key(question)

        cached = await self._cache.get(key)
        if cached is not None:
            logger.info("cache hit for %r", question)
            return QueryResult(question=question, cached=True, **cached)

        schema = await self._schema_repository.get_schema()
        system_prompt = self._prompt_builder.build_system_prompt(schema)
        completion = await self._llm.complete(system_prompt, question)
        sql = self._sql_guard.sanitize(completion.text)
        logger.info("question=%r sql=%r model=%s", question, sql, completion.model)

        columns, rows = await self._executor.fetch(sql, self._max_rows)
        truncated = len(rows) >= self._max_rows
        payload = {"sql": sql, "columns": columns, "rows": rows, "truncated": truncated, "model": completion.model}
        await self._cache.set(key, payload)
        return QueryResult(question=question, **payload)

    def _validate(self, question: str) -> str:
        cleaned = " ".join(question.split())
        if not cleaned:
            raise InvalidQuestionError("Please type a question.")
        if len(cleaned) > self._max_question_length:
            raise InvalidQuestionError(f"Questions are limited to {self._max_question_length} characters.")
        return cleaned

    @staticmethod
    def _cache_key(question: str) -> str:
        return "sqlchat:v2:" + hashlib.sha256(question.lower().encode()).hexdigest()
