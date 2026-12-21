"""Unit tests for shared SQLite WAL helper, monolith facades, and exception hygiene."""

from __future__ import annotations

import ast
import asyncio
import concurrent.futures
import importlib
import sqlite3
from pathlib import Path

import pytest
import yaml

from common.db import ensure_schema, open_db, reset_schema_cache

REPO = Path(__file__).resolve().parents[2]


def test_open_db_enables_wal_busy_timeout_foreign_keys_and_row_factory(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "dir" / "wal_check.db"
    with open_db(db_path, busy_timeout_ms=15000) as conn:
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        busy = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
        fk = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT NOT NULL)")
        conn.execute("INSERT INTO items (label) VALUES (?)", ("alpha",))
        row = conn.execute("SELECT id, label FROM items").fetchone()
        assert journal == "wal"
        assert busy == 15000
        assert fk == 1
        assert isinstance(row, sqlite3.Row)
        assert row["label"] == "alpha"

    assert db_path.is_file()

    plain_path = tmp_path / "plain.db"
    with open_db(plain_path, busy_timeout_ms=5000, wal=False, row_factory=False) as conn:
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        row = conn.execute("SELECT 42").fetchone()
        assert journal != "wal"
        assert isinstance(row, tuple)
        assert row == (42,)


def test_open_db_commits_on_exit_rolls_back_on_error_and_closes(tmp_path: Path) -> None:
    db_path = tmp_path / "tx.db"
    with open_db(db_path) as conn:
        conn.execute("CREATE TABLE ledger (id INTEGER PRIMARY KEY, note TEXT NOT NULL)")
        conn.execute("INSERT INTO ledger (note) VALUES ('committed')")

    leaked_conn: sqlite3.Connection | None = None
    with pytest.raises(RuntimeError, match="simulated failure"):
        with open_db(db_path) as conn:
            leaked_conn = conn
            conn.execute("INSERT INTO ledger (note) VALUES ('should_rollback')")
            raise RuntimeError("simulated failure")

    assert leaked_conn is not None
    with pytest.raises(sqlite3.ProgrammingError):
        leaked_conn.execute("SELECT 1")

    with open_db(db_path) as conn:
        notes = [r["note"] for r in conn.execute("SELECT note FROM ledger ORDER BY id").fetchall()]
    assert notes == ["committed"]


def test_ensure_schema_caches_and_reinits_on_recreate_truncate_or_reset(tmp_path: Path) -> None:
    reset_schema_cache()
    db_path = tmp_path / "shared.db"
    calls_a = 0
    calls_b = 0

    def ddl_a(conn: sqlite3.Connection) -> None:
        nonlocal calls_a
        calls_a += 1
        conn.execute("CREATE TABLE IF NOT EXISTS alpha (id INTEGER PRIMARY KEY, name TEXT)")

    def ddl_b(conn: sqlite3.Connection) -> None:
        nonlocal calls_b
        calls_b += 1
        conn.execute("CREATE TABLE IF NOT EXISTS beta (id INTEGER PRIMARY KEY, name TEXT)")

    # First open initializes schema A once; subsequent opens hit the cache.
    with open_db(db_path) as conn:
        assert ensure_schema(conn, db_path, "test.alpha", ddl_a) is True
        conn.execute("INSERT INTO alpha (name) VALUES ('one')")
    with open_db(db_path) as conn:
        assert ensure_schema(conn, db_path, "test.alpha", ddl_a) is False
        assert conn.execute("SELECT COUNT(*) FROM alpha").fetchone()[0] == 1
    assert calls_a == 1

    # A second store sharing the same SQLite file initializes independently without invalidating A.
    with open_db(db_path) as conn:
        assert ensure_schema(conn, db_path, "test.beta", ddl_b) is True
        assert ensure_schema(conn, db_path, "test.alpha", ddl_a) is False
    assert calls_a == 1
    assert calls_b == 1

    # Deleting the DB file (+ WAL/SHM sidecars) and recreating at the exact same path forces re-init.
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)

    with open_db(db_path) as conn:
        assert ensure_schema(conn, db_path, "test.alpha", ddl_a) is True
        conn.execute("INSERT INTO alpha (name) VALUES ('recreated')")
        assert conn.execute("SELECT COUNT(*) FROM alpha").fetchone()[0] == 1
    assert calls_a == 2

    # Truncating the file in-place also invalidates the cached schema_version and re-initializes.
    for suffix in ("-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    db_path.write_bytes(b"")

    with open_db(db_path) as conn:
        assert ensure_schema(conn, db_path, "test.alpha", ddl_a) is True
        assert conn.execute("SELECT COUNT(*) FROM alpha").fetchone()[0] == 0
    assert calls_a == 3

    # Explicit reset_schema_cache() forces DDL re-run on next ensure_schema call.
    reset_schema_cache()
    with open_db(db_path) as conn:
        assert ensure_schema(conn, db_path, "test.alpha", ddl_a) is True
    assert calls_a == 4


def test_ensure_schema_is_thread_safe(tmp_path: Path) -> None:
    reset_schema_cache()
    db_path = tmp_path / "threaded.db"
    ddl_runs = 0

    def ddl(conn: sqlite3.Connection) -> None:
        nonlocal ddl_runs
        ddl_runs += 1
        conn.execute("CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, worker INTEGER)")

    def worker(idx: int) -> None:
        with open_db(db_path) as conn:
            ensure_schema(conn, db_path, "test.threaded", ddl)
            conn.execute("INSERT INTO items (worker) VALUES (?)", (idx,))

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(worker, range(12)))

    assert ddl_runs == 1
    with open_db(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    assert count == 12


@pytest.mark.parametrize(
    "rel_path",
    [
        "orchestrator/deliverables.py",
        "orchestrator/agent_executor.py",
        "orchestrator/operating.py",
    ],
)
def test_decomposed_facades_are_under_loc_budget(rel_path: str) -> None:
    path = REPO / rel_path
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) < 250, f"{rel_path} has {len(lines)} LOC (expected < 250 and < 300)"


def test_facades_preserve_all_constitution_enforced_by_symbols() -> None:
    rules_data = yaml.safe_load((REPO / "constitution" / "rules.yaml").read_text(encoding="utf-8"))
    watched = {
        "orchestrator/deliverables.py": "orchestrator.deliverables",
        "orchestrator/agent_executor.py": "orchestrator.agent_executor",
        "orchestrator/operating.py": "orchestrator.operating",
        "harness/store.py": "harness.store",
    }
    checked = 0
    for rule in rules_data["rules"]:
        for ref in rule.get("enforced_by") or []:
            rel_path, symbol = ref.split("::", 1)
            if rel_path not in watched:
                continue
            tree = ast.parse((REPO / rel_path).read_text(encoding="utf-8"))
            top_names: set[str] = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    top_names.add(node.name)
                elif isinstance(node, ast.Assign):
                    top_names.update(t.id for t in node.targets if isinstance(t, ast.Name))
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    top_names.add(node.target.id)
            assert symbol in top_names, f"{rel_path} missing top-level AST definition for {symbol}"
            mod = importlib.import_module(watched[rel_path])
            assert hasattr(mod, symbol), f"{watched[rel_path]} missing runtime attribute {symbol}"
            checked += 1
    assert checked >= 8


def test_facade_late_lookup_honours_monkeypatches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from orchestrator import agent_executor, deliverables, guard, operating

    # 1. operating facade _DB_PATH and add_task monkeypatching
    monkeypatch.setattr(operating, "_DB_PATH", tmp_path / "op_test.db")
    intercepted_tasks: list[str] = []
    real_add_task = operating.add_task

    def SpyAddTask(plan_id, title, **kwargs):
        intercepted_tasks.append(title)
        return real_add_task(plan_id, title, **kwargs)

    monkeypatch.setattr(operating, "add_task", SpyAddTask)
    plan_id = operating.create_plan("Test plan", tasks=[{"title": "Patched task"}])
    assert intercepted_tasks == ["Patched task"]
    assert (tmp_path / "op_test.db").is_file()
    assert operating.get_plan(plan_id)["tasks"][0]["title"] == "Patched task"

    # 2. agent_executor facade _LOCAL_TOOL_NAMES and _execute_local_tool monkeypatching
    monkeypatch.setattr(guard, "authorize", lambda *a, **k: type("D", (), {"action": "run"})())
    monkeypatch.setattr(agent_executor, "_LOCAL_TOOL_NAMES", {*agent_executor._LOCAL_TOOL_NAMES, "custom_ping"})

    async def fake_local_tool(name: str, args: dict) -> str:
        return f"pong:{name}:{args.get('v')}"

    monkeypatch.setattr(agent_executor, "_execute_local_tool", fake_local_tool)
    out = asyncio.run(agent_executor._execute("custom_ping", {"v": 7}, {}))
    assert out == "pong:custom_ping:7"

    # 3. deliverables facade _call_agent monkeypatching
    async def fake_call_agent(dept, sub, query, rag_context=None, **kwargs):
        return {"answer": f"{dept}/{sub}:{query}", "cost_usd": 0.0125}

    monkeypatch.setattr(deliverables, "_call_agent", fake_call_agent)
    ans, cost = asyncio.run(deliverables._agent("operations", "quality-reviewer", "hello"))
    assert ans == "operations/quality-reviewer:hello"
    assert cost == 0.0125


def test_no_silent_except_pass_in_touched_modules() -> None:
    touched_files = [
        REPO / "common" / "db.py",
        REPO / "orchestrator" / "deliverables.py",
        *(REPO / "orchestrator" / "deliverables_pkg").glob("*.py"),
        REPO / "orchestrator" / "agent_executor.py",
        *(REPO / "orchestrator" / "executor_pkg").glob("*.py"),
        REPO / "orchestrator" / "operating.py",
        *(REPO / "orchestrator" / "operating_pkg").glob("*.py"),
        REPO / "orchestrator" / "deployment.py",
        REPO / "orchestrator" / "eval_store.py",
        REPO / "orchestrator" / "outcomes.py",
        REPO / "orchestrator" / "production.py",
        REPO / "orchestrator" / "records.py",
        REPO / "orchestrator" / "session_store.py",
        REPO / "harness" / "store.py",
        REPO / "publishers" / "store.py",
        REPO / "media" / "registry.py",
        REPO / "media" / "tool_registry.py",
    ]
    offenders: list[str] = []
    for path in touched_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                    offenders.append(f"{path.relative_to(REPO).as_posix()}:{node.lineno}")
    assert offenders == [], f"Silent except-pass blocks found: {offenders}"
