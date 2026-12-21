"""Spoken memory commands, direct UI/screen routing, Guard claim filtering, and streamed answers."""

from __future__ import annotations

import asyncio
import logging
import re

from fastapi import HTTPException

from .prompts import _facade

logger = logging.getLogger(__name__)

# "Tell me about Person A": answered from the person or project card, with no model.
_CARD_RE = re.compile(
    r"^\s*(?:(?:hey|ok|okay)\s+)?(?:apex[,:]?\s+)?(?:tell me about|what do i know about|brief me on|"
    r"who is|what(?:'s| is) the latest on)\s+(?P<who>.+?)\s*[?.!]*\s*$",
    re.IGNORECASE,
)

SPOKEN_CORRECTION = "Just to be clear, I haven't done that. It's a draft for you to act on."


async def memory_command(query: str, session_id: str) -> dict | None:
    """'Apex, remember that ...' and 'Apex, forget that ...' by voice."""
    from ..inbox import InboxMessage, _FORGET_RE, _REMEMBER_RE, _handle_remember, forget_target
    from ..voice_commands import Command, set_pending

    text = (query or "").strip()
    if _REMEMBER_RE.match(text):
        result = await _handle_remember(InboxMessage(channel="voice", sender="voice", text=text))
        return {
            "answer": result.get("message") or "Remembered.",
            "route": "memory",
            "model": "",
            "cost_usd": 0.0,
            "memory": {"remembered": result.get("memory_id")},
        }
    if _FORGET_RE.match(text):
        words, best = forget_target(text)
        if best is None:
            return {
                "answer": f"I don't have anything in memory that matches {words}.",
                "route": "memory",
                "model": "",
                "cost_usd": 0.0,
            }
        cmd = Command(
            kind="forget",
            target=best["memory_id"],
            spoken=best["content"],
            confirm=f"Forget this: {best['content']}? Say yes to confirm.",
        )
        set_pending(session_id, cmd)
        return {
            "answer": cmd.confirm,
            "route": "memory",
            "model": "",
            "cost_usd": 0.0,
            "ui": {"pending": cmd.target, "kind": cmd.kind},
        }
    m = _CARD_RE.match(text)
    if m:
        # A name nobody has a card for falls through to the normal answer.
        from .. import cards

        found = await asyncio.to_thread(cards.card, m.group("who"))
        if found is not None:
            return {
                "answer": cards.to_speech(found),
                "route": "memory",
                "model": "",
                "cost_usd": 0.0,
                "memory": {"card": found["kind"], "name": found["name"]},
            }
    return None


async def _direct_answer(query: str, session_id: str, force_route: str | None = None):
    """Answers that need no model and so cannot be streamed: UI commands, memory, and screen."""
    from ..screen import answer_about_screen
    from ..voice_commands import execute as run_command, interpret, resolve_pending, set_pending

    v = _facade()
    approved, reply = resolve_pending(session_id, query)
    if approved is not None:
        return await run_command(approved)
    if reply is not None:
        return {"answer": reply, "route": "ui", "model": "", "cost_usd": 0.0}

    said = await v.memory_command(query, session_id)
    if said is not None:
        return said

    cmd = interpret(query)
    if cmd is not None:
        if cmd.confirm:
            set_pending(session_id, cmd)
            return {
                "answer": cmd.confirm,
                "route": "ui",
                "model": "",
                "cost_usd": 0.0,
                "ui": {"pending": cmd.target, "kind": cmd.kind},
            }
        return await run_command(cmd)

    seen = await answer_about_screen(query, spoken=True)
    if seen is not None:
        return seen
    return None


async def _run_hybrid(
    query: str,
    session_id: str,
    force_route: str | None = None,
    spoken: bool = False,
) -> dict:
    """Send a transcript through the normal hybrid routing pipeline."""
    from ..main import HybridRequest, run_hybrid

    v = _facade()
    if spoken:
        from ..voice_commands import execute as run_command, interpret, resolve_pending, set_pending

        approved, reply = resolve_pending(session_id, query)
        if approved is not None:
            return {"session_id": session_id, "query": query, **(await run_command(approved))}
        if reply is not None:
            return {
                "session_id": session_id,
                "query": query,
                "answer": reply,
                "route": "ui",
                "model": "",
                "cost_usd": 0.0,
            }

        said = await v.memory_command(query, session_id)
        if said is not None:
            return {"session_id": session_id, "query": query, **said}

        cmd = interpret(query)
        if cmd is not None:
            if cmd.confirm:
                set_pending(session_id, cmd)
                return {
                    "session_id": session_id,
                    "query": query,
                    "answer": cmd.confirm,
                    "route": "ui",
                    "model": "",
                    "cost_usd": 0.0,
                    "ui": {"pending": cmd.target, "kind": cmd.kind},
                }
            return {"session_id": session_id, "query": query, **(await run_command(cmd))}

        from ..screen import answer_about_screen

        seen = await answer_about_screen(query, spoken=True)
        if seen is not None:
            return {"session_id": session_id, "query": query, **seen}

    history = [{"role": "system", "content": v.voice_system_prompt()}] if spoken else []
    res = await run_hybrid(
        HybridRequest(
            query=query,
            session_id=session_id,
            force_route=force_route,
            conversation_history=history,
        )
    )
    if spoken and isinstance(res, dict) and res.get("answer"):
        from .. import guard

        res["answer"] = guard.review_answer(res["answer"], acted=False, route="voice")
    return res


def _speakable(fragment: str, held: list) -> str:
    """A fragment as it may be spoken: sentences that claim an action are replaced."""
    from .. import guard

    if not guard.check_claims(fragment):
        return fragment
    correction = _facade().SPOKEN_CORRECTION
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", fragment.strip()):
        if guard.check_claims(sentence):
            held.append(sentence)
            if len(held) == 1:
                kept.append(correction)
        elif sentence:
            kept.append(sentence)
    return " ".join(kept)


async def stream_spoken_answer(query: str, session_id: str, force_route: str | None = None):
    """Answer a spoken question, yielding speakable fragments as they are generated."""
    from ..context_builder import build_spoken, records_brief  # noqa: F401 - records_brief for tests
    from ..fallback_chain import stream_with_fallback
    from ..session_store import get_history_for_llm
    from ..speech_chunks import SentenceChunker, cap_sentences
    from ..state import AgentState
    from ..voice_metrics import TurnTimer
    from ..wijerco_router import classify_intent

    v = _facade()
    route = force_route or classify_intent(query).target
    timer = TurnTimer(query, route)
    department = None
    if route not in ("rag",):
        department = classify_intent(query).department or "research_intelligence"

    rag_context: list = []
    if route in ("rag", "hybrid"):
        try:
            from ..graph import rag_node

            state: AgentState = {
                "messages": [],
                "query": query,
                "routing": None,
                "context_chunks": [],
                "output_payload": {},
                "agents_used": [],
                "errors": [],
                "finished": False,
            }
            state["agent_timeout_s"] = v.VOICE_RETRIEVAL_TIMEOUT_S
            state["essential_agents"] = v.VOICE_ESSENTIAL_AGENTS
            state["essential_timeout_s"] = v.VOICE_ESSENTIAL_TIMEOUT_S
            retrieved = await rag_node(state)
            rag_context = (retrieved.get("context_chunks", []) or [])[: v.VOICE_CONTEXT_CHUNKS]
        except Exception as exc:
            logger.debug("voice rag_node retrieval failed: %s", exc)

    timer.mark_retrieval(len(rag_context))

    built = await build_spoken(
        query,
        rag_context,
        name=v.VOICE_ASSISTANT_NAME,
        max_sentences=v.VOICE_MAX_SENTENCES,
    )
    system = built["system"]
    if not v.VOICE_LEAN_PROMPT:
        from ..wijerco_agent import _build_system_prompt

        system = _build_system_prompt("research_intelligence", rag_context) + "\n\n---\n\n" + system

    chunker = SentenceChunker()
    held: list[str] = []
    spoken_index = 0
    full = ""
    model_key = ""
    cost = 0.0

    async for event in stream_with_fallback(
        user_message=query,
        system_prompt=system,
        history=get_history_for_llm(session_id),
        force_model_key=v.VOICE_MODEL_KEY or None,
    ):
        token = event.get("token") or ""
        if token:
            timer.mark_first_token()
            full += token
            for fragment in chunker.push(token):
                fragment = v._speakable(fragment, held)
                if not fragment:
                    continue
                timer.mark_first_audio()
                yield {"type": "speak", "text": fragment, "index": spoken_index}
                spoken_index += 1
        if event.get("done"):
            model_key = event.get("model_key", "") or model_key
            cost = event.get("cost_usd", 0.0) or cost

    for fragment in chunker.flush():
        fragment = v._speakable(fragment, held)
        if not fragment:
            continue
        timer.mark_first_audio()
        yield {"type": "speak", "text": fragment, "index": spoken_index}
        spoken_index += 1

    answer = cap_sentences(full.strip(), v.VOICE_MAX_SENTENCES)
    if held:
        from .. import guard

        answer = guard.review_answer(answer, route="voice")
    measured = timer.finish(answer, model_key, spoken_index)
    v.add_voice_turn(session_id, query, answer, model_key, cost)
    yield {
        "type": "answer",
        "answer": answer,
        "route": route,
        "department": department,
        "model": model_key,
        "cost_usd": cost,
        "spoken_fragments": spoken_index,
        "timing": measured.stages(),
    }


async def answer_document(text: str, session_id: str, send, send_untagged, followers: set) -> bool:
    """A document request ('draft a brief on...') is written to the vault, not read aloud."""
    from .. import outputs

    doc = outputs.detect(text)
    if doc is None:
        return False
    try:
        job = outputs.start(doc, source="voice", session_id=session_id)
    except HTTPException as exc:
        busy = str(exc.detail)
        await send({
            "type": "answer",
            "session_id": session_id,
            "answer": busy,
            "route": "outputs",
            "model": "",
            "cost_usd": 0.0,
        })
        return True
    task = asyncio.create_task(outputs.follow(job, send_untagged))
    followers.add(task)
    task.add_done_callback(followers.discard)
    intro = outputs.spoken_start(doc)
    await send({"type": "speak", "text": intro, "index": 0})
    await send({
        "type": "answer",
        "session_id": session_id,
        "answer": intro,
        "route": "outputs",
        "model": "",
        "cost_usd": 0.0,
        "doc": {"id": job.id, "title": doc.title, "kind": doc.kind},
    })
    return True


def add_voice_turn(session_id: str, query: str, answer: str, model_key: str, cost: float) -> None:
    """Record a spoken turn so follow-up questions have context."""
    try:
        from ..session_store import add_message

        add_message(session_id, "user", query, cost_usd=0.0)
        add_message(session_id, "assistant", answer, model_key=model_key, cost_usd=cost)
    except Exception as exc:
        logger.debug("add_voice_turn failed for %s: %s", session_id, exc)
