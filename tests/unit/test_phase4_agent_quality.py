"""Phase 4, agent quality (29 Nov 2026).

What the week's logs showed, and the fix each test covers:
- every agent call ran on the cheapest model     -> model_policy (draft / client)
- the model list and prices dated from mid-2025  -> llm_registry rates
- "Run QA review" took 0.1 s and reviewed nothing -> QA on the way into review
- one game concept was created twice              -> open-title check
- Apex and the daemon advanced one production together -> advance lock
- one approval was recorded twice, 4 s apart      -> repeat decision is one
"""

from __future__ import annotations

import asyncio
import importlib
import json
from datetime import date, datetime, timedelta, timezone

import pytest


# ── Registry ────────────────────────────────────────────────────────────────

def test_registry_current_models_and_dated_prices():
    from orchestrator.llm_registry import MODELS

    for key in ("google/gemini-3.8-flash", "anthropic/claude-sonnet-5-6",
                "anthropic/claude-haiku-5-5", "anthropic/claude-opus-5-6"):
        assert key in MODELS
    assert "openai/gpt-4-turbo" not in MODELS and "openai/o1" not in MODELS

    flash = MODELS["google/gemini-3.8-flash"]
    assert flash.rates(on=date(2026, 12, 31)) == (0.75, 3.75)
    assert flash.rates(on=date(2027, 1, 1)) == (1.50, 7.50)

    haiku = MODELS["anthropic/claude-haiku-5-5"]
    assert haiku.rates(input_tokens=50_000) == (0.10, 0.50)
    assert haiku.rates(input_tokens=150_000) == (0.50, 2.50)
    assert haiku.estimated_cost_usd(1_000_000, 0) == pytest.approx(0.50)   # over 100k: long rate

    sonnet = MODELS["anthropic/claude-sonnet-5-6"]
    assert sonnet.estimated_cost_usd(1_000_000, 1_000_000) == pytest.approx(12.0)
    assert MODELS["deepseek/deepseek-chat"].model_id == "deepseek-flash"


# ── Model policy ────────────────────────────────────────────────────────────

@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "g" * 32)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a" * 32)
    monkeypatch.delenv("LLM_LOCAL_ONLY", raising=False)
    monkeypatch.delenv("AGENT_MODEL_DRAFT", raising=False)
    monkeypatch.delenv("AGENT_MODEL_CLIENT", raising=False)
    from orchestrator import cost_tracker
    monkeypatch.setattr(cost_tracker, "budget_status", lambda: {"level": "ok"})


def test_policy_jobs():
    from orchestrator.model_policy import job_for

    assert job_for("content_studio", "scriptwriter") == "draft"
    assert job_for("content_studio", "qa-brand-reviewer") == "client"
    assert job_for("marketing_sales", "quality-reviewer") == "client"
    assert job_for("research_intelligence", None, job="client") == "client"
    assert job_for("operations") == "draft"


def test_policy_models_and_when_it_steps_aside(keys, monkeypatch):
    from orchestrator import cost_tracker, model_policy

    assert model_policy.model_for("draft") == "google/gemini-3.8-flash"
    assert model_policy.model_for("client") == "anthropic/claude-sonnet-5-6"

    monkeypatch.setenv("AGENT_MODEL_DRAFT", "auto")
    assert model_policy.model_for("draft") is None
    monkeypatch.setenv("AGENT_MODEL_DRAFT", "google/gemini-2.5-flash")
    assert model_policy.model_for("draft") == "google/gemini-2.5-flash"
    monkeypatch.setenv("AGENT_MODEL_DRAFT", "made-up/model")
    assert model_policy.model_for("draft") is None

    monkeypatch.setenv("LLM_LOCAL_ONLY", "1")
    assert model_policy.model_for("client") is None
    monkeypatch.delenv("LLM_LOCAL_ONLY")

    monkeypatch.setattr(cost_tracker, "budget_status", lambda: {"level": "stop"})
    assert model_policy.model_for("client") is None

    monkeypatch.setattr(cost_tracker, "budget_status", lambda: {"level": "ok"})
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert model_policy.model_for("client") is None
    assert model_policy.describe()["client"]["in_use"] is False


class _Resp:
    def __init__(self, key, error=None):
        self.content = "answer" if not error else "[error]"
        self.model_key, self.model_label, self.provider = key or "auto", "m", "p"
        self.cost_usd, self.latency_ms, self.input_tokens, self.output_tokens = 0.0, 1, 1, 1
        self.error = error


def test_agent_call_uses_the_job_model_and_falls_back_once(keys, monkeypatch):
    from orchestrator import wijerco_agent

    calls = []

    async def fake_call(**kw):
        calls.append(kw["force_model_key"])
        if kw["force_model_key"] == "anthropic/claude-sonnet-5-6":
            return _Resp(kw["force_model_key"], error="overloaded")
        return _Resp(kw["force_model_key"])

    monkeypatch.setattr(wijerco_agent, "call_with_fallback", fake_call)
    monkeypatch.setattr(wijerco_agent, "_build_system_prompt", lambda *a, **k: "sys")
    monkeypatch.setattr(wijerco_agent.cost_tracker, "record", lambda **k: None)

    out = asyncio.run(wijerco_agent.call_wijerco_agent("content_studio", "q", subagent="scriptwriter"))
    assert calls == ["google/gemini-3.8-flash"] and out["model_job"] == "draft"

    calls.clear()
    out = asyncio.run(wijerco_agent.call_wijerco_agent("content_studio", "q", subagent="qa-brand-reviewer"))
    assert calls == ["anthropic/claude-sonnet-5-6", None]          # strong model failed, normal routing
    assert out["error"] is None and "overloaded" in out["policy_fallback"]

    calls.clear()
    asyncio.run(wijerco_agent.call_wijerco_agent("content_studio", "q", force_model_key="openai/gpt-4o"))
    assert calls == ["openai/gpt-4o"]                               # the caller's choice wins


def test_tool_turns_take_the_draft_model(keys, monkeypatch):
    from orchestrator import agent_executor

    monkeypatch.delenv("TOOL_MODEL_KEY", raising=False)
    assert agent_executor._pick_tool_model("q", "", 2, None) == "google/gemini-3.8-flash"
    assert agent_executor._pick_tool_model("q", "", 3, "anthropic/claude-sonnet-5-6") == "anthropic/claude-sonnet-5-6"
    assert agent_executor._pick_tool_model("q", "", 1, None) != "google/gemini-3.8-flash"   # above the cap


def test_gemini_signature_goes_back_with_the_tool_call():
    from openai.types.chat import ChatCompletion
    from orchestrator.agent_executor import _tool_call_for_history

    cc = ChatCompletion.model_validate({"id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"},
                            "extra_content": {"google": {"thought_signature": "SIG"}}}]}}]})
    out = _tool_call_for_history(cc.choices[0].message.tool_calls[0])
    assert out["extra_content"] == {"google": {"thought_signature": "SIG"}}
    assert out["function"] == {"name": "f", "arguments": "{}"}


def test_claude_answer_skips_thinking_blocks(monkeypatch):
    import anthropic
    from orchestrator import multi_llm

    class _Usage:
        input_tokens, output_tokens = 3, 4

    class _Block:
        def __init__(self, t, text=None):
            self.type = t
            if text is not None:
                self.text = text

    class _Msgs:
        async def create(self, **kw):
            r = type("R", (), {})()
            r.content = [_Block("thinking"), _Block("text", "Hello "), _Block("text", "there")]
            r.usage = _Usage()
            return r

    class _Client:
        def __init__(self, **kw):
            self.messages = _Msgs()

    monkeypatch.setattr(anthropic, "AsyncAnthropic", _Client)
    text, i, o = asyncio.run(multi_llm._call_anthropic("claude-sonnet-5-5", "s", "u", [], 100))
    assert (text, i, o) == ("Hello there", 3, 4)


# ── Productions ─────────────────────────────────────────────────────────────

@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    monkeypatch.setenv("MEDIA_DERIVED_ROOT", str(tmp_path / "derived"))
    monkeypatch.setenv("REMOTION_DIR", str(tmp_path / "missing-remotion"))
    from media import registry, render
    from orchestrator import governance, production

    for module in (registry, render, governance, production):
        importlib.reload(module)
    return production, governance


def test_open_title_is_not_created_twice(stores):
    production, _ = stores
    pid = production.create_production("Maya's Times Table Game", "home", "course_teaser")
    with pytest.raises(production.DuplicateProduction) as err:
        production.create_production("mayas times-table game!", "home", "proposal_walkthrough")
    assert err.value.existing["production_id"] == pid
    assert production.create_production("Maya's Times Table Game", "home", "course_teaser", allow_duplicate=True)
    production.transition(pid, "cancelled", "test")
    assert production.find_open_by_title("Maya's Times Table Game")["production_id"] != pid


def test_agent_tool_needs_a_fitting_format_and_reuses_the_open_one(stores):
    production, _ = stores
    from orchestrator import agent_executor

    out = json.loads(asyncio.run(agent_executor._execute_local_tool("create_content_production", {"title": "A game"})))
    assert out["created"] is False and "do not create a production" in out["error"]
    first = json.loads(asyncio.run(agent_executor._execute_local_tool(
        "create_content_production", {"title": "Term 1 teaser", "format": "course_teaser"})))
    again = json.loads(asyncio.run(agent_executor._execute_local_tool(
        "create_content_production", {"title": "Term 1 Teaser", "format": "linkedin_short"})))
    assert again["created"] is False and again["production"]["production_id"] == first["production_id"]


def test_second_advance_is_busy_not_run_twice(stores, monkeypatch):
    production, _ = stores
    pid = production.create_production("Lock test", "demo", "linkedin_short")
    runs = []

    async def fake_agent(**kw):
        runs.append(kw["subagent"])
        await asyncio.sleep(0.05)
        return {"answer": "{}"}

    monkeypatch.setattr(production, "call_wijerco_agent", fake_agent)

    async def both():
        return await asyncio.gather(production.advance(pid, "daemon"), production.advance(pid, "chat"))

    a, b = asyncio.run(both())
    assert sorted([bool(a.get("busy")), bool(b.get("busy"))]) == [False, True]
    assert runs == ["brief-builder"]
    assert production.get_production(pid)["state"] == "brief"
    assert not asyncio.run(production.advance(pid, "chat")).get("busy")   # the lock was released


def test_qa_runs_on_the_way_into_review_and_catches_up(stores, monkeypatch):
    production, governance = stores
    assert ("render", "review") in production._TRANSITION_AGENTS
    assert ("review", "publish") not in production._TRANSITION_AGENTS
    seen = []

    async def fake_agent(**kw):
        seen.append(kw["subagent"])
        if kw["subagent"] == "qa-brand-reviewer":
            return {"answer": json.dumps({"verdict": "pass with edits", "issues": ["Check the claim in scene 2"]})}
        return {"answer": "{}"}

    monkeypatch.setattr(production, "call_wijerco_agent", fake_agent)
    pid = production.create_production("Old review", "demo", "linkedin_short")
    production.update_production(pid, state="review")              # reached review before the fix
    out = asyncio.run(production.advance(pid, "daemon"))
    assert seen == ["qa-brand-reviewer"] and out.get("blocked")       # reviewed, then the gate waits
    prod = production.get_production(pid)
    assert governance.qa_summary(prod).startswith("verdict: pass with edits")
    items = [i for i in governance.pending()["items"] if i.get("production_id") == pid]
    assert items and all("pass with edits" in i["qa"] for i in items)
    asyncio.run(production.advance(pid, "daemon"))
    assert seen == ["qa-brand-reviewer"]                              # not reviewed twice


def test_repeat_decision_is_one_decision(stores):
    _, governance = stores
    first = governance.approve("generated_image", "p1", actor="phone")
    again = governance.approve("generated_image", "p1", actor="phone")
    assert again.get("duplicate") and again["id"] == first["id"]
    assert len(governance.list_approvals("p1")) == 1
    governance.approve("generated_image", "p1", actor="phone", status="rejected")
    assert len(governance.list_approvals("p1")) == 2


def test_qa_summary_shapes():
    from orchestrator.governance import qa_summary

    assert qa_summary({"review": {}}) is None
    assert qa_summary({"review": {"_raw": "Looks fine.\n\nTwo small edits."}}) == "Looks fine. Two small edits."
    long = qa_summary({"review": {"qa_brand_reviewer": {"summary": "x" * 400}}})
    assert len(long) == 283 and long.endswith("...")


def test_daemon_waits_when_a_production_is_busy(monkeypatch):
    from orchestrator import daemon, production

    async def busy(target, actor="daemon"):
        return {"busy": True, "production": {}}

    monkeypatch.setattr(production, "advance", busy)
    out = asyncio.run(daemon._dispatch_production({"target_id": "p1"}))
    assert out["deferred"] is True and out["ok"] is False


def test_openai_token_limit_name_by_model():
    from common.openai_params import token_limit
    assert token_limit("gpt-4.1", 100) == {"max_tokens": 100}
    assert token_limit("gpt-6-luna", 100) == {"max_completion_tokens": 100}
    assert token_limit("gpt-6.2-sol", 100) == {"max_completion_tokens": 100}
