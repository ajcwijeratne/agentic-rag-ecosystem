"""Today cards: the Daily Planner's schedule and vault tasks (29 Nov 2026).

The Phase 3 Today cards showed only the Google records, so the Daily Planner's
schedule and tasks in Obsidian were missing from Today. /productivity/today
feeds them in.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

import pytest

TODAY = date(2026, 11, 27)  # a Friday


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    daily = root / "01_Cadence" / "Daily" / "2026" / "11-November"
    daily.mkdir(parents=True)
    (daily / f"{_d(0)}-Friday.md").write_text(
        "---\ntags: [daily]\n---\n"
        f"# {_d(0)}-Friday\n\n"
        "## Schedule\n\n"
        "*   **08:00 - 10:00**: **Focus time** (Work)\n"
        "*   **13:00 - 13:30**: **1:1 with Sam** (Work)\n\n"
        "### Email triage follow-ups\n"
        f"- [ ] Reply to Sam about the deck 📅 {_d(0)}\n"
        "- [ ] Undated item in today's note\n"
        "- [x] Already done ✅ " + _d(0) + "\n"
        "- [ ] Water plants 🔁 every day\n",
        encoding="utf-8")
    (daily / f"{_d(-1)}-Thursday.md").write_text(
        "## Schedule\n- 09:00 Yesterday's block\n"
        f"- [ ] Yesterday's follow-up 📅 {_d(-1)}\n"
        "- [ ] Undated item in yesterday's note\n",
        encoding="utf-8")
    wispr = root / "03_Meetings" / "Wispr"
    wispr.mkdir(parents=True)
    (wispr / "Team WIP.md").write_text(
        f"- [ ] Send the summary #wispr/mine ⏳ {_d(-2)}\n"
        f"- [ ] Check who owns the budget #wispr/check ⏳ {_d(-1)}\n"
        f"- [ ] Backlog idea #wispr/backlog ⏳ {_d(0)}\n"
        f"- [ ] Today's meeting action #wispr/mine ⏳ {_d(0)}\n"
        f"- [ ] Not mine, old #wispr/backlog ⏳ {_d(-5)}\n",
        encoding="utf-8")
    proj = root / "02_Projects"
    proj.mkdir()
    (proj / "Proposal.md").write_text(
        f"- [ ] Draft section 2 ⏫ 📅 {_d(3)}\n"
        f"- [ ] Old overdue task 📅 {_d(-10)}\n"
        f"- [ ] Far future 📅 {_d(30)}\n",
        encoding="utf-8")
    sysdir = root / "00_System"
    sysdir.mkdir()
    (sysdir / "Template.md").write_text(f"- [ ] Template task 📅 {_d(0)}\n", encoding="utf-8")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(root))
    monkeypatch.setenv("VAULT_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit.jsonl"))
    import orchestrator.dashboard as dash
    dash._today_invalidate()
    return dash, root


def _texts(rows, when=None):
    return [r["text"] for r in rows if when is None or r["when"] == when]


def test_today_takes_the_planner_schedule_and_tasks(vault):
    dash, _ = vault
    out = dash._today_vault(TODAY)
    assert out["vault"] is True
    assert out["note"].endswith(f"{_d(0)}-Friday.md")
    assert [s["title"] for s in out["schedule"]] == ["Focus time", "1:1 with Sam"]
    assert out["schedule"][0]["start_min"] == 8 * 60
    today = _texts(out["tasks"], "today")
    assert "Reply to Sam about the deck" in today
    assert "Undated item in today's note" in today
    assert "Today's meeting action" in today
    assert "Already done" not in " ".join(_texts(out["tasks"]))


def test_meeting_actions_roll_forward_and_backlog_stays_out(vault):
    dash, _ = vault
    out = dash._today_vault(TODAY)
    carried = [r for r in out["tasks"] if r["when"] == "carried"]
    assert [r["text"] for r in carried] == ["Check who owns the budget", "Send the summary"]  # most recent first
    assert all(r["origin"] == "meeting" for r in carried)
    assert carried[0]["confirm"] is True and carried[1]["confirm"] is False
    every = " ".join(_texts(out["tasks"]) + _texts(out["week"]))
    assert "Backlog idea" not in every and "Not mine, old" not in every


def test_overdue_most_recent_first_and_week_ahead(vault):
    dash, _ = vault
    out = dash._today_vault(TODAY)
    assert _texts(out["tasks"], "overdue") == ["Yesterday's follow-up", "Old overdue task"]
    assert _texts(out["week"]) == ["Draft section 2"]
    assert out["week"][0]["prio"] == "High"
    every = " ".join(_texts(out["tasks"]) + _texts(out["week"]))
    assert "Template task" not in every          # 00_System is skipped
    assert "Water plants" not in every           # recurring is skipped
    assert "Far future" not in every
    assert "Undated item in yesterday's note" not in every
    assert out["counts"] == {"today": 3, "carried": 2, "overdue": 2, "week": 1, "meeting": 3, "due": 4}
    order = [r["when"] for r in out["tasks"]]
    assert order == sorted(order, key=["today", "carried", "overdue"].index)


def test_no_note_today_means_no_schedule_but_tasks_still_show(vault):
    dash, _ = vault
    sunday = TODAY + timedelta(days=2)
    out = dash._today_vault(sunday)
    assert out["note"] is None and out["schedule"] == []
    assert "Reply to Sam about the deck" in _texts(out["tasks"], "overdue")
    # the Schedule tab keeps its old behaviour: the latest note on or before today
    assert dash._latest_daily_note(sunday)[0] == TODAY


def test_no_vault_is_empty_not_sample_data(monkeypatch, tmp_path):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(tmp_path / "missing"))
    import orchestrator.dashboard as dash
    out = dash._today_vault(TODAY)
    assert out["vault"] is False and out["tasks"] == [] and out["schedule"] == []


def test_endpoint_caches_and_a_vault_write_clears_it(vault, monkeypatch):
    dash, root = vault
    calls = {"n": 0}
    real = dash._today_vault

    def counted(today=None):
        calls["n"] += 1
        return real(TODAY)

    monkeypatch.setattr(dash, "_today_vault", counted)
    first = asyncio.run(dash.productivity_today())
    asyncio.run(dash.productivity_today())
    assert calls["n"] == 1
    row = next(r for r in first["tasks"] if r["text"] == "Reply to Sam about the deck")
    res = asyncio.run(dash.task_update(dash.TaskOpIn(path=row["path"], raw=row["raw"], op="toggle_done")))
    assert res["ok"] is True
    after = asyncio.run(dash.productivity_today())
    assert calls["n"] == 2
    assert "Reply to Sam about the deck" not in _texts(after["tasks"])


def test_schedule_tab_output_is_unchanged(vault, monkeypatch):
    dash, _ = vault

    class _FixedDate(date):
        @classmethod
        def today(cls):
            return TODAY

    monkeypatch.setattr(dash, "date", _FixedDate)
    items = dash._daily_schedule()
    assert [i["title"] for i in items] == ["Focus time", "1:1 with Sam"]
    assert set(items[0]) == {"time", "title", "meta", "now"}
