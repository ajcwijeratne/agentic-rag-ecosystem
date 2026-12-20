"""Calendar events: a task, or a meeting to prep; OES meetings from notes and mail (20 Dec 2026).

Aaron's rules: a general task in the calendar is treated as any other task,
and an OES meeting is prepped from his meeting notes and emails. The vault,
the records database and the drafter are real; the models are stubbed.
"""

from __future__ import annotations

import asyncio

import pytest

from orchestrator import meeting_prep as mp
from orchestrator import outputs, records, task_outputs


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    notes = root / "10_Meetings" / "Wispr"
    notes.mkdir(parents=True)
    (notes / "2026-12-13 Learning Design Leads sync.md").write_text(
        "# Learning Design Leads sync\n\nKari to send the moderation dates. Agreed to pilot the new rubric in T1.\n",
        encoding="utf-8")
    (notes / "2026-12-12 Dentist.md").write_text("# Nothing to do with it\n", encoding="utf-8")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(root))
    monkeypatch.setattr(records, "DB_PATH", tmp_path / "records.db")
    monkeypatch.setattr(outputs, "SAVE_EVERY_S", 0.0)
    monkeypatch.setattr(outputs, "DELTA_EVERY_S", 0.0)
    outputs._JOBS.clear()

    async def no_context(query):
        return []

    monkeypatch.setattr(outputs, "_retrieve", no_context)
    monkeypatch.setattr(outputs, "_department", lambda text: "support")
    monkeypatch.setattr(outputs, "_log_turn", lambda *a, **k: None)
    yield root
    outputs._JOBS.clear()


def _event(eid, title, attendees=(), organizer="aaron@gmail.com", body=""):
    people = [{"email": e, "name": n, "self": False} for e, n in attendees]
    people.append({"email": "aaron@gmail.com", "name": "Aaron", "self": True})
    records.upsert_item(source="gcal", source_id=eid, kind="event", data_class="personal", title=title,
                        body=body, sender=organizer, people=people, start_at="2026-12-21T10:00:00+11:00")
    return records.upsert_record("meeting", f"gcal:{eid}", title=title, data_class="personal",
                                 start_at="2026-12-21T10:00:00+11:00", status="open",
                                 source_item_id=f"gcal:{eid}", meta={"attendees": [n for _, n in attendees]})


def _rid(eid):
    return next(r["record_id"] for r in records.list_records(kind="meeting") if r["source_item_id"] == f"gcal:{eid}")


def _models(monkeypatch):
    seen = {"plain": [], "tools": []}

    async def plain(user_message, system, history):
        seen["plain"].append({"request": user_message, "system": system})
        yield {"token": "# Prep\n\n## Purpose\n\nSync.\n", "done": False}
        yield {"token": "", "done": True, "model_key": "test/model", "cost_usd": 0.0}

    async def tools(user_message, system, tools):
        seen["tools"].append({"request": user_message, "system": system})
        yield {"type": "token", "token": "# Weekly food prep\n\n## Menu\n\nSoup.\n", "done": False}
        yield {"type": "end", "done": True, "model_key": "test/tools", "cost_usd": 0.0}

    monkeypatch.setattr(outputs, "_stream", plain)
    monkeypatch.setattr(outputs, "_agentic", tools)
    return seen


def _start(task):
    async def go():
        job = task_outputs.start(task, source="today")
        await job.task
        return job
    return asyncio.run(go())


# ------------------------------------------------------------ deciding

@pytest.mark.parametrize("title,info,expected", [
    ("Weekly Food Prep", {}, mp.TASK),
    ("Gym", {}, mp.TASK),
    ("Catch-up with Kari", {}, mp.MEETING),
    ("1:1 Sam", {}, mp.MEETING),
    ("#OES planning", {}, mp.OES),
    ("Learning Design Leads sync", {"attendees": [{"email": "kari@oes.edu.au", "name": "Kari"}]}, mp.OES),
    ("Pilot check", {"attendees": [], "organizer": "lead@swinburneonline.edu.au"}, mp.OES),
    ("Lunch", {"attendees": [{"email": "mum@gmail.com", "name": "Mum"}]}, mp.MEETING),
    ("Swinburne proposal", {}, mp.TASK),              # a WijerCo client: not OES by the word alone
])
def test_decide(title, info, expected):
    full = {"attendees": [], "organizer": "", "description": "", **info}
    assert mp.decide({"text": title}, full) == expected


# ------------------------------------------------------------ rule 1: a task in the calendar

def test_a_calendar_task_is_done_like_any_other_task(world, monkeypatch):
    seen = _models(monkeypatch)
    _event("food", "Weekly Food Prep")
    job = _start({"text": "Weekly Food Prep", "source": "calendar", "record_id": _rid("food"),
                  "date": "2026-12-21", "time": "10:00"})
    assert job.playbook == "meal_prep" and seen["tools"] and not seen["plain"]
    assert "Prep for" not in job.req.title
    note = outputs.path_for(job.id).read_text(encoding="utf-8")
    assert 'calendar_as: "task"' in note and 'kind: "concierge"' in note


def test_a_calendar_task_with_no_playbook_gets_a_work_up(world, monkeypatch):
    seen = _models(monkeypatch)
    job = _start({"text": "Tidy the shed", "source": "calendar", "date": "2026-12-21", "time": "15:00"})
    assert job.req.kind == task_outputs.WORKUP
    assert "not a meeting" in seen["plain"][0]["request"] and "## First steps" in seen["plain"][0]["request"]


# ------------------------------------------------------------ rule 2: an OES meeting

def test_an_oes_meeting_is_prepped_from_meeting_notes_and_emails(world, monkeypatch):
    seen = _models(monkeypatch)
    _event("ld", "Learning Design Leads sync", attendees=[("kari@oes.edu.au", "Kari Lee")],
           organizer="kari@oes.edu.au")
    records.upsert_item(source="gmail", source_id="m1", kind="email", data_class="personal",
                        title="Moderation dates for T1", body="Hi Aaron, the dates are 3 and 10 Feb. Kari",
                        sender="kari@oes.edu.au", people=[{"email": "kari@oes.edu.au", "role": "from"}],
                        start_at="2026-12-18T09:00:00+11:00", meta={"bulk": False})
    records.upsert_item(source="gmail", source_id="m2", kind="email", data_class="personal",
                        title="Your weekly deals", body="Sale!", sender="deals@shop.com",
                        people=[{"email": "deals@shop.com", "role": "from"}],
                        start_at="2026-12-19T09:00:00+11:00", meta={"bulk": True})

    job = _start({"text": "Learning Design Leads sync", "source": "calendar", "record_id": _rid("ld"),
                  "date": "2026-12-21", "time": "10:00"})
    assert job.req.kind == "prep" and job.req.title.startswith("Prep for")
    call = seen["plain"][0]
    assert "OES (Swinburne Online) meeting" in call["request"] and "Kari Lee" in call["request"]
    assert "1 of Aaron's meeting notes and 1 of his emails" in call["request"]
    assert "pilot the new rubric" in call["system"]          # the meeting note
    assert "3 and 10 Feb" in call["system"]                  # the email
    assert "Sale!" not in call["system"] and "Nothing to do with it" not in call["system"]
    note = outputs.path_for(job.id).read_text(encoding="utf-8")
    assert 'calendar_as: "oes"' in note and "prep_sources: 2" in note


def test_a_meeting_with_nothing_found_says_so(world, monkeypatch):
    seen = _models(monkeypatch)
    job = _start({"text": "Catch-up with Priya", "source": "calendar", "date": "2026-12-21"})
    assert job.req.kind == "prep"
    assert "No related meeting notes or emails were found" in seen["plain"][0]["request"]
