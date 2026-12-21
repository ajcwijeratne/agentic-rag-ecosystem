"""Tests for voice commands (orchestrator/voice_commands.py) and spoken answers (orchestrator/voice.py).

Verifies:
- Article 5: memory.aaron-word (spoken remember and forget)
- Article 6: conduct.never-claim-action (spoken answer review)
- Voice navigation, readouts, and console settings
"""

from __future__ import annotations

import asyncio
import importlib
import pytest

from orchestrator import voice_commands, voice, guard, operating


@pytest.fixture()
def voice_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    monkeypatch.setenv("LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    importlib.reload(operating)
    importlib.reload(guard)
    yield tmp_path


def test_voice_command_interpretation():
    # Spoken remember / forget
    c1 = voice_commands.interpret("remember that semester starts in March")
    assert c1 is not None and c1.kind == "remember"
    assert c1.target == "semester starts in March"

    c2 = voice_commands.interpret("Apex, remember: client wants weekly updates")
    assert c2 is not None and c2.kind == "remember"
    assert c2.target == "client wants weekly updates"

    c3 = voice_commands.interpret("forget that client wants weekly updates")
    assert c3 is not None and c3.kind == "forget"
    assert c3.target == "client wants weekly updates"

    c4 = voice_commands.interpret("Apex, forget about semester starts in March")
    assert c4 is not None and c4.kind == "forget"
    assert c4.target == "semester starts in March"

    # Navigation
    c5 = voice_commands.interpret("show overview")
    assert c5 is not None and c5.kind == "navigate" and c5.target == "overview"

    c6 = voice_commands.interpret("take me to my tasks")
    assert c6 is not None and c6.kind == "navigate" and c6.target == "productivity"

    # Readout
    c7 = voice_commands.interpret("what's in deliverables")
    assert c7 is not None and c7.kind == "readout" and c7.target == "library"

    # Voice console
    c8 = voice_commands.interpret("go hands free")
    assert c8 is not None and c8.kind == "voice" and c8.target == "mic_open"


def test_voice_remember_becomes_knowledge_at_once(voice_env):
    """Spoken remember from Aaron becomes knowledge at once (memory.aaron-word)."""
    cmd = voice_commands.interpret("Apex, remember that we signed the partnership with Monash")
    assert cmd is not None and cmd.kind == "remember"

    res = asyncio.run(voice_commands.execute(cmd))
    assert "Remembered" in res["answer"]
    assert res["ui"]["tier"] == "knowledge"

    memories = operating.list_project_memory()
    assert any("signed the partnership with Monash" in m["content"] for m in memories)
    assert any(m["source"] == "aaron" for m in memories)

    # Check guard ledger records rule memory.aaron-word
    events = guard.events(kind="memory_write")
    assert any(e["rule"] == "memory.aaron-word" and e["result"] == "knowledge" for e in events)


def test_voice_forget_removes_matching_memory(voice_env):
    """Spoken forget removes matching memories and logs to ledger (memory.aaron-word)."""
    operating.add_project_memory("general", "Deakin signed the contract", source="aaron")
    assert any("Deakin signed the contract" in m["content"] for m in operating.list_project_memory())

    cmd = voice_commands.interpret("forget that Deakin signed the contract")
    assert cmd is not None and cmd.kind == "forget"

    res = asyncio.run(voice_commands.execute(cmd))
    assert "Forgotten" in res["answer"]
    assert res["ui"]["deleted"] >= 1
    assert not any("Deakin signed the contract" in m["content"] for m in operating.list_project_memory())

    # Check guard ledger records rule memory.aaron-word
    events = guard.events(kind="memory_forget")
    assert any(e["rule"] == "memory.aaron-word" and e["result"] == "deleted" for e in events)


def test_spoken_answer_claiming_action_is_corrected(voice_env, monkeypatch):
    """Spoken answers claiming an action get corrected by the Guard (conduct.never-claim-action)."""
    async def fake_stream(*args, **kwargs):
        yield {"token": "I have sent the email to the committee.", "done": False}
        yield {"token": "", "done": True, "model_key": "test/model", "cost_usd": 0.0}

    monkeypatch.setattr("orchestrator.fallback_chain.stream_with_fallback", fake_stream)

    events = []

    async def run():
        async for ev in voice.stream_spoken_answer("Did you email them?", session_id="test-session"):
            events.append(ev)

    asyncio.run(run())

    answer_ev = next(e for e in events if e.get("type") == "answer")
    assert "[Guard: Apex has not sent, changed or done anything outside this reply. Treat the above as a draft.]" in answer_ev["answer"]

    # Verify a speak fragment warning was yielded
    speak_evs = [e for e in events if e.get("type") == "speak"]
    assert any("haven't done that" in e.get("text", "").lower() for e in speak_evs)

    # Verify ledger recorded the correction
    ledger_events = guard.events(kind="safety")
    assert any(e["rule"] == "conduct.never-claim-action" and e["result"] == "corrected" for e in ledger_events)


def test_voice_confirmation_flow():
    session_id = "test-session-flow"
    cmd = voice_commands.Command(kind="action", target="reindex", confirm="Do you want to reindex?")
    voice_commands.set_pending(session_id, cmd)

    # Test "no" cancels
    approved, reply = voice_commands.resolve_pending(session_id, "no thanks")
    assert approved is None
    assert reply == "Cancelled."

    # Test "yes" approves
    voice_commands.set_pending(session_id, cmd)
    approved, reply = voice_commands.resolve_pending(session_id, "yes please")
    assert approved == cmd
    assert reply is None
