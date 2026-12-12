"""Polling flow for the agent.

The browser makes up the job id, then sends POST /api/query/start and, at the same time, polls
GET /api/query/status/{job_id} every 500 ms. The start request runs the whole question inside itself
(Vercel freezes a function once it has responded, so a background task could die), writing progress and
the streamed answer to the job store as it goes. When start returns, its body is the final state, so the
browser has the answer even if no poll landed on the same instance.
"""

import re

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import enforce_rate_limit, get_container, require_api_key
from app.container import Container
from app.domain.contracts import JobState
from app.services.job_sink import JobStoreSink

router = APIRouter(prefix="/api/query", tags=["agent"])

_JOB_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    job_id: str = Field(pattern=_JOB_ID.pattern)


def _session(value: str | None) -> str:
    """No header or a malformed one means no memory for this question, never an error."""
    return value if value and _SESSION_ID.match(value) else ""


def _agent_ready(container: Container) -> None:
    if container.agent is None or container.job_store is None:
        raise HTTPException(status_code=503, detail="The assistant is not configured.")


@router.post(
    "/start",
    response_model=JobState,
    dependencies=[Depends(require_api_key), Depends(enforce_rate_limit)],
)
async def start(
    body: StartRequest,
    container: Container = Depends(get_container),
    x_session_id: str | None = Header(default=None),
) -> JobState:
    _agent_ready(container)
    if await container.job_store.load(body.job_id) is not None:
        raise HTTPException(status_code=409, detail="This job id is already in use.")
    sink = JobStoreSink(container.job_store, body.job_id)
    await sink.start()
    await container.agent.run(body.question.strip(), session_id=_session(x_session_id), sink=sink)
    return sink.state


@router.get("/status/{job_id}", response_model=JobState, dependencies=[Depends(require_api_key)])
async def status(job_id: str, container: Container = Depends(get_container)) -> JobState:
    if not _JOB_ID.match(job_id):
        raise HTTPException(status_code=422, detail="Invalid job id.")
    _agent_ready(container)
    state = await container.job_store.load(job_id)
    if state is None:  # not written yet (or on another instance without Redis): the browser keeps waiting
        raise HTTPException(status_code=404, detail="Job not found yet.")
    return state
