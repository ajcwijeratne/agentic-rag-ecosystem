"""Retrieval fixes, 30 Nov 2026.

Two golden questions failed on every model because search on wijerco ran on
vectors alone: keyword search was only ever filled inside the indexer
process, and the reranker never loaded (no torch). These cover the keyword
corpus loaded from Qdrant in each process, the fused order the context
assembler now keeps, and the ONNX Runtime reranker.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from rag import reranker, retriever


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    for d in (retriever._bm25_corpus, retriever._bm25_payloads, retriever._bm25_model, retriever._bm25_state):
        d.clear()
    yield
    for d in (retriever._bm25_corpus, retriever._bm25_payloads, retriever._bm25_model, retriever._bm25_state):
        d.clear()


SPRINT = {"file": "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md", "section": "What It Is",
          "text": "**Price:** AU$4,000 **Client time required:** 4–6 hours total", "chunk_id": "s1"}
OTHERS = [{"file": f"KNOWLEDGE BASE/other-{i}.md", "section": "x", "chunk_id": f"o{i}",
           "text": f"The Diagnostic Sprint is the flagship entry service, note {i}."} for i in range(8)]


def test_tokenizer_drops_markdown_punctuation():
    assert retriever._tokenize("**Client time required:** 4–6 hours") == ["client", "time", "required", "4", "6", "hours"]
    assert retriever._tokenize("AU$4,000 v1.5 Aaron's") == ["au", "4", "000", "v1.5", "aaron's"]


def test_keyword_corpus_loads_from_qdrant_and_refreshes_on_count(monkeypatch):
    calls = {"count": 0, "scroll": 0}
    count = {"n": 9}

    async def fake_count(collection):
        calls["count"] += 1
        return count["n"]

    async def fake_scroll(collection):
        calls["scroll"] += 1
        docs = [SPRINT] + OTHERS
        return [d["text"] for d in docs], docs

    monkeypatch.setattr(retriever, "_points_count", fake_count)
    monkeypatch.setattr(retriever, "_scroll_texts", fake_scroll)
    monkeypatch.setattr(retriever, "BM25_CHECK_SEC", 0.0)

    asyncio.run(retriever._ensure_bm25("wijerco_knowledge"))
    asyncio.run(retriever._ensure_bm25("wijerco_knowledge"))
    assert calls["scroll"] == 1 and len(retriever._bm25_corpus["wijerco_knowledge"]) == 9
    count["n"] = 10
    asyncio.run(retriever._ensure_bm25("wijerco_knowledge"))
    assert calls["scroll"] == 2

    hits = retriever._bm25_search("How much client time does the sprint require?", 3, "wijerco_knowledge")
    assert hits[0]["chunk_id"] == "s1"


def test_qdrant_down_leaves_vector_search_alone(monkeypatch):
    async def none(collection):
        return None

    monkeypatch.setattr(retriever, "_points_count", none)
    asyncio.run(retriever._ensure_bm25("obsidian_vault"))
    assert retriever._bm25_search("anything", 5, "obsidian_vault") == []


def test_search_brings_the_keyword_match_into_the_pool_and_the_reranker_picks_it(monkeypatch):
    async def fake_count(collection):
        return 9

    async def fake_scroll(collection):
        docs = [SPRINT] + OTHERS
        return [d["text"] for d in docs], docs

    async def dense(query, top_k, threshold, collection):
        # Vectors alone miss the fact chunk (below the score threshold).
        return [dict(o, score=0.8 - i * 0.01, collection=collection) for i, o in enumerate(OTHERS)][:top_k]

    monkeypatch.setattr(retriever, "_points_count", fake_count)
    monkeypatch.setattr(retriever, "_scroll_texts", fake_scroll)
    monkeypatch.setattr(retriever, "_dense_search", dense)
    q = "How much client time does the Diagnostic Sprint require?"

    # No reranker: the keyword match is now in the fused pool, in fused order.
    monkeypatch.setattr(reranker, "_load_encoder", lambda: None)
    pool = asyncio.run(retriever.search(q, top_k=10, collection="wijerco_knowledge"))
    assert "s1" in [c["chunk_id"] for c in pool]
    assert all(c["retrieval_mode"] == "rrf" and c["score"] == c["rrf_score"] for c in pool)
    assert [c["score"] for c in pool] == sorted((c["score"] for c in pool), reverse=True)

    # With a reranker it comes first, and the context carries the fact.
    class Enc:
        def predict(self, pairs, show_progress_bar=False):
            return [5.0 if "client time" in t.lower() else 0.0 for _, t in pairs]

    monkeypatch.setattr(reranker, "_load_encoder", lambda: Enc())
    out = asyncio.run(retriever.search(q, top_k=4, collection="wijerco_knowledge"))
    assert out[0]["chunk_id"] == "s1" and out[0]["retrieval_mode"] == "rerank"
    from orchestrator.context_assembler import assemble
    assert "4–6 hours" in assemble(out, query=q)["rendered"]


def _tiny_model(tmp_path):
    """A real ONNX graph and tokenizer: the score is the number of times the
    token "time" appears, so the ordering is predictable."""
    onnx = pytest.importorskip("onnx")
    from onnx import TensorProto, helper
    from tokenizers import Tokenizer, models, pre_tokenizers, processors

    vocab = {"[PAD]": 0, "[UNK]": 1, "[CLS]": 2, "[SEP]": 3, "time": 4, "client": 5, "sprint": 6, "cricket": 7}
    tok = Tokenizer(models.WordLevel(vocab=vocab, unk_token="[UNK]"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.post_processor = processors.TemplateProcessing(
        single="[CLS] $A [SEP]", pair="[CLS] $A [SEP] $B:1 [SEP]:1",
        special_tokens=[("[CLS]", 2), ("[SEP]", 3)])
    tok.save(str(tmp_path / "tokenizer.json"))

    ids = helper.make_tensor_value_info("input_ids", TensorProto.INT64, ["b", "s"])
    mask = helper.make_tensor_value_info("attention_mask", TensorProto.INT64, ["b", "s"])
    types = helper.make_tensor_value_info("token_type_ids", TensorProto.INT64, ["b", "s"])
    logits = helper.make_tensor_value_info("logits", TensorProto.FLOAT, ["b", 1])
    four = helper.make_tensor("four", TensorProto.INT64, [], [4])
    axes = helper.make_tensor("axes", TensorProto.INT64, [1], [1])
    nodes = [
        helper.make_node("Equal", ["input_ids", "four"], ["is_time"]),
        helper.make_node("Cast", ["is_time"], ["f"], to=TensorProto.FLOAT),
        helper.make_node("Cast", ["attention_mask"], ["m"], to=TensorProto.FLOAT),
        helper.make_node("Cast", ["token_type_ids"], ["t"], to=TensorProto.FLOAT),
        helper.make_node("Mul", ["f", "m"], ["fm"]),
        helper.make_node("Mul", ["fm", "t"], ["fmt"]),     # count only in the passage half
        helper.make_node("ReduceSum", ["fmt", "axes"], ["logits"], keepdims=1),
    ]
    graph = helper.make_graph(nodes, "tiny", [ids, mask, types], [logits], initializer=[four, axes])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, str(tmp_path / "model.onnx"))
    return tmp_path


def test_onnx_cross_encoder_scores_pairs(tmp_path):
    pytest.importorskip("onnxruntime")
    d = _tiny_model(tmp_path)
    enc = reranker.OnnxCrossEncoder(d)
    scores = enc.predict([("client time", "time time sprint"), ("client time", "cricket"), ("time", "time")])
    assert scores == [2.0, 0.0, 1.0]


def test_rerank_uses_onnx_without_torch_and_picks_it_up_later(tmp_path, monkeypatch):
    pytest.importorskip("onnxruntime")
    import sys

    monkeypatch.setitem(sys.modules, "sentence_transformers", None)    # import fails, as on wijerco
    monkeypatch.setattr(reranker, "ONNX_DIR", tmp_path / "later")
    monkeypatch.setattr(reranker, "_encoder_loaded", False)
    monkeypatch.setattr(reranker, "_encoder", None)
    monkeypatch.setattr(reranker, "RETRY_SEC", 0.0)
    chunks = [{"text": "cricket"}, {"text": "time time"}, {"text": "time"}]
    assert reranker.rerank("time", chunks, top_k=2) == chunks[:2]        # no model yet: order kept
    _tiny_model(tmp_path / "later") if (tmp_path / "later").mkdir() is None else None
    ranked = reranker.rerank("time", chunks, top_k=2)
    assert [c["text"] for c in ranked] == ["time time", "time"]
    assert reranker.status()["backend"] == "onnx"


async def test_ensure_bm25_cold_start_lock_prevents_duplicate_scrolls(monkeypatch):
    scroll_calls = 0

    async def fake_count(collection):
        await asyncio.sleep(0.02)
        return 9

    async def fake_scroll(collection):
        nonlocal scroll_calls
        scroll_calls += 1
        await asyncio.sleep(0.05)
        docs = [SPRINT] + OTHERS
        return [d["text"] for d in docs], docs

    monkeypatch.setattr(retriever, "_points_count", fake_count)
    monkeypatch.setattr(retriever, "_scroll_texts", fake_scroll)
    monkeypatch.setattr(retriever, "BM25_CHECK_SEC", 300.0)

    # Fire 8 concurrent cold-start calls: only ONE Qdrant scroll should occur!
    await asyncio.gather(*(retriever._ensure_bm25("wijerco_knowledge") for _ in range(8)))
    assert scroll_calls == 1


async def test_dense_and_bm25_run_concurrently(monkeypatch):
    events: list[str] = []

    async def slow_dense(query, top_k, threshold, collection):
        events.append("dense_start")
        await asyncio.sleep(0.05)
        events.append("dense_end")
        return [dict(SPRINT, score=0.88, collection=collection)]

    async def fake_ensure(collection):
        events.append("bm25_ensure")
        retriever.update_bm25_corpus([SPRINT["text"]], [SPRINT], collection=collection)

    monkeypatch.setattr(retriever, "_dense_search", slow_dense)
    monkeypatch.setattr(retriever, "_ensure_bm25", fake_ensure)
    monkeypatch.setattr(reranker, "_load_encoder", lambda: None)

    out = await retriever.search("client time", top_k=3, collection="wijerco_knowledge")
    assert out and out[0]["chunk_id"] == "s1"
    # dense_start happens immediately via create_task BEFORE dense_end, overlapping bm25_ensure
    assert events.index("dense_start") < events.index("dense_end")
    assert "bm25_ensure" in events
    assert events.index("bm25_ensure") < events.index("dense_end")
