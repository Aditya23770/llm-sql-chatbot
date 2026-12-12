"""Unit tests for the OpenAI-compatible LLM client: multi-turn, streaming, and error mapping."""

import httpx
import pytest

from app.core.exceptions import LLMUnavailableError
from app.domain.entities import GenerationOptions
from app.infrastructure.llm.openai_compatible import OpenAICompatibleClient, _sse_delta

OPTS = GenerationOptions(max_tokens=128, temperature=0.0)


def _client(handler) -> OpenAICompatibleClient:
    return OpenAICompatibleClient("https://llm.test/v1", "cfg-model", "key",
                                  transport=httpx.MockTransport(handler))


async def test_complete_messages_sends_messages_and_parses_content():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode()
        seen["body"] = body
        assert request.headers["authorization"] == "Bearer key"
        return httpx.Response(200, json={"model": "cfg-model",
                                         "choices": [{"message": {"content": "hello"}}],
                                         "usage": {"prompt_tokens": 3, "completion_tokens": 2}})

    out = await _client(handler).complete_messages(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}], OPTS)
    assert out.text == "hello" and out.input_tokens == 3 and out.output_tokens == 2
    assert '"stream":false' in seen["body"] and '"content":"sys"' in seen["body"]


async def test_model_override_is_sent():
    def handler(request: httpx.Request) -> httpx.Response:
        assert '"model":"other-model"' in request.read().decode()
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    out = await _client(handler).complete_messages(
        [{"role": "user", "content": "hi"}], OPTS, model="other-model")
    assert out.text == "x"


async def test_streaming_yields_incremental_pieces():
    sse = (
        b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
        b'data: [DONE]\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert '"stream":true' in request.read().decode()
        return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

    pieces = [p async for p in _client(handler).stream_messages(
        [{"role": "user", "content": "hi"}], OPTS)]
    assert "".join(pieces) == "Hello"


async def test_rate_limited_gives_a_clear_message():
    def handler(r):
        return httpx.Response(429, headers={"retry-after": "7"}, json={"error": "slow down"})
    with pytest.raises(LLMUnavailableError) as exc:
        await _client(handler).complete_messages([{"role": "user", "content": "hi"}], OPTS)
    assert "rate limited" in str(exc.value).lower() and "7" in str(exc.value)


async def test_streaming_error_status_raises():
    def handler(r):
        return httpx.Response(500, content=b"nope")
    with pytest.raises(LLMUnavailableError):
        async for _ in _client(handler).stream_messages([{"role": "user", "content": "hi"}], OPTS):
            pass


def test_sse_delta_parsing():
    assert _sse_delta('data: {"choices":[{"delta":{"content":"hi"}}]}') == "hi"
    assert _sse_delta("data: [DONE]") == ""
    assert _sse_delta(": keep-alive") == ""
    assert _sse_delta("") == ""
