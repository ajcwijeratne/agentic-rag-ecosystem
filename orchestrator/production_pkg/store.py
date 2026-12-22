"""SQLite persistence, schema initialization, and CRUD operations for content productions."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from common.db import ensure_schema, open_db

from ..doc_types import DOC_TYPES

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
FORMATS = VIDEO_FORMATS + tuple(DOC_TYPES)
JSON_FIELDS = {
    "brief",
    "research",
    "script",
    "asset_plan",
    "edit_plan",
    "review",
    "linked_assets",
    "publish_targets",
    "gates",
}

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
    ("render", "review"): [("qa-brand-reviewer", "review")],
}

_CLOSED_STATES = ("publish", "measure", "cancelled")


class DuplicateProduction(ValueError):
    """An open production already has this title."""

    def __init__(self, existing: dict):
        self.existing = existing
        super().__init__(
            f"An open production called {existing.get('title')!r} already exists "
            f"({existing.get('production_id')}, state {existing.get('state')})."
        )


def _facade():
    from .. import production as _p

    return _p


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


def _db_path() -> Path:
    f = _facade()
    if f._DB_PATH != f._DEFAULT_DB_PATH:
        return Path(f._DB_PATH)
    return Path(os.getenv("MEDIA_DB_PATH", "data/media.db"))


@contextmanager
def _db() -> Generator[sqlite3.Connection, None, None]:
    path = _db_path()
    with open_db(path) as conn:
        ensure_schema(conn, path, "orchestrator.production", _init_schema)
        yield conn


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception as exc:
        logger.debug("production JSON column parse failed: %s", exc)
        return default


def _row_to_production(row: sqlite3.Row, *, with_events: bool = False) -> dict:
    f = _facade()
    data = dict(row)
    for field in JSON_FIELDS:
        default = [] if field in {"linked_assets", "publish_targets"} else {}
        data[field] = _loads(data.get(field), default)
    if with_events:
        with f._db() as conn:
            events = conn.execute(
                "SELECT * FROM production_events WHERE production_id=? ORDER BY at ASC",
                (data["production_id"],),
            ).fetchall()
        data["events"] = [dict(e) for e in events]
    data["intelligence"] = f._intelligence(data)
    return data


def _norm_title(title: str | None) -> str:
    """Lower case, apostrophes dropped, non-alphanumerics collapsed to spaces."""
    text = re.sub(r"['\u2019]", "", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def find_open_by_title(title: str) -> dict | None:
    """The open production with this title, ignoring case and punctuation."""
    f = _facade()
    want = _norm_title(title)
    if not want:
        return None
    marks = ",".join("?" for _ in _CLOSED_STATES)
    with f._db() as conn:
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
    f = _facade()
    if format not in f.FORMATS:
        raise ValueError(f"format must be one of {f.FORMATS}")
    if not allow_duplicate:
        existing = f.find_open_by_title(title)
        if existing:
            raise f.DuplicateProduction(existing)
    pid = str(uuid.uuid4())
    now = _now()
    with f._db() as conn:
        conn.execute(
            "INSERT INTO productions (production_id,title,project,format,state,brief,research,script,"
            "asset_plan,edit_plan,review,linked_assets,publish_targets,gates,owner,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                title,
                project,
                format,
                "idea",
                "{}",
                "{}",
                "{}",
                "{}",
                "{}",
                "{}",
                "[]",
                json.dumps(publish_targets or [], ensure_ascii=False),
                "{}",
                owner,
                now,
                now,
            ),
        )
    return pid


def get_production(production_id: str) -> dict | None:
    f = _facade()
    with f._db() as conn:
        row = conn.execute("SELECT * FROM productions WHERE production_id=?", (production_id,)).fetchone()
    return _row_to_production(row, with_events=True) if row else None


def list_productions(state: str | None = None, project: str | None = None, limit: int = 200) -> list[dict]:
    f = _facade()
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
    with f._db() as conn:
        rows = conn.execute(
            f"SELECT * FROM productions {where} ORDER BY updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row_to_production(row) for row in rows]


def update_production(production_id: str, **fields: Any) -> bool:
    f = _facade()
    allowed = {
        "title",
        "project",
        "format",
        "state",
        "brief",
        "research",
        "script",
        "asset_plan",
        "edit_plan",
        "review",
        "linked_assets",
        "publish_targets",
        "gates",
        "owner",
    }
    sets: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"field {key!r} is not editable")
        if key == "format" and value not in f.FORMATS:
            raise ValueError(f"format must be one of {f.FORMATS}")
        if key == "state" and value not in f.STATES:
            raise ValueError(f"state must be one of {f.STATES}")
        if key in JSON_FIELDS:
            value = json.dumps(value or ([] if key == "linked_assets" else {}), ensure_ascii=False)
        sets.append(f"{key}=?")
        params.append(value)
    if not sets:
        return False
    sets.append("updated_at=?")
    params.append(_now())
    params.append(production_id)
    with f._db() as conn:
        cur = conn.execute(f"UPDATE productions SET {', '.join(sets)} WHERE production_id=?", params)
    return cur.rowcount > 0


def record_event(
    production_id: str,
    from_state: str | None,
    to_state: str,
    actor: str,
    note: str = "",
) -> str:
    f = _facade()
    eid = str(uuid.uuid4())
    with f._db() as conn:
        conn.execute(
            "INSERT INTO production_events (id,production_id,at,from_state,to_state,actor,note) "
            "VALUES (?,?,?,?,?,?,?)",
            (eid, production_id, _now(), from_state, to_state, actor, note),
        )
    return eid


def transition(production_id: str, to_state: str, actor: str = "operator", note: str = "") -> dict:
    f = _facade()
    if to_state not in f.STATES:
        raise ValueError(f"to_state must be one of {f.STATES}")
    prod = f.get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    from_state = prod["state"]
    f.update_production(production_id, state=to_state)
    f.record_event(production_id, from_state, to_state, actor, note)
    return f.get_production(production_id) or {}
