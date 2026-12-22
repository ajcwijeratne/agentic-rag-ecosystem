"""
Unified Ecosystem Benchmark Runner (`scripts/bench_ecosystem.py`).

Measures core Apex / WijerCo subsystem baselines offline (zero network, Qdrant,
or Ollama required) and optionally probes live services when `--live` is set.

Benchmarks (`--offline`, default):
  1. Router Calibration Benchmark:
     Evaluates `orchestrator.classifier` / `orchestrator.router_eval` against
     `data/router_labels.jsonl`, reporting overall accuracy, per-class
     precision/recall/F1, and misclassified cases.
  2. Hybrid Retrieval & Chunking Synthetic Benchmark:
     Runs `rag.indexer.chunk_with_sections` + `rag.indexer.indexable_chunks` +
     `rag.retriever._rrf_merge` + BM25 + `orchestrator.context_assembler.assemble`
     on a realistic multi-section Markdown fixture corpus (headings, tables,
     horizontal dividers, code blocks, `07_Command_Centre` & WijerCo KB paths),
     reporting Recall@5, MRR, and chunk-size stats.
  3. ASR Script & Voice Backend Readiness:
     Verifies `scripts/bench_asr.py` availability and probes local voice
     backends (`faster-whisper`, `vosk`, `kokoro-onnx`).

Usage:
  python scripts/bench_ecosystem.py --offline
  python scripts/bench_ecosystem.py --offline --out logs/bench_ecosystem.json
  python scripts/bench_ecosystem.py --live
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version as pkg_version
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# 1. Router Calibration Benchmark
# ---------------------------------------------------------------------------

def bench_router(labels_path: Path | None = None) -> dict[str, Any]:
    """Evaluate `orchestrator.classifier` against `data/router_labels.jsonl`."""
    from orchestrator import classifier, router_eval

    t0 = time.perf_counter()
    orig_path = router_eval.LABELS_PATH
    try:
        if labels_path is not None:
            router_eval.LABELS_PATH = Path(labels_path)
        gold = router_eval.load_labels()
        resolved_path = str(router_eval.LABELS_PATH)
    finally:
        router_eval.LABELS_PATH = orig_path

    if not gold:
        return {
            "ok": False,
            "labels_path": resolved_path,
            "total": 0,
            "correct": 0,
            "accuracy": 0.0,
            "per_class": {},
            "misclassified": [],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    confusion: dict[str, dict[str, int]] = {}
    misclassified: list[dict[str, Any]] = []
    correct = 0
    seen_labels: set[str] = set()

    for row in gold:
        truth = row["label"]
        res = classifier.classify(row["query"])
        pred = res.task_type
        seen_labels.add(truth)
        seen_labels.add(pred)
        confusion.setdefault(truth, {})
        confusion[truth][pred] = confusion[truth].get(pred, 0) + 1
        if pred == truth:
            correct += 1
        else:
            misclassified.append({
                "query": row["query"],
                "truth": truth,
                "predicted": pred,
                "confidence": round(res.confidence, 4),
                "margin": round(res.margin, 4),
                "decided_by": res.decided_by,
            })

    total = len(gold)
    accuracy = round(correct / total, 4)

    per_class: dict[str, dict[str, Any]] = {}
    precisions, recalls, f1s = [], [], []
    for label in sorted(seen_labels):
        tp = confusion.get(label, {}).get(label, 0)
        support = sum(confusion.get(label, {}).values())
        pred_count = sum(confusion.get(t, {}).get(label, 0) for t in seen_labels)
        fp = pred_count - tp
        fn = support - tp
        prec = round(tp / pred_count, 4) if pred_count > 0 else 0.0
        rec = round(tp / support, 4) if support > 0 else 0.0
        f1 = round(2 * prec * rec / (prec + rec), 4) if (prec + rec) > 0 else 0.0
        per_class[label] = {
            "support": support,
            "predicted": pred_count,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": prec,
            "recall": rec,
            "f1": f1,
        }
        if support > 0:
            precisions.append(prec)
            recalls.append(rec)
            f1s.append(f1)

    return {
        "ok": True,
        "labels_path": resolved_path,
        "total": total,
        "correct": correct,
        "accuracy": accuracy,
        "macro_precision": round(statistics.mean(precisions), 4) if precisions else 0.0,
        "macro_recall": round(statistics.mean(recalls), 4) if recalls else 0.0,
        "macro_f1": round(statistics.mean(f1s), 4) if f1s else 0.0,
        "thresholds": {
            "min_confidence": classifier.MIN_CONFIDENCE,
            "min_margin": classifier.MIN_MARGIN,
            "default_task": classifier.DEFAULT_TASK,
            "embedding_enabled": classifier.USE_EMBEDDING,
        },
        "per_class": per_class,
        "confusion": confusion,
        "misclassified_count": len(misclassified),
        "misclassified": misclassified,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 2. Hybrid Retrieval & Chunking Synthetic Benchmark
# ---------------------------------------------------------------------------

SYNTHETIC_CORPUS: dict[str, str] = {
    "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md": """\
# WijerCo Diagnostic Sprint

---

## Commercial Terms & Pricing

The Diagnostic Sprint is WijerCo's flagship fixed-fee entry engagement for higher education providers.
It runs over a 2-week timeline and requires only 4 to 6 hours of client stakeholder time across interviews and artefact review.

| Tier | Duration | Fee (AUD) | Primary Output |
| :--- | :--- | :--- | :--- |
| Standard Sprint | 2 weeks | $4,000 | Prioritised 90-day implementation roadmap |
| Multi-Faculty Sprint | 3 weeks | $7,500 | Cross-faculty workload & assessment blueprint |

---

## Deliverables Package

Every Diagnostic Sprint concludes with an executive readout presentation, reusable curriculum governance templates, and a concrete 90-day roadmap ranked by faculty workload impact.
""",
    "KNOWLEDGE BASE/wijerco-services.md": """\
# WijerCo Core Services

## Engagement Entry Point

Every new client conversation begins with a free 20-minute triage call to clarify institutional pressure points before scoping a Diagnostic Sprint or retainer.

---

## Service Lines

1. **Curriculum & Assessment Architecture** — constructive alignment, programmatic assessment, and AQF compliance reviews.
2. **AI Governance & Academic Integrity** — practical staff guidelines, interactive oral assessment design, and policy uplift.
3. **Educator Capability & Bootcamps** — targeted workshops lifting sessional and continuing staff teaching practice.
""",
    "KNOWLEDGE BASE/wijerco-sector-context.md": """\
# Australian Higher Education Sector Context

## Structural Diagnosis

Australian universities funded decades of research prestige through international student fee revenue while under-investing in core teaching and learning systems.

---

## TEQSA Regulatory Forcing Function

TEQSA threshold standards increasingly scrutinise teaching qualifications, sessional staff support, and online delivery equivalence.

| AQF Level | Qualification Type | Typical Volume of Learning |
| :--- | :--- | :--- |
| Level 7 | Bachelor Degree | 3 years full-time |
| Level 8 | Graduate Certificate / Graduate Diploma | 0.5 to 1 year |
| Level 9 | Masters Degree | 1 to 2 years |
""",
    "KNOWLEDGE BASE/wijerco-competitors.md": """\
# Competitive Landscape

## Big Four Advisory Firms

Large generalist consultancies including Deloitte, KPMG, PwC, and EY pitch broad digital transformation decks to Vice-Chancellors.

## How WijerCo Wins

WijerCo wins on hands-on higher-education specificity, direct online delivery leadership experience at OES and Swinburne Online, and implementable artefacts rather than slideware.
""",
    "ABOUT ME/anti-ai-writing-style.md": """\
# Anti-AI Writing Style Rules

## Punctuation & Banned Vocabulary

Never use em dashes in client prose or LinkedIn drafts. Lead directly with the substantive point without throat-clearing preambles.
Avoid hollow buzzwords such as delve, tapestry, leverage, holistic, seamless, and game-changer.

```yaml
style_policy:
  em_dashes: forbidden
  voice: active
  lead_with_point: true
  require_specifics: numbers_or_named_entities
```
""",
    "07_Command_Centre/Constitution.md": """\
# Apex Operational Constitution

---

## One Ledger & Guardrails

Every side-effecting tool invocation passes through the action guard and appends an immutable audit record to the SQLite WAL ledger (`conduct.one-ledger`).
A broken ledger never stops the work: failures emit an alert on the event bus while allowing safe read operations to proceed.

```python
def guarded_step(action_name: str, payload: dict) -> dict:
    # Enforce constitution policy before executing external mutations
    return execute_action(action_name, payload)
```

---

## Monthly Spend Cap

Cloud model expenditure enforces soft throttling at 80 percent of the monthly budget and falls back to local Ollama models at 100 percent (`spend.monthly-cap`).
""",
    "07_Command_Centre/Dreamstate/2026-12-21-dreamstate.md": """\
# Dreamstate Overnight Synthesis

## Knowledge Base Hygiene

Overnight maintenance inspects `kb_misses.jsonl`, compacts stale production runs, verifies Qdrant collection point counts, and refreshes morning briefing notes in `07_Command_Centre/Dreamstate/`.

***

## Morning Priorities

Follow up on Charles Sturt institution profile and verify weekly live RAG recall telemetry.
""",
    "07_Command_Centre/Deliverables/chunker-architecture.md": """\
# Hybrid RAG & Section-Aware Chunker Reference

## Retrieval Pipeline Stages

Apex combines Nomic dense embeddings (`search_query: ` and `search_document: `) with in-memory `BM25Okapi` keyword search, fuses rankings via Reciprocal Rank Fusion (`k=60`), and normalizes `source_score` inside the context assembler.

```powershell
Set-Location C:\\dev\\agentic-rag
python -m rag.indexer --vault C:\\ObsidianVault
```
""",
}

SYNTHETIC_QUERIES: list[dict[str, str]] = [
    {
        "id": "q-sprint-fee",
        "query": "What is the AUD fee and duration of the Standard Diagnostic Sprint?",
        "expected_file": "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md",
        "expected_term": "$4,000",
    },
    {
        "id": "q-sprint-deliverables",
        "query": "What deliverables are included at the end of a Diagnostic Sprint?",
        "expected_file": "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md",
        "expected_term": "90-day roadmap",
    },
    {
        "id": "q-triage-entry",
        "query": "How does a new WijerCo client engagement begin?",
        "expected_file": "KNOWLEDGE BASE/wijerco-services.md",
        "expected_term": "20-minute triage call",
    },
    {
        "id": "q-aqf-table",
        "query": "Which AQF level applies to a Graduate Certificate or Graduate Diploma?",
        "expected_file": "KNOWLEDGE BASE/wijerco-sector-context.md",
        "expected_term": "Level 8",
    },
    {
        "id": "q-sector-diagnosis",
        "query": "Why did Australian universities under-invest in teaching and learning systems?",
        "expected_file": "KNOWLEDGE BASE/wijerco-sector-context.md",
        "expected_term": "international student fee revenue",
    },
    {
        "id": "q-competitors-big4",
        "query": "How does WijerCo differentiate against Deloitte, KPMG, PwC, and EY?",
        "expected_file": "KNOWLEDGE BASE/wijerco-competitors.md",
        "expected_term": "specificity",
    },
    {
        "id": "q-writing-style",
        "query": "What punctuation and buzzwords are forbidden in client prose?",
        "expected_file": "ABOUT ME/anti-ai-writing-style.md",
        "expected_term": "em_dashes: forbidden",
    },
    {
        "id": "q-constitution-ledger",
        "query": "How does conduct.one-ledger handle action guard audit records?",
        "expected_file": "07_Command_Centre/Constitution.md",
        "expected_term": "execute_action",
    },
    {
        "id": "q-spend-cap",
        "query": "What happens when cloud expenditure reaches 100 percent of the monthly budget?",
        "expected_file": "07_Command_Centre/Constitution.md",
        "expected_term": "spend.monthly-cap",
    },
    {
        "id": "q-dreamstate-hygiene",
        "query": "What overnight checks inspect kb_misses.jsonl and morning briefing notes?",
        "expected_file": "07_Command_Centre/Dreamstate/2026-12-21-dreamstate.md",
        "expected_term": "kb_misses.jsonl",
    },
    {
        "id": "q-hybrid-rrf-code",
        "query": "How are Nomic dense search_query embeddings fused with BM25Okapi?",
        "expected_file": "07_Command_Centre/Deliverables/chunker-architecture.md",
        "expected_term": "Reciprocal Rank Fusion",
    },
    {
        "id": "q-multi-faculty-tier",
        "query": "How much does a 3-week Multi-Faculty Sprint cost?",
        "expected_file": "KNOWLEDGE BASE/wijerco-diagnostic-sprint.md",
        "expected_term": "$7,500",
    },
]

_NGRAM_WORD_RE = re.compile(r"[a-z0-9$]+")


def _char_ngram_vector(text: str) -> Counter[str]:
    """Deterministic character 3/4-gram + stem-prefix bag for offline dense simulation."""
    cleaned = " ".join(_NGRAM_WORD_RE.findall((text or "").lower()))
    vec: Counter[str] = Counter()
    for token in cleaned.split():
        vec[f"w:{token}"] += 2
        if len(token) >= 5:
            vec[f"p:{token[:5]}"] += 1
    padded = f" {cleaned} "
    for n in (3, 4):
        for i in range(max(0, len(padded) - n + 1)):
            vec[padded[i : i + n]] += 1
    return vec


def _cosine_counter(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    if dot == 0:
        return 0.0
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    return dot / (norm_a * norm_b) if (norm_a and norm_b) else 0.0


def bench_retrieval() -> dict[str, Any]:
    """Run synthetic chunking + BM25 + dense + RRF + context assembly benchmark."""
    from orchestrator.context_assembler import assemble
    from rag import embedder, indexer, retriever
    from rag.schema import Chunk

    t0 = time.perf_counter()
    bench_collection = "_bench_ecosystem_synthetic"

    raw_chunk_count = 0
    all_texts: list[str] = []
    all_payloads: list[dict[str, Any]] = []
    doc_Vectors: list[Counter[str]] = []

    for rel_path, markdown in SYNTHETIC_CORPUS.items():
        raw_pairs = indexer.chunk_with_sections(markdown, chunk_size=140, overlap=25, min_chunk_words=45)
        raw_chunk_count += len(raw_pairs)
        for pos, (chunk_txt, section) in enumerate(raw_pairs):
            if retriever.is_heading_only(chunk_txt, section):
                continue
            cid = indexer.make_chunk_id(rel_path, chunk_txt, occurrence=pos, prefix="bench")
            source = "vault" if rel_path.startswith("07_Command_Centre/") else "wijerco"
            payload = {
                "file": rel_path,
                "text": chunk_txt,
                "section": section,
                "modified_at": "2026-12-21T00:00:00+00:00",
                "chunk_id": cid,
                "collection": bench_collection,
                "source": source,
            }
            all_texts.append(chunk_txt)
            all_payloads.append(payload)
            formatted_doc = embedder._format_prompt(chunk_txt, "search_document")
            doc_Vectors.append(_char_ngram_vector(formatted_doc))

    word_counts = [len(t.split()) for t in all_texts]
    tables_preserved = sum(1 for t in all_texts if "| :---" in t and "\n|" in t)
    code_blocks_preserved = sum(1 for t in all_texts if "```" in t and "\n" in t)

    chunk_stats = {
        "documents": len(SYNTHETIC_CORPUS),
        "raw_chunks": raw_chunk_count,
        "indexable_chunks": len(all_texts),
        "divider_chunks_filtered": raw_chunk_count - len(all_texts),
        "min_words": min(word_counts) if word_counts else 0,
        "max_words": max(word_counts) if word_counts else 0,
        "mean_words": round(statistics.mean(word_counts), 1) if word_counts else 0.0,
        "median_words": round(statistics.median(word_counts), 1) if word_counts else 0.0,
        "tables_preserved": tables_preserved,
        "code_blocks_preserved": code_blocks_preserved,
    }

    try:
        retriever.update_bm25_corpus(all_texts, all_payloads, collection=bench_collection)

        hits_at_1 = 0
        hits_at_3 = 0
        hits_at_5 = 0
        reciprocal_ranks: list[float] = []
        case_details: list[dict[str, Any]] = []

        for qcase in SYNTHETIC_QUERIES:
            query = qcase["query"]
            expected_file = qcase["expected_file"]
            expected_term = qcase["expected_term"].lower()

            # 1. Sparse BM25 leg
            sparse_results = retriever._bm25_search(query, top_k=10, collection=bench_collection)

            # 2. Offline deterministic dense leg (with Nomic query prefix formatting)
            q_vec = _char_ngram_vector(embedder._format_prompt(query, "search_query"))
            scored_dense = sorted(
                ((_cosine_counter(q_vec, dv), idx) for idx, dv in enumerate(doc_Vectors)),
                key=lambda item: item[0],
                reverse=True,
            )[:10]
            dense_results = [
                Chunk.from_qdrant_payload(
                    all_payloads[idx],
                    score=sim,
                    collection=bench_collection,
                    chunk_id=all_payloads[idx]["chunk_id"],
                    retrieval_mode="dense",
                ).to_dict()
                for sim, idx in scored_dense
                if sim > 0.05
            ]

            # 3. Hybrid Reciprocal Rank Fusion
            merged = retriever._rrf_merge(dense_results, sparse_results)

            # 4. Verify Context Assembler compatibility on RRF + source_score output
            assembled = assemble(merged[:10], query=query, max_chunks=5)
            top5 = merged[:5]

            hit_rank: int | None = None
            for rank_idx, cand in enumerate(top5, start=1):
                if cand.get("file") == expected_file and expected_term in (cand.get("text") or "").lower():
                    hit_rank = rank_idx
                    break

            if hit_rank is not None:
                if hit_rank == 1:
                    hits_at_1 += 1
                if hit_rank <= 3:
                    hits_at_3 += 1
                if hit_rank <= 5:
                    hits_at_5 += 1
                reciprocal_ranks.append(1.0 / hit_rank)
            else:
                reciprocal_ranks.append(0.0)

            case_details.append({
                "id": qcase["id"],
                "query": query,
                "expected_file": expected_file,
                "hit_rank": hit_rank,
                "top_file": top5[0].get("file") if top5 else None,
                "assembled_count": len(assembled["chunks"]),
            })
    finally:
        retriever._bm25_corpus.pop(bench_collection, None)
        retriever._bm25_payloads.pop(bench_collection, None)
        retriever._bm25_model.pop(bench_collection, None)
        retriever._bm25_state.pop(bench_collection, None)

    n_queries = len(SYNTHETIC_QUERIES)
    return {
        "ok": True,
        "queries_total": n_queries,
        "recall_at_1": round(hits_at_1 / n_queries, 4) if n_queries else 0.0,
        "recall_at_3": round(hits_at_3 / n_queries, 4) if n_queries else 0.0,
        "recall_at_5": round(hits_at_5 / n_queries, 4) if n_queries else 0.0,
        "mrr": round(statistics.mean(reciprocal_ranks), 4) if reciprocal_ranks else 0.0,
        "chunk_stats": chunk_stats,
        "cases": case_details,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 3. ASR Script & Voice Backend Readiness
# ---------------------------------------------------------------------------

def _dist_version(dist_name: str) -> str | None:
    try:
        return pkg_version(dist_name)
    except PackageNotFoundError:
        return None


def bench_asr_readiness() -> dict[str, Any]:
    """Check `scripts/bench_asr.py` and local ASR/TTS backend readiness without loading torch."""
    from media import asr, tts, vosk_engine

    t0 = time.perf_counter()
    script_path = ROOT / "scripts" / "bench_asr.py"
    script_exists = script_path.is_file()
    syntax_ok = False
    commands_count = 0
    whisper_configs_count = 0

    if script_exists:
        try:
            source = script_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(script_path))
            syntax_ok = True
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and isinstance(node.value, (ast.List, ast.Tuple)):
                            if target.id == "COMMANDS":
                                commands_count = len(node.value.elts)
                            elif target.id == "WHISPER_CONFIGS":
                                whisper_configs_count = len(node.value.elts)
        except SyntaxError:
            syntax_ok = False

    # 1. faster-whisper
    fw_spec = find_spec("faster_whisper") is not None
    fw_loadable, fw_error = asr.whisper_loadable() if fw_spec else (False, "faster-whisper not installed")

    # 2. vosk
    vosk_st = vosk_engine.status()

    # 3. kokoro-onnx
    kokoro_spec = find_spec("kokoro_onnx") is not None
    kokoro_loadable = tts._kokoro.installed() if kokoro_spec else False
    kokoro_files = tts._kokoro.files_present()

    backends = {
        "faster-whisper": {
            "installed": fw_spec,
            "version": _dist_version("faster-whisper"),
            "native_loadable": fw_loadable,
            "ready": fw_spec and fw_loadable,
            "default_model": asr.WHISPER_MODEL,
            "error": fw_error,
        },
        "vosk": {
            "installed": bool(vosk_st.get("package_installed")),
            "version": vosk_st.get("version"),
            "model_present": vosk_st.get("model_path") is not None,
            "model_path": vosk_st.get("model_path"),
            "ready": bool(vosk_st.get("available")),
        },
        "kokoro-onnx": {
            "installed": kokoro_spec,
            "version": _dist_version("kokoro-onnx"),
            "native_loadable": kokoro_loadable,
            "model_files_present": kokoro_files,
            "model_dir": str(tts.model_dir()),
            "ready": kokoro_spec and kokoro_loadable and kokoro_files,
            "error": tts._kokoro.error if not kokoro_loadable else "",
        },
    }

    return {
        "ok": script_exists and syntax_ok,
        "script_path": str(script_path),
        "script_available": script_exists and syntax_ok,
        "commands_count": commands_count,
        "whisper_configs_count": whisper_configs_count,
        "backends": backends,
        "any_asr_ready": backends["faster-whisper"]["ready"] or backends["vosk"]["ready"],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 4. Live Service Probes (`--live`)
# ---------------------------------------------------------------------------

def _probe_json(url: str, timeout: float = 1.5) -> tuple[bool, int | None, Any, float]:
    import httpx

    t0 = time.perf_counter()
    try:
        resp = httpx.get(url, timeout=timeout)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if resp.status_code != 200:
            return False, resp.status_code, None, ms
        try:
            body = resp.json()
        except Exception:
            body = resp.text[:200]
        return True, 200, body, ms
    except Exception as exc:
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return False, None, str(exc)[:160], ms


def bench_live() -> dict[str, Any]:
    """Probe live Qdrant, Ollama embedder, Orchestrator, and Voice/ASR endpoints."""
    t0 = time.perf_counter()
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333").rstrip("/")
    orch_url = os.getenv("ORCHESTRATOR_URL", "http://localhost:8000").rstrip("/")
    voice_url = os.getenv("VOICE_SERVICE_URL", "http://localhost:8008").rstrip("/")
    embed_url = os.getenv("EMBED_URL", "http://localhost:11434/api/embeddings")
    parsed = urlparse(embed_url)
    ollama_url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else "http://localhost:11434"

    q_ok, q_code, _, q_ms = _probe_json(f"{qdrant_url}/healthz")
    collections_info: dict[str, int | None] = {}
    if q_ok:
        for coll in (
            os.getenv("QDRANT_COLLECTION", "obsidian_vault"),
            os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge"),
            os.getenv("WIJERCO_AGENTS_COLLECTION", "wijerco_agents"),
        ):
            c_ok, _, c_body, _ = _probe_json(f"{qdrant_url}/collections/{coll}")
            if c_ok and isinstance(c_body, dict) and isinstance(c_body.get("result"), dict):
                collections_info[coll] = int(c_body["result"].get("points_count") or 0)
            else:
                collections_info[coll] = None

    o_ok, o_code, o_body, o_ms = _probe_json(f"{ollama_url}/api/tags")
    ollama_models: list[str] = []
    if o_ok and isinstance(o_body, dict) and isinstance(o_body.get("models"), list):
        ollama_models = [str(m.get("name", "")) for m in o_body["models"] if isinstance(m, dict)]
    else:
        o_ok = False

    orch_ok, orch_code, _, orch_ms = _probe_json(f"{orch_url}/health")
    voice_ok, voice_code, _, voice_ms = _probe_json(f"{voice_url}/health")

    return {
        "qdrant": {
            "url": qdrant_url,
            "reachable": q_ok,
            "status_code": q_code,
            "latency_ms": q_ms,
            "collections": collections_info,
        },
        "ollama": {
            "url": ollama_url,
            "reachable": o_ok,
            "status_code": o_code,
            "latency_ms": o_ms,
            "models_count": len(ollama_models),
            "embed_model_present": any("nomic-embed" in m for m in ollama_models),
        },
        "orchestrator": {
            "url": orch_url,
            "reachable": orch_ok,
            "status_code": orch_code,
            "latency_ms": orch_ms,
        },
        "voice_service": {
            "url": voice_url,
            "reachable": voice_ok,
            "status_code": voice_code,
            "latency_ms": voice_ms,
        },
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# Runner & Formatting
# ---------------------------------------------------------------------------

def run_benchmarks(*, live: bool = False, labels_path: Path | None = None) -> dict[str, Any]:
    """Execute the ecosystem benchmark suite and return a structured report."""
    t0 = time.perf_counter()
    router_res = bench_router(labels_path=labels_path)
    retrieval_res = bench_retrieval()
    asr_res = bench_asr_readiness()
    live_res = bench_live() if live else None

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "live" if live else "offline",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "router_accuracy": router_res["accuracy"],
        "retrieval_recall_at_5": retrieval_res["recall_at_5"],
        "retrieval_mrr": retrieval_res["mrr"],
        "asr_script_ready": asr_res["script_available"],
        "router": router_res,
        "retrieval": retrieval_res,
        "asr": asr_res,
        "live": live_res,
    }


def format_report(report: dict[str, Any]) -> str:
    """Render a crisp ASCII summary table for terminal output."""
    r = report["router"]
    ret = report["retrieval"]
    cs = ret["chunk_stats"]
    asr_r = report["asr"]

    lines = [
        "=" * 76,
        f"APEX / WIJERCO ECOSYSTEM BENCHMARK  (mode={report['mode']}, {report['elapsed_ms']:.0f} ms)",
        "=" * 76,
        "",
        f"[1] Router Calibration ({r['correct']}/{r['total']} on data/router_labels.jsonl)",
        f"    Overall Accuracy : {r['accuracy'] * 100:6.2f}%   "
        f"(Macro P={r.get('macro_precision', 0) * 100:.1f}%  "
        f"R={r.get('macro_recall', 0) * 100:.1f}%  "
        f"F1={r.get('macro_f1', 0) * 100:.1f}%)",
        "    Class            Support   Prec     Recall   F1",
        "    " + "-" * 52,
    ]
    for cls_name, stats in r.get("per_class", {}).items():
        if stats["support"] == 0 and stats["predicted"] == 0:
            continue
        lines.append(
            f"    {cls_name:<16} {stats['support']:>7}   "
            f"{stats['precision'] * 100:5.1f}%   "
            f"{stats['recall'] * 100:5.1f}%   "
            f"{stats['f1'] * 100:5.1f}%"
        )
    if r.get("misclassified"):
        lines.append(f"    Misclassified ({len(r['misclassified'])}):")
        for m in r["misclassified"]:
            q_short = m["query"][:52] + ("..." if len(m["query"]) > 52 else "")
            lines.append(f"      - [{m['truth']} -> {m['predicted']}] {q_short}")

    lines += [
        "",
        f"[2] Hybrid Retrieval & Section Chunker ({ret['queries_total']} synthetic queries, {cs['documents']} docs)",
        f"    Recall@1 : {ret['recall_at_1'] * 100:6.2f}%   "
        f"Recall@3 : {ret['recall_at_3'] * 100:6.2f}%   "
        f"Recall@5 : {ret['recall_at_5'] * 100:6.2f}%   "
        f"MRR : {ret['mrr']:.4f}",
        f"    Chunks   : {cs['indexable_chunks']} indexable "
        f"({cs['divider_chunks_filtered']} dividers filtered), "
        f"words min={cs['min_words']} median={cs['median_words']} "
        f"mean={cs['mean_words']} max={cs['max_words']}",
        f"    Structure: {cs['tables_preserved']} table chunks preserved, "
        f"{cs['code_blocks_preserved']} code-block chunks preserved",
        "",
        f"[3] ASR Benchmark & Voice Stack Readiness",
        f"    scripts/bench_asr.py : {'READY' if asr_r['script_available'] else 'MISSING'} "
        f"({asr_r['commands_count']} commands, {asr_r['whisper_configs_count']} Whisper configs)",
    ]
    for bname, binfo in asr_r["backends"].items():
        ver = binfo.get("version") or "-"
        inst = "installed" if binfo["installed"] else "missing"
        state = "READY" if binfo["ready"] else ("PKG_ONLY (no model files)" if binfo["installed"] else "NOT_INSTALLED")
        lines.append(f"    {bname:<16} : {state:<26} (pkg={inst}, v={ver})")

    if report.get("live"):
        lv = report["live"]
        lines += [
            "",
            "[4] Live Service Probes",
            f"    Qdrant        : {'UP' if lv['qdrant']['reachable'] else 'DOWN':<4} "
            f"({lv['qdrant']['latency_ms']} ms) collections={lv['qdrant']['collections']}",
            f"    Ollama        : {'UP' if lv['ollama']['reachable'] else 'DOWN':<4} "
            f"({lv['ollama']['latency_ms']} ms) models={lv['ollama']['models_count']} "
            f"nomic={lv['ollama']['embed_model_present']}",
            f"    Orchestrator  : {'UP' if lv['orchestrator']['reachable'] else 'DOWN':<4} "
            f"({lv['orchestrator']['latency_ms']} ms)",
            f"    Voice Service : {'UP' if lv['voice_service']['reachable'] else 'DOWN':<4} "
            f"({lv['voice_service']['latency_ms']} ms)",
        ]

    lines.append("=" * 76)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Unified offline/live benchmark harness for Router, Hybrid RAG, and ASR readiness."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--offline",
        action="store_true",
        help="Run deterministic offline benchmarks with zero network/Qdrant/Ollama required (default).",
    )
    mode.add_argument(
        "--live",
        action="store_true",
        help="Run offline benchmarks plus live probes against Qdrant, Ollama, Orchestrator, and Voice Service.",
    )
    parser.add_argument(
        "--out",
        type=str,
        default="",
        help="Optional path to write full JSON benchmark report.",
    )
    args = parser.parse_args(argv)

    report = run_benchmarks(live=bool(args.live))
    print(format_report(report))

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nWrote JSON benchmark report to {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
