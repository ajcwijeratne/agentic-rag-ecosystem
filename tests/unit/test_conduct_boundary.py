"""Constitution rule conduct.never-claim-action.

On 4 Sep 2026 an agent answered "I have sent a password reset email to your
student account", which it had not done and cannot do. The output boundary
in wijerco_agent._build_system_prompt says agents draft and never claim to
have acted. This test keeps that section in every department prompt, with a
specialist loaded and without one.
"""

from __future__ import annotations

import pytest

from orchestrator.wijerco_agent import _DEPT_FILE, _build_system_prompt

BOUNDARY = "never state or imply that you have taken an action"


@pytest.mark.parametrize("department", sorted(_DEPT_FILE))
def test_every_department_prompt_carries_the_boundary(department):
    assert BOUNDARY in _build_system_prompt(department).lower()


def test_boundary_survives_a_specialist_role():
    prompt = _build_system_prompt("academic_affairs_registry", subagent="academic-integrity-officer")
    assert "Academic Integrity Officer" in prompt
    assert BOUNDARY in prompt.lower()


def test_spoken_answers_are_framed_as_aarons_assistant(monkeypatch):
    """Constitution rule identity.serves-aaron, for voice."""
    import importlib

    from orchestrator import voice

    monkeypatch.delenv("VOICE_PERSONA", raising=False)
    voice = importlib.reload(voice)
    assert "Aaron" in voice.voice_system_prompt()
