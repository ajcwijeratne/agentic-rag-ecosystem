"""SQLite connection, schema initialization, and row helpers for the operating layer."""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Generator

from common.db import ensure_schema, open_db

logger = logging.getLogger(__name__)

PLAN_STATUSES = ("active", "paused", "complete", "archived")
TASK_STATUSES = ("todo", "doing", "blocked", "waiting_approval", "done", "cancelled")
TASK_TYPES = ("agent", "approval", "production", "memory", "manual")
_OPEN_TASK_STATUSES = ("todo", "doing", "blocked", "waiting_approval")


def _facade():
    from .. import operating as _op

    return _op


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS operating_plans (
            plan_id    TEXT PRIMARY KEY,
            title      TEXT NOT NULL,
            project    TEXT,
            goal       TEXT,
            status     TEXT NOT NULL,
            owner      TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            meta       TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS operating_tasks (
            task_id    TEXT PRIMARY KEY,
            plan_id    TEXT,
            title      TEXT NOT NULL,
            type       TEXT NOT NULL,
            status     TEXT NOT NULL,
            assignee   TEXT,
            priority   INTEGER NOT NULL DEFAULT 3,
            due        TEXT,
            target_id  TEXT,
            note       TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            meta       TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS project_memories (
            memory_id  TEXT PRIMARY KEY,
            project    TEXT NOT NULL,
            content    TEXT NOT NULL,
            source     TEXT,
            created_at TEXT NOT NULL,
            meta       TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS ix_op_plans_project ON operating_plans(project)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_op_tasks_plan ON operating_tasks(plan_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_op_tasks_status ON operating_tasks(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_project_memory_project ON project_memories(project)")


@contextmanager
def _db() -> Generator[sqlite3.Connection, None, None]:
    db_path = _facade()._DB_PATH
    with open_db(db_path) as conn:
        ensure_schema(conn, db_path, "orchestrator.operating", _init_schema)
        yield conn


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception as exc:
        logger.debug("Failed to parse operating JSON column: %s", exc)
        return default


def _row(row: sqlite3.Row) -> dict:
    data = dict(row)
    if "meta" in data:
        data["meta"] = _loads(data.get("meta"), {})
    return data
