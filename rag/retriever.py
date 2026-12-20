"""
Retriever — hybrid BM25 + dense vector search over Qdrant, with cross-encoder reranking.

Search strategy:
  1. Dense search  — nomic-embed-text cosine similarity via Qdrant
  2. BM25 search   — rank_bm25 over the indexed corpus (in-memory, rebuilt on demand)
  3. RRF merge     — Reciprocal Rank Fusion combines both ranked lists
  4. Rerank        — cross-encoder/ms-marco-MiniLM-L-6-v2 for final ordering

Falls back gracefully: if BM25 corpus is empty or rank_bm25 is not installed,
dense-only search is used. If reranker is unavailable, RRF order is kept.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

from .embedder import embed_text
from .reranker import rerank
from .schema import Chunk, is_heading_only, text_key

logger = logging.getLogger(__name__)

QDRANT_URL:        str  = os.getenv("QDRANT_URL",        "http://localhost:6333")
QDRANT_COLLECTION: str  = os.getenv("QDRANT_COLLECTION", "obsidian_vault")
PORT:              int  = int(os.getenv("RETRIEVER_PORT", "8006"))
USE_RERANKER_DEFAULT: bool = os.getenv("RETRIEVER_USE_RERANKER", "1").lower() not in ("0", "false", "no")
KB_MISS_LOG:   Path  = Path(os.getenv("KB_MISS_LOG", str(Path(__file__).resolve().parent.parent / "data" / "kb_misses.jsonl")))
KB_MISS_SCORE: float = float(os.getenv("KB_MISS_SCORE", "0.45"))


def _log_miss(query: str, collection: str, dense_top: float, dense_hits: int, sparse_hits: int) -> None:
    """Record a query the corpus could not answer well. Surfaced by the
    Command Centre at GET /kb/misses. Best-effort: never fails a search."""
    try:
        KB_MISS_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "query": query[:300],
            "collection": collection,
            "dense_top": round(dense_top, 3),
            "dense_hits": dense_hits,
            "sparse_hits": sparse_hits,
        }
        with KB_MISS_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception:
        pass

# In-memory BM25 corpus, keyed by collection so the vault, wijerco_knowledge,
# and uploaded_docs corpora do not clobber each other.
_bm25_corpus:   dict[str, list[str]]  = {}
_bm25_payloads: dict[str, list[dict]] = {}
_bm25_model:    dict[str, Any]        = {}

# Keyword search used to be filled only inside the indexer process, so the
# brain and the local data agent searched by vector alone (found 30 Nov 2026,
# behind two golden questions every model missed). Each process now loads a
# collection's texts from Qdrant on first search, and again when the point
# count changes or the copy is older than BM25_MAX_AGE_SEC.
BM25_CHECK_SEC:   float = float(os.getenv("BM25_CHECK_SEC", "300"))
BM25_MAX_AGE_SEC: float = float(os.getenv("BM25_MAX_AGE_SEC", "3600"))
_bm25_state: dict[str, dict[str, float]] = {}   # collection -> loaded_at, checked_at, count
_bm25_locks: dict[tuple[int, str], asyncio.Lock] = {}  # (loop_id, collection) -> Lock
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.'][a-z0-9]+)*")


def _get_bm25_lock(collection: str) -> asyncio.Lock:
    """Return a per-collection asyncio.Lock bound to the currently running event loop."""
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, collection)
    lock = _bm25_locks.get(key)
    if lock is None:
        # Prune stale locks from closed loops so tests running asyncio.run() don't accumulate entries
        if len(_bm25_locks) > 64:
            for k in [k for k in _bm25_locks if k[0] != loop_id]:
                _bm25_locks.pop(k, None)
        lock = asyncio.Lock()
        _bm25_locks[key] = lock
    return lock


def _tokenize(text: str) -> list[str]:
    """Lower-case words and numbers, punctuation dropped: "time:**" is "time"."""
    return _TOKEN_RE.findall((text or "").lower())


def update_bm25_corpus(
    texts: list[str],
    payloads: list[dict],
    collection: str = QDRANT_COLLECTION,
) -> None:
    """Called by the indexer/uploads after each index run to refresh one
    collection's BM25 corpus. Other collections are left untouched."""
    _bm25_corpus[collection]   = texts
    _bm25_payloads[collection] = payloads
    _bm25_model.pop(collection, None)   # reset so it's rebuilt on next search
    now = time.monotonic()
    _bm25_state[collection] = {"loaded_at": now, "checked_at": now, "count": float(len(texts))}
    logger.info(f"[retriever] BM25 corpus updated for '{collection}': {len(texts)} documents")


async def _points_count(collection: str) -> int | None:
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(f"{QDRANT_URL}/collections/{collection}", timeout=10.0)
            if r.status_code != 200:
                return None
            return int((r.json().get("result") or {}).get("points_count") or 0)
    except Exception:
        return None


async def _scroll_texts(collection: str) -> tuple[list[str], list[dict]]:
    """Every point's text and payload in a collection, without vectors."""
    texts: list[str] = []
    payloads: list[dict] = []
    offset: Any = None
    async with httpx.AsyncClient() as client:
        while True:
            body: dict[str, Any] = {"limit": 1000, "with_payload": True, "with_vector": False}
            if offset is not None:
                body["offset"] = offset
            r = await client.post(f"{QDRANT_URL}/collections/{collection}/points/scroll", json=body, timeout=60.0)
            r.raise_for_status()
            res = r.json().get("result") or {}
            for pt in res.get("points") or []:
                payload = pt.get("payload") or {}
                text = payload.get("text") or ""
                if text:
                    texts.append(text)
                    payloads.append(payload)
            offset = res.get("next_page_offset")
            if offset is None:
                break
    return texts, payloads


async def _ensure_bm25(collection: str) -> None:
    """Load or refresh this process's keyword corpus for a collection from
    Qdrant. Guarded by a per-collection asyncio.Lock to prevent thundering-herd
    duplicate scrolls on cold start. Never raises: a failure leaves search on
    vectors alone."""
    now = time.monotonic()
    st = _bm25_state.get(collection)
    if st and now - st["checked_at"] < BM25_CHECK_SEC:
        return

    async with _get_bm25_lock(collection):
        now = time.monotonic()
        st = _bm25_state.get(collection)
        if st and now - st["checked_at"] < BM25_CHECK_SEC:
            return
        count = await _points_count(collection)
        if st is not None:
            st["checked_at"] = now
        if count is None or count == 0:
            _bm25_state.setdefault(collection, {"loaded_at": 0.0, "checked_at": now, "count": 0.0})
            return
        if st and st.get("count") == count and _bm25_corpus.get(collection) and now - st["loaded_at"] < BM25_MAX_AGE_SEC:
            return
        try:
            texts, payloads = await _scroll_texts(collection)
        except Exception as exc:
            logger.warning(f"[retriever] BM25 load failed for '{collection}': {exc}")
            _bm25_state[collection] = {"loaded_at": 0.0, "checked_at": now, "count": 0.0}
            return
        _bm25_corpus[collection] = texts
        _bm25_payloads[collection] = payloads
        _bm25_model.pop(collection, None)
        _bm25_state[collection] = {"loaded_at": now, "checked_at": now, "count": float(count)}
        logger.info(f"[retriever] BM25 corpus loaded from Qdrant for '{collection}': {len(texts)} documents")


def append_bm25_corpus(
    texts: list[str],
    payloads: list[dict],
    collection: str,
) -> None:
    """Add documents to a collection's BM25 corpus without clobbering existing
    ones. Used by media indexing, where assets arrive one at a time rather than
    in a single whole-corpus rebuild like the vault indexer does."""
    _bm25_corpus.setdefault(collection, []).extend(texts)
    _bm25_payloads.setdefault(collection, []).extend(payloads)
    _bm25_model.pop(collection, None)   # reset so it's rebuilt on next search
    logger.info(f"[retriever] BM25 corpus appended for '{collection}': +{len(texts)} documents")


def _get_bm25(collection: str):
    if collection in _bm25_model:
        return _bm25_model[collection]
    texts = _bm25_corpus.get(collection, [])
    if not texts:
        _bm25_model[collection] = None
        return None
    try:
        from rank_bm25 import BM25Okapi
        tokenized = [_tokenize(t) for t in texts]
        _bm25_model[collection] = BM25Okapi(tokenized)
    except Exception as exc:
        logger.warning(f"[retriever] rank_bm25 unavailable: {exc}")
        _bm25_model[collection] = None
    return _bm25_model[collection]


# -----------------------------------------------------------------------------
# Reciprocal Rank Fusion
# -----------------------------------------------------------------------------

def _rrf_merge(
    dense_results: list[dict],
    sparse_results: list[dict],
    k: int = 60,
) -> list[dict]:
    """
    Merge two ranked lists using Reciprocal Rank Fusion.
    Returns merged list sorted by descending RRF score.
    """
    scores: dict[str, float] = {}
    items:  dict[str, dict]  = {}

    def key(chunk: dict) -> str:
        # Whole text, not its first 80 characters: section-aware chunks start
        # with a heading path that is often longer, and every chunk of a
        # section then merged into one (13 Dec 2026).
        return text_key(chunk.get("file", ""), chunk.get("text", ""))

    for rank, chunk in enumerate(dense_results):
        k_ = key(chunk)
        scores[k_]  = scores.get(k_, 0.0) + 1.0 / (k + rank + 1)
        c_copy      = dict(chunk)
        c_copy["dense_score"] = chunk.get("score")
        items[k_]   = c_copy

    for rank, chunk in enumerate(sparse_results):
        k_ = key(chunk)
        scores[k_]  = scores.get(k_, 0.0) + 1.0 / (k + rank + 1)
        if k_ not in items:
            c_copy = dict(chunk)
            c_copy["bm25_score"] = chunk.get("score")
            items[k_] = c_copy
        else:
            items[k_]["bm25_score"] = chunk.get("score")

    merged = sorted(items.keys(), key=lambda k_: scores[k_], reverse=True)
    result = []
    for k_ in merged:
        c = dict(items[k_])
        c["_rrf_score"]     = round(scores[k_], 6)
        c["rrf_score"]      = round(scores[k_], 6)
        # The context assembler orders by "score". Keep the fused order there:
        # raw BM25 scores (often 5 to 15) would otherwise outrank every vector
        # score (0.3 to 0.9) whatever the fusion said.
        c.setdefault("source_score", c.get("score"))
        c["score"]          = round(scores[k_], 6)
        c["retrieval_mode"] = "rrf"
        result.append(c)
    return result


# -----------------------------------------------------------------------------
# Dense search
# -----------------------------------------------------------------------------

async def _dense_search(
    query: str,
    top_k: int,
    score_threshold: float,
    collection: str = QDRANT_COLLECTION,
) -> list[dict]:
    vector = await embed_text(query)
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{QDRANT_URL}/collections/{collection}/points/search",
            json={
                "vector":          vector,
                "limit":           top_k,
                "with_payload":    True,
                "score_threshold": score_threshold,
            },
            timeout=15.0,
        )
        resp.raise_for_status()
        results = resp.json().get("result", [])

    return [
        Chunk.from_qdrant_payload(
            r.get("payload", {}),
            score=r.get("score", 0.0),
            collection=collection,
            chunk_id=str(r.get("id", "")),
            retrieval_mode="dense",
        ).to_dict()
        for r in results
    ]


# -----------------------------------------------------------------------------
# BM25 sparse search
# -----------------------------------------------------------------------------

def _bm25_search(query: str, top_k: int, collection: str = QDRANT_COLLECTION) -> list[dict]:
    corpus = _bm25_corpus.get(collection, [])
    if not corpus:
        return []
    bm25 = _get_bm25(collection)
    if bm25 is None:
        return []

    payloads        = _bm25_payloads.get(collection, [])
    tokenized_query = _tokenize(query)
    scores          = bm25.get_scores(tokenized_query)
    ordered         = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)

    results = []
    for idx in ordered:
        if len(results) >= top_k or scores[idx] <= 0:
            break
        payload = dict(payloads[idx]) if idx < len(payloads) else {}
        payload.setdefault("text", corpus[idx])
        # A heading-only chunk is short, so keyword scoring ranks it first
        # for any question that names its section. Skip it.
        if is_heading_only(payload.get("text", ""), payload.get("section", "")):
            continue
        results.append(
            Chunk.from_qdrant_payload(
                payload,
                score=float(scores[idx]),
                collection=collection,
                chunk_id=payload.get("chunk_id", ""),
                retrieval_mode="bm25",
            ).to_dict()
        )
    return results


# -----------------------------------------------------------------------------
# Public hybrid search
# -----------------------------------------------------------------------------

async def search(
    query:           str,
    top_k:           int   = 5,
    score_threshold: float = 0.3,
    use_reranker:    bool  = USE_RERANKER_DEFAULT,
    collection:      str   = QDRANT_COLLECTION,
) -> list[dict[str, Any]]:
    """
    Full hybrid search pipeline over one collection:
      dense -> BM25 -> RRF merge -> cross-encoder rerank -> top_k

    Falls back gracefully: dense-only when BM25 corpus is empty, RRF order when
    the reranker is unavailable. Every returned chunk carries provenance
    (collection, file, section, modified_at, chunk_id, score, retrieval_mode).
    """
    dense_task     = asyncio.create_task(
        _dense_search(query, top_k * 2, score_threshold, collection)
    )
    await _ensure_bm25(collection)
    sparse_results = await asyncio.to_thread(_bm25_search, query, top_k * 2, collection)

    try:
        dense_results = await dense_task
    except Exception as exc:
        logger.error(f"[retriever] Dense search failed: {exc}")
        dense_results = []
    dense_results = [c for c in dense_results
                     if not is_heading_only(c.get("text", ""), c.get("section", ""))]

    # Miss logging: nothing semantically close in the corpus for this query.
    dense_top = max((c.get("score", 0.0) or 0.0) for c in dense_results) if dense_results else 0.0
    if query.strip() and (not dense_results or dense_top < KB_MISS_SCORE):
        _log_miss(query, collection, dense_top, len(dense_results), len(sparse_results))

    # RRF merge
    if sparse_results:
        merged = _rrf_merge(dense_results, sparse_results)
    else:
        merged = dense_results

    # Cross-encoder rerank — promotes retrieval_mode to "rerank" on survivors.
    if use_reranker and merged:
        ranked = await asyncio.to_thread(rerank, query=query, chunks=merged, top_k=top_k)
        for c in ranked:
            if "_rerank_score" in c:          # only when a reranker actually ran
                c["rerank_score"] = c["_rerank_score"]
                c["retrieval_mode"] = "rerank"
        merged = ranked
    else:
        merged = merged[:top_k]

    return merged


# -----------------------------------------------------------------------------
# FastAPI service
# -----------------------------------------------------------------------------

from fastapi import Depends
from fastapi.middleware.cors import CORSMiddleware
from common.security import require_api_key, cors_kwargs, bind_host
app = FastAPI(title="Qdrant Retriever Service", dependencies=[Depends(require_api_key)])
app.add_middleware(CORSMiddleware, **cors_kwargs())


class SearchRequest(BaseModel):
    query:           str   = ""
    top_k:           int   = 5
    score_threshold: float = 0.3
    use_reranker:    bool  = USE_RERANKER_DEFAULT
    collection:      str   = QDRANT_COLLECTION


@app.post("/search")
async def search_endpoint(req: SearchRequest):
    results = await search(
        req.query, req.top_k, req.score_threshold, req.use_reranker, req.collection
    )
    return {"results": results, "count": len(results), "collection": req.collection}


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "retriever",
        "bm25_collections": {c: len(t) for c, t in _bm25_corpus.items()},
        "reranker": _reranker_status(),
    }


def _reranker_status() -> dict:
    try:
        from .reranker import status
        return status()
    except Exception as exc:
        return {"backend": "none", "error": str(exc)[:120]}


@app.get("/health/deep")
async def health_deep():
    from common.health import deep_health, qdrant_check
    return await deep_health([qdrant_check()], service="retriever")


@app.on_event("startup")
async def _startup_checks():
    from common.health import qdrant_check
    from common.startup import require_dependencies
    await require_dependencies([qdrant_check()], service="retriever")


if __name__ == "__main__":
    uvicorn.run("rag.retriever:app", host=bind_host(), port=PORT, reload=False)
