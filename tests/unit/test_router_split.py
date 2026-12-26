"""Verification tests for the orchestrator.main and orchestrator.dashboard router split.

Ensures:
  1. `orchestrator.main.app` exposes every expected HTTP route & method (≥195 routes)
     plus the `/voice/ws` WebSocket route and `/app` static PWA mount.
  2. `orchestrator.dashboard.router` combines all 23 dashboard routes across
     `orchestrator/dashboard_routes/` (`vault`, `content`, `engagements`, `knowledge`, `today`).
  3. `orchestrator/main.py` stays under 450 LOC and `orchestrator/dashboard.py` stays under 250 LOC.
  4. Backwards-compatible symbols and monkeypatch targets on `orchestrator.main` and
     `orchestrator.dashboard` remain intact.
  5. Every constitution enforcement point and named test in `constitution/rules.yaml` resolves cleanly.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.routing import APIRoute, Mount
from starlette.routing import WebSocketRoute

REPO = Path(__file__).resolve().parents[2]


def _flat_routes(routes):
    """Yield (route, path, methods) with included routers flattened.

    FastAPI 0.16x no longer flattens `include_router` into `app.routes`; included routers
    appear as lazy wrappers. `iter_route_contexts` is its public way to walk them, with the
    full prefixed path. Older FastAPI has nothing to flatten, so fall back to the plain list.
    """
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:
        for r in routes:
            yield r, getattr(r, "path", None), getattr(r, "methods", None)
        return
    for ctx in iter_route_contexts(routes):
        yield ctx.original_route, ctx.path, ctx.methods

EXPECTED_API_ROUTES = [
    ("/", ("GET",)),
    ("/agents", ("GET",)),
    ("/asset-collections", ("GET",)),
    ("/asset-collections", ("POST",)),
    ("/asset-collections/{collection_id}", ("DELETE",)),
    ("/asset-collections/{collection_id}", ("GET",)),
    ("/asset-collections/{collection_id}", ("PATCH",)),
    ("/asset-collections/{collection_id}/assets", ("POST",)),
    ("/asset-collections/{collection_id}/assets/{asset_id}", ("DELETE",)),
    ("/assets", ("GET",)),
    ("/assets/ingest", ("POST",)),
    ("/assets/{asset_id}", ("DELETE",)),
    ("/assets/{asset_id}", ("GET",)),
    ("/assets/{asset_id}", ("PATCH",)),
    ("/assets/{asset_id}/moments", ("GET",)),
    ("/classify", ("POST",)),
    ("/constitution", ("GET",)),
    ("/content/action", ("POST",)),
    ("/content/assist", ("POST",)),
    ("/content/ideas", ("POST",)),
    ("/content/ideas/from-intel", ("POST",)),
    ("/content/pipeline", ("GET",)),
    ("/cost", ("DELETE",)),
    ("/cost", ("GET",)),
    ("/deliverables", ("GET",)),
    ("/deliverables", ("POST",)),
    ("/deliverables/types", ("GET",)),
    ("/deliverables/{did}", ("GET",)),
    ("/deliverables/{did}/action", ("POST",)),
    ("/deliverables/{did}/archive", ("POST",)),
    ("/deliverables/{did}/file/{version}", ("GET",)),
    ("/deliverables/{did}/render", ("POST",)),
    ("/deliverables/{did}/request-approval", ("POST",)),
    ("/deliverables/{did}/run", ("POST",)),
    ("/engagements", ("GET",)),
    ("/evals/cases", ("GET",)),
    ("/evals/cases/{suite}/{case_id}", ("PATCH",)),
    ("/evals/cases/{suite}/{case_id}/verify", ("POST",)),
    ("/evals/run", ("POST",)),
    ("/evals/runs", ("GET",)),
    ("/evals/runs/{run_id}", ("GET",)),
    ("/evals/work-queue", ("GET",)),
    ("/google/actions", ("GET",)),
    ("/google/actions/draft", ("POST",)),
    ("/google/actions/hold", ("POST",)),
    ("/google/status", ("GET",)),
    ("/google/sync", ("POST",)),
    ("/governance/approvals", ("GET",)),
    ("/governance/approve", ("POST",)),
    ("/governance/approve-link", ("GET",)),
    ("/governance/pending", ("GET",)),
    ("/guard/actions", ("GET",)),
    ("/guard/actions/{action_id}", ("GET",)),
    ("/guard/tools", ("GET",)),
    ("/harness/history", ("GET",)),
    ("/harness/proposals", ("GET",)),
    ("/harness/proposals/{pid}/accept", ("POST",)),
    ("/harness/proposals/{pid}/reject", ("POST",)),
    ("/harness/run", ("POST",)),
    ("/health", ("GET",)),
    ("/health/deep", ("GET",)),
    ("/health/qdrant", ("GET",)),
    ("/hybrid", ("POST",)),
    ("/hybrid/stream", ("POST",)),
    ("/improve-prompt", ("POST",)),
    ("/inbox", ("POST",)),
    ("/intel/feed", ("GET",)),
    ("/kb/misses", ("GET",)),
    ("/kb/overview", ("GET",)),
    ("/kb/quality", ("GET",)),
    ("/kb/quality/run", ("POST",)),
    ("/kb/reindex", ("POST",)),
    ("/kb/source/{name}", ("GET",)),
    ("/ledger", ("GET",)),
    ("/media/generate", ("POST",)),
    ("/media/search", ("POST",)),
    ("/media/tools", ("GET",)),
    ("/media/tools/{tool_name}", ("PATCH",)),
    ("/memory", ("DELETE",)),
    ("/memory", ("GET",)),
    ("/memory", ("POST",)),
    ("/memory/episodic/{session_id}", ("POST",)),
    ("/memory/overview", ("GET",)),
    ("/memory/{entry_id}", ("DELETE",)),
    ("/models", ("GET",)),
    ("/models/policy", ("GET",)),
    ("/n8n/call", ("POST",)),
    ("/n8n/health", ("GET",)),
    ("/n8n/tools", ("GET",)),
    ("/operating/daemon/pause", ("POST",)),
    ("/operating/daemon/resume", ("POST",)),
    ("/operating/daemon/status", ("GET",)),
    ("/operating/daily-brief", ("GET",)),
    ("/operating/next-action", ("GET",)),
    ("/operating/overview", ("GET",)),
    ("/operating/plans", ("GET",)),
    ("/operating/plans", ("POST",)),
    ("/operating/plans/generate", ("POST",)),
    ("/operating/plans/{plan_id}", ("GET",)),
    ("/operating/plans/{plan_id}", ("PATCH",)),
    ("/operating/plans/{plan_id}/activate", ("POST",)),
    ("/operating/plans/{plan_id}/cancel", ("POST",)),
    ("/operating/plans/{plan_id}/sync-obsidian", ("POST",)),
    ("/operating/project-memory", ("GET",)),
    ("/operating/project-memory", ("POST",)),
    ("/operating/projects/import-obsidian", ("POST",)),
    ("/operating/projects/obsidian-status", ("GET",)),
    ("/operating/sync-approvals", ("POST",)),
    ("/operating/sync-productions", ("POST",)),
    ("/operating/tasks", ("GET",)),
    ("/operating/tasks", ("POST",)),
    ("/operating/tasks/{task_id}", ("PATCH",)),
    ("/ops/backup", ("POST",)),
    ("/ops/backups", ("GET",)),
    ("/ops/me", ("GET",)),
    ("/ops/migrate", ("POST",)),
    ("/ops/monitoring", ("GET",)),
    ("/ops/monthly-review", ("GET",)),
    ("/ops/rehearsal", ("GET",)),
    ("/ops/releases", ("GET",)),
    ("/ops/releases/rollback", ("POST",)),
    ("/ops/releases/snapshot", ("POST",)),
    ("/ops/restore", ("POST",)),
    ("/ops/routing-eval", ("GET",)),
    ("/ops/status", ("GET",)),
    ("/optimize", ("POST",)),
    ("/outcomes", ("GET",)),
    ("/outcomes/highlight", ("GET",)),
    ("/outcomes/record", ("POST",)),
    ("/outputs", ("GET",)),
    ("/outputs/detect", ("POST",)),
    ("/outputs/draft", ("POST",)),
    ("/outputs/{oid}", ("GET",)),
    ("/outputs/{oid}", ("PUT",)),
    ("/outputs/{oid}/download", ("GET",)),
    ("/outputs/{oid}/stop", ("POST",)),
    ("/outputs/{oid}/stream", ("GET",)),
    ("/production", ("GET",)),
    ("/production", ("POST",)),
    ("/production/board", ("GET",)),
    ("/production/intelligence", ("GET",)),
    ("/production/{production_id}", ("GET",)),
    ("/production/{production_id}/action", ("POST",)),
    ("/production/{production_id}/advance", ("POST",)),
    ("/production/{production_id}/generate", ("POST",)),
    ("/production/{production_id}/generate-plan", ("POST",)),
    ("/production/{production_id}/handoff", ("POST",)),
    ("/production/{production_id}/publish", ("POST",)),
    ("/production/{production_id}/transition", ("POST",)),
    ("/productions/{production_id}/preview", ("GET",)),
    ("/productivity/capture", ("POST",)),
    ("/productivity/overview", ("GET",)),
    ("/productivity/task/update", ("POST",)),
    ("/productivity/today", ("GET",)),
    ("/publications", ("GET",)),
    ("/publications/{publication_id}", ("GET",)),
    ("/publications/{publication_id}/confirm", ("POST",)),
    ("/push/status", ("GET",)),
    ("/push/subscribe", ("POST",)),
    ("/push/test", ("POST",)),
    ("/push/unsubscribe", ("POST",)),
    ("/quality/overview", ("GET",)),
    ("/query", ("POST",)),
    ("/query/stream", ("POST",)),
    ("/records", ("GET",)),
    ("/records/counts", ("GET",)),
    ("/records/today", ("GET",)),
    ("/records/{record_id}/status", ("POST",)),
    ("/reports/weekly", ("GET",)),
    ("/reports/weekly/preview", ("POST",)),
    ("/routing-decisions", ("GET",)),
    ("/routing-test", ("POST",)),
    ("/schedule/list", ("GET",)),
    ("/screen/describe", ("POST",)),
    ("/screen/status", ("GET",)),
    ("/screen/window", ("GET",)),
    ("/sector/briefing", ("POST",)),
    ("/sector/dataset", ("GET",)),
    ("/sessions", ("GET",)),
    ("/sessions", ("POST",)),
    ("/sessions/{session_id}", ("DELETE",)),
    ("/sessions/{session_id}", ("GET",)),
    ("/status/summary", ("GET",)),
    ("/trace/recent", ("GET",)),
    ("/traces", ("GET",)),
    ("/upload", ("POST",)),
    ("/upload/{session_id}", ("DELETE",)),
    ("/usage/monthly", ("GET",)),
    ("/voice/ask", ("POST",)),
    ("/voice/engines", ("GET",)),
    ("/voice/metrics", ("GET",)),
    ("/voice/transcribe", ("POST",)),
    ("/voice/tts", ("POST",)),
    ("/voice/tts/status", ("GET",)),
    ("/webhook", ("POST",)),
    ("/wijerco", ("POST",)),
    ("/wijerco/roster", ("GET",)),
    ("/wijerco/stream", ("POST",)),
]

EXPECTED_DASHBOARD_ROUTES = [
    ("/content/action", ("POST",)),
    ("/content/assist", ("POST",)),
    ("/content/ideas", ("POST",)),
    ("/content/ideas/from-intel", ("POST",)),
    ("/content/pipeline", ("GET",)),
    ("/deliverables", ("GET",)),
    ("/engagements", ("GET",)),
    ("/intel/feed", ("GET",)),
    ("/kb/misses", ("GET",)),
    ("/kb/overview", ("GET",)),
    ("/kb/quality", ("GET",)),
    ("/kb/quality/run", ("POST",)),
    ("/kb/reindex", ("POST",)),
    ("/kb/source/{name}", ("GET",)),
    ("/memory/overview", ("GET",)),
    ("/productivity/capture", ("POST",)),
    ("/productivity/overview", ("GET",)),
    ("/productivity/task/update", ("POST",)),
    ("/productivity/today", ("GET",)),
    ("/schedule/list", ("GET",)),
    ("/sector/briefing", ("POST",)),
    ("/sector/dataset", ("GET",)),
    ("/trace/recent", ("GET",)),
]


def test_facade_line_counts_and_subpackage_modules():
    main_loc = len((REPO / "orchestrator" / "main.py").read_text(encoding="utf-8").splitlines())
    dash_loc = len((REPO / "orchestrator" / "dashboard.py").read_text(encoding="utf-8").splitlines())
    assert main_loc < 450, f"orchestrator/main.py has {main_loc} LOC (limit: 450)"
    assert dash_loc < 250, f"orchestrator/dashboard.py has {dash_loc} LOC (limit: 250)"

    for mod in ("__init__.py", "vault.py", "content.py", "engagements.py", "knowledge.py", "today.py"):
        assert (REPO / "orchestrator" / "dashboard_routes" / mod).is_file(), mod
    for mod in ("__init__.py", "health.py", "query.py", "sessions.py", "operating_routes.py", "ops.py"):
        assert (REPO / "orchestrator" / "api_routes" / mod).is_file(), mod


def test_app_route_snapshot_and_total_count():
    from orchestrator.main import app

    flat = list(_flat_routes(app.routes))
    assert len(flat) >= 195
    api_routes = sorted(
        {(path, tuple(sorted(methods or []))) for r, path, methods in flat if isinstance(r, APIRoute)}
    )
    assert len(api_routes) >= 195
    missing = set(EXPECTED_API_ROUTES) - set(api_routes)
    assert not missing, f"Missing API routes: {sorted(missing)}"

    ws_paths = {path for r, path, _ in flat if isinstance(r, WebSocketRoute)}
    assert "/voice/ws" in ws_paths

    mount_paths = {path for r, path, _ in flat if isinstance(r, Mount)}
    assert "/app" in mount_paths


def test_dashboard_router_snapshot_and_reexports():
    import orchestrator.dashboard as dash

    dash_routes = sorted(
        {
            (path, tuple(sorted(methods or [])))
            for r, path, methods in _flat_routes(dash.router.routes)
            if isinstance(r, APIRoute)
        }
    )
    assert dash_routes == EXPECTED_DASHBOARD_ROUTES

    required_dash_symbols = (
        "VAULT",
        "router",
        "_vault_root",
        "_base",
        "_parse_frontmatter",
        "_strip_frontmatter",
        "_frontmatter_block",
        "_slugify_title",
        "_write_note",
        "_load_items",
        "_read_daily_planner",
        "_daily_schedule",
        "_latest_daily_note",
        "_today_vault",
        "_today_invalidate",
        "_kb_collection_exists",
        "KB_QUALITY_PATH",
        "TaskOpIn",
        "CaptureIn",
        "create_deliverable_from_production",
    )
    for sym in required_dash_symbols:
        assert hasattr(dash, sym), f"orchestrator.dashboard missing {sym}"


def test_main_reexports_and_constitution_integrity():
    import orchestrator.main as main
    from tests.unit import test_constitution as tc

    required_main_symbols = (
        "app",
        "graph",
        "HybridRequest",
        "QueryRequest",
        "QueryResponse",
        "WijerCoRequest",
        "StreamRequest",
        "run_hybrid",
        "run_query",
        "run_wijerco",
        "call_wijerco_agent",
        "production_store",
        "governance_store",
        "operating_store",
        "deployment_store",
        "_orchestrator_dependencies",
    )
    for sym in required_main_symbols:
        assert hasattr(main, sym), f"orchestrator.main missing {sym}"

    tc._names.cache_clear()
    tc.test_header()
    tc.test_ids_are_unique_and_well_formed()
    for rule in tc.RULES:
        tc.test_enforcement_points_exist(rule)
        tc.test_named_tests_exist(rule)
