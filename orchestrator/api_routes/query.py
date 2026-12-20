"""Query, routing, WijerCo dispatch, hybrid execution, and SSE streaming routes."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import AsyncGenerator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import uploads as uploads_mod
from ..router import route_query
from ..session_store import add_message, get_history_for_llm, get_messages
from ..state import AgentState
from ..wijerco_roster import lookup_subagent
from ..wijerco_router import DEPT_META, classify_intent, select_subagent

router = APIRouter()


def _main():
    from .. import main as _m

    return _m


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=8192)
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    force_model_key: str | None = None
    max_tier: int = 3


class QueryResponse(BaseModel):
    session_id: str
    request_id: str = ""
    final_confidence: float = 0.0
    query: str
    answer: str
    model_key: str
    model_label: str
    provider: str
    task_type: str
    cost_usd: float
    latency_ms: int
    input_tokens: int
    output_tokens: int
    agents_used: list[str]
    context_count: int
    sources: list[dict] = []
    citations: list[dict] = []
    assembly_stats: dict = {}
    errors: list[str]


class WijerCoRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=8192)
    department: str | None = Field(None, description="Force a specific department (optional)")
    subagent: str | None = Field(None, description="Target a specific WijerCo employee agent")
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    conversation_history: list[dict] = Field(default_factory=list)


class HybridRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=8192)
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    conversation_history: list[dict] = Field(default_factory=list)
    force_route: str | None = None   # "rag" | "wijerco" | department key | None = auto
    department: str | None = None    # used with force_route="wijerco" or subagent validation
    subagent: str | None = None      # target a specific WijerCo employee agent


class StreamRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=8192)
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    system_prompt: str = ""
    conversation_history: list[dict] = Field(default_factory=list)
    force_model_key: str | None = None
    max_tier: int = 3
    subagent: str | None = None
    department: str | None = None
    tools: bool = False


def _resolve_subagent(slug: str | None, department: str | None = None) -> dict | None:
    if not slug:
        return None
    sub = lookup_subagent(slug)
    if not sub:
        raise HTTPException(status_code=422, detail=f"unknown subagent: {slug}")
    if department and department != sub["department"]:
        raise HTTPException(
            status_code=422,
            detail=f"subagent {slug} belongs to {sub['department']}, not {department}",
        )
    return sub


async def _sse_generator(gen: AsyncGenerator[dict, None]) -> AsyncGenerator[str, None]:
    """Wrap a dict-yielding generator into SSE text/event-stream format."""
    async for event in gen:
        yield f"data: {json.dumps(event)}\n\n"
    yield "data: [DONE]\n\n"


@router.post("/routing-test")
async def routing_test(req: QueryRequest):
    """Dry-run the router to see which model would be selected."""
    initial_state: AgentState = {
        "messages": [],
        "query": req.query,
        "routing": None,
        "context_chunks": [],
        "output_payload": {},
        "agents_used": [],
        "errors": [],
        "finished": False,
    }
    state_after = route_query(initial_state)
    return state_after["routing"].model_dump()


@router.post("/query", response_model=QueryResponse)
async def run_query(req: QueryRequest):
    """Main endpoint. Runs the full LangGraph pipeline."""
    m = _main()
    initial_state: AgentState = {
        "messages": [],
        "query": req.query,
        "routing": None,
        "context_chunks": [],
        "output_payload": (
            {"_force_model_key": req.force_model_key} if req.force_model_key else {}
        ),
        "agents_used": [],
        "errors": [],
        "finished": False,
    }

    try:
        final_state = await m.graph.ainvoke(initial_state)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    p = final_state.get("output_payload", {})

    return QueryResponse(
        session_id=req.session_id,
        request_id=p.get("request_id", ""),
        final_confidence=p.get("final_confidence", 0.0),
        query=p.get("query", req.query),
        answer=p.get("answer", ""),
        model_key=p.get("model_key", "unknown"),
        model_label=p.get("model_label", "unknown"),
        provider=p.get("provider", "unknown"),
        task_type=p.get("task_type", "unknown"),
        cost_usd=p.get("cost_usd", 0.0),
        latency_ms=p.get("latency_ms", 0),
        input_tokens=p.get("input_tokens", 0),
        output_tokens=p.get("output_tokens", 0),
        agents_used=p.get("agents_used", []),
        context_count=p.get("context_count", 0),
        sources=p.get("sources", []),
        citations=p.get("citations", []),
        assembly_stats=p.get("assembly_stats", {}),
        errors=p.get("errors", []),
    )


@router.post("/classify")
async def classify_query(req: QueryRequest):
    """Dry-run: classify the routing intent without executing."""
    classification = classify_intent(req.query)
    subagent, subagent_confidence, subagent_reason = select_subagent(
        req.query, classification.department
    )
    return {
        **classification.model_dump(),
        "subagent": subagent,
        "subagent_confidence": subagent_confidence,
        "subagent_reason": subagent_reason,
    }


@router.post("/wijerco")
async def run_wijerco(req: WijerCoRequest):
    """Run a query directly through the WijerCo agent layer."""
    m = _main()
    sub = _resolve_subagent(req.subagent, req.department)
    if sub:
        department = sub["department"]
    elif req.department:
        department = req.department
    else:
        classification = classify_intent(req.query)
        department = classification.department or "orchestrator"

    selected_subagent = req.subagent
    if not selected_subagent and department != "orchestrator":
        selected_subagent, _, _ = select_subagent(req.query, department)

    result = await m.call_wijerco_agent(
        department=department,
        query=req.query,
        conversation_history=req.conversation_history,
        subagent=selected_subagent,
    )
    return {
        "session_id": req.session_id,
        "department": result["department"],
        "subagent": selected_subagent,
        "answer": result["answer"],
        "model": result["model"],
        "tokens_used": result["tokens_used"],
        "error": result["error"],
    }


@router.post("/hybrid")
async def run_hybrid(req: HybridRequest):
    """Hybrid routing endpoint across LangGraph RAG and WijerCo agents."""
    m = _main()
    sub = _resolve_subagent(req.subagent, req.department)
    if sub and not req.force_route:
        route = sub["department"]
    else:
        route = req.force_route or classify_intent(req.query).target

    history = req.conversation_history or get_history_for_llm(req.session_id)

    rag_result = None
    wijerco_result = None

    if route in ("rag", "hybrid"):
        initial_state: AgentState = {
            "messages": [],
            "query": req.query,
            "routing": None,
            "context_chunks": [],
            "output_payload": {},
            "agents_used": [],
            "errors": [],
            "finished": False,
        }
        try:
            final_state = await m.graph.ainvoke(initial_state)
            rag_result = final_state.get("output_payload", {})
        except Exception as exc:
            rag_result = {"error": str(exc), "answer": "", "context_chunks": []}

    selected_subagent = req.subagent

    if route in ("hybrid",) or (route not in ("rag",)):
        if sub:
            department = sub["department"]
        elif req.department:
            department = req.department
        elif route in DEPT_META and route not in ("rag", "hybrid"):
            department = route
        elif route == "wijerco":
            department = classify_intent(req.query).department or "research_intelligence"
        else:
            classification = classify_intent(req.query)
            department = classification.department or "research_intelligence"
        if not selected_subagent:
            selected_subagent, _, _ = select_subagent(req.query, department)
        rag_chunks = rag_result.get("context_chunks", []) if rag_result else []

        wijerco_result = await m.call_wijerco_agent(
            department=department,
            query=req.query,
            rag_context=rag_chunks,
            conversation_history=history,
            subagent=selected_subagent,
        )

    if route == "rag" and rag_result:
        answer = rag_result.get("answer", "")
        final_route = "rag"
        department = None
        model_used = rag_result.get("model_key", "")
        cost_usd = rag_result.get("cost_usd", 0.0)
    elif wijerco_result:
        answer = wijerco_result["answer"]
        final_route = wijerco_result["department"]
        department = wijerco_result["department"]
        model_used = wijerco_result.get("model", "")
        cost_usd = wijerco_result.get("cost_usd", 0.0)
    else:
        answer = "[No result]"
        final_route = route
        department = None
        model_used = ""
        cost_usd = 0.0

    add_message(req.session_id, "user", req.query, cost_usd=0.0)
    add_message(req.session_id, "assistant", answer, model_key=model_used, cost_usd=cost_usd)

    return {
        "session_id": req.session_id,
        "query": req.query,
        "route": final_route,
        "department": department,
        "subagent": selected_subagent,
        "answer": answer,
        "rag_summary": rag_result.get("answer", "") if rag_result else None,
        "agents_used": rag_result.get("agents_used", []) if rag_result else [],
        "context_count": rag_result.get("context_count", 0) if rag_result else 0,
        "model": model_used,
        "cost_usd": cost_usd,
        "errors": (rag_result.get("errors", []) if rag_result else [])
        + ([wijerco_result["error"]] if wijerco_result and wijerco_result.get("error") else []),
    }


@router.post("/query/stream")
async def stream_query(req: StreamRequest):
    """SSE streaming endpoint for RAG queries."""
    m = _main()
    system = req.system_prompt
    chat_files = uploads_mod.get_chat_context(req.session_id)
    if chat_files:
        system = (chat_files + "\n\n---\n\n" + system) if system else chat_files

    async def _gen() -> AsyncGenerator[dict, None]:
        async for event in m.stream_with_fallback(
            user_message=req.query,
            system_prompt=system,
            history=req.conversation_history,
            force_model_key=req.force_model_key,
            max_tier=req.max_tier,
        ):
            yield event

    return StreamingResponse(
        _sse_generator(_gen()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/hybrid/stream")
async def stream_hybrid(req: StreamRequest):
    """SSE streaming hybrid endpoint."""
    m = _main()
    sub = _resolve_subagent(req.subagent, req.department)
    if sub:
        route = "wijerco"
        department = sub["department"]
    else:
        classification = classify_intent(req.query)
        route = classification.target
        department = classification.department

    rag_context: list = []
    if route in ("rag", "hybrid"):
        try:
            initial_state: AgentState = {
                "messages": [],
                "query": req.query,
                "routing": None,
                "context_chunks": [],
                "output_payload": {},
                "agents_used": [],
                "errors": [],
                "finished": False,
            }
            final_state = await m.graph.ainvoke(initial_state)
            rag_context = final_state.get("output_payload", {}).get("context_chunks", [])
        except Exception:
            pass

    from ..wijerco_agent import _build_system_prompt

    system = _build_system_prompt(
        department or "research_intelligence",
        rag_context,
        subagent=req.subagent,
    )

    chat_files = uploads_mod.get_chat_context(req.session_id)
    if chat_files:
        system = chat_files + "\n\n---\n\n" + system

    history = req.conversation_history or get_history_for_llm(req.session_id)

    async def _gen() -> AsyncGenerator[dict, None]:
        yield {
            "type": "meta",
            "route": route,
            "department": department,
            "subagent": req.subagent,
            "session_id": req.session_id,
            "uploaded": uploads_mod.list_chat_context(req.session_id),
            "done": False,
        }
        full = ""
        final = {}

        if req.tools:
            from ..agent_executor import run_agentic_turn

            source = run_agentic_turn(
                req.query,
                system,
                history,
                req.max_tier,
                force_model_key=req.force_model_key,
            )
        else:
            source = m.stream_with_fallback(
                user_message=req.query,
                system_prompt=system,
                history=history,
                force_model_key=req.force_model_key,
                max_tier=req.max_tier,
            )

        async for event in source:
            if "type" not in event:
                event["type"] = "token" if not event.get("done") else "end"
            if event.get("token") and not event.get("done"):
                full += event["token"]
            if event.get("done"):
                final = event
            yield event

        try:
            add_message(req.session_id, "user", req.query)
            add_message(
                req.session_id,
                "assistant",
                full,
                model_key=final.get("model_key"),
                cost_usd=final.get("cost_usd", 0.0),
            )
            from memory.episodic import summarise_session

            msgs = get_messages(req.session_id, limit=50)
            if len([msg for msg in msgs if msg.role == "user"]) % 3 == 0:
                asyncio.ensure_future(summarise_session(req.session_id, department or "general"))
        except Exception:
            pass

    return StreamingResponse(
        _sse_generator(_gen()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/wijerco/stream")
async def stream_wijerco(req: StreamRequest):
    """SSE streaming variant of /wijerco."""
    m = _main()
    sub = _resolve_subagent(req.subagent, req.department)
    if sub:
        department = sub["department"]
    elif req.department:
        department = req.department
    else:
        classification = classify_intent(req.query)
        department = classification.department or "orchestrator"

    selected_subagent = req.subagent
    if not selected_subagent and department != "orchestrator":
        selected_subagent, _, _ = select_subagent(req.query, department)

    from ..wijerco_agent import _DEPT_TASK_TYPE, _build_system_prompt

    system = _build_system_prompt(department, None, subagent=selected_subagent)
    task_type = _DEPT_TASK_TYPE.get(department, "advisory")

    try:
        from memory.memory_agent import recall as memory_recall

        memory_block = await memory_recall(query=req.query, department=department)
        if memory_block:
            system = memory_block + "\n\n---\n\n" + system
    except Exception:
        pass

    chat_files = uploads_mod.get_chat_context(req.session_id)
    if chat_files:
        system = chat_files + "\n\n---\n\n" + system

    history = req.conversation_history or get_history_for_llm(req.session_id)

    async def _gen() -> AsyncGenerator[dict, None]:
        yield {
            "type": "meta",
            "route": "wijerco",
            "department": department,
            "subagent": selected_subagent,
            "session_id": req.session_id,
            "uploaded": uploads_mod.list_chat_context(req.session_id),
            "done": False,
        }
        full = ""
        final = {}

        if req.tools:
            from ..agent_executor import run_agentic_turn

            source = run_agentic_turn(
                req.query,
                system,
                history,
                req.max_tier,
                force_model_key=req.force_model_key,
            )
        else:
            source = m.stream_with_fallback(
                user_message=req.query,
                system_prompt=system,
                history=history,
                force_model_key=req.force_model_key,
                force_task_type=task_type,
                max_tier=req.max_tier,
            )

        async for event in source:
            if "type" not in event:
                event["type"] = "token" if not event.get("done") else "end"
            if event.get("token") and not event.get("done"):
                full += event["token"]
            if event.get("done"):
                final = event
            yield event

        try:
            add_message(req.session_id, "user", req.query)
            add_message(
                req.session_id,
                "assistant",
                full,
                model_key=final.get("model_key"),
                cost_usd=final.get("cost_usd", 0.0),
            )
            from memory.episodic import summarise_session

            msgs = get_messages(req.session_id, limit=50)
            if len([msg for msg in msgs if msg.role == "user"]) % 3 == 0:
                asyncio.ensure_future(summarise_session(req.session_id, department))
        except Exception:
            pass

        try:
            from memory.memory_agent import extract_and_record_evidence

            asyncio.ensure_future(extract_and_record_evidence(department, req.query, full))
        except Exception:
            pass

    return StreamingResponse(
        _sse_generator(_gen()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
