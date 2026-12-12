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


async def test_conversational_reply_skips_the_database_and_is_cached():
    reply = ("<thinking>meta</thinking><reply>I answer questions about customers.</reply>\n"
             "<suggestions>\n- Top cities?\n</suggestions>")
    service, llm, executor = make_service(reply)
    first = await service.answer("What can I ask you?")
    assert first.reply == "I answer questions about customers." and first.sql == "" and first.rows == []
    assert first.suggestions == ["Top cities?"] and executor.executed == []
    second = await service.answer("what can I ask you?")
    assert second.cached and second.reply == first.reply and len(llm.calls) == 1


async def test_sql_answers_carry_follow_up_suggestions():
    raw = "<sql>SELECT name FROM customers;</sql>\n<suggestions>\nWho ordered most?\n</suggestions>"
    service, _, _ = make_service(raw)
    result = await service.answer("customers")
    assert result.sql == "SELECT name FROM customers LIMIT 200"
    assert result.suggestions == ["Who ordered most?"]


async def test_switching_models_never_serves_the_old_models_answers():
    # Regression: the cache key used to ignore the model, so a model switch kept serving old answers.
    cache = MemoryCache(60)
    old = TextToSQLService(FakeLLM("<sql>SELECT 1;</sql>"), FakeSchema(), FakeExecutor(), cache, default_config(),
                           cache_namespace="model-a|public")
    new_llm = FakeLLM("<sql>SELECT 2;</sql>")
    new = TextToSQLService(new_llm, FakeSchema(), FakeExecutor(), cache, default_config(),
                           cache_namespace="model-b|public")
    await old.answer("same question")
    result = await new.answer("same question")
    assert not result.cached and result.sql == "SELECT 2 LIMIT 200" and len(new_llm.calls) == 1


async def test_retrieved_knowledge_reaches_the_prompt():
    from app.domain.entities import KnowledgeChunk
    from app.domain.ports import KnowledgeBase

    class FakeKB(KnowledgeBase):
        async def search(self, question, k):
            return [KnowledgeChunk("02-architecture.md", "Safety", "Queries run READ ONLY.")][:k]

    llm = FakeLLM("<reply>It runs queries read-only.</reply>")
    service = TextToSQLService(llm, FakeSchema(), FakeExecutor(), MemoryCache(60), default_config(),
                               knowledge_base=FakeKB(), knowledge_top_k=2)
    await service.answer("How do you keep queries safe?")
    assert "Queries run READ ONLY." in llm.calls[0][0]
