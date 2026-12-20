"""Security tests: path-traversal confinement and the admin/auth gates.

These use a minimal FastAPI app and FastAPI's TestClient with a patched client
host, so no live services are needed.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient


# ── Path traversal ──────────────────────────────────────────────────────────

def test_confine_to_roots_rejects_traversal(tmp_path):
    from common.security import confine_to_roots
    from fastapi import HTTPException
    root = tmp_path / "media"
    root.mkdir()
    # In-root resolves.
    inside = confine_to_roots(str(root / "ok.txt"), [root])
    assert str(inside).startswith(str(root.resolve()))
    # Traversal escapes -> 403.
    with pytest.raises(HTTPException) as exc:
        confine_to_roots(str(root / ".." / ".." / "etc" / "passwd"), [root])
    assert exc.value.status_code == 403


def test_confine_to_roots_rejects_absolute_escape(tmp_path):
    from common.security import confine_to_roots
    from fastapi import HTTPException
    root = tmp_path / "media"
    root.mkdir()
    with pytest.raises(HTTPException) as exc:
        confine_to_roots("/etc/shadow", [root])
    assert exc.value.status_code == 403


# ── Admin gate ──────────────────────────────────────────────────────────────

def _client_with_admin_route(monkeypatch, client_host: str):
    """Build an app with a require_admin-protected route and a fixed client host."""
    monkeypatch.setenv("ADMIN_API_KEY", "secret-admin")
    monkeypatch.setenv("API_KEY", "secret-user")
    # RBAC_ROLE_KEYS is a third source of valid keys (common/security.py reads
    # it directly), so leaving the machine's real value in place would let a
    # developer's .env decide what these assertions see.
    monkeypatch.delenv("RBAC_ROLE_KEYS", raising=False)
    import common.security as sec
    importlib.reload(sec)

    app = FastAPI()

    @app.delete("/danger", dependencies=[Depends(sec.require_admin)])
    def danger():
        return {"status": "executed"}

    @app.middleware("http")
    async def _force_host(request: Request, call_next):
        # Override the client tuple so loopback detection can be tested.
        request.scope["client"] = (client_host, 12345)
        return await call_next(request)

    return TestClient(app), sec


def test_admin_blocks_operator_api_key(monkeypatch):
    """P0 RBAC regression: API_KEY must not grant access to require_admin routes."""
    client, sec = _client_with_admin_route(monkeypatch, "203.0.113.7")
    try:
        # Operator key (API_KEY) must be rejected with 403
        r_operator = client.delete("/danger", headers={"x-api-key": "secret-user"})
        assert r_operator.status_code == 403
        assert "executed" not in r_operator.text

        # Admin key (ADMIN_API_KEY) must succeed with 200
        r_admin = client.delete("/danger", headers={"x-api-key": "secret-admin"})
        assert r_admin.status_code == 200
        assert r_admin.json()["status"] == "executed"
    finally:
        importlib.reload(sec)


def test_admin_blocks_remote_without_key(monkeypatch):
    client, sec = _client_with_admin_route(monkeypatch, "203.0.113.7")
    try:
        r = client.delete("/danger")
        assert r.status_code == 403
        assert "executed" not in r.text
    finally:
        importlib.reload(sec)


def test_admin_blocks_remote_with_wrong_key(monkeypatch):
    client, sec = _client_with_admin_route(monkeypatch, "203.0.113.7")
    try:
        r = client.delete("/danger", headers={"x-api-key": "wrong"})
        assert r.status_code == 403
    finally:
        importlib.reload(sec)


def test_admin_allows_remote_with_correct_key(monkeypatch):
    client, sec = _client_with_admin_route(monkeypatch, "203.0.113.7")
    try:
        r = client.delete("/danger", headers={"x-api-key": "secret-admin"})
        assert r.status_code == 200
        assert r.json()["status"] == "executed"
    finally:
        importlib.reload(sec)


def test_admin_allows_loopback(monkeypatch):
    client, sec = _client_with_admin_route(monkeypatch, "127.0.0.1")
    try:
        r = client.delete("/danger")
        assert r.status_code == 200
    finally:
        importlib.reload(sec)


def test_admin_503_when_no_key_configured(monkeypatch):
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.delenv("API_KEY", raising=False)
    # "No key configured" has to mean no key from ANY source, or this asserts
    # 503 on a machine where RBAC_ROLE_KEYS supplies an admin key and gets 403.
    monkeypatch.delenv("RBAC_ROLE_KEYS", raising=False)
    import common.security as sec
    importlib.reload(sec)

    app = FastAPI()

    @app.delete("/danger", dependencies=[Depends(sec.require_admin)])
    def danger():
        return {"status": "executed"}

    @app.middleware("http")
    async def _force_host(request: Request, call_next):
        request.scope["client"] = ("203.0.113.7", 1)
        return await call_next(request)

    client = TestClient(app)
    try:
        r = client.delete("/danger")
        assert r.status_code == 503
    finally:
        importlib.reload(sec)


# ── SSRF & Path Traversal & Unauthenticated Surface Tests ───────────────────

def test_local_data_agent_read_note_confines_path(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import agents.local_data_agent as lda

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("Hello note", encoding="utf-8")
    monkeypatch.setattr(lda, "OBSIDIAN_VAULT", vault)

    # Valid relative note works
    assert lda.read_note("note.md") == "Hello note"

    # Traversal escaping vault raises HTTPException 403
    with pytest.raises(HTTPException) as exc:
        lda.read_note("../outside.md")
    assert exc.value.status_code == 403

    # Absolute escape raises HTTPException 403
    with pytest.raises(HTTPException) as exc:
        lda.read_note(str(tmp_path / "outside.md"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_search_agent_fetch_url_blocks_ssrf():
    import agents.search_agent as sa

    # Non-http scheme blocked
    r1 = await sa.fetch_url("file:///etc/passwd")
    assert r1.get("error") and "Blocked URL scheme" in r1["error"]

    # Loopback IP blocked
    r2 = await sa.fetch_url("http://127.0.0.1:8000/ledger")
    assert r2.get("error") and "Access to private/loopback" in r2["error"]

    # Private IP blocked
    r3 = await sa.fetch_url("http://10.0.0.1/")
    assert r3.get("error") and "Access to private/loopback" in r3["error"]

    # Cloud metadata link-local blocked
    r4 = await sa.fetch_url("http://169.254.169.254/latest/meta-data/")
    assert r4.get("error") and "Access to private/loopback" in r4["error"]


def test_mcp_asgi_auth_middleware(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from common.security import ApiKeyAuthMiddleware

    async def dummy_asgi(scope, receive, send):
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [[b"content-type", b"application/json"]],
        })
        await send({
            "type": "http.response.body",
            "body": b'{"status": "mcp_ok"}',
        })

    app = FastAPI()
    app.mount("/mcp", ApiKeyAuthMiddleware(dummy_asgi))

    monkeypatch.setenv("API_KEY", "mcp-secret")
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.delenv("RBAC_ROLE_KEYS", raising=False)

    @app.middleware("http")
    async def _force_remote(request: Request, call_next):
        request.scope["client"] = ("203.0.113.10", 1234)
        return await call_next(request)

    client = TestClient(app)
    # Remote request without key blocked
    r_unauth = client.get("/mcp")
    assert r_unauth.status_code == 401

    # Remote request with wrong key blocked
    r_bad = client.get("/mcp", headers={"x-api-key": "wrong"})
    assert r_bad.status_code == 401

    # Remote request with valid key succeeds
    r_auth = client.get("/mcp", headers={"x-api-key": "mcp-secret"})
    assert r_auth.status_code == 200
    assert r_auth.json()["status"] == "mcp_ok"


def test_gpu_worker_filename_confinement(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import gpu_workers.voice_worker as vw

    out_dir = tmp_path / "voice_out"
    out_dir.mkdir()
    monkeypatch.setattr(vw, "OUT_DIR", out_dir)
    monkeypatch.setattr(vw, "_cli_available", lambda: True)

    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF")

    # Path traversal in filename rejected with 400 or 403
    with pytest.raises(HTTPException) as exc:
        vw.generate(vw.GenerateRequest(text="hello", ref_audio=str(ref), filename="../../evil.wav"))
    assert exc.value.status_code in (400, 403)

    with pytest.raises(HTTPException) as exc:
        vw.generate(vw.GenerateRequest(text="hello", ref_audio=str(ref), filename="/etc/evil.wav"))
    assert exc.value.status_code in (400, 403)
