import pytest

from app.core.exceptions import InvalidQuestionError, UnsafeSQLError
from app.infrastructure.cache.backends import MemoryCache
from app.services.text_to_sql_service import TextToSQLService
from tests.fakes import FakeExecutor, FakeLLM, FakeSchema, default_config


def make_service(reply="<sql>SELECT name FROM customers;</sql>", executor=None):
    llm, executor = FakeLLM(reply), executor or FakeExecutor()
    service = TextToSQLService(llm, FakeSchema(), executor, MemoryCache(60), default_config())
    return service, llm, executor


async def test_answers_and_then_serves_from_cache():
    service, llm, executor = make_service()
    first = await service.answer("  Who are   the customers? ")
    assert first.sql == "SELECT name FROM customers LIMIT 200"
    assert first.rows == [{"name": "Aisha Khan"}] and not first.cached
    second = await service.answer("who are the customers?")
    assert second.cached and len(llm.calls) == 1 and len(executor.executed) == 1


async def test_refusal_is_reported_and_not_cached():
    reply = "<sql>SELECT 'not_allowed' AS error, 'This assistant can only read data.' AS reason;</sql>"
    refusal = {"error": "not_allowed", "reason": "This assistant can only read data."}
    executor = FakeExecutor(["error", "reason"], [refusal])
    service, llm, _ = make_service(reply, executor)
    result = await service.answer("delete everyone")
    assert result.extra["notice"] == "This assistant can only read data."
    await service.answer("delete everyone")
    assert len(llm.calls) == 2


async def test_unsafe_sql_never_reaches_the_database():
    service, _, executor = make_service("DROP TABLE customers;")
    with pytest.raises(UnsafeSQLError):
        await service.answer("drop it")
    assert executor.executed == []


@pytest.mark.parametrize("question", ["", "   ", "x" * 501])
async def test_rejects_empty_or_long_questions(question):
    service, _, _ = make_service()
    with pytest.raises(InvalidQuestionError):
        await service.answer(question)
