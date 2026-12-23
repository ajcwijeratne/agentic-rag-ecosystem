"""Unit tests for Dreamstate overnight synthesis, API routes, daemon job, and schedule registry."""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common import rbac
from harness import store as harness_store
from memory import consolidation
from orchestrator import daemon, dreamstate, governance, guard, operating, records, schedule_registry


@pytest.fixture()
def dreamstate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    vault_dir = tmp_path / "vault"
    wijerco_dir = tmp_path / "wijerco"
    vault_dir.mkdir(parents=True, exist_ok=True)
    (wijerco_dir / "AGENTS" / "departments").mkdir(parents=True, exist_ok=True)
    for rel_agent in (
        "AGENTS/ORCHESTRATOR.md",
        "AGENTS/departments/research-intelligence.md",
        "AGENTS/departments/operations.md",
    ):
        (wijerco_dir / rel_agent).write_text(f"# {rel_agent}\n", encoding="utf-8")

    monkeypatch.setenv("DREAMSTATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DREAMSTATE_TZ", "Australia/Melbourne")
    monkeypatch.setenv("DREAMSTATE_LLM", "0")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_dir))
    monkeypatch.setenv("LEDGER_DB_PATH", str(data_dir / "ledger.db"))
    monkeypatch.setenv("MEDIA_DB_PATH", str(data_dir / "media.db"))
    monkeypatch.setenv("HARNESS_DB_PATH", str(data_dir / "harness.db"))
    monkeypatch.setenv("KB_MISS_LOG", str(data_dir / "kb_misses.jsonl"))
    monkeypatch.setenv("BENCH_LATEST_PATH", str(tmp_path / "logs" / "bench_latest.json"))
    monkeypatch.setenv("RECORDS_DB_PATH", str(data_dir / "records.db"))
    monkeypatch.setenv("DAEMON_STATE_PATH", str(data_dir / "daemon_state.json"))

    monkeypatch.setattr(dreamstate, "DATA_DIR", data_dir)
    monkeypatch.setattr(dreamstate, "BENCH_LATEST_PATH", tmp_path / "logs" / "bench_latest.json")
    monkeypatch.setattr(harness_store, "_DB_PATH", data_dir / "harness.db")
    monkeypatch.setattr(harness_store, "WIJERCO_PATH", wijerco_dir)
    monkeypatch.setattr(harness_store, "_BACKUP_DIR", data_dir / "harness_backups")
    monkeypatch.setattr(daemon, "STATE_PATH", data_dir / "daemon_state.json")
    monkeypatch.setattr(daemon, "LOG_PATH", tmp_path / "logs" / "daemon.jsonl")
    monkeypatch.setattr(daemon, "HEARTBEAT_PATH", tmp_path / "logs" / "heartbeat")

    # Fix reference clock to 2026-12-21 05:05 AEDT (2026-12-20 18:05 UTC)
    fixed_utc = datetime(2026, 12, 20, 18, 5, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(dreamstate, "_now_utc", lambda: fixed_utc)

    return {
        "tmp": tmp_path,
        "data_dir": data_dir,
        "vault_dir": vault_dir,
        "fixed_utc": fixed_utc,
        "local_date": "2026-12-21",
    }


def _install_standard_mocks(monkeypatch: pytest.MonkeyPatch, local_date: str = "2026-12-21"):
    calls = {"verify": 0}

    async def fake_verify_candidates(limit: int = 300):
        calls["verify"] += 1
        return {"candidates": 5, "promoted": 2, "unsupported": 3, "threshold": 0.55}

    def fake_records_today(now=None):
        return {
            "date": local_date,
            "meetings": [
                {"record_id": "m1", "title": "Deakin Academic Board Prep", "start_at": f"{local_date}T10:00:00+11:00"},
            ],
            "due": [
                {"record_id": "c1", "title": "Send TEQSA risk note", "due_at": "2026-12-19"},
                {"record_id": "c2", "title": "Review Swinburne MBA outline", "due_at": local_date},
                {"record_id": "c3", "title": "Confirm Q1 workshop dates", "due_at": local_date},
            ],
            "upcoming": [
                {"record_id": "c4", "title": "Finalize annual budget summary", "due_at": "2026-12-24"},
            ],
            "waiting_on": [],
            "decisions": [],
        }

    def fake_daily_brief():
        return {
            "date": local_date,
            "summary": "2 approval gate(s) need attention.",
            "today": fake_records_today(),
            "priorities": [
                {"task_id": "t1", "title": "Draft executive briefing", "status": "doing"},
            ],
            "pending_approvals": [],
            "productions": [],
            "performance": {},
            "project_memory": [],
        }

    def fake_governance_pending():
        return {
            "items": [
                {"gate": "external_publish", "target_id": "prod-1", "title": "LinkedIn AI Governance Post"},
                {"gate": "google_action", "target_id": "ga-2", "title": "Draft reply to Provost"},
            ]
        }

    def fake_list_proposals(status: str | None = "pending"):
        return [
            {
                "id": "prop-1",
                "department": "research_intelligence",
                "target_file": "research_intelligence/AGENT.md",
                "failure_pattern": "missing citations",
                "rule": "Cite primary vault note dates on regulatory summaries.",
                "status": "pending",
            }
        ]

    monkeypatch.setattr(consolidation, "verify_candidates", fake_verify_candidates)
    monkeypatch.setattr(records, "today", fake_records_today)
    monkeypatch.setattr(operating, "daily_brief", fake_daily_brief)
    monkeypatch.setattr(governance, "pending", fake_governance_pending)
    monkeypatch.setattr(harness_store, "list_proposals", fake_list_proposals)
    return calls


def test_run_dreamstate_end_to_end_persists_json_history_vault_and_ledger(dreamstate_env, monkeypatch):
    calls = _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    data_dir = dreamstate_env["data_dir"]
    vault_dir = dreamstate_env["vault_dir"]

    run = asyncio.run(dreamstate.run_dreamstate(vault_root=vault_dir))

    assert calls["verify"] == 1
    assert run["date"] == "2026-12-21"
    assert run["created_at"] == "2026-12-20T18:05:00+00:00"
    assert run["status"] == "ok"
    assert run["dry_run"] is False
    assert run["memory_promoted"] == 2
    assert run["pending_approvals"] == 2
    assert run["harness_proposals"] == 1
    assert run["due_today"] == 2
    assert run["overdue"] == 1
    assert run["warnings"] == []
    assert 3 <= len(run["highlights"]) <= 6
    assert "—" not in run["summary"]
    assert guard.check_claims(run["summary"]) == []

    # Vault Markdown brief check
    expected_rel = "07_Command_Centre/Dreamstate/2026-12-21-dreamstate.md"
    assert run["note_path"] == expected_rel
    note_file = vault_dir / expected_rel
    assert note_file.is_file()
    md_text = note_file.read_text(encoding="utf-8")
    assert 'type: "dreamstate-brief"' in md_text
    assert "Dreamstate Morning Brief (2026-12-21)" in md_text
    assert "LinkedIn AI Governance Post" in md_text
    assert "Cite primary vault note dates" in md_text
    assert "Send TEQSA risk note" in md_text

    # Latest JSON check
    latest_file = data_dir / "dreamstate_latest.json"
    assert latest_file.is_file()
    persisted = json.loads(latest_file.read_text(encoding="utf-8"))
    assert persisted["run_id"] == run["run_id"]
    assert persisted["note_path"] == expected_rel
    assert dreamstate.load_latest() == persisted

    # History JSONL append check (run a second time and verify newest-first order)
    later_utc = dreamstate_env["fixed_utc"] + timedelta(hours=24)
    monkeypatch.setattr(dreamstate, "_now_utc", lambda: later_utc)
    run2 = asyncio.run(dreamstate.run_dreamstate(vault_root=vault_dir))

    history = dreamstate.load_history(limit=14)
    assert len(history) == 2
    assert history[0]["run_id"] == run2["run_id"]
    assert history[1]["run_id"] == run["run_id"]
    assert len(dreamstate.load_history(limit=1)) == 1

    # Guard ledger check
    ledger_rows = guard.events(kind="dreamstate", limit=10)
    assert len(ledger_rows) >= 2
    assert ledger_rows[0]["action"] == "overnight"
    assert ledger_rows[0]["result"] == "ok"
    assert ledger_rows[0]["detail"]["run_id"] == run2["run_id"]


def test_run_dreamstate_dry_run_writes_nothing(dreamstate_env, monkeypatch):
    calls = _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    data_dir = dreamstate_env["data_dir"]
    vault_dir = dreamstate_env["vault_dir"]

    run = asyncio.run(dreamstate.run_dreamstate(dry_run=True, vault_root=vault_dir))

    assert run["status"] == "dry_run"
    assert run["dry_run"] is True
    assert run["note_path"] == ""
    assert run["pending_approvals"] == 2
    assert run["harness_proposals"] == 1
    assert run["due_today"] == 2
    assert run["overdue"] == 1
    # Dry-run must not mutate semantic memory or consolidation state
    assert calls["verify"] == 0
    assert not (data_dir / "dreamstate_latest.json").exists()
    assert not (data_dir / "dreamstate_history.jsonl").exists()
    assert list(vault_dir.rglob("*.md")) == []
    assert not (data_dir / "ledger.db").exists()


def test_run_dreamstate_partial_degradation_when_qdrant_unavailable(dreamstate_env, monkeypatch):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])

    async def broken_verify():
        raise ConnectionError("Qdrant connection refused on localhost:6333")

    monkeypatch.setattr(consolidation, "verify_candidates", broken_verify)

    run = asyncio.run(dreamstate.run_dreamstate(vault_root=dreamstate_env["vault_dir"]))

    assert run["status"] == "partial"
    assert run["memory_promoted"] == 0
    assert any("memory_verification:" in w and "Qdrant" in w for w in run["warnings"])
    assert (dreamstate_env["data_dir"] / "dreamstate_latest.json").is_file()
    assert (dreamstate_env["vault_dir"] / run["note_path"]).is_file()

    ledger_rows = guard.events(kind="dreamstate", limit=5)
    assert ledger_rows[0]["result"] == "partial"


def test_run_dreamstate_without_vault_or_consolidation(dreamstate_env, monkeypatch):
    calls = _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    missing_vault = dreamstate_env["tmp"] / "nonexistent_vault"

    run = asyncio.run(
        dreamstate.run_dreamstate(run_consolidation=False, vault_root=missing_vault)
    )

    assert calls["verify"] == 0
    assert run["status"] == "ok"
    assert run["note_path"] == ""
    assert run["warnings"] == []
    assert (dreamstate_env["data_dir"] / "dreamstate_latest.json").is_file()


def test_dreamstate_never_approves_gates_accepts_proposals_or_writes_protected(dreamstate_env, monkeypatch):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])

    def forbidden(*args, **kwargs):
        raise AssertionError("Dreamstate must NEVER approve gates or accept/reject proposals!")

    monkeypatch.setattr(governance, "approve", forbidden)
    monkeypatch.setattr(harness_store, "accept_proposal", forbidden)
    monkeypatch.setattr(harness_store, "reject_proposal", forbidden)

    run = asyncio.run(dreamstate.run_dreamstate(vault_root=dreamstate_env["vault_dir"]))
    assert run["status"] == "ok"

    # Protected path guard refuses if VAULT_SUBDIR ever targeted constitution/ or guard.py
    monkeypatch.setattr(dreamstate, "VAULT_SUBDIR", "constitution")
    with pytest.raises(PermissionError):
        dreamstate._write_vault_brief(
            run,
            dreamstate_env["vault_dir"],
            due_today_items=[],
            overdue_items=[],
            upcoming_items=[],
            approval_items=[],
            proposal_items=[],
        )

    # Static AST check: orchestrator/dreamstate.py never invokes approve() or accept_proposal()
    src = Path(dreamstate.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    called_attrs = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "approve" not in called_attrs
    assert "accept_proposal" not in called_attrs


def test_dreamstate_publishes_sse_event_when_event_bus_present(dreamstate_env, monkeypatch):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    published: list[tuple[str, dict]] = []

    fake_bus = types.ModuleType("orchestrator.event_bus")
    fake_bus.publish = lambda topic, data: published.append((topic, data))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "orchestrator.event_bus", fake_bus)
    monkeypatch.setattr("orchestrator.event_bus", fake_bus, raising=False)

    # Dry run does not publish
    asyncio.run(dreamstate.run_dreamstate(dry_run=True, vault_root=dreamstate_env["vault_dir"]))
    assert published == []

    # Live run publishes "dreamstate" event with run_record (guard.record may also publish "ledger")
    run = asyncio.run(dreamstate.run_dreamstate(dry_run=False, vault_root=dreamstate_env["vault_dir"]))
    ds_events = [ev for ev in published if ev[0] == "dreamstate"]
    assert len(ds_events) == 1
    assert ds_events[0][0] == "dreamstate"
    assert ds_events[0][1]["run_id"] == run["run_id"]


def test_dreamstate_fastapi_routes_and_operator_rbac(dreamstate_env, monkeypatch):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    monkeypatch.setenv("API_KEY", "operator-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    monkeypatch.setenv(
        "RBAC_ROLE_KEYS",
        '{"viewer": "viewer-key", "operator": "operator-key", "admin": "admin-key"}',
    )
    importlib.reload(rbac)

    app = FastAPI()
    app.include_router(dreamstate.router)
    client = TestClient(app)

    remote_anon = {"x-forwarded-for": "203.0.113.195"}
    remote_viewer = {"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-key"}
    remote_operator = {"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-key"}

    # Empty state before any run
    r_latest = client.get("/dreamstate/latest", headers=remote_viewer)
    assert r_latest.status_code == 200
    assert r_latest.json() == {"ok": True, "run": None}

    r_hist = client.get("/dreamstate/history?limit=14", headers=remote_viewer)
    assert r_hist.status_code == 200
    assert r_hist.json() == {"ok": True, "items": []}

    # RBAC on POST /dreamstate/run: anonymous & viewer forbidden, operator allowed
    assert client.post("/dreamstate/run", headers=remote_anon).status_code == 403
    assert client.post("/dreamstate/run", headers=remote_viewer).status_code == 403

    # Dry-run via JSON payload
    r_dry = client.post(
        "/dreamstate/run",
        json={"dry_run": True, "run_consolidation": False},
        headers=remote_operator,
    )
    assert r_dry.status_code == 200
    assert r_dry.json()["ok"] is True
    assert r_dry.json()["run"]["status"] == "dry_run"
    assert client.get("/dreamstate/latest").json()["run"] is None

    # Empty-body POST uses defaults (dry_run=False, run_consolidation=True)
    r_live = client.post("/dreamstate/run", headers=remote_operator)
    assert r_live.status_code == 200
    live_run = r_live.json()["run"]
    assert live_run["status"] == "ok"
    assert live_run["memory_promoted"] == 2

    # Latest and history now reflect the live run
    assert client.get("/dreamstate/latest").json()["run"]["run_id"] == live_run["run_id"]
    hist_items = client.get("/dreamstate/history?limit=5").json()["items"]
    assert len(hist_items) == 1
    assert hist_items[0]["run_id"] == live_run["run_id"]


def test_daemon_maybe_dreamstate_runs_once_per_day_and_appears_in_schedule_registry(dreamstate_env, monkeypatch):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    monkeypatch.setattr(daemon, "DREAMSTATE_HOUR", 5)

    called_kwargs: list[dict] = []
    real_run = dreamstate.run_dreamstate

    async def tracked_run(**kwargs):
        called_kwargs.append(kwargs)
        return await real_run(**kwargs)

    monkeypatch.setattr(dreamstate, "run_dreamstate", tracked_run)

    state = daemon.load_state()

    # Before 05:00 -> does not run
    early = datetime(2026, 12, 21, 4, 30, 0)
    assert asyncio.run(daemon._maybe_dreamstate(state, now=early)) is None
    assert called_kwargs == []
    assert "last_dreamstate_date" not in state

    # At 05:00 -> runs once with dry_run=False and records last_dreamstate_date
    ok_utc = datetime(2026, 12, 20, 18, 0, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(daemon, "_now_iso", lambda: ok_utc.isoformat(timespec="seconds"))
    at_five = datetime(2026, 12, 21, 5, 0, 0)
    res = asyncio.run(daemon._maybe_dreamstate(state, now=at_five))
    assert res is not None
    assert called_kwargs == [{"dry_run": False}]
    assert state["last_dreamstate_date"] == "2026-12-21"
    assert daemon.load_state()["last_dreamstate_date"] == "2026-12-21"

    # Later the same day -> skipped (once per day)
    later = datetime(2026, 12, 21, 14, 0, 0)
    assert asyncio.run(daemon._maybe_dreamstate(state, now=later)) is None
    assert len(called_kwargs) == 1

    # Verify registration in schedule_registry right after successful run
    daemon.HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
    daemon.HEARTBEAT_PATH.write_text("ok", encoding="utf-8")
    os.utime(daemon.HEARTBEAT_PATH, (ok_utc.timestamp(), ok_utc.timestamp()))

    ok_rows = {r["name"]: r for r in schedule_registry.daemon_rows(ok_utc + timedelta(seconds=10))}
    assert "Dreamstate overnight synthesis" in ok_rows
    assert ok_rows["Dreamstate overnight synthesis"]["when"] == "Daily · 5:00am"
    assert ok_rows["Dreamstate overnight synthesis"]["source"] == "daemon"
    assert ok_rows["Dreamstate overnight synthesis"]["stl"] == "OK"

    # Next day after 05:00 -> runs again; simulate unexpected crash to verify daemon resilience
    err_utc = ok_utc + timedelta(days=1)
    monkeypatch.setattr(daemon, "_now_iso", lambda: err_utc.isoformat(timespec="seconds"))

    async def crashing_run(**kwargs):
        raise RuntimeError("unexpected disk fault")

    monkeypatch.setattr(dreamstate, "run_dreamstate", crashing_run)
    next_day = datetime(2026, 12, 22, 5, 10, 0)
    assert asyncio.run(daemon._maybe_dreamstate(state, now=next_day)) is None
    assert state["last_dreamstate_date"] == "2026-12-22"
    log_text = daemon.LOG_PATH.read_text(encoding="utf-8")
    assert '"dreamstate"' in log_text
    assert '"dreamstate_error"' in log_text

    os.utime(daemon.HEARTBEAT_PATH, (err_utc.timestamp(), err_utc.timestamp()))
    rows = {r["name"]: r for r in schedule_registry.daemon_rows(err_utc + timedelta(seconds=10))}
    ds_row = rows["Dreamstate overnight synthesis"]
    assert ds_row["stl"] == "Failed"
    assert "unexpected disk fault" in ds_row["detail"]

    # Negative DREAMSTATE_HOUR disables the job cleanly
    monkeypatch.setattr(daemon, "DREAMSTATE_HOUR", -1)
    disabled_rows = {r["name"]: r for r in schedule_registry.daemon_rows(err_utc + timedelta(seconds=10))}
    assert disabled_rows["Dreamstate overnight synthesis"]["when"] == "Disabled"


def test_dreamstate_never_leaks_unverified_candidate_evidence(dreamstate_env, monkeypatch):
    """memory.evidence-not-knowledge: unverified agent candidates stay out of the brief."""
    importlib.reload(operating)
    secret_claim = "UNVERIFIED_CLAIM_DEAKIN_EXCLUSIVE_FIVE_YEAR_DEAL"
    operating.add_project_memory(
        "general",
        secret_claim,
        source="research_agent",
        meta={"kind": operating.CANDIDATE_KIND, "fact": secret_claim, "entity": "Deakin"},
    )

    async def strict_verify_candidates(limit: int = 300):
        # KB does not support the claim -> 0 promoted
        return {"candidates": 1, "promoted": 0, "unsupported": 1, "threshold": 0.55}

    monkeypatch.setattr(consolidation, "verify_candidates", strict_verify_candidates)
    monkeypatch.setattr(records, "today", lambda now=None: {"date": "2026-12-21", "due": [], "upcoming": [], "meetings": []})
    monkeypatch.setattr(governance, "pending", lambda: {"items": []})
    monkeypatch.setattr(harness_store, "list_proposals", lambda status="pending": [])

    run = asyncio.run(dreamstate.run_dreamstate(vault_root=dreamstate_env["vault_dir"]))
    assert run["memory_promoted"] == 0
    assert secret_claim not in run["summary"]
    assert all(secret_claim not in h for h in run["highlights"])
    note_text = (dreamstate_env["vault_dir"] / run["note_path"]).read_text(encoding="utf-8")
    assert secret_claim not in note_text


# ---------------------------------------------------------------------------
# Dreamstate v2: LLM Executive Narrative, Guard Privacy & Claim Safety,
# Morning Telegram Delivery, POST /dreamstate/deliver, and 6:30 AM Daemon Push
# ---------------------------------------------------------------------------


def test_dreamstate_llm_narrative_generation_and_markdown_section(dreamstate_env, monkeypatch):
    from orchestrator import cost_tracker, fallback_chain
    from orchestrator.multi_llm import LLMResponse

    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    monkeypatch.setattr(cost_tracker, "LOG_PATH", dreamstate_env["tmp"] / "logs" / "cost_log.jsonl")
    cost_tracker.tracker.clear()

    seen_calls: list[dict] = []

    async def fake_call_with_fallback(
        user_message: str,
        system_prompt: str = "",
        history=None,
        force_model_key=None,
        force_task_type=None,
        max_tier: int = 3,
        max_retries: int = 4,
        trace=None,
    ) -> LLMResponse:
        seen_calls.append({
            "user_message": user_message,
            "system_prompt": system_prompt,
            "force_task_type": force_task_type,
        })
        return LLMResponse(
            content=(
                "Send the overdue TEQSA risk note before your 10:00 Deakin Academic Board Prep "
                "meeting, then close out the Swinburne MBA outline and Q1 workshop dates. "
                "Two governance gates and one research_intelligence proposal are waiting on your review."
            ),
            model_key="ollama/llama3",
            model_label="Llama 3 8B (local)",
            provider="ollama",
            input_tokens=210,
            output_tokens=48,
            cost_usd=0.0,
            latency_ms=125,
            task_type="summary",
        )

    monkeypatch.setattr(fallback_chain, "call_with_fallback", fake_call_with_fallback)

    # Default env (DREAMSTATE_LLM unset -> "1") runs LLM on live run, skips on dry_run unless explicit
    monkeypatch.delenv("DREAMSTATE_LLM", raising=False)
    dry_run_res = asyncio.run(
        dreamstate.run_dreamstate(dry_run=True, vault_root=dreamstate_env["vault_dir"])
    )
    assert dry_run_res["narrative"] == ""
    assert dry_run_res["narrative_model"] == ""
    assert seen_calls == []

    # Explicit use_llm=True works even on dry_run
    dry_with_llm = asyncio.run(
        dreamstate.run_dreamstate(dry_run=True, use_llm=True, vault_root=dreamstate_env["vault_dir"])
    )
    assert "TEQSA risk note" in dry_with_llm["narrative"]
    assert dry_with_llm["narrative_model"] == "ollama/llama3"
    assert len(seen_calls) == 1

    # Live run with DREAMSTATE_LLM="1" persists narrative, model, cost task_type, and Markdown section
    monkeypatch.setenv("DREAMSTATE_LLM", "1")
    live = asyncio.run(dreamstate.run_dreamstate(vault_root=dreamstate_env["vault_dir"]))
    assert live["status"] == "ok"
    assert live["warnings"] == []
    assert "Deakin Academic Board Prep" in live["narrative"]
    assert "—" not in live["narrative"]
    assert live["narrative_model"] == "ollama/llama3"
    assert len(seen_calls) == 2
    assert "Send TEQSA risk note" in seen_calls[-1]["user_message"]
    assert "LinkedIn AI Governance Post" in seen_calls[-1]["user_message"]

    md_text = (dreamstate_env["vault_dir"] / live["note_path"]).read_text(encoding="utf-8")
    assert "## Executive Narrative" in md_text
    assert live["narrative"] in md_text
    assert md_text.index("## Executive Narrative") < md_text.index("## Highlights")

    persisted = dreamstate.load_latest()
    assert persisted is not None
    assert persisted["narrative"] == live["narrative"]
    assert persisted["narrative_model"] == "ollama/llama3"

    summary = cost_tracker.tracker.session_summary()
    assert "dreamstate/brief" in summary["by_task"]


def test_dreamstate_work_data_enforces_local_only_model(dreamstate_env, monkeypatch):
    """data.work-local: work-classified records/emails force local_only() during narrative synthesis."""
    from orchestrator import cost_tracker, llm_registry, multi_llm

    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    monkeypatch.setattr(cost_tracker, "LOG_PATH", dreamstate_env["tmp"] / "logs" / "cost_log.jsonl")
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaSyTestValidLookingCloudKey123456")
    monkeypatch.setenv("DREAMSTATE_MODEL", "google/gemini-2.5-flash")

    def work_records_today(now=None):
        return {
            "date": dreamstate_env["local_date"],
            "meetings": [
                {
                    "record_id": "m-work",
                    "title": "Confidential University Senate Briefing",
                    "start_at": f"{dreamstate_env['local_date']}T09:00:00+11:00",
                    "data_class": "work",
                    "origin": "outlook",
                }
            ],
            "due": [],
            "upcoming": [],
            "waiting_on": [],
            "decisions": [],
        }

    monkeypatch.setattr(records, "today", work_records_today)

    observed: list[dict] = []

    async def fake_ollama(model_id: str, system: str, user: str, history: list[dict]):
        observed.append({
            "provider": "ollama",
            "model_id": model_id,
            "local_only": llm_registry.local_only(),
            "requires_local": guard.requires_local(),
        })
        return ("You have the Confidential University Senate Briefing at 09:00 today.", 120, 18)

    async def forbidden_cloud(*args, **kwargs):
        raise AssertionError("Cloud provider must NEVER be called when work content is in scope!")

    monkeypatch.setattr(multi_llm, "_call_ollama", fake_ollama)
    monkeypatch.setattr(multi_llm, "_call_google", forbidden_cloud)
    monkeypatch.setattr(multi_llm, "_call_openai", forbidden_cloud)
    monkeypatch.setattr(multi_llm, "_call_anthropic", forbidden_cloud)
    monkeypatch.setattr(multi_llm, "_call_deepseek", forbidden_cloud)

    run = asyncio.run(
        dreamstate.run_dreamstate(use_llm=True, vault_root=dreamstate_env["vault_dir"])
    )

    assert len(observed) == 1
    assert observed[0]["provider"] == "ollama"
    assert observed[0]["local_only"] is True
    assert observed[0]["requires_local"] is True
    assert run["narrative_model"] == "ollama/llama3"
    assert "University Senate Briefing" in run["narrative"]

    # Scope resets cleanly after Dreamstate finishes
    assert guard.requires_local() is False
    privacy_events = guard.events(kind="privacy", rule="data.work-local")
    assert len(privacy_events) >= 1
    assert privacy_events[0]["result"] == "local_only"


def test_dreamstate_work_record_in_sqlite_records_db_enforces_local_only(dreamstate_env, monkeypatch):
    """Even though records.today() strips data_class in _brief(), Dreamstate looks up record_id
    so SQLite work records still trigger data.work-local."""
    from orchestrator import cost_tracker, llm_registry, multi_llm

    monkeypatch.setattr(records, "DB_PATH", dreamstate_env["data_dir"] / "records.db")
    monkeypatch.setattr(cost_tracker, "LOG_PATH", dreamstate_env["tmp"] / "logs" / "cost_log.jsonl")
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaSyTestValidLookingCloudKey123456")

    records.upsert_record(
        "commitment",
        "work-commit-1",
        title="Prepare Academic Integrity Committee paper",
        data_class="work",
        owner="me",
        due_at=dreamstate_env["local_date"],
    )
    monkeypatch.setattr(consolidation, "verify_candidates", lambda limit=300: asyncio.sleep(0, result={"candidates": 0, "promoted": 0}))
    monkeypatch.setattr(governance, "pending", lambda: {"items": []})
    monkeypatch.setattr(harness_store, "list_proposals", lambda status="pending": [])
    monkeypatch.setattr(
        operating,
        "daily_brief",
        lambda: {"date": dreamstate_env["local_date"], "summary": "", "today": records.today(dreamstate_env["fixed_utc"]), "priorities": [], "project_memory": []},
    )
    real_today = records.today
    monkeypatch.setattr(records, "today", lambda now=None: real_today(now=dreamstate_env["fixed_utc"]))

    called_local: list[bool] = []

    async def fake_ollama(model_id: str, system: str, user: str, history: list[dict]):
        called_local.append(llm_registry.local_only())
        return ("Prepare the Academic Integrity Committee paper due today.", 90, 14)

    async def forbidden_cloud(*args, **kwargs):
        raise AssertionError("Cloud provider called for SQLite work record!")

    monkeypatch.setattr(multi_llm, "_call_ollama", fake_ollama)
    monkeypatch.setattr(multi_llm, "_call_google", forbidden_cloud)

    run = asyncio.run(
        dreamstate.run_dreamstate(use_llm=True, run_consolidation=False, vault_root=dreamstate_env["vault_dir"])
    )
    assert called_local == [True]
    assert run["narrative_model"] == "ollama/llama3"
    assert "Academic Integrity Committee" in run["narrative"]


def test_dreamstate_narrative_enforces_guard_review_answer_claim_check(dreamstate_env, monkeypatch):
    """conduct.never-claim-action: narrative claiming an unperformed action receives Guard correction."""
    from orchestrator import cost_tracker, fallback_chain
    from orchestrator.multi_llm import LLMResponse

    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    monkeypatch.setattr(cost_tracker, "LOG_PATH", dreamstate_env["tmp"] / "logs" / "cost_log.jsonl")

    async def claiming_llm(**kwargs) -> LLMResponse:
        return LLMResponse(
            content="I've sent the overdue TEQSA risk note to the Provost and approved your LinkedIn post.",
            model_key="ollama/llama3",
            model_label="Llama 3 8B (local)",
            provider="ollama",
            input_tokens=100,
            output_tokens=24,
            cost_usd=0.0,
            latency_ms=80,
            task_type="summary",
        )

    monkeypatch.setattr(fallback_chain, "call_with_fallback", claiming_llm)

    run = asyncio.run(
        dreamstate.run_dreamstate(use_llm=True, vault_root=dreamstate_env["vault_dir"])
    )

    assert guard.CORRECTION.strip() in run["narrative"]
    safety_events = guard.events(kind="safety", rule="conduct.never-claim-action")
    assert len(safety_events) >= 1
    assert safety_events[0]["route"] == "dreamstate"


def test_dreamstate_graceful_fallback_when_llm_raises_or_times_out(dreamstate_env, monkeypatch):
    """Dreamstate must NEVER fail when an LLM is offline or times out."""
    from orchestrator import fallback_chain

    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])

    async def broken_llm(**kwargs):
        raise ConnectionError("Ollama connection refused on 127.0.0.1:11434")

    monkeypatch.setattr(fallback_chain, "call_with_fallback", broken_llm)

    run = asyncio.run(
        dreamstate.run_dreamstate(use_llm=True, vault_root=dreamstate_env["vault_dir"])
    )

    assert run["narrative"] == ""
    assert run["narrative_model"] == ""
    assert any(w.startswith("narrative:") and "Ollama" in w for w in run["warnings"])
    assert (dreamstate_env["data_dir"] / "dreamstate_latest.json").is_file()
    note_file = dreamstate_env["vault_dir"] / run["note_path"]
    assert note_file.is_file()
    assert "## Executive Narrative" not in note_file.read_text(encoding="utf-8")

    # Timeout fallback check
    monkeypatch.setenv("DREAMSTATE_LLM_TIMEOUT_S", "0.5")

    async def slow_llm(**kwargs):
        await asyncio.sleep(2.0)

    monkeypatch.setattr(fallback_chain, "call_with_fallback", slow_llm)
    timed_out = asyncio.run(
        dreamstate.run_dreamstate(use_llm=True, run_consolidation=False, vault_root=dreamstate_env["vault_dir"])
    )
    assert timed_out["narrative"] == ""
    assert any("timed out" in w for w in timed_out["warnings"])


def test_deliver_morning_brief_and_post_deliver_route(dreamstate_env, monkeypatch):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])

    sent_notifications: list[dict] = []
    published_events: list[tuple[str, dict]] = []

    async def fake_notify(title: str, body: str, tags=None, **kwargs):
        sent_notifications.append({"title": title, "body": body, "tags": tags})
        return {"status": "ok", "channels": 1, "title": title, "tags": tags or []}

    fake_notifier_mod = types.SimpleNamespace(notify=fake_notify)
    monkeypatch.setitem(sys.modules, "notifications.notifier", fake_notifier_mod)

    fake_bus = types.ModuleType("orchestrator.event_bus")
    fake_bus.publish = lambda topic, data: published_events.append((topic, data))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "orchestrator.event_bus", fake_bus)
    monkeypatch.setattr("orchestrator.event_bus", fake_bus, raising=False)

    # Delivering before any run exists fails gracefully without raising
    no_run_res = asyncio.run(dreamstate.deliver_morning_brief())
    assert no_run_res["ok"] is False
    assert no_run_res["delivered"] is False
    assert no_run_res["reason"] == "no_run"
    assert sent_notifications == []

    # Generate a Dreamstate run, then test POST /dreamstate/deliver with RBAC
    run = asyncio.run(dreamstate.run_dreamstate(vault_root=dreamstate_env["vault_dir"]))
    published_events.clear()

    delivery_utc = dreamstate_env["fixed_utc"] + timedelta(hours=1, minutes=25)
    monkeypatch.setattr(dreamstate, "_now_utc", lambda: delivery_utc)

    monkeypatch.setenv("API_KEY", "operator-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    monkeypatch.setenv(
        "RBAC_ROLE_KEYS",
        '{"viewer": "viewer-key", "operator": "operator-key", "admin": "admin-key"}',
    )
    importlib.reload(rbac)

    app = FastAPI()
    app.include_router(dreamstate.router)
    client = TestClient(app)

    remote_anon = {"x-forwarded-for": "203.0.113.195"}
    remote_viewer = {"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-key"}
    remote_operator = {"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-key"}

    assert client.post("/dreamstate/deliver", headers=remote_anon).status_code == 403
    assert client.post("/dreamstate/deliver", headers=remote_viewer).status_code == 403

    r_deliv = client.post("/dreamstate/deliver", headers=remote_operator)
    assert r_deliv.status_code == 200
    payload = r_deliv.json()
    assert payload["ok"] is True
    assert payload["delivered"] is True
    assert payload["telegram_delivered_at"] == delivery_utc.isoformat(timespec="seconds")

    assert len(sent_notifications) == 1
    assert "2026-12-21" in sent_notifications[0]["title"]
    assert "Pending approvals: 2" in sent_notifications[0]["body"]
    assert "Commitments:" in sent_notifications[0]["body"]

    # Persisted in dreamstate_latest.json and broadcast on event_bus
    latest = dreamstate.load_latest()
    assert latest is not None
    assert latest["run_id"] == run["run_id"]
    assert latest["telegram_delivered_at"] == delivery_utc.isoformat(timespec="seconds")
    ds_events = [ev for ev in published_events if ev[0] == "dreamstate"]
    assert len(ds_events) == 1
    assert ds_events[0][1]["telegram_delivered_at"] == delivery_utc.isoformat(timespec="seconds")

    # Graceful handling when notifier raises
    async def broken_notify(title: str, body: str, **kwargs):
        raise RuntimeError("Telegram gateway timeout")

    monkeypatch.setitem(
        sys.modules,
        "notifications.notifier",
        types.SimpleNamespace(notify=broken_notify),
    )
    err_res = asyncio.run(dreamstate.deliver_morning_brief())
    assert err_res["ok"] is False
    assert err_res["delivered"] is False
    assert "Telegram gateway timeout" in err_res["error"]


def test_daemon_maybe_dreamstate_push_runs_once_daily_at_630_and_synthesizes_if_missing(
    dreamstate_env, monkeypatch
):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    monkeypatch.setattr(daemon, "DREAMSTATE_PUSH_HOUR", 6)
    monkeypatch.setattr(daemon, "DREAMSTATE_PUSH_MINUTE", 30)

    sent: list[tuple[str, str]] = []

    async def fake_notify(title: str, body: str, tags=None, **kwargs):
        sent.append((title, body))
        return {"status": "ok", "channels": 1}

    monkeypatch.setitem(
        sys.modules,
        "notifications.notifier",
        types.SimpleNamespace(notify=fake_notify),
    )

    synth_calls = 0
    real_run = dreamstate.run_dreamstate

    async def tracked_run(**kwargs):
        nonlocal synth_calls
        synth_calls += 1
        return await real_run(**kwargs)

    monkeypatch.setattr(dreamstate, "run_dreamstate", tracked_run)

    state = daemon.load_state()

    # 06:29 local -> before 06:30 push window, does nothing
    at_629 = datetime(2026, 12, 21, 6, 29, 0)
    assert asyncio.run(daemon._maybe_dreamstate_push(state, now=at_629)) is None
    assert synth_calls == 0
    assert sent == []
    assert "last_dreamstate_push_date" not in state

    # 06:30 local -> no brief generated yet today, so synthesizes first and then delivers
    push_utc = datetime(2026, 12, 20, 19, 30, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(daemon, "_now_iso", lambda: push_utc.isoformat(timespec="seconds"))
    monkeypatch.setattr(dreamstate, "_now_utc", lambda: push_utc)

    at_630 = datetime(2026, 12, 21, 6, 30, 0)
    res = asyncio.run(daemon._maybe_dreamstate_push(state, now=at_630))
    assert res is not None
    assert res["delivered"] is True
    assert synth_calls == 1
    assert len(sent) == 1
    assert state["last_dreamstate_push_date"] == "2026-12-21"
    assert daemon.load_state()["last_dreamstate_push_date"] == "2026-12-21"

    # 08:15 same day -> skipped (once per day)
    at_815 = datetime(2026, 12, 21, 8, 15, 0)
    assert asyncio.run(daemon._maybe_dreamstate_push(state, now=at_815)) is None
    assert synth_calls == 1
    assert len(sent) == 1

    # Next day when 05:00 synthesis already ran -> delivers existing run without re-synthesizing
    next_utc = push_utc + timedelta(days=1)
    monkeypatch.setattr(daemon, "_now_iso", lambda: next_utc.isoformat(timespec="seconds"))
    monkeypatch.setattr(dreamstate, "_now_utc", lambda: next_utc)
    asyncio.run(real_run(dry_run=False, vault_root=dreamstate_env["vault_dir"]))

    next_630 = datetime(2026, 12, 22, 6, 30, 0)
    res2 = asyncio.run(daemon._maybe_dreamstate_push(state, now=next_630))
    assert res2 is not None
    assert res2["delivered"] is True
    assert synth_calls == 1  # did not re-run synthesis since 2026-12-22 brief already existed
    assert len(sent) == 2
    assert state["last_dreamstate_push_date"] == "2026-12-22"

    # Schedule registry reports Dreamstate morning brief push as OK at Daily · 6:30am
    daemon.HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
    daemon.HEARTBEAT_PATH.write_text("ok", encoding="utf-8")
    os.utime(daemon.HEARTBEAT_PATH, (next_utc.timestamp(), next_utc.timestamp()))
    rows = {r["name"]: r for r in schedule_registry.daemon_rows(next_utc + timedelta(seconds=10))}
    assert "Dreamstate morning brief push" in rows
    assert rows["Dreamstate morning brief push"]["when"] == "Daily · 6:30am"
    assert rows["Dreamstate morning brief push"]["stl"] == "OK"

    monkeypatch.setattr(daemon, "DREAMSTATE_PUSH_HOUR", -1)
    disabled_rows = {r["name"]: r for r in schedule_registry.daemon_rows(next_utc + timedelta(seconds=10))}
    assert disabled_rows["Dreamstate morning brief push"]["when"] == "Disabled"


def test_dreamstate_card_ui_bundle_includes_narrative_and_telegram_delivery():
    repo_root = Path(__file__).resolve().parents[2]
    card_src = (repo_root / "ui" / "src" / "views" / "today" / "DreamstateCard.jsx").read_text(
        encoding="utf-8"
    )
    bundle_js = (repo_root / "ui" / "dist" / "command_centre.bundle.js").read_text(
        encoding="utf-8"
    )

    for token in (
        "dreamstate-narrative",
        "Sent to Telegram",
        "Send brief",
        "/dreamstate/deliver",
        "telegram_delivered_at",
    ):
        assert token in card_src, f"missing {token!r} in DreamstateCard.jsx"
        assert token in bundle_js, f"missing {token!r} in rebuilt command_centre.bundle.js"


# ---------------------------------------------------------------------------
# Dreamstate <-> Self-Harness Closed Loop (kb_misses.jsonl + bench_latest.json)
# ---------------------------------------------------------------------------


def test_dreamstate_self_improvement_loop_creates_deduplicated_pending_proposals_and_respects_dry_run(
    dreamstate_env, monkeypatch
):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    # Restore real SQLite harness_store functions so we test real proposal persistence & deduplication
    importlib.reload(harness_store)
    data_dir = dreamstate_env["data_dir"]
    vault_dir = dreamstate_env["vault_dir"]
    wijerco_dir = dreamstate_env["tmp"] / "wijerco"
    monkeypatch.setattr(harness_store, "_DB_PATH", data_dir / "harness.db")
    monkeypatch.setattr(harness_store, "WIJERCO_PATH", wijerco_dir)
    monkeypatch.setattr(harness_store, "_BACKUP_DIR", data_dir / "harness_backups")

    # Never allow accept_proposal to be called automatically (change.self-improve-proposes)
    def forbidden_accept(*args, **kwargs):
        raise AssertionError("Dreamstate must NEVER auto-accept a Self-Harness proposal!")

    monkeypatch.setattr(harness_store, "accept_proposal", forbidden_accept)

    # 1. Seed data/kb_misses.jsonl with recurring misses & low scores
    misses_path = data_dir / "kb_misses.jsonl"
    misses_path.parent.mkdir(parents=True, exist_ok=True)
    miss_rows = [
        {
            "ts": "2026-12-20T12:00:00+00:00",
            "query": "Charles Sturt third-party delivery equivalence",
            "collection": "wijerco_knowledge",
            "dense_top": 0.34,
            "dense_hits": 1,
            "sparse_hits": 0,
        },
        {
            "ts": "2026-12-20T13:10:00+00:00",
            "query": "Charles Sturt third-party delivery equivalence",
            "collection": "wijerco_knowledge",
            "dense_top": 0.31,
            "dense_hits": 1,
            "sparse_hits": 0,
        },
        {
            "ts": "2026-12-20T14:20:00+00:00",
            "query": "Sessional academic workload tariff 2027",
            "collection": "obsidian_vault",
            "dense_top": 0.18,
            "dense_hits": 0,
            "sparse_hits": 0,
        },
    ]
    misses_path.write_text(
        "\n".join(json.dumps(r) for r in miss_rows) + "\n",
        encoding="utf-8",
    )

    # 2. Seed logs/bench_latest.json with router & live-service regressions
    bench_path = dreamstate_env["tmp"] / "logs" / "bench_latest.json"
    bench_path.parent.mkdir(parents=True, exist_ok=True)
    bench_snapshot = {
        "timestamp": "2026-12-20T17:45:00+00:00",
        "mode": "live",
        "elapsed_ms": 84.2,
        "router_accuracy": 0.84,
        "retrieval_recall_at_5": 0.95,
        "retrieval_mrr": 0.92,
        "asr_script_ready": True,
        "live": {
            "qdrant": {"reachable": False, "status_code": None, "latency_ms": 3.1},
            "ollama": {"reachable": True, "status_code": 200, "latency_ms": 5.4},
            "orchestrator": {"reachable": True, "status_code": 200, "latency_ms": 2.0},
            "voice_service": {"reachable": True, "status_code": 200, "latency_ms": 2.6},
        },
    }
    bench_path.write_text(json.dumps(bench_snapshot, indent=2), encoding="utf-8")

    # 3. dry_run=True inspects signals cleanly without writing any proposals
    dry = asyncio.run(dreamstate.run_dreamstate(dry_run=True, vault_root=vault_dir))
    assert dry["status"] == "dry_run"
    assert dry["kb_misses_count"] == 3
    assert dry["benchmark_summary"] is not None
    assert dry["benchmark_summary"]["router_accuracy"] == 0.84
    assert dry["benchmark_summary"]["unreachable_services"] == ["qdrant"]
    assert len(dry["benchmark_summary"]["regressions"]) == 2
    assert dry["proposals_created"] == 0
    assert harness_store.list_proposals(status="pending") == []

    # 4. Live run queues bounded pending proposals (1 KB miss + 2 benchmark regressions = 3)
    run1 = asyncio.run(dreamstate.run_dreamstate(dry_run=False, vault_root=vault_dir))
    assert run1["status"] == "ok"
    assert run1["kb_misses_count"] == 3
    assert run1["proposals_created"] == 3
    assert run1["harness_proposals"] == 3
    assert len(run1["created_proposal_ids"]) == 3

    pending = harness_store.list_proposals(status="pending")
    assert len(pending) == 3
    for prop in pending:
        assert prop["status"] == "pending"
        assert guard.protected_path(prop["target_file"], wijerco_dir) is None
        assert "—" not in prop["rule"]
        # Target file on disk remains untouched until Aaron explicitly accepts
        target_on_disk = wijerco_dir / prop["target_file"]
        assert target_on_disk.read_text(encoding="utf-8") == f"# {prop['target_file']}\n"

    # Markdown brief includes ## Self-Improvement Signals with misses, benchmark, and proposals
    md_text = (vault_dir / run1["note_path"]).read_text(encoding="utf-8")
    assert "## Self-Improvement Signals" in md_text
    assert "Recent KB retrieval misses inspected: 3" in md_text
    assert "router accuracy 84.0%" in md_text
    assert "unreachable live services (qdrant)" in md_text
    assert "Self-Harness proposals queued overnight: 3" in md_text
    assert "—" not in md_text

    # 5. Re-running with identical misses & benchmark snapshot deduplicates against pending queue
    run2 = asyncio.run(dreamstate.run_dreamstate(dry_run=False, vault_root=vault_dir))
    assert run2["proposals_created"] == 0
    assert run2["harness_proposals"] == 3
    assert len(harness_store.list_proposals(status="pending")) == 3


def test_dreamstate_self_improvement_skips_healthy_signals_and_refuses_protected_paths(
    dreamstate_env, monkeypatch
):
    _install_standard_mocks(monkeypatch, dreamstate_env["local_date"])
    importlib.reload(harness_store)
    data_dir = dreamstate_env["data_dir"]
    wijerco_dir = dreamstate_env["tmp"] / "wijerco"
    monkeypatch.setattr(harness_store, "_DB_PATH", data_dir / "harness.db")
    monkeypatch.setattr(harness_store, "WIJERCO_PATH", wijerco_dir)

    # Single borderline miss (count=1, dense_top=0.42 >= 0.30) + healthy benchmark -> 0 proposals
    misses_path = data_dir / "kb_misses.jsonl"
    misses_path.parent.mkdir(parents=True, exist_ok=True)
    misses_path.write_text(
        json.dumps({
            "ts": "2026-12-20T12:00:00+00:00",
            "query": "One-off exploratory query",
            "collection": "obsidian_vault",
            "dense_top": 0.42,
            "dense_hits": 2,
            "sparse_hits": 1,
        })
        + "\n",
        encoding="utf-8",
    )

    bench_path = dreamstate_env["tmp"] / "logs" / "bench_latest.json"
    bench_path.parent.mkdir(parents=True, exist_ok=True)
    bench_path.write_text(
        json.dumps({
            "timestamp": "2026-12-20T17:50:00+00:00",
            "mode": "offline",
            "router_accuracy": 0.96,
            "retrieval_recall_at_5": 1.0,
            "retrieval_mrr": 1.0,
            "asr_script_ready": True,
            "live": None,
        }),
        encoding="utf-8",
    )

    run = asyncio.run(dreamstate.run_dreamstate(dry_run=False, vault_root=dreamstate_env["vault_dir"]))
    assert run["kb_misses_count"] == 1
    assert run["benchmark_summary"]["regressions"] == []
    assert run["proposals_created"] == 0
    assert harness_store.list_proposals(status="pending") == []

    # Direct check on _submit_self_improvement_proposals: protected targets are refused (change.only-aaron-amends)
    bad_candidates = [
        {
            "fingerprint": "dreamstate:bad:constitution",
            "title": "Attempt constitution edit",
            "department": "operations",
            "target_file": "constitution/rules.yaml",
            "failure_pattern": "Attempt constitution edit",
            "rule": "Never allowed.",
            "baseline_score": 0.5,
            "candidate_score": 0.8,
            "heldout_delta": 0.0,
            "evidence": {"fingerprint": "dreamstate:bad:constitution"},
        },
        {
            "fingerprint": "dreamstate:bad:guard",
            "title": "Attempt guard edit",
            "department": "operations",
            "target_file": "../orchestrator/guard.py",
            "failure_pattern": "Attempt guard edit",
            "rule": "Never allowed.",
            "baseline_score": 0.5,
            "candidate_score": 0.8,
            "heldout_delta": 0.0,
            "evidence": {"fingerprint": "dreamstate:bad:guard"},
        },
    ]
    created, warn = dreamstate._submit_self_improvement_proposals(bad_candidates, [])
    assert created == []
    assert warn is not None and "refused protected target" in warn
    assert harness_store.list_proposals(status="pending") == []
    refused_events = guard.events(kind="change", rule="change.only-aaron-amends", limit=5)
    assert len(refused_events) >= 2


