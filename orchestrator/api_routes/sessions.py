"""Session, memory, and file upload routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from common.security import require_admin
from .. import uploads as uploads_mod
from ..session_store import (
    create_session,
    delete_session,
    get_messages,
    get_session,
    list_sessions,
    session_cost,
)

router = APIRouter()


class MemoryAddRequest(BaseModel):
    entity: str
    content: str
    source: str = "manual"


@router.post("/upload", dependencies=[Depends(require_admin)])
async def upload_file(
    file: UploadFile = File(...),
    mode: str = Form("chat"),          # "chat" | "kb"
    session_id: str = Form(""),
):
    """Upload a file to current chat context or index into uploaded_docs KB."""
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds 25 MB limit")

    text = uploads_mod.extract_text(file.filename, data)
    if not text.strip():
        raise HTTPException(status_code=422, detail="Could not extract any text from this file")

    if mode == "kb":
        result = await uploads_mod.index_to_kb(file.filename, text)
        return {"mode": "kb", "file": file.filename, **result}

    uploads_mod.add_chat_context(session_id or "default", file.filename, text)
    return {
        "mode": "chat",
        "file": file.filename,
        "chars": len(text),
        "session_id": session_id,
        "attached": uploads_mod.list_chat_context(session_id or "default"),
    }


@router.delete("/upload/{session_id}", dependencies=[Depends(require_admin)])
async def clear_uploads(session_id: str):
    n = uploads_mod.clear_chat_context(session_id)
    return {"status": "cleared", "removed": n}


@router.post("/sessions")
async def new_session(title: str = "New conversation"):
    """Create a new conversation session."""
    s = create_session(title)
    return {"id": s.id, "title": s.title, "created_at": s.created_at}


@router.get("/sessions")
async def get_sessions(limit: int = 50):
    """List all sessions, most recent first."""
    return [
        {
            "id": s.id,
            "title": s.title,
            "created_at": s.created_at,
            "updated_at": s.updated_at,
            "message_count": s.message_count,
        }
        for s in list_sessions(limit)
    ]


@router.get("/sessions/{session_id}")
async def get_session_detail(session_id: str):
    s = get_session(session_id)
    if not s:
        raise HTTPException(status_code=404, detail="Session not found")
    msgs = get_messages(session_id)
    total_cost = session_cost(session_id)
    return {
        "id": s.id,
        "title": s.title,
        "created_at": s.created_at,
        "updated_at": s.updated_at,
        "message_count": s.message_count,
        "total_cost_usd": total_cost,
        "messages": [
            {
                "role": m.role,
                "content": m.content,
                "model_key": m.model_key,
                "cost_usd": m.cost_usd,
                "ts": m.ts,
            }
            for m in msgs
        ],
    }


@router.delete("/sessions/{session_id}", dependencies=[Depends(require_admin)])
async def remove_session(session_id: str):
    ok = delete_session(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted", "session_id": session_id}


@router.get("/memory")
async def search_memory(q: str, top_k: int = 5):
    """Recall memories semantically matching a query."""
    from memory.memory_store import store as mem_store

    memories = await mem_store.recall(q, top_k=top_k)
    return [
        {
            "id": m.id,
            "entity": m.entity,
            "content": m.content,
            "source": m.source,
            "timestamp": m.timestamp,
            "score": m.score,
        }
        for m in memories
    ]


@router.post("/memory", dependencies=[Depends(require_admin)])
async def add_memory(req: MemoryAddRequest):
    from memory.memory_store import store as mem_store

    entry_id = await mem_store.add(req.entity, req.content, req.source)
    return {"status": "stored", "id": entry_id}


@router.delete("/memory/{entry_id}", dependencies=[Depends(require_admin)])
async def delete_memory(entry_id: str):
    from memory.memory_store import store as mem_store

    await mem_store.delete(entry_id)
    return {"status": "deleted"}


@router.delete("/memory", dependencies=[Depends(require_admin)])
async def clear_memory():
    from memory.memory_store import store as mem_store

    await mem_store.clear_all()
    return {"status": "cleared"}


@router.post("/memory/episodic/{session_id}", dependencies=[Depends(require_admin)])
async def summarise_episode(session_id: str, department: str = "general"):
    """Summarise a session into episodic memory."""
    from memory.episodic import summarise_session

    ep = await summarise_session(session_id, department)
    if not ep:
        return {"status": "skipped", "reason": "session too short or unavailable"}
    return {"status": "stored", "summary": ep.summary, "id": ep.id}
