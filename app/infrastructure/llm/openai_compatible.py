"""Client for any server that speaks the OpenAI chat-completions protocol.

That covers the self-hosted options (llama.cpp `llama-server`, Ollama, vLLM, TGI) and hosted
open-weight APIs alike (Together AI, Groq, ...), so changing where the model runs is a config change,
not a code change. Supports multi-turn calls, per-call latency caps and model overrides (both come from
the Redis-seeded model config), and token streaming for the final answer.

Together AI no longer publishes fixed rate limits: each response carries the live limit in headers and a
429 reports Retry-After. We log those headers and surface a clear error, rather than hard-coding numbers.
"""

import json
import logging
from collections.abc import AsyncIterator

import httpx

from app.core.exceptions import LLMUnavailableError
from app.domain.entities import Completion, GenerationOptions
from app.domain.ports import LLMClient

logger = logging.getLogger(__name__)

_RATE_LIMIT_HEADERS = ("x-ratelimit-remaining", "x-ratelimit-limit", "x-ratelimit-reset", "retry-after")


def _optional_fields(options: GenerationOptions) -> dict:
    """Fields only some servers accept. Sent when set; dropped on a 400 by complete_messages."""
    optional: dict = {}
    if options.json_mode:
        optional["response_format"] = {"type": "json_object"}
    if options.reasoning_effort:
        optional["reasoning_effort"] = options.reasoning_effort
    return optional


class OpenAICompatibleClient(LLMClient):
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_seconds, transport=transport
        )
        self._model = model

    def _body(self, messages: list[dict[str, str]], options: GenerationOptions, model: str | None,
              stream: bool) -> dict:
        return {
            "model": model or self._model,
            "messages": messages,
            "max_tokens": options.max_tokens,
            "temperature": options.temperature,
            "stream": stream,
            **_optional_fields(options),
        }

    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion:
        return await self.complete_messages(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_message}],
            options,
        )

    async def complete_messages(self, messages: list[dict[str, str]], options: GenerationOptions,
                                timeout: float | None = None, model: str | None = None) -> Completion:
        body = self._body(messages, options, model, stream=False)
        cap = httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
        try:
            response = await self._http.post("/chat/completions", json=body, timeout=cap)
            optional = _optional_fields(options)
            if response.status_code == 400 and optional:
                # Some servers or models reject JSON mode or reasoning effort; the prompt still asks for short
                # output, so retry once with only the basic fields.
                for key in optional:
                    body.pop(key, None)
                response = await self._http.post("/chat/completions", json=body, timeout=cap)
            _log_rate_limits(response)
            response.raise_for_status()
            data = response.json()
            text = data["choices"][0]["message"]["content"] or ""
        except httpx.HTTPStatusError as exc:
            raise LLMUnavailableError(_status_message(exc.response)) from exc
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMUnavailableError(f"Model server could not be reached: {exc.__class__.__name__}.") from exc

        usage = data.get("usage") or {}
        return Completion(
            text=text.strip(),
            model=data.get("model", model or self._model),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            cached_tokens=_cached_tokens(usage),
        )

    async def stream_messages(self, messages: list[dict[str, str]], options: GenerationOptions,
                              timeout: float | None = None, model: str | None = None) -> AsyncIterator[str]:
        body = self._body(messages, options, model, stream=True)
        cap = httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
        try:
            async with self._http.stream("POST", "/chat/completions", json=body, timeout=cap) as response:
                _log_rate_limits(response)
                if response.status_code >= 400:
                    await response.aread()
                    raise LLMUnavailableError(_status_message(response))
                async for line in response.aiter_lines():
                    piece = _sse_delta(line)
                    if piece:
                        yield piece
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(f"Model server could not be reached: {exc.__class__.__name__}.") from exc

    async def health(self) -> bool:
        try:
            response = await self._http.get("/models", timeout=5.0)
            # A 401 or 403 means the key is wrong, so only a success counts as healthy.
            return response.status_code < 400
        except httpx.HTTPError:
            return False

    async def aclose(self) -> None:
        await self._http.aclose()


def _cached_tokens(usage: dict) -> int:
    """Providers report prefix-cache hits in different places; 0 when they report none."""
    details = usage.get("prompt_tokens_details") or {}
    return int(details.get("cached_tokens") or usage.get("cached_tokens") or 0)


def _sse_delta(line: str) -> str:
    """Pull the incremental content from one OpenAI-style streaming line, or '' if there is none."""
    line = line.strip()
    if not line.startswith("data:"):
        return ""
    payload = line[len("data:"):].strip()
    if not payload or payload == "[DONE]":
        return ""
    try:
        choice = json.loads(payload)["choices"][0]
    except (ValueError, KeyError, IndexError):
        return ""
    return (choice.get("delta") or {}).get("content") or ""


def _status_message(response: httpx.Response) -> str:
    if response.status_code == 429:
        retry = response.headers.get("retry-after")
        return f"The model is rate limited.{f' Retry after {retry}s.' if retry else ''}"
    return f"Model server returned HTTP {response.status_code}."


def _log_rate_limits(response: httpx.Response) -> None:
    present = {h: response.headers[h] for h in _RATE_LIMIT_HEADERS if h in response.headers}
    if present:
        logger.debug("llm rate limits: %s", present)
