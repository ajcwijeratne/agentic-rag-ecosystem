"""Project memory persistence, candidate/evidence filtering, and forget/restore."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from typing import Any

from .db import _facade, _loads, _now, _row

logger = logging.getLogger(__name__)

# Project memory holds two kinds of row. Most are knowledge: facts Aaron or
# the system recorded on purpose. Rows whose meta.kind is CANDIDATE_KIND are
# evidence: claims an agent made, kept only until
# memory.consolidation.verify_candidates() checks them against the knowledge
# base (Aaron's rule, 4 Sep 2026; constitution rule memory.evidence-not-knowledge).
# memory.memory_agent.CANDIDATE_KIND must stay equal to this; a test checks.
CANDIDATE_KIND = "agent_candidate"

# A fact Aaron told Apex to forget (rule memory.aaron-forgets). The row is kept,
# with its earlier kind in meta.was_kind, so the forget can be undone and the
# ledger entry still points at something, but no reader gets it back.
FORGOTTEN_KIND = "forgotten"

_KIND_SQL = "CASE WHEN json_valid(meta) THEN json_extract(meta, '$.kind') END"

_STOP_TERMS = {
    "the", "and", "that", "this", "with", "for", "from", "about", "his", "her",
    "our", "are", "was", "were", "has", "have", "had", "not", "but", "you", "your",
}


def _terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", (text or "").lower())) - _STOP_TERMS


def add_project_memory(project: str, content: str, *, source: str = "operator", meta: dict | None = None) -> str:
    op = _facade()
    memory_id = str(uuid.uuid4())
    with op._db() as conn:
        conn.execute(
            "INSERT INTO project_memories (memory_id,project,content,source,created_at,meta) VALUES (?,?,?,?,?,?)",
            (memory_id, project, content, source, _now(), json.dumps(meta or {})),
        )
    try:
        from .. import guard

        kind = (meta or {}).get("kind")
        tier = "evidence" if kind == op.CANDIDATE_KIND else "knowledge"
        guard.record(
            "memory_write",
            project,
            tier,
            rule="memory.evidence-not-knowledge" if tier == "evidence" else ("memory.aaron-word" if source == "aaron" else None),
            actor=source,
            detail={"memory_id": memory_id, "kind": kind, "text": content[:200]},
        )
    except Exception as exc:  # noqa: BLE001 - the ledger never blocks a write
        logger.debug("guard.record failed on project memory write: %s", exc)
    return memory_id


def list_project_memory(
    project: str | None = None,
    limit: int = 100,
    *,
    include_evidence: bool = False,
    kind: str | None = None,
) -> list[dict]:
    """Newest first. Knowledge only unless include_evidence or kind says otherwise."""
    op = _facade()
    clauses: list[str] = []
    params: list[Any] = []
    if project:
        clauses.append("project=?")
        params.append(project)
    if kind:
        clauses.append(f"{_KIND_SQL} = ?")
        params.append(kind)
    elif not include_evidence:
        clauses.append(f"COALESCE({_KIND_SQL}, '') NOT IN (?, ?)")
        params.extend([op.CANDIDATE_KIND, op.FORGOTTEN_KIND])
    else:
        clauses.append(f"COALESCE({_KIND_SQL}, '') <> ?")
        params.append(op.FORGOTTEN_KIND)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    try:
        with op._db() as conn:
            rows = conn.execute(
                f"SELECT * FROM project_memories {where} ORDER BY created_at DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
        return [_row(r) for r in rows]
    except sqlite3.OperationalError as exc:
        if "json" not in str(exc).lower():
            raise
    where = "WHERE project=?" if project else ""
    with op._db() as conn:
        rows = conn.execute(
            f"SELECT * FROM project_memories {where} ORDER BY created_at DESC",
            [project] if project else [],
        ).fetchall()
    out = []
    for r in rows:
        row = _row(r)
        row_kind = (row.get("meta") or {}).get("kind")
        if kind and row_kind != kind:
            continue
        if not kind and not include_evidence and row_kind == op.CANDIDATE_KIND:
            continue
        if not kind and row_kind == op.FORGOTTEN_KIND:
            continue
        out.append(row)
        if len(out) >= limit:
            break
    return out


def find_project_memory(text: str, *, project: str | None = None, limit: int = 3) -> list[dict]:
    """Knowledge rows that best match some words, best first, each with a score."""
    op = _facade()
    want = _terms(text)
    if not want:
        return []
    scored = []
    for row in op.list_project_memory(project=project, limit=500):
        have = _terms(row.get("content", ""))
        if not have:
            continue
        score = len(want & have) / len(want)
        if score > 0:
            scored.append({**row, "score": round(score, 3)})
    scored.sort(key=lambda r: (r["score"], r.get("created_at") or ""), reverse=True)
    return scored[:limit]


def forget_project_memory(memory_id: str, *, actor: str = "aaron", channel: str = "") -> dict | None:
    """Mark one fact forgotten so no reader gets it again. Returns the row, or None."""
    op = _facade()
    with op._db() as conn:
        row = conn.execute("SELECT * FROM project_memories WHERE memory_id=?", (memory_id,)).fetchone()
        if row is None:
            return None
        data = _row(row)
        meta = data.get("meta") or {}
        if meta.get("kind") == op.FORGOTTEN_KIND:
            return data
        meta = {
            **meta,
            "was_kind": meta.get("kind"),
            "kind": op.FORGOTTEN_KIND,
            "forgotten_at": _now(),
            "forgotten_by": actor,
            "forgotten_via": channel,
        }
        conn.execute("UPDATE project_memories SET meta=? WHERE memory_id=?", (json.dumps(meta), memory_id))
    data["meta"] = meta
    try:
        from .. import guard

        guard.record(
            "memory_write",
            data.get("project") or "general",
            "forgotten",
            rule="memory.aaron-forgets",
            actor=actor,
            detail={"memory_id": memory_id, "channel": channel, "text": (data.get("content") or "")[:200]},
        )
    except Exception as exc:  # noqa: BLE001 - the ledger never blocks a write
        logger.debug("guard.record failed on project memory forget: %s", exc)
    return data


def restore_project_memory(memory_id: str) -> bool:
    """Undo a forget: the row gets its earlier kind back."""
    op = _facade()
    with op._db() as conn:
        row = conn.execute("SELECT meta FROM project_memories WHERE memory_id=?", (memory_id,)).fetchone()
        if row is None:
            return False
        meta = _loads(row["meta"], {})
        if meta.get("kind") != op.FORGOTTEN_KIND:
            return False
        meta["kind"] = meta.pop("was_kind", None)
        if meta["kind"] is None:
            meta.pop("kind")
        for k in ("forgotten_at", "forgotten_by", "forgotten_via"):
            meta.pop(k, None)
        conn.execute("UPDATE project_memories SET meta=? WHERE memory_id=?", (json.dumps(meta), memory_id))
    return True
