"""Operations, evals, traces, quality, media/assets, publications, harness, n8n, reports, and webhook routes."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from common.rbac import require_role, role_for_request
from common.security import require_admin
from ..state import AgentState

router = APIRouter()

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_BENCH_LATEST_PATH = _REPO_ROOT / "logs" / "bench_latest.json"
BENCH_LATEST_PATH = Path(os.getenv("BENCH_LATEST_PATH", str(_DEFAULT_BENCH_LATEST_PATH)))


def _resolve_bench_latest_path() -> Path:
    if BENCH_LATEST_PATH != _DEFAULT_BENCH_LATEST_PATH:
        return Path(BENCH_LATEST_PATH)
    env = os.getenv("BENCH_LATEST_PATH", "").strip()
    return Path(env) if env else Path(BENCH_LATEST_PATH)


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _main():
    from .. import main as _m

    return _m


class RestoreRequest(BaseModel):
    path: str = Field(..., min_length=1)
    dry_run: bool = True


class ReleaseSnapshotRequest(BaseModel):
    note: str = ""


class ReleaseRollbackRequest(BaseModel):
    path: str = Field(..., min_length=1)
    dry_run: bool = True


class WebhookPayload(BaseModel):
    event: str
    data: dict[str, Any] = {}


class EvalRunRequest(BaseModel):
    suite: str = "routing"                 # routing | answer_quality | all
    live: bool = False                     # live answer evals call models
    departments: list[str] | None = None
    limit: int | None = None
    max_tier: int = 1


class EvalCaseStateRequest(BaseModel):
    status: str | None = None              # new | triaged | fixed | verified
    note: str | None = None


class IngestRequest(BaseModel):
    path: str = Field(..., min_length=1, description="local path under a media root, or a URL")
    project: str | None = None
    rights: str = "unknown"
    source: str | None = None
    language: str | None = None


class AssetPatch(BaseModel):
    rights: str | None = None
    status: str | None = None
    project: str | None = None
    tags: list[str] | None = None
    dimensions: str | None = None
    duration: float | None = None


class AssetCollectionCreate(BaseModel):
    name: str = Field(..., min_length=1)
    project: str | None = None
    purpose: str | None = None
    status: str = "draft"
    meta: dict[str, Any] = Field(default_factory=dict)


class AssetCollectionPatch(BaseModel):
    name: str | None = None
    project: str | None = None
    purpose: str | None = None
    status: str | None = None
    meta: dict[str, Any] | None = None


class AssetCollectionAdd(BaseModel):
    asset_id: str
    role: str = "reference"


class MediaSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    modalities: list[str] | None = None       # subset of text|transcript|visual
    filters: dict[str, Any] | None = None     # project|rights|status|type
    top_k: int = 5


class MediaToolPatch(BaseModel):
    enabled: bool
    notes: str | None = None


class MediaGenerateRequest(BaseModel):
    capability: str
    brief: dict[str, Any] = Field(default_factory=dict)
    production_id: str | None = None
    tool: str | None = None
    source_assets: list[str] = Field(default_factory=list)
    rights: str = "unknown"
    meta: dict[str, Any] = Field(default_factory=dict)


class PublicationConfirmRequest(BaseModel):
    url: str = Field(..., min_length=1)
    actor: str = "operator"
    external_id: str | None = None
    note: str = ""


class HarnessRunRequest(BaseModel):
    departments: list[str] | None = None


class BenchmarkRunRequest(BaseModel):
    live: bool = False


class N8nCallRequest(BaseModel):
    name: str
    arguments: dict = Field(default_factory=dict)


@router.get("/ops/me")
async def ops_me(request: Request):
    return {"role": role_for_request(request)}


@router.get("/ops/status", dependencies=[Depends(require_role("viewer"))])
async def ops_status():
    return _main().deployment_store.status()


@router.post("/ops/migrate", dependencies=[Depends(require_role("admin"))])
async def ops_migrate():
    return _main().deployment_store.migrate()


@router.post("/ops/backup", dependencies=[Depends(require_role("admin"))])
async def ops_backup():
    return _main().deployment_store.backup_database()


@router.post("/ops/restore", dependencies=[Depends(require_role("admin"))])
async def ops_restore(req: RestoreRequest):
    try:
        return _main().deployment_store.restore_database(req.path, dry_run=req.dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/ops/backups", dependencies=[Depends(require_role("operator"))])
async def ops_backups(limit: int = 20):
    return {"items": _main().deployment_store.list_backups(limit=limit)}


@router.get("/ops/releases", dependencies=[Depends(require_role("viewer"))])
async def ops_releases():
    return _main().deployment_store.releases()


@router.post("/ops/releases/snapshot", dependencies=[Depends(require_role("admin"))])
async def ops_release_snapshot(req: ReleaseSnapshotRequest):
    return _main().deployment_store.snapshot_release(note=req.note)


@router.post("/ops/releases/rollback", dependencies=[Depends(require_role("admin"))])
async def ops_release_rollback(req: ReleaseRollbackRequest):
    try:
        return _main().deployment_store.rollback_release(req.path, dry_run=req.dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/ops/monitoring", dependencies=[Depends(require_role("operator"))])
async def ops_monitoring():
    return _main().deployment_store.monitoring_summary()


@router.get("/ops/rehearsal", dependencies=[Depends(require_role("operator"))])
async def ops_rehearsal():
    return _main().deployment_store.operational_rehearsal()


@router.get("/ops/routing-eval", dependencies=[Depends(require_role("operator"))])
async def ops_routing_eval():
    from orchestrator import router_eval

    return router_eval.evaluate()


@router.get("/ops/monthly-review", dependencies=[Depends(require_role("operator"))])
async def ops_monthly_review():
    from orchestrator import review

    return review.run_monthly_review()


@router.get("/ops/benchmark/latest", dependencies=[Depends(require_role("operator"))])
async def ops_benchmark_latest() -> dict[str, Any]:
    path = _resolve_bench_latest_path()
    if not path.is_file():
        return {"ok": True, "report": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": True, "report": None}
    return {"ok": True, "report": data if isinstance(data, dict) else None}


@router.post("/ops/benchmark", dependencies=[Depends(require_role("operator"))])
async def ops_benchmark_run(
    body: BenchmarkRunRequest | None = Body(default=None),
) -> dict[str, Any]:
    from scripts import bench_ecosystem

    req = body or BenchmarkRunRequest()
    report = await asyncio.to_thread(bench_ecosystem.run_benchmarks, live=bool(req.live))
    target = _resolve_bench_latest_path()
    await asyncio.to_thread(_atomic_write_json, target, report)
    try:
        from .. import event_bus

        event_bus.publish("benchmark", report)
    except Exception:
        pass
    return {"ok": True, "report": report}


@router.get("/traces")
async def get_traces(limit: int = 50):
    """Recent per-request traces (route, agents, latency, fallbacks, confidence)."""
    from ..trace import read_traces

    return {"traces": read_traces(limit)}


@router.get("/routing-decisions")
async def get_routing_decisions(limit: int = 200):
    """Recent routing decisions, for tuning the classifier thresholds."""
    from ..decision_log import read_decisions

    return {"decisions": read_decisions(limit)}


@router.get("/quality/overview")
async def quality_overview(trace_limit: int = 200, eval_limit: int = 10):
    """Phase 1 quality cockpit: traces, eval history, and next actions."""
    from ..quality import overview

    return overview(trace_limit=trace_limit, eval_limit=eval_limit)


@router.post("/evals/run", dependencies=[Depends(require_admin)])
async def run_evals(req: EvalRunRequest):
    """Run a persisted eval suite."""
    from ..eval_runner import run_eval

    return await run_eval(
        suite=req.suite,
        live=req.live,
        departments=req.departments,
        limit=req.limit,
        max_tier=req.max_tier,
    )


@router.get("/evals/runs")
async def eval_runs(limit: int = 20):
    from ..eval_store import list_runs

    return {"runs": list_runs(limit)}


@router.get("/evals/runs/{run_id}")
async def eval_run_detail(run_id: str):
    from ..eval_store import get_run

    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="eval run not found")
    return run


@router.get("/evals/cases")
async def eval_case_states(status: str | None = None, limit: int = 200):
    from ..eval_store import list_case_states

    return {"cases": list_case_states(status=status, limit=limit)}


@router.get("/evals/work-queue")
async def eval_work_queue(
    status: str | None = None, limit: int = 200, include_verified: bool = False
):
    from ..eval_store import list_case_work_items

    return {
        "items": list_case_work_items(
            status=status, limit=limit, include_verified=include_verified
        )
    }


@router.patch("/evals/cases/{suite}/{case_id}", dependencies=[Depends(require_admin)])
async def update_eval_case_state(suite: str, case_id: str, req: EvalCaseStateRequest):
    from ..eval_store import update_case_state

    try:
        return update_case_state(suite, case_id, status=req.status, note=req.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/evals/cases/{suite}/{case_id}/verify", dependencies=[Depends(require_admin)])
async def verify_eval_case(suite: str, case_id: str, live: bool = False, max_tier: int = 1):
    from ..eval_runner import verify_case

    try:
        return await verify_case(suite, case_id, live=live, max_tier=max_tier)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/assets")
async def list_assets(
    type: str | None = None,
    project: str | None = None,
    status: str | None = None,
    rights: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    limit: int = 200,
):
    """Filter the asset registry. `q` is free text over tags and transcript text."""
    reg = _main().media_registry
    items = reg.list_assets(
        type_=type,
        project=project,
        status=status,
        rights=rights,
        tag=tag,
        q=q,
        limit=limit,
    )
    return {"items": items, "stats": reg.stats()}


@router.get("/assets/{asset_id}")
async def get_asset(asset_id: str):
    asset = _main().media_registry.get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="asset not found")
    return asset


@router.get("/assets/{asset_id}/moments")
async def list_asset_moments(
    asset_id: str, kind: str | None = None, q: str | None = None, limit: int = 500
):
    reg = _main().media_registry
    if not reg.get_asset(asset_id, with_relations=False):
        raise HTTPException(status_code=404, detail="asset not found")
    return {"items": reg.list_moments(asset_id, kind=kind, q=q, limit=limit)}


@router.post("/assets/ingest", dependencies=[Depends(require_admin)])
async def ingest_asset(req: IngestRequest, background: BackgroundTasks):
    """Register an asset and run its ingestion worker in the background."""
    ing = _main().media_ingest
    try:
        asset_type = ing.detect_type(req.path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    background.add_task(
        ing.ingest,
        req.path,
        project=req.project,
        rights=req.rights,
        source=req.source,
        language=req.language,
    )
    return {"status": "ingesting", "type": asset_type, "path": req.path}


@router.patch("/assets/{asset_id}", dependencies=[Depends(require_admin)])
async def patch_asset(asset_id: str, patch: AssetPatch):
    reg = _main().media_registry
    if not reg.get_asset(asset_id):
        raise HTTPException(status_code=404, detail="asset not found")
    fields = {k: v for k, v in patch.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="no fields to update")
    try:
        reg.update_asset(asset_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return reg.get_asset(asset_id)


@router.delete("/assets/{asset_id}", dependencies=[Depends(require_admin)])
async def delete_asset(asset_id: str, hard: bool = False):
    reg = _main().media_registry
    if not reg.get_asset(asset_id):
        raise HTTPException(status_code=404, detail="asset not found")
    reg.delete_asset(asset_id, hard=hard)
    return {"status": "deleted", "hard": hard, "asset_id": asset_id}


@router.get("/asset-collections")
async def list_asset_collections(
    project: str | None = None, status: str | None = None, limit: int = 200
):
    return {
        "items": _main().media_registry.list_collections(
            project=project, status=status, limit=limit
        )
    }


@router.post("/asset-collections", dependencies=[Depends(require_admin)])
async def create_asset_collection(req: AssetCollectionCreate):
    reg = _main().media_registry
    try:
        cid = reg.create_collection(
            req.name,
            project=req.project,
            purpose=req.purpose,
            status=req.status,
            meta=req.meta,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return reg.get_collection(cid)


@router.get("/asset-collections/{collection_id}")
async def get_asset_collection(collection_id: str):
    collection = _main().media_registry.get_collection(collection_id)
    if not collection:
        raise HTTPException(status_code=404, detail="collection not found")
    return collection


@router.patch("/asset-collections/{collection_id}", dependencies=[Depends(require_admin)])
async def patch_asset_collection(collection_id: str, patch: AssetCollectionPatch):
    reg = _main().media_registry
    fields = {k: v for k, v in patch.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="no fields to update")
    try:
        ok = reg.update_collection(collection_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="collection not found")
    return reg.get_collection(collection_id)


@router.delete("/asset-collections/{collection_id}", dependencies=[Depends(require_admin)])
async def archive_asset_collection(collection_id: str):
    reg = _main().media_registry
    if not reg.archive_collection(collection_id):
        raise HTTPException(status_code=404, detail="collection not found")
    return reg.get_collection(collection_id)


@router.post("/asset-collections/{collection_id}/assets", dependencies=[Depends(require_admin)])
async def add_asset_to_collection(collection_id: str, req: AssetCollectionAdd):
    reg = _main().media_registry
    if not reg.add_to_collection(collection_id, req.asset_id, role=req.role):
        raise HTTPException(status_code=404, detail="collection or asset not found")
    return reg.get_collection(collection_id)


@router.delete(
    "/asset-collections/{collection_id}/assets/{asset_id}", dependencies=[Depends(require_admin)]
)
async def remove_asset_from_collection(collection_id: str, asset_id: str):
    reg = _main().media_registry
    if not reg.remove_from_collection(collection_id, asset_id):
        raise HTTPException(status_code=404, detail="asset is not in this collection")
    return reg.get_collection(collection_id)


@router.post("/media/search")
async def media_search_endpoint(req: MediaSearchRequest):
    """Search media assets across text, transcript, and visual indexes."""
    return await _main().media_search_fn(
        req.query,
        modalities=req.modalities,
        filters=req.filters,
        top_k=req.top_k,
    )


@router.get("/media/tools")
async def list_media_tools(capability: str | None = None, enabled_only: bool = False):
    """List local multimedia tools and their configured availability."""
    return {
        "items": _main().media_tools.list_tools(
            capability=capability, enabled_only=enabled_only
        )
    }


@router.patch("/media/tools/{tool_name}", dependencies=[Depends(require_admin)])
async def patch_media_tool(tool_name: str, patch: MediaToolPatch):
    tools = _main().media_tools
    ok = tools.set_tool_enabled(tool_name, patch.enabled, notes=patch.notes)
    if not ok:
        raise HTTPException(status_code=404, detail="media tool not found")
    return tools.get_tool(tool_name)


@router.post("/media/generate", dependencies=[Depends(require_admin)])
async def generate_media_endpoint(req: MediaGenerateRequest):
    """Run one local multimedia generation job."""
    try:
        return _main().generate_media(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/publications")
async def list_publications(
    production_id: str | None = None,
    channel: str | None = None,
    status: str | None = None,
    limit: int = 200,
):
    return {
        "items": _main().publication_store.list_publications(
            production_id=production_id, channel=channel, status=status, limit=limit
        )
    }


@router.get("/publications/{publication_id}")
async def get_publication(publication_id: str):
    publication = _main().publication_store.get_publication(publication_id)
    if not publication:
        raise HTTPException(status_code=404, detail="publication not found")
    return publication


@router.post("/publications/{publication_id}/confirm", dependencies=[Depends(require_admin)])
async def confirm_publication(publication_id: str, req: PublicationConfirmRequest):
    try:
        return _main().publication_service.confirm_publication(
            publication_id,
            url=req.url,
            actor=req.actor,
            external_id=req.external_id,
            note=req.note,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="publication not found")


@router.get("/reports/weekly")
async def get_weekly_report(week: str | None = None):
    """The latest weekly report, or a given week (YYYY-Www)."""
    from .. import weekly_report

    report = weekly_report.load(week) if week else weekly_report.latest()
    if not report:
        raise HTTPException(
            status_code=404,
            detail="No weekly report yet. The first one is built on Sunday evening.",
        )
    return {
        **report,
        "headline": weekly_report.headline(report),
        "text": weekly_report.render_text(report),
    }


@router.post("/reports/weekly/preview", dependencies=[Depends(require_admin)])
async def preview_weekly_report():
    """This week so far, built now. Not saved and not sent."""
    from .. import weekly_report

    report = weekly_report.build()
    return {
        **report,
        "headline": weekly_report.headline(report),
        "text": weekly_report.render_text(report),
    }


@router.post("/harness/run", dependencies=[Depends(require_admin)])
async def harness_run(req: HarnessRunRequest):
    """Run one self-harness optimization loop. Queues proposals for approval."""
    from harness.loop import run_loop

    return await run_loop(req.departments)


@router.get("/harness/proposals")
async def harness_proposals(status: str = "pending"):
    """List harness proposals (pending by default)."""
    from harness.store import list_proposals

    return list_proposals(None if status == "all" else status)


@router.post("/harness/proposals/{pid}/accept", dependencies=[Depends(require_admin)])
async def harness_accept(pid: str):
    """Approve a proposal: append the learned rule to the WijerCo file (with backup)."""
    from harness.store import accept_proposal

    result = accept_proposal(pid)
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.post("/harness/proposals/{pid}/reject", dependencies=[Depends(require_admin)])
async def harness_reject(pid: str):
    from harness.store import reject_proposal

    ok = reject_proposal(pid)
    if not ok:
        raise HTTPException(status_code=404, detail="proposal not found or already decided")
    return {"status": "rejected", "id": pid}


@router.get("/harness/history")
async def harness_history(limit: int = 20):
    from harness.store import list_iterations

    return list_iterations(limit)


@router.get("/n8n/health")
async def n8n_health():
    from ..n8n_client import health

    return await health()


@router.get("/n8n/tools")
async def n8n_tools():
    """List the workflows exposed by the n8n MCP Server Trigger."""
    from ..n8n_client import list_tools

    try:
        tools = await list_tools()
        return {"status": "ok", "count": len(tools), "tools": tools}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"n8n MCP error: {exc}")


@router.post("/n8n/call", dependencies=[Depends(require_admin)])
async def n8n_call(req: N8nCallRequest):
    """Trigger an n8n workflow-tool by name."""
    from ..n8n_client import call_tool

    try:
        return await call_tool(req.name, req.arguments)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"n8n MCP error: {exc}")


@router.post("/webhook")
async def n8n_webhook(payload: WebhookPayload, background_tasks: BackgroundTasks):
    """Receives events from n8n and runs the query pipeline in the background."""
    if payload.event == "query":
        query_text = payload.data.get("query", "")
        if query_text:
            background_tasks.add_task(_background_query, query_text)
            return {"status": "accepted", "event": payload.event}
    return {"status": "ignored", "event": payload.event}


async def _background_query(query: str) -> None:
    """Fire-and-forget query execution triggered by n8n webhook."""
    initial_state: AgentState = {
        "messages": [],
        "query": query,
        "routing": None,
        "context_chunks": [],
        "output_payload": {},
        "agents_used": [],
        "errors": [],
        "finished": False,
    }
    try:
        final_state = await _main().graph.ainvoke(initial_state)
        payload = final_state.get("output_payload", {})
        notifier_url = os.getenv("NOTIFIER_URL", "http://localhost:8004")
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{notifier_url}/notify",
                json={
                    "title": "Agentic RAG — Query Complete",
                    "body": payload.get("answer", "No answer generated"),
                    "tags": ["rag", "query"],
                },
                timeout=10.0,
            )
    except Exception as exc:
        print(f"[background_query] Error: {exc}")
