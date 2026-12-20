"""Evidence never reaches an answer; Aaron's own word does.

Aaron's rule, 4 Sep 2026: facts an agent claims are evidence, and become
memory only after the knowledge base supports them. Until 13 Dec 2026 the
candidate tier was hidden from one reader (memory_agent.recall) and served by
four others: unified recall (Telegram questions and the Cowork recall tool),
the daemon's task context, the daily brief and the operating overview. The
agent tool remember_project_fact also wrote straight into recallable memory.

Every test here isolates the semantic store as well as the SQLite database.
A test must never be able to write into production memory (see the 4 Sep
leak described in test_independence_phase2.iso_env).
"""

from __future__ import annotations

import asyncio
import importlib
import json

import pytest


class _RecordingStore:
    """Stands in for memory_store.store: records writes, recalls nothing."""

    def __init__(self):
        self.added: list[tuple[str, str, str]] = []

    async def add(self, entity, content, source="test"):
        self.added.append((entity, content, source))
        return "test-id"

    async def recall(self, query, top_k=5, entity=None):
        return []

    def format_for_prompt(self, memories):
        return ""


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    monkeypatch.setenv("CONSOLIDATION_STATE_PATH", str(tmp_path / "consol.json"))
    store = _RecordingStore()
    ms = importlib.import_module("memory.memory_store")
    monkeypatch.setattr(ms, "store", store)

    async def _no_episodes(query, top_k=3):
        return []

    episodic = importlib.import_module("memory.episodic")
    monkeypatch.setattr(episodic, "recall_episodes", _no_episodes)

    from orchestrator import operating
    importlib.reload(operating)
    return store


FACT = "Deakin review meetings are held on Tuesdays"
CLAIM = "Deakin has agreed to a five year exclusive contract"


def _seed(project="Deakin"):
    from orchestrator import operating

    operating.add_project_memory(project, FACT, source="operator")
    operating.add_project_memory(
        project, f"Deakin: {CLAIM}", source="agent-extraction",
        meta={"kind": operating.CANDIDATE_KIND, "entity": "Deakin", "fact": CLAIM,
              "verified": False},
    )


def test_candidate_kind_is_one_value_everywhere(iso):
    from orchestrator import operating
    from memory import memory_agent

    assert operating.CANDIDATE_KIND == memory_agent.CANDIDATE_KIND


def test_project_memory_hides_evidence_unless_asked(iso):
    from orchestrator import operating

    _seed()
    default = [m["content"] for m in operating.list_project_memory()]
    assert FACT in default
    assert not any(CLAIM in c for c in default)

    everything = [m["content"] for m in operating.list_project_memory(include_evidence=True)]
    assert FACT in everything and any(CLAIM in c for c in everything)

    only = operating.list_project_memory(kind=operating.CANDIDATE_KIND)
    assert len(only) == 1 and CLAIM in only[0]["content"]


def test_evidence_cannot_crowd_knowledge_out_of_the_window(iso):
    from orchestrator import operating

    operating.add_project_memory("Deakin", FACT)
    for i in range(5):
        operating.add_project_memory(
            "Deakin", f"claim {i}", meta={"kind": operating.CANDIDATE_KIND})
    window = operating.list_project_memory(project="Deakin", limit=1)
    assert [m["content"] for m in window] == [FACT]


def test_rows_with_unreadable_meta_still_list(iso):
    from orchestrator import operating

    operating.add_project_memory("Deakin", FACT)
    with operating._db() as conn:
        conn.execute("UPDATE project_memories SET meta='not json'")
    assert [m["content"] for m in operating.list_project_memory()] == [FACT]


def test_unified_recall_never_returns_candidates(iso):
    from memory.recall import recall

    _seed()
    hits = asyncio.run(recall("Deakin contract meetings", k=8))
    contents = " ".join(h["content"] or "" for h in hits)
    assert FACT in contents
    assert CLAIM not in contents


def test_telegram_question_context_excludes_candidates(iso, monkeypatch):
    from orchestrator import fallback_chain, inbox

    _seed()
    seen: dict = {}

    class _Resp:
        content = "ok"

    async def _capture(user_message, system_prompt, **kw):
        seen["user"] = user_message
        return _Resp()

    monkeypatch.setattr(fallback_chain, "call_with_fallback", _capture)
    msg = inbox.InboxMessage(channel="telegram", sender="1", text="What is agreed with Deakin?",
                             mode="ask")
    asyncio.run(inbox._answer_question(msg))
    assert FACT in seen["user"]
    assert CLAIM not in seen["user"]


def test_daemon_task_context_excludes_candidates(iso):
    from orchestrator import daemon, operating

    plan_id = operating.create_plan("Deakin renewal", project="Deakin")
    _seed("Deakin")
    task_id = operating.add_task(plan_id, "Draft the renewal note", type="agent")
    task = next(t for t in operating.list_tasks(plan_id=plan_id) if t["task_id"] == task_id)
    context = daemon._plan_context(task)
    assert FACT in context
    assert CLAIM not in context


def test_daily_brief_excludes_candidates(iso):
    from orchestrator import operating

    _seed()
    brief = operating.daily_brief()
    contents = " ".join(m["content"] for m in brief["project_memory"])
    assert FACT in contents
    assert CLAIM not in contents


def test_remember_tool_records_evidence_not_fact(iso):
    from orchestrator import agent_executor, operating

    raw = asyncio.run(agent_executor._execute_local_tool(
        "remember_project_fact", {"project": "Deakin", "content": CLAIM}))
    result = json.loads(raw)
    assert result["memory_id"] and result["status"] == "recorded as evidence"
    assert operating.list_project_memory(project="Deakin") == []
    cands = operating.list_project_memory(project="Deakin", kind=operating.CANDIDATE_KIND)
    assert cands[0]["meta"]["fact"] == CLAIM and cands[0]["meta"]["verified"] is False
    assert iso.added == []  # nothing reached the semantic store


def test_remember_tool_refuses_empty_content(iso):
    from orchestrator import agent_executor

    raw = asyncio.run(agent_executor._execute_local_tool(
        "remember_project_fact", {"project": "Deakin", "content": "  "}))
    assert "error" in json.loads(raw)


def test_verify_candidates_reads_candidates_by_kind(iso, monkeypatch):
    """Ordinary memories newer than a candidate must not hide it from the check."""
    from orchestrator import operating
    from memory import consolidation

    operating.add_project_memory(
        "Deakin", f"Deakin: {CLAIM}",
        meta={"kind": operating.CANDIDATE_KIND, "entity": "Deakin", "fact": CLAIM})
    for i in range(5):
        operating.add_project_memory("Deakin", f"ordinary note {i}")

    retriever = importlib.import_module("rag.retriever")

    async def _nothing(**kw):
        return []

    monkeypatch.setattr(retriever, "search", _nothing)
    result = asyncio.run(consolidation.verify_candidates(limit=3))
    assert result["candidates"] == 1
    assert result["unsupported"] == 1 and result["promoted"] == 0
    assert iso.added == []


@pytest.mark.parametrize("text, kind", [
    ("remember that Deakin meets on Tuesdays", "remember"),
    ("Remember: Deakin meets on Tuesdays", "remember"),
    ("Apex, remember that Deakin meets on Tuesdays", "remember"),
    ("remember to call Deakin on Tuesday", "task"),
    ("do you remember what Deakin agreed?", "ask"),
])
def test_classify_remember(iso, text, kind):
    from orchestrator import inbox

    assert inbox.classify_inbox(text) == kind


def test_aarons_word_is_knowledge_at_once(iso):
    from orchestrator import inbox, operating

    msg = inbox.InboxMessage(channel="telegram", sender="1",
                             text="remember that Deakin meets on Tuesdays", project="Deakin")
    result = asyncio.run(inbox._handle_remember(msg))
    assert result["tier"] == "knowledge" and result["ok"]
    rows = operating.list_project_memory(project="Deakin")
    assert rows[0]["content"] == "Deakin meets on Tuesdays"
    assert rows[0]["source"] == "aaron"
    assert iso.added == [("Deakin", "Deakin meets on Tuesdays", "aaron")]


def test_remember_from_another_agent_is_evidence(iso):
    from orchestrator import inbox, operating

    msg = inbox.InboxMessage(channel="cowork", sender="claude",
                             text="remember that Deakin signed the contract", project="Deakin")
    result = asyncio.run(inbox._handle_remember(msg))
    assert result["tier"] == "evidence"
    assert operating.list_project_memory(project="Deakin") == []
    assert len(operating.list_project_memory(project="Deakin",
                                             kind=operating.CANDIDATE_KIND)) == 1
    assert iso.added == []


def test_repetition_never_promotes_a_claim(iso):
    """A model repeating its own claim three times is one claim counted thrice."""
    from orchestrator import operating
    from memory import consolidation

    for _ in range(4):
        operating.add_project_memory(
            "Deakin", f"Deakin: {CLAIM}",
            meta={"kind": operating.CANDIDATE_KIND, "entity": "Deakin", "fact": CLAIM})
    result = asyncio.run(consolidation.promote_repeated_facts())
    assert result["promotions"] == 0
    assert iso.added == []


def test_high_search_score_alone_never_promotes(iso, monkeypatch):
    """Similarity decides what to read; only a supported reading promotes."""
    from orchestrator import operating
    from memory import consolidation

    operating.add_project_memory(
        "Deakin", f"Deakin: {CLAIM}",
        meta={"kind": operating.CANDIDATE_KIND, "entity": "Deakin", "fact": CLAIM})
    retriever = importlib.import_module("rag.retriever")

    async def _close_match(**kw):
        return [{"score": 0.95, "text": "Deakin contract terms are under review.", "file": "deakin.md"}]

    async def _not_supported(claim, evidence):
        return False

    monkeypatch.setattr(retriever, "search", _close_match)
    monkeypatch.setattr(consolidation, "_entailed", _not_supported)
    result = asyncio.run(consolidation.verify_candidates())
    assert result["promoted"] == 0 and result["unsupported"] == 1
    assert iso.added == []


def test_verify_candidates_promotes_when_hybrid_rrf_has_low_rrf_score_and_high_source_score(iso, monkeypatch):
    """Regression (P0): RRF overwrites hit['score'] to <= 0.0328, which used to
    fall below VERIFY_MIN_SCORE=0.55 and block all candidate promotion. Verify
    that underlying dense `source_score` / `dense_score` / `rerank_score` is read
    so corroborated candidates DO promote."""
    from orchestrator import operating
    from memory import consolidation

    true_fact = "Deakin review meetings are held every Tuesday morning"
    operating.add_project_memory(
        "Deakin", f"Deakin: {true_fact}",
        meta={"kind": operating.CANDIDATE_KIND, "entity": "Deakin", "fact": true_fact},
    )
    retriever = importlib.import_module("rag.retriever")

    async def _hybrid_rrf_hits(**kw):
        return [{
            "score": 0.032787,          # RRF score (~2/61) << 0.55!
            "rrf_score": 0.032787,
            "source_score": 0.84,       # Underlying dense cosine similarity
            "retrieval_mode": "rrf",
            "text": "Deakin review meetings are held every Tuesday morning at 9am.",
            "file": "clients/deakin.md",
        }]

    async def _supported(claim, evidence):
        assert evidence and "Tuesday morning" in evidence[0]
        return True

    monkeypatch.setattr(retriever, "search", _hybrid_rrf_hits)
    monkeypatch.setattr(consolidation, "_entailed", _supported)

    result = asyncio.run(consolidation.verify_candidates())
    assert result["candidates"] == 1
    assert result["promoted"] == 1
    assert result["unsupported"] == 0
    assert iso.added == [("Deakin", true_fact, "verified:kb:clients/deakin.md")]
