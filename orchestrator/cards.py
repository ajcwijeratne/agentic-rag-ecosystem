"""Person and project cards (plan Phase C, second brain).

A card gathers everything Apex knows about one person or one project on a
single page: for a person, the meetings they were in, what Aaron owes them
and they owe Aaron, decisions they were part of, and facts Aaron has told
Apex about them; for a project, its plans, open tasks, commitments and facts.

Cards are built fresh from the records store and project memory, never stored
as a second copy of the truth. Knowledge only: agent claims and forgotten
facts never appear, because the facts come from operating.list_project_memory.
Each card carries the data classes of what it used, so the Guard can keep a
work-only card on the local model.

Written to the vault as read-only notes under 13_Command Centre/Cards/ once a
day (write_cards_to_vault), and read aloud by voice ("tell me about ...").
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from common.rbac import require_role

from . import operating, records

logger = logging.getLogger(__name__)
router = APIRouter()

VAULT_DIR = "13_Command Centre/Cards"
MIN_CONTACTS_FOR_NOTE = 2
MAX_PER_SECTION = 8

_HEADER = ("> Read-only card, written by Apex from your records and memory. "
           "It is replaced every day; changes made here are lost.\n\n")


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _.-]+", "", text or "").strip().replace("  ", " ")[:80] or "card"


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", (text or "").lower())) - operating._STOP_TERMS


def _tokens(text: str) -> set[str]:
    """Name tokens. One-letter tokens count: "Person A" and "Person B" differ only by one."""
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _classes(rows: list[dict]) -> list[str]:
    return sorted({r.get("data_class") for r in rows if r.get("data_class")})


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------

def find_person(query: str) -> dict | None:
    """The person record that best matches a name or an email address."""
    q = (query or "").strip().lower()
    if not q:
        return None
    people = records.list_records(kind="person", limit=1000)
    for p in people:
        if q == (p.get("counterparty") or "").lower():
            return p
    want = _tokens(q)
    best, best_score = None, 0.0
    for p in people:
        have = _tokens(p.get("title") or "") | _tokens((p.get("counterparty") or "").split("@")[0])
        if not have or not want:
            continue
        # Every word asked for must be in the name: "Person B" never finds "Person A".
        if not want <= have:
            continue
        score = len(want) / len(have)
        contacts = (p.get("meta") or {}).get("contacts", 0)
        if score > best_score or (score == best_score and best and contacts > (best.get("meta") or {}).get("contacts", 0)):
            best, best_score = p, score
    return best


def person_card(query: str) -> dict[str, Any] | None:
    person = find_person(query)
    if person is None:
        return None
    name, email = person.get("title") or "", (person.get("counterparty") or "").lower()
    name_tokens = _tokens(name)
    meta = person.get("meta") or {}

    def about(r: dict) -> bool:
        who = (r.get("counterparty") or "").lower()
        return bool(who) and (who == email or (bool(name_tokens) and name_tokens <= _tokens(who)))

    commitments = [r for r in records.list_records(kind="commitment", limit=1000) if about(r)]
    decisions = [r for r in records.list_records(kind="decision", limit=500) if about(r)]
    meetings = [r for r in records.list_records(kind="meeting", limit=1000)
                if r.get("status") != "cancelled"
                and name and name in ((r.get("meta") or {}).get("attendees") or [])]
    facts = [f for f in operating.find_project_memory(name, limit=10) if f["score"] >= 0.5]

    owed_by_me = [r for r in commitments if r.get("owner") != "other" and r.get("status") == "open"]
    owed_to_me = [r for r in commitments if r.get("owner") == "other" and r.get("status") == "open"]
    return {
        "kind": "person", "name": name, "email": email,
        "contacts": int(meta.get("contacts", 0)), "last_contact": meta.get("last_contact"),
        "aaron_owes": owed_by_me[:MAX_PER_SECTION], "owes_aaron": owed_to_me[:MAX_PER_SECTION],
        "decisions": decisions[:MAX_PER_SECTION], "meetings": meetings[:MAX_PER_SECTION],
        "facts": [f["content"] for f in facts[:MAX_PER_SECTION]],
        "data_classes": _classes([person, *commitments, *decisions, *meetings]),
    }


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

def project_names() -> list[str]:
    names = {p.get("project") for p in operating.list_plans(limit=500) if p.get("project")}
    names |= {m.get("project") for m in operating.list_project_memory(limit=1000) if m.get("project")}
    names.discard("general")
    return sorted(n for n in names if n)


def find_project(query: str) -> str | None:
    q = (query or "").strip().lower()
    names = project_names()
    for n in names:
        if n.lower() == q:
            return n
    want = _words(q)
    best, best_score = None, 0.0
    for n in names:
        have = _words(n)
        if have and want:
            score = len(want & have) / len(want)
            if score > best_score:
                best, best_score = n, score
    return best if best_score >= 0.5 else None


def project_card(query: str) -> dict[str, Any] | None:
    project = find_project(query)
    if project is None:
        return None
    plans = operating.list_plans(project=project, limit=50)
    open_tasks = [t for t in operating.list_tasks(project=project, limit=200)
                  if t.get("status") in operating._OPEN_TASK_STATUSES]
    words = _words(project)
    commitments = [r for r in records.list_records(kind="commitment", status="open", limit=1000)
                   if words and words <= _words(f"{r.get('title')} {r.get('detail')}")]
    meetings = [r for r in records.list_records(kind="meeting", limit=1000)
                if r.get("status") != "cancelled" and words and words <= _words(r.get("title") or "")]
    facts = operating.list_project_memory(project=project, limit=MAX_PER_SECTION)
    return {
        "kind": "project", "name": project,
        "plans": [{"title": p["title"], "status": p["status"], "goal": p.get("goal")} for p in plans[:MAX_PER_SECTION]],
        "open_tasks": [{"title": t["title"], "status": t["status"], "due": t.get("due")}
                       for t in open_tasks[:MAX_PER_SECTION]],
        "commitments": commitments[:MAX_PER_SECTION], "meetings": meetings[:MAX_PER_SECTION],
        "facts": [f["content"] for f in facts],
        "data_classes": _classes([*commitments, *meetings]),
    }


def card(query: str) -> dict[str, Any] | None:
    """A person card if the words name a person, else a project card."""
    return person_card(query) or project_card(query)


# ---------------------------------------------------------------------------
# Rendering: markdown for the vault, plain sentences for voice
# ---------------------------------------------------------------------------

def _line(r: dict) -> str:
    return records.describe(r)


def to_markdown(c: dict[str, Any]) -> str:
    out = [f"# {c['name']}", ""]
    if c["kind"] == "person":
        bits = [c["email"]] if c.get("email") else []
        if c.get("last_contact"):
            bits.append(f"last in touch {records.say_date(c['last_contact'], with_time=False)}")
        if c.get("contacts"):
            bits.append(f"{c['contacts']} contacts")
        out += [" · ".join(bits), ""] if bits else []
        sections = [("Aaron owes", [_line(r) for r in c["aaron_owes"]]),
                    ("Owes Aaron", [_line(r) for r in c["owes_aaron"]]),
                    ("Meetings", [_line(r) for r in c["meetings"]]),
                    ("Decisions", [_line(r) for r in c["decisions"]]),
                    ("What Aaron has told Apex", c["facts"])]
    else:
        sections = [("Plans", [f"{p['title']} ({p['status']})" + (f": {p['goal']}" if p.get("goal") else "")
                               for p in c["plans"]]),
                    ("Open tasks", [t["title"] + (f" (due {t['due']})" if t.get("due") else "") for t in c["open_tasks"]]),
                    ("Commitments", [_line(r) for r in c["commitments"]]),
                    ("Meetings", [_line(r) for r in c["meetings"]]),
                    ("What Aaron has told Apex", c["facts"])]
    for title, lines in sections:
        if lines:
            out += [f"## {title}", *[f"- {x}" for x in lines], ""]
    if len(out) <= 2:
        out.append("Nothing recorded yet.")
    return "\n".join(out).rstrip() + "\n"


def to_speech(c: dict[str, Any], max_items: int = 3) -> str:
    """A few plain sentences, fit to be read aloud."""
    def some(lines: list[str]) -> str:
        shown = lines[:max_items]
        extra = len(lines) - len(shown)
        return "; ".join(shown) + (f"; and {extra} more" if extra > 0 else "")

    parts = []
    if c["kind"] == "person":
        head = c["name"]
        if c.get("last_contact"):
            head += f", last in touch {records.say_date(c['last_contact'], with_time=False)}"
        parts.append(head + ".")
        if c["aaron_owes"]:
            parts.append("You owe them: " + some([r["title"] for r in c["aaron_owes"]]) + ".")
        if c["owes_aaron"]:
            parts.append("They owe you: " + some([r["title"] for r in c["owes_aaron"]]) + ".")
        if c["meetings"]:
            parts.append("Meetings: " + some([f"{r['title']}, {records.say_date(r.get('start_at'))}" for r in c["meetings"]]) + ".")
        if c["facts"]:
            parts.append("You've told me: " + some(c["facts"]) + ".")
    else:
        parts.append(c["name"] + ".")
        if c["plans"]:
            parts.append("Plans: " + some([p["title"] for p in c["plans"]]) + ".")
        if c["open_tasks"]:
            parts.append("Open tasks: " + some([t["title"] for t in c["open_tasks"]]) + ".")
        if c["commitments"]:
            parts.append("Commitments: " + some([r["title"] for r in c["commitments"]]) + ".")
        if c["facts"]:
            parts.append("You've told me: " + some(c["facts"]) + ".")
    if len(parts) == 1:
        parts.append("I have nothing else recorded.")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Vault copy (daily, read-only)
# ---------------------------------------------------------------------------

def write_cards_to_vault(root: Path | None = None) -> dict[str, int]:
    """Write a note per person seen often enough or owed something, and one per
    project. Notes for people no longer qualifying are left; stale ones are
    simply replaced when the person qualifies again. Never raises."""
    out = {"people": 0, "projects": 0}
    try:
        if root is None:
            from .dashboard import _vault_root
            root = _vault_root()
        if not root or not Path(root).is_dir():
            return out
        base = Path(root) / VAULT_DIR
        for p in records.list_records(kind="person", limit=1000):
            c = person_card(p.get("counterparty") or p.get("title") or "")
            if not c or (c["contacts"] < MIN_CONTACTS_FOR_NOTE and not (c["aaron_owes"] or c["owes_aaron"])):
                continue
            out["people"] += _write(base / "People" / f"{_slug(c['name'])}.md", to_markdown(c))
        for name in project_names():
            c = project_card(name)
            if c:
                out["projects"] += _write(base / "Projects" / f"{_slug(c['name'])}.md", to_markdown(c))
    except Exception as exc:  # noqa: BLE001
        logger.warning("card vault copy failed: %s", exc)
    return out


def _write(path: Path, body: str) -> int:
    text = _HEADER + body
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return 0
    path.write_text(text, encoding="utf-8")
    return 1


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@router.get("/cards", dependencies=[Depends(require_role("operator"))])
def get_card(q: str) -> dict[str, Any]:
    c = card(q)
    if c is None:
        raise HTTPException(status_code=404, detail="No person or project matches that.")
    return {**c, "markdown": to_markdown(c)}
