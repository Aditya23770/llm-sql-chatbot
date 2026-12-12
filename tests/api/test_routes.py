from fastapi.testclient import TestClient

from app.container import Container
from app.core.config import Settings
from app.infrastructure.cache.backends import NullCache
from app.infrastructure.ratelimit.limiters import MemoryRateLimiter
from app.main import create_app
from app.services.text_to_sql_service import TextToSQLService
from tests.fakes import FakeExecutor, FakeLLM, FakeSchema, default_config


def make_client(api_key: str = "") -> TestClient:
    llm = FakeLLM("<sql>SELECT name FROM customers;</sql>")
    schema, executor, config = FakeSchema(), FakeExecutor(), default_config()
    service = TextToSQLService(llm, schema, executor, NullCache(), config)
    container = Container(llm, schema, executor, NullCache(), config, MemoryRateLimiter(), service)
    return TestClient(create_app(Settings(api_key=api_key), container))


def test_query_returns_sql_rows_and_timings():
    with make_client() as client:
        response = client.post("/api/query", json={"question": "list customers"})
    assert response.status_code == 200
    body = response.json()
    assert body["sql"].startswith("SELECT name FROM customers") and body["row_count"] == 1
    assert "total_ms" in body["timings_ms"]


def test_api_key_is_enforced_only_when_configured():
    with make_client(api_key="secret") as client:
        assert client.post("/api/query", json={"question": "q"}).status_code == 401
        assert client.post("/api/query", json={"question": "q"}, headers={"X-API-Key": "secret"}).status_code == 200


def test_rate_limit_returns_429():
    with make_client() as client:
        codes = [client.post("/api/query", json={"question": "q"}).status_code for _ in range(11)]
    assert codes[-1] == 429 and codes[0] == 200


def test_health_and_index():
    with make_client() as client:
        assert client.get("/api/health").json()["status"] == "ok"
        assert "Data-Whisperer" in client.get("/").text
