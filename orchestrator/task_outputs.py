"""
Task outputs: every Daily Planner task gets its first output started
====================================================================

Aaron asked (19 Dec 2026) that when a task comes in from his daily tasks, the
agent system starts the work on its own and saves what it produces as a .md
file. This is that step. It adds no new drafter and no new task list:

  * The tasks are the ones the Today cards already show, read by
    dashboard._today_vault() from the vault (today's daily note, tasks due or
    scheduled today, and meeting actions carried forward).
  * The output is an ordinary Outputs note, drafted by outputs.start() into
    <vault>/13_Command Centre/Outputs/, so it appears in the Command Centre's
    Outputs list and opens in Obsidian like any other.

The operating daemon calls run_once() once per cycle, from TASK_OUTPUTS_HOUR
(local, after the 6:30 Daily Planner run). Each call drafts at most one task,
so the cycle stays short and concurrency stays 1. Drafting is in Apex's own
tier (authority.decision-rights): it writes a draft and never sends, books,
pays or ticks anything off. Aaron's task lines are read, never edited.

What a task gets:
  * If the task names a kind of document ("Email Kari about the pilot",
    "Proposal for Swinburne"), that document, drafted.
  * Otherwise a short work-up: what done looks like, what the vault already
    says, open questions, first steps, and any text he can use as is.

What is left alone:
  * tasks tagged #nooutput or #manual (Aaron's opt-out, per task)
  * #wispr/check items, which are not yet confirmed as his
  * overdue tasks, unless TASK_OUTPUTS_INCLUDE adds "overdue"
  * a task already drafted, on any day: the ledger is keyed by the note and
    the task's words, so a carried-forward task is not drafted twice

Settings (env):
  TASK_OUTPUTS_HOUR       local hour to start; -1 turns the feature off (default 7)
  TASK_OUTPUTS_PER_DAY    most drafts started per day (default 6)
  TASK_OUTPUTS_INCLUDE    which Today groups count: today,carried,overdue (default today,carried)
  TASK_OUTPUTS_TIMEOUT_S  longest one draft may run before it is stopped and kept as partial (default 300)
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from datetime import date, datetime
from typing import Any

from . import outputs

logger = logging.getLogger(__name__)

TASK_OUTPUTS_HOUR = int(os.getenv("TASK_OUTPUTS_HOUR", "7"))
TASK_OUTPUTS_PER_DAY = int(os.getenv("TASK_OUTPUTS_PER_DAY", "6"))
TASK_OUTPUTS_INCLUDE = tuple(
    g.strip() for g in os.getenv("TASK_OUTPUTS_INCLUDE", "today,carried").split(",") if g.strip()
)
TASK_OUTPUTS_TIMEOUT_S = float(os.getenv("TASK_OUTPUTS_TIMEOUT_S", "300"))

SOURCE = "daily-task"
MAX_TRIES = 2           # a draft that errors twice is left for Aaron
LEDGER_KEEP = 400       # entries kept in the daemon state

_OPT_OUT = re.compile(r"#(?:nooutput|no-output|manual)\b", re.I)


# ---------------------------------------------------------------------------
# Which tasks
# ---------------------------------------------------------------------------

def task_key(task: dict[str, Any]) -> str:
    """Stable id for one task: its note plus its words, not its dates or tags."""
    basis = f"{task.get('path', '')}\n{(task.get('text') or '').strip().lower()}"
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def eligible(task: dict[str, Any], include: tuple[str, ...] = TASK_OUTPUTS_INCLUDE) -> bool:
    raw = task.get("raw") or ""
    if task.get("when") not in include:
        return False
    if task.get("confirm"):                       # #wispr/check: not confirmed as Aaron's
        return False
    if _OPT_OUT.search(raw):
        return False
    return len((task.get("text") or "").strip()) >= 4


def pending(ledger: dict[str, Any], today: date | None = None,
            include: tuple[str, ...] = TASK_OUTPUTS_INCLUDE) -> list[dict[str, Any]]:
    """Today's tasks that still need an output started, in the Today cards' order."""
    from . import dashboard as dash

    feed = dash._today_vault(today)
    out = []
    for t in feed.get("tasks") or []:
        if not eligible(t, include):
            continue
        seen = ledger.get(task_key(t))
        if seen and (seen.get("status") != "error" or int(seen.get("tries", 0)) >= MAX_TRIES):
            continue
        out.append(t)
    return out


# ---------------------------------------------------------------------------
# What to draft
# ---------------------------------------------------------------------------

WORKUP = "workup"


def kind_for(text: str) -> str:
    """The document kind the task names, or a work-up when it names none."""
    found: tuple[int, str] | None = None
    for kind, rx in outputs._KIND_RE:
        if kind == "document":                    # "doc" alone is too loose to steer the draft
            continue
        m = rx.search(text)
        if m and (found is None or m.start() < found[0]):
            found = (m.start(), kind)
    return found[1] if found else WORKUP


def request_for(task: dict[str, Any], kind: str) -> str:
    when = []
    if task.get("due"):
        when.append(f"due {task['due']}")
    if task.get("sched"):
        when.append(f"scheduled {task['sched']}")
    if task.get("prio"):
        when.append(f"{task['prio'].lower()} priority")
    meta = f" ({', '.join(when)})" if when else ""
    head = (f"This task is on Aaron's Daily Planner for today{meta}, from the note "
            f"\"{task.get('src') or task.get('path')}\":\n\n  {task['text']}\n\n")
    if kind != WORKUP:
        return head + (f"Start the work by drafting the {kind} this task asks for, ready for Aaron "
                       "to review and finish. It is a draft only: nothing is sent or shared.")
    return head + (
        "Start the work. Write a short work-up note Aaron can pick up and finish, with these sections:\n"
        "## Done looks like: one or two sentences.\n"
        "## What we know: facts from the retrieved context and the vault, each tied to where it came from.\n"
        "## Open questions: what Aaron or someone else must confirm, as [To confirm: ...].\n"
        "## First steps: three to five concrete next actions, smallest first.\n"
        "## Draft: any text he can use as is (an email, talking points, an outline), "
        "or leave this section out if nothing fits.\n"
        "Keep it short and practical. It is a draft only: nothing is sent, booked or changed."
    )


def doc_request(task: dict[str, Any]) -> outputs.DocRequest:
    kind = kind_for(task["text"])
    words = outputs.KINDS[kind]["words"] if kind in outputs.KINDS else (250, 600)
    return outputs.DocRequest(kind=kind, title=outputs.title_from(task["text"]),
                              request=request_for(task, kind), words=words)


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

def _due_now(state: dict[str, Any], now: datetime) -> bool:
    if TASK_OUTPUTS_HOUR < 0 or now.hour < TASK_OUTPUTS_HOUR:
        return False
    day = state.get("task_outputs_day") or {}
    started = int(day.get("started", 0)) if day.get("date") == now.strftime("%Y-%m-%d") else 0
    return started < TASK_OUTPUTS_PER_DAY


def _trim(ledger: dict[str, Any]) -> dict[str, Any]:
    if len(ledger) <= LEDGER_KEEP:
        return ledger
    keep = sorted(ledger.items(), key=lambda kv: kv[1].get("at", ""))[-LEDGER_KEEP:]
    return dict(keep)


async def draft(task: dict[str, Any]) -> outputs.DraftJob:
    """Draft one task's output to the end, or to the timeout (kept as partial)."""
    req = doc_request(task)
    job = outputs.start(req, source=SOURCE, extra={
        "task": task["text"], "task_note": task.get("path", ""), "task_key": task_key(task),
        "task_due": task.get("due") or "",
    })
    try:
        await asyncio.wait_for(asyncio.shield(job.task), timeout=TASK_OUTPUTS_TIMEOUT_S)
    except asyncio.TimeoutError:
        outputs.stop(job.id)
        try:
            await job.task
        except BaseException:  # noqa: BLE001 — the job saves itself as partial
            pass
    return job


async def run_once(state: dict[str, Any], now: datetime | None = None,
                   budget_level: str = "ok") -> dict[str, Any] | None:
    """
    Start (and finish) the output for at most one waiting task. Mutates
    `state` (the daemon's state dict); the caller saves it. Returns what
    happened, or None when there was nothing to do.
    """
    now = now or datetime.now()
    if not _due_now(state, now):
        return None
    if budget_level == "stop":
        return None
    today = now.strftime("%Y-%m-%d")
    day = state.get("task_outputs_day") or {}
    if day.get("date") != today:
        day = {"date": today, "started": 0, "titles": [], "notified": False}
    ledger: dict[str, Any] = state.get("task_outputs") or {}
    try:
        waiting = await asyncio.to_thread(pending, ledger, now.date())
    except Exception as exc:  # noqa: BLE001 — no vault, no work
        logger.info("task outputs: could not read today's tasks: %s", exc)
        return None
    if not waiting:
        state["task_outputs_day"] = day
        if day["titles"] and not day.get("notified"):
            day["notified"] = True
            return {"action": "task_outputs_ready", "titles": list(day["titles"])}
        return None

    task = waiting[0]
    key = task_key(task)
    prev = ledger.get(key) or {}
    day["started"] = int(day.get("started", 0)) + 1
    state["task_outputs_day"] = day
    try:
        job = await draft(task)
        status, oid, err = job.status, job.id, job.error
    except Exception as exc:  # noqa: BLE001
        status, oid, err = "error", "", str(exc)[:300]
    ledger[key] = {"output": oid, "status": status, "task": task["text"][:200],
                   "tries": int(prev.get("tries", 0)) + 1, "at": now.isoformat(timespec="seconds")}
    state["task_outputs"] = _trim(ledger)
    if status in ("draft", "partial"):
        day["titles"] = (day.get("titles") or []) + [oid[11:] if oid else task["text"][:80]]
        day["notified"] = False
    return {"action": "task_output", "task": task["text"][:200], "output": oid,
            "status": status, "error": err}
