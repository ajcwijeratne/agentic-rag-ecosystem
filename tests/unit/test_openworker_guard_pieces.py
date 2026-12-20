"""Tests for tool_risk, workspace_safety and selfwake (OpenWorker-derived)."""

from datetime import datetime, timedelta, timezone

from orchestrator import selfwake
from orchestrator.tool_risk import Risk, classify, review_call
from orchestrator.workspace_safety import has_secret_text, is_sensitive_path


def test_classify_by_name_and_words():
    assert classify("fetch_page") is Risk.EGRESS
    assert classify("propose_gmail_draft") is Risk.EXTERNAL
    assert classify("get_content_production") is Risk.READ
    assert classify("update_operating_task") is Risk.WRITE_LOCAL
    assert classify("mcp__x__list_things") is Risk.EXTERNAL
    assert classify("run_shell") is Risk.EXEC


def test_review_flags_secret_and_destructive():
    key = "sk-" + "ant-" + "a" * 24
    flags = review_call("update_operating_task", {"note": f"delete it, key {key}"})
    text = " ".join(flags)
    assert "password or key" in text and "deleting" in text
    assert review_call("get_content_production", {"id": "1"}) == []


def test_sensitive_paths():
    for p in (".env", "a/b/.env.local", "~/.ssh/config", "keys/server.pem", "data/ledger.db"):
        assert is_sensitive_path(p), p
    for p in ("notes/plan.md", "outputs/brief.txt"):
        assert not is_sensitive_path(p), p
    assert has_secret_text("OPENAI_API" + "_KEY=abcd1234" + "efgh5678")
    assert not has_secret_text("plain words")


def test_not_yet_due():
    now = datetime.now(timezone.utc)
    future = (now + timedelta(minutes=30)).isoformat()
    past = (now - timedelta(minutes=1)).isoformat()
    assert selfwake.not_yet_due({"meta": {"not_before": future}})
    assert not selfwake.not_yet_due({"meta": {"not_before": past}})
    assert not selfwake.not_yet_due({"meta": {}})
    assert not selfwake.not_yet_due({"meta": {"not_before": "garbage"}})


def test_schedule_limits(monkeypatch):
    from orchestrator import operating
    made = []
    monkeypatch.setattr(operating, "add_task", lambda *a, **k: made.append((a, k)) or "t1")
    monkeypatch.setattr(selfwake, "pending_wakes", lambda: [])
    assert selfwake.schedule("", 30)["scheduled"] is False
    assert selfwake.schedule("check", 1)["scheduled"] is False
    ok = selfwake.schedule("check the render", 30)
    assert ok["scheduled"] and made[0][1]["meta"]["selfwake"] is True
    monkeypatch.setattr(selfwake, "pending_wakes", lambda: [1, 2, 3])
    assert selfwake.schedule("again", 30)["scheduled"] is False


def test_recommend_skips_unripe_wake(monkeypatch):
    from orchestrator import operating
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    task = {"task_id": "w", "status": "todo", "priority": 5, "created_at": "", "meta": {"not_before": future}}
    monkeypatch.setattr(operating, "list_tasks", lambda **k: [task])
    assert operating.recommend_next_action()["task"] is None
