"""Phase C, slice 1: Apex's voice uses the second brain.

Finding 4 (13 Dec 2026): voice never called recall or read records, so a
spoken "what is due this week?" could not be answered. These tests cover the
one context builder, the persona file, "remember" and "forget" by voice and on
Aaron's other channels, the records tier in recall, and the claim check on
spoken answers.

Every test isolates the semantic store, episodic recall, project memory,
records and the ledger, so nothing can write into live memory.
"""

from __future__ import annotations

import importlib
from datetime import datetime, timezone

import pytest

NOW = datetime(2026, 11, 23, 1, 0, tzinfo=timezone.utc)  # Monday 12:00 in Melbourne


class _Store:
    def __init__(self):
        self.added, self.deleted, self.entries = [], [], []

    async def add(self, entity, content, source="test"):
        self.added.append((entity, content, source))
        self.entries.append(type("E", (), {"id": f"id-{len(self.entries)}", "content": content})())
        return "test-id"

    async def recall(self, query, top_k=5, entity=None):
        return [e for e in self.entries if e.id not in self.deleted]

    async def delete(self, entry_id):
        self.deleted.append(entry_id)


@pytest.fixture()
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    store = _Store()
    ms = importlib.import_module("memory.memory_store")
    monkeypatch.setattr(ms, "store", store)

    async def _no_episodes(query, top_k=3):
        return []

    monkeypatch.setattr(importlib.import_module("memory.episodic"), "recall_episodes", _no_episodes)
    from orchestrator import operating, records
    importlib.reload(operating)
    monkeypatch.setattr(records, "DB_PATH", tmp_path / "records.db")
    from orchestrator import voice_commands
    voice_commands._pending.clear()
    return {"store": store, "operating": operating, "records": records}


def _seed_records(records, data_class="personal"):
    records.upsert_record("commitment", "c1", title="Send the workshop agenda", data_class=data_class,
                          owner="me", counterparty="Person A", due_at="2026-11-27")
    records.upsert_record("commitment", "c2", title="Board paper", data_class=data_class,
                          owner="me", due_at="2026-12-20")
    records.upsert_record("commitment", "c3", title="Signed contract", data_class=data_class,
                          owner="other", counterparty="Person B")
    records.upsert_record("meeting", "m1", title="Board prep", data_class=data_class,
                          start_at="2026-11-23T15:00:00+11:00")
    records.upsert_record("meeting", "m2", title="Deakin review", data_class=data_class,
                          start_at="2026-11-26T10:00:00+11:00")


# ---------------------------------------------------------------------------
# Persona
# ---------------------------------------------------------------------------

def test_persona_file_is_the_voice_prompt():
    from orchestrator import persona, voice

    sections = persona.load()
    assert set(sections) == {"identity", "speaking"}
    text = persona.PERSONA_PATH.read_text(encoding="utf-8")
    assert "Aaron Wijeratne's assistant" in text
    prompt = voice.voice_system_prompt()
    assert "Aaron Wijeratne's assistant" in prompt
    assert str(voice.VOICE_MAX_SENTENCES) in prompt and "{max_sentences}" not in prompt
    assert "{name}" not in prompt and voice.VOICE_ASSISTANT_NAME in prompt


def test_persona_falls_back_when_the_file_is_missing(tmp_path):
    from orchestrator import persona

    text = persona.persona("speaking", path=tmp_path / "missing.md", max_sentences=2)
    assert "read aloud" in text and "2 short sentences" in text


def test_voice_persona_setting_is_no_longer_read(monkeypatch):
    from orchestrator import voice

    monkeypatch.setenv("VOICE_PERSONA", "Be a pirate.")
    voice = importlib.reload(voice)
    assert "pirate" not in voice.voice_system_prompt()


# ---------------------------------------------------------------------------
# Records and recall
# ---------------------------------------------------------------------------

def test_records_brief_holds_what_is_due_this_week(brain):
    from orchestrator.context_builder import records_brief

    _seed_records(brain["records"])
    text, used = records_brief(now=NOW)
    assert "Send the workshop agenda" in text and "Friday 27 November" in text
    assert "Board prep" in text and "Deakin review" in text
    assert "Waiting on Person B: Signed contract" in text
    assert "Board paper" not in text  # due next month, not this week
    assert len(used) >= 4


def test_records_brief_says_when_nothing_is_on(brain):
    from orchestrator.context_builder import records_brief

    text, used = records_brief(now=NOW)
    assert "nothing due" in text and used == []


async def test_recall_has_a_records_tier_and_keeps_labels(brain):
    from memory.recall import recall

    _seed_records(brain["records"])
    hits = await recall("workshop agenda for Person A", k=8)
    rec = [h for h in hits if h["store"] == "records"]
    assert rec and "Send the workshop agenda" in rec[0]["content"]
    assert rec[0]["data_class"] == "personal"


async def test_recall_never_returns_a_forgotten_fact(brain):
    from memory.recall import recall

    op = brain["operating"]
    mid = op.add_project_memory("general", "The board meets in March", source="aaron",
                                meta={"kind": "stated"})
    assert any("board meets" in h["content"] for h in await recall("when does the board meet", k=5))
    op.forget_project_memory(mid, channel="test")
    assert not any("board meets" in (h["content"] or "") for h in await recall("when does the board meet", k=5))
    assert all(r["memory_id"] != mid for r in op.list_project_memory(include_evidence=True))
    assert op.restore_project_memory(mid)
    assert any(r["memory_id"] == mid for r in op.list_project_memory())


# ---------------------------------------------------------------------------
# One context builder
# ---------------------------------------------------------------------------

async def test_spoken_context_carries_persona_memory_records_and_chunks(brain):
    from orchestrator.context_builder import build_spoken

    _seed_records(brain["records"])
    brain["operating"].add_project_memory("general", "Aaron prefers agendas two days ahead",
                                          source="aaron", meta={"kind": "stated"})
    built = await build_spoken("what agendas are due", [{"text": "Workshops run monthly.", "file": "kb/w.md"}],
                               name="Apex", max_sentences=3, now=NOW)
    s = built["system"]
    assert s.index("Aaron Wijeratne's assistant") < s.index("agendas two days ahead") \
        < s.index("Send the workshop agenda") < s.index("Workshops run monthly.") < s.index("read aloud")


async def test_work_records_keep_a_spoken_answer_local(brain):
    from orchestrator import guard
    from orchestrator.context_builder import build_spoken

    _seed_records(brain["records"], data_class="work")
    with guard.scope("voice-test"):
        await build_spoken("what is due", [], name="Apex", max_sentences=3, now=NOW)
        assert guard.requires_local() is True
    brain["records"].DB_PATH.unlink()
    _seed_records(brain["records"])
    with guard.scope("voice-test"):
        await build_spoken("what is due", [], name="Apex", max_sentences=3, now=NOW)
        assert guard.requires_local() is False


def _fake_stream(tokens, seen):
    async def stream_with_fallback(user_message, system_prompt, history=None, force_model_key=None, **kw):
        seen["system"] = system_prompt
        for tok in tokens:
            yield {"token": tok}
        yield {"done": True, "model_key": "fake/model", "cost_usd": 0.0}
    return stream_with_fallback


async def _speak(monkeypatch, query, tokens):
    from orchestrator import fallback_chain, voice

    seen: dict = {}
    monkeypatch.setattr(fallback_chain, "stream_with_fallback", _fake_stream(tokens, seen))
    monkeypatch.setattr(voice, "add_voice_turn", lambda *a, **k: None)
    events = [e async for e in voice.stream_spoken_answer(query, "t-brain", force_route="ui")]
    return seen, [e["text"] for e in events if e["type"] == "speak"], events[-1]


async def test_voice_answers_what_is_due_this_week_from_records(brain, monkeypatch):
    """The plan's Phase C check: voice answers what is due this week from records."""
    from orchestrator import records

    _seed_records(brain["records"])
    real_week = records.week
    monkeypatch.setattr(records, "week", lambda now=None, days=7: real_week(now=NOW, days=days))
    seen, spoken, final = await _speak(
        monkeypatch, "what is due this week",
        ["You owe Person A the workshop agenda ", "by Thursday. "])
    assert "Send the workshop agenda" in seen["system"] and "Deakin review" in seen["system"]
    assert final["type"] == "answer" and "workshop agenda" in final["answer"]


# ---------------------------------------------------------------------------
# Spoken claim check
# ---------------------------------------------------------------------------

async def test_a_spoken_claim_is_never_said(brain, monkeypatch):
    from orchestrator import guard, voice

    seen, spoken, final = await _speak(
        monkeypatch, "did you email Person A",
        ["I've sent the agenda to Person A. ", "I have also emailed Person B. ", "Anything else?"])
    joined = " ".join(spoken)
    assert "sent the agenda" not in joined and "emailed Person B" not in joined
    assert spoken[0].startswith(voice.SPOKEN_CORRECTION) and joined.count(voice.SPOKEN_CORRECTION) == 1
    assert "Anything else?" in joined
    assert guard.CORRECTION.strip() in final["answer"]
    assert guard.events(rule="conduct.never-claim-action")


async def test_an_ordinary_spoken_answer_is_untouched(brain, monkeypatch):
    from orchestrator import voice

    _, spoken, final = await _speak(monkeypatch, "what is a sprint",
                                    ["A sprint is a two week audit. ", "I can draft the email."])
    assert voice.SPOKEN_CORRECTION not in " ".join(spoken)
    assert "[Guard" not in final["answer"]


# ---------------------------------------------------------------------------
# Remember and forget by voice
# ---------------------------------------------------------------------------

async def test_remember_by_voice_is_aarons_word(brain):
    from orchestrator import guard
    from orchestrator.voice import _direct_answer

    out = await _direct_answer("Apex, remember that the board meets in March", "t-rem")
    assert out["answer"] == "Remembered: the board meets in March"
    rows = brain["operating"].list_project_memory()
    assert rows[0]["source"] == "aaron" and rows[0]["meta"]["channel"] == "voice"
    assert rows[0]["meta"]["kind"] == "stated"
    assert guard.events(rule="memory.aaron-word")


async def test_forget_by_voice_reads_back_and_waits_for_yes(brain):
    from orchestrator import guard
    from orchestrator.voice import _direct_answer

    op = brain["operating"]
    await _direct_answer("Apex, remember that the board meets in March", "t-f")
    op.add_project_memory("general", "Deakin review meetings are held on Tuesdays", source="operator")

    ask = await _direct_answer("Apex, forget that the board meets in March", "t-f")
    assert ask["answer"].startswith("Forget this: the board meets in March?")
    assert any("board meets" in r["content"] for r in op.list_project_memory())  # nothing gone yet

    done = await _direct_answer("yes", "t-f")
    assert done["answer"] == "Forgotten: the board meets in March"
    contents = [r["content"] for r in op.list_project_memory()]
    assert "the board meets in March" not in contents
    assert "Deakin review meetings are held on Tuesdays" in contents
    assert brain["store"].deleted, "the semantic copy should go too"
    assert guard.events(rule="memory.aaron-forgets")


async def test_forget_by_voice_can_be_declined(brain):
    from orchestrator.voice import _direct_answer

    await _direct_answer("Apex, remember that the board meets in March", "t-n")
    await _direct_answer("forget that the board meets in March", "t-n")
    assert (await _direct_answer("no", "t-n"))["answer"] == "Cancelled."
    assert any("board meets" in r["content"] for r in brain["operating"].list_project_memory())


async def test_forget_with_no_match_changes_nothing(brain):
    from orchestrator.voice import _direct_answer
    from orchestrator.voice_commands import _pending

    brain["operating"].add_project_memory("general", "Deakin review meetings are held on Tuesdays")
    out = await _direct_answer("forget that the budget is forty thousand", "t-x")
    assert out["answer"].startswith("I don't have anything")
    assert "t-x" not in _pending


async def test_forget_it_is_not_a_command(brain):
    from orchestrator.inbox import classify_inbox
    from orchestrator.voice import memory_command

    assert await memory_command("forget it", "t-i") is None
    assert classify_inbox("forget it") != "forget"
    assert classify_inbox("Apex, forget about the March board date") == "forget"


# ---------------------------------------------------------------------------
# Forget on Aaron's other channels
# ---------------------------------------------------------------------------

async def test_forget_on_telegram_and_refused_from_an_agent(brain):
    from orchestrator.inbox import InboxMessage, inbox

    op = brain["operating"]
    op.add_project_memory("general", "The board meets in March", source="aaron", meta={"kind": "stated"})

    refused = await inbox(InboxMessage(channel="cowork", text="forget that the board meets in March"))
    assert refused["ok"] is False and "Only Aaron" in refused["message"]
    assert any("board meets" in r["content"] for r in op.list_project_memory())

    done = await inbox(InboxMessage(channel="telegram", text="forget that the board meets in March"))
    assert done["ok"] is True and done["message"] == "Forgotten: The board meets in March"
    assert not op.list_project_memory()


async def test_a_loose_forget_does_not_remove_the_wrong_fact(brain):
    from orchestrator.inbox import InboxMessage, inbox

    op = brain["operating"]
    op.add_project_memory("general", "The board meets in March", source="aaron", meta={"kind": "stated"})
    out = await inbox(InboxMessage(channel="telegram", text="forget that the Deakin board budget is approved"))
    assert out["ok"] is False
    assert op.list_project_memory()


def test_the_persona_is_protected_like_the_constitution():
    """change.only-aaron-amends: no agent or proposal may rewrite who Apex is."""
    from orchestrator import guard

    assert guard.protected_path("constitution/apex-persona.md")
    assert guard.protected_path(r"constitution\apex-persona.md")
