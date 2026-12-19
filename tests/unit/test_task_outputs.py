"""Task outputs: each Daily Planner task gets its first output drafted (19 Dec 2026).

The vault, the Today feed and the Outputs drafter are real; only the model and
retrieval seams are stubbed, as in test_outputs.py.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

import pytest

from orchestrator import outputs, task_outputs

TODAY = date(2026, 12, 21)  # a Monday
NOW = datetime(2026, 12, 21, 8, 0)


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    daily = root / "04_Daily" / "2026" / "12-December"
    daily.mkdir(parents=True)
    (daily / f"{_d(0)}-Monday.md").write_text(
        f"# {_d(0)}-Monday\n\n"
        f"- [ ] Email Kari about the pilot timeline 📅 {_d(0)}\n"
        "- [ ] Prepare for the Swinburne catch-up\n"
        "- [ ] Pick up dry cleaning #nooutput\n"
        "- [x] Already done\n",
        encoding="utf-8")
    wispr = root / "10_Meetings" / "Wispr"
    wispr.mkdir(parents=True)
    (wispr / "WIP.md").write_text(
        f"- [ ] Check who owns the budget #wispr/check ⏳ {_d(-1)}\n"
        f"- [ ] Send the moderation summary #wispr/mine ⏳ {_d(-2)}\n",
        encoding="utf-8")
    proj = root / "05_Projects"
    proj.mkdir()
    (proj / "Old.md").write_text(f"- [ ] Old overdue task 📅 {_d(-10)}\n", encoding="utf-8")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(root))
    monkeypatch.setattr(outputs, "SAVE_EVERY_S", 0.0)
    monkeypatch.setattr(outputs, "DELTA_EVERY_S", 0.0)
    monkeypatch.setattr(task_outputs, "TASK_OUTPUTS_HOUR", 7)
    monkeypatch.setattr(task_outputs, "TASK_OUTPUTS_PER_DAY", 6)
    outputs._JOBS.clear()

    async def no_context(query):
        return []

    monkeypatch.setattr(outputs, "_retrieve", no_context)
    monkeypatch.setattr(outputs, "_department", lambda text: "support")
    monkeypatch.setattr(outputs, "_log_turn", lambda *a, **k: None)
    import orchestrator.dashboard as dash
    dash._today_invalidate()
    yield root
    outputs._JOBS.clear()


def _model(monkeypatch, text="# Draft\n\n## Done looks like\n\nKari has the dates.\n", seen=None, fail=False):
    async def gen(user_message, system, history):
        if seen is not None:
            seen.append(user_message)
        if fail:
            raise RuntimeError("model offline")
        for piece in text.split(" "):
            yield {"token": piece + " ", "done": False}
        yield {"token": "", "done": True, "model_key": "test/model", "cost_usd": 0.001}

    monkeypatch.setattr(outputs, "_stream", gen)


def _run(state, now=NOW, level="ok"):
    return asyncio.run(task_outputs.run_once(state, now=now, budget_level=level))


def _drain(state, now=NOW):
    results = []
    for _ in range(12):
        r = _run(state, now)
        if r is None:
            break
        results.append(r)
    return results


def test_kind_follows_the_task_words():
    assert task_outputs.kind_for("Email Kari about the pilot timeline") == "email"
    assert task_outputs.kind_for("Draft proposal for Swinburne") == "proposal"
    assert task_outputs.kind_for("Agenda for Monday leadership") == "agenda"
    assert task_outputs.kind_for("Prepare for the Swinburne catch-up") == task_outputs.WORKUP
    assert task_outputs.kind_for("Call the dentist") == task_outputs.WORKUP


def test_only_todays_confirmed_tasks_qualify(vault):
    waiting = [t["text"] for t in task_outputs.pending({}, TODAY)]
    assert "Email Kari about the pilot timeline" in waiting
    assert "Prepare for the Swinburne catch-up" in waiting
    assert "Send the moderation summary" in waiting          # carried meeting action, #wispr/mine
    assert "Check who owns the budget" not in waiting        # #wispr/check is not confirmed as his
    assert "Pick up dry cleaning" not in waiting             # #nooutput opts out
    assert "Old overdue task" not in waiting                 # overdue is off by default
    assert "Already done" not in waiting


def test_each_task_gets_one_md_output_in_outputs(vault, monkeypatch):
    seen: list[str] = []
    _model(monkeypatch, seen=seen)
    state: dict = {}
    results = _drain(state)
    drafted = [r for r in results if r["action"] == "task_output"]
    assert len(drafted) == 3 and all(r["status"] == "draft" for r in drafted)
    assert results[-1] == {"action": "task_outputs_ready", "titles": [r["output"][11:] for r in drafted]}

    folder = vault / "13_Command Centre" / "Outputs"
    files = sorted(p.name for p in folder.glob("*.md"))
    assert len(files) == 3 and all(f.startswith(_d(0)) or f[:4].isdigit() for f in files)
    email = next(folder.glob("*Email Kari*.md")).read_text(encoding="utf-8")
    assert 'source: "daily-task"' in email and 'kind: "email"' in email
    assert 'task: "Email Kari about the pilot timeline"' in email and "task_note:" in email
    assert "Kari has the dates." in email

    prompt = next(s for s in seen if "Swinburne" in s)
    assert "## First steps" in prompt and "nothing is sent" in prompt
    # Aaron's task lines are read, never edited.
    note = (vault / "04_Daily" / "2026" / "12-December" / f"{_d(0)}-Monday.md").read_text(encoding="utf-8")
    assert "- [ ] Email Kari about the pilot timeline" in note

    # Nothing is drafted twice, today or tomorrow.
    assert _run(state) is None
    assert _run(state, now=NOW + timedelta(days=1)) is None


def test_waits_for_the_hour_the_daily_cap_and_the_budget(vault, monkeypatch):
    _model(monkeypatch)
    assert _run({}, now=NOW.replace(hour=6)) is None
    assert _run({}, level="stop") is None
    monkeypatch.setattr(task_outputs, "TASK_OUTPUTS_PER_DAY", 1)
    state: dict = {}
    assert _run(state)["action"] == "task_output"
    assert _run(state) is None
    monkeypatch.setattr(task_outputs, "TASK_OUTPUTS_HOUR", -1)
    assert _run({}) is None


def test_a_failed_draft_is_retried_once_then_left(vault, monkeypatch):
    _model(monkeypatch, fail=True)
    state: dict = {}
    first = _run(state)
    assert first["status"] == "error"
    key = next(iter(state["task_outputs"]))
    assert state["task_outputs"][key]["tries"] == 1
    results = _drain(state)
    tries = {v["task"]: v["tries"] for v in state["task_outputs"].values()}
    assert set(tries.values()) == {task_outputs.MAX_TRIES}
    assert all(r.get("status") == "error" for r in results)
    assert not any(r["action"] == "task_outputs_ready" for r in results)

