"""Persistent content production pipeline."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from common.db import ensure_schema, open_db
from .doc_types import DOC_FORMATS, DOC_TYPES

logger = logging.getLogger(__name__)

STATES = (
    "idea",
    "brief",
    "research",
    "outline",
    "draft",
    "asset_plan",
    "render",
    "review",
    "publish",
    "measure",
    "cancelled",
)
STATE_ORDER = {state: i for i, state in enumerate(STATES)}
VIDEO_FORMATS = (
    "linkedin_short",
    "explainer_carousel",
    "talking_head_clip",
    "policy_briefing",
    "course_teaser",
    "proposal_walkthrough",
)
# Documents (client briefings, decision papers, proposals, decks) share the
# state machine. orchestrator/deliverables.py drives them; see doc_types.py.
FORMATS = VIDEO_FORMATS + tuple(DOC_TYPES)
JSON_FIELDS = {
    "brief", "research", "script", "asset_plan", "edit_plan", "review",
    "linked_assets", "publish_targets", "gates",
}

_DB_PATH = Path(os.getenv("MEDIA_DB_PATH", "data/media.db"))

_NEXT_ACTIONS = {
    "idea": ("Build brief", "brief-builder", "Turn the idea into a structured production brief."),
    "brief": ("Gather research", "research-producer", "Add evidence, citations, and source material."),
    "research": ("Create outline", "scriptwriter", "Shape the evidence into a narrative outline."),
    "outline": ("Draft script", "scriptwriter", "Write the first production-ready draft."),
    "draft": ("Plan assets", "storyboarder", "Map scenes, moments, and required assets."),
    "asset_plan": ("Prepare render", "editor", "Prepare the edit plan and render package."),
    "render": ("Run QA review", "qa-brand-reviewer", "Review claims, brand, rights, and accessibility."),
    "review": ("Approve publish", "operator", "Clear governance gates before anything goes live."),
    "publish": ("Record measures", "operator", "Capture outcome and performance signals."),
    "measure": ("Complete", "operator", "Production is through the measured workflow."),
    "cancelled": ("None", "n/a", "This production was cancelled and will not advance further."),
}

_DOC_NEXT_ACTIONS = {
    "idea": ("Build brief", "deliverables", "Turn Aaron's brief into a structured writing brief."),
    "brief": ("Gather evidence", "deliverables", "Pull sources and facts the document can cite."),
    "research": ("Create outline", "deliverables", "Shape the evidence into the document's sections."),
    "outline": ("Write draft", "deliverables", "Write the document into its Deliverables note."),
    "draft": ("Render document", "deliverables", "Render the note to a versioned file."),
    "asset_plan": ("Render document", "deliverables", "Render the note to a versioned file."),
    "render": ("Run quality review", "quality-reviewer", "Check evidence, structure, voice and fees."),
    "review": ("Approve for client", "Aaron", "Approve the client_sensitive gate. Nothing is sent automatically."),
    "publish": ("Send to client", "Aaron", "The approved file is ready. Aaron sends it himself."),
    "measure": ("Complete", "operator", "The document is approved and closed."),
}

ACTION_DEFINITIONS = {
    "brief": {"label": "Build brief", "from": "idea", "to": "brief"},
    "research": {"label": "Gather research", "from": "brief", "to": "research"},
    "outline": {"label": "Create outline", "from": "research", "to": "outline"},
    "draft": {"label": "Draft script", "from": "outline", "to": "draft"},
    "assets": {"label": "Plan assets", "from": "draft", "to": "asset_plan"},
    "render": {"label": "Prepare render", "from": "asset_plan", "to": "render"},
    "review": {"label": "Move to review", "from": "render", "to": "review"},
    "publish": {"label": "Approve publish", "from": "review", "to": "publish"},
    "measure": {"label": "Record measures", "from": "publish", "to": "measure"},
}

_TRANSITION_AGENTS = {
    ("idea", "brief"): [("brief-builder", "brief")],
    ("brief", "research"): [("research-producer", "research")],
    ("research", "outline"): [("scriptwriter", "script")],
    ("outline", "draft"): [("scriptwriter", "script")],
    ("draft", "asset_plan"): [("storyboarder", "asset_plan"), ("visual-director", "asset_plan")],
    ("asset_plan", "render"): [("editor", "edit_plan")],
    # QA runs on the way into review, so the review exists before any publish
    # approval is asked for (29 Nov 2026). It used to run at review -> publish,
    # after Aaron had approved: "Run QA review" took 0.1 s and reviewed nothing.
    ("render", "review"): [("qa-brand-reviewer", "review")],
}


async def call_wijerco_agent(**kwargs):
    from .wijerco_agent import call_wijerco_agent as _call_wijerco_agent

    return await _call_wijerco_agent(**kwargs)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS productions (
            production_id TEXT PRIMARY KEY,
            title         TEXT NOT NULL,
            project       TEXT,
            format        TEXT NOT NULL,
            state         TEXT NOT NULL DEFAULT 'idea',
            brief         TEXT,
            research      TEXT,
            script        TEXT,
            asset_plan    TEXT,
            edit_plan     TEXT,
            review        TEXT,
            linked_assets TEXT,
            publish_targets TEXT,
            gates         TEXT,
            owner         TEXT,
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS production_events (
            id            TEXT PRIMARY KEY,
            production_id TEXT NOT NULL,
            at            TEXT NOT NULL,
            from_state    TEXT,
            to_state      TEXT NOT NULL,
            actor         TEXT,
            note          TEXT
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(productions)").fetchall()}
    if "publish_targets" not in columns:
        conn.execute("ALTER TABLE productions ADD COLUMN publish_targets TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_productions_state ON productions(state)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_productions_project ON productions(project)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_production_events_prod ON production_events(production_id,at)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS production_locks (
            production_id TEXT PRIMARY KEY,
            holder        TEXT NOT NULL,
            until         REAL NOT NULL
        )
    """)


@contextmanager
def _db() -> Generator[sqlite3.Connection, None, None]:
    with open_db(_DB_PATH) as conn:
        ensure_schema(conn, _DB_PATH, "orchestrator.production", _init_schema)
        yield conn


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def _row_to_production(row: sqlite3.Row, *, with_events: bool = False) -> dict:
    data = dict(row)
    for field in JSON_FIELDS:
        default = [] if field in {"linked_assets", "publish_targets"} else {}
        data[field] = _loads(data.get(field), default)
    if with_events:
        with _db() as conn:
            events = conn.execute(
                "SELECT * FROM production_events WHERE production_id=? ORDER BY at ASC",
                (data["production_id"],),
            ).fetchall()
        data["events"] = [dict(e) for e in events]
    data["intelligence"] = _intelligence(data)
    return data


def _slice_ready(value: Any) -> bool:
    if isinstance(value, dict):
        return any(v not in ({}, [], "", None) for v in value.values())
    if isinstance(value, list):
        return bool(value)
    return bool(value)


def _asset_status(prod: dict[str, Any]) -> str:
    linked = prod.get("linked_assets") or []
    if linked:
        return f"{len(linked)} linked"
    if _slice_ready(prod.get("asset_plan")):
        return "planned"
    return "none"


def _priority(prod: dict[str, Any], pending_gates: list[dict[str, Any]]) -> int:
    state = prod.get("state") or "idea"
    base = 48 + (STATE_ORDER.get(state, 0) * 5)
    if state in {"review", "render"}:
        base += 12
    if pending_gates:
        base += 10
    if _slice_ready(prod.get("research")):
        base += 4
    if prod.get("project"):
        base += 4
    return max(1, min(100, base))


def _intelligence(prod: dict[str, Any]) -> dict[str, Any]:
    state = prod.get("state") or "idea"
    if state == "cancelled":
        label, actor, reason = _NEXT_ACTIONS["cancelled"]
        return {
            "next_action": label,
            "next_actor": actor,
            "next_reason": reason,
            "next_state": None,
            "gate_status": "cancelled",
            "pending_gates": [],
            "asset_status": _asset_status(prod),
            "missing_slices": [],
            "readiness": "cancelled",
            "confidence": "n/a",
            "priority": 0,
        }
    is_doc = prod.get("format") in DOC_FORMATS
    actions = _DOC_NEXT_ACTIONS if is_doc else _NEXT_ACTIONS
    label, actor, reason = actions.get(state, ("Review production", "operator", "Check the production state."))
    next_state = STATES[min(STATE_ORDER.get(state, 0) + 1, len(STATES) - 1)] if state in STATE_ORDER else state
    if is_doc and state in ("draft", "asset_plan"):
        next_state = "render"
    pending_gates: list[dict[str, Any]] = []
    try:
        from . import governance

        pending_gates = governance.pending_gates(prod, next_state)
    except Exception as exc:
        logger.debug("governance.pending_gates check failed for %s: %s", prod.get("production_id"), exc)
        pending_gates = []
    slices = ("brief", "research", "script", "edit_plan", "review") if is_doc else (
        "brief", "research", "script", "asset_plan", "edit_plan", "review")
    missing = [key for key in slices if not _slice_ready(prod.get(key))]
    readiness = "blocked" if pending_gates else "ready" if state in {"publish", "measure"} else "in_progress"
    confidence = "High" if len(missing) <= 2 else "Medium" if len(missing) <= 4 else "Low"
    return {
        "next_action": label,
        "next_actor": actor,
        "next_reason": reason,
        "next_state": next_state,
        "gate_status": "blocked" if pending_gates else "clear",
        "pending_gates": pending_gates,
        "asset_status": _asset_status(prod),
        "missing_slices": missing,
        "readiness": readiness,
        "confidence": confidence,
        "priority": _priority(prod, pending_gates),
    }


def _parse_agent_output(text: Any) -> dict:
    if isinstance(text, dict):
        if "answer" in text and isinstance(text["answer"], str):
            return _parse_agent_output(text["answer"])
        return text
    raw = str(text or "").strip()
    if not raw:
        return {"_raw": ""}
    fenced = raw
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) >= 3:
            fenced = parts[1].strip()
            if fenced.lower().startswith("json"):
                fenced = fenced[4:].strip()
    try:
        return json.loads(fenced)
    except Exception:
        return {"_raw": raw}


_CLOSED_STATES = ("publish", "measure", "cancelled")


class DuplicateProduction(ValueError):
    """An open production already has this title (29 Nov 2026: two copies of
    one game concept were created four minutes apart and both ran)."""

    def __init__(self, existing: dict):
        self.existing = existing
        super().__init__(
            f"An open production called {existing.get('title')!r} already exists "
            f"({existing.get('production_id')}, state {existing.get('state')})."
        )


def _norm_title(title: str | None) -> str:
    """Lower case, apostrophes dropped, anything else not a letter or digit
    as a space: "Maya's Times-Table Game!" matches "mayas times table game"."""
    text = re.sub(r"['\u2019]", "", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def find_open_by_title(title: str) -> dict | None:
    """The open production (not published, measured or cancelled) with this
    title, ignoring case and punctuation."""
    want = _norm_title(title)
    if not want:
        return None
    marks = ",".join("?" for _ in _CLOSED_STATES)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT * FROM productions WHERE state NOT IN ({marks}) ORDER BY created_at ASC",
            _CLOSED_STATES,
        ).fetchall()
    for row in rows:
        if _norm_title(row["title"]) == want:
            return _row_to_production(row)
    return None


def create_production(
    title: str,
    project: str | None,
    format: str,
    owner: str | None = None,
    publish_targets: list[Any] | None = None,
    allow_duplicate: bool = False,
) -> str:
    if format not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    if not allow_duplicate:
        existing = find_open_by_title(title)
        if existing:
            raise DuplicateProduction(existing)
    pid = str(uuid.uuid4())
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO productions (production_id,title,project,format,state,brief,research,script,"
            "asset_plan,edit_plan,review,linked_assets,publish_targets,gates,owner,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, title, project, format, "idea", "{}", "{}", "{}", "{}",
             "{}", "{}", "[]", json.dumps(publish_targets or [], ensure_ascii=False),
             "{}", owner, now, now),
        )
    return pid


def get_production(production_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM productions WHERE production_id=?", (production_id,)).fetchone()
    return _row_to_production(row, with_events=True) if row else None


def list_productions(state: str | None = None, project: str | None = None, limit: int = 200) -> list[dict]:
    clauses: list[str] = []
    params: list[Any] = []
    if state:
        clauses.append("state=?")
        params.append(state)
    if project:
        clauses.append("project=?")
        params.append(project)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT * FROM productions {where} ORDER BY updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row_to_production(row) for row in rows]


def update_production(production_id: str, **fields: Any) -> bool:
    allowed = {
        "title", "project", "format", "state", "brief", "research", "script",
        "asset_plan", "edit_plan", "review", "linked_assets", "publish_targets", "gates", "owner",
    }
    sets: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"field {key!r} is not editable")
        if key == "format" and value not in FORMATS:
            raise ValueError(f"format must be one of {FORMATS}")
        if key == "state" and value not in STATES:
            raise ValueError(f"state must be one of {STATES}")
        if key in JSON_FIELDS:
            value = json.dumps(value or ([] if key == "linked_assets" else {}), ensure_ascii=False)
        sets.append(f"{key}=?")
        params.append(value)
    if not sets:
        return False
    sets.append("updated_at=?")
    params.append(_now())
    params.append(production_id)
    with _db() as conn:
        cur = conn.execute(f"UPDATE productions SET {', '.join(sets)} WHERE production_id=?", params)
    return cur.rowcount > 0


def record_event(production_id: str, from_state: str | None, to_state: str, actor: str, note: str = "") -> str:
    eid = str(uuid.uuid4())
    with _db() as conn:
        conn.execute(
            "INSERT INTO production_events (id,production_id,at,from_state,to_state,actor,note) "
            "VALUES (?,?,?,?,?,?,?)",
            (eid, production_id, _now(), from_state, to_state, actor, note),
        )
    return eid


def transition(production_id: str, to_state: str, actor: str = "operator", note: str = "") -> dict:
    if to_state not in STATES:
        raise ValueError(f"to_state must be one of {STATES}")
    prod = get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    from_state = prod["state"]
    update_production(production_id, state=to_state)
    record_event(production_id, from_state, to_state, actor, note)
    return get_production(production_id) or {}


# Store each stage once (audit 15 Nov 2026, Phase 0 item 6).
#
# Each agent is handed the whole production record and, more often than not,
# hands the whole record back with its own work filled in. That echo used to
# be stored as the stage, so research held a copy of the brief, the script
# held research and brief, and each copy carried the event log. On wijerco on
# 13 Dec 2026 the "Sector Brief" record was 189,020 bytes, its script slice
# 41,774 bytes, and the daily brief 293 KB. _own_part() keeps only what the
# agent added: its own field, and any key that is not part of the record.
_RECORD_KEYS = JSON_FIELDS | {
    "production_id", "title", "project", "format", "state", "owner",
    "created_at", "updated_at", "events", "intelligence",
}
# Keys only a record has, never an agent's contract output. Three or more of
# them in one dict mean it is an echo of the record.
_ECHO_MARKERS = frozenset({
    "production_id", "format", "state", "created_at", "updated_at", "events",
    "intelligence", "linked_assets", "publish_targets", "gates",
})


def _is_echo(value: Any) -> bool:
    return isinstance(value, dict) and len(_ECHO_MARKERS & value.keys()) >= 3


def _own_part(value: Any, field: str, current: Any = None) -> Any:
    """What an agent actually produced for `field`, with echoes of the record removed.

    At any depth, a dict that echoes the record is reduced to its `field`
    content (less anything identical to the stage as already stored) plus
    the keys that are not record keys. Everything else passes through.
    """
    if isinstance(value, list):
        return [_own_part(v, field, None) for v in value]
    if not isinstance(value, dict):
        return value
    if not _is_echo(value):
        return {k: _own_part(v, field, None) for k, v in value.items()}
    own: dict[str, Any] = {}
    new = value.get(field)
    if isinstance(new, dict):
        before = current if isinstance(current, dict) else {}
        for k, v in _own_part(new, field, None).items():
            if before.get(k) != v:
                own[k] = v
    elif new not in (None, "", [], {}):
        own[field] = _own_part(new, field, None)
    for k, v in value.items():
        if k not in _RECORD_KEYS:
            own[k] = _own_part(v, field, None)
    return own


def compact_production(production_id: str, apply: bool = False) -> dict[str, Any]:
    """Remove nested copies of the record from a stored production's stages.

    For records written before 13 Dec 2026. Dry run unless apply=True.
    """
    prod = get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    before = {f: len(json.dumps(prod.get(f) or {}, ensure_ascii=False)) for f in _STAGE_SLICES}
    compacted = {f: _own_part(prod.get(f) or {}, f) for f in _STAGE_SLICES}
    after = {f: len(json.dumps(compacted[f], ensure_ascii=False)) for f in _STAGE_SLICES}
    changed = {f: compacted[f] for f in _STAGE_SLICES if after[f] != before[f]}
    if apply and changed:
        update_production(production_id, **changed)
    return {"production_id": production_id, "title": prod.get("title"), "applied": bool(apply and changed),
            "bytes_before": sum(before.values()), "bytes_after": sum(after.values()),
            "slices": {f: [before[f], after[f]] for f in _STAGE_SLICES if before[f] != after[f]}}


# The stages agents write to. review is left out of the placeholder check
# because QA quotes what it finds ("contains [Specify Sector]").
_STAGE_SLICES = ("brief", "research", "script", "asset_plan", "edit_plan", "review")
_PLACEHOLDER_SLICES = ("brief", "research", "script", "asset_plan", "edit_plan")


def placeholders_in(prod: dict) -> list[str]:
    """Unfilled template text in a production's working stages."""
    from .placeholders import find

    return find({f: prod.get(f) for f in _PLACEHOLDER_SLICES})


def _merge_slice(existing: Any, output: dict, from_state: str, to_state: str, subagent: str) -> dict:
    base = existing if isinstance(existing, dict) else {}
    key = "outline" if to_state == "outline" else ("draft" if to_state == "draft" else subagent.replace("-", "_"))
    if not base:
        return output
    merged = dict(base)
    merged[key] = output
    return merged


def _agent_query(prod: dict, from_state: str, to_state: str, subagent: str) -> str:
    # The event log and computed intelligence are bookkeeping, not material
    # for the next stage, and every copy an agent echoed back used to be stored.
    record = {k: v for k, v in prod.items() if k not in ("events", "intelligence")}
    return (
        f"Advance this content production from {from_state} to {to_state}.\n"
        f"Subagent: {subagent}.\n"
        "Return JSON that matches your role contract. Return only your own work "
        "for this stage; do not repeat the production record.\n\n"
        f"Production record:\n{json.dumps(record, ensure_ascii=False, indent=2)}"
    )


async def _run_agent(prod: dict, from_state: str, to_state: str, subagent: str) -> dict:
    result = await call_wijerco_agent(
        department="content_studio",
        query=_agent_query(prod, from_state, to_state, subagent),
        rag_context=[],
        conversation_history=[],
        subagent=subagent,
    )
    return _parse_agent_output(result.get("answer") if isinstance(result, dict) else result)


async def _ping_blocked(production_id: str, gate: str) -> None:
    notifier_url = os.getenv("NOTIFIER_URL", "http://localhost:8004")
    try:
        import httpx

        async with httpx.AsyncClient() as client:
            await client.post(
                f"{notifier_url}/notify",
                json={
                    "title": "Production gate needs approval",
                    "body": f"{gate} is blocking production {production_id}",
                    "tags": ["production", "governance"],
                },
                timeout=5.0,
            )
    except Exception as exc:
        logger.debug("Blocked production notification failed for %s: %s", production_id, exc)


_LOCK_TTL_SEC = float(os.getenv("PRODUCTION_LOCK_TTL", "1800"))


def _try_lock(production_id: str, holder: str) -> bool:
    """Take the advance lock for a production. Shared by the daemon and the
    API (separate processes) through media.db. A lock older than
    PRODUCTION_LOCK_TTL seconds is treated as abandoned."""
    now = time.time()
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT until FROM production_locks WHERE production_id=?", (production_id,)).fetchone()
        if row and float(row["until"]) > now:
            return False
        conn.execute(
            "INSERT OR REPLACE INTO production_locks (production_id, holder, until) VALUES (?,?,?)",
            (production_id, holder, now + _LOCK_TTL_SEC),
        )
    return True


def _release_lock(production_id: str, holder: str) -> None:
    try:
        with _db() as conn:
            conn.execute("DELETE FROM production_locks WHERE production_id=? AND holder=?", (production_id, holder))
    except Exception as exc:
        logger.warning("Failed to release production lock for %s: %s", production_id, exc)


async def advance(production_id: str, actor: str = "operator") -> dict:
    """Advance a production by one state. Only one advance runs per
    production at a time: on 29 Nov 2026 Apex and the daemon advanced the same
    production together, logging brief -> brief and draft -> draft and paying
    for two scripts. A second caller now gets busy=True and nothing runs."""
    holder = uuid.uuid4().hex
    if not _try_lock(production_id, holder):
        prod = get_production(production_id)
        if not prod:
            raise KeyError("production not found")
        return {"busy": True, "production": prod, "agent_output": [],
                "detail": "Another step for this production is already running."}
    try:
        return await _advance(production_id, actor)
    finally:
        _release_lock(production_id, holder)


async def _advance(production_id: str, actor: str = "operator") -> dict:
    from . import governance
    from media import render as render_service

    prod = get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    if prod.get("format") in DOC_FORMATS:
        from .deliverables import advance_document

        return await advance_document(production_id, actor=actor)
    state = prod["state"]
    idx = STATE_ORDER[state]
    if idx >= len(STATES) - 1:
        return {"production": prod, "agent_output": {}, "done": True}
    next_state = STATES[idx + 1]

    held = placeholders_in(prod)
    if held:
        return {"blocked": True, "gate": None, "reason": "placeholders", "placeholders": held,
                "production": prod, "agent_output": [],
                "detail": ("Unfilled template text: " + ", ".join(held) + ". Nothing moves on "
                           "until it is filled. Cancel the production, or move it on by hand "
                           "if the brackets are meant to stay.")}

    agent_outputs: list[dict[str, Any]] = []
    if next_state == "publish" and not _slice_ready(prod.get("review")):
        # Reached review before QA moved ahead of approval: review it now, so
        # the approval has a review to look at.
        output = _own_part(await _run_agent(prod, "render", "review", "qa-brand-reviewer"),
                           "review", prod.get("review"))
        update_production(production_id, review=_merge_slice(prod.get("review"), output, "render", "review", "qa-brand-reviewer"))
        prod = get_production(production_id) or prod
        agent_outputs.append({"subagent": "qa-brand-reviewer", "field": "review", "output": output})

    pending = governance.pending_gates(prod, next_state)
    if pending:
        await _ping_blocked(production_id, pending[0]["gate"])
        return {"blocked": True, "gate": pending[0]["gate"], "pending": pending, "production": prod,
                "agent_output": agent_outputs}

    for subagent, field in _TRANSITION_AGENTS.get((state, next_state), []):
        current = prod.get(field) or {}
        output = _own_part(await _run_agent(prod, state, next_state, subagent), field, current)
        update_production(production_id, **{field: _merge_slice(current, output, state, next_state, subagent)})
        prod = get_production(production_id) or prod
        agent_outputs.append({"subagent": subagent, "field": field, "output": output})

    if state == "asset_plan" and next_state == "render":
        render_result = render_service.render(production_id, prod["format"], _render_props(prod))
        if render_result.get("asset_id"):
            linked = list(prod.get("linked_assets") or [])
            linked.append(render_result["asset_id"])
            update_production(production_id, linked_assets=linked)
        agent_outputs.append({"subagent": "render-service", "field": "linked_assets", "output": render_result})

    updated = transition(production_id, next_state, actor, f"advanced from {state}")
    if next_state == "publish" and updated.get("publish_targets"):
        from publishers import service as publication_service

        publication_results = await publication_service.publish_targets(updated, actor=actor)
        agent_outputs.append({
            "subagent": "publication-service",
            "field": "publications",
            "output": publication_results,
        })
    return {"production": updated, "agent_output": agent_outputs}


async def run_action(production_id: str, action: str, actor: str = "operator") -> dict:
    action_key = (action or "").strip().lower()
    if action_key not in ACTION_DEFINITIONS:
        raise ValueError(f"action must be one of {tuple(ACTION_DEFINITIONS)}")
    prod = get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    spec = ACTION_DEFINITIONS[action_key]
    if prod.get("state") != spec["from"]:
        raise ValueError(
            f"{spec['label']} can only run from {spec['from']}; "
            f"production is currently {prod.get('state')}"
        )
    result = await advance(production_id, actor=actor)
    result["action"] = {"key": action_key, **spec}
    return result


def _render_props(prod: dict) -> dict:
    from media import render as render_service

    return render_service.build_props(prod)


def board() -> dict[str, list[dict[str, str]]]:
    columns = {"Ideas": [], "Drafting": [], "In Production": [], "Review": [], "Published": [], "Cancelled": []}
    mapping = {
        "idea": "Ideas",
        "brief": "Ideas",
        "research": "Drafting",
        "outline": "Drafting",
        "draft": "Drafting",
        "asset_plan": "In Production",
        "render": "In Production",
        "review": "Review",
        "publish": "Published",
        "measure": "Published",
        "cancelled": "Cancelled",
    }
    for prod in list_productions(limit=500):
        state = prod["state"]
        intel = prod.get("intelligence") or {}
        st = (
            "st-fail" if intel.get("gate_status") == "blocked"
            else "st-good" if state in ("publish", "measure")
            else "st-warn" if state in ("review", "render")
            else "st-mute"
        )
        columns[mapping[state]].append({
            "title": prod["title"],
            "t": prod["title"],
            "cap": prod["format"],
            "p": prod["format"],
            "status": state,
            "st": st,
            "meta": prod.get("project") or prod.get("owner") or "",
            "m": state,
            "production_id": prod["production_id"],
            "next_action": intel.get("next_action", ""),
            "next_actor": intel.get("next_actor", ""),
            "gate_status": intel.get("gate_status", "clear"),
            "asset_status": intel.get("asset_status", "none"),
            "confidence": intel.get("confidence", "Low"),
            "priority": intel.get("priority", 1),
            "readiness": intel.get("readiness", "in_progress"),
            "updated_at": prod.get("updated_at", ""),
        })
    return columns


def intelligence() -> dict[str, Any]:
    """Summarise production health and recommend the next operating move."""
    productions = list_productions(limit=500)
    active = [p for p in productions if p.get("state") not in {"publish", "measure"}]
    blocked: list[dict[str, Any]] = []
    weak_evidence: list[dict[str, Any]] = []
    asset_gaps: list[dict[str, Any]] = []
    ready_to_generate: list[dict[str, Any]] = []
    ready_actions: list[dict[str, Any]] = []

    for prod in active:
        intel = prod.get("intelligence") or {}
        item = {
            "production_id": prod.get("production_id"),
            "title": prod.get("title"),
            "project": prod.get("project"),
            "format": prod.get("format"),
            "state": prod.get("state"),
            "priority": intel.get("priority", 0),
            "confidence": intel.get("confidence", "Low"),
            "next_action": intel.get("next_action", "Review production"),
            "next_actor": intel.get("next_actor", "operator"),
            "reason": intel.get("next_reason", ""),
            "gate_status": intel.get("gate_status", "clear"),
            "asset_status": intel.get("asset_status", "none"),
        }
        if intel.get("gate_status") == "blocked":
            blocked.append({**item, "pending_gates": intel.get("pending_gates", [])})
            continue
        ready_actions.append(item)
        state_index = STATE_ORDER.get(str(prod.get("state")), 0)
        if state_index >= STATE_ORDER["research"] and not _slice_ready(prod.get("research")):
            weak_evidence.append({**item, "reason": "Research slice is empty for a production beyond the research stage."})
        if prod.get("format") in DOC_FORMATS:
            continue  # documents have no media assets to plan or generate
        if prod.get("state") in {"draft", "asset_plan", "render", "review"} and intel.get("asset_status") == "none":
            asset_gaps.append({**item, "reason": "Production is approaching render/review without linked or planned assets."})
        if prod.get("state") in {"asset_plan", "render", "review"} and intel.get("asset_status") == "planned":
            ready_to_generate.append({**item, "reason": "Asset plan exists and can be sent to media generation."})

    ready_actions.sort(key=lambda x: (-int(x.get("priority") or 0), str(x.get("title") or "")))
    blocked.sort(key=lambda x: (-int(x.get("priority") or 0), str(x.get("title") or "")))
    weak_evidence.sort(key=lambda x: (-int(x.get("priority") or 0), str(x.get("title") or "")))
    asset_gaps.sort(key=lambda x: (-int(x.get("priority") or 0), str(x.get("title") or "")))
    ready_to_generate.sort(key=lambda x: (-int(x.get("priority") or 0), str(x.get("title") or "")))

    next_best = ready_actions[0] if ready_actions else (blocked[0] if blocked else None)
    daily_run = []
    if blocked:
        daily_run.append({
            "title": "Clear production approvals",
            "detail": f"{len(blocked)} production(s) are blocked by governance gates.",
            "type": "approval",
        })
    if next_best and next_best not in blocked:
        daily_run.append({
            "title": next_best.get("next_action"),
            "detail": next_best.get("title"),
            "type": "production",
            "production_id": next_best.get("production_id"),
        })
    if weak_evidence:
        daily_run.append({
            "title": "Repair weak evidence",
            "detail": f"{len(weak_evidence)} production(s) need evidence before review.",
            "type": "quality",
        })
    if ready_to_generate:
        daily_run.append({
            "title": "Generate planned media",
            "detail": f"{len(ready_to_generate)} production(s) have an asset plan ready for media tools.",
            "type": "media",
        })
    if asset_gaps:
        daily_run.append({
            "title": "Resolve asset gaps",
            "detail": f"{len(asset_gaps)} production(s) need asset planning or linked assets.",
            "type": "production",
        })

    return {
        "summary": {
            "active": len(active),
            "blocked": len(blocked),
            "weak_evidence": len(weak_evidence),
            "asset_gaps": len(asset_gaps),
            "ready_to_generate": len(ready_to_generate),
            "ready_actions": len(ready_actions),
        },
        "next_best": next_best,
        "blocked": blocked[:10],
        "weak_evidence": weak_evidence[:10],
        "asset_gaps": asset_gaps[:10],
        "ready_to_generate": ready_to_generate[:10],
        "daily_run": daily_run[:6],
    }
