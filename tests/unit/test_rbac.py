"""Tests for RBAC roles, permissions and Guard endpoint protection.
"""

from __future__ import annotations

import importlib
import pytest
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient

from common import rbac
from orchestrator import guard


@pytest.fixture()
def rbac_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("API_KEY", "operator-secret-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-secret-key")
    monkeypatch.setenv("RBAC_ROLE_KEYS", '{"viewer": "viewer-secret-key", "operator": "operator-secret-key", "admin": "admin-secret-key"}')
    importlib.reload(rbac)
    importlib.reload(guard)
    yield tmp_path


def test_role_for_request_resolution(rbac_env):
    app = FastAPI()

    @app.get("/role")
    def get_role(req: rbac.Request):
        return {"role": rbac.role_for_request(req)}

    client = TestClient(app, client=("127.0.0.1", 5000))

    # Loopback request -> admin
    assert client.get("/role").json()["role"] == "admin"

    # Remote anonymous request forwarded by local proxy
    assert client.get("/role", headers={"x-forwarded-for": "203.0.113.195"}).json()["role"] == "anonymous"

    # Non-loopback peer cannot spoof x-forwarded-for: 127.0.0.1 to gain admin
    remote_client = TestClient(app, client=("203.0.113.195", 5000))
    assert remote_client.get("/role", headers={"x-forwarded-for": "127.0.0.1"}).json()["role"] == "anonymous"

    # Remote viewer request
    assert client.get(
        "/role",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-secret-key"}
    ).json()["role"] == "viewer"

    # Remote operator request
    assert client.get(
        "/role",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"}
    ).json()["role"] == "operator"

    # Remote admin request
    assert client.get(
        "/role",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "admin-secret-key"}
    ).json()["role"] == "admin"


def test_require_role_enforcement(rbac_env):
    app = FastAPI()

    @app.get("/operator-only", dependencies=[Depends(rbac.require_role("operator"))])
    def op_route():
        return {"ok": True}

    @app.get("/admin-only", dependencies=[Depends(rbac.require_role("admin"))])
    def admin_route():
        return {"ok": True}

    client = TestClient(app)

    # Remote anonymous is rejected
    assert client.get("/operator-only", headers={"x-forwarded-for": "203.0.113.195"}).status_code == 403

    # Remote viewer is rejected from operator route
    assert client.get(
        "/operator-only",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-secret-key"}
    ).status_code == 403

    # Remote operator succeeds on operator route
    assert client.get(
        "/operator-only",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"}
    ).status_code == 200

    # Remote operator is rejected from admin route
    assert client.get(
        "/admin-only",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"}
    ).status_code == 403

    # Remote admin succeeds on admin route
    assert client.get(
        "/admin-only",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "admin-secret-key"}
    ).status_code == 200


def test_guard_endpoints_require_operator_role(rbac_env, monkeypatch):
    from orchestrator import agent_executor as ae
    async def fake_tools():
        return [{"name": "read_note"}], {}
    monkeypatch.setattr(ae, "get_available_tools", fake_tools)

    app = FastAPI()
    app.include_router(guard.router)
    client = TestClient(app)

    remote_viewer = {"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-secret-key"}
    remote_op = {"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"}

    # /ledger
    assert client.get("/ledger", headers=remote_viewer).status_code == 403
    assert client.get("/ledger", headers=remote_op).status_code == 200

    # /guard/tools
    assert client.get("/guard/tools", headers=remote_viewer).status_code == 403
    assert client.get("/guard/tools", headers=remote_op).status_code == 200

    # /guard/actions
    assert client.get("/guard/actions", headers=remote_viewer).status_code == 403
    assert client.get("/guard/actions", headers=remote_op).status_code == 200


def test_protected_paths_expanded(rbac_env):
    """Guard protects constitution, guard itself, governance, rbac and security."""
    for p in (
        "constitution/rules.yaml",
        "constitution/CONSTITUTION.md",
        "orchestrator/guard.py",
        "orchestrator/constitution.py",
        "orchestrator/governance.py",
        "common/rbac.py",
        "common/security.py",
    ):
        assert guard.protected_path(p) is not None, f"{p} must be protected"

    # Normal application files are not protected by protected_path
    assert guard.protected_path("orchestrator/dashboard.py") is None
    assert guard.protected_path("ui/src/index.js") is None
