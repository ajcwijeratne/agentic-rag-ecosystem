"""Knowledge Base overview, source freshness, reindex trigger, Memory overview, and Traces routes."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from common.rbac import require_role
from common.security import audit_log
from .vault import SEED_KB_SOURCES, _dash

router = APIRouter(tags=["dashboard"])

KB_QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
KB_INDEXER_URL = os.getenv("INDEXER_URL", "http://localhost:8005")
_KB_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
KB_RUNS_PATH = Path(os.getenv("KB_RUNS_PATH", str(_KB_DATA_DIR / "kb_index_runs.jsonl")))
KB_MISS_LOG = Path(os.getenv("KB_MISS_LOG", str(_KB_DATA_DIR / "kb_misses.jsonl")))
KB_QUALITY_PATH = Path(os.getenv("KB_QUALITY_PATH", str(_KB_DATA_DIR / "kb_quality.json")))
KB_FRESH_DAYS = int(os.getenv("KB_FRESH_DAYS", "30"))
KB_STALE_DAYS = int(os.getenv("KB_STALE_DAYS", "90"))
KB_CACHE_TTL = int(os.getenv("KB_CACHE_TTL", "300"))

KB_COLLECTIONS = [
    (os.getenv("QDRANT_COLLECTION", "obsidian_vault"), "Obsidian vault"),
    (os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge"), "WijerCo"),
    (os.getenv("UPLOADS_COLLECTION", "uploaded_docs"), "Uploaded documents"),
]

_kb_cache: dict[str, Any] = {"ts": 0.0, "data": None, "files": {}}
_KB_RECALL_OPTIONAL = {"agents"}


class KBReindexRequest(BaseModel):
    target: str = "wijerco"   # "vault" | "wijerco"


async def _kb_scroll_files(client: httpx.AsyncClient, collection: str) -> dict[str, dict[str, Any]]:
    """Map file -> {chunks, newest} for one collection via payload-only scroll."""
    qdrant_url = _dash().KB_QDRANT_URL
    files: dict[str, dict[str, Any]] = {}
    offset = None
    while True:
        body: dict[str, Any] = {
            "limit": 512,
            "with_payload": ["file", "modified_at"],
            "with_vector": False,
        }
        if offset is not None:
            body["offset"] = offset
        resp = await client.post(
            f"{qdrant_url}/collections/{collection}/points/scroll", json=body, timeout=20.0
        )
        if resp.status_code != 200:
            return files
        data = resp.json().get("result", {}) or {}
        for pt in data.get("points", []):
            pl = pt.get("payload", {}) or {}
            f = pl.get("file") or "(unknown)"
            m = pl.get("modified_at") or ""
            rec = files.setdefault(f, {"chunks": 0, "newest": ""})
            rec["chunks"] += 1
            if m > rec["newest"]:
                rec["newest"] = m
        offset = data.get("next_page_offset")
        if offset is None:
            return files


def _kb_freshness(newest_iso: str) -> tuple[str, str, int | None]:
    """(label, status_class, age_days) from the newest file modification."""
    d = _dash()
    if not newest_iso:
        return ("Unknown", "st-mute", None)
    try:
        newest = datetime.fromisoformat(newest_iso.replace("Z", "+00:00"))
        age = (datetime.now(newest.tzinfo) - newest).days
    except Exception:
        return ("Unknown", "st-mute", None)
    if age <= d.KB_FRESH_DAYS:
        return ("Current", "st-good", age)
    if age <= d.KB_STALE_DAYS:
        return (f"Stale · {age}d", "st-warn", age)
    return (f"Gap · {age}d since update", "st-fail", age)


def _kb_last_runs() -> dict[str, dict[str, Any]]:
    """Last index-run record per collection, written by rag/indexer.py."""
    runs: dict[str, dict[str, Any]] = {}
    try:
        for line in _dash().KB_RUNS_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("collection"):
                runs[rec["collection"]] = rec
    except Exception:
        pass
    return runs


def _kb_top_folder(path: str) -> str:
    norm = path.replace("\\", "/")
    return norm.split("/", 1)[0] if "/" in norm else "(root)"


def _kb_fmt_dt(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%d %b %Y, %H:%M")
    except Exception:
        return iso or "—"


async def _kb_snapshot() -> dict[str, Any] | None:
    """Live corpus snapshot from Qdrant. None when Qdrant is unreachable."""
    d = _dash()
    if _kb_cache["data"] is not None and time.monotonic() - _kb_cache["ts"] < d.KB_CACHE_TTL:
        return _kb_cache["data"]
    runs = _kb_last_runs()
    collections: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    files_by_coll: dict[str, dict[str, dict[str, Any]]] = {}
    total_docs = total_chunks = 0
    reachable = False
    try:
        async with httpx.AsyncClient() as client:
            for coll, label in d.KB_COLLECTIONS:
                try:
                    resp = await client.post(
                        f"{d.KB_QDRANT_URL}/collections/{coll}/points/count",
                        json={"exact": True},
                        timeout=10.0,
                    )
                except httpx.HTTPError:
                    return None
                if resp.status_code != 200:
                    continue
                reachable = True
                count = int((resp.json().get("result", {}) or {}).get("count", 0) or 0)
                files = await _kb_scroll_files(client, coll)
                files_by_coll[coll] = files
                run = runs.get(coll, {})
                collections.append({
                    "collection": coll,
                    "label": label,
                    "docs": len(files),
                    "chunks": count,
                    "last_indexed": run.get("ts", ""),
                    "last_indexed_label": _kb_fmt_dt(run["ts"]) if run.get("ts") else "No run recorded",
                })
                total_docs += len(files)
                total_chunks += count
                groups: dict[str, dict[str, Any]] = {}
                for f, rec in files.items():
                    g = groups.setdefault(_kb_top_folder(f), {"docs": 0, "chunks": 0, "newest": ""})
                    g["docs"] += 1
                    g["chunks"] += rec["chunks"]
                    if rec["newest"] > g["newest"]:
                        g["newest"] = rec["newest"]
                for name, g in sorted(groups.items()):
                    fresh, st, age = _kb_freshness(g["newest"])
                    sources.append({
                        "name": name,
                        "collection": coll,
                        "collection_label": label,
                        "docs": g["docs"],
                        "chunks": g["chunks"],
                        "newest": g["newest"],
                        "fresh": fresh,
                        "st": st,
                        "age_days": age,
                    })
    except Exception:
        return None
    if not reachable:
        return None
    latest = max((r.get("ts", "") for r in runs.values()), default="")
    snap = {
        "stats": {
            "docs": total_docs,
            "chunks": total_chunks,
            "updated": _kb_fmt_dt(latest) if latest else "No run recorded",
        },
        "collections": collections,
        "sources": sources,
        "demo": False,
    }
    _kb_cache.update(ts=time.monotonic(), data=snap, files=files_by_coll)
    return snap


@router.get("/kb/overview")
async def kb_overview() -> dict[str, Any]:
    snap = await _dash()._kb_snapshot()
    if snap:
        return snap
    sources = [
        dict(s, docs=None, collection="demo", collection_label="Demo") for s in SEED_KB_SOURCES
    ]
    chunks = sum(int(s.get("chunks", 0) or 0) for s in sources)
    return {
        "stats": {"docs": len(sources), "chunks": chunks, "updated": "Demo data"},
        "collections": [],
        "sources": sources,
        "demo": True,
    }


@router.get("/kb/source/{name}")
async def kb_source(name: str, collection: str = "") -> dict[str, Any]:
    snap = await _dash()._kb_snapshot()
    if not snap:
        raise HTTPException(status_code=503, detail="Qdrant unreachable; no live corpus to inspect")
    out: list[dict[str, Any]] = []
    for coll, files in (_kb_cache.get("files") or {}).items():
        if collection and coll != collection:
            continue
        for f, rec in files.items():
            if _kb_top_folder(f) == name:
                fresh, st, _age = _kb_freshness(rec["newest"])
                out.append({
                    "file": f,
                    "collection": coll,
                    "chunks": rec["chunks"],
                    "modified": rec["newest"],
                    "modified_label": _kb_fmt_dt(rec["newest"]),
                    "fresh": fresh,
                    "st": st,
                })
    out.sort(key=lambda r: r["modified"] or "", reverse=True)
    return {"name": name, "files": out, "count": len(out)}


@router.post("/kb/reindex", dependencies=[Depends(require_role("operator"))])
async def kb_reindex(req: KBReindexRequest) -> dict[str, Any]:
    if req.target not in ("vault", "wijerco"):
        raise HTTPException(status_code=400, detail="target must be 'vault' or 'wijerco'")
    path = "/index/wijerco" if req.target == "wijerco" else "/index"
    indexer_url = _dash().KB_INDEXER_URL
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"{indexer_url}{path}", json={}, timeout=900.0)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Indexer service unreachable at {indexer_url}: {exc}"
        )
    _kb_cache["data"] = None
    audit_log("kb_reindex", {"target": req.target})
    return resp.json()


@router.get("/kb/quality")
async def kb_quality() -> dict[str, Any]:
    try:
        return json.loads(_dash().KB_QUALITY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"status": "never_run", "recall_at_5": None, "cases": []}


async def _kb_collection_exists(name: str) -> bool:
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(f"{_dash().KB_QDRANT_URL}/collections/{name}", timeout=5.0)
        return r.status_code == 200
    except Exception:
        return False


@router.post("/kb/quality/run", dependencies=[Depends(require_role("operator"))])
async def kb_quality_run() -> dict[str, Any]:
    from harness.recall_set import RECALL_CASES
    from rag.retriever import search as rag_search

    d = _dash()
    colls = {
        "knowledge": os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge"),
        "agents": os.getenv("WIJERCO_AGENTS_COLLECTION", "wijerco_agents"),
    }
    present = {
        k: await d._kb_collection_exists(v) for k, v in colls.items() if k in _KB_RECALL_OPTIONAL
    }
    coll = colls["knowledge"]
    cases: list[dict[str, Any]] = []
    hits = 0
    skipped = 0
    for case in RECALL_CASES:
        kind = getattr(case, "collection", "knowledge") or "knowledge"
        case_coll = colls.get(kind, coll)
        if kind in _KB_RECALL_OPTIONAL and not present.get(kind):
            skipped += 1
            cases.append({
                "query": case.query,
                "expected": case.expected_files,
                "collection": case_coll,
                "pass": None,
                "skipped": True,
                "reason": f"{case_coll} is not built; nothing reads it yet",
                "retrieved": [],
            })
            continue
        try:
            results = await rag_search(case.query, top_k=5, collection=case_coll)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Retrieval failed: {exc}")
        got: list[str] = []
        for r in results:
            f = r.get("file")
            if f and f not in got:
                got.append(f)
        ok = any(f in got for f in case.expected_files)
        hits += 1 if ok else 0
        cases.append({
            "query": case.query,
            "expected": case.expected_files,
            "collection": case_coll,
            "pass": ok,
            "retrieved": got,
        })
    evaluated = len(RECALL_CASES) - skipped
    out = {
        "status": "ok",
        "ts": datetime.now().astimezone().isoformat(),
        "ts_label": datetime.now().astimezone().strftime("%d %b %Y, %H:%M"),
        "collection": coll,
        "recall_at_5": round(hits / evaluated, 2) if evaluated else None,
        "cases_total": len(RECALL_CASES),
        "cases_evaluated": evaluated,
        "cases_skipped": skipped,
        "cases_passed": hits,
        "cases": cases,
    }
    try:
        qpath = d.KB_QUALITY_PATH
        qpath.parent.mkdir(parents=True, exist_ok=True)
        qpath.write_text(json.dumps(out, indent=2), encoding="utf-8")
    except Exception:
        pass
    audit_log("kb_quality_run", {"recall_at_5": out["recall_at_5"]})
    return out


@router.get("/kb/misses")
async def kb_misses(limit: int = 20) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    try:
        for line in _dash().KB_MISS_LOG.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                items.append(json.loads(line))
            except Exception:
                continue
    except Exception:
        pass
    items.reverse()
    for it in items:
        it["ts_label"] = _kb_fmt_dt(it.get("ts", ""))
    return {"items": items, "count": len(items)}


@router.get("/memory/overview")
async def memory_overview() -> dict[str, Any]:
    items = _dash()._load_items("Memory")
    if not items:
        return {"groups": []}
    order: list[str] = []
    groups: dict[str, list[str]] = {}
    for it in items:
        g = it.get("g", "Other")
        if g not in groups:
            groups[g] = []
            order.append(g)
        if it.get("item"):
            groups[g].append(it["item"])
    return {"groups": [{"g": g, "items": groups[g]} for g in order]}


@router.get("/trace/recent")
async def trace_recent(limit: int = 20) -> dict[str, Any]:
    """Recent requests from the real trace store, newest first."""
    from ..trace import read_traces

    rows = []
    for t in read_traces(max(1, min(limit, 200))):
        conf = t.get("final_confidence")
        rows.append({
            "q": t.get("query", ""),
            "dept": t.get("department") or t.get("task_type") or t.get("backend") or "",
            "model": t.get("model_label") or t.get("model_key") or t.get("model_name") or "",
            "conf": round(conf * 100) if isinstance(conf, (int, float)) else None,
            "sources": t.get("source_count"),
            "ms": round(t.get("total_latency_ms") or 0),
            "cost": t.get("cost_usd"),
            "ts": t.get("ts") or t.get("timestamp"),
        })
    return {"items": rows}
