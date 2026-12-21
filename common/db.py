"""Shared WAL-enabled SQLite connection and schema-initialization helpers."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Generator

logger = logging.getLogger(__name__)

_SCHEMA_LOCK = threading.RLock()
# Maps (resolved_path_str, schema_key) -> (st_dev, st_ino, min_schema_version)
_SCHEMA_CACHE: dict[tuple[str, str], tuple[int, int, int]] = {}


def reset_schema_cache() -> None:
    """Clear the cached schema-initialization entries (useful in tests or after restore)."""
    with _SCHEMA_LOCK:
        _SCHEMA_CACHE.clear()


def _enable_wal(conn: sqlite3.Connection) -> None:
    """Switch connection/database to WAL mode, retrying briefly if another connection races."""
    for attempt in range(40):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" not in msg and "busy" not in msg) or attempt == 39:
                raise
            time.sleep(min(0.25, 0.02 * (attempt + 1)))


@contextmanager
def open_db(
    path: Path | str,
    *,
    busy_timeout_ms: int = 30000,
    wal: bool = True,
    row_factory: bool = True,
) -> Generator[sqlite3.Connection, None, None]:
    """Open a SQLite connection with WAL, busy_timeout, foreign_keys, and clean tx handling."""
    raw_path = str(path)
    is_memory = raw_path == ":memory:"
    db_path = Path(path)
    if not is_memory:
        db_path.parent.mkdir(parents=True, exist_ok=True)

    timeout_s = max(0.0, float(busy_timeout_ms) / 1000.0)
    target = ":memory:" if is_memory else str(db_path)
    conn: sqlite3.Connection | None = None
    for attempt in range(40):
        try:
            conn = sqlite3.connect(
                target,
                check_same_thread=False,
                timeout=timeout_s,
            )
            break
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" not in msg and "busy" not in msg) or attempt == 39:
                raise
            time.sleep(min(0.25, 0.02 * (attempt + 1)))
    assert conn is not None
    try:
        if row_factory:
            conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        if wal and not is_memory:
            with _SCHEMA_LOCK:
                _enable_wal(conn)
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except sqlite3.Error as rollback_exc:
                logger.debug("SQLite rollback failed for %s: %s", raw_path, rollback_exc)
            raise
    finally:
        conn.close()


def _current_file_sig(conn: sqlite3.Connection, resolved_path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(resolved_path)
    except OSError:
        return None
    row = conn.execute("PRAGMA schema_version").fetchone()
    schema_ver = int(row[0]) if row is not None else 0
    return (st.st_dev, st.st_ino, schema_ver)


def ensure_schema(
    conn: sqlite3.Connection,
    path: Path | str,
    schema_key: str,
    ddl_fn: Callable[[sqlite3.Connection], None],
) -> bool:
    """Initialize `schema_key` on `path` once per underlying database file lifecycle.

    Thread-safe and automatically re-runs `ddl_fn` if the database file at `path`
    was deleted/recreated or truncated (e.g. across `tmp_path` test reloads).
    Returns True if `ddl_fn` was executed, False if satisfied from cache.
    """
    if str(path) == ":memory:":
        ddl_fn(conn)
        conn.commit()
        return True

    resolved = str(Path(path).resolve())
    cache_key = (resolved, schema_key)
    with _SCHEMA_LOCK:
        cached = _SCHEMA_CACHE.get(cache_key)
        if cached is not None:
            sig = _current_file_sig(conn, resolved)
            if sig is not None:
                c_dev, c_ino, c_min_ver = cached
                s_dev, s_ino, s_ver = sig
                if s_dev == c_dev and s_ino == c_ino and s_ver >= c_min_ver:
                    return False

        ddl_fn(conn)
        conn.commit()
        sig = _current_file_sig(conn, resolved)
        if sig is not None:
            _SCHEMA_CACHE[cache_key] = sig
        return True
