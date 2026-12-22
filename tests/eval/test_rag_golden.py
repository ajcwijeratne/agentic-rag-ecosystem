"""Golden-answer RAG evals (live).

Runs each WijerCo golden question through the full hybrid pipeline
(Nomic-prefixed dense + BM25 + RRF + `source_score`-aware context assembly) and
scores the answer on expected facts plus Aaron's deterministic style check.
Skipped unless Qdrant (with `wijerco_knowledge` populated), the Ollama embedder,
and at least one LLM provider are reachable.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

import pytest

from harness.golden import GOLDEN, facts_present


def _live_or_skip() -> str:
    """Verify Qdrant collection + embedder + LLM availability; return target collection."""
    qdrant = os.getenv("QDRANT_URL", "http://localhost:6333")
    collection = os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge")
    try:
        import httpx

        health = httpx.get(f"{qdrant}/healthz", timeout=1.5)
        if health.status_code != 200:
            pytest.skip(f"qdrant not healthy at {qdrant} (HTTP {health.status_code})")
        coll_resp = httpx.get(f"{qdrant}/collections/{collection}", timeout=1.5)
        if coll_resp.status_code != 200:
            pytest.skip(f"qdrant collection {collection!r} not found")
        result = coll_resp.json().get("result")
        if not isinstance(result, dict) or int(result.get("points_count") or 0) == 0:
            pytest.skip(f"qdrant collection {collection!r} has 0 indexed points")
    except pytest.skip.Exception:
        raise
    except Exception as exc:
        pytest.skip(f"qdrant not reachable: {exc}")

    embed_url = os.getenv("EMBED_URL", "http://localhost:11434/api/embeddings")
    parsed = urlparse(embed_url)
    ollama_base = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else "http://localhost:11434"
    ollama_up = False
    try:
        import httpx

        tags = httpx.get(f"{ollama_base}/api/tags", timeout=1.5)
        ollama_up = tags.status_code == 200 and isinstance(tags.json().get("models"), list)
    except Exception:
        ollama_up = False

    if not ollama_up:
        pytest.skip(f"Ollama embedder not reachable at {ollama_base}")

    from orchestrator.llm_registry import available_models

    cloud_models = [m for m in available_models(max_tier=1) if not m.is_local]
    if not cloud_models and not ollama_up:
        pytest.skip("no reachable tier<=1 cloud or local LLM models configured")

    return collection


@pytest.mark.live
@pytest.mark.parametrize("item", GOLDEN, ids=[g.id for g in GOLDEN])
async def test_golden_answer(item):
    collection = _live_or_skip()
    from harness.eval_suite import deterministic_score
    from orchestrator.context_assembler import CITATION_SYSTEM_PROMPT, assemble
    from orchestrator.fallback_chain import call_with_fallback
    from rag.retriever import search

    # Match production retrieval depth (RAG_RETRIEVE_TOP_K).
    top_k = int(os.getenv("RAG_RETRIEVE_TOP_K", "12"))
    chunks = await search(item.question, top_k=top_k, collection=collection)
    assembled = assemble(chunks, query=item.question)
    assert assembled["chunks"], f"[{item.id}] no chunks assembled from {collection!r}"

    user = f"Context:\n{assembled['rendered']}\n\nQuery: {item.question}"
    resp = await call_with_fallback(
        user_message=user,
        system_prompt=CITATION_SYSTEM_PROMPT,
        max_tier=1,
        force_model_key=os.getenv("EVAL_FORCE_MODEL") or None,
    )

    assert not resp.error, f"[{item.id}] model call failed ({resp.model_label}): {resp.error}"
    answer = resp.content or ""
    in_ctx = facts_present(assembled["rendered"], item)
    retrieved_files = [c.get("file") for c in assembled["chunks"][:5]]
    assert facts_present(answer, item), (
        f"[{item.id}] missing expected facts (fact_in_context={in_ctx}, "
        f"top_files={retrieved_files}). Answer: {answer[:300]}"
    )
    style = deterministic_score(answer)
    assert style.score >= 0.5, f"[{item.id}] weak style score {style.score:.2f}: {style.issues}"
