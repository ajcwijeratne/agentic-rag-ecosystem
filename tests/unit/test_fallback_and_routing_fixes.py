"""Regression tests for LLM fallback chain, streaming safety, budget cap,
graph agent headers & concurrent wait, and daemon atomic state / crash recovery."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
import respx


@pytest.mark.asyncio
async def test_stream_with_fallback_local_only_emits_actual_local_metadata(monkeypatch):
    from orchestrator import fallback_chain, multi_llm

    monkeypatch.setenv("LLM_LOCAL_ONLY", "1")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3")

    async def fake_stream(user_message, system_prompt="", history=None, model_key=None):
        assert model_key == "ollama/llama3"
        yield "local "
        yield "reply"

    monkeypatch.setattr(multi_llm, "stream_model", fake_stream)

    events = [
        ev async for ev in fallback_chain.stream_with_fallback(
            "Explain TEQSA",
            force_model_key="anthropic/claude-sonnet-5-5",
        )
    ]
    token_events = [e for e in events if not e["done"]]
    done_event = events[-1]
    assert [e["token"] for e in token_events] == ["local ", "reply"]
    assert all(e["model_key"] == "ollama/llama3" for e in token_events)
    assert done_event["done"] is True
    assert done_event["model_key"] == "ollama/llama3"
    assert done_event["provider"] == "ollama"
    assert done_event["cost_usd"] == 0.0


@pytest.mark.asyncio
async def test_stream_with_fallback_unknown_force_model_key_does_not_keyerror(monkeypatch):
    from orchestrator import fallback_chain, multi_llm

    monkeypatch.setenv("LLM_LOCAL_ONLY", "1")

    async def fake_stream(user_message, system_prompt="", history=None, model_key=None):
        yield "safe"

    monkeypatch.setattr(multi_llm, "stream_model", fake_stream)

    events = [
        ev async for ev in fallback_chain.stream_with_fallback(
            "Hello",
            force_model_key="nonexistent/bogus-model",
        )
    ]
    assert events[-1]["done"] is True
    assert events[-1]["model_key"] == "ollama/llama3"


@pytest.mark.asyncio
async def test_stream_with_fallback_never_concatenates_retry_after_partial_yield(monkeypatch):
    from orchestrator import fallback_chain, multi_llm

    monkeypatch.setenv("LLM_LOCAL_ONLY", "0")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-a-real-looking-key-000000")
    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaSy-a-real-looking-key-000000")
    fallback_chain._FAILED_PROVIDERS.clear()

    calls: list[str] = []

    async def midstream_crash(user_message, system_prompt="", history=None, model_key=None):
        calls.append(model_key or "")
        yield "Partial first answer..."
        raise RuntimeError("503 service unavailable mid-stream")

    monkeypatch.setattr(multi_llm, "stream_model", midstream_crash)

    events = [
        ev async for ev in fallback_chain.stream_with_fallback("Draft a proposal")
    ]
    # Only ONE provider was called; no second provider output was concatenated!
    assert len(calls) == 1
    tokens = "".join(e["token"] for e in events)
    assert tokens == "Partial first answer..."
    assert events[-1]["done"] is True
    assert events[-1].get("interrupted") is True
    assert "Stream interrupted" in (events[-1].get("error") or "")


@pytest.mark.asyncio
async def test_monthly_budget_cap_redirects_paid_cloud_calls_to_local_or_raises(monkeypatch, tmp_path):
    from orchestrator import cost_tracker, fallback_chain, multi_llm

    ledger = tmp_path / "cost_log.jsonl"
    now = time.time()
    ledger.write_text(json.dumps({"timestamp": now, "cost_usd": 52.0}) + "\n", encoding="utf-8")
    monkeypatch.setattr(cost_tracker, "LOG_PATH", ledger)
    monkeypatch.setenv("MONTHLY_BUDGET_USD", "50")
    monkeypatch.setenv("LLM_LOCAL_ONLY", "0")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-a-real-looking-key-000000")
    fallback_chain._FAILED_PROVIDERS.clear()

    called_models: list[str] = []

    async def fake_call_model(**kw):
        called_models.append(kw.get("force_model_key"))
        return multi_llm.LLMResponse(
            content="local fallback under cap",
            model_key="ollama/llama3",
            model_label="Llama 3 8B (local)",
            provider="ollama",
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.0,
            latency_ms=12,
            task_type="advisory",
        )

    monkeypatch.setattr(fallback_chain, "call_model", fake_call_model)

    # Default behaviour at cap: route to local free Ollama instead of spending over US$50
    resp = await fallback_chain.call_with_fallback(
        "Strategic analysis",
        force_model_key="anthropic/claude-sonnet-5-5",
    )
    assert resp.provider == "ollama" and resp.cost_usd == 0.0
    assert called_models == ["ollama/llama3"]

    # Strict mode raises BudgetExceededError
    monkeypatch.setenv("BUDGET_STRICT", "1")
    with pytest.raises(fallback_chain.BudgetExceededError):
        await fallback_chain.call_with_fallback(
            "Strategic analysis",
            force_model_key="anthropic/claude-sonnet-5-5",
        )


@pytest.mark.asyncio
@respx.mock
async def test_graph_fetch_agent_sends_api_key_and_gather_waits_concurrently(monkeypatch):
    from orchestrator import graph

    monkeypatch.setenv("API_KEY", "secret-operator-key")
    route = respx.post("http://agent.test/retrieve").mock(
        return_value=httpx.Response(200, json={"chunks": [{"text": "ok", "file": "a.md"}]})
    )
    name, chunks, err, _ = await graph._fetch_agent("local_data", "http://agent.test", "hello")
    assert err is None and len(chunks) == 1
    assert route.calls[0].request.headers.get("X-API-Key") == "secret-operator-key"

    # Concurrent optional + essential deadlines: optional=0.08s, essential=0.20s
    # Total wall time must be ~0.20s (concurrent), NOT ~0.28s+ (sequential).
    async def fake_fetch(agent_name, base, query):
        if agent_name == "local_data":
            await asyncio.sleep(0.12)
            return agent_name, [{"text": "vault hit"}], None, 120.0
        await asyncio.sleep(0.50)  # optional slow agent — should cancel at 0.06s
        return agent_name, [], None, 500.0

    monkeypatch.setattr(graph, "_fetch_agent", fake_fetch)
    t0 = time.perf_counter()
    results = await graph.gather_agents(
        "test",
        timeout=0.06,
        essential=("local_data",),
        essential_timeout=0.25,
    )
    elapsed = time.perf_counter() - t0
    by_agent = {r[0]: r for r in results}
    assert by_agent["local_data"][2] is None
    assert len(by_agent["local_data"][1]) == 1
    assert "timed out" in (by_agent["cloud"][2] or "")
    assert elapsed < 0.23


def test_daemon_atomic_save_preserves_mid_cycle_pause_and_recovers_stranded_doing(tmp_path, monkeypatch):
    from orchestrator import daemon, operating
    import importlib

    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    importlib.reload(operating)
    monkeypatch.setattr(daemon, "STATE_PATH", tmp_path / "daemon_state.json")
    monkeypatch.setattr(daemon, "LOG_PATH", tmp_path / "daemon.jsonl")

    # 1. Cycle loads unpaused state; operator calls pause() mid-cycle; cycle saves state
    daemon.save_state({"paused": False, "cycles": 1}, preserve_pause=False)
    cycle_snapshot = daemon.load_state()
    assert cycle_snapshot["paused"] is False

    daemon.pause(actor="cockpit")
    assert daemon.load_state()["paused"] is True

    # Cycle finishes and calls save_state(cycle_snapshot) — pause MUST NOT be overwritten!
    cycle_snapshot["cycles"] = 2
    daemon.save_state(cycle_snapshot)
    after = daemon.load_state()
    assert after["paused"] is True
    assert after["paused_by"] == "cockpit"
    assert after["cycles"] == 2

    # 2. Startup recovery sweep resets stranded 'doing' tasks
    t1 = operating.add_task(None, "Interrupted attempt 1", type="agent", status="doing",
                            meta={"daemon": {"attempts": 1}})
    t2 = operating.add_task(None, "Interrupted max attempts", type="agent", status="doing",
                            meta={"daemon": {"attempts": daemon.MAX_ATTEMPTS}})
    recovered = daemon.recover_stranded_doing_tasks()
    assert recovered == 2
    tasks = {t["task_id"]: t for t in operating.list_tasks(limit=10)}
    assert tasks[t1]["status"] == "todo"
    assert tasks[t2]["status"] == "blocked"


@pytest.mark.asyncio
async def test_multi_llm_passes_timeout_and_closes_sdk_clients(monkeypatch):
    import anthropic
    import openai
    from orchestrator import multi_llm

    monkeypatch.setenv("LLM_TIMEOUT_S", "42")
    closed: list[tuple[str, float]] = []

    class _FakeAnthropic:
        def __init__(self, **kw):
            self.timeout = kw.get("timeout")
            self.messages = self

        async def create(self, **kw):
            blk = type("B", (), {"type": "text", "text": "ok-claude"})()
            usage = type("U", (), {"input_tokens": 5, "output_tokens": 2})()
            return type("R", (), {"content": [blk], "usage": usage})()

        async def close(self):
            closed.append(("anthropic", self.timeout))

    class _FakeOpenAI:
        def __init__(self, **kw):
            self.timeout = kw.get("timeout")
            self.chat = type("C", (), {"completions": self})()

        async def create(self, **kw):
            msg = type("M", (), {"content": "ok-gpt"})()
            choice = type("Ch", (), {"message": msg})()
            usage = type("U", (), {"prompt_tokens": 4, "completion_tokens": 3})()
            return type("R", (), {"choices": [choice], "usage": usage})()

        async def close(self):
            closed.append(("openai", self.timeout))

    monkeypatch.setattr(anthropic, "AsyncAnthropic", _FakeAnthropic)
    monkeypatch.setattr(openai, "AsyncOpenAI", _FakeOpenAI)

    t1, _, _ = await multi_llm._call_anthropic("claude-sonnet-5-5", "s", "u", [], 100)
    t2, _, _ = await multi_llm._call_openai("gpt-4.1", "s", "u", [], 100)
    assert t1 == "ok-claude" and t2 == "ok-gpt"
    assert closed == [("anthropic", 42.0), ("openai", 42.0)]
