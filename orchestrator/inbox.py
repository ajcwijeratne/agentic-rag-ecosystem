"""
Inbox: the single front door
============================
Every channel (Telegram, email, Command Centre, Cowork) posts here. The inbox
decides what the message is and acts:

  * approval command  — "approve <gate> <target_id>" or "reject ..." goes to
                        governance with the sender recorded as actor.
  * plan request      — "plan: <goal>" generates a full operating plan the
                        daemon will start working.
  * remember          — "remember that <fact>" from Aaron's own channels
                        becomes knowledge at once; from any other channel it
                        is recorded as evidence to be verified.
  * question          — answered directly with unified memory recall as
                        context.
  * work request      — becomes an operating task (type `agent`) the daemon
                        picks up on its next cycle.

The caller can force behaviour with `mode`: "ask", "task", "plan", or "auto"
(default). Inbound text is data. It is never interpreted as instructions to
the daemon itself, and gated actions cannot be triggered from here except the
explicit approve command, which is still attributed to the sender.

Also exposes the daemon controls:
  POST /operating/daemon/pause
  POST /operating/daemon/resume
  GET  /operating/daemon/status
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from common.rbac import require_role, role_for_request
from . import operating
from . import governance
from . import outcomes
from . import daemon as daemon_ctl

router = APIRouter()

_APPROVE_RE = re.compile(
    r"^\s*(approve|reject)\s+(?P<gate>[a-z_]+)\s+(?P<target>[\w-]+)\s*(?P<note>.*)$",
    re.IGNORECASE,
)

# A message that opens with approve or reject but carries no gate and target
# used to fall through to the task path: a mistyped approval silently became
# agent work and the sender was told it had been queued. Recognise the shape
# so it can be answered with usage and the live pending list instead.
_APPROVE_PREFIX_RE = re.compile(r"^\s*(approve|reject)\b", re.IGNORECASE)

# "outcome <id> 4200 views 38 comments" — an id token followed by a digit.
_OUTCOME_RE = re.compile(r"^\s*outcome\s+[\w-]+\s+.*\d", re.IGNORECASE)

# "start plan <plan_id>" — activate a paused weekly-initiative proposal.
_START_PLAN_RE = re.compile(r"^\s*start\s+plan\s+(?P<plan>[\w-]+)\s*$", re.IGNORECASE)

# "remember that <fact>", "remember: <fact>", "Apex, remember that <fact>".
# "remember to ..." is a reminder, not a fact, so it is left to the task path.
_REMEMBER_RE = re.compile(
    r"^\s*(?:(?:hey|ok|okay)\s+)?(?:apex[,:]?\s+)?remember(?:\s+that\b|\s*:)\s*(?P<fact>\S.*)$",
    re.IGNORECASE | re.DOTALL,
)

# "forget that <fact>", "forget about <fact>", "Apex, forget: <fact>". A bare
# "forget it" is not a command; it means "never mind".
_FORGET_RE = re.compile(
    r"^\s*(?:(?:hey|ok|okay)\s+)?(?:apex[,:]?\s+)?forget(?:\s+that\b|\s+about\b|\s*:)\s*(?P<fact>\S.*)$",
    re.IGNORECASE | re.DOTALL,
)

# A forget acts on the best match only when most of the words agree, so a
# loose phrase never removes the wrong fact.
FORGET_MIN_SCORE = 0.6

# Channels where the sender is Aaron himself: the Telegram bot answers only
# his chat ID, the email poller only his allow-listed senders, and the cockpit
# is his Command Centre. On these, "remember that ..." is his word and becomes
# knowledge at once (Aaron's decision, 13 Dec 2026; constitution rule
# memory.aaron-word). Anywhere else (cowork, api) the sender may be another
# agent, so the same words are recorded as evidence and must be verified.
# Voice is the Command Centre's microphone, behind the same operator key.
AARON_CHANNELS = frozenset({"telegram", "cockpit", "email", "voice"})

_QUESTION_STARTS = (
    "what", "who", "when", "where", "why", "how", "is ", "are ", "does ",
    "do ", "can ", "did ", "should ", "which", "tell me", "summarise", "summarize",
)


class InboxMessage(BaseModel):
    channel: str = Field(..., description="telegram | email | cockpit | cowork | api")
    sender: str = Field(default="", description="Channel-level sender identity.")
    text: str
    mode: str = Field(default="auto", description="auto | ask | task | plan")
    project: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


def classify_inbox(text: str, mode: str = "auto") -> str:
    """Return one of: approval, approval_help, outcome, start_plan, remember, forget, plan, ask, task."""
    if mode in ("ask", "task", "plan"):
        return mode
    stripped = text.strip()
    approve_match = _APPROVE_RE.match(stripped)
    if approve_match and approve_match.group("gate").lower() in governance.GATES:
        return "approval"
    if approve_match or _APPROVE_PREFIX_RE.match(stripped):
        # Opens like an approval but names no real gate, or no target at all.
        # "approve the content plan please" parses as gate="the", target="content",
        # which used to reach the approval handler and 400. Answer it instead.
        return "approval_help"
    if _OUTCOME_RE.match(stripped):
        return "outcome"
    if _START_PLAN_RE.match(stripped):
        return "start_plan"
    if _REMEMBER_RE.match(stripped):
        return "remember"
    if _FORGET_RE.match(stripped):
        return "forget"
    if stripped.lower().startswith("plan:"):
        return "plan"
    lower = stripped.lower()
    if stripped.endswith("?") or (len(stripped) < 200 and lower.startswith(_QUESTION_STARTS)):
        return "ask"
    return "task"


async def _answer_question(msg: InboxMessage) -> dict[str, Any]:
    from .fallback_chain import call_with_fallback

    context = ""
    try:
        from memory.recall import recall, render
        hits = await recall(msg.text, k=6, project=msg.project)
        context = render(hits)
    except Exception:
        pass

    system = (
        "You are the operating assistant for Aaron's agentic system. Answer "
        "directly and concretely. Lead with the answer. If memory context is "
        "provided, prefer it over general knowledge and say which fact you used."
    )
    user = f"{context}\n\nQuestion: {msg.text}" if context else msg.text
    resp = await call_with_fallback(user_message=user, system_prompt=system, max_tier=2)
    from .guard import review_answer  # conduct.never-claim-action: no tools on this path

    return {"kind": "answer", "answer": review_answer(resp.content or "", acted=False),
            "memory_used": bool(context)}


def _create_task(msg: InboxMessage) -> dict[str, Any]:
    task_id = operating.add_task(
        None,
        msg.text.strip()[:300],
        type="agent",
        status="todo",
        assignee="daemon",
        priority=4,
        note=msg.text if len(msg.text) > 300 else None,
        meta={"inbox": {"channel": msg.channel, "sender": msg.sender, **(msg.meta or {})}},
    )
    return {"kind": "task", "task_id": task_id,
            "message": "Queued. The daemon picks it up on its next cycle."}


def _create_plan(msg: InboxMessage) -> dict[str, Any]:
    goal = re.sub(r"^\s*plan:\s*", "", msg.text.strip(), flags=re.IGNORECASE)
    result = operating.generate_plan_from_goal(goal, create=True, project=msg.project)
    plan = result.get("plan") or {}
    return {"kind": "plan", "plan_id": plan.get("plan_id"),
            "workflow": plan.get("workflow"),
            "task_count": len(result.get("tasks") or []),
            "message": "Plan created. The daemon starts on the first unblocked task."}


def _handle_approval(msg: InboxMessage) -> dict[str, Any]:
    m = _APPROVE_RE.match(msg.text.strip())
    if not m:
        raise HTTPException(status_code=400, detail="approval command not understood")
    verb = m.group(1).lower()
    gate = m.group("gate").lower()
    if gate not in governance.GATES:
        raise HTTPException(status_code=400, detail=f"gate must be one of {governance.GATES}")
    actor = f"{msg.channel}:{msg.sender}" if msg.sender else msg.channel
    record = governance.approve(
        gate,
        m.group("target"),
        actor=actor,
        note=(m.group("note") or "").strip(),
        status="approved" if verb == "approve" else "rejected",
    )
    return {"kind": "approval", "status": record.get("status"), "gate": gate,
            "target_id": m.group("target"), "actor": actor}


def _handle_approval_help(msg: InboxMessage) -> dict[str, Any]:
    """An approval that could not be parsed. Answer it; never create work from it."""
    try:
        items = governance.pending().get("items") or []
    except Exception:  # listing must never break the reply
        items = []
    return {
        "kind": "approval_help",
        "ok": False,
        "message": ("That looked like an approval, but it did not name a gate and a "
                    "target, so nothing was approved and no task was created."),
        "usage": "approve <gate> <target_id>   (reject works the same way)",
        "gates": list(governance.GATES),
        "pending": [
            {
                "gate": i.get("gate"),
                "target_id": i.get("target_id") or i.get("production_id"),
                "title": i.get("title") or i.get("reason") or "",
            }
            for i in items[:10]
        ],
        "hint": "In Telegram, /pending gives tap-to-approve buttons.",
    }


def _handle_outcome(msg: InboxMessage) -> dict[str, Any]:
    result = outcomes.record_from_text(msg.text, source=msg.channel or "api")
    if not result.get("ok"):
        return {"kind": "outcome", "ok": False,
                "error": result.get("error", "could not record outcome"),
                "channels": result.get("channels")}
    return {"kind": "outcome", "ok": True, "target": result.get("target"),
            "channel": result.get("channel"), "metrics": result.get("metrics"),
            "recorded": len(result.get("recorded") or [])}


def _handle_start_plan(msg: InboxMessage) -> dict[str, Any]:
    m = _START_PLAN_RE.match(msg.text.strip())
    if not m:
        raise HTTPException(status_code=400, detail="start plan command not understood")
    actor = f"{msg.channel}:{msg.sender}" if msg.sender else msg.channel
    try:
        result = operating.activate_plan(m.group("plan"), actor=actor)
    except KeyError:
        raise HTTPException(status_code=404, detail="plan not found")
    return {"kind": "start_plan", **result}


async def _handle_remember(msg: InboxMessage, request: Request | None = None) -> dict[str, Any]:
    m = _REMEMBER_RE.match(msg.text.strip())
    if not m:
        raise HTTPException(status_code=400, detail="remember command not understood")
    fact = m.group("fact").strip()
    project = msg.project or "general"

    # Aaron-tier authority requires authenticated operator/admin identity if request is supplied
    is_trusted_caller = True
    if request is not None:
        role = role_for_request(request)
        is_trusted_caller = role in ("operator", "admin")

    if msg.channel in AARON_CHANNELS and is_trusted_caller:
        memory_id = operating.add_project_memory(
            project, fact, source="aaron",
            meta={"kind": "stated", "channel": msg.channel, "sender": msg.sender},
        )
        # Department agents recall from the semantic store, so his word goes
        # there too. Best effort: project memory already holds it if Qdrant
        # is down, and unified recall reads project memory.
        semantic = False
        try:
            from memory.memory_store import store
            await store.add(project, fact, source="aaron")
            semantic = True
        except Exception:
            pass
        return {"kind": "remember", "ok": True, "tier": "knowledge",
                "memory_id": memory_id, "semantic": semantic,
                "message": f"Remembered: {fact}"}

    memory_id = operating.add_project_memory(
        project, fact, source=f"inbox:{msg.channel}",
        meta={"kind": operating.CANDIDATE_KIND, "entity": project, "fact": fact,
              "verified": False, "origin": "inbox", "channel": msg.channel,
              "sender": msg.sender},
    )
    return {"kind": "remember", "ok": True, "tier": "evidence", "memory_id": memory_id,
            "message": ("Recorded as evidence, not memory. It is kept only if the "
                        "knowledge base supports it, or if Aaron says it himself.")}


def forget_target(text: str, project: str | None = None) -> tuple[str, dict | None]:
    """(the words after "forget that", the fact they match or None)."""
    m = _FORGET_RE.match((text or "").strip())
    if not m:
        return "", None
    words = m.group("fact").strip().rstrip(".?!")
    hits = operating.find_project_memory(words, project=project, limit=1)
    best = hits[0] if hits and hits[0]["score"] >= FORGET_MIN_SCORE else None
    return words, best


async def forget_semantic(fact: dict) -> int:
    """Drop the same words from the semantic store, where "remember" also put them.

    Best effort: project memory is the record, and recall reads it.
    """
    removed = 0
    try:
        from memory.memory_store import store

        text = (fact.get("content") or "").strip()
        for entry in await store.recall(text, top_k=5, entity=fact.get("project") or None):
            if (entry.content or "").strip() == text:
                await store.delete(entry.id)
                removed += 1
    except Exception:  # noqa: BLE001
        pass
    return removed


async def _handle_forget(msg: InboxMessage) -> dict[str, Any]:
    if msg.channel not in AARON_CHANNELS:
        # memory.aaron-forgets: only Aaron removes a fact from memory.
        return {"kind": "forget", "ok": False,
                "message": "Only Aaron can make Apex forget something."}
    words, best = forget_target(msg.text, msg.project)
    if not words:
        raise HTTPException(status_code=400, detail="forget command not understood")
    if best is None:
        return {"kind": "forget", "ok": False,
                "message": f"I don't have anything that matches \"{words}\"."}
    operating.forget_project_memory(best["memory_id"], actor="aaron", channel=msg.channel)
    await forget_semantic(best)
    return {"kind": "forget", "ok": True, "memory_id": best["memory_id"],
            "message": f"Forgotten: {best['content']}"}


@router.post("/inbox")
async def inbox(msg: InboxMessage, request: Request = None) -> dict[str, Any]:
    kind = classify_inbox(msg.text, msg.mode)
    if kind == "remember":
        return await _handle_remember(msg, request=request)
    if kind == "forget":
        return await _handle_forget(msg)
    if kind == "approval":
        return _handle_approval(msg)
    if kind == "approval_help":
        return _handle_approval_help(msg)
    if kind == "start_plan":
        return _handle_start_plan(msg)
    if kind == "outcome":
        return _handle_outcome(msg)
    if kind == "plan":
        return _create_plan(msg)
    if kind == "ask":
        return await _answer_question(msg)
    return _create_task(msg)


# ---------------------------------------------------------------------------
# Daemon controls
# ---------------------------------------------------------------------------

class DaemonAction(BaseModel):
    actor: str = "operator"


@router.post("/operating/daemon/pause", dependencies=[Depends(require_role("operator"))])
def daemon_pause(body: DaemonAction | None = None) -> dict[str, Any]:
    state = daemon_ctl.pause(actor=(body.actor if body else "operator"))
    return {"paused": True, "state": state}


@router.post("/operating/daemon/resume", dependencies=[Depends(require_role("operator"))])
def daemon_resume(body: DaemonAction | None = None) -> dict[str, Any]:
    state = daemon_ctl.resume(actor=(body.actor if body else "operator"))
    return {"paused": False, "state": state}


@router.get("/operating/daemon/status")
def daemon_status() -> dict[str, Any]:
    return daemon_ctl.status()


# ---------------------------------------------------------------------------
# Outcomes: the measured half of the loop
# ---------------------------------------------------------------------------

class OutcomeReport(BaseModel):
    text: str | None = None
    publication_id: str | None = None
    production_id: str | None = None
    channel: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    source: str = "api"


@router.get("/outcomes")
def outcomes_list(production_id: str | None = None, channel: str | None = None,
                  limit: int = 200) -> dict[str, Any]:
    return {"items": outcomes.list_outcomes(production_id=production_id,
                                            channel=channel, limit=limit)}


@router.get("/outcomes/highlight")
def outcomes_highlight(days: int = 7) -> dict[str, Any]:
    return outcomes.highlight(days=days)


@router.post("/outcomes/record")
def outcomes_record(body: OutcomeReport) -> dict[str, Any]:
    if body.text:
        result = outcomes.record_from_text(body.text, source=body.source)
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error"))
        return result
    if body.publication_id and body.production_id and body.channel and body.metrics:
        return {"ok": True, "outcome": outcomes.record_outcome(
            body.publication_id, body.production_id, body.channel,
            body.metrics, source=body.source)}
    raise HTTPException(status_code=400,
                        detail="provide text, or publication_id+production_id+channel+metrics")


# ---------------------------------------------------------------------------
# Signed one-click approval links
# ---------------------------------------------------------------------------
# Links carry an HMAC-signed token so an email client can approve or reject a
# gate with a plain GET. Secret order: APPROVAL_LINK_SECRET, then
# ADMIN_API_KEY, then API_KEY. With none set, link generation and verification
# are disabled (the explicit "approve <gate> <id>" command still works).
# Tokens expire after APPROVAL_LINK_TTL_HOURS (default 24) and links are only
# rendered into notifications when PUBLIC_BASE_URL is set.

_CONSUMED_JTIS: set[str] = set()


def is_token_consumed(jti: str) -> bool:
    if jti in _CONSUMED_JTIS:
        return True
    try:
        with governance._db() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS consumed_approval_tokens (
                    jti TEXT PRIMARY KEY,
                    consumed_at REAL
                )
            """)
            row = conn.execute("SELECT 1 FROM consumed_approval_tokens WHERE jti = ?", (jti,)).fetchone()
            if row:
                _CONSUMED_JTIS.add(jti)
                return True
    except Exception:
        pass
    return False


def mark_token_consumed(jti: str) -> None:
    _CONSUMED_JTIS.add(jti)
    try:
        with governance._db() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS consumed_approval_tokens (
                    jti TEXT PRIMARY KEY,
                    consumed_at REAL
                )
            """)
            conn.execute("INSERT OR IGNORE INTO consumed_approval_tokens (jti, consumed_at) VALUES (?, ?)", (jti, time.time()))
    except Exception:
        pass


def _link_secret() -> str:
    return (os.getenv("APPROVAL_LINK_SECRET")
            or os.getenv("ADMIN_API_KEY")
            or os.getenv("API_KEY")
            or "")


def _sign(payload: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def make_approval_token(verb: str, gate: str, target_id: str,
                        ttl_hours: float | None = None,
                        jti: str | None = None) -> str | None:
    secret = _link_secret()
    if not secret:
        return None
    ttl = ttl_hours if ttl_hours is not None else float(os.getenv("APPROVAL_LINK_TTL_HOURS", "24"))
    token_jti = jti or str(uuid.uuid4())
    body = json.dumps({
        "v": verb, "g": gate, "t": target_id,
        "exp": time.time() + ttl * 3600,
        "jti": token_jti,
    }, separators=(",", ":")).encode()
    payload = base64.urlsafe_b64encode(body).decode().rstrip("=")
    return f"{payload}.{_sign(body, secret)}"


def verify_approval_token(token: str, check_consumed: bool = True) -> dict[str, Any]:
    secret = _link_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="approval links are not configured")
    try:
        payload, signature = token.rsplit(".", 1)
        body = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    except Exception:
        raise HTTPException(status_code=400, detail="malformed token")
    if not hmac.compare_digest(_sign(body, secret), signature):
        raise HTTPException(status_code=403, detail="bad signature")
    data = json.loads(body)
    if time.time() > float(data.get("exp", 0)):
        raise HTTPException(status_code=410, detail="link expired")
    jti = data.get("jti") or hashlib.sha256(token.encode()).hexdigest()
    data["jti"] = jti
    if check_consumed and is_token_consumed(jti):
        raise HTTPException(status_code=409, detail="token already consumed")
    return data


def approval_links(gate: str, target_id: str) -> dict[str, str]:
    """Approve/reject URLs for notifications. Empty when not configured."""
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    if not base:
        return {}
    out = {}
    for verb in ("approve", "reject"):
        token = make_approval_token(verb, gate, target_id)
        if token:
            out[verb] = f"{base}/governance/approve-link?token={token}"
    return out


@router.get("/governance/approve-link", response_class=HTMLResponse)
def approve_link(token: str) -> HTMLResponse:
    """Safe two-step flow: GET validates token without state mutation, returning confirmation form."""
    data = verify_approval_token(token, check_consumed=True)
    gate = data["g"]
    verb = data["v"]
    target_id = data["t"]
    escaped_token = html.escape(token)
    escaped_gate = html.escape(gate)
    escaped_verb = html.escape(verb.capitalize())
    escaped_target = html.escape(target_id)

    html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Confirm Governance Decision</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0f172a; color: #f8fafc; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }}
        .card {{ background: #1e293b; border: 1px solid #334155; padding: 2rem; border-radius: 8px; max-width: 480px; width: 100%; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.5); }}
        h2 {{ margin-top: 0; color: #38bdf8; }}
        p {{ line-height: 1.5; color: #cbd5e1; }}
        .btn {{ background: #2563eb; color: #fff; border: none; padding: 0.75rem 1.5rem; font-size: 1rem; border-radius: 6px; cursor: pointer; font-weight: 600; width: 100%; }}
        .btn:hover {{ background: #1d4ed8; }}
        .btn-reject {{ background: #dc2626; }}
        .btn-reject:hover {{ background: #b91c1c; }}
    </style>
</head>
<body>
    <div class="card">
        <h2>Confirm Decision</h2>
        <p><strong>Action:</strong> {escaped_verb}</p>
        <p><strong>Gate:</strong> {escaped_gate}</p>
        <p><strong>Target ID:</strong> {escaped_target}</p>
        <form method="POST" action="/governance/approve-link">
            <input type="hidden" name="token" value="{escaped_token}">
            <button type="submit" class="btn {'btn-reject' if verb == 'reject' else ''}">Confirm {escaped_verb}</button>
        </form>
    </div>
</body>
</html>"""
    return HTMLResponse(content=html_content)


@router.post("/governance/approve-link")
async def approve_link_post(
    request: Request,
    token: str | None = Form(None),
) -> Any:
    """Validate single-use token, mark consumed, and apply governance decision."""
    actual_token = token
    if not actual_token:
        actual_token = request.query_params.get("token")
    if not actual_token:
        try:
            body = await request.json()
            if isinstance(body, dict):
                actual_token = body.get("token")
        except Exception:
            pass
    if not actual_token:
        raise HTTPException(status_code=400, detail="missing token")

    data = verify_approval_token(actual_token, check_consumed=True)
    jti = data["jti"]
    gate = data["g"]
    if gate not in governance.GATES:
        raise HTTPException(status_code=400, detail="unknown gate")

    mark_token_consumed(jti)
    record = governance.approve(
        gate,
        data["t"],
        actor="email-link",
        note="one-click link",
        status="approved" if data["v"] == "approve" else "rejected",
    )
    result = {
        "kind": "approval",
        "status": record.get("status"),
        "gate": gate,
        "target_id": data["t"],
        "actor": "email-link",
    }
    accept = request.headers.get("accept", "")
    if "text/html" in accept and "application/json" not in accept:
        escaped_status = html.escape(str(record.get("status")))
        return HTMLResponse(f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Decision Applied</title>
<style>
body {{ font-family: -apple-system, sans-serif; background: #0f172a; color: #f8fafc; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }}
.card {{ background: #1e293b; border: 1px solid #334155; padding: 2rem; border-radius: 8px; text-align: center; }}
h2 {{ color: #4ade80; }}
</style>
</head>
<body><div class="card"><h2>Decision Applied: {escaped_status}</h2><p>Gate {html.escape(gate)} for {html.escape(data['t'])} has been updated.</p></div></body></html>""")
    return result
