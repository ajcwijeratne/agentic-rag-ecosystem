"""Weekly report: what the agents finished, from the system's own logs.

Phase 4, 29 Nov 2026. Aaron's choice of where it goes: a Telegram message on
Sunday evening, a phone alert on Monday at 7am that opens it in the Command
Centre (Today, Daily brief), and a note in the vault under
13_Command Centre/Weekly Reports.

The week runs Monday to Sunday in local time. Every figure is read from
records the system already keeps; nothing here calls a model:
  logs/daemon.jsonl    tasks done, blocked, waiting, deferred; restarts;
                       Google syncs and reindexes
  logs/cost_log.jsonl  model spend in the week, and the month against budget
  data/media.db        production stage changes
  governance, harness  what is waiting on Aaron now

The report holds task and production titles only. It reads no daily notes,
mail or calendar content.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
DAEMON_LOG = _ROOT / "logs" / "daemon.jsonl"
REPORT_DIR = Path(os.getenv("WEEKLY_REPORT_DIR", str(_ROOT / "data" / "weekly_reports")))
VAULT_FOLDER = "13_Command Centre/Weekly Reports"


def week_id(day: datetime) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def week_bounds(now: datetime) -> tuple[datetime, datetime]:
    """Local Monday 00:00 of the week holding `now`, and the Monday after."""
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=7)


def _local(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().replace(tzinfo=None)


def _daemon_entries(start: datetime, end: datetime) -> list[dict[str, Any]]:
    out = []
    try:
        with DAEMON_LOG.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                t = _local(r.get("ts", ""))
                if t and start <= t < end:
                    out.append(r)
    except FileNotFoundError:
        pass
    return out


def _spend(start: datetime, end: datetime) -> dict[str, Any]:
    from . import cost_tracker

    total, calls = 0.0, 0
    by_model: Counter = Counter()
    by_job: Counter = Counter()
    try:
        with cost_tracker.LOG_PATH.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    t = datetime.fromtimestamp(float(r.get("timestamp")))
                except Exception:
                    continue
                if not (start <= t < end):
                    continue
                cost = float(r.get("cost_usd") or 0)
                total += cost
                calls += 1
                by_model[r.get("model_label") or r.get("model_key") or "?"] += cost
                by_job[r.get("task_type") or "?"] += cost
    except FileNotFoundError:
        pass
    try:
        budget = cost_tracker.budget_status()
    except Exception:
        budget = {}
    return {"week_usd": round(total, 4), "calls": calls,
            "by_model": {k: round(v, 4) for k, v in by_model.most_common(5)},
            "by_job": {k: round(v, 4) for k, v in by_job.most_common(5)},
            "month_usd": budget.get("spent_usd"), "budget_usd": budget.get("budget_usd")}


def _productions(start: datetime, end: datetime) -> dict[str, Any]:
    from . import production

    moved: Counter = Counter()
    titles: dict[str, str] = {}
    try:
        with production._db() as conn:
            rows = conn.execute(
                "SELECT e.production_id, e.at, e.to_state, p.title FROM production_events e "
                "JOIN productions p ON p.production_id = e.production_id"
            ).fetchall()
        for r in rows:
            t = _local(r["at"])
            if t and start <= t < end and r["to_state"]:
                moved[r["to_state"]] += 1
                titles[r["production_id"]] = r["title"]
    except Exception:
        pass
    return {"stage_changes": sum(moved.values()), "by_state": dict(moved),
            "productions": sorted(set(titles.values()))[:10]}


def _waiting() -> dict[str, Any]:
    approvals: list[str] = []
    rules = 0
    try:
        from . import governance

        for item in governance.pending().get("items", []):
            approvals.append(f"{item.get('gate')}: {item.get('title') or item.get('target_id')}")
    except Exception:
        pass
    try:
        from harness import store

        rules = len(store.list_proposals(status="pending"))
    except Exception:
        pass
    return {"approvals": len(approvals), "approval_items": approvals[:8], "rule_proposals": rules}


def build(now: datetime | None = None) -> dict[str, Any]:
    """The report for the week holding `now`, up to `now`."""
    now = now or datetime.now()
    start, end = week_bounds(now)
    entries = _daemon_entries(start, min(end, now + timedelta(seconds=1)))
    acts = Counter(e.get("action") for e in entries)
    done = [e for e in entries if e.get("action") == "task_done"]
    blocked = [e for e in entries if e.get("action") == "task_blocked"]
    try:
        from . import model_policy

        models = {job: v.get("label") or v.get("model_key") or "auto"
                  for job, v in model_policy.describe().items()}
    except Exception:
        models = {}
    return {
        "week": week_id(start),
        "period": f"{start:%a %d %b} to {(end - timedelta(days=1)):%a %d %b %Y}",
        "built_at": now.isoformat(timespec="minutes"),
        "done": {"count": len(done), "by_type": dict(Counter(e.get("type") or "?" for e in done)),
                 "titles": [str(e.get("title") or "")[:90] for e in done][-10:]},
        "blocked": [{"title": str(e.get("title") or e.get("task_id") or "")[:90],
                     "error": str(e.get("error") or "")[:160]} for e in blocked][:8],
        "gated": acts.get("task_gated", 0),
        "deferred": acts.get("task_deferred", 0),
        "waiting": _waiting(),
        "spend": _spend(start, end),
        "productions": _productions(start, end),
        "system": {"daemon_starts": acts.get("daemon_start", 0),
                   "google_syncs": acts.get("google_sync", 0),
                   "google_sync_errors": acts.get("google_sync_error", 0),
                   "kb_reindexes": acts.get("kb_reindex", 0),
                   "weekly_plans": acts.get("weekly_initiative", 0)},
        "models": models,
    }


def _usd(x: Any) -> str:
    try:
        return f"US${float(x):.2f}"
    except Exception:
        return "US$0.00"


def headline(r: dict[str, Any]) -> str:
    w = r["waiting"]
    return (f"{r['done']['count']} done, {len(r['blocked'])} blocked, "
            f"{w['approvals'] + w['rule_proposals']} waiting on you, {_usd(r['spend']['week_usd'])} spent")


def render_text(r: dict[str, Any]) -> str:
    """Short, for Telegram."""
    d, s, w, sy = r["done"], r["spend"], r["waiting"], r["system"]
    types = ", ".join(f"{n} {t}" for t, n in sorted(d["by_type"].items(), key=lambda x: -x[1])) or "none"
    lines = [
        f"Week {r['period']}",
        f"Done: {d['count']} tasks ({types})",
        f"Blocked: {len(r['blocked'])}" + (f" ({r['blocked'][0]['title']})" if r["blocked"] else ""),
        f"Waiting on you: {w['approvals']} approvals, {w['rule_proposals']} rule proposals",
        f"Productions: {r['productions']['stage_changes']} stage changes",
        f"Spend: {_usd(s['week_usd'])} this week over {s['calls']} model calls; "
        f"{_usd(s['month_usd'])} of {_usd(s['budget_usd'])} this month",
        f"System: {sy['daemon_starts']} restarts, {sy['google_syncs']} Google syncs "
        f"({sy['google_sync_errors']} errors), {sy['kb_reindexes']} reindexes",
    ]
    return "\n".join(lines)


def render_markdown(r: dict[str, Any]) -> str:
    """The vault note."""
    d, s, w = r["done"], r["spend"], r["waiting"]
    out = [
        "---",
        f"week: {r['week']}",
        "tags: [weekly-report, command-centre]",
        f"built: {r['built_at']}",
        "---",
        f"# Weekly report, {r['period']}",
        "",
        headline(r) + ".",
        "",
        "## Done",
        *([f"- {t}" for t in d["titles"]] or ["- Nothing finished this week."]),
        "",
        "## Blocked",
        *([f"- {b['title']}: {b['error']}" for b in r["blocked"]] or ["- Nothing blocked."]),
        "",
        "## Waiting on you",
        *([f"- {a}" for a in w["approval_items"]] or ["- No approvals waiting."]),
        f"- Rule proposals: {w['rule_proposals']}",
        "",
        "## Spend",
        f"- This week: {_usd(s['week_usd'])} over {s['calls']} model calls",
        f"- This month: {_usd(s['month_usd'])} of {_usd(s['budget_usd'])}",
        *[f"- {k}: {_usd(v)}" for k, v in s["by_model"].items()],
        "",
        "## Productions",
        f"- {r['productions']['stage_changes']} stage changes"
        + (": " + ", ".join(r["productions"]["productions"]) if r["productions"]["productions"] else ""),
        "",
        "## System",
        *[f"- {k.replace('_', ' ')}: {v}" for k, v in r["system"].items()],
        *[f"- {job} model: {label}" for job, label in r.get("models", {}).items()],
        "",
    ]
    return "\n".join(out)


def _vault_root() -> Path | None:
    try:
        from .dashboard import _vault_root as root
        return root()
    except Exception:
        return None


def save(r: dict[str, Any]) -> dict[str, Any]:
    """Keep the report as JSON and write the vault note. Returns where."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"{r['week']}.json"
    path.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    note = None
    root = _vault_root()
    if root and root.is_dir():
        folder = root / VAULT_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        note_path = folder / f"Weekly report {r['week']}.md"
        note_path.write_text(render_markdown(r), encoding="utf-8")
        note = note_path.relative_to(root).as_posix()
    return {"json": str(path), "note": note}


def load(week: str) -> dict[str, Any] | None:
    try:
        return json.loads((REPORT_DIR / f"{week}.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def latest() -> dict[str, Any] | None:
    try:
        files = sorted(REPORT_DIR.glob("*-W*.json"))
    except Exception:
        return None
    return load(files[-1].stem) if files else None
