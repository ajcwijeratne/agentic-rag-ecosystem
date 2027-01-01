"""One context builder for Apex's spoken answers (plan Phase C, "Conscious").

Before Phase C a spoken answer saw the retrieved vault chunks and nothing
else: voice never called recall and never read records, so "what is due this
week?" had no answer by voice (finding 4, 13 Dec 2026). Every spoken answer
is now built here from four parts, in this order:

  1. Identity, from constitution/apex-persona.md
  2. Memory: unified recall (knowledge only, plus records that match)
  3. Records: today's meetings, what is due or overdue, what is due this week,
     the week's meetings and what others owe Aaron
  4. The retrieved vault chunks, then the speaking rules from the persona

Each part fails on its own: a missing records database or a Qdrant outage
leaves that part out rather than losing the answer. Everything added is noted
with the Guard, so work content still keeps the answer on the local model.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

# Recall gets a short deadline: a spoken answer cannot wait on Qdrant.
RECALL_TIMEOUT_S = 1.5
MEMORY_HITS = 4
RECORDS_MAX_LINES = 10


def records_brief(now: datetime | None = None, max_lines: int = RECORDS_MAX_LINES) -> tuple[str, list[dict]]:
    """(text block, the records it used). Empty when there is nothing on."""
    try:
        from . import records

        w = records.week(now=now)
    except Exception as exc:  # noqa: BLE001
        logger.debug("records unavailable: %s", exc)
        return "", []
    from .records import describe

    sections = [
        ("Today's meetings", w.get("meetings") or [], "meeting"),
        ("Due today or overdue", w.get("due") or [], "commitment"),
        ("Due in the next 7 days", w.get("upcoming") or [], "commitment"),
        ("Meetings later this week", w.get("week_meetings") or [], "meeting"),
        ("Waiting on others", w.get("waiting_on") or [], "commitment"),
    ]
    lines, used = [], []
    for label, items, kind in sections:
        if not items or len(lines) >= max_lines:
            continue
        lines.append(f"{label}:")
        for r in items[: max(1, max_lines - len(lines))]:
            lines.append("- " + describe({"kind": kind, **r}))
            used.append(r)
    if not lines:
        return f"Aaron's records for {w.get('date')}: nothing due and no meetings this week.", []
    return f"Aaron's records (today is {w.get('date')}):\n" + "\n".join(lines), used


async def memory_hits(query: str, k: int = MEMORY_HITS) -> list[dict[str, Any]]:
    try:
        from memory.recall import recall

        return await asyncio.wait_for(recall(query, k=k), timeout=RECALL_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - includes the timeout
        logger.debug("recall unavailable for a spoken turn: %s", exc)
        return []


def _note_with_guard(hits: list[dict], used_records: list[dict]) -> None:
    """Tell the Guard what is going into the prompt. Records and memory hits
    are noted separately, so a problem with one never hides the other's data
    class (work and home content must keep the answer on the local model)."""
    try:
        from . import guard
    except Exception:  # noqa: BLE001
        return
    try:
        guard.note_context([{"data_class": r.get("data_class") or "personal", "origin": "records"}
                            for r in used_records])
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not note records with the Guard: %s", exc)
    try:
        chunks = [{"data_class": h.get("data_class"), "origin": h.get("origin") or h.get("store"),
                   "text": h.get("content")} for h in hits]
        guard.note_context([c for c in chunks if c.get("data_class") or c.get("origin")])
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not note memory hits with the Guard: %s", exc)


def render_chunks(rag_context: list | None, per_chunk: int = 700) -> str:
    lines = []
    for chunk in rag_context or []:
        if isinstance(chunk, dict):
            text = (chunk.get("text") or "").strip()
            source = chunk.get("file") or chunk.get("source") or ""
        else:
            text, source = str(chunk).strip(), ""
        if text:
            lines.append("- " + text[:per_chunk] + ("  [" + str(source) + "]" if source else ""))
    if not lines:
        return ""
    return "Answer from this retrieved context where it is relevant:\n" + "\n".join(lines)


def compose(*, identity: str, speaking: str, memory: list[dict] | None = None,
            records_text: str = "", rag_context: list | None = None) -> str:
    """The spoken system prompt, from parts already gathered."""
    from memory.recall import render

    parts = [identity]
    mem = render(memory or [], max_chars=1500)
    if mem:
        parts.append(mem)
    if records_text:
        parts.append(records_text)
    chunks = render_chunks(rag_context)
    if chunks:
        parts.append(chunks)
    parts.append(speaking)
    return "\n\n".join(p for p in parts if p)


async def build_spoken(query: str, rag_context: list | None, *, name: str, max_sentences: int,
                       now: datetime | None = None) -> dict[str, Any]:
    """Gather memory and records for one spoken turn and return the prompt.

    Returns {"system": prompt, "memory": hits, "records": used records}.
    """
    from .persona import persona

    hits = await memory_hits(query)
    records_text, used = records_brief(now=now)
    _note_with_guard(hits, used)
    system = compose(
        identity=persona("identity", name=name, max_sentences=max_sentences),
        speaking=persona("speaking", name=name, max_sentences=max_sentences),
        memory=hits, records_text=records_text, rag_context=rag_context,
    )
    return {"system": system, "memory": hits, "records": used}
