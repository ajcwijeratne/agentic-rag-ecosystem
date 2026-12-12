"""Search merge fixes, 13 Dec 2026.

After the 30 Nov search fix, one golden question (WijerCo's large-firm
competitors) failed on every model. The fused merge treated two chunks as the
same when their first 80 characters matched, and every section-aware chunk
starts with its heading path, which is often longer. All the chunks of a
section collapsed into one, and the survivor was an empty '---' divider chunk.
These cover the merge key, heading-only chunks at search and index time, the
WijerCo indexer's stale-chunk cleanup, the recency blend with negative rerank
scores, and the stricter golden fact check.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from harness.golden import GoldenItem, facts_present
from orchestrator.context_assembler import assemble
from rag import retriever
from rag.indexer import chunk_with_sections, indexable_chunks
from rag.schema import chunk_body, is_heading_only, text_key

CRUMB = ("WIJERCO COMPETITORS & MARKET LANDSCAPE > Competitor Categories > "
         "1. Large advisory and management consulting firms")
SECTION = "1. Large advisory and management consulting firms"
WHO = {"file": "KB/competitors.md", "section": SECTION, "chunk_id": "c4",
       "text": f"{CRUMB}\n\n**Who:** Deloitte, KPMG, PwC, EY (higher education practices)"}
STRENGTHS = {"file": "KB/competitors.md", "section": SECTION, "chunk_id": "c5",
             "text": f"{CRUMB}\n\n**Their strengths:** Brand credibility with boards and government."}
DIVIDER = {"file": "KB/competitors.md", "section": SECTION, "chunk_id": "c7",
           "text": f"{CRUMB}\n\n---"}


@pytest.fixture(autouse=True)
def clean_state():
    for d in (retriever._bm25_corpus, retriever._bm25_payloads, retriever._bm25_model, retriever._bm25_state):
        d.clear()
    yield
    for d in (retriever._bm25_corpus, retriever._bm25_payloads, retriever._bm25_model, retriever._bm25_state):
        d.clear()


# ── merge key ────────────────────────────────────────────────────────────────

def test_chunks_sharing_a_long_heading_path_stay_separate():
    assert len(CRUMB) > 80
    merged = retriever._rrf_merge([dict(WHO)], [dict(DIVIDER), dict(STRENGTHS)])
    assert {c["chunk_id"] for c in merged} == {"c4", "c5", "c7"}


def test_the_same_chunk_from_both_searches_merges_and_adds_scores():
    merged = retriever._rrf_merge([dict(WHO), dict(STRENGTHS)], [dict(WHO)])
    assert [c["chunk_id"] for c in merged] == ["c4", "c5"]
    assert merged[0]["score"] == pytest.approx(2 / 61, abs=1e-6)


def test_text_key_uses_the_whole_text():
    assert text_key("f", "a" * 80 + "x") != text_key("f", "a" * 80 + "y")
    assert text_key("f", "same") == text_key("f", "same")
    assert text_key("f", "same") != text_key("g", "same")


# ── heading-only chunks ──────────────────────────────────────────────────────

def test_heading_only_detection():
    assert is_heading_only(DIVIDER["text"], SECTION)
    assert not is_heading_only(WHO["text"], SECTION)
    assert chunk_body(WHO["text"], SECTION).startswith("**Who:**")
    # No heading path: the whole text is the body.
    assert not is_heading_only("Plain note text without headings.", "")
    assert is_heading_only("---", "")
    assert is_heading_only("", "")


def test_keyword_search_skips_heading_only_chunks():
    others = [{"file": f"KB/other-{i}.md", "section": "x", "chunk_id": f"o{i}",
               "text": f"Unrelated note {i} about timetables and parking."} for i in range(6)]
    docs = [DIVIDER, WHO, STRENGTHS] + others
    retriever._bm25_corpus["c"] = [d["text"] for d in docs]
    retriever._bm25_payloads["c"] = [dict(d) for d in docs]
    out = retriever._bm25_search("large advisory firms", 2, "c")
    assert [c["chunk_id"] for c in out] == ["c4", "c5"]


def test_search_drops_heading_only_chunks_from_vector_results(monkeypatch):
    async def dense(*a, **k):
        return [dict(DIVIDER, score=0.9), dict(WHO, score=0.8)]

    async def no_bm25(collection):
        return None

    monkeypatch.setattr(retriever, "_dense_search", dense)
    monkeypatch.setattr(retriever, "_ensure_bm25", no_bm25)
    out = asyncio.run(retriever.search("large advisory firms", top_k=5, use_reranker=False, collection="c"))
    assert [c["chunk_id"] for c in out] == ["c4"]


MD = """# Title

Intro paragraph with enough words to stand on its own as a chunk of text here, so the
divider that follows it is left on its own at the end of the block, as in the real file.

---

## Section A

**Who:** Deloitte, KPMG, PwC, EY and some more words so the paragraph is long enough
to count as a full chunk before the divider line that closes this section of the file.

---

## Section B

Second section body with its own words, enough of them to make a chunk.
"""


def test_index_positions_do_not_move_when_dividers_are_left_out():
    every = list(enumerate(chunk_with_sections(MD)))
    kept = indexable_chunks(MD)
    assert len(kept) < len(every)                       # dividers dropped
    for j, chunk, section in kept:                      # survivors keep their position
        assert every[j][1] == (chunk, section)
    assert not any(is_heading_only(c, s) for _, c, s in kept)


# ── WijerCo indexer: only changed chunks embedded, stale ones removed ───────

QD = "http://qdrant.test"
OLL = "http://ollama.test"


@pytest.fixture()
def idx_env(monkeypatch, tmp_path):
    import importlib
    monkeypatch.setenv("QDRANT_URL", QD)
    monkeypatch.setenv("EMBED_URL", f"{OLL}/api/embeddings")
    import rag.embedder as emb
    import rag.indexer as idx
    importlib.reload(emb)
    idx = importlib.reload(idx)
    monkeypatch.setattr(idx, "_record_run", lambda *a, **k: None)
    monkeypatch.setattr(retriever, "update_bm25_corpus", lambda *a, **k: None, raising=False)
    root = tmp_path / "WijerCo"
    (root / "KNOWLEDGE BASE").mkdir(parents=True)
    return idx, root


@respx.mock
async def test_wijerco_index_embeds_changes_and_removes_dividers(idx_env):
    idx, root = idx_env
    (root / "KNOWLEDGE BASE" / "kb.md").write_text(MD, encoding="utf-8")
    rel = "KNOWLEDGE BASE/kb.md"
    ids = {j: str(idx.uuid.uuid5(idx.uuid.NAMESPACE_URL, f"wijerco::{rel}::{j}"))
           for j, _ in enumerate(chunk_with_sections(MD))}
    kept = indexable_chunks(MD)
    first_j, first_text, _ = kept[0]
    divider_j = next(j for j, (c, s) in enumerate(chunk_with_sections(MD)) if is_heading_only(c, s))
    stored = [{"id": ids[first_j], "payload": {"text": first_text}},            # unchanged
              {"id": ids[divider_j], "payload": {"text": "Title\n\n---"}}]     # old divider point
    for j, text, _ in kept[1:]:
        stored.append({"id": ids[j], "payload": {"text": text}})
    coll = "wijerco_knowledge"
    respx.get(f"{QD}/collections/{coll}").mock(return_value=httpx.Response(200, json={"result": {}}))
    respx.post(f"{QD}/collections/{coll}/points/scroll").mock(
        return_value=httpx.Response(200, json={"result": {"points": stored, "next_page_offset": None}}))
    deleted = respx.post(f"{QD}/collections/{coll}/points/delete").mock(return_value=httpx.Response(200, json={}))
    upsert = respx.put(f"{QD}/collections/{coll}/points").mock(return_value=httpx.Response(200, json={}))
    embed = respx.post(f"{OLL}/api/embed").mock(return_value=httpx.Response(200, json={"embeddings": []}))

    result = await idx.index_wijerco(root, collection=coll)

    assert result["chunks_total"] == len(kept)
    assert result["chunks_embedded"] == 0          # nothing changed, nothing embedded
    assert result["chunks_removed"] == 1
    assert json.loads(deleted.calls[0].request.content)["points"] == [ids[divider_j]]
    assert embed.call_count == 0 and upsert.call_count == 0


# ── context assembler: recency with negative rerank scores ──────────────────

def test_recency_lifts_recent_chunks_when_rerank_scores_are_negative():
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    old = {"file": "a.md", "text": "alpha beta gamma delta", "rerank_score": -2.0, "score": 0.1,
           "modified_at": (now - timedelta(days=900)).isoformat()}
    new = {"file": "b.md", "text": "epsilon zeta eta theta", "rerank_score": -2.0, "score": 0.1,
           "modified_at": now.isoformat()}
    out = assemble([old, new], query="x", now=now)
    assert [c["file"] for c in out["chunks"]] == ["b.md", "a.md"]


# ── golden fact check ────────────────────────────────────────────────────────

def test_golden_facts_start_at_a_word_boundary():
    big4 = GoldenItem(id="x", question="q", source_file="f", expected_any=["Deloitte", "EY"])
    assert not facts_present("They did not say which firms they compete with.", big4)
    assert facts_present("The large firms are Deloitte, KPMG, PwC and EY.", big4)
    assert facts_present("Mostly EY.", big4)
    price = GoldenItem(id="y", question="q", source_file="f", expected_all=["4,000"],
                       expected_any=["Diagnostic Sprint"])
    assert facts_present("The Diagnostic Sprints cost AU$4,000 each.", price)
    assert not facts_present("The Diagnostic Sprint costs AU$14,000.", price)
