"""
Embedder — generates dense vectors via Ollama's nomic-embed-text model.

Used by the indexer (batch) and the retriever (single query).
"""

from __future__ import annotations

import os
from typing import Literal

import httpx

try:
    from common.retry import async_retry
except Exception:  # pragma: no cover
    def async_retry(*a, **k):
        def _wrap(fn):
            return fn
        return _wrap

EMBED_URL: str   = os.getenv("EMBED_URL", "http://localhost:11434/api/embeddings")
EMBED_MODEL: str = os.getenv("EMBED_MODEL", "nomic-embed-text")
VECTOR_DIM: int  = 768   # nomic-embed-text output dimension

TaskType = Literal["search_query", "search_document"]

_NOMIC_PREFIXES = ("search_query: ", "search_document: ", "clustering: ", "classification: ")


def _use_nomic_prefix() -> bool:
    raw = os.getenv("EMBED_TASK_PREFIX", "1").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return "nomic-embed" in (EMBED_MODEL or "").lower()


def _format_prompt(text: str, task_type: TaskType | None) -> str:
    if not task_type or not _use_nomic_prefix():
        return text
    if any(text.startswith(p) for p in _NOMIC_PREFIXES):
        return text
    return f"{task_type}: {text}"


@async_retry()
async def _post_single_embedding(
    client: httpx.AsyncClient,
    prompt: str,
) -> list[float]:
    resp = await client.post(
        EMBED_URL,
        json={"model": EMBED_MODEL, "prompt": prompt},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


@async_retry()
async def embed_text(
    text: str,
    task_type: TaskType | None = "search_query",
    client: httpx.AsyncClient | None = None,
) -> list[float]:
    """Return embedding vector for a single string."""
    prompt = _format_prompt(text, task_type)
    if client is not None:
        return await _post_single_embedding(client, prompt)
    async with httpx.AsyncClient() as own_client:
        return await _post_single_embedding(own_client, prompt)


def _batch_url() -> str:
    """Ollama's batch endpoint (/api/embed, list input) beside EMBED_URL."""
    url = EMBED_URL.rstrip("/")
    if url.endswith("/api/embeddings"):
        return url[: -len("/api/embeddings")] + "/api/embed"
    return url.rsplit("/api/", 1)[0] + "/api/embed" if "/api/" in url else url + "/api/embed"


async def embed_batch(
    texts: list[str],
    batch_size: int = 32,
    task_type: TaskType | None = "search_document",
) -> list[list[float]]:
    """
    Embed a list of texts in batches. Returns vectors in input order.

    Each batch is one call to Ollama's /api/embed. Until 21 Nov 2026 every
    text was its own HTTP request on a new connection, and a full vault took
    more than 15 minutes on a CPU-only machine. /api/embed returns unit-length
    vectors; the collections use cosine distance, so they rank the same as the
    single-text endpoint's. An Ollama without /api/embed falls back to one
    text per request while reusing the same AsyncClient connection pool.
    """
    if not texts:
        return []
    formatted = [_format_prompt(t, task_type) for t in texts]
    vectors: list[list[float]] = []
    batch_ok = True
    url = _batch_url()
    async with httpx.AsyncClient() as client:
        for i in range(0, len(formatted), batch_size):
            batch = formatted[i : i + batch_size]
            if batch_ok:
                try:
                    resp = await client.post(
                        url,
                        json={"model": EMBED_MODEL, "input": batch},
                        timeout=300.0,
                    )
                    resp.raise_for_status()
                    got = resp.json().get("embeddings") or []
                    if len(got) != len(batch):
                        raise ValueError(f"expected {len(batch)} embeddings, got {len(got)}")
                    vectors.extend(got)
                    print(f"[embedder] Embedded {min(i + batch_size, len(formatted))}/{len(formatted)}")
                    continue
                except Exception as exc:
                    print(f"[embedder] batch endpoint failed ({exc}); falling back to one text per call")
                    batch_ok = False
            for prompt in batch:
                vectors.append(await _post_single_embedding(client, prompt))
            print(f"[embedder] Embedded {min(i + batch_size, len(formatted))}/{len(formatted)}")
    return vectors
