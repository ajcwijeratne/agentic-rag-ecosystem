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
    <vault>/07_Command_Centre/Outputs/, so it appears in the Command Centre's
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

Life tasks (20 Dec 2026): a task that matches a playbook in
config/concierge.yaml ("weekly food prep", a gift, a booking, a trip), or is
tagged #concierge, is done rather than written up: concierge.py runs it
through the tool loop with web search, and the note holds the result (a menu
and shopping list, a shortlist with prices and links). Still drafts only.

What is left alone:
  * tasks tagged #nooutput or #manual (Aaron's opt-out, per task)
  * #wispr/check items, which are not yet confirmed as his
  * overdue tasks, unless TASK_OUTPUTS_INCLUDE adds "overdue"
  * a task already drafted, on any day: the ledger is keyed by the note and
    the task's words, so a carried-forward task is not drafted twice

From the Today screen (20 Dec 2026): a Start button on any Today row (a
planner task, a meeting action, a calendar event, a commitment from mail)
starts the same draft on demand, and tapping a row opens a summary popup that
shows the task and its output if one exists. A task started by hand is not
drafted again by the daemon: both look the task up in the Outputs notes'
task_key.

  POST /task-outputs/find    {task}            -> its output, or null
  POST /task-outputs/start   {task, again?}    -> start its draft (or return the existing one)
  POST /task-outputs/new     {text, web?}      -> add a task to today's note and start it now

A new task typed into the Today screen's "Do it" box (20 Dec 2026, Aaron:
"find me Christmas presents") is appended to today's Daily Planner note by the
same code as Capture, tagged #concierge so it is done with web search, and
started at once. The daemon sees it already started and leaves it.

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

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from common.rbac import require_role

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
    """Stable id for one task: its note plus its words, not its dates or tags.
    A calendar event or a commitment from mail is keyed by its record, or by
    its day and title when it has none (a Daily Planner schedule line)."""
    src = task.get("source") or ""
    if src in ("calendar", "email"):
        ident = task.get("record_id") or f"{task.get('date', '')}|{(task.get('text') or '').strip().lower()}"
        basis = f"{src}:{ident}"
    else:
        basis = f"{task.get('path', '')}\n{(task.get('text') or '').strip().lower()}"
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


_FM_KEY = re.compile(r'^task_key:\s*"?([0-9a-f]{16})"?\s*$', re.M)
_FM_ERROR = re.compile(r'^status:\s*"?error"?\s*$', re.M)
INDEX_SCAN = 400        # most recent Outputs notes checked for a task's output


def output_index() -> dict[str, str]:
    """{task_key: output id} from the Outputs notes' frontmatter, newest wins.
    A draft that failed does not count: the task can be started again."""
    f = outputs.folder()
    if f is None or not f.exists():
        return {}
    files = sorted((p for p in f.glob("*.md") if outputs._ID_RE.match(p.stem)),
                   key=lambda p: p.stat().st_mtime)[-INDEX_SCAN:]
    out: dict[str, str] = {}
    for p in files:
        try:
            with p.open("r", encoding="utf-8") as fh:
                head = fh.read(2500)
        except OSError:
            continue
        fm = head.split("\n---", 2)[0] if head.startswith("---") else ""
        m = _FM_KEY.search(fm)
        if m and not _FM_ERROR.search(fm):
            out[m.group(1)] = p.stem
    for oid, job in outputs._JOBS.items():           # a draft that has not saved yet
        k = job.extra.get("task_key")
        if k and job.status != "error":
            out[k] = oid
    return out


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
    started = output_index()
    out = []
    for t in feed.get("tasks") or []:
        if not eligible(t, include):
            continue
        if task_key(t) in started:                 # started from the Today screen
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
    src = task.get("source") or ""
    if src == "calendar" and task.get("calendar_as") == "task":
        at = " ".join(x for x in (task.get("date") or "", task.get("time") or "") if x)
        head = (f"Aaron has set aside time for this on his calendar{(' for ' + at) if at else ''}. "
                f"It is a task for him, not a meeting:\n\n  {task['text']}\n\n")
        src = "task"
    elif src == "calendar":
        at = " ".join(x for x in (task.get("date") or "", task.get("time") or "") if x)
        where = f", {task['location']}" if task.get("location") else ""
        head = (f"This meeting is on Aaron's calendar{(' for ' + at) if at else ''}{where}:\n\n"
                f"  {task['text']}\n\n")
        return head + (
            "Start the prep. Write a short meeting prep note Aaron can read in two minutes, with:\n"
            "## Purpose: what this meeting is for, in one or two sentences.\n"
            "## What we know: facts from the retrieved context, each tied to where it came from.\n"
            "## Talking points: three to five, most important first.\n"
            "## Questions to ask\n"
            "## After the meeting: likely follow-ups.\n"
            "Mark anything you cannot confirm as [To confirm: ...]. It is a draft only: nothing is sent or booked."
        )
    if src == "task":
        pass
    elif src == "email":
        who = f" to {task['counterparty']}" if task.get("counterparty") else ""
        head = (f"Aaron owes this{who}{meta}, from a commitment found in his email:\n\n  {task['text']}\n\n")
    else:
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


def playbook_for(task: dict[str, Any]) -> str | None:
    """The concierge playbook when this is a life task (concierge.py), else None.
    A calendar event counts only when it is a task, not a meeting (plan())."""
    if task.get("source") == "calendar" and task.get("calendar_as") != "task":
        return None
    from . import concierge

    return concierge.match(task)


def plan(task: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """For a calendar event, decide task or meeting (meeting_prep.decide, Aaron's
    rules of 20 Dec 2026) and gather a meeting's notes and emails. Returns the
    task, marked with calendar_as, and the extra context for the draft."""
    if task.get("source") != "calendar" or task.get("calendar_as"):
        return task, list(task.get("_context") or [])
    from . import meeting_prep

    info = meeting_prep.event_info(task)
    kind = meeting_prep.decide(task, info)
    task = {**task, "calendar_as": kind}
    if kind == meeting_prep.TASK:
        return task, []
    try:
        found = meeting_prep.context_for(task, info)
    except Exception as exc:  # noqa: BLE001 — prep without them rather than fail
        logger.info("task outputs: meeting context failed: %s", exc)
        found = []
    task["_prep_request"] = meeting_prep.request_for(task, info, kind, found)
    return task, found


def doc_request(task: dict[str, Any]) -> outputs.DocRequest:
    if task.get("source") == "calendar" and not task.get("calendar_as"):
        task, _ = plan(task)
    pb = playbook_for(task)
    if pb:
        from . import concierge

        return outputs.DocRequest(kind="concierge", title=outputs.title_from(task["text"]),
                                  request=concierge.request_for(task, pb, date.today().isoformat()),
                                  words=concierge.words(pb))
    meeting = task.get("source") == "calendar" and task.get("calendar_as") != "task"
    kind = "prep" if meeting else kind_for(task["text"])
    words = outputs.KINDS[kind]["words"] if kind in outputs.KINDS else (250, 600)
    title = task["text"] if kind != "prep" else f"Prep for {task['text']}"
    return outputs.DocRequest(kind=kind, title=outputs.title_from(title),
                              request=task.get("_prep_request") or request_for(task, kind), words=words)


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


def start(task: dict[str, Any], source: str = SOURCE) -> outputs.DraftJob:
    """Create the task's output note and start drafting it in the background.
    A life task (a concierge playbook matches) is done with web search; a
    calendar event is a task or a meeting by plan()."""
    key = task_key(task)
    task, context = plan(task)
    pb = playbook_for(task)
    extra = {
        "task": task["text"], "task_note": task.get("path", ""), "task_key": key,
        "task_source": task.get("source") or "planner", "task_due": task.get("due") or "",
    }
    if task.get("calendar_as"):
        extra["calendar_as"] = task["calendar_as"]
        extra["prep_sources"] = len(context)
    if pb:
        from . import concierge

        extra["playbook"] = pb
        return outputs.start(doc_request(task), source=source, extra=extra,
                             tools=concierge.TOOLS, playbook=pb)
    return outputs.start(doc_request(task), source=source, extra=extra, context=context)


async def draft(task: dict[str, Any]) -> outputs.DraftJob:
    """Draft one task's output to the end, or to the timeout (kept as partial)."""
    job = start(task)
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


# ---------------------------------------------------------------------------
# Today screen: start a task, and look up its output for the popup
# ---------------------------------------------------------------------------

router = APIRouter(tags=["task-outputs"])


class TaskIn(BaseModel):
    text: str = Field(..., min_length=2, max_length=500)
    source: str = "planner"           # planner | meeting | calendar | email
    path: str = ""                    # vault note, for planner and meeting tasks
    src: str = ""                     # the note's name
    date: str = ""                    # the day it belongs to (calendar)
    time: str = ""
    due: str = ""
    sched: str = ""
    prio: str = ""
    location: str = ""
    counterparty: str = ""
    record_id: str = ""
    raw: str = Field("", max_length=600)   # the task line, for its tags (#concierge)


class StartIn(BaseModel):
    task: TaskIn
    again: bool = False               # start a fresh draft even when one exists


def _task(t: TaskIn) -> dict[str, Any]:
    d = t.model_dump()
    d["text"] = d["text"].strip()
    d["source"] = d["source"] if d["source"] in ("planner", "meeting", "calendar", "email") else "planner"
    return d


def _found(key: str) -> dict[str, Any] | None:
    oid = output_index().get(key)
    if not oid:
        return None
    job = outputs._JOBS.get(oid)
    if job and job.running:
        return {**outputs.record(oid, outputs.path_for(oid), job.frontmatter(), job.content),
                "status": "drafting"}
    try:
        p, fm, body = outputs.read(oid)
    except Exception:  # noqa: BLE001 — deleted since it was indexed
        return None
    return outputs.record(oid, p, fm, body)


@router.post("/task-outputs/find")
def task_outputs_find(body: TaskIn) -> dict:
    task = _task(body)
    key = task_key(task)
    return {"key": key, "output": _found(key)}


@router.post("/task-outputs/start", dependencies=[Depends(require_role("operator"))])
async def task_outputs_start(body: StartIn) -> dict:
    task = _task(body.task)
    key = task_key(task)
    if not body.again:
        have = _found(key)
        if have:
            return {"key": key, "started": False, "output": have}
    job = start(task, source="today")
    return {"key": key, "started": True, "output": job.start_event()}


@router.get("/task-outputs/web-check", dependencies=[Depends(require_role("operator"))])
async def task_outputs_web_check(q: str = "weather Melbourne today") -> dict:
    """Is web search working for the concierge? Runs one search and says which backend answered."""
    from . import web

    got = await web.search(q, 3)
    return {"ok": bool(got.get("results")), "backend": got.get("backend", ""),
            "results": len(got.get("results") or []), "error": got.get("error", ""),
            "first": (got.get("results") or [{}])[0].get("title", "")}


class NewTaskIn(BaseModel):
    text: str = Field(..., min_length=2, max_length=300)
    web: bool = True                  # do it with web search (#concierge)


_CONCIERGE_TAG = re.compile(r"#(?:concierge|life)\b", re.I)


@router.post("/task-outputs/new", dependencies=[Depends(require_role("operator"))])
async def task_outputs_new(body: NewTaskIn) -> dict:
    """Add a task to today's Daily Planner note and start its output now."""
    from . import dashboard as dash

    text = " ".join(body.text.split())
    if body.web and not _CONCIERGE_TAG.search(text):
        text += " #concierge"
    got = await dash.productivity_capture(dash.CaptureIn(text=text, type="task"))
    if not got.get("ok"):
        raise HTTPException(status_code=503, detail=got.get("error") or "Could not add the task.")
    line = f"- [ ] {dash._parse_capture(text)}"
    root = dash._vault_root()
    today = date.today()
    note = root / dash.DAILY_FOLDER / str(today.year) / today.strftime("%m-%B") / f"{today.strftime('%Y-%m-%d-%A')}.md"
    rel = note.relative_to(root).as_posix()
    # The Today feed's own record of the task, so the daemon's key matches.
    feed = await asyncio.to_thread(dash._today_vault, today)
    task = next((t for t in feed.get("tasks") or []
                 if t.get("path") == rel and (t.get("raw") or "").strip() == line.strip()), None)
    if task is None:                     # e.g. given a later due date: not in today's feed
        task = {"text": dash._clean_task(line[6:]) or body.text.strip(), "source": "planner",
                "path": rel, "src": note.stem, "raw": line}
    task = {**task, "source": task.get("source") or "planner"}
    job = start(task, source="today")
    return {"key": task_key(task), "started": True, "task": {k: task.get(k) for k in ("text", "path", "raw")},
            "output": job.start_event()}
