"""Unit tests for Wave 4 SQLite WAL migration, voice/production facade decomposition, and exception hygiene."""

from __future__ import annotations

import ast
import asyncio
import importlib
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "rel_path",
    [
        "orchestrator/voice.py",
        "orchestrator/production.py",
    ],
)
def test_wave4_facades_are_under_loc_budget(rel_path: str) -> None:
    path = REPO / rel_path
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) < 250, f"{rel_path} has {len(lines)} LOC (expected < 250 and < 260)"


@pytest.mark.parametrize(
    "rel_path",
    [
        "orchestrator/guard.py",
        "orchestrator/governance.py",
    ],
)
def test_no_direct_sqlite3_connect_in_guard_or_governance(rel_path: str) -> None:
    source = (REPO / rel_path).read_text(encoding="utf-8")
    assert "sqlite3.connect(" not in source, f"{rel_path} still contains direct sqlite3.connect("
    assert "open_db" in source, f"{rel_path} does not use common.db.open_db"
    assert "ensure_schema" in source, f"{rel_path} does not use common.db.ensure_schema"

    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "sqlite3"
                and node.func.attr == "connect"
            ):
                pytest.fail(f"{rel_path}:{node.lineno} calls sqlite3.connect directly")


def test_guard_and_governance_use_open_db_and_enable_wal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import common.db as common_db
    from orchestrator import governance, guard

    ledger_path = tmp_path / "wal_ledger.db"
    media_path = tmp_path / "wal_media.db"
    monkeypatch.setenv("LEDGER_DB_PATH", str(ledger_path))
    monkeypatch.setenv("MEDIA_DB_PATH", str(media_path))
    importlib.reload(governance)

    opened_paths: list[Path] = []
    real_open_db = common_db.open_db

    def spy_open_db(path, *args, **kwargs):
        opened_paths.append(Path(path))
        return real_open_db(path, *args, **kwargs)

    monkeypatch.setattr(guard, "open_db", spy_open_db)
    monkeypatch.setattr(governance, "open_db", spy_open_db)

    row_id = guard.record("authority", "test_tool", "refuse", rule="authority.decision-rights")
    assert row_id is not None
    assert ledger_path.is_file()

    with guard._db() as conn:
        guard_journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        guard_busy = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
    assert guard_journal == "wal"
    assert guard_busy >= 15000

    approval = governance.approve("paid_job", "job-wal-1", actor="aaron", note="ok")
    assert approval["status"] == "approved"
    assert media_path.is_file()

    with governance._db() as conn:
        gov_journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        gov_busy = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
    assert gov_journal == "wal"
    assert gov_busy >= 15000

    assert ledger_path in opened_paths
    assert media_path in opened_paths


def test_dynamic_env_overrides_for_guard_and_governance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from orchestrator import governance, guard

    importlib.reload(governance)

    # Dynamic env change WITHOUT importlib.reload works for both guard and governance
    ledger_a = tmp_path / "ledger_a.db"
    ledger_b = tmp_path / "ledger_b.db"
    monkeypatch.setenv("LEDGER_DB_PATH", str(ledger_a))
    assert guard.record("authority", "tool_a", "refuse") is not None
    monkeypatch.setenv("LEDGER_DB_PATH", str(ledger_b))
    assert guard.record("authority", "tool_b", "refuse") is not None
    assert [e["action"] for e in guard.events()] == ["tool_b"]
    monkeypatch.setenv("LEDGER_DB_PATH", str(ledger_a))
    assert [e["action"] for e in guard.events()] == ["tool_a"]

    media_a = tmp_path / "media_a.db"
    media_b = tmp_path / "media_b.db"
    monkeypatch.setenv("MEDIA_DB_PATH", str(media_a))
    governance.approve("paid_job", "target-a", actor="aaron")
    monkeypatch.setenv("MEDIA_DB_PATH", str(media_b))
    assert governance.list_approvals("target-a") == []
    governance.approve("paid_job", "target-b", actor="aaron")
    assert len(governance.list_approvals("target-b")) == 1


def test_wave4_preserve_constitution_enforced_by_symbols() -> None:
    rules_data = yaml.safe_load((REPO / "constitution" / "rules.yaml").read_text(encoding="utf-8"))
    watched = {
        "orchestrator/guard.py": "orchestrator.guard",
        "orchestrator/governance.py": "orchestrator.governance",
        "orchestrator/voice.py": "orchestrator.voice",
        "orchestrator/production.py": "orchestrator.production",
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
    assert checked >= 15


def test_voice_and_production_facade_late_lookup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from orchestrator import governance, production, voice

    # 1. voice facade late lookup on load_writing_style, SPOKEN_CORRECTION, and answer_utterance
    monkeypatch.setattr(voice, "load_writing_style", lambda: "CUSTOM_VOICE_STYLE_MARKER")
    assert "CUSTOM_VOICE_STYLE_MARKER" in voice.voice_system_prompt()

    monkeypatch.setattr(voice, "SPOKEN_CORRECTION", "Custom spoken draft notice.")
    held: list[str] = []
    filtered = voice._speakable("I've sent the email to the client. Let me know.", held)
    assert filtered.startswith("Custom spoken draft notice.")
    assert len(held) == 1

    assert callable(voice.answer_utterance)
    assert voice.VOICE_WS_URL.endswith("/ws/transcribe")

    # 2. production facade late lookup on _DB_PATH, call_wijerco_agent, and advance
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "prod_late.db"))
    importlib.reload(governance)
    importlib.reload(production)

    calls: list[str] = []

    async def fake_wijerco_agent(**kwargs):
        calls.append(kwargs.get("subagent", ""))
        return {"answer": '{"working_title": "Patched brief"}'}

    monkeypatch.setattr(production, "call_wijerco_agent", fake_wijerco_agent)
    pid = production.create_production("Wave 4 Facade Piece", "demo", "linkedin_short", "Aaron")
    res = asyncio.run(production.run_action(pid, "brief", actor="tester"))
    assert calls == ["brief-builder"]
    assert res["production"]["state"] == "brief"
    assert res["production"]["brief"]["working_title"] == "Patched brief"


def test_no_silent_except_pass_in_wave4_modules() -> None:
    touched_files = [
        REPO / "orchestrator" / "guard.py",
        REPO / "orchestrator" / "governance.py",
        REPO / "orchestrator" / "voice.py",
        *(REPO / "orchestrator" / "voice_pkg").glob("*.py"),
        REPO / "orchestrator" / "production.py",
        *(REPO / "orchestrator" / "production_pkg").glob("*.py"),
    ]
    offenders: list[str] = []
    for path in touched_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                    offenders.append(f"{path.relative_to(REPO).as_posix()}:{node.lineno}")
    assert offenders == [], f"Silent except-pass blocks found: {offenders}"
