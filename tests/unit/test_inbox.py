"""Tests for orchestrator/inbox.py: classification, remember spoofing protection,
two-step approve-link, and daemon controls.
"""

from __future__ import annotations

import asyncio
import importlib
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from orchestrator import inbox, governance, operating


@pytest.fixture()
def inbox_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    monkeypatch.setenv("APPROVAL_LINK_SECRET", "test-approval-secret-xyz-123")
    monkeypatch.setenv("API_KEY", "operator-secret-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-secret-key")
    monkeypatch.setenv("RBAC_ROLE_KEYS", '{"viewer": "viewer-key", "operator": "operator-secret-key", "admin": "admin-secret-key"}')
    importlib.reload(governance)
    importlib.reload(operating)
    inbox._CONSUMED_JTIS.clear()
    yield tmp_path


def test_inbox_classification():
    assert inbox.classify_inbox("approve external_publish prod-10") == "approval"
    assert inbox.classify_inbox("reject paid_job job-20") == "approval"
    assert inbox.classify_inbox("approve") == "approval_help"
    assert inbox.classify_inbox("remember that Deakin meets on Mondays") == "remember"
    assert inbox.classify_inbox("Apex, remember: client wants weekly reports") == "remember"
    assert inbox.classify_inbox("plan: redesign admissions workflow") == "plan"
    assert inbox.classify_inbox("What is our policy on cloud models?") == "ask"
    assert inbox.classify_inbox("Draft a project charter for TEQSA") == "task"


def test_remember_spoofing_protection(inbox_env):
    """A remote caller cannot spoof channel='cockpit' without operator/admin role."""
    app = FastAPI()
    app.include_router(inbox.router)
    client = TestClient(app)

    # 1. Untrusted caller (viewer role) sending channel='cockpit' gets downgraded to evidence
    resp = client.post(
        "/inbox",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-key"},
        json={"channel": "cockpit", "text": "remember that exam dates are moved", "project": "exams"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["tier"] == "evidence"
    assert "evidence" in data["message"].lower()

    # Verify nothing in project knowledge
    rows = operating.list_project_memory(project="exams")
    assert rows == []
    candidates = operating.list_project_memory(project="exams", kind=operating.CANDIDATE_KIND)
    assert len(candidates) == 1

    # 2. Authenticated operator key sending channel='cockpit' succeeds as knowledge
    resp2 = client.post(
        "/inbox",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"},
        json={"channel": "cockpit", "text": "remember that semester starts in March", "project": "calendar"},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["tier"] == "knowledge"
    assert data2["ok"] is True
    assert operating.list_project_memory(project="calendar")[0]["content"] == "semester starts in March"

    # 3. Authenticated operator key sending channel='cowork' is still evidence (channel not in AARON_CHANNELS)
    resp3 = client.post(
        "/inbox",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"},
        json={"channel": "cowork", "text": "remember that budget is approved", "project": "budget"},
    )
    assert resp3.status_code == 200
    assert resp3.json()["tier"] == "evidence"


def test_approve_link_two_step_and_replay_protection(inbox_env):
    app = FastAPI()
    app.include_router(inbox.router)
    client = TestClient(app)

    token = inbox.make_approval_token("approve", "external_publish", "target-42")
    assert token is not None

    # Step 1: GET /governance/approve-link returns HTML confirmation form, DOES NOT mutate state
    get_resp = client.get(f"/governance/approve-link?token={token}")
    assert get_resp.status_code == 200
    assert "text/html" in get_resp.headers["content-type"]
    assert "Confirm Decision" in get_resp.text
    assert "target-42" in get_resp.text
    assert "<form method=\"POST\" action=\"/governance/approve-link\">" in get_resp.text

    # Verify no approval was registered yet
    approvals = governance.list_approvals(target_id="target-42")
    assert not approvals

    # Step 2: POST /governance/approve-link executes the approval
    post_resp = client.post(
        "/governance/approve-link",
        data={"token": token},
        headers={"accept": "application/json"},
    )
    assert post_resp.status_code == 200
    res_data = post_resp.json()
    assert res_data["kind"] == "approval"
    assert res_data["status"] == "approved"
    assert res_data["target_id"] == "target-42"

    # Verify approval state in governance
    approvals = governance.list_approvals(target_id="target-42")
    assert len(approvals) == 1
    assert approvals[0]["status"] == "approved"

    # Step 3: Replay attack: submitting the same token again fails with 409 Conflict
    replay_resp = client.post(
        "/governance/approve-link",
        data={"token": token},
    )
    assert replay_resp.status_code == 409
    assert "already consumed" in replay_resp.json()["detail"]


def test_daemon_controls_role_check(inbox_env):
    app = FastAPI()
    app.include_router(inbox.router)
    client = TestClient(app)

    # Remote viewer is rejected with 403
    pause_resp = client.post(
        "/operating/daemon/pause",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-key"},
        json={"actor": "test-viewer"},
    )
    assert pause_resp.status_code == 403

    # Remote operator succeeds
    pause_op = client.post(
        "/operating/daemon/pause",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"},
        json={"actor": "test-operator"},
    )
    assert pause_op.status_code == 200
    assert pause_op.json()["paused"] is True

    # Remote operator resume succeeds
    resume_op = client.post(
        "/operating/daemon/resume",
        headers={"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"},
        json={"actor": "test-operator"},
    )
    assert resume_op.status_code == 200
    assert resume_op.json()["paused"] is False
