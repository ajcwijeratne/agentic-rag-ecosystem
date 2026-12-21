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
    vault_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DREAMSTATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DREAMSTATE_TZ", "Australia/Melbourne")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_dir))
    monkeypatch.setenv("LEDGER_DB_PATH", str(data_dir / "ledger.db"))
    monkeypatch.setenv("MEDIA_DB_PATH", str(data_dir / "media.db"))
    monkeypatch.setenv("HARNESS_DB_PATH", str(data_dir / "harness.db"))
    monkeypatch.setenv("RECORDS_DB_PATH", str(data_dir / "records.db"))
    monkeypatch.setenv("DAEMON_STATE_PATH", str(data_dir / "daemon_state.json"))

    monkeypatch.setattr(dreamstate, "DATA_DIR", data_dir)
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
    expected_rel = "13_Command Centre/Dreamstate/2026-12-21-dreamstate.md"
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
