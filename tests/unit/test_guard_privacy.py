"""The Guard's privacy check (constitution Article 3).

data.work-local: work email, Teams and work calendar content goes to local
models only. Aaron, 13 Dec 2026: when a request holds such content, switch to
the local model rather than refuse.

data.vault-work-notes: work notes already in the vault (01_Cadence/Daily,
03_Meetings) may reach cloud models (Aaron, 23 Nov 2026); each such call is
logged.

Also data.local-only-mode: until 13 Dec 2026 a forced model key reached a
cloud provider even with LLM_LOCAL_ONLY=1.
"""

from __future__ import annotations

import asyncio

import pytest

from orchestrator import guard

DAILY = {"file": "01_Cadence/Daily/2026/12-December/2026-12-12.md", "collection": "obsidian_vault",
         "source_agent": "local_data", "text": "Met the Dean about the OLA roster."}
MEETING = {"file": "03_Meetings/2026-12-10 Portfolio.md", "collection": "obsidian_vault"}
PERSONAL = {"file": "02_Projects/House build.md", "collection": "obsidian_vault"}
DRIVE = {"file": "drive/WijerCo/Pricing.md", "collection": "obsidian_vault"}
KNOWLEDGE = {"file": "wijerco-services.md", "collection": "wijerco_knowledge"}
WEB = {"file": "https://example.com/teqsa", "source_agent": "search"}
OUTLOOK = {"text": "Re: unit allocations", "data_class": "work", "origin": "outlook"}


@pytest.mark.parametrize("chunk, expected", [
    (DAILY, ("work", "vault")),
    (MEETING, ("work", "vault")),
    (PERSONAL, ("personal", "vault")),
    (DRIVE, ("wijerco", "vault")),
    (KNOWLEDGE, ("wijerco", "wijerco_knowledge")),
    (WEB, ("public", "web")),
    (OUTLOOK, ("work", "outlook")),
    ({"file": "01_Cadence\\Daily\\2026\\note.md", "collection": "obsidian_vault"}, ("work", "vault")),
])
def test_classify(chunk, expected):
    assert guard.classify(chunk) == expected


def _cloud_key() -> str:
    from orchestrator.llm_registry import MODELS
    return next(k for k, v in MODELS.items() if v.provider != "ollama")


def test_outside_any_scope_nothing_is_held(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    guard.note_context([OUTLOOK])  # no scope: ignored
    assert guard.requires_local() is False


def test_vault_work_notes_may_go_to_the_cloud_and_are_logged(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    from orchestrator.llm_registry import local_only

    with guard.scope("test"):
        guard.note_context([DAILY, PERSONAL])
        assert local_only() is False
        guard.on_model_call("google", "google/gemini")
        guard.on_model_call("anthropic", "anthropic/claude")  # logged once per request
    rows = guard.events(kind="privacy")
    assert len(rows) == 1
    assert rows[0]["rule"] == "data.vault-work-notes" and rows[0]["result"] == "allowed"


def test_local_model_calls_are_not_logged(monkeypatch):
    with guard.scope("test"):
        guard.note_context([DAILY])
        guard.on_model_call("ollama", "ollama/llama3")
    assert guard.events(kind="privacy") == []


def test_work_content_from_outside_the_vault_switches_to_local(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    from orchestrator.llm_registry import available_models, local_only

    with guard.scope("test"):
        guard.note_context([PERSONAL, OUTLOOK])
        assert local_only() is True
        assert {v.provider for v in available_models().values()} == {"ollama"}
    rows = guard.events(kind="privacy")
    assert rows[0]["rule"] == "data.work-local" and rows[0]["result"] == "local_only"
    assert local_only() is False  # the next request starts clean


def test_a_forced_cloud_model_is_ignored_while_work_content_is_held(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    from orchestrator.token_optimizer import pick_model

    key = _cloud_key()
    assert pick_model("hello", force_model_key=key).model.provider != "ollama"
    with guard.scope("test"):
        guard.note_context([OUTLOOK])
        assert pick_model("hello", force_model_key=key).model.provider == "ollama"


def test_independent_mode_ignores_a_forced_cloud_model(monkeypatch):
    """data.local-only-mode: the model picker could reach a cloud model before."""
    monkeypatch.setenv("LLM_LOCAL_ONLY", "1")
    from orchestrator.token_optimizer import pick_model

    assert pick_model("hello", force_model_key=_cloud_key()).model.provider == "ollama"


def test_child_tasks_share_the_request_scope(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)

    async def child():
        guard.note_context([OUTLOOK])

    async def request():
        with guard.scope("test"):
            await asyncio.create_task(child())
            return guard.requires_local()

    assert asyncio.run(request()) is True


def test_each_http_request_gets_its_own_scope(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from orchestrator.llm_registry import local_only

    app = FastAPI()
    app.add_middleware(guard.ScopeMiddleware)

    @app.get("/ask")
    async def ask(work: bool = False):
        if work:
            guard.note_context([OUTLOOK])
        return {"route": guard.current_route(), "local": local_only()}

    client = TestClient(app)
    assert client.get("/ask?work=true").json() == {"route": "http:/ask", "local": True}
    assert client.get("/ask").json() == {"route": "http:/ask", "local": False}


def test_rag_node_records_what_it_retrieved(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    from orchestrator import graph

    async def fake_gather(query, **kw):
        return [("local_data", [OUTLOOK, PERSONAL], None, 1.0)]

    monkeypatch.setattr(graph, "gather_agents", fake_gather)

    async def run():
        with guard.scope("test"):
            await graph.rag_node({"query": "unit allocations", "errors": []})
            return guard.requires_local()

    assert asyncio.run(run()) is True


def test_tool_turn_with_work_content_answers_locally_without_tools(monkeypatch):
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    from orchestrator import agent_executor, fallback_chain

    async def tools():
        return [{"name": "create_content_production", "input_schema": {}}], {}

    used = []

    async def local_stream(user, system, history, max_tier=3):
        used.append("stream_with_fallback")
        yield {"type": "end", "done": True}

    monkeypatch.setattr(agent_executor, "get_available_tools", tools)
    monkeypatch.setattr(fallback_chain, "stream_with_fallback", local_stream)

    async def run():
        with guard.scope("test"):
            guard.note_context([OUTLOOK])
            return [ev async for ev in agent_executor.run_agentic_turn("q", "s")]

    assert asyncio.run(run()) == [{"type": "end", "done": True}]
    assert used == ["stream_with_fallback"]


def test_each_daemon_task_runs_in_its_own_scope(monkeypatch):
    from orchestrator import daemon

    seen = []

    async def fake_dispatch(task):
        seen.append(guard.current_route())
        guard.note_context([OUTLOOK])
        return {"ok": True}

    monkeypatch.setattr(daemon, "_dispatch_agent", fake_dispatch)
    asyncio.run(daemon.run_task({"type": "agent", "task_id": "abcdef123"}))
    asyncio.run(daemon.run_task({"type": "agent", "task_id": "zzzz9999"}))
    assert seen == ["daemon:agent:abcdef12", "daemon:agent:zzzz9999"]
    assert guard.requires_local() is False
