"""Text embeddings for the knowledge base, through an OpenAI-compatible /embeddings endpoint
(gemini-embedding-001 at 768 dimensions in production). The index and the live search must use the same model
and dimensions.
"""

from typing import Protocol

import httpx

from app.core.exceptions import LLMUnavailableError


class Embedder(Protocol):
    model: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...

    async def aclose(self) -> None: ...



class OpenAICompatibleEmbedder:
    def __init__(self, base_url: str, model: str, api_key: str = "", timeout_seconds: float = 30.0,
                 dimensions: int = 0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_seconds,
                                       transport=transport)
        self.model = model
        # Matryoshka output size requested from the provider. 0 = omit the param and take the default.
        self._dimensions = int(dimensions)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        body: dict = {"model": self.model, "input": texts}
        if self._dimensions > 0:
            body["dimensions"] = self._dimensions
        try:
            response = await self._http.post("/embeddings", json=body)
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda item: item.get("index", 0))
            vectors = [[float(x) for x in item["embedding"]] for item in data]
        except httpx.HTTPStatusError as exc:
            raise LLMUnavailableError(f"Embedding server returned HTTP {exc.response.status_code}.") from exc
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise LLMUnavailableError(f"Embedding server could not be reached: {exc.__class__.__name__}.") from exc
        if len(vectors) != len(texts):
            raise LLMUnavailableError("Embedding server returned the wrong number of vectors.")
        return vectors

    async def aclose(self) -> None:
        await self._http.aclose()


def to_pgvector(vector: list[float]) -> str:
    """pgvector's text form, e.g. [0.1,0.2]. Passed as a bound parameter, never formatted into SQL."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"
