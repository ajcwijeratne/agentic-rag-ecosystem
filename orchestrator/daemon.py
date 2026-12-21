"""
Operating Daemon
================
The execution loop that connects the planner to the executor. Runs as its own
process (`python -m orchestrator.daemon`), polls the operating layer for the
next unblocked task, dispatches it, records the result, and repeats.

Design rules, enforced here and not in the agents:

  * Concurrency 1. One task per cycle. The audit trail stays readable and the
    blast radius stays small.
  * The daemon never approves a governance gate. `approval` tasks notify Aaron
    once and then wait. `manual` tasks do the same.
  * Budget breaker. Before any cloud dispatch the daemon calls
    cost_tracker.budget_status(). At `warn` it notifies once per month; at
    `stop` it dispatches nothing that costs money and says so in the brief.
  * Two strikes. A task that fails twice is marked `blocked` with the error in
    its note, and Aaron is notified. No infinite retry loops.
  * Kill switch. data/daemon_state.json carries `paused`; POST
    /operating/daemon/pause flips it and a restart stays paused.

Every decision appends one JSON line to logs/daemon.jsonl. A heartbeat file
(logs/daemon_heartbeat) is touched every cycle so the systemd watchdog can
restart a wedged process.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

from . import operating
from . import governance
from .cost_tracker import budget_status
from .wijerco_router import classify_intent

logger = logging.getLogger("daemon")

_ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = Path(os.getenv("DAEMON_STATE_PATH", str(_ROOT / "data" / "daemon_state.json")))
LOG_PATH = _ROOT / "logs" / "daemon.jsonl"
HEARTBEAT_PATH = _ROOT / "logs" / "daemon_heartbeat"

INTERVAL_SEC = float(os.getenv("DAEMON_INTERVAL_SEC", "60"))
DRY_RUN = os.getenv("DAEMON_DRY_RUN", "0") in ("1", "true", "yes")
MAX_ATTEMPTS = int(os.getenv("DAEMON_MAX_ATTEMPTS", "2"))
AGENT_MAX_TIER = int(os.getenv("DAEMON_AGENT_MAX_TIER", "2"))
CONSOLIDATION_HOUR = int(os.getenv("CONSOLIDATION_HOUR", "2"))
MEASURE_HOUR = int(os.getenv("MEASURE_HOUR", "3"))
# Overnight synthesis & morning brief (Second Brain Slice 2). -1 turns it off.
DREAMSTATE_HOUR = int(os.getenv("DREAMSTATE_HOUR", "5"))
DREAMSTATE_PUSH_HOUR = int(os.getenv("DREAMSTATE_PUSH_HOUR", "6"))
DREAMSTATE_PUSH_MINUTE = int(os.getenv("DREAMSTATE_PUSH_MINUTE", "30"))
# Nightly knowledge-base reindex. Nothing reindexed the vault on a schedule
# before 21 Nov 2026, so it went stale from 24 Sep. -1 turns it off.
KB_REINDEX_HOUR = int(os.getenv("KB_REINDEX_HOUR", "1"))
# Indexer paths to call. The WijerCo knowledge base (/index/wijerco) needs
# WIJERCO_PATH on this machine, so it is opt-in: "/index,/index/wijerco".
KB_REINDEX_TARGETS = tuple(p.strip() for p in os.getenv("KB_REINDEX_TARGETS", "/index").split(",") if p.strip())
LEARN_DAY = int(os.getenv("LEARN_DAY", "1"))  # day of month for the learning pass
REVIEW_DAY = int(os.getenv("REVIEW_DAY", "1"))  # day of month for the monthly review
INITIATIVE_WEEKDAY = int(os.getenv("INITIATIVE_WEEKDAY", "0"))  # Monday=0
INITIATIVE_HOUR = int(os.getenv("INITIATIVE_HOUR", "6"))
# Google sync (Phase 2, 23 Nov 2026): Calendar and Gmail into the records
# store every GOOGLE_SYNC_MINUTES once the Google link is connected. 0 turns it off.
GOOGLE_SYNC_MINUTES = float(os.getenv("GOOGLE_SYNC_MINUTES", "15"))
# Morning phone notice of commitments due today (Phase 3, 26 Nov 2026), at
# this local hour, once a day, only when something is due. -1 turns it off.
PUSH_DUE_HOUR = int(os.getenv("PUSH_DUE_HOUR", "7"))
# Weekly report (Phase 4, 29 Nov 2026): built and sent to Telegram on Sunday
# from WEEKLY_REPORT_HOUR (local), pushed to the phone on Monday from
# WEEKLY_PUSH_HOUR. A negative hour turns that part off.
WEEKLY_REPORT_HOUR = int(os.getenv("WEEKLY_REPORT_HOUR", "18"))
WEEKLY_PUSH_HOUR = int(os.getenv("WEEKLY_PUSH_HOUR", "7"))
# Task outputs (19 Dec 2026): each Daily Planner task gets its first output
# drafted into Outputs, one per cycle, from TASK_OUTPUTS_HOUR. Settings live in
# orchestrator/task_outputs.py; TASK_OUTPUTS_HOUR=-1 turns it off.

# Task types the daemon may execute without a human. `approval` and `manual`
# always stop at notification. This is the "auto-run internal, gate external"
# policy in one line.
AUTO_TYPES = ("agent", "production", "memory")


# ---------------------------------------------------------------------------
# State, heartbeat, decision log
# ---------------------------------------------------------------------------

_STATE_THREAD_LOCK = threading.RLock()
_PAUSE_KEYS = ("paused", "paused_at", "paused_by", "resumed_at", "resumed_by")


@contextmanager
def _state_file_lock():
    """Cross-process + intra-process file lock protecting `STATE_PATH` updates."""
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_PATH.with_name(STATE_PATH.name + ".lock")
    with _STATE_THREAD_LOCK:
        fh = None
        locked = False
        try:
            fh = open(lock_path, "a+b")
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                # Write 1 byte if empty so LockFile has a byte range to lock
                if lock_path.stat().st_size == 0:
                    fh.write(b"\0")
                    fh.flush()
                    fh.seek(0)
                deadline = time.monotonic() + 5.0
                while True:
                    try:
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            break
                        time.sleep(0.02)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                locked = True
        except Exception:
            pass
        try:
            yield
        finally:
            if fh is not None:
                try:
                    if locked:
                        fh.seek(0)
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
                try:
                    fh.close()
                except Exception:
                    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_state_unlocked() -> dict[str, Any]:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"paused": False, "cycles": 0, "budget_warned_month": "", "notified_tasks": []}


def _write_state_atomic_unlocked(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2)
    fd, tmp_name = tempfile.mkstemp(
        prefix=STATE_PATH.name + ".",
        suffix=".tmp",
        dir=str(STATE_PATH.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
            tmp_fh.write(payload)
            tmp_fh.flush()
            os.fsync(tmp_fh.fileno())
        os.replace(tmp_name, STATE_PATH)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def load_state() -> dict[str, Any]:
    with _state_file_lock():
        return _read_state_unlocked()


def save_state(state: dict[str, Any], *, preserve_pause: bool = True) -> None:
    """Atomically persist daemon state under file lock.

    When `preserve_pause=True` (the default for long-running cycle writes), any
    `paused` / `paused_at` / `resumed_at` fields written concurrently on disk
    by `pause()` or `resume()` are preserved rather than clobbered by a stale
    in-memory snapshot.
    """
    with _state_file_lock():
        merged = dict(state)
        if preserve_pause and STATE_PATH.exists():
            on_disk = _read_state_unlocked()
            for k in _PAUSE_KEYS:
                if k in on_disk:
                    merged[k] = on_disk[k]
                else:
                    merged.pop(k, None)
        _write_state_atomic_unlocked(merged)
        state.clear()
        state.update(merged)


def pause(actor: str = "operator") -> dict[str, Any]:
    with _state_file_lock():
        state = _read_state_unlocked()
        state["paused"] = True
        state["paused_at"] = _now_iso()
        state["paused_by"] = actor
        _write_state_atomic_unlocked(state)
    _log_decision("pause", {"actor": actor})
    return state


def resume(actor: str = "operator") -> dict[str, Any]:
    with _state_file_lock():
        state = _read_state_unlocked()
        state["paused"] = False
        state["resumed_at"] = _now_iso()
        state["resumed_by"] = actor
        _write_state_atomic_unlocked(state)
    _log_decision("resume", {"actor": actor})
    return state


def status() -> dict[str, Any]:
    state = load_state()
    hb = None
    try:
        hb = datetime.fromtimestamp(HEARTBEAT_PATH.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    except Exception:
        pass
    return {
        "paused": bool(state.get("paused")),
        "cycles": state.get("cycles", 0),
        "last_heartbeat": hb,
        "last_result": state.get("last_result"),
        "budget": budget_status(),
        "dry_run": DRY_RUN,
        "interval_sec": INTERVAL_SEC,
    }


def _heartbeat() -> None:
    HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
    HEARTBEAT_PATH.write_text(_now_iso(), encoding="utf-8")


def _log_decision(action: str, detail: dict[str, Any]) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    line = {"ts": _now_iso(), "action": action, **detail}
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, default=str) + "\n")
    except Exception:
        logger.exception("failed to write daemon.jsonl")
    # Live Command Centre update. The bus is in-process: pause/resume from the
    # API reach the UI at once; decisions made in a separate daemon process are
    # picked up by the UI's safety poll. A bus fault never affects the daemon.
    try:
        from .event_bus import publish
        publish("daemon", line)
    except Exception as exc:
        logger.debug("daemon event publish failed: %s", exc)


async def _notify(title: str, body: str, kind: str | None = None, view: str = "overview") -> None:
    """Telegram (and any other notifier channel) always; a phone push as well
    when kind is one Aaron chose on 26 Nov 2026: approval, failure, due."""
    try:
        from notifications.notifier import notify
        await notify(title=title, body=body)
    except Exception:
        logger.warning("notification failed: %s", title)
    if kind:
        try:
            from . import push
            await asyncio.to_thread(push.send, kind, title, body, url=push.app_url(view))
        except Exception:
            logger.warning("push failed: %s", title)


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def _attempts(task: dict) -> int:
    meta = task.get("meta") or {}
    return int((meta.get("daemon") or {}).get("attempts", 0))


def _set_daemon_meta(task: dict, **updates: Any) -> dict:
    meta = dict(task.get("meta") or {})
    daemon_meta = dict(meta.get("daemon") or {})
    daemon_meta.update(updates)
    meta["daemon"] = daemon_meta
    return meta


def _plan_context(task: dict) -> str:
    """Assemble compact plan + project memory context for an agent task."""
    parts: list[str] = []
    plan = operating.get_plan(task["plan_id"]) if task.get("plan_id") else None
    project = None
    if plan:
        project = plan.get("project")
        parts.append(f"Plan: {plan.get('title')} (workflow: {plan.get('workflow')}, project: {project})")
        if plan.get("goal"):
            parts.append(f"Goal: {plan['goal']}")
        siblings = operating.list_tasks(plan_id=task["plan_id"], limit=50)
        done = [t["title"] for t in siblings if t["status"] == "done"]
        if done:
            parts.append("Completed so far: " + "; ".join(done[:8]))
    planner = (task.get("meta") or {}).get("planner") or {}
    if planner.get("success_criteria"):
        parts.append("Success criteria: " + "; ".join(planner["success_criteria"]))
    if project:
        memories = operating.list_project_memory(project=project, limit=8)
        if memories:
            parts.append("Project memory:")
            parts.extend(f"- {m.get('content')}" for m in memories)
    return "\n".join(parts)


async def _dispatch_agent(task: dict) -> dict[str, Any]:
    """Run an `agent` task through the autonomous execution harness.

    Gives the daemon the same tool-calling loop chat already has (search,
    Content Studio, operating-plan, n8n tools), gated for unattended use, and
    reads the Handoff Contract Return block the agent is asked to close with
    so this can tell done from blocked from needs-a-human from hand off to
    another department.
    """
    from .agentic_harness import run_autonomous_task, create_handoff_task, DEPARTMENTS

    assignee = str(task.get("assignee") or "").strip()
    if assignee in DEPARTMENTS:
        department = assignee
    else:
        intent = classify_intent(task["title"])
        department = getattr(intent, "department", None) or "research_intelligence"

    context = _plan_context(task)
    query = (
        f"Operating task: {task['title']}\n\n{context}\n\n"
        "Complete this task. Be specific and self-contained; your output is "
        "recorded as the task result and read later without you present."
    )
    result = await run_autonomous_task(
        department=department,
        query=query,
        plan_id=task.get("plan_id"),
        max_tier=AGENT_MAX_TIER,
        task_id=task.get("task_id"),
    )

    if result.get("handoff_department"):
        try:
            new_task_id = create_handoff_task(parent_task=task, result=result)
            _log_decision("handoff_created", {
                "task_id": task["task_id"], "from": department,
                "to": result["handoff_department"], "new_task_id": new_task_id,
            })
        except Exception:
            logger.exception("failed to create handoff task for %s", task.get("task_id"))
        return {"ok": True, "department": department, "output": result.get("output"),
                "handoff_to": result.get("handoff_department")}

    if result.get("decision_needed") or result.get("status") == "needs-decision":
        return {
            "ok": False, "needs_decision": True, "department": department,
            "output": result.get("output"),
            "error": result.get("decision_needed") or "agent flagged a decision is needed",
        }

    answer = result.get("output") or ""
    ok = bool(result.get("ok")) and bool(answer.strip())
    return {
        "ok": ok, "department": department, "output": answer,
        "tool_calls": result.get("tool_calls"),
        "error": None if ok else (result.get("error") or "agent produced no usable output"),
    }


async def _dispatch_production(task: dict) -> dict[str, Any]:
    """Advance the linked production by exactly one state."""
    from . import production

    target = task.get("target_id")
    if not target:
        return {"ok": False, "error": "production task has no target_id"}
    result = await production.advance(target, actor="daemon")
    if result.get("busy"):
        # Apex or a person is advancing it right now; try again next cycle
        # without counting this as a failed attempt.
        return {"ok": False, "deferred": True, "error": "another step for this production is running"}
    blocked = bool(result.get("blocked"))
    detail = {k: result.get(k) for k in ("blocked", "gate", "done", "reason", "placeholders") if k in result}
    out: dict[str, Any] = {"ok": not blocked, "blocked_on_gate": blocked, "result": detail}
    if result.get("reason") == "placeholders":
        # No gate to approve: a person has to fill the text. Say so once, here,
        # because the task now waits and the daemon will not pick it again.
        out["error"] = result.get("detail") or "unfilled template text"
        await _notify("Production held: unfilled text",
                      f"{task.get('title')}\n{out['error']}", view="operating")
    return out


async def _dispatch_memory(task: dict) -> dict[str, Any]:
    """Write the task content into project memory and the semantic store."""
    plan = operating.get_plan(task["plan_id"]) if task.get("plan_id") else None
    project = (plan or {}).get("project") or "general"
    content = task.get("note") or task["title"]
    operating.add_project_memory(project, content, source="daemon")
    try:
        from memory.memory_store import store
        await store.add(project, content, source="daemon")
    except Exception:
        pass
    return {"ok": True, "project": project}


async def run_task(task: dict) -> dict[str, Any]:
    """Dispatch one task by type. Returns {ok, ...detail}.

    Each task runs in its own Guard scope, so what one task retrieved never
    shapes the model choice of the next (constitution rule data.work-local)."""
    from . import guard

    with guard.scope(f"daemon:{task.get('type')}:{str(task.get('task_id') or '')[:8]}"):
        return await _run_task(task)


async def _run_task(task: dict) -> dict[str, Any]:
    kind = task.get("type")
    if kind == "agent":
        return await _dispatch_agent(task)
    if kind == "production":
        return await _dispatch_production(task)
    if kind == "memory":
        return await _dispatch_memory(task)
    return {"ok": False, "error": f"type {kind!r} is not auto-runnable"}


# ---------------------------------------------------------------------------
# One cycle
# ---------------------------------------------------------------------------

async def run_cycle(state: dict[str, Any]) -> dict[str, Any]:
    """One daemon cycle. Returns a summary dict for the state file and log."""
    # Keep approval and production queues in sync before choosing work.
    try:
        operating.sync_approval_tasks()
        operating.sync_production_tasks()
    except Exception:
        logger.exception("sync failed")

    # Pick the next actionable task. A waiting_approval/manual task always
    # sorts first (it's the highest-leverage unblocker), but it can't be
    # executed, so notify on it once and keep looking rather than let it
    # starve every todo task behind it forever. Concurrency stays 1: this
    # loop only ever notifies, it never executes more than the one task we
    # break out with below.
    notified = state.setdefault("notified_tasks", [])
    exclude: set[str] = set()
    task: dict[str, Any] | None = None
    rec: dict[str, Any] = {}
    while True:
        rec = operating.recommend_next_action(exclude_ids=exclude)
        candidate = rec.get("task")
        if not candidate:
            break
        c_id = candidate["task_id"]
        c_kind = candidate.get("type")
        if c_kind in ("approval", "manual") or candidate.get("status") == "waiting_approval":
            if c_id not in notified:
                body = (f"{c_kind or 'task'}: {candidate['title']}\nTask {c_id}. "
                        "Approve in the Command Centre or by Telegram.")
                gate = (candidate.get("meta") or {}).get("gate")
                target = candidate.get("target_id")
                if gate and target:
                    try:
                        from .inbox import approval_links
                        links = approval_links(gate, target)
                        if links:
                            body += (f"\nApprove: {links['approve']}"
                                     f"\nReject: {links['reject']}")
                        base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
                        if base:
                            body += f"\nPreview: {base}/productions/{target}/preview"
                    except Exception:
                        pass
                await _notify("Waiting on you", body, kind="approval", view="approvals")
                notified.append(c_id)
                state["notified_tasks"] = notified[-200:]
                # Persist immediately. The main loop re-reads state after each
                # cycle so pause/resume changes made mid-cycle win; without this
                # write, that re-read discards the notify-once marker.
                save_state(state)
                _log_decision("notify_waiting", {"task_id": c_id, "type": c_kind, "title": candidate["title"]})
            if task is None:
                task = candidate  # fallback: report this if nothing else is runnable
            exclude.add(c_id)
            continue
        task = candidate
        break

    if not task:
        return {"picked": None, "reason": rec.get("reason", "No unblocked actionable task found.")}

    kind = task.get("type")
    task_id = task["task_id"]

    if kind in ("approval", "manual") or task.get("status") == "waiting_approval":
        return {"picked": task_id, "action": "waiting_on_human", "type": kind}

    if kind not in AUTO_TYPES:
        return {"picked": task_id, "action": "skipped", "reason": f"type {kind!r} not auto-runnable"}

    # Budget breaker applies to anything that can spend money.
    budget = budget_status()
    if kind in ("agent", "production") and budget["level"] == "stop":
        _log_decision("budget_stop", {"task_id": task_id, **budget})
        return {"picked": task_id, "action": "budget_stop", "budget": budget}
    if budget["level"] == "warn" and state.get("budget_warned_month") != budget["month"]:
        await _notify(
            "Budget warning",
            f"Cloud spend is at {budget['ratio']:.0%} of ${budget['budget_usd']:.2f} "
            f"for {budget['month']} (${budget['spent_usd']:.2f} spent).",
        )
        state["budget_warned_month"] = budget["month"]
        save_state(state)

    if DRY_RUN:
        _log_decision("dry_run", {"task_id": task_id, "type": kind, "title": task["title"]})
        return {"picked": task_id, "action": "dry_run", "type": kind}

    # Execute, two strikes.
    attempts = _attempts(task) + 1
    operating.update_task(task_id, status="doing", meta=_set_daemon_meta(task, attempts=attempts, last_attempt=_now_iso()))
    started = time.time()
    try:
        result = await run_task(task)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    elapsed = round(time.time() - started, 1)

    if result.get("ok"):
        note = (task.get("note") or "").strip()
        output = str(result.get("output") or "")[:4000]
        new_note = (note + "\n\n---\ndaemon result:\n" + output).strip() if output else note
        operating.update_task(
            task_id,
            status="done",
            note=new_note or None,
            meta=_set_daemon_meta(task, attempts=attempts, completed_at=_now_iso(), elapsed_sec=elapsed),
        )
        _log_decision("task_done", {"task_id": task_id, "type": kind, "title": task["title"], "elapsed_sec": elapsed})
        return {"picked": task_id, "action": "done", "type": kind, "elapsed_sec": elapsed}

    if result.get("deferred"):
        operating.update_task(task_id, status="todo", meta=_set_daemon_meta(task, attempts=attempts - 1))
        _log_decision("task_deferred", {"task_id": task_id, "title": task["title"],
                                        "reason": str(result.get("error") or "")[:200]})
        return {"picked": task_id, "action": "deferred"}

    if result.get("blocked_on_gate") or result.get("needs_decision"):
        reason = str(result.get("error") or "").strip()
        note = (task.get("note") or "").strip()
        new_note = (note + f"\n\n---\nneeds a decision: {reason}").strip() if reason else (note or None)
        operating.update_task(task_id, status="waiting_approval", note=new_note,
                               meta=_set_daemon_meta(task, attempts=attempts))
        _log_decision("task_gated", {"task_id": task_id, "title": task["title"], "reason": reason})
        return {"picked": task_id, "action": "gated", "reason": reason}

    error = str(result.get("error") or "unknown failure")[:500]
    if attempts >= MAX_ATTEMPTS:
        operating.update_task(
            task_id,
            status="blocked",
            note=((task.get("note") or "") + f"\n\n---\ndaemon blocked after {attempts} attempts: {error}").strip(),
            meta=_set_daemon_meta(task, attempts=attempts, blocked_at=_now_iso(), error=error),
        )
        await _notify("Task blocked", f"{task['title']}\n{error}\nTask {task_id} needs you.",
                      kind="failure", view="operating")
        _log_decision("task_blocked", {"task_id": task_id, "error": error, "attempts": attempts})
        return {"picked": task_id, "action": "blocked", "error": error}

    operating.update_task(task_id, status="todo", meta=_set_daemon_meta(task, attempts=attempts, error=error))
    _log_decision("task_retry_queued", {"task_id": task_id, "error": error, "attempts": attempts})
    return {"picked": task_id, "action": "retry_queued", "error": error}




async def _maybe_consolidate(state: dict[str, Any]) -> None:
    """Run nightly memory consolidation once per day at CONSOLIDATION_HOUR."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if state.get("consolidated_date") == today or now.hour < CONSOLIDATION_HOUR:
        return
    try:
        from memory.consolidation import run_consolidation
        summary = await run_consolidation()
        _log_decision("consolidation", summary)
    except Exception as exc:
        _log_decision("consolidation_error", {"error": str(exc)[:300]})
    state["consolidated_date"] = today
    save_state(state)


async def _heartbeat_loop(interval_s: float = 30.0) -> None:
    """Keep `HEARTBEAT_PATH` fresh during long-running I/O (e.g. `_maybe_reindex`)
    so the watchdog and `/status/summary` never mistake an active job for a dead daemon."""
    while True:
        _heartbeat()
        await asyncio.sleep(interval_s)


def recover_stranded_doing_tasks() -> int:
    """Startup recovery sweep: reset tasks left stranded in `status='doing'`
    after an unclean daemon crash.

    Because the daemon runs with concurrency 1, any task still marked `doing`
    when the daemon process starts up was interrupted mid-flight. If it has
    already reached `MAX_ATTEMPTS`, mark it `blocked`; otherwise return it to
    `todo` so the next cycle can retry it cleanly.
    """
    try:
        stranded = operating.list_tasks(status="doing", limit=200)
    except Exception:
        logger.exception("failed to check stranded doing tasks on startup")
        return 0
    recovered = 0
    for task in stranded:
        task_id = task["task_id"]
        attempts = _attempts(task)
        note = (task.get("note") or "").strip()
        if attempts >= MAX_ATTEMPTS:
            msg = f"daemon crashed during attempt {attempts}; blocked on startup recovery"
            new_note = (note + f"\n\n---\n{msg}").strip()
            operating.update_task(
                task_id,
                status="blocked",
                note=new_note,
                meta=_set_daemon_meta(task, blocked_at=_now_iso(), error=msg, recovered_at=_now_iso()),
            )
            _log_decision("task_recovery_blocked", {"task_id": task_id, "attempts": attempts, "title": task.get("title")})
        else:
            msg = "daemon restarted mid-task; returned to todo on startup recovery"
            new_note = (note + f"\n\n---\n{msg}").strip()
            operating.update_task(
                task_id,
                status="todo",
                note=new_note,
                meta=_set_daemon_meta(task, recovered_at=_now_iso(), error=msg),
            )
            _log_decision("task_recovered", {"task_id": task_id, "attempts": attempts, "title": task.get("title")})
        recovered += 1
    return recovered


async def _maybe_reindex(state: dict[str, Any]) -> None:
    """Reindex the vault and the WijerCo knowledge base once a day at
    KB_REINDEX_HOUR, through the indexer service. A failed target is logged
    and does not stop the other one or the rest of the cycle. Refreshes the
    daemon heartbeat periodically while waiting so long reindexes do not trip
    the liveness check."""
    if KB_REINDEX_HOUR < 0:
        return
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if state.get("reindexed_date") == today or now.hour < KB_REINDEX_HOUR:
        return
    import httpx
    base = os.getenv("INDEXER_URL", "http://localhost:8005").rstrip("/")
    api_key = os.getenv("ADMIN_API_KEY", "").strip() or os.getenv("API_KEY", "").strip()
    headers = {"X-API-Key": api_key} if api_key else {}
    results: dict[str, Any] = {}
    hb_task = asyncio.create_task(_heartbeat_loop(max(5.0, min(30.0, INTERVAL_SEC / 2.0))))
    try:
        for path in KB_REINDEX_TARGETS:
            _heartbeat()
            try:
                async with httpx.AsyncClient() as client:
                    resp = await client.post(f"{base}{path}", json={}, headers=headers, timeout=1800.0)
                resp.raise_for_status()
                body = resp.json()
                results[path] = {
                    k: body.get(k)
                    for k in ("status", "notes_indexed", "chunks_total", "chunks_embedded", "chunks_removed", "chunks_unchanged", "collection")
                    if k in body
                } or body
            except Exception as exc:
                results[path] = {"status": "error", "error": str(exc)[:300]}
    finally:
        hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass
        _heartbeat()
    failed = [p for p, r in results.items() if (r or {}).get("status") == "error"]
    _log_decision("kb_reindex_error" if failed else "kb_reindex", results)
    if failed:
        await _notify("Knowledge base reindex failed", f"Targets failed: {', '.join(failed)}. See daemon.jsonl.",
                      kind="failure", view="kb")
    state["reindexed_date"] = today
    save_state(state)


async def _maybe_mirror_constitution(state: dict[str, Any]) -> None:
    """Once a day, refresh the read-only vault copy of the constitution, so
    the note in 07_Command_Centre always matches the repo's master copy."""
    today = datetime.now().strftime("%Y-%m-%d")
    if state.get("constitution_mirrored_date") == today:
        return
    from . import constitution
    note = await asyncio.to_thread(constitution.mirror_to_vault)
    if note:
        _log_decision("constitution_mirrored", {"note": note})
    state["constitution_mirrored_date"] = today
    save_state(state)


async def _maybe_write_cards(state: dict[str, Any]) -> None:
    """Once a day, refresh the person and project cards in the vault."""
    today = datetime.now().strftime("%Y-%m-%d")
    if state.get("cards_written_date") == today:
        return
    from . import cards
    out = await asyncio.to_thread(cards.write_cards_to_vault)
    if out["people"] or out["projects"]:
        _log_decision("cards_written", out)
    state["cards_written_date"] = today
    save_state(state)


async def _maybe_google_sync(state: dict[str, Any]) -> None:
    """Pull Calendar and Gmail into the records store every GOOGLE_SYNC_MINUTES.

    Does nothing until data/google_token.json exists. Logs only runs that
    found something or failed, so daemon.jsonl does not fill with no-ops.
    A sign-in that stops working is notified once, not every run."""
    if GOOGLE_SYNC_MINUTES <= 0:
        return
    from . import google_link
    if not google_link.TOKEN_PATH.exists():
        return
    last = state.get("google_sync_at")
    if last:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds()
            if age < GOOGLE_SYNC_MINUTES * 60:
                return
        except Exception:
            pass
    from . import google_sync
    # Extraction may use a cloud model; respect the budget breaker.
    extract = budget_status().get("level") != "stop"
    try:
        summary = await google_sync.run_once(extract=extract)
    except Exception as exc:  # noqa: BLE001
        summary = {"error": str(exc)[:300]}
    errors = [k for k, v in summary.items() if isinstance(v, dict) and v.get("error")] + (
        ["run"] if summary.get("error") else [])
    found = any((summary.get(k) or {}).get(f) for k, f in (
        ("calendar", "new"), ("calendar", "changed"), ("gmail", "new"),
        ("extract", "commitments"), ("extract", "decisions"),
        ("drive", "written"), ("drive", "removed")))
    if errors or found:
        _log_decision("google_sync_error" if errors else "google_sync", summary)
    if errors and not state.get("google_sync_alerted"):
        await _notify("Google sync failing", f"Failed: {', '.join(errors)}. If the sign-in expired, run google-connect on wijerco.",
                      kind="failure", view="connections")
        state["google_sync_alerted"] = True
    elif not errors:
        state["google_sync_alerted"] = False
    state["google_sync_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_state(state)


async def _maybe_due_push(state: dict[str, Any]) -> None:
    """Once a day after PUSH_DUE_HOUR: push what Aaron owes today, if anything."""
    if PUSH_DUE_HOUR < 0:
        return
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if state.get("due_push_date") == today or now.hour < PUSH_DUE_HOUR:
        return
    state["due_push_date"] = today
    save_state(state)
    try:
        from . import records
        due = records.today().get("due") or []
    except Exception:
        return
    if not due:
        return
    lines = [f"- {d.get('title')}" for d in due[:4]] + ([f"and {len(due) - 4} more"] if len(due) > 4 else [])
    await _notify(f"{len(due)} due today", "\n".join(lines), kind="due", view="overview")
    _log_decision("due_push", {"due": len(due)})


async def _maybe_task_outputs(state: dict[str, Any]) -> None:
    """From TASK_OUTPUTS_HOUR: start the output for one waiting Daily Planner
    task per cycle (orchestrator/task_outputs.py). When the day's batch is
    done, one Telegram note lists what was drafted."""
    try:
        from . import task_outputs
    except Exception:
        logger.exception("task outputs unavailable")
        return
    if DRY_RUN:
        return
    try:
        level = budget_status().get("level", "ok")
    except Exception:
        level = "ok"
    try:
        result = await task_outputs.run_once(state, budget_level=level)
    except Exception as exc:
        _log_decision("task_output_error", {"error": str(exc)[:300]})
        return
    if not result:
        return
    save_state(state)
    if result["action"] == "task_outputs_ready":
        titles = result.get("titles") or []
        lines = [f"- {t}" for t in titles[:6]] + ([f"and {len(titles) - 6} more"] if len(titles) > 6 else [])
        await _notify(f"{len(titles)} task output{'s' if len(titles) != 1 else ''} started",
                      "Drafts are in Outputs:\n" + "\n".join(lines))
    _log_decision(result["action"] if result.get("status") != "error" else "task_output_error",
                  {k: v for k, v in result.items() if k != "action"})


async def _maybe_weekly_report(state: dict[str, Any]) -> None:
    """Sunday evening: build the week's report, save it to the vault and send
    it to Telegram. Monday morning: push its headline to the phone. If the
    brain was off on Sunday evening, Monday builds and sends it first."""
    from . import weekly_report

    now = datetime.now()
    if WEEKLY_REPORT_HOUR >= 0 and now.weekday() == 6 and now.hour >= WEEKLY_REPORT_HOUR:
        week = weekly_report.week_id(now)
        if state.get("weekly_report_week") != week:
            await _send_weekly_report(state, weekly_report, now, week)
    if WEEKLY_PUSH_HOUR >= 0 and now.weekday() == 0 and now.hour >= WEEKLY_PUSH_HOUR:
        last_sunday = (now - timedelta(days=1)).replace(hour=23, minute=59)
        week = weekly_report.week_id(last_sunday)
        if state.get("weekly_push_week") == week:
            return
        if state.get("weekly_report_week") != week:
            await _send_weekly_report(state, weekly_report, last_sunday, week)
        report = weekly_report.load(week)
        state["weekly_push_week"] = week
        save_state(state)
        if report:
            try:
                from . import push
                await asyncio.to_thread(push.send, "report", "Weekly report",
                                        weekly_report.headline(report), url=push.app_url("brief"))
            except Exception:
                logger.warning("weekly report push failed")
            _log_decision("weekly_report_push", {"week": week})


async def _send_weekly_report(state: dict[str, Any], weekly_report: Any, at: datetime, week: str) -> None:
    state["weekly_report_week"] = week
    save_state(state)
    try:
        report = weekly_report.build(at)
        where = weekly_report.save(report)
        await _notify("Weekly report", weekly_report.render_text(report))
        _log_decision("weekly_report", {"week": week, "done": report["done"]["count"],
                                        "blocked": len(report["blocked"]), "note": where.get("note")})
    except Exception as exc:
        _log_decision("weekly_report_error", {"week": week, "error": str(exc)[:300]})


async def _maybe_measure(state: dict[str, Any]) -> None:
    """Run the measure sweep once a day at MEASURE_HOUR. Pulls or requests
    outcomes for published work and closes productions past their window."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if state.get("measured_date") == today or now.hour < MEASURE_HOUR:
        return
    try:
        from . import measure
        summary = await measure.run_measure_sweep(actor="daemon")
        _log_decision("measure_sweep", summary)
        if summary.get("closed"):
            await _notify("Productions measured",
                          f"{summary['closed']} production(s) closed with outcomes recorded.")
    except Exception as exc:
        _log_decision("measure_error", {"error": str(exc)[:300]})
    state["measured_date"] = today
    save_state(state)


def _dreamstate_now() -> datetime:
    tz_name = os.getenv("DREAMSTATE_TZ", "").strip()
    if tz_name:
        try:
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo(tz_name))
        except Exception:
            pass
    return datetime.now()


async def _maybe_dreamstate(state: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any] | None:
    """Run Dreamstate overnight synthesis once per day at DREAMSTATE_HOUR.

    Always runs with dry_run=False, never approves governance gates or accepts
    Self-Harness proposals, and catches all errors so a failed synthesis never
    crashes the daemon cycle.
    """
    if DREAMSTATE_HOUR < 0:
        return None
    current = now or _dreamstate_now()
    today = current.strftime("%Y-%m-%d")
    if state.get("last_dreamstate_date") == today or current.hour < DREAMSTATE_HOUR:
        return None
    result: dict[str, Any] | None = None
    try:
        from . import dreamstate

        result = await dreamstate.run_dreamstate(dry_run=False)
        _log_decision("dreamstate", {
            "run_id": result.get("run_id"),
            "date": result.get("date"),
            "status": result.get("status"),
            "memory_promoted": result.get("memory_promoted"),
            "pending_approvals": result.get("pending_approvals"),
            "harness_proposals": result.get("harness_proposals"),
            "due_today": result.get("due_today"),
            "overdue": result.get("overdue"),
            "note_path": result.get("note_path"),
            "warnings": result.get("warnings"),
        })
    except Exception as exc:
        logger.warning("dreamstate nightly job failed: %s", exc)
        _log_decision("dreamstate_error", {"error": str(exc)[:300]})
    state["last_dreamstate_date"] = today
    save_state(state)
    return result


async def _maybe_dreamstate_push(
    state: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Deliver today's Dreamstate morning brief to Telegram once per day at
    DREAMSTATE_PUSH_HOUR:DREAMSTATE_PUSH_MINUTE (default 06:30 local).

    If today's Dreamstate synthesis has not run yet, runs Dreamstate first.
    """
    if DREAMSTATE_PUSH_HOUR < 0:
        return None
    current = now or _dreamstate_now()
    today = current.strftime("%Y-%m-%d")
    if state.get("last_dreamstate_push_date") == today:
        return None
    if (current.hour, current.minute) < (DREAMSTATE_PUSH_HOUR, DREAMSTATE_PUSH_MINUTE):
        return None

    result: dict[str, Any] | None = None
    try:
        from . import dreamstate

        latest = dreamstate.load_latest()
        if not isinstance(latest, dict) or latest.get("date") != today:
            latest = await dreamstate.run_dreamstate(dry_run=False)
            state["last_dreamstate_date"] = today
        result = await dreamstate.deliver_morning_brief(latest)
        if result.get("error"):
            _log_decision("dreamstate_push_error", {
                "run_id": (latest or {}).get("run_id"),
                "date": today,
                "error": str(result.get("error"))[:300],
            })
        else:
            _log_decision("dreamstate_push", {
                "run_id": (latest or {}).get("run_id"),
                "date": today,
                "delivered": bool(result.get("delivered")),
                "telegram_delivered_at": result.get("telegram_delivered_at"),
            })
    except Exception as exc:
        logger.warning("dreamstate morning push failed: %s", exc)
        _log_decision("dreamstate_push_error", {"error": str(exc)[:300]})

    state["last_dreamstate_push_date"] = today
    save_state(state)
    return result


async def _maybe_learn(state: dict[str, Any]) -> None:
    """Run the learning reflection once a month on LEARN_DAY."""
    now = datetime.now()
    month = now.strftime("%Y-%m")
    if state.get("learned_month") == month or now.day < LEARN_DAY:
        return
    try:
        from . import learning
        summary = learning.run_learning_reflection()
        _log_decision("learning_reflection", summary)
        if summary.get("ok"):
            await _notify("Monthly performance review",
                          "\n".join(summary.get("findings") or [])[:1500])
    except Exception as exc:
        _log_decision("learning_error", {"error": str(exc)[:300]})
    state["learned_month"] = month
    save_state(state)


async def _maybe_weekly_initiative(state: dict[str, Any]) -> None:
    """Once a week, propose next week's content plan as a paused proposal."""
    now = datetime.now()
    iso = now.isocalendar()
    week = f"{iso[0]}-W{iso[1]:02d}"
    if state.get("initiative_week") == week:
        return
    if now.weekday() != INITIATIVE_WEEKDAY or now.hour < INITIATIVE_HOUR:
        return
    try:
        from . import initiative
        summary = initiative.propose_weekly_plan(actor="daemon")
        _log_decision("weekly_initiative", summary)
        if summary.get("ok"):
            await _notify(
                "Next week's plan proposed",
                f"{summary.get('task_count')} tasks drafted, paused for your approval.\n"
                f"Approve with: start plan {summary.get('plan_id')}\n\n"
                f"{(summary.get('goal') or '')[:800]}",
            )
    except Exception as exc:
        _log_decision("initiative_error", {"error": str(exc)[:300]})
    state["initiative_week"] = week
    save_state(state)


async def _maybe_review(state: dict[str, Any]) -> None:
    """Assemble the monthly review once a month on REVIEW_DAY."""
    now = datetime.now()
    month = now.strftime("%Y-%m")
    if state.get("reviewed_month") == month or now.day < REVIEW_DAY:
        return
    try:
        from . import review
        summary = review.run_monthly_review()
        _log_decision("monthly_review", {"month": summary.get("month"),
                                         "report": summary.get("report_path")})
        if summary.get("ok"):
            await _notify("Monthly review",
                          "\n".join(summary.get("highlights") or [])[:1500])
    except Exception as exc:
        _log_decision("review_error", {"error": str(exc)[:300]})
    state["reviewed_month"] = month
    save_state(state)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logger.info("operating daemon starting (interval=%ss, dry_run=%s)", INTERVAL_SEC, DRY_RUN)
    recovered = recover_stranded_doing_tasks()
    _log_decision("daemon_start", {"interval_sec": INTERVAL_SEC, "dry_run": DRY_RUN, "recovered_tasks": recovered})
    while True:
        state = load_state()
        _heartbeat()
        if state.get("paused"):
            await asyncio.sleep(INTERVAL_SEC)
            continue
        try:
            summary = await run_cycle(state)
        except Exception as exc:
            logger.exception("cycle failed")
            summary = {"action": "cycle_error", "error": str(exc)}
            _log_decision("cycle_error", {"error": str(exc)})
        state = load_state()  # re-read in case pause happened mid-cycle
        await _maybe_reindex(state)
        await _maybe_mirror_constitution(state)
        await _maybe_write_cards(state)
        await _maybe_google_sync(state)
        await _maybe_due_push(state)
        await _maybe_task_outputs(state)
        await _maybe_weekly_report(state)
        await _maybe_consolidate(state)
        await _maybe_measure(state)
        await _maybe_dreamstate(state)
        await _maybe_dreamstate_push(state)
        await _maybe_learn(state)
        await _maybe_weekly_initiative(state)
        await _maybe_review(state)
        state["cycles"] = int(state.get("cycles", 0)) + 1
        state["last_result"] = summary
        state["last_cycle_at"] = _now_iso()
        save_state(state)
        await asyncio.sleep(INTERVAL_SEC)


if __name__ == "__main__":
    asyncio.run(main())
