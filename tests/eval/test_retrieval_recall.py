"""Retrieval recall and hybrid RAG contract evals.

Offline:
  - Seeds per-collection BM25 corpora (`wijerco_knowledge` and `wijerco_agents`)
    matching `rag.indexer` collection routing, and verifies Recall@3 on `RECALL_CASES`.
  - Verifies hybrid RRF fusion (`_rrf_merge`) preserves `source_score`, `dense_score`,
    `bm25_score`, and normalized ordering through `orchestrator.context_assembler.assemble`.
  - Verifies Nomic task prefixes (`search_query: ` / `search_document: `),
    `07_Command_Centre` vault loading (skipping `_archive`), heading-only divider
    filtering, and `data/router_labels.jsonl` calibration alignment.

Live (`-m live`):
  - Queries each `RecallCase` against its target collection in Qdrant
    (`wijerco_knowledge` or `wijerco_agents`, skipping optional `wijerco_agents`
    cases when that collection has not been built yet).
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

import pytest

from harness.recall_set import RECALL_CASES


def _collection_map() -> dict[str, str]:
    return {
        "knowledge": os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge"),
        "agents": os.getenv("WIJERCO_AGENTS_COLLECTION", "wijerco_agents"),
    }


def _seed_corpus():
    """Build per-collection BM25 corpora matching `rag.indexer` collection split."""
    from rag import retriever

    colls = _collection_map()
    knowledge_docs = {
        "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md":
            "diagnostic sprint price cost timeline two week audit four thousand dollars deliverables roadmap",
        "KNOWLEDGE BASE/wijerco-services.md":
            "free triage call entry point new client core services curriculum learning design list",
        "KNOWLEDGE BASE/wijerco-positioning.md":
            "wijerco positioning teaching quality faculty workload adopt ai safely one line position",
        "KNOWLEDGE BASE/wijerco-sector-context.md":
            "teqsa teaching qualification forcing function sector context research prestige international revenue",
        "KNOWLEDGE BASE/wijerco-competitors.md":
            "competitors deloitte kpmg pwc ey advisory firms market landscape how wijerco wins specificity",
        "ABOUT ME/about-me.md":
            "aaron wijeratne academic director oes swinburne online phd organisational behaviour melbourne education leader",
        "ABOUT ME/my-company.md":
            "goals pro vice-chancellor academic dean twelve month horizon thought leadership linkedin sector publications",
        "ABOUT ME/anti-ai-writing-style.md":
            "banned words em dashes writing style ai tells buzzwords constructions openings closings tone rules",
    }
    agent_docs = {
        "AGENTS/departments/learning-design.md":
            "learning design department curriculum framework course module content production arm learning products",
        "AGENTS/departments/support.md":
            "support department client communication incoming requests scheduling inbox relationships touchpoint",
        "AGENTS/departments/operations.md":
            "operations department project management reporting finance recruitment planning business tracking",
        "AGENTS/subagents/sales-manager.md":
            "sales manager business development pipeline prospective clients outreach proposals closing strategy",
        "AGENTS/subagents/instructional-designer.md":
            "instructional designer structure sequence learning outcomes assessment design pedagogical framework architect design brief",
        "AGENTS/subagents/research-analyst.md":
            "research analyst literature review published research sector sources evidence",
    }

    corpora: dict[str, tuple[list[str], list[dict]]] = {}
    for kind, docs in (("knowledge", knowledge_docs), ("agents", agent_docs)):
        coll = colls[kind]
        texts, payloads = [], []
        for rel_file, body in docs.items():
            texts.append(body)
            payloads.append({
                "file": rel_file,
                "text": body,
                "section": "Overview",
                "chunk_id": f"{kind}::{rel_file}",
                "collection": coll,
                "source": "wijerco",
            })
        # Realistic vault/Command Centre distractors plus generic filler
        distractors = [
            ("07_Command_Centre/Constitution.md", "operational constitution rules ledger governance guard checks"),
            ("07_Command_Centre/Weekly Reports/2026-W50.md", "weekly operational digest tasks completed budget summary"),
            ("distractor_weather.md", "unrelated filler document about melbourne weather and weekend sport"),
        ]
        for d_file, d_text in distractors:
            texts.append(d_text)
            payloads.append({
                "file": d_file,
                "text": d_text,
                "section": "Notes",
                "chunk_id": f"{kind}::{d_file}",
                "collection": coll,
                "source": "vault",
            })
        corpora[coll] = (texts, payloads)

    return retriever, colls, corpora


def test_offline_bm25_recall_at_3():
    pytest.importorskip("rank_bm25")
    retriever, colls, corpora = _seed_corpus()
    for coll, (texts, payloads) in corpora.items():
        retriever.update_bm25_corpus(texts, payloads, collection=coll)

    hits = 0
    for case in RECALL_CASES:
        target_coll = colls.get(case.collection or "knowledge", colls["knowledge"])
        results = retriever._bm25_search(case.query, top_k=3, collection=target_coll)
        got_files = {r.get("file") for r in results}
        if any(f in got_files for f in case.expected_files):
            hits += 1
    recall = hits / len(RECALL_CASES)
    assert recall >= 0.8, f"offline BM25 recall@3 too low: {recall:.2%}"


def test_offline_hybrid_rrf_source_score_and_context_assembly():
    """RRF merge keeps fused ordering in `score`, preserves `source_score`,
    `dense_score`, and `bm25_score`, and normalizes cleanly in `assemble()`."""
    from orchestrator.context_assembler import assemble
    from rag.retriever import _rrf_merge

    dual_hit = {
        "file": "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md",
        "section": "Pricing",
        "text": "Diagnostic Sprint > Pricing\n\nThe two-week Diagnostic Sprint costs $4,000 AUD.",
        "chunk_id": "c-sprint",
        "collection": "wijerco_knowledge",
        "score": 0.86,
        "retrieval_mode": "dense",
    }
    bm25_only_noisy = {
        "file": "07_Command_Centre/Outputs/draft-note.md",
        "section": "Scratch",
        "text": "Outputs > Scratch\n\nSprint word repeated sprint sprint cost cost timeline.",
        "chunk_id": "c-noisy",
        "collection": "obsidian_vault",
        "score": 14.5,  # raw BM25 score >> 1.0; must not dwarf RRF score in assemble()
        "retrieval_mode": "bm25",
    }
    sparse_dual = {**dual_hit, "score": 9.2, "retrieval_mode": "bm25"}

    merged = _rrf_merge([dual_hit], [bm25_only_noisy, sparse_dual])
    assert merged[0]["file"] == "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md"
    assert merged[0]["retrieval_mode"] == "rrf"
    assert merged[0]["dense_score"] == pytest.approx(0.86)
    assert merged[0]["bm25_score"] == pytest.approx(9.2)
    assert merged[0]["source_score"] == pytest.approx(0.86)
    assert merged[0]["score"] == merged[0]["rrf_score"] < 0.1

    assembled = assemble(merged, query="diagnostic sprint price", max_chunks=2)
    assert assembled["chunks"][0]["file"] == "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md"


def test_offline_nomic_prefixes_and_command_centre_vault_paths(tmp_path, monkeypatch):
    """Verify Nomic embed task prefixes and `07_Command_Centre` indexing hygiene."""
    from rag import embedder, indexer

    monkeypatch.setattr(embedder, "EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setenv("EMBED_TASK_PREFIX", "1")
    assert embedder._format_prompt("diagnostic sprint", "search_query") == "search_query: diagnostic sprint"
    assert embedder._format_prompt("sprint details", "search_document") == "search_document: sprint details"
    # Already-prefixed text is never double-prefixed.
    assert embedder._format_prompt("search_query: hello", "search_query") == "search_query: hello"

    vault = tmp_path / "vault"
    (vault / "07_Command_Centre" / "Deliverables").mkdir(parents=True)
    (vault / "07_Command_Centre" / "_archive").mkdir(parents=True)
    (vault / "07_Command_Centre" / "Constitution.md").write_text(
        "# Constitution\n\n---\n\n## Ledger\n\nEvery guarded action writes one ledger entry.",
        encoding="utf-8",
    )
    (vault / "07_Command_Centre" / "Deliverables" / "roadmap.md").write_text(
        "# Client Roadmap\n\n## Milestones\n\nWeek 1 audit and Week 2 readout.",
        encoding="utf-8",
    )
    (vault / "07_Command_Centre" / "_archive" / "retired.md").write_text(
        "# Retired\n\nOld placeholder note that must not be indexed.",
        encoding="utf-8",
    )

    loaded = {rel: text for rel, text, _ in indexer.load_vault(vault)}
    assert "07_Command_Centre/Constitution.md" in loaded
    assert "07_Command_Centre/Deliverables/roadmap.md" in loaded
    assert "07_Command_Centre/_archive/retired.md" not in loaded

    # Standalone '---' divider chunk under `# Constitution` is filtered out by indexable_chunks.
    chunks = indexer.indexable_chunks(loaded["07_Command_Centre/Constitution.md"])
    assert len(chunks) == 1
    assert chunks[0][2] == "Ledger"
    assert "Every guarded action" in chunks[0][1]


def test_offline_router_labels_calibration():
    """Verify `data/router_labels.jsonl` loads cleanly with high routing accuracy."""
    from orchestrator import router_eval

    labels_file = Path(__file__).resolve().parent.parent.parent / "data" / "router_labels.jsonl"
    assert labels_file.exists(), "data/router_labels.jsonl must exist"
    report = router_eval.evaluate()
    assert report["ok"] is True
    assert report["total"] >= 50
    assert report["unknown_labels"] == []
    assert report["accuracy"] >= 0.75, f"router accuracy regressed: {report['accuracy']:.2%}"


def _qdrant_collection_points(qdrant_url: str, collection: str) -> int | None:
    """Return `points_count` when Qdrant is genuinely healthy and the collection exists, else None."""
    try:
        import httpx

        health = httpx.get(f"{qdrant_url}/healthz", timeout=1.5)
        if health.status_code != 200:
            return None
        resp = httpx.get(f"{qdrant_url}/collections/{collection}", timeout=1.5)
        if resp.status_code != 200:
            return None
        result = resp.json().get("result")
        if not isinstance(result, dict):
            return None
        return int(result.get("points_count") or 0)
    except Exception:
        return None


def _embedder_reachable() -> bool:
    embed_url = os.getenv("EMBED_URL", "http://localhost:11434/api/embeddings")
    parsed = urlparse(embed_url)
    base = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else "http://localhost:11434"
    try:
        import httpx

        resp = httpx.get(f"{base}/api/tags", timeout=1.5)
        return resp.status_code == 200 and isinstance(resp.json().get("models"), list)
    except Exception:
        return False


@pytest.mark.live
async def test_live_recall_against_qdrant():
    qdrant = os.getenv("QDRANT_URL", "http://localhost:6333")
    colls = _collection_map()

    kb_points = _qdrant_collection_points(qdrant, colls["knowledge"])
    if kb_points is None:
        pytest.skip(f"Qdrant collection {colls['knowledge']!r} not reachable at {qdrant}")
    if kb_points == 0:
        pytest.skip(f"Qdrant collection {colls['knowledge']!r} is empty (0 points)")
    if not _embedder_reachable():
        pytest.skip("Embedding service (Ollama) not reachable for live hybrid search")

    agents_points = _qdrant_collection_points(qdrant, colls["agents"])
    agents_built = bool(agents_points and agents_points > 0)

    from rag.retriever import search

    hits = 0
    evaluated = 0
    for case in RECALL_CASES:
        kind = case.collection or "knowledge"
        if kind == "agents" and not agents_built:
            # Matches `kb_quality_run` in orchestrator/dashboard_routes/knowledge.py:
            # `wijerco_agents` is optional until explicitly indexed.
            continue
        target_coll = colls.get(kind, colls["knowledge"])
        results = await search(case.query, top_k=5, collection=target_coll)
        got_files = {r.get("file") for r in results}
        evaluated += 1
        if any(f in got_files for f in case.expected_files):
            hits += 1

    assert evaluated > 0, "no recall cases were evaluated"
    recall = hits / evaluated
    assert recall >= 0.75, f"live recall@5 too low: {recall:.2%} ({hits}/{evaluated})"
