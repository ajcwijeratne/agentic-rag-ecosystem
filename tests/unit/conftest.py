"""Unit-test fixtures shared across tests/unit."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def daemon_paths(tmp_path, monkeypatch):
    """Redirect the operating daemon's state, decision log and heartbeat to
    tmp so no unit test can write to the real logs/daemon.jsonl,
    logs/daemon_heartbeat or data/daemon_state.json. The env var covers any
    test that reloads orchestrator.daemon; the setattrs cover the already
    imported module. Tests may still override these paths themselves."""
    root = tmp_path / "daemon"
    root.mkdir()
    monkeypatch.setenv("DAEMON_STATE_PATH", str(root / "daemon_state.json"))
    from orchestrator import daemon
    monkeypatch.setattr(daemon, "STATE_PATH", root / "daemon_state.json")
    monkeypatch.setattr(daemon, "LOG_PATH", root / "daemon.jsonl")
    monkeypatch.setattr(daemon, "HEARTBEAT_PATH", root / "daemon_heartbeat")
    return root
