"""Today feed, Daily Planner schedule, and Productivity cockpit routes & helpers."""

from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from common.security import audit_log, backup_file, require_admin
from .vault import CC_FOLDER, SEED_PRODUCTIVITY, _dash, _parse_frontmatter

router = APIRouter(tags=["dashboard"])

DAILY_FOLDER = "01_Cadence/Daily"
OKR_FOLDER = "01_Cadence/Yearly"
PROJECTS_FOLDER = "02_Projects"
WEEKLY_FOLDER = "01_Cadence/Weekly"
THINKING_FOLDER = "05_Knowledge"

PROD_EXCLUDE_DIRS = {
    "00_System",
    "07_Command_Centre",
    "Graphs & Visualisations",
    ".obsidian",
    ".trash",
}

_PRIORITY = {
    "🔺": ("Highest", 5),
    "⏫": ("High", 4),
    "🔼": ("Medium", 3),
    "🔽": ("Low", 2),
    "⏬": ("Lowest", 1),
}
_TASK_DATE_RE = re.compile(r"([🛫⏳🗓️📅]?)\s*:?[\s(]*(\d{4}-\d{2}-\d{2})[\s)]*")
_OPEN_TASK_RE = re.compile(r"^\s*[-*]\s+\[ \]\s+(.*\S)\s*$")
_CHECKBOX_RE = re.compile(r"^\s*[-*]\s+\[( |x|X)\]")
_DONE_RE = re.compile(r"^\s*[-*]\s+\[(x|X)\]")
_STRIP_RE = re.compile(r"[🛫⏳🗓️📅✅➕🔁⏫🔼🔽🔺⏬]")
_DAILY_NAME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")

WIP_LIMIT = int(os.getenv("PROD_WIP_LIMIT", "3"))
GOAL_TAGS = [("OES", "#1f4d3f"), ("Product", "#c28f1e"), ("Profile", "#3f6f8f")]
_DONE_DATE_RE = re.compile(r"✅\s*(\d{4}-\d{2}-\d{2})")

_CAP_PRIO_NUM = {"1": "\U0001F53A", "2": "⏫", "3": "\U0001F53C", "4": "\U0001F53D", "5": "⏬"}
_CAP_PRIO_NAME = {
    "highest": "\U0001F53A",
    "high": "⏫",
    "medium": "\U0001F53C",
    "low": "\U0001F53D",
    "lowest": "⏬",
}
_WEEKDAYS = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}
PRIORITY_EMOJI = {
    "Highest": "🔺",
    "High": "⏫",
    "Medium": "🔼",
    "Low": "🔽",
    "Lowest": "⏬",
}

_SCHED_LINE = re.compile(
    r"^\s*(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?"
    r"(?:\s*[-–—]\s*\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?)?)"
    r"\s*(.*)$",
    re.I,
)
_SCHED_FIRST_TIME = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?", re.I)
_SCHED_24H = re.compile(r"(\d{1,2}):(\d{2})")

_TODAY_TTL = 50.0
_today_cache: dict[str, tuple[float, dict[str, Any]]] = {}

_DEEP_FIELDS = (
    ([os.getenv("PROD_DEEP_FIELD")] if os.getenv("PROD_DEEP_FIELD") else [])
    + ["deep_work", "deepwork", "deep_work_hours", "deep_hours", "deep"]
)
_MEET_FIELDS = (
    ([os.getenv("PROD_MEET_FIELD")] if os.getenv("PROD_MEET_FIELD") else [])
    + ["meetings", "meeting_hours", "meetings_hours", "meeting", "meets"]
)
_READING_PCT = re.compile(r"(\d{1,3})\s*%")

_STATUS_CLASS = {
    "not started": "st-mute",
    "planning": "st-mute",
    "scheduled": "st-mute",
    "in progress": "st-warn",
    "in delivery": "st-warn",
    "active": "st-warn",
    "stablising": "st-warn",
    "stabilising": "st-warn",
    "establishing the foundation": "st-warn",
    "done": "st-good",
    "complete": "st-good",
    "completed": "st-good",
    "reviewed": "st-good",
    "blocked": "st-fail",
    "at risk": "st-fail",
}


class CaptureIn(BaseModel):
    text: str
    type: str = "task"   # 'task' | 'capture'
    dry_run: bool = False


class TaskOpIn(BaseModel):
    path: str
    raw: str
    op: str
    value: str = ""
    dry_run: bool = False


def _today_date() -> date:
    return _dash().date.today()


def _to_date(s: str) -> date | None:
    try:
        return date.fromisoformat(s)
    except Exception:
        return None


def _task_priority(text: str) -> tuple[str, int]:
    best = ("", 0)
    for marker, (label, rank) in _PRIORITY.items():
        if marker in text and rank > best[1]:
            best = (label, rank)
    return best


def _task_dates(text: str) -> tuple[date | None, date | None]:
    due = sched = None
    for m in _TASK_DATE_RE.finditer(text):
        prefix, ds = m.group(1), m.group(2)
        d = _to_date(ds)
        if prefix in ("🛫", "⏳"):
            sched = d
        elif prefix in ("🗓️", "📅"):
            due = d
        elif due is None:
            due = d
    return due, sched


def _clean_task(text: str) -> str:
    t = _TASK_DATE_RE.sub("", text)
    t = _STRIP_RE.sub("", t)
    t = re.sub(r"#\w[\w/-]*", "", t)
    t = re.sub(r"\^[\w-]+$", "", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip(" -·")


def _count_tasks(text: str) -> tuple[int, int]:
    """(total, done) literal checkbox tasks in a note."""
    total = done = 0
    for line in text.splitlines():
        if _CHECKBOX_RE.match(line):
            total += 1
            if _DONE_RE.match(line):
                done += 1
    return total, done


def _collect_tasks() -> dict[str, list] | None:
    root = _dash()._vault_root()
    if not root or not root.is_dir():
        return None
    today = _today_date()
    end7 = today + timedelta(days=7)
    overdue, due_today, priority, week = [], [], [], []
    for md in root.rglob("*.md"):
        rel = md.relative_to(root).parts
        if rel and rel[0] in PROD_EXCLUDE_DIRS:
            continue
        try:
            text = md.read_text(encoding="utf-8")
        except Exception:
            continue
        for line in text.splitlines():
            m = _OPEN_TASK_RE.match(line)
            if not m:
                continue
            raw = m.group(1)
            if "🔁" in raw or "daily" in raw.lower():
                continue
            due, _sched = _task_dates(raw)
            plabel, prank = _task_priority(raw)
            item = {
                "text": _clean_task(raw) or raw.strip(),
                "src": md.stem,
                "due": due.isoformat() if due else None,
                "prio": plabel,
                "path": md.relative_to(root).as_posix(),
                "raw": line,
                "_rank": prank,
                "_due": due,
            }
            if due and due < today:
                overdue.append(item)
            elif due and due == today:
                due_today.append(item)
            elif prank:
                priority.append(item)
            elif due and today < due <= end7:
                week.append(item)

    def _fin(rows, key):
        rows.sort(key=key)
        for r in rows:
            r.pop("_rank", None)
            r.pop("_due", None)
        return rows[:40]

    far = date.max
    return {
        "overdue": _fin(overdue, lambda r: r["_due"] or far),
        "today": _fin(due_today, lambda r: -r["_rank"]),
        "priority": _fin(priority, lambda r: (-r["_rank"], r["_due"] or far)),
        "week": _fin(week, lambda r: r["_due"] or far),
    }


def _task_goal(text: str) -> str | None:
    low = text.lower()
    for tag, _c in GOAL_TAGS:
        if re.search(r"(?:^|\s)#" + re.escape(tag.lower()) + r"\b", low):
            return tag
    return None


def _prod_extras() -> dict[str, Any] | None:
    root = _dash()._vault_root()
    if not root or not root.is_dir():
        return None
    today = _today_date()
    wk_ago = today - timedelta(days=7)
    wip = 0
    goal_counts = {g: 0 for g, _ in GOAL_TAGS}
    untagged = 0
    closed: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    attention: list[dict[str, Any]] = []
    for md in root.rglob("*.md"):
        rel = md.relative_to(root).parts
        if rel and rel[0] in PROD_EXCLUDE_DIRS:
            continue
        try:
            text = md.read_text(encoding="utf-8")
        except Exception:
            continue
        for line in text.splitlines():
            if _DONE_RE.match(line):
                dm = _DONE_DATE_RE.search(line)
                if dm:
                    dd = _to_date(dm.group(1))
                    if dd and wk_ago <= dd <= today:
                        closed.append({
                            "text": _clean_task(line) or line.strip(),
                            "src": md.stem,
                            "done": dd.isoformat(),
                            "path": md.relative_to(root).as_posix(),
                            "raw": line,
                            "_d": dd,
                        })
                continue
            m = _OPEN_TASK_RE.match(line)
            if not m:
                continue
            raw = m.group(1)
            if "\U0001F501" in raw or "daily" in raw.lower():
                continue
            due, sched = _task_dates(raw)
            plabel, prank = _task_priority(raw)
            g = _task_goal(raw)
            if g:
                goal_counts[g] += 1
            else:
                untagged += 1
            if prank >= 4:
                wip += 1
            text_clean = _clean_task(raw) or raw.strip()
            if (sched and sched < today) or re.search(r"(?:^|\s)#waiting\b", raw.lower()):
                age = (today - sched).days if sched else None
                waiting.append({
                    "text": text_clean,
                    "src": md.stem,
                    "sub": (f"started {age}d ago" if age is not None else "waiting"),
                    "path": md.relative_to(root).as_posix(),
                    "raw": line,
                    "_age": age if age is not None else 0,
                })
            if due and due < today:
                attention.append({
                    "text": text_clean,
                    "src": md.stem,
                    "sub": f"overdue {(today - due).days}d",
                    "path": md.relative_to(root).as_posix(),
                    "raw": line,
                    "_w": (today - due).days,
                })
            elif prank >= 4 and not due:
                attention.append({
                    "text": text_clean,
                    "src": md.stem,
                    "sub": f"{plabel} priority, no date",
                    "path": md.relative_to(root).as_posix(),
                    "raw": line,
                    "_w": 0,
                })

    closed.sort(key=lambda r: r.get("_d") or date.min, reverse=True)
    waiting.sort(key=lambda r: r.get("_age", 0), reverse=True)
    attention.sort(key=lambda r: r.get("_w", 0), reverse=True)
    for r in closed:
        r.pop("_d", None)
    for r in waiting:
        r.pop("_age", None)
    for r in attention:
        r.pop("_w", None)

    goals = [{"tag": g, "count": goal_counts[g], "color": c} for g, c in GOAL_TAGS]
    return {
        "wip": {"count": wip, "limit": WIP_LIMIT, "over": wip > WIP_LIMIT},
        "goals": {"items": goals, "untagged": untagged, "total": sum(goal_counts.values())},
        "review": {"closed": closed[:30], "waiting": waiting[:30], "attention": attention[:30]},
    }


def _collect_productivity():
    """One pass over the vault -> buckets, inbox, WIP, goals, review, counts."""
    root = _dash()._vault_root()
    if not root or not root.is_dir():
        return None
    today = _today_date()
    end7 = today + timedelta(days=7)
    wk_ago = today - timedelta(days=7)
    wk_ago2 = today - timedelta(days=14)
    overdue, due_today, priority, week, inbox = [], [], [], [], []
    wip_started = 0
    wip_flagged = 0
    goal_counts = {g: 0 for g, _ in GOAL_TAGS}
    goal_weight = {g: 0 for g, _ in GOAL_TAGS}
    untagged = 0
    closed, waiting, attention = [], [], []
    closed_prev = 0
    total_open = 0
    for md in root.rglob("*.md"):
        rel = md.relative_to(root).parts
        if rel and rel[0] in PROD_EXCLUDE_DIRS:
            continue
        try:
            text = md.read_text(encoding="utf-8")
        except Exception:
            continue
        relpath = md.relative_to(root).as_posix()
        for line in text.splitlines():
            if _DONE_RE.match(line):
                dm = _DONE_DATE_RE.search(line)
                if dm:
                    cd = _to_date(dm.group(1))
                    if cd and wk_ago <= cd <= today:
                        closed.append({
                            "text": _clean_task(line) or line.strip(),
                            "src": md.stem,
                            "done": cd.isoformat(),
                            "path": relpath,
                            "raw": line,
                            "_d": cd,
                        })
                    elif cd and wk_ago2 <= cd < wk_ago:
                        closed_prev += 1
                continue
            m = _OPEN_TASK_RE.match(line)
            if not m:
                continue
            raw = m.group(1)
            if "\U0001F501" in raw or "daily" in raw.lower():
                continue
            total_open += 1
            due, sched = _task_dates(raw)
            plabel, prank = _task_priority(raw)
            g = _task_goal(raw)
            started = bool(
                (sched and sched <= today) or re.search(r"(?:^|\s)#doing\b", raw.lower())
            )
            if g:
                goal_counts[g] += 1
                goal_weight[g] += prank or 1
            else:
                untagged += 1
            if prank >= 4:
                wip_flagged += 1
            if started:
                wip_started += 1
            base = {
                "text": _clean_task(raw) or raw.strip(),
                "src": md.stem,
                "due": due.isoformat() if due else None,
                "prio": plabel,
                "path": relpath,
                "raw": line,
            }
            eff = due or sched
            if due and due < today:
                overdue.append({**base, "_k": due})
            elif eff and eff == today:
                due_today.append({**base, "_k": -prank})
            elif prank:
                priority.append({**base, "_k": (-prank, due or date.max)})
            elif eff and today < eff <= end7:
                week.append({**base, "_k": eff})
            elif not due and not sched and not prank:
                inbox.append(dict(base))
            if (sched and sched < today) or re.search(r"(?:^|\s)#waiting\b", raw.lower()):
                age = (today - sched).days if sched else None
                waiting.append({
                    **base,
                    "sub": (f"started {age}d ago" if age is not None else "waiting"),
                    "_age": age if age is not None else 0,
                })
            if due and due < today:
                attention.append({
                    **base,
                    "sub": f"overdue {(today - due).days}d",
                    "_w": (today - due).days,
                })
            elif prank >= 4 and not due:
                attention.append({
                    **base,
                    "sub": f"{plabel} priority, no date",
                    "_w": 0,
                })

    def _fin(rows, key, n=40):
        rows.sort(key=key)
        for r in rows:
            for kk in ("_k", "_age", "_w", "_d"):
                r.pop(kk, None)
        return rows[:n]

    tasks = {
        "overdue": _fin(overdue, lambda r: r["_k"]),
        "today": _fin(due_today, lambda r: r["_k"]),
        "priority": _fin(priority, lambda r: r["_k"]),
        "week": _fin(week, lambda r: r["_k"]),
    }
    closed.sort(key=lambda r: r.get("_d") or date.min, reverse=True)
    waiting.sort(key=lambda r: r.get("_age", 0), reverse=True)
    attention.sort(key=lambda r: r.get("_w", 0), reverse=True)
    for r in closed:
        r.pop("_d", None)
    for r in waiting:
        r.pop("_age", None)
    for r in attention:
        r.pop("_w", None)
    goals = [
        {"tag": g, "count": goal_counts[g], "weight": goal_weight[g], "color": c}
        for g, c in GOAL_TAGS
    ]
    surfaced = sum(len(v) for v in tasks.values())
    return {
        "tasks": tasks,
        "inbox": inbox[:50],
        "counts": {"open": total_open, "surfaced": surfaced, "inbox": len(inbox)},
        "wip": {
            "count": wip_started,
            "limit": WIP_LIMIT,
            "over": wip_started > WIP_LIMIT,
            "flagged": wip_flagged,
        },
        "goals": {"items": goals, "untagged": untagged, "total": sum(goal_counts.values())},
        "review": {
            "closed": closed[:30],
            "waiting": waiting[:30],
            "attention": attention[:30],
            "momentum": {"this": len(closed), "prev": closed_prev},
        },
        "vault": root.name,
    }


def _next_weekday(wd: int) -> date:
    today = _today_date()
    ahead = (wd - today.weekday()) % 7
    if ahead == 0:
        ahead = 7
    return today + timedelta(days=ahead)


def _parse_capture(text: str) -> str:
    """Turn inline modifiers into Tasks-plugin grammar."""
    prio = None
    due = None
    keep = []
    today = _today_date()
    for w in text.split():
        lw = w.lower()
        mp = re.fullmatch(r"!(p?[1-5]|highest|high|medium|low|lowest)", lw)
        if mp:
            tok = mp.group(1).lstrip("p")
            prio = _CAP_PRIO_NUM.get(tok) or _CAP_PRIO_NAME.get(tok)
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
            due = w
            continue
        if lw in ("today", "tod"):
            due = today.isoformat()
            continue
        if lw in ("tomorrow", "tmr", "tom"):
            due = (today + timedelta(days=1)).isoformat()
            continue
        md2 = re.fullmatch(r"\+(\d+)d", lw)
        if md2:
            due = (today + timedelta(days=int(md2.group(1)))).isoformat()
            continue
        if lw in _WEEKDAYS:
            due = _next_weekday(_WEEKDAYS[lw]).isoformat()
            continue
        keep.append(w)
    clean = " ".join(keep).strip()
    suffix = ""
    if due:
        suffix += f" \U0001F4C5 {due}"
    if prio:
        suffix += f" {prio}"
    return (clean + suffix).strip()


def _rewrite_task_line(raw: str, op: str, value: str) -> str | None:
    """Apply one edit to a single Obsidian task line, preserving its grammar."""
    m = re.match(r"^(\s*[-*]\s+\[)([ xX])(\]\s?)(.*)$", raw)
    if not m:
        return None
    pre, box, _mid, body = m.group(1), m.group(2), m.group(3), m.group(4)
    today = _today_date().isoformat()

    def collapse(b: str) -> str:
        return re.sub(r"\s{2,}", " ", b).strip()

    if op == "toggle_done":
        if box == " ":
            box = "x"
            if not _DONE_DATE_RE.search(body):
                body = collapse(body) + f" ✅ {today}"
        else:
            box = " "
            body = collapse(_DONE_DATE_RE.sub("", body).replace("✅", ""))
    elif op == "set_priority":
        for em in _PRIORITY:
            body = body.replace(em, "")
        body = collapse(body)
        if value in PRIORITY_EMOJI:
            body = collapse(body + " " + PRIORITY_EMOJI[value])
    elif op == "set_due":
        body = collapse(re.sub(r"\s*[🗓️📅]\s*\d{4}-\d{2}-\d{2}", "", body))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
            body = collapse(body + f" 📅 {value}")
    elif op == "toggle_tag":
        if not re.fullmatch(r"[\w/-]+", value or ""):
            return None
        tag = "#" + value
        pat = r"(?<!\S)" + re.escape(tag) + r"(?![\w/-])"
        if re.search(pat, body, re.I):
            body = collapse(re.sub(pat, "", body, flags=re.I))
        else:
            body = collapse(body + " " + tag)
    elif op == "set_text":
        tokens: list[str] = []
        for mm in re.finditer(r"[🛫⏳🗓️📅✅]\s*\d{4}-\d{2}-\d{2}", body):
            tokens.append(re.sub(r"\s+", " ", mm.group(0)))
        for em in _PRIORITY:
            if em in body:
                tokens.append(em)
        tokens += re.findall(r"(?<!\S)#[\w/-]+", body)
        bid = re.search(r"\^[\w-]+$", body.strip())
        newbody = (value or "").strip()
        if tokens:
            newbody += " " + " ".join(tokens)
        if bid:
            newbody += " " + bid.group(0)
        body = collapse(newbody)
    else:
        return None

    return f"{pre}{box}] {body}".rstrip()


def _daily_frontmatter(text: str) -> dict[str, Any]:
    """Frontmatter reader that also grabs the first item of a YAML list value."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out: dict[str, Any] = {}
    cur: str | None = None
    for line in text[3:end].splitlines():
        if not line.strip():
            continue
        if re.match(r"^\s*-\s", line) and cur is not None:
            if cur not in out:
                out[cur] = line.strip()[1:].strip().strip('"')
            continue
        if ":" in line and not line.lstrip().startswith("#"):
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip().strip('"')
            if v:
                out[k] = v
                cur = None
            else:
                cur = k
    return out


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "").replace("$", ""))
    except Exception:
        return None


def _daily_records() -> list[dict[str, Any]]:
    root = _dash()._vault_root()
    recs: list[dict[str, Any]] = []
    if not root:
        return recs
    base = root / DAILY_FOLDER
    if not base.is_dir():
        return recs
    for md in base.rglob("*.md"):
        m = _DAILY_NAME_RE.search(md.stem)
        if not m:
            continue
        d = _to_date(m.group(1))
        if not d:
            continue
        try:
            fm = _daily_frontmatter(md.read_text(encoding="utf-8"))
        except Exception:
            continue
        fm["_date"] = d
        recs.append(fm)
    recs.sort(key=lambda r: r["_date"])
    return recs


def _sched_minutes(timestr: str) -> int | None:
    """Minutes-since-midnight for the first time token in a schedule line."""
    m = _SCHED_FIRST_TIME.search(timestr)
    if m:
        h = int(m.group(1)) % 12
        if m.group(3).lower() == "p":
            h += 12
        return h * 60 + int(m.group(2) or 0)
    m = _SCHED_24H.search(timestr)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return h * 60 + mi
    m = re.match(r"^\s*(\d{1,2})\s*$", timestr)
    if m:
        return int(m.group(1)) * 60
    return None


def _latest_daily_note(on_or_before: date) -> tuple[date, Path] | None:
    """The most recent dated note in 01_Cadence/Daily on or before the given day."""
    root = _dash()._vault_root()
    if not root:
        return None
    base = root / DAILY_FOLDER
    if not base.is_dir():
        return None
    chosen: tuple[date, Path] | None = None
    for md in base.rglob("*.md"):
        m = _DAILY_NAME_RE.search(md.stem)
        if not m:
            continue
        d = _to_date(m.group(1))
        if not d or d > on_or_before:
            continue
        if chosen is None or d > chosen[0]:
            chosen = (d, md)
    return chosen


def _schedule_items(text: str, flag_now: bool) -> list[dict[str, Any]]:
    """Timed bullets under the first 'Schedule' heading of a daily note."""
    body: list[str] = []
    in_section = False
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            head = line.lstrip("#").strip().lower()
            if not in_section and head.startswith("schedule"):
                in_section = True
                continue
            if in_section:
                break
        elif in_section:
            body.append(line)

    items: list[dict[str, Any]] = []
    for raw in body:
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\[[ xX]\]\s+", "", line)
        line = line.replace("**", "").replace("`", "").strip()
        m = _SCHED_LINE.match(line)
        if not m:
            continue
        timestr = re.sub(r"\s+", " ", m.group(1)).strip()
        rest = m.group(2).strip().lstrip(":-–—·| ").strip()
        if not rest:
            continue
        title, meta = rest, ""
        for sep in (" — ", " – ", " · ", " | "):
            if sep in rest:
                title, meta = rest.split(sep, 1)
                break
        else:
            paren = re.search(r"\s*\(([^)]+)\)\s*$", rest)
            if paren:
                title, meta = rest[: paren.start()].strip(), paren.group(1).strip()
            elif " - " in rest:
                title, meta = rest.split(" - ", 1)
        items.append({
            "time": timestr,
            "title": title.strip(),
            "meta": meta.strip(),
            "_min": _sched_minutes(timestr),
            "now": False,
        })

    if flag_now:
        now_min = datetime.now().hour * 60 + datetime.now().minute
        cur = None
        for i, it in enumerate(items):
            if it["_min"] is not None and it["_min"] <= now_min:
                cur = i
        if cur is not None:
            items[cur]["now"] = True
    for it in items:
        it["start_min"] = it.pop("_min", None)
    return items


def _daily_schedule() -> list[dict[str, Any]]:
    today = _today_date()
    chosen = _latest_daily_note(today)
    if chosen is None:
        return []
    note_date, note_path = chosen
    try:
        text = note_path.read_text(encoding="utf-8")
    except Exception:
        return []
    items = _schedule_items(text, flag_now=note_date == today)
    for it in items:
        it.pop("start_min", None)
    return items


def _read_daily_planner() -> list[dict[str, Any]]:
    """Alias for reading today's Daily Planner schedule blocks."""
    return _daily_schedule()


def _today_invalidate() -> None:
    _today_cache.clear()


def _today_vault(today: date | None = None) -> dict[str, Any]:
    today = today or _today_date()
    empty = {
        "vault": False,
        "date": today.isoformat(),
        "note": None,
        "schedule": [],
        "tasks": [],
        "week": [],
        "counts": {"today": 0, "carried": 0, "overdue": 0, "week": 0, "meeting": 0, "due": 0},
    }
    root = _dash()._vault_root()
    if not root or not root.is_dir():
        return empty
    end7 = today + timedelta(days=7)
    chosen = _latest_daily_note(today)
    note_path = chosen[1] if chosen and chosen[0] == today else None
    note_rel = note_path.relative_to(root).as_posix() if note_path else None
    schedule: list[dict[str, Any]] = []
    if note_path:
        try:
            schedule = _schedule_items(note_path.read_text(encoding="utf-8"), flag_now=True)
        except Exception:
            schedule = []
    due_today, carried, overdue, week = [], [], [], []
    for md in root.rglob("*.md"):
        rel = md.relative_to(root).parts
        if rel and rel[0] in PROD_EXCLUDE_DIRS:
            continue
        try:
            text = md.read_text(encoding="utf-8")
        except Exception:
            continue
        relpath = md.relative_to(root).as_posix()
        in_note = relpath == note_rel
        for line in text.splitlines():
            m = _OPEN_TASK_RE.match(line)
            if not m:
                continue
            raw = m.group(1)
            if "\U0001F501" in raw or "daily" in raw.lower():
                continue
            low = raw.lower()
            due, sched = _task_dates(raw)
            if "#wispr/backlog" in low and not due:
                continue
            meeting = "#wispr/mine" in low or "#wispr/check" in low
            plabel, prank = _task_priority(raw)
            origin = (
                "meeting"
                if meeting or relpath.startswith("03_Meetings/")
                else "daily"
                if relpath.startswith(DAILY_FOLDER + "/")
                else "vault"
            )
            row = {
                "text": _clean_task(raw) or raw.strip(),
                "src": md.stem,
                "path": relpath,
                "raw": line,
                "due": due.isoformat() if due else None,
                "sched": sched.isoformat() if sched else None,
                "prio": plabel,
                "origin": origin,
                "confirm": "#wispr/check" in low,
            }
            if due and due < today:
                overdue.append({**row, "when": "overdue", "_k": due})
            elif (
                due == today
                or (not due and sched == today)
                or (in_note and not due and not sched)
            ):
                due_today.append({**row, "when": "today", "_k": (-prank, row["text"].lower())})
            elif meeting and not due and sched and sched < today:
                carried.append({**row, "when": "carried", "_k": sched})
            elif (due and today < due <= end7) or (
                not due and sched and today < sched <= end7
            ):
                week.append({**row, "when": "week", "_k": due or sched})

    def _fin(
        rows: list[dict[str, Any]], reverse: bool = False, n: int = 40
    ) -> list[dict[str, Any]]:
        rows.sort(key=lambda r: r["_k"], reverse=reverse)
        for r in rows:
            r.pop("_k", None)
        return rows[:n]

    every = due_today + carried + overdue
    counts = {
        "today": len(due_today),
        "carried": len(carried),
        "overdue": len(overdue),
        "week": len(week),
        "meeting": sum(1 for r in every if r["origin"] == "meeting"),
        "due": sum(1 for r in every if r["origin"] != "meeting"),
    }
    return {
        "vault": True,
        "date": today.isoformat(),
        "note": note_rel,
        "schedule": schedule,
        "tasks": _fin(due_today) + _fin(carried, reverse=True) + _fin(overdue, reverse=True),
        "week": _fin(week),
        "counts": counts,
    }


def _field_hours(rec: dict[str, Any], fields: list[str]) -> float:
    for f in fields:
        v = _num(rec.get(f))
        if v is not None:
            return v
    return 0.0


def _time_tracked() -> dict[str, Any]:
    recs = _daily_records()
    by_date = {r["_date"]: r for r in recs}
    today = _today_date()
    monday = today - timedelta(days=today.weekday())
    labels = ["M", "T", "W", "T", "F"]
    days: list[dict[str, Any]] = []
    deep_total = meet_total = 0.0
    for i in range(5):
        rec = by_date.get(monday + timedelta(days=i), {})
        deep = _field_hours(rec, _DEEP_FIELDS)
        meet = _field_hours(rec, _MEET_FIELDS)
        deep_total += deep
        meet_total += meet
        days.append({"d": labels[i], "deep": round(deep, 1), "meet": round(meet, 1)})
    return {
        "days": days,
        "deepHours": round(deep_total, 1),
        "meetHours": round(meet_total, 1),
        "weekHours": round(deep_total + meet_total, 1),
    }


def _reading_note_path(root: Path) -> Path | None:
    env = os.getenv("PROD_READING_PATH")
    if env:
        p = root / env
        return p if p.is_file() else None
    default = root / CC_FOLDER / "Reading.md"
    if default.is_file():
        return default
    for md in sorted(root.rglob("Reading*.md")):
        return md
    return None


def _reading() -> list[dict[str, Any]]:
    root = _dash()._vault_root()
    if not root:
        return []
    path = _reading_note_path(root)
    if not path:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return []

    body: list[str] = []
    found = False
    in_section = False
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            head = line.lstrip("#").strip().lower()
            if head.startswith("reading"):
                found = True
                in_section = True
                body = []
                continue
            in_section = False
            continue
        if in_section:
            body.append(line)
    if not found:
        body = text.splitlines()

    items: list[dict[str, Any]] = []
    for raw in body:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        done = bool(re.match(r"^[-*+]\s+\[[xX]\]", line))
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\[[ xX]\]\s+", "", line)
        line = line.replace("**", "").replace("`", "").strip()
        if not line:
            continue
        pct: int | None = 100 if done else None
        mpct = _READING_PCT.search(line)
        if mpct:
            pct = max(0, min(100, int(mpct.group(1))))
            line = (line[: mpct.start()] + line[mpct.end() :]).strip()
        title, source = line, ""
        for sep in ("|", " — ", " – ", " :: ", " - "):
            if sep in line:
                parts = [p.strip() for p in line.split(sep)]
                title = parts[0]
                source = next((p for p in parts[1:] if p), "")
                break
        title = title.strip(" |:-–—").strip()
        source = source.strip(" |:-–—").strip()
        if not title:
            continue
        items.append({"title": title, "source": source, "pct": pct})
    return items


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "yes", "1", "✅")


def _metric_cards(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def last(field: str) -> float | None:
        for r in reversed(recs):
            v = _num(r.get(field))
            if v is not None:
                return v
        return None

    def spark(field: str, n: int = 14) -> list[float]:
        vals = [_num(r.get(field)) for r in recs if _num(r.get(field)) is not None]
        return vals[-n:]

    last7 = recs[-7:]

    def count7(field: str) -> int:
        return sum(1 for r in last7 if _truthy(r.get(field)))

    def avg7(field: str) -> float | None:
        vals = [_num(r.get(field)) for r in last7 if _num(r.get(field)) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    def sum_field(field: str, rows: list[dict]) -> float:
        return round(sum(_num(r.get(field)) or 0 for r in rows), 1)

    def band(v, good, warn, higher_good=True):
        if v is None:
            return "st-mute"
        if higher_good:
            return "st-good" if v >= good else "st-warn" if v >= warn else "st-fail"
        return "st-good" if v <= good else "st-warn" if v <= warn else "st-fail"

    weight = last("weight")
    protein = last("Protein_grams")
    sleep = avg7("sleep_hours")
    energy = last("Energy_score")
    workouts = count7("workout_done")
    alcfree = count7("Alcohol_free")
    strat = sum_field("strategy_hours", last7)
    rev = sum_field("consultancy_revenue", last7)

    return [
        {
            "key": "weight",
            "label": "Weight",
            "value": weight,
            "unit": "kg",
            "target": "Target 85kg",
            "st": band(weight, 87, 92, higher_good=False),
            "spark": spark("weight"),
        },
        {
            "key": "protein",
            "label": "Protein (latest)",
            "value": protein,
            "unit": "g",
            "target": "Target 180g",
            "st": band(protein, 180, 140),
            "spark": spark("Protein_grams"),
        },
        {
            "key": "workout",
            "label": "Workouts",
            "value": workouts,
            "unit": "/7d",
            "target": "Target 6/wk",
            "st": band(workouts, 6, 4),
            "spark": [],
        },
        {
            "key": "alcfree",
            "label": "Alcohol-free",
            "value": alcfree,
            "unit": "/7d",
            "target": "Target 4/wk",
            "st": band(alcfree, 4, 2),
            "spark": [],
        },
        {
            "key": "sleep",
            "label": "Sleep (avg)",
            "value": sleep,
            "unit": "h",
            "target": "Target 7.5h",
            "st": band(sleep, 7.5, 6.5),
            "spark": spark("sleep_hours"),
        },
        {
            "key": "energy",
            "label": "Energy (latest)",
            "value": energy,
            "unit": "/10",
            "target": "Daily check-in",
            "st": band(energy, 7, 4),
            "spark": spark("Energy_score"),
        },
        {
            "key": "strategy",
            "label": "Strategy hours",
            "value": strat or None,
            "unit": "h/7d",
            "target": "Strategy > ops",
            "st": "st-good" if strat else "st-mute",
            "spark": [],
        },
        {
            "key": "revenue",
            "label": "Consultancy",
            "value": rev or None,
            "unit": "$/7d",
            "target": "Passive-income goal",
            "st": "st-good" if rev else "st-mute",
            "spark": [],
        },
    ]


def _status_class(label: str) -> str:
    return _STATUS_CLASS.get((label or "").strip().lower(), "st-mute")


def _okr_domains() -> list[dict[str, Any]] | None:
    root = _dash()._vault_root()
    if not root:
        return None
    d = root / OKR_FOLDER
    if not d.is_dir():
        return None
    out = []
    for p in sorted(d.rglob("0*_*.md")):
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:
            continue
        fm = _parse_frontmatter(text)
        total, done = _count_tasks(text)
        out.append({
            "domain": re.sub(r"^\d+_", "", p.stem).replace("_", " "),
            "focus": fm.get("current_focus", "") or "",
            "status": fm.get("Goal_Status", "") or "",
            "st": _status_class(fm.get("Goal_Status", "")),
            "pct": round(done / total * 100) if total else 0,
            "done": done,
            "total": total,
        })
    return out or None


def _projects() -> list[dict[str, Any]] | None:
    root = _dash()._vault_root()
    if not root:
        return None
    d = root / PROJECTS_FOLDER
    if not d.is_dir():
        return None
    out = []
    for p in sorted(d.glob("*.md")):
        if "template" in p.stem.lower():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:
            continue
        fm = _parse_frontmatter(text)
        total, done = _count_tasks(text)
        status = fm.get("status") or fm.get("Status", "") or ""
        nxt = fm.get("next_action") or fm.get("next-step", "") or fm.get("current_focus", "") or ""
        if isinstance(nxt, str) and nxt.startswith("{{"):
            nxt = ""
        out.append({
            "title": p.stem,
            "status": status or "—",
            "st": _status_class(status),
            "next": nxt,
            "pct": round(done / total * 100) if total else 0,
        })
    return out or None


def _weekly() -> dict[str, Any] | None:
    root = _dash()._vault_root()
    if not root:
        return None
    d = root / WEEKLY_FOLDER
    if not d.is_dir():
        return None
    files = [f for f in d.rglob("*.md") if not f.stem.lower().startswith("untitled")]
    if not files:
        return None
    latest = max(files, key=lambda f: f.stat().st_mtime)
    try:
        text = latest.read_text(encoding="utf-8")
    except Exception:
        return None
    fm = _parse_frontmatter(text)
    focus: list[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "focus this week" in line.lower():
            for nxt in lines[i + 1 :]:
                s = nxt.strip()
                if s.startswith("- "):
                    item = s[2:].strip()
                    if item and item.lower() not in ("none currently", "none"):
                        focus.append(item)
                elif s.startswith("**") or s.startswith("#"):
                    break
            break
    return {
        "title": latest.stem,
        "focus": focus[:6],
        "revenue": fm.get("weekly_consultancy_revenue"),
        "passive": fm.get("weekly_passive_income"),
        "leads": fm.get("new_leads_qualified"),
        "energy": fm.get("Energy"),
    }


@router.get("/productivity/overview")
async def productivity_overview() -> dict[str, Any]:
    prod = _collect_productivity()
    if prod is None:
        return {**SEED_PRODUCTIVITY, "demo": True}
    recs = _daily_records()
    return {
        **prod,
        "metrics": _metric_cards(recs),
        "okrs": _okr_domains() or [],
        "projects": _projects() or [],
        "weekly": _weekly() or {},
        "schedule": _daily_schedule(),
        "timeTracked": _time_tracked(),
        "reading": _reading(),
    }


@router.get("/productivity/today")
async def productivity_today() -> dict[str, Any]:
    """Daily Planner schedule and vault tasks for the Today cards."""
    d = _dash()
    key = _today_date().isoformat()
    hit = _today_cache.get(key)
    if hit and time.monotonic() - hit[0] < _TODAY_TTL:
        return hit[1]
    val = await asyncio.to_thread(d._today_vault)
    _today_cache.clear()
    _today_cache[key] = (time.monotonic(), val)
    return val


@router.post("/productivity/capture", dependencies=[Depends(require_admin)])
async def productivity_capture(body: CaptureIn) -> dict[str, Any]:
    root = _dash()._vault_root()
    if not root or not root.is_dir():
        return {"ok": False, "error": "Vault not found"}
    text = (body.text or "").strip()
    if not text:
        return {"ok": False, "error": "Nothing to capture"}

    if body.type == "capture":
        folder = root / THINKING_FOLDER
        slug = re.sub(r"[^\w \-]", "", text)[:40].strip().replace(" ", "-") or "capture"
        today_s = _today_date().isoformat()
        fn = folder / f"{today_s}-{slug}.md"
        i = 1
        while fn.exists():
            fn = folder / f"{today_s}-{slug}-{i}.md"
            i += 1
        if body.dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "mode": "capture",
                "file": fn.name,
                "preview": f"# {text[:60]}\n\n{text}",
            }
        folder.mkdir(parents=True, exist_ok=True)
        fn.write_text(
            f"---\nType: Capture\nDate: {today_s}\nOwner: Aaron Wijeratne\n"
            f"Status: inbox\nSource: Command Centre\n---\n# {text[:60]}\n\n"
            f"## RAW THOUGHT\n{text}\n\n## WHY THIS MIGHT MATTER\n\n## NEXT STEP\n\n",
            encoding="utf-8",
        )
        _today_invalidate()
        getattr(_dash(), "audit_log", audit_log)(
            "vault.capture.create",
            {"path": fn.relative_to(root).as_posix(), "chars": len(text)},
        )
        return {"ok": True, "mode": "capture", "file": fn.name}

    today = _today_date()
    month_dir = root / DAILY_FOLDER / str(today.year) / today.strftime("%m-%B")
    note = month_dir / f"{today.strftime('%Y-%m-%d-%A')}.md"
    line = f"- [ ] {_parse_capture(text)}"
    heading = "## ⚡ Quick Capture"
    if body.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "mode": "task",
            "file": note.name,
            "preview": line,
        }
    if note.exists():
        _bf = getattr(_dash(), "backup_file", backup_file)
        backup = _bf(note)
        content = note.read_text(encoding="utf-8")
        if heading in content:
            content = content.replace(heading, f"{heading}\n{line}", 1)
        else:
            content = content.rstrip() + f"\n\n{heading}\n{line}\n"
        note.write_text(content, encoding="utf-8")
        getattr(_dash(), "audit_log", audit_log)(
            "vault.task.append",
            {"path": note.relative_to(root).as_posix(), "line": line, "backup": backup},
        )
    else:
        month_dir.mkdir(parents=True, exist_ok=True)
        note.write_text(
            f'---\ntags:\n  - "#daily"\nCreated: {datetime.now().isoformat(timespec="seconds")}\n---\n'
            f"# {note.stem}\n\n{heading}\n{line}\n",
            encoding="utf-8",
        )
        getattr(_dash(), "audit_log", audit_log)(
            "vault.task.append",
            {"path": note.relative_to(root).as_posix(), "line": line, "backup": None},
        )
    _today_invalidate()
    return {"ok": True, "mode": "task", "file": note.name}


@router.post("/productivity/task/update", dependencies=[Depends(require_admin)])
async def task_update(body: TaskOpIn) -> dict[str, Any]:
    """Edit a single task line in its source vault note. Located by exact line match."""
    root = _dash()._vault_root()
    if not root or not root.is_dir():
        return {"ok": False, "error": "Vault not found"}
    rel = (body.path or "").strip()
    if not rel:
        return {"ok": False, "error": "No path"}
    target = root / rel
    try:
        target.resolve().relative_to(root.resolve())
    except Exception:
        return {"ok": False, "error": "Path outside vault"}
    if not target.is_file():
        return {"ok": False, "error": "Note not found"}
    try:
        text = target.read_text(encoding="utf-8")
    except Exception as e:
        return {"ok": False, "error": f"Read failed: {e}"}
    lines = text.split("\n")
    idx = next((i for i, l in enumerate(lines) if l == body.raw), None)
    if idx is None:
        idx = next(
            (i for i, l in enumerate(lines) if l.strip() == (body.raw or "").strip()), None
        )
    if idx is None:
        return {"ok": False, "error": "Task not found; the note may have changed. Refresh."}
    before = lines[idx]
    if body.op == "delete":
        del lines[idx]
        new_raw = None
    else:
        nl = _rewrite_task_line(lines[idx], body.op, body.value or "")
        if nl is None:
            return {"ok": False, "error": "Unsupported edit"}
        lines[idx] = nl
        new_raw = nl
    if body.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "op": body.op,
            "before": before,
            "after": new_raw,
            "path": target.relative_to(root).as_posix(),
        }
    _bf = getattr(_dash(), "backup_file", backup_file)
    backup = _bf(target)
    try:
        target.write_text("\n".join(lines), encoding="utf-8")
    except Exception as e:
        return {"ok": False, "error": f"Write failed: {e}"}
    _today_invalidate()
    getattr(_dash(), "audit_log", audit_log)(
        "vault.task.update",
        {
            "path": target.relative_to(root).as_posix(),
            "op": body.op,
            "before": before,
            "after": new_raw,
            "backup": backup,
        },
    )
    return {"ok": True, "raw": new_raw}
