"""
FastAPI entry point and application bootstrap for the Agentic RAG Orchestrator.

Domain routers live under `orchestrator.api_routes`:
  - `health.py`: health/deep/qdrant, models/policy, optimize, prompt assistant, cost, agents
  - `query.py`: /query, /routing-test, /classify, /wijerco, /hybrid, and SSE streaming routes
  - `sessions.py`: /sessions/*, /memory/*, /upload*
  - `operating_routes.py`: /production/*, /governance/*, /operating/*
  - `ops.py`: /ops/*, /evals/*, /traces, /quality/*, /assets*, /media/*, /publications*,
              /reports/*, /harness/*, /n8n/*, /webhook

This module wires the FastAPI app, middleware, static PWA mount, startup checks,
and backwards-compatible module-level symbols used by unit tests and peer modules.
"""

from __future__ import annotations

import mimetypes as _mimetypes
from pathlib import Path as _Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse as _RedirectResponse
from fastapi.staticfiles import StaticFiles as _StaticFiles

load_dotenv()

from common.rbac import require_role, role_for_request
from common.security import bind_host, cors_kwargs, require_admin, require_api_key
from media import ingest as media_ingest
from media import registry as media_registry
from media import tool_registry as media_tools
from media.generate import generate_dict as generate_media
from publishers import service as publication_service
from publishers import store as publication_store
from rag.media_search import media_search as media_search_fn

from . import deployment as deployment_store
from . import governance as governance_store
from . import obsidian_projects as obsidian_projects_store
from . import operating as operating_store
from . import production as production_store
from . import production_media as production_media_store
from . import uploads as uploads_mod
from .api_routes import build_api_router
from .api_routes.health import (
    ImprovePromptRequest, OptimizeRequest, _orchestrator_dependencies, get_cost,
    get_model_policy, get_models, health, health_deep, health_qdrant, improve_prompt_endpoint,
    list_agents, optimize_model, reset_cost, usage_monthly, wijerco_roster,
)
from .api_routes.operating_routes import (
    GovernanceApproveRequest, ObsidianImportRequest, ObsidianPlanSyncRequest,
    OperatingPlanCreateRequest, OperatingPlanGenerateRequest, OperatingPlanPatchRequest,
    OperatingTaskCreateRequest, OperatingTaskPatchRequest, PlanCancelRequest,
    ProductionActionRequest, ProductionCreateRequest, ProductionGeneratePlanRequest,
    ProductionGenerateRequest, ProductionHandoffRequest, ProductionPublishRequest,
    ProductionTransitionRequest, ProjectMemoryRequest, advance_production, create_production,
    generate_for_production, generate_plan_for_production, get_production, governance_approvals,
    governance_approve, governance_pending, handoff_production, list_production,
    operating_activate_plan, operating_add_project_memory, operating_cancel_plan,
    operating_create_plan, operating_create_task, operating_daily_brief, operating_generate_plan,
    operating_get_plan, operating_import_obsidian, operating_next_action,
    operating_obsidian_status, operating_overview, operating_patch_plan, operating_patch_task,
    operating_plans, operating_project_memory, operating_sync_approvals,
    operating_sync_plan_obsidian, operating_sync_productions, operating_tasks, production_board,
    production_intelligence, production_preview, publish_production, run_production_action,
    transition_production,
)
from .api_routes.ops import (
    AssetCollectionAdd, AssetCollectionCreate, AssetCollectionPatch, AssetPatch,
    EvalCaseStateRequest, EvalRunRequest, HarnessRunRequest, IngestRequest, MediaGenerateRequest,
    MediaSearchRequest, MediaToolPatch, N8nCallRequest, PublicationConfirmRequest,
    ReleaseRollbackRequest, ReleaseSnapshotRequest, RestoreRequest, WebhookPayload,
    _background_query, add_asset_to_collection, archive_asset_collection, confirm_publication,
    create_asset_collection, delete_asset, eval_case_states, eval_run_detail, eval_runs,
    eval_work_queue, generate_media_endpoint, get_asset, get_asset_collection, get_publication,
    get_routing_decisions, get_traces, get_weekly_report, harness_accept, harness_history,
    harness_proposals, harness_reject, harness_run, ingest_asset, list_asset_collections,
    list_asset_moments, list_assets, list_media_tools, list_publications, media_search_endpoint,
    n8n_call, n8n_health, n8n_tools, n8n_webhook, ops_backup, ops_backups, ops_me, ops_migrate,
    ops_monitoring, ops_monthly_review, ops_rehearsal, ops_release_rollback,
    ops_release_snapshot, ops_releases, ops_restore, ops_routing_eval, ops_status, patch_asset,
    patch_asset_collection, patch_media_tool, preview_weekly_report, quality_overview,
    remove_asset_from_collection, run_evals, update_eval_case_state, verify_eval_case,
)
from .api_routes.query import (
    HybridRequest, QueryRequest, QueryResponse, StreamRequest, WijerCoRequest,
    _resolve_subagent, _sse_generator, classify_query, routing_test, run_hybrid, run_query,
    run_wijerco, stream_hybrid, stream_query, stream_wijerco,
)
from .api_routes.sessions import (
    MemoryAddRequest, add_memory, clear_memory, clear_uploads, delete_memory,
    get_session_detail, get_sessions, new_session, remove_session, search_memory,
    summarise_episode, upload_file,
)
from .cards import router as cards_router
from .constitution import router as constitution_router
from .cost_tracker import tracker as cost_tracker
from .dashboard import create_deliverable_from_production, router as dashboard_router
from .deliverables import router as deliverables_router
from .fallback_chain import call_with_fallback, stream_with_fallback
from .graph import graph
from .guard import ScopeMiddleware, router as guard_router
from .inbox import router as inbox_router
from .llm_registry import MODELS, available_models
from .outputs import router as outputs_router
from .task_outputs import router as task_outputs_router
from .event_bus import router as event_bus_router
from .dreamstate import router as dreamstate_router
from .prompt_assistant import improve_prompt
from .records_api import router as records_router
from .router import route_query
from .screen import router as screen_router
from .session_store import (
    add_message, create_session, delete_session, get_history_for_llm, get_messages,
    get_session, list_sessions, session_cost,
)
from .state import AgentState
from .status_summary import router as status_summary_router
from .token_optimizer import classify_task, pick_model, rough_token_count
from .voice import router as voice_router
from .voice_tts import router as voice_tts_router
from .wijerco_agent import call_wijerco_agent
from .wijerco_roster import get_roster, lookup_subagent
from .wijerco_router import DEPT_META, classify_intent, select_subagent

# ---------------------------------------------------------------------------
# App setup (middleware, feature routers, PWA static mount, and startup checks)
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Agentic RAG Orchestrator",
    version="1.0.0",
    description="Central command for the Agentic Omni-Channel Ecosystem",
    dependencies=[Depends(require_api_key)],
)

app.add_middleware(CORSMiddleware, **cors_kwargs())
app.add_middleware(ScopeMiddleware)

for _router in (
    dashboard_router, deliverables_router, outputs_router, task_outputs_router,
    status_summary_router, inbox_router, voice_router, voice_tts_router,
    screen_router, records_router, constitution_router, guard_router,
    event_bus_router, dreamstate_router, cards_router,
):
    app.include_router(_router)

# Command Centre UI (installable PWA served same-origin at /app)
_mimetypes.add_type("application/manifest+json", ".webmanifest")
_UI_DIR = _Path(__file__).resolve().parent.parent / "ui"
if _UI_DIR.is_dir():
    @app.get("/", include_in_schema=False)
    @app.get("/app", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    def _serve_root(request: Request):
        qs = f"?{request.url.query}" if request.url.query else ""
        return _RedirectResponse(url=f"/app/command_centre.html{qs}")

    app.mount("/app", _StaticFiles(directory=str(_UI_DIR), html=True), name="command-centre")


app.include_router(build_api_router())


@app.on_event("startup")
async def _startup_checks():
    from common.startup import require_dependencies

    await require_dependencies(_orchestrator_dependencies(), service="orchestrator")


# Dev runner: reload=False keeps a single cleanly killable process on port 8000.
if __name__ == "__main__":
    import uvicorn

    uvicorn.run("orchestrator.main:app", host=bind_host(), port=8000, reload=False)
