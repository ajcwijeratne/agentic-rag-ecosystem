"""
Calendar events: a task, or a meeting to prep, and OES meetings from notes and mail
===================================================================================

Until 20 Dec 2026 every calendar event started from Today got a meeting-prep
note, so a block like "Weekly Food Prep" came back as an agenda for a meeting
that does not exist. Aaron's two rules (20 Dec 2026):

  1. A general task in the calendar is treated as any other task: the same
     path as a Daily Planner task, so the concierge playbooks apply.
  2. An OES meeting (his employer, Swinburne Online / OES) is prepped from
     his meeting notes and his emails.

How an event is read (decide()):

  * OES meeting when an attendee's or the organiser's address is at an OES
    domain (OES_MEETING_DOMAINS), or the title or description says OES,
    Swinburne Online or #OES (plain "Swinburne" is not enough: it is also
    a WijerCo client).
  * Other meeting when it has other people on it, or its title says it is
    one (meeting, catch-up, 1:1, standup, workshop, interview...). It gets
    the same prep, with the same notes and mail when they exist.
  * Otherwise a task: no one else is invited and nothing says meeting.

Meeting notes are the vault's 10_Meetings notes (Wispr and others) whose name
or text shares the meeting's title words or names an attendee, newest first.
Emails are the Gmail items already synced into records: from or to an
attendee, or with a subject that shares the title's words, bulk mail left out.
Both go into the draft as context, classified for the Guard as they are
everywhere else (vault work notes; Google items "personal").

Settings (env):
  OES_MEETING_DOMAINS   comma list (default oes.edu.au,swin.edu.au,swinburneonline.edu.au)
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

TASK, MEETING, OES = "task", "meeting", "oes"

OES_DOMAINS = tuple(d.strip().lower().lstrip("@") for d in os.getenv(
    "OES_MEETING_DOMAINS", "oes.edu.au,swin.edu.au,swinburneonline.edu.au").split(",") if d.strip())
_OES_WORDS = re.compile(r"(?:#oes\b|\boes\b|\bswinburne online\b|\bswin online\b)", re.I)
_MEETING_WORDS = re.compile(
    r"\b(?:meeting|meet with|catch[- ]?up|1[:\- ]?on[:\- ]?1|1:1|one[- ]on[- ]one|stand[- ]?up|sync|check[- ]?in|"
    r"workshop|interview|webinar|briefing|committee|board|call with|chat with|session with|retro|"
    r"review meeting|planning session|town ?hall|all[- ]hands|kick[- ]?off|debrief)\b", re.I)
NOTES_FOLDER = "10_Meetings"
MAX_NOTES = 4
MAX_EMAILS = 5
_STOP = {"the", "and", "for", "with", "meeting", "weekly", "monthly", "catch", "up", "sync", "call",
         "check", "in", "of", "on", "to", "a", "an", "re", "fw", "fwd", "oes", "session", "team"}


# ---------------------------------------------------------------------------
# The event's people
# ---------------------------------------------------------------------------

def event_info(task: dict[str, Any]) -> dict[str, Any]:
    """{attendees: [{email, name}], organizer, description} from the synced
    Google event behind a Today row. Empty for a Daily Planner schedule line."""
    out: dict[str, Any] = {"attendees": [], "organizer": "", "description": ""}
    rid = task.get("record_id") or ""
    if not rid:
        return out
    try:
        from . import records

        rec = records.get_record(rid) or {}
        item = records.get_item(rec.get("source_item_id") or "") if rec.get("source_item_id") else None
    except Exception as exc:  # noqa: BLE001 — no records db, no people
        logger.info("meeting prep: no event record for %s: %s", rid, exc)
        return out
    if item:
        out["attendees"] = [{"email": (p.get("email") or "").lower(), "name": p.get("name") or ""}
                            for p in (item.get("people") or []) if p.get("email") and not p.get("self")]
        out["organizer"] = (item.get("sender") or "").lower()
        out["description"] = item.get("body") or ""
    elif rec:
        out["attendees"] = [{"email": "", "name": n} for n in (rec.get("meta") or {}).get("attendees") or []]
        out["description"] = rec.get("detail") or ""
    return out


def _domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower() if "@" in email else ""


def _oes_domain(email: str) -> bool:
    d = _domain(email)
    return bool(d) and any(d == x or d.endswith("." + x) for x in OES_DOMAINS)


def decide(task: dict[str, Any], info: dict[str, Any] | None = None) -> str:
    """TASK, MEETING or OES for one calendar row."""
    info = info if info is not None else event_info(task)
    text = f"{task.get('text') or ''}\n{info.get('description') or ''}"
    emails = [a["email"] for a in info.get("attendees") or [] if a.get("email")] + [info.get("organizer") or ""]
    if any(_oes_domain(e) for e in emails) or _OES_WORDS.search(text):
        return OES
    if info.get("attendees") or _MEETING_WORDS.search(task.get("text") or ""):
        return MEETING
    return TASK


# ---------------------------------------------------------------------------
# Meeting notes and emails
# ---------------------------------------------------------------------------

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in _STOP}


def notes_context(title: str, names: list[str], root: Path | None = None) -> list[dict[str, Any]]:
    """The meeting notes that look like this meeting's, newest first."""
    from . import dashboard as dash

    root = root or dash._vault_root()
    folder = root / NOTES_FOLDER if root else None
    if not folder or not folder.is_dir():
        return []
    want = _words(title)
    people = [n.strip() for n in names if n and len(n.strip()) >= 3]
    scored = []
    for md in folder.rglob("*.md"):
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            continue
        name_hits = len(want & _words(md.stem))
        body_hits = len(want & _words(text[:6000]))
        people_hits = sum(1 for n in people if n.lower() in text.lower())
        score = 3 * name_hits + body_hits + 2 * people_hits
        if (want and name_hits >= max(1, min(2, len(want)))) or people_hits or body_hits >= max(2, len(want)):
            scored.append((score, md.stat().st_mtime, md, text))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = []
    for _, _, md, text in scored[:MAX_NOTES]:
        rel = md.relative_to(root).as_posix()
        out.append({"text": text.strip()[:1500], "file": rel, "path": rel, "collection": "obsidian_vault",
                    "source": f"Meeting note: {md.stem}"})
    return out


def email_context(title: str, emails: list[str]) -> list[dict[str, Any]]:
    """Synced Gmail items from or to the attendees, or on the same subject."""
    try:
        from . import records

        items = records.list_items(kind="email", limit=600)
    except Exception as exc:  # noqa: BLE001
        logger.info("meeting prep: no email records: %s", exc)
        return []
    people = {e for e in emails if e}
    want = _words(title)
    hits = []
    for it in items:
        meta = it.get("meta") or {}
        if meta.get("bulk"):
            continue
        addrs = {(p.get("email") or "").lower() for p in it.get("people") or []} | {(it.get("sender") or "").lower()}
        subj = _words(it.get("title") or "")
        if (people & addrs) or (want and len(want & subj) >= max(1, min(2, len(want)))):
            hits.append(it)
        if len(hits) >= MAX_EMAILS:
            break                                    # list_items is newest first
    out = []
    for it in hits:
        when = (it.get("start_at") or "")[:10]
        body = (it.get("body") or (it.get("meta") or {}).get("snippet") or "").strip()
        out.append({"text": f"Subject: {it.get('title')}\nFrom: {it.get('sender')}\nDate: {when}\n\n{body[:1200]}",
                    "data_class": it.get("data_class") or "personal", "origin": "gmail",
                    "url": it.get("url") or "", "source": f"Email: {it.get('title')} ({when})"})
    return out


def context_for(task: dict[str, Any], info: dict[str, Any]) -> list[dict[str, Any]]:
    names = [a.get("name") or "" for a in info.get("attendees") or []]
    emails = [a.get("email") or "" for a in info.get("attendees") or []] + [info.get("organizer") or ""]
    title = task.get("text") or ""
    return notes_context(title, names) + email_context(title, emails)


# ---------------------------------------------------------------------------
# What to ask for
# ---------------------------------------------------------------------------

def request_for(task: dict[str, Any], info: dict[str, Any], kind: str, found: list[dict[str, Any]]) -> str:
    at = " ".join(x for x in (task.get("date") or "", task.get("time") or "") if x)
    where = f", {task['location']}" if task.get("location") else ""
    who = ", ".join((a.get("name") or a.get("email")) for a in (info.get("attendees") or [])[:12])
    org = "an OES (Swinburne Online) meeting" if kind == OES else "a meeting"
    n_notes = sum(1 for c in found if c.get("file"))
    n_mail = len(found) - n_notes
    have = (f"The retrieved context includes {n_notes} of Aaron's meeting notes and {n_mail} of his emails "
            "that look related; use them first and say which one each point comes from."
            if found else "No related meeting notes or emails were found; say so in one line under the title.")
    return (
        f"This is {org} on Aaron's calendar{(' for ' + at) if at else ''}{where}:\n\n  {task['text']}\n\n"
        + (f"People on the invite: {who}.\n\n" if who else "")
        + have + "\n\n"
        "Write a short meeting prep note Aaron can read in two minutes, with:\n"
        "## Purpose: what this meeting is for, in one or two sentences.\n"
        "## Last time: what was said or agreed at earlier meetings, from the meeting notes.\n"
        "## Open threads: actions still open and anything waiting on someone, from the notes and emails.\n"
        "## Talking points: three to five, most important first.\n"
        "## Questions to ask\n"
        "## After the meeting: likely follow-ups.\n"
        "Leave out a section that has nothing in it. Mark anything you cannot confirm as [To confirm: ...]. "
        "It is a draft only: nothing is sent or booked."
    )
