"""Client for any server that speaks the OpenAI chat-completions protocol.

That covers the self-hosted options (llama.cpp `llama-server`, Ollama, vLLM, TGI) and hosted
open-weight APIs alike, so changing where the model runs is a config change, not a code change.
"""

import httpx

from app.core.exceptions import LLMUnavailableError
from app.domain.entities import Completion, GenerationOptions
from app.domain.ports import LLMClient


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

    async def complete(self, system_prompt: str, user_message: str, options: GenerationOptions) -> Completion:
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            "max_tokens": options.max_tokens,
            "temperature": options.temperature,
        }
        optional = {}
        if options.json_mode:
            optional["response_format"] = {"type": "json_object"}
        if options.reasoning_effort:
            optional["reasoning_effort"] = options.reasoning_effort
        body |= optional
        try:
            response = await self._http.post("/chat/completions", json=body)
            if response.status_code == 400 and optional:
                # Some servers or models reject JSON mode or reasoning effort; the prompt still asks for short
                # JSON, so retry once with only the basic fields.
                for key in optional:
                    body.pop(key)
                response = await self._http.post("/chat/completions", json=body)
            response.raise_for_status()
            data = response.json()
            text = data["choices"][0]["message"]["content"] or ""
        except httpx.HTTPStatusError as exc:
            raise LLMUnavailableError(f"Model server returned HTTP {exc.response.status_code}.") from exc
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMUnavailableError(f"Model server could not be reached: {exc.__class__.__name__}.") from exc

        usage = data.get("usage") or {}
        return Completion(
            text=text.strip(),
            model=data.get("model", self._model),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )

    async def health(self) -> bool:
        try:
            response = await self._http.get("/models", timeout=5.0)
            # A 401 or 403 means the key is wrong, so only a success counts as healthy.
            return response.status_code < 400
        except httpx.HTTPError:
            return False

    async def aclose(self) -> None:
        await self._http.aclose()
