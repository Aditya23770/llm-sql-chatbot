"""The polling endpoints: start runs the question inside the request; status serves what the job store holds."""

import uuid

from fastapi.testclient import TestClient

from app.container import Container
from app.core.config import Settings
from app.domain.contracts import AgentAnswer
from app.infrastructure.cache.backends import NullCache
from app.infrastructure.jobs.store import InMemoryJobStore
from app.infrastructure.ratelimit.limiters import MemoryRateLimiter
from app.main import create_app
from app.services.text_to_sql_service import TextToSQLService
from tests.fakes import FakeExecutor, FakeLLM, FakeSchema, default_config


class StubAgent:
    def __init__(self) -> None:
        self.sessions: list[str] = []

    async def run(self, question, session_id="", sink=None):
        self.sessions.append(session_id)
        await sink.progress("Understanding your question")
        await sink.set_phase("streaming")
        await sink.stream("Two visits were completed.")
        answer = AgentAnswer(analysis="Two visits were completed.", suggestions=["a", "b", "c"])
        await sink.finish({**answer.model_dump(), "question": question})
        return answer


def make_client(agent=None, store=None) -> tuple[TestClient, StubAgent, InMemoryJobStore]:
    llm, schema, executor, config = FakeLLM("<reply>hi</reply>"), FakeSchema(), FakeExecutor(), default_config()
    service = TextToSQLService(llm, schema, executor, NullCache(), config)
    agent = agent or StubAgent()
    store = store or InMemoryJobStore(ttl_seconds=60)
    container = Container(llm, schema, executor, NullCache(), config, MemoryRateLimiter(), service,
                          agent=agent, job_store=store)
    settings = Settings(db_url="postgresql://u:p@db.invalid/x")
    return TestClient(create_app(settings, container)), agent, store


def test_start_runs_the_question_and_returns_the_final_state():
    client, agent, _ = make_client()
    job = str(uuid.uuid4())
    with client:
        body = client.post("/api/query/start", json={"question": "completed visits?", "job_id": job},
                           headers={"X-Session-Id": "session-abc123"}).json()
        polled = client.get(f"/api/query/status/{job}").json()
    assert body["status"] == "done" and body["phase"] == "done"
    assert body["result"]["analysis"] == "Two visits were completed."
    assert body["progress"] == ["Understanding your question"]
    assert polled == body
    assert agent.sessions == ["session-abc123"]


def test_bad_session_header_means_no_memory_not_an_error():
    client, agent, _ = make_client()
    with client:
        response = client.post("/api/query/start", json={"question": "q", "job_id": str(uuid.uuid4())},
                               headers={"X-Session-Id": "../../etc"})
    assert response.status_code == 200 and agent.sessions == [""]


def test_job_id_must_be_a_uuid_and_unique():
    client, _, _ = make_client()
    job = str(uuid.uuid4())
    with client:
        assert client.post("/api/query/start", json={"question": "q", "job_id": "nope"}).status_code == 422
        assert client.get("/api/query/status/nope").status_code == 422
        assert client.post("/api/query/start", json={"question": "q", "job_id": job}).status_code == 200
        assert client.post("/api/query/start", json={"question": "q", "job_id": job}).status_code == 409


def test_unknown_job_is_404_so_the_browser_keeps_waiting():
    client, _, _ = make_client()
    with client:
        assert client.get(f"/api/query/status/{uuid.uuid4()}").status_code == 404


def test_agent_not_configured_is_503():
    llm, schema, executor, config = FakeLLM("x"), FakeSchema(), FakeExecutor(), default_config()
    service = TextToSQLService(llm, schema, executor, NullCache(), config)
    container = Container(llm, schema, executor, NullCache(), config, MemoryRateLimiter(), service)
    with TestClient(create_app(Settings(db_url="postgresql://u:p@db.invalid/x"), container)) as client:
        response = client.post("/api/query/start", json={"question": "q", "job_id": str(uuid.uuid4())})
    assert response.status_code == 503


def test_eval_run_is_off_unless_enabled():
    client, _, _ = make_client()
    with client:
        assert client.get("/api/eval/run/h01").status_code == 404
