"""Weekly report (Phase 4, 29 Nov 2026): Telegram on Sunday evening, a phone
alert on Monday at 7am, a note in the vault."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest


def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat()


@pytest.fixture
def report(tmp_path, monkeypatch):
    from orchestrator import cost_tracker, governance, weekly_report

    log = tmp_path / "daemon.jsonl"
    rows = [
        {"ts": _utc(datetime(2026, 11, 22, 12, 0)), "action": "task_done", "type": "production", "title": "last week"},
        {"ts": _utc(datetime(2026, 11, 28, 7, 33)), "action": "task_done", "type": "production", "title": "Build brief for A"},
        {"ts": _utc(datetime(2026, 11, 28, 7, 40)), "action": "task_done", "type": "agent", "title": "Research B"},
        {"ts": _utc(datetime(2026, 11, 28, 8, 0)), "action": "task_blocked", "task_id": "t9", "error": "model timed out"},
        {"ts": _utc(datetime(2026, 11, 29, 8, 4)), "action": "daemon_start"},
        {"ts": _utc(datetime(2026, 11, 29, 8, 5)), "action": "google_sync"},
        {"ts": _utc(datetime(2026, 11, 29, 8, 6)), "action": "google_sync_error"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    cost = tmp_path / "cost_log.jsonl"
    cost.write_text("\n".join(json.dumps(r) for r in [
        {"timestamp": datetime(2026, 11, 28, 9, 0).timestamp(), "model_label": "Gemini 3.7 Flash",
         "task_type": "wijerco/content_studio", "cost_usd": 0.03},
        {"timestamp": datetime(2026, 11, 20, 9, 0).timestamp(), "model_label": "old", "cost_usd": 5.0},
    ]) + "\n", encoding="utf-8")
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr(weekly_report, "DAEMON_LOG", log)
    monkeypatch.setattr(weekly_report, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(weekly_report, "_vault_root", lambda: vault)
    monkeypatch.setattr(cost_tracker, "LOG_PATH", cost)
    monkeypatch.setattr(cost_tracker, "budget_status", lambda: {"spent_usd": 1.25, "budget_usd": 50.0})
    monkeypatch.setattr(governance, "pending", lambda: {"items": [{"gate": "public_claim", "title": "Teaser"}]})
    monkeypatch.setattr(weekly_report, "_productions", lambda s, e: {"stage_changes": 4, "by_state": {}, "productions": ["Teaser"]})
    return weekly_report, vault


def test_week_runs_monday_to_sunday(report):
    weekly_report, _ = report
    start, end = weekly_report.week_bounds(datetime(2026, 11, 29, 18, 0))
    assert (start, end) == (datetime(2026, 11, 23), datetime(2026, 11, 30))
    assert weekly_report.week_id(start) == "2026-W48"


def test_build_counts_this_week_only(report):
    weekly_report, _ = report
    r = weekly_report.build(datetime(2026, 11, 29, 18, 0))
    assert r["week"] == "2026-W48" and r["period"] == "Mon 23 Nov to Sun 29 Nov 2026"
    assert r["done"]["count"] == 2 and r["done"]["by_type"] == {"production": 1, "agent": 1}
    assert r["blocked"] == [{"title": "t9", "error": "model timed out"}]
    assert r["waiting"]["approvals"] == 1
    assert r["spend"]["week_usd"] == 0.03 and r["spend"]["month_usd"] == 1.25
    assert r["system"]["google_sync_errors"] == 1 and r["system"]["daemon_starts"] == 1
    assert weekly_report.headline(r).startswith("2 done, 1 blocked, 1 waiting on you, US$0.03")
    text = weekly_report.render_text(r)
    assert "Done: 2 tasks (1 production, 1 agent)" in text and "US$1.25 of US$50.00 this month" in text


def test_save_writes_json_and_the_vault_note(report):
    weekly_report, vault = report
    r = weekly_report.build(datetime(2026, 11, 29, 18, 0))
    where = weekly_report.save(r)
    assert where["note"] == "13_Command Centre/Weekly Reports/Weekly report 2026-W48.md"
    note = (vault / where["note"]).read_text(encoding="utf-8")
    assert note.startswith("---\nweek: 2026-W48") and "- Build brief for A" in note
    assert weekly_report.latest()["week"] == "2026-W48"


def test_daemon_sends_sunday_evening_and_pushes_monday(report, monkeypatch):
    weekly_report, _ = report
    from orchestrator import daemon, push

    sent, pushed = [], []

    async def fake_notify(title, body, kind=None, view="overview"):
        sent.append((title, body, kind))

    monkeypatch.setattr(daemon, "_notify", fake_notify)
    monkeypatch.setattr(daemon, "save_state", lambda s: None)
    monkeypatch.setattr(push, "send", lambda kind, title, body, url=None, **k: pushed.append((kind, body, url)))

    class _Clock(datetime):
        now_value = datetime(2026, 11, 29, 17, 59)

        @classmethod
        def now(cls, tz=None):
            return cls.now_value

    monkeypatch.setattr(daemon, "datetime", _Clock)
    state: dict = {}
    asyncio.run(daemon._maybe_weekly_report(state))
    assert sent == []                                            # before 6pm

    _Clock.now_value = datetime(2026, 11, 29, 18, 1)
    asyncio.run(daemon._maybe_weekly_report(state))
    asyncio.run(daemon._maybe_weekly_report(state))
    assert len(sent) == 1 and sent[0][0] == "Weekly report" and sent[0][2] is None   # Telegram only, once

    _Clock.now_value = datetime(2026, 11, 30, 7, 2)
    asyncio.run(daemon._maybe_weekly_report(state))
    asyncio.run(daemon._maybe_weekly_report(state))
    assert len(pushed) == 1 and pushed[0][0] == "report" and pushed[0][2].endswith("?view=brief")
    assert len(sent) == 1                                        # not sent again on Monday


def test_monday_catches_up_when_sunday_was_missed(report, monkeypatch):
    weekly_report, _ = report
    from orchestrator import daemon, push

    sent, pushed = [], []

    async def fake_notify(title, body, kind=None, view="overview"):
        sent.append(title)

    monkeypatch.setattr(daemon, "_notify", fake_notify)
    monkeypatch.setattr(daemon, "save_state", lambda s: None)
    monkeypatch.setattr(push, "send", lambda kind, title, body, url=None, **k: pushed.append(kind))

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 30, 8, 0)

    monkeypatch.setattr(daemon, "datetime", _Clock)
    state: dict = {}
    asyncio.run(daemon._maybe_weekly_report(state))
    assert sent == ["Weekly report"] and pushed == ["report"]
    assert state["weekly_report_week"] == state["weekly_push_week"] == "2026-W48"


def test_report_is_a_push_kind():
    from orchestrator import push
    assert "report" in push.KINDS
