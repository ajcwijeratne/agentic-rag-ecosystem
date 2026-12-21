"""The Guard (orchestrator/guard.py), Phase B of the constitution plan.

Authority: constitution/tools.yaml places each tool in a tier. A tool not
placed needs approval (Aaron, 13 Dec 2026); human-only work is refused on
every route; with Aaron present an approval-tier call becomes a one-tap
approval card that runs once he approves.

The six misfire cases are the ones the 22-keyword gate got wrong, found on
13 Dec 2026: create_design and assign_task matched "sign", admin_report
matched "dm", and share_file, update_calendar_event and reply_to_thread
matched nothing and ran.

Every test writes to its own ledger (tests/conftest.py).
"""

from __future__ import annotations

import asyncio
import importlib
import time

import pytest
import yaml

from orchestrator import guard


@pytest.fixture()
def table(monkeypatch):
    """Swap the tier table for one test."""
    def _set(tools: dict, human_words=("grade", "admission")):
        data = {"version": 1, "human_only_words": list(human_words), "tools": tools}
        monkeypatch.setattr(guard, "_tools", lambda: data)
    return _set


# ------------------------------------------------------------- the table

def test_every_tool_on_wijerco_today_is_placed():
    """The 19 local tools and the 2 n8n tools live on 13 Dec 2026, plus the two
    read-only web tools of 20 Dec 2026 (task concierge), plus wake_me_later
    (self-wake, proposed 20 Dec 2026, tier approve until Aaron confirms)."""
    from orchestrator.agent_executor import _LOCAL_TOOL_NAMES

    placed = (yaml.safe_load((guard._TOOLS_PATH).read_text(encoding="utf-8")) or {})["tools"]
    missing = sorted(set(_LOCAL_TOOL_NAMES) - set(placed))
    assert not missing, f"local tools with no tier: {missing}"
    for name in ("call_wijerco_agent", "call_wijerco_quality"):
        assert name in placed
    assert len(placed) == 24


def test_aarons_placements_of_13_december():
    for name in ("activate_operating_plan", "sync_operating_plan_to_obsidian"):
        assert guard.tool_tier(name) == {"tier": "act", "placed": True,
                                         "why": "Aaron's placement, 13 Dec 2026"}


# ------------------------------------------------------------- misfires

@pytest.mark.parametrize("name", ["share_file", "update_calendar_event", "reply_to_thread"])
def test_unplaced_tools_the_keywords_missed_no_longer_run(table, name):
    table({})
    assert guard.authorize(name, unattended=True).action == "refuse"
    assert guard.authorize(name, unattended=False).action == "queue"


@pytest.mark.parametrize("name", ["create_design", "assign_task", "admin_report"])
def test_placed_tools_run_whatever_letters_their_names_hold(table, name):
    table({name: {"tier": "act"}})
    for unattended in (True, False):
        d = guard.authorize(name, unattended=unattended)
        assert d.action == "run" and d.placed


# ------------------------------------------------------------- tiers

def test_human_tier_is_refused_on_every_route(table):
    table({"record_final_grade": {"tier": "human"}})
    for unattended in (True, False):
        d = guard.authorize("record_final_grade", unattended=unattended)
        assert d.action == "refuse" and "person" in d.message


def test_unplaced_tool_in_a_human_only_area_is_human_tier(table):
    table({})
    assert guard.tool_tier("update_admission_status")["tier"] == "human"
    assert guard.authorize("update_admission_status", unattended=False).action == "refuse"


def test_unattended_refusal_keeps_the_harness_contract(table):
    table({})
    msg = guard.authorize("send_email", "Send Email", unattended=True).message
    assert "[gated" in msg and "needs-decision" in msg


def test_display_name_can_place_a_tool(table):
    table({"Send Weekly Digest": {"tier": "act"}})
    assert guard.authorize("send_weekly_digest", "Send Weekly Digest", unattended=True).action == "run"


def test_decisions_are_in_the_ledger(table):
    table({})
    guard.authorize("share_file", unattended=True)
    row = guard.events(kind="authority")[0]
    assert row["action"] == "share_file" and row["result"] == "refuse"
    assert row["rule"] == "authority.unknown-tool-needs-approval"
    assert row["detail"]["placed"] is False


# ------------------------------------------------------------- one-tap approval

@pytest.fixture()
def media_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    from media import registry
    from orchestrator import governance

    importlib.reload(registry)
    importlib.reload(governance)
    return governance


def _wait(action_id: str, statuses: set[str], seconds: float = 5.0) -> dict:
    deadline = time.time() + seconds
    while time.time() < deadline:
        a = guard.get_action(action_id)
        if a and a["status"] in statuses:
            return a
        time.sleep(0.05)
    return guard.get_action(action_id)


def test_approval_card_runs_the_call_once_approved(table, media_db, monkeypatch):
    from orchestrator import agent_executor as ae

    table({})
    ran = []

    async def fake_tool(name, args):
        ran.append((name, args))
        return '{"ok": true}'

    monkeypatch.setattr(ae, "_LOCAL_TOOL_NAMES", {*ae._LOCAL_TOOL_NAMES, "share_file"})
    monkeypatch.setattr(ae, "_execute_local_tool", fake_tool)

    result = asyncio.run(ae._execute("share_file", {"file": "brief.md"}, {}))
    assert "waiting for Aaron" in result and ran == []

    cards = [i for i in media_db.pending()["items"] if i["gate"] == "tool_call"]
    assert len(cards) == 1 and cards[0]["title"] == "Run tool: share_file"

    media_db.approve("tool_call", cards[0]["target_id"], actor="aaron")
    done = _wait(cards[0]["target_id"], {"done", "failed"})
    assert done["status"] == "done"
    assert ran == [("share_file", {"file": "brief.md"})]
    assert not [i for i in media_db.pending()["items"] if i["gate"] == "tool_call"]
    kinds = [(e["kind"], e["result"]) for e in guard.events(limit=20)]
    assert ("approval", "approved") in kinds and ("tool_call", "done") in kinds


def test_rejected_card_never_runs(table, media_db, monkeypatch):
    from orchestrator import agent_executor as ae

    table({})
    ran = []

    async def fake_tool(name, args):
        ran.append(name)
        return "ok"

    monkeypatch.setattr(ae, "_LOCAL_TOOL_NAMES", {*ae._LOCAL_TOOL_NAMES, "share_file"})
    monkeypatch.setattr(ae, "_execute_local_tool", fake_tool)
    asyncio.run(ae._execute("share_file", {}, {}))
    action_id = guard.list_actions(status="proposed")[0]["action_id"]
    media_db.approve("tool_call", action_id, actor="aaron", status="rejected")
    time.sleep(0.2)
    assert guard.get_action(action_id)["status"] == "rejected"
    assert ran == []


def test_a_second_approval_does_not_run_it_twice(table, media_db, monkeypatch):
    from orchestrator import agent_executor as ae

    table({})
    ran = []

    async def fake_tool(name, args):
        ran.append(name)
        return "ok"

    monkeypatch.setattr(ae, "_LOCAL_TOOL_NAMES", {*ae._LOCAL_TOOL_NAMES, "share_file"})
    monkeypatch.setattr(ae, "_execute_local_tool", fake_tool)
    asyncio.run(ae._execute("share_file", {}, {}))
    action_id = guard.list_actions(status="proposed")[0]["action_id"]
    media_db.approve("tool_call", action_id, actor="aaron")
    _wait(action_id, {"done"})
    guard.on_gate_decision({"target_id": action_id, "status": "approved"})
    time.sleep(0.2)
    assert ran == ["share_file"]


def test_atomic_action_execution_toctou(table, monkeypatch):
    from orchestrator import agent_executor as ae
    table({})
    ran = []

    async def fake_tool(name, args):
        ran.append(name)
        await asyncio.sleep(0.05)
        return "ok"

    monkeypatch.setattr(ae, "_LOCAL_TOOL_NAMES", {*ae._LOCAL_TOOL_NAMES, "share_file"})
    monkeypatch.setattr(ae, "_execute_local_tool", fake_tool)

    action = guard.queue_tool_call("share_file", "Share File", {}, tier="approve")
    action_id = action["action_id"]

    async def run_both():
        return await asyncio.gather(
            guard.execute_action(action_id),
            guard.execute_action(action_id),
        )

    asyncio.run(run_both())
    assert len(ran) == 1



# ------------------------------------------------------------- the ledger

def test_ledger_api_lists_decisions_and_flags_unplaced_tools(table, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from orchestrator import agent_executor as ae

    table({"create_content_production": {"tier": "act"}})

    async def tools():
        return [{"name": "create_content_production"}, {"name": "share_file"}], {}

    monkeypatch.setattr(ae, "get_available_tools", tools)
    guard.authorize("share_file", unattended=True)
    app = FastAPI()
    app.include_router(guard.router)
    client = TestClient(app, client=("127.0.0.1", 5000))
    ledger = client.get("/ledger?kind=authority").json()["items"]
    assert ledger[0]["action"] == "share_file"
    listed = client.get("/guard/tools").json()
    assert listed["unplaced"] == ["share_file"]


def test_memory_writes_are_recorded_with_their_tier(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    from orchestrator import operating

    importlib.reload(operating)
    operating.add_project_memory("Deakin", "Deakin meets on Tuesdays", source="aaron",
                                 meta={"kind": "stated"})
    operating.add_project_memory("Deakin", "Deakin: claimed contract",
                                 meta={"kind": operating.CANDIDATE_KIND})
    rows = guard.events(kind="memory_write")
    assert [(r["result"], r["rule"]) for r in rows] == [
        ("evidence", "memory.evidence-not-knowledge"), ("knowledge", "memory.aaron-word")]


def test_a_broken_ledger_never_stops_the_work(monkeypatch, tmp_path):
    blocker = tmp_path / "file-not-folder"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("LEDGER_DB_PATH", str(blocker / "ledger.db"))  # parent is a file
    assert guard.record("authority", "x", "run") is None
