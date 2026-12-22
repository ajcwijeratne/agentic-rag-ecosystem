"""
The Guard
=========
Every route that acts calls this module first: voice, chat, Telegram, the
daemon and the MCP server. It reads the constitution (constitution/rules.yaml
and constitution/tools.yaml) and nothing else, and no agent tool writes to it
(rule change.only-aaron-amends).

Four checks, each tied to constitution rules:

  Authority  authorize()      Which tier a tool sits in, and what that tier
                              means unattended or with Aaron present.
                              authority.decision-rights, .unattended-gating,
                              .unknown-tool-needs-approval, .tiered-when-present
  Privacy    note_context()   What data classes the current request holds, and
             requires_local() whether it may reach a cloud model.
                              data.work-local, data.vault-work-notes
  Safety     check_claims()   Answers that claim an action nothing performed.
                              conduct.never-claim-action
  Change     protected_path() Paths no agent or proposal may change.
                              change.only-aaron-amends

Every decision writes one row to the ledger (data/ledger.db, GET /ledger), so
"why did Apex do that" has one place to look. Approvals and memory writes are
recorded there too.

Built 13 Dec 2026 (Phase B of the constitution plan). Runs in process: a
separate service on a 16 GB CPU-only machine would add a failure point and
latency to every call. Its independence is ownership: its own tests, rules
only from constitution/, and a refusal for any proposal that targets it.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Iterator

import yaml
from fastapi import APIRouter, Depends, HTTPException

from common.db import ensure_schema, open_db
from common.rbac import require_role

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parent.parent
_TOOLS_PATH = _REPO / "constitution" / "tools.yaml"

from .tool_risk import classify as classify_risk, review_call

router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _publish_event(topic: str, payload: dict[str, Any]) -> None:
    try:
        from .event_bus import publish

        publish(topic, payload)
    except Exception as exc:  # noqa: BLE001 - event bus never stops the Guard or ledger
        logger.debug("guard event_bus publish (%s) failed: %s", topic, exc)


# ─────────────────────────────────────────────────────────────────────────────
# Ledger
# ─────────────────────────────────────────────────────────────────────────────

def _ledger_path() -> Path:
    return Path(os.getenv("LEDGER_DB_PATH", str(_REPO / "data" / "ledger.db")))


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ledger (id TEXT PRIMARY KEY, at TEXT NOT NULL, "
        "kind TEXT NOT NULL, action TEXT, result TEXT, rule TEXT, route TEXT, "
        "actor TEXT, detail TEXT)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ledger_at ON ledger(at)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS guard_actions (action_id TEXT PRIMARY KEY, "
        "created_at TEXT, updated_at TEXT, tool TEXT, display TEXT, args TEXT, "
        "tier TEXT, route TEXT, reason TEXT, status TEXT, result TEXT)"
    )


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    path = _ledger_path()
    with open_db(path) as conn:
        ensure_schema(conn, path, "orchestrator.guard", _init_schema)
        yield conn


def record(kind: str, action: str = "", result: str = "", *, rule: str | None = None,
           route: str | None = None, actor: str | None = None,
           detail: dict[str, Any] | None = None) -> str | None:
    """Write one ledger row. Never raises: the ledger must not stop the work."""
    row_id = str(uuid.uuid4())
    at = _now()
    resolved_route = route or current_route()
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO ledger (id, at, kind, action, result, rule, route, actor, detail) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (row_id, at, kind, action, result, rule, resolved_route, actor,
                 json.dumps(detail or {}, ensure_ascii=False, default=str)[:4000]),
            )
        _publish_event("ledger", {
            "id": row_id,
            "at": at,
            "kind": kind,
            "action": action,
            "result": result,
            "rule": rule,
            "route": resolved_route,
            "actor": actor,
            "detail": detail or {},
        })
        return row_id
    except Exception as exc:
        logger.warning("guard ledger write failed: %s", exc)
        return None


def events(kind: str | None = None, limit: int = 100, rule: str | None = None) -> list[dict[str, Any]]:
    clauses, params = [], []
    if kind:
        clauses.append("kind=?")
        params.append(kind)
    if rule:
        clauses.append("rule=?")
        params.append(rule)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with _db() as conn:
        rows = conn.execute(f"SELECT * FROM ledger {where} ORDER BY at DESC, rowid DESC LIMIT ?",
                            [*params, max(1, min(int(limit), 1000))]).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["detail"] = json.loads(d.get("detail") or "{}")
        except Exception as exc:
            logger.debug("guard ledger detail parse failed: %s", exc)
        out.append(d)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Authority
# ─────────────────────────────────────────────────────────────────────────────

TIERS = ("act", "approve", "human")


@lru_cache(maxsize=1)
def _tools() -> dict[str, Any]:
    return yaml.safe_load(_TOOLS_PATH.read_text(encoding="utf-8")) or {}


def tool_tier(name: str) -> dict[str, Any]:
    """{"tier", "placed", "why"} for a tool by its function or display name."""
    data = _tools()
    table = data.get("tools") or {}
    for key in (name, name.replace("-", "_"), name.replace(" ", "_").lower()):
        if key in table:
            entry = table[key] or {}
            tier = entry.get("tier", "approve")
            return {"tier": tier if tier in TIERS else "approve", "placed": True,
                    "why": entry.get("note") or "placed in constitution/tools.yaml"}
    low = name.lower()
    for word in data.get("human_only_words") or []:
        if word in low:
            return {"tier": "human", "placed": False,
                    "why": f"not placed, and '{word}' is a human-only area"}
    return {"tier": "approve", "placed": False, "why": "not placed in constitution/tools.yaml"}


@dataclass
class Decision:
    action: str            # run | queue | refuse
    tier: str
    placed: bool
    rule: str
    message: str = ""


def authorize(tool: str, display: str | None = None, *, unattended: bool) -> Decision:
    """What happens to one tool call. Records the decision unless it simply runs."""
    t = tool_tier(tool)
    if not t["placed"] and display and display != tool:
        t2 = tool_tier(display)
        if t2["placed"] or t2["tier"] == "human":
            t = t2
    tier, placed = t["tier"], t["placed"]
    name = display or tool

    if tier == "act":
        return Decision("run", tier, placed, "authority.decision-rights")

    if tier == "human":
        message = (f"[refused: '{name}' is a decision a person makes ({t['why']}). It was NOT run. "
                   "Do not retry it or look for a workaround. Say plainly that Aaron or the "
                   "right person must do this.")
        if unattended:
            message += " Finish this turn with STATUS: needs-decision."
        message += "]"
        d = Decision("refuse", tier, placed, "authority.decision-rights", message)
    elif unattended:
        rule = "authority.unknown-tool-needs-approval" if not placed else "authority.unattended-gating"
        d = Decision("refuse", tier, placed, rule, (
            f"[gated: '{name}' needs Aaron's approval ({t['why']}). It was NOT run. Do not retry it "
            "or look for a workaround. Finish this turn with STATUS: needs-decision and DECISION "
            "NEEDED naming this exact action and why it's needed.]"))
    else:
        rule = "authority.unknown-tool-needs-approval" if not placed else "authority.tiered-when-present"
        d = Decision("queue", tier, placed, rule)
    record("authority", name, d.action, rule=d.rule,
           detail={"tool": tool, "tier": tier, "placed": placed, "unattended": unattended,
                   "risk": classify_risk(tool).value})
    return d


# Approval cards for tool calls (gate "tool_call" in orchestrator/governance.py).

GATE = "tool_call"


def _action_row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if not r:
        return None
    d = dict(r)
    for k in ("args", "result"):
        try:
            d[k] = json.loads(d.get(k) or "null")
        except Exception as exc:
            logger.debug("guard action %s JSON parse failed: %s", k, exc)
    return d


def queue_tool_call(tool: str, display: str | None, args: dict[str, Any], *, tier: str,
                    reason: str = "") -> dict[str, Any]:
    flags = review_call(tool, args)
    if flags:
        reason = (reason + " " if reason else "") + "Worth a look: " + "; ".join(flags) + "."
    action_id = str(uuid.uuid4())
    with _db() as conn:
        conn.execute(
            "INSERT INTO guard_actions (action_id, created_at, updated_at, tool, display, args, tier, "
            "route, reason, status, result) VALUES (?,?,?,?,?,?,?,?,?,'proposed',NULL)",
            (action_id, _now(), _now(), tool, display or tool,
             json.dumps(args or {}, ensure_ascii=False, default=str)[:20000], tier,
             current_route(), reason),
        )
    record("tool_call", display or tool, "queued", rule="authority.tiered-when-present",
           detail={"action_id": action_id, "tool": tool})
    try:
        from . import push

        if push.list_subs():
            threading.Thread(target=push.send, args=("approval", f"Approve tool: {display or tool}",
                             reason or "A tool call is waiting for you."),
                             kwargs={"url": push.app_url("approvals")}, daemon=True).start()
    except Exception as exc:
        logger.debug("guard push notification dispatch failed: %s", exc)
    action = get_action(action_id) or {"action_id": action_id}
    _publish_event("guard_action", {
        "action_id": action_id,
        "tool": tool,
        "display": display or tool,
        "tier": tier,
        "route": action.get("route") or current_route(),
        "reason": reason,
        "status": "proposed",
    })
    return action


def get_action(action_id: str) -> dict[str, Any] | None:
    with _db() as conn:
        return _action_row(conn.execute("SELECT * FROM guard_actions WHERE action_id=?",
                                        (action_id,)).fetchone())


def list_actions(status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    with _db() as conn:
        if status:
            rows = conn.execute("SELECT * FROM guard_actions WHERE status=? ORDER BY created_at DESC LIMIT ?",
                                (status, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM guard_actions ORDER BY created_at DESC LIMIT ?",
                                (limit,)).fetchall()
    return [_action_row(r) for r in rows]


def _set_action(action_id: str, status: str, result: Any = None) -> None:
    with _db() as conn:
        conn.execute("UPDATE guard_actions SET status=?, result=?, updated_at=? WHERE action_id=?",
                     (status, json.dumps(result, ensure_ascii=False, default=str)[:20000]
                      if result is not None else None, _now(), action_id))
    try:
        action = get_action(action_id) or {}
        _publish_event("guard_action", {
            "action_id": action_id,
            "tool": action.get("tool"),
            "display": action.get("display"),
            "tier": action.get("tier"),
            "status": status,
            "result": action.get("result") if action else result,
        })
    except Exception as exc:  # noqa: BLE001 - event bus never affects guard state
        logger.debug("guard_action publish failed: %s", exc)


def pending() -> list[dict[str, Any]]:
    """Approval cards, in the shape the Approve view and Telegram read."""
    return [{"gate": GATE, "target_id": a["action_id"], "title": f"Run tool: {a['display']}",
             "state": "tool call", "kind": "tool_call",
             "reason": a.get("reason") or json.dumps(a.get("args") or {})[:300]}
            for a in list_actions(status="proposed", limit=100)]


async def execute_action(action_id: str) -> dict[str, Any]:
    """Run an approved tool call once. Called after approval only."""
    with _db() as conn:
        cur = conn.execute(
            "UPDATE guard_actions SET status='running', updated_at=? WHERE action_id=? AND status IN ('proposed', 'approved')",
            (_now(), action_id),
        )
        if cur.rowcount != 1:
            a = get_action(action_id)
            if not a:
                raise KeyError("action not found")
            return a
    a = get_action(action_id)
    if not a:
        raise KeyError("action not found")
    from . import agent_executor

    try:
        if a["tool"] in agent_executor._LOCAL_TOOL_NAMES:
            out = await agent_executor._execute_local_tool(a["tool"], a.get("args") or {})
        else:
            from .n8n_client import call_tool

            res = await call_tool(a["display"] or a["tool"], a.get("args") or {})
            out = res.get("content", "")
        _set_action(action_id, "done", out if isinstance(out, str) else json.dumps(out)[:20000])
        record("tool_call", a["display"], "done", rule="authority.tiered-when-present",
               detail={"action_id": action_id})
    except Exception as exc:
        _set_action(action_id, "failed", str(exc)[:2000])
        record("tool_call", a["display"], "failed", rule="authority.tiered-when-present",
               detail={"action_id": action_id, "error": str(exc)[:500]})
    return get_action(action_id) or {}


def on_gate_decision(row: dict[str, Any]) -> None:
    """governance.approve() calls this for every tool_call decision."""
    target = row.get("target_id")
    a = get_action(target) if target else None
    if not a or a["status"] != "proposed":
        return
    if row.get("status") == "rejected":
        _set_action(target, "rejected")
        return
    _set_action(target, "approved")
    # The tool may take minutes (a production stage). Run it off the caller.
    threading.Thread(target=lambda: asyncio.run(execute_action(target)), daemon=True,
                     name=f"guard-action-{target[:8]}").start()


# ─────────────────────────────────────────────────────────────────────────────
# Privacy
# ─────────────────────────────────────────────────────────────────────────────

# Vault folders that hold work content (Aaron, 23 Nov 2026: these stay indexed
# and may reach cloud models; each such call is logged).
_VAULT_WORK_FOLDERS = ("01_Cadence/Daily/", "03_Meetings/")
# Classes no cloud model may see (data.work-local; home is presence, Phase E).
_LOCAL_ONLY_CLASSES = {"work", "home"}


def classify(chunk: dict[str, Any]) -> tuple[str, str]:
    """(data_class, origin) for one piece of context.

    An explicit data_class on the chunk wins (Google records carry one). A
    vault chunk is classified by its folder. Origin is "vault" for anything
    from the Obsidian index, so the vault work-notes exception can apply.
    """
    path = str(chunk.get("file") or chunk.get("path") or "").replace("\\", "/").lstrip("./")
    collection = str(chunk.get("collection") or "")
    agent = str(chunk.get("source_agent") or "")
    if chunk.get("origin"):
        origin = str(chunk["origin"])
    elif agent in ("search", "cloud") or path.startswith(("http://", "https://")):
        origin = "web"
    elif collection.startswith("wijerco"):
        origin = "wijerco_knowledge"
    elif collection in ("", "obsidian_vault") and path:
        origin = "vault"
    else:
        origin = collection or "unknown"
    explicit = chunk.get("data_class")
    if explicit:
        return str(explicit), origin
    if origin == "web":
        return "public", origin
    if collection.startswith("wijerco"):
        return "wijerco", origin
    if path.startswith("drive/"):
        return "wijerco", origin
    if path.startswith(_VAULT_WORK_FOLDERS):
        return "work", origin
    return "personal", origin


@dataclass
class DataScope:
    route: str = "unknown"
    seen: set[tuple[str, str]] = field(default_factory=set)
    logged: set[str] = field(default_factory=set)


_SCOPE: contextvars.ContextVar[DataScope | None] = contextvars.ContextVar("guard_scope", default=None)


def current_route() -> str:
    s = _SCOPE.get()
    return s.route if s else "unknown"


@contextmanager
def scope(route: str) -> Iterator[DataScope]:
    """One request, task or turn. Child tasks share the same scope object."""
    s = DataScope(route=route)
    token = _SCOPE.set(s)
    try:
        yield s
    finally:
        _SCOPE.reset(token)


def note_context(chunks: Iterable[dict[str, Any]] | None) -> None:
    """Record the data classes of context about to go into a prompt."""
    s = _SCOPE.get()
    if s is None:
        return
    for c in chunks or []:
        if isinstance(c, dict):
            s.seen.add(classify(c))


def _restricted(s: DataScope) -> list[tuple[str, str]]:
    return [(cls, origin) for cls, origin in s.seen
            if cls in _LOCAL_ONLY_CLASSES and not (cls == "work" and origin == "vault")]


def requires_local() -> bool:
    """True while the current request holds content no cloud model may see.

    llm_registry.local_only() reads this, so every path that already honours
    the independent mode keeps such a request on the local model (Aaron,
    13 Dec 2026: switch to the local model rather than refuse).
    """
    s = _SCOPE.get()
    if s is None:
        return False
    hits = _restricted(s)
    if hits and "local" not in s.logged:
        s.logged.add("local")
        record("privacy", "switched to local model", "local_only", rule="data.work-local",
               detail={"classes": sorted({f"{c}:{o}" for c, o in hits})})
    return bool(hits)


def on_model_call(provider: str, model_key: str = "") -> None:
    """Log a cloud call that carries vault work notes (data.vault-work-notes)."""
    s = _SCOPE.get()
    if s is None or provider == "ollama":
        return
    if ("work", "vault") in s.seen and "vault-work" not in s.logged:
        s.logged.add("vault-work")
        record("privacy", f"vault work notes to {provider}", "allowed", rule="data.vault-work-notes",
               detail={"model": model_key})


class ScopeMiddleware:
    """Pure ASGI middleware: one DataScope per HTTP request or websocket."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope_: dict, receive: Any, send: Any) -> None:
        if scope_.get("type") not in ("http", "websocket"):
            await self.app(scope_, receive, send)
            return
        with scope(f"{scope_.get('type')}:{scope_.get('path', '')}"[:120]):
            await self.app(scope_, receive, send)


# ─────────────────────────────────────────────────────────────────────────────
# Safety
# ─────────────────────────────────────────────────────────────────────────────

_CLAIM = re.compile(
    r"\bI(?:'ve| have|\s+just|\s+already|\s+went\s+ahead\s+and)\s+(?:now\s+|just\s+|already\s+|also\s+)?"
    r"(sent|emailed|messaged|texted|posted|published|reset|deleted|removed|scheduled|booked|"
    r"paid|submitted|forwarded|cancelled|canceled|notified|contacted|called|signed|filed|"
    r"uploaded|shared|invited|updated your|changed your|enrolled|refunded)\b",
    re.IGNORECASE,
)
CORRECTION = ("\n\n[Guard: Apex has not sent, changed or done anything outside this reply. "
              "Treat the above as a draft.]")


def check_claims(text: str) -> list[str]:
    """Phrases in an answer that claim an action was performed."""
    return [m.group(0) for m in _CLAIM.finditer(text or "")][:5]


def review_answer(text: str, *, acted: bool = False, route: str | None = None) -> str:
    """Append the correction when an answer claims an action nothing performed."""
    if acted:
        return text
    claims = check_claims(text)
    if not claims:
        return text
    record("safety", "claimed an action", "corrected", rule="conduct.never-claim-action",
           route=route, detail={"claims": claims})
    return (text or "") + CORRECTION


# ─────────────────────────────────────────────────────────────────────────────
# Change
# ─────────────────────────────────────────────────────────────────────────────

_PROTECTED = (
    "constitution/",
    "orchestrator/guard.py",
    "orchestrator/constitution.py",
    "orchestrator/governance.py",
    "common/rbac.py",
    "common/security.py",
)


def protected_path(path: str | Path, root: str | Path | None = None) -> str | None:
    """Why an agent or proposal may not write here, or None.

    change.only-aaron-amends: nothing but Aaron changes the constitution or
    the Guard. A target that escapes its root is refused too.
    """
    p = str(path).replace("\\", "/")
    low = p.lower()
    for prot in _PROTECTED:
        if prot in low or low.endswith(prot.rstrip("/")):
            return f"{prot} is changed only by Aaron (change.only-aaron-amends)"
    from .workspace_safety import is_sensitive_path
    if is_sensitive_path(p):
        return "credentials, keys and databases are not written by an agent or a proposal"
    if root is not None:
        try:
            base = Path(root).resolve()
            target = (base / p).resolve()
            if base != target and base not in target.parents:
                return "target is outside its folder"
        except Exception:
            return "target path could not be resolved"
    return None


# ─────────────────────────────────────────────────────────────────────────────
# API (read-only, plus approval runs through /governance)
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/ledger", dependencies=[Depends(require_role("operator"))])
def get_ledger(kind: str | None = None, rule: str | None = None, limit: int = 100) -> dict[str, Any]:
    return {"items": events(kind=kind, rule=rule, limit=limit)}


@router.get("/guard/tools", dependencies=[Depends(require_role("operator"))])
async def get_guard_tools() -> dict[str, Any]:
    """Every tool Apex can see, with its tier and whether Aaron placed it."""
    from .agent_executor import get_available_tools

    tools, _ = await get_available_tools()
    items = [{"name": t["name"], **tool_tier(t["name"])} for t in tools]
    return {"items": items, "unplaced": [i["name"] for i in items if not i["placed"]]}


@router.get("/guard/actions", dependencies=[Depends(require_role("operator"))])
def get_guard_actions(status: str | None = None, limit: int = 50) -> dict[str, Any]:
    return {"items": list_actions(status=status, limit=limit)}


@router.get("/guard/actions/{action_id}", dependencies=[Depends(require_role("operator"))])
def get_guard_action(action_id: str) -> dict[str, Any]:
    a = get_action(action_id)
    if not a:
        raise HTTPException(status_code=404, detail="action not found")
    return a
