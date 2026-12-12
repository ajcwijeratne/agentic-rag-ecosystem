"""Audit 15 Nov 2026, Phase 0 items 5 and 6.

Item 5, constitution rule conduct.no-placeholders: a production whose working
text still holds a template slot such as "[Specify Sector]" does not move on.

Item 6: each stage is stored once. Agents are handed the whole production
record and usually return it with their own work filled in; that echo used
to be stored as the stage, so every stage held copies of the ones before it
("Sector Brief" on wijerco: 189,020 bytes, script slice 41,774 bytes).
"""

from __future__ import annotations

import importlib
import json

import pytest

from orchestrator import placeholders


@pytest.fixture()
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    monkeypatch.setenv("MEDIA_DERIVED_ROOT", str(tmp_path / "derived"))
    monkeypatch.setenv("REMOTION_DIR", str(tmp_path / "missing-remotion"))
    from media import registry, render
    from media.adapters import gateway
    from orchestrator import governance, production

    for module in (registry, render, governance, production, gateway):
        importlib.reload(module)
    return production


# ---------------------------------------------------------------- placeholders

@pytest.mark.parametrize("text", [
    "[Specify Sector]", "[Insert date]", "[Link to LMS password reset page]",
    "[Client Name]", "[CLIENT_NAME]", "{{client_name}}", "[XX%]", "[Your name]", "[TBD]",
])
def test_placeholders_found(text):
    assert placeholders.find_in_text(f"The {text} sector grew.") == [text]


@pytest.mark.parametrize("text", [
    "as reported [1]", "see [2, 3]", "[source](https://example.com)", "- [x] done",
    "- [ ] open", "[QILT 2025]", "[wijerco-services.md]", "an array [a, b]",
])
def test_ordinary_brackets_are_not_placeholders(text):
    assert placeholders.find_in_text(text) == []


def test_find_walks_nested_values_and_dedupes():
    value = {"a": "[Specify Sector] and [Specify Sector]", "b": [{"c": "[Insert date]"}]}
    assert placeholders.find(value) == ["[Specify Sector]", "[Insert date]"]


@pytest.mark.asyncio
async def test_production_with_placeholder_does_not_advance(stores, monkeypatch):
    production = stores
    calls = []

    async def fake_agent(**kwargs):
        calls.append(kwargs["subagent"])
        return {"answer": json.dumps({"topic": "A brief on the [Specify Sector] sector"})}

    monkeypatch.setattr(production, "call_wijerco_agent", fake_agent)
    pid = production.create_production("Sector Brief", "demo", "linkedin_short", "Aaron")
    first = await production.advance(pid, actor="test")
    assert first["production"]["state"] == "brief"

    held = await production.advance(pid, actor="test")
    assert held["blocked"] is True and held["reason"] == "placeholders"
    assert held["placeholders"] == ["[Specify Sector]"]
    assert production.get_production(pid)["state"] == "brief"
    assert calls == ["brief-builder"]  # no paid call for the held step


@pytest.mark.asyncio
async def test_qa_quoting_a_placeholder_does_not_hold_the_review(stores):
    production = stores
    pid = production.create_production("Teaser", "demo", "linkedin_short", "Aaron")
    production.update_production(pid, review={"issues": "Draft once contained [Specify Sector]"})
    assert production.placeholders_in(production.get_production(pid)) == []


@pytest.mark.asyncio
async def test_daemon_holds_the_task_and_says_why(stores, monkeypatch):
    from orchestrator import daemon

    production = stores
    pid = production.create_production("Sector Brief", "demo", "linkedin_short", "Aaron")
    production.update_production(pid, brief={"topic": "[Specify Sector]"})
    production.transition(pid, "brief", "test")
    sent = []

    async def _notify(title, body, kind=None, view="overview"):
        sent.append(title)

    monkeypatch.setattr(daemon, "_notify", _notify)
    result = await daemon._dispatch_production({"target_id": pid, "title": "Advance Sector Brief"})
    assert result["blocked_on_gate"] is True and result["ok"] is False
    assert "[Specify Sector]" in result["error"]
    assert sent == ["Production held: unfilled text"]


# ---------------------------------------------------------------- store once

def _echo(prod: dict, **filled) -> dict:
    """What agents send back: the record they were given, with their part filled."""
    record = {k: v for k, v in prod.items()}
    record.update(filled)
    return record


@pytest.mark.asyncio
async def test_each_stage_is_stored_once(stores, monkeypatch):
    production = stores

    async def echoing_agent(**kwargs):
        prod = production.get_production(pid)
        slug = kwargs["subagent"]
        if slug == "brief-builder":
            out = {"role": "brief-builder",
                   "handoff_contract": {"deliverable": _echo(prod, brief={"topic": "Online retention"})}}
        elif slug == "research-producer":
            out = _echo(prod, research={"sources": ["QILT 2025"]})
        else:
            out = _echo(prod, script={"outline": ["Hook", "Point"]}, draft="Script text")
        return {"answer": json.dumps(out)}

    monkeypatch.setattr(production, "call_wijerco_agent", echoing_agent)
    pid = production.create_production("Retention teaser", "demo", "linkedin_short", "Aaron")
    for _ in range(4):  # idea -> brief -> research -> outline -> draft
        await production.advance(pid, actor="test")
    prod = production.get_production(pid)
    assert prod["state"] == "draft"

    assert prod["brief"]["handoff_contract"]["deliverable"] == {"topic": "Online retention"}
    assert prod["research"] == {"sources": ["QILT 2025"]}
    for stage in ("brief", "research", "script"):
        text = json.dumps(prod[stage])
        assert '"production_id"' not in text and '"events"' not in text, stage
    assert "Online retention" not in json.dumps(prod["research"])
    assert "Online retention" not in json.dumps(prod["script"])
    assert "QILT 2025" not in json.dumps(prod["script"])


@pytest.mark.asyncio
async def test_agent_is_not_sent_the_event_log(stores, monkeypatch):
    production = stores
    seen = {}

    async def capture(**kwargs):
        seen["query"] = kwargs["query"]
        return {"answer": "{}"}

    monkeypatch.setattr(production, "call_wijerco_agent", capture)
    pid = production.create_production("Teaser", "demo", "linkedin_short", "Aaron")
    production.transition(pid, "idea", "test", "reset")
    await production.advance(pid, actor="test")
    record = json.loads(seen["query"].split("Production record:\n", 1)[1])
    assert "events" not in record and "intelligence" not in record
    assert record["production_id"] == pid


def test_ordinary_outputs_pass_through_unchanged():
    from orchestrator.production import _own_part

    out = {"scenes": [{"shot": "wide", "format": "16:9"}], "state": "ok"}
    assert _own_part(out, "asset_plan") == out


def test_compact_shrinks_an_old_nested_record(stores):
    production = stores
    pid = production.create_production("Sector Brief", "demo", "linkedin_short", "Aaron")
    old = production.get_production(pid)
    nested_research = _echo(old, research={"sources": ["QILT 2025"]})
    nested_script = _echo(old, research=nested_research, script={"outline": ["Hook"]}, draft="Text")
    production.update_production(pid, research=nested_research, script=nested_script)

    dry = production.compact_production(pid)
    assert dry["applied"] is False and dry["bytes_after"] < dry["bytes_before"]
    assert production.get_production(pid)["research"] == nested_research  # dry run changed nothing

    done = production.compact_production(pid, apply=True)
    prod = production.get_production(pid)
    assert done["applied"] is True
    assert prod["research"] == {"sources": ["QILT 2025"]}
    assert prod["script"] == {"outline": ["Hook"], "draft": "Text"}
