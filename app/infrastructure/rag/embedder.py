"""Text embeddings for the knowledge base.

The default is a small local model (all-MiniLM-L6-v2, 384 dimensions) run with fastembed on ONNX, so neither
the index build nor the live app needs an embeddings API or its key. The index and the live search must use
the same model. An OpenAI-compatible /embeddings endpoint is still supported (EMBEDDING_PROVIDER=openai).
"""

import asyncio
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.core.exceptions import LLMUnavailableError

DEFAULT_LOCAL_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class Embedder(Protocol):
    model: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...

    async def aclose(self) -> None: ...


def _load_fastembed(model: str, cache_dir: str) -> Any:
    from fastembed import TextEmbedding  # imported here so the app starts even when RAG is off

    return TextEmbedding(model_name=model, cache_dir=cache_dir)


class FastEmbedEmbedder:
    """Runs the model in-process. It is downloaded once into cache_dir (a temp folder by default, which is
    the only writable place on Vercel) on the first call, then reused while the process lives."""

    def __init__(self, model: str = DEFAULT_LOCAL_MODEL, cache_dir: str = "",
                 loader: Callable[[str, str], Any] = _load_fastembed) -> None:
        self.model = model
        self._cache_dir = cache_dir or str(Path(tempfile.gettempdir()) / "fastembed")
        self._loader = loader
        self._engine: Any = None
        self._lock = asyncio.Lock()

    async def _model(self) -> Any:
        async with self._lock:
            if self._engine is None:
                try:
                    self._engine = await asyncio.to_thread(self._loader, self.model, self._cache_dir)
                except Exception as exc:
                    reason = exc.__class__.__name__
                    raise LLMUnavailableError(f"Embedding model could not be loaded: {reason}.") from exc
            return self._engine

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        engine = await self._model()
        try:
            rows = await asyncio.to_thread(lambda: list(engine.embed(texts)))
            vectors = [[float(x) for x in row] for row in rows]
        except Exception as exc:
            raise LLMUnavailableError(f"Embedding failed: {exc.__class__.__name__}.") from exc
        if len(vectors) != len(texts):
            raise LLMUnavailableError("Embedding model returned the wrong number of vectors.")
        return vectors

    async def aclose(self) -> None:
        self._engine = None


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
