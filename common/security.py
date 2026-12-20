"""
Shared security helpers for every FastAPI service in the ecosystem.

Design (single trusted machine):
  - Requests from loopback (127.0.0.1 / ::1) are trusted and skip the key check,
    so the local Command Centre cockpit and service-to-service calls keep working
    untouched.
  - Any non-local caller must present a valid X-API-Key header. With services
    bound to 127.0.0.1 by default, remote callers cannot reach them at all; the
    key is the second layer for when HOST is deliberately widened.
  - require_admin is a stricter gate for destructive or paid actions (cost reset,
    memory/vault mutation, uploads, harness runs, n8n tool calls).

Also provides CORS/bind configuration and file-safety helpers (path
confinement, append-only audit log, pre-write backups).
"""
from __future__ import annotations

import hmac
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, status
from starlette.requests import HTTPConnection
from starlette.responses import Response

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"}


def _client_host(conn: HTTPConnection) -> str:
    client = conn.client
    peer = client.host if client else ""
    # Only trust X-Forwarded-For when the direct peer is loopback (e.g. local
    # Tailscale Serve proxy forwarding a remote client). A remote peer must
    # never be allowed to spoof X-Forwarded-For: 127.0.0.1 to gain admin.
    if peer in _LOOPBACK:
        fwd = conn.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer


def is_loopback(conn: HTTPConnection) -> bool:
    return _client_host(conn) in _LOOPBACK


def _constant_eq(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def _configured_keys() -> list[str]:
    keys = [os.getenv("API_KEY", "").strip(), os.getenv("ADMIN_API_KEY", "").strip()]
    raw_roles = os.getenv("RBAC_ROLE_KEYS", "").strip()
    if raw_roles:
        try:
            role_keys = json.loads(raw_roles)
            keys.extend(str(v).strip() for v in role_keys.values() if v)
        except Exception:
            pass
    return [k for k in keys if k]


def require_api_key(conn: HTTPConnection) -> None:
    """Allow loopback unconditionally; otherwise require API_KEY or ADMIN_API_KEY.

    Typed as HTTPConnection, the shared base of Request and WebSocket, so the
    same dependency guards HTTP routes and websocket routes. Declaring it as
    Request would raise on a websocket route, which has no Request to resolve.

    Browsers cannot set headers on a WebSocket handshake, so on a websocket the
    key may also arrive as the `api_key` query parameter.
    """
    if is_loopback(conn):
        return
    # Exempt the one-click approval link route: authentication is handled
    # by its signed single-use HMAC token directly on the route.
    if conn.scope.get("path") == "/governance/approve-link":
        return
    keys = _configured_keys()
    if not keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="API_KEY not configured; remote access is disabled",
        )
    provided = conn.headers.get("x-api-key", "")
    if not provided and conn.scope.get("type") == "websocket":
        provided = conn.query_params.get("api_key", "")
    if not any(_constant_eq(provided, k) for k in keys):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


def require_admin(conn: HTTPConnection) -> None:
    """Stricter gate for destructive or paid actions."""
    if is_loopback(conn):
        return
    admins = []
    raw_roles = os.getenv("RBAC_ROLE_KEYS", "").strip()
    if raw_roles:
        try:
            role_keys = json.loads(raw_roles)
            admin_key = str(role_keys.get("admin", "")).strip()
            if admin_key:
                admins.append(admin_key)
        except Exception:
            pass
    admin_api_key = os.getenv("ADMIN_API_KEY", "").strip()
    if admin_api_key:
        admins.append(admin_api_key)
    if not admins:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_API_KEY not configured; remote admin is disabled",
        )
    provided = conn.headers.get("x-api-key", "")
    if not any(_constant_eq(provided, admin) for admin in admins):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required for this action",
        )


class ApiKeyAuthMiddleware:
    """ASGI middleware to enforce require_api_key on mounted sub-apps (e.g. /mcp)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket"):
            conn = HTTPConnection(scope)
            try:
                require_api_key(conn)
            except HTTPException as exc:
                if scope.get("type") == "http":
                    response = Response(
                        content=json.dumps({"detail": exc.detail}),
                        status_code=exc.status_code,
                        media_type="application/json",
                    )
                    await response(scope, receive, send)
                elif scope.get("type") == "websocket":
                    await send({"type": "websocket.close", "code": 4401})
                return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Network config (CORS + bind host)
# ---------------------------------------------------------------------------

def allowed_origins() -> list[str]:
    """Trusted browser origins. Comma-separated ALLOWED_ORIGINS, or localhost."""
    raw = os.getenv("ALLOWED_ORIGINS", "").strip()
    if not raw:
        return ["http://localhost:8000", "http://127.0.0.1:8000"]
    return [o.strip() for o in raw.split(",") if o.strip()]


def cors_kwargs() -> dict:
    """Keyword args for CORSMiddleware. Replaces allow_origins=['*']."""
    return {
        "allow_origins": allowed_origins(),
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }


def bind_host() -> str:
    """Address services bind to. Loopback by default; widen via HOST env."""
    return os.getenv("HOST", "127.0.0.1")


# ---------------------------------------------------------------------------
# File-safety helpers
# ---------------------------------------------------------------------------

def confine_to_roots(candidate: str | Path, roots: list[Path]) -> Path:
    """Resolve candidate and confirm it sits inside one of roots.

    Raises HTTP 400 on an unparseable path, 403 when the path escapes every
    permitted root. Returns the resolved absolute path on success.
    """
    try:
        resolved = Path(candidate).resolve()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid path")
    for root in roots:
        try:
            resolved.relative_to(Path(root).resolve())
            return resolved
        except ValueError:
            continue
    raise HTTPException(
        status_code=403,
        detail="Path is outside the permitted media roots",
    )


def audit_log(event: str, detail: dict | None = None) -> None:
    """Append one JSON line to the audit log. Never raises."""
    log_path = Path(os.getenv("AUDIT_LOG_PATH", "logs/audit.jsonl"))
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {"ts": datetime.now(timezone.utc).isoformat(), "event": event}
        if detail:
            record.update(detail)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def backup_file(target: Path) -> str | None:
    """Copy target to the backup dir with a timestamp before it is mutated.

    Returns the backup path as a string, or None if there was nothing to back
    up. Never raises.
    """
    target = Path(target)
    if not target.is_file():
        return None
    backup_root = Path(os.getenv("VAULT_BACKUP_DIR", "logs/vault_backups"))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = backup_root / f"{target.stem}.{stamp}{target.suffix}.bak"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, dest)
        return str(dest)
    except Exception:
        return None
