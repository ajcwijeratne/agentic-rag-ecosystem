"""Self-wake: let an agent park a follow-up and be picked up later.

From OpenWorker's coworker/selfwake.py. Apex has no resident sessions to
suspend, so a wake is an ordinary 'agent' operating task carrying
meta.not_before; operating.recommend_next_action skips it until then and the
daemon runs it like any other task (budget breaker, Guard and unattended
gating all still apply). Limits stop an agent chaining wakes forever.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

MIN_MINUTES = 5
MAX_MINUTES = 7 * 24 * 60
MAX_PENDING = 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


def not_yet_due(task: dict[str, Any], now: datetime | None = None) -> bool:
    raw = (task.get("meta") or {}).get("not_before")
    if not raw:
        return False
    try:
        at = datetime.fromisoformat(str(raw))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at > (now or _now())


def pending_wakes() -> list[dict[str, Any]]:
    from . import operating
    return [t for t in operating.list_tasks(limit=500)
            if (t.get("meta") or {}).get("selfwake") and t.get("status") in ("todo", "doing")]


def schedule(note: str, minutes: int, *, plan_id: str | None = None) -> dict[str, Any]:
    from . import operating
    note = (note or "").strip()
    if not note:
        return {"scheduled": False, "error": "say what to do when you wake"}
    minutes = int(minutes)
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        return {"scheduled": False, "error": f"minutes must be {MIN_MINUTES} to {MAX_MINUTES}"}
    if len(pending_wakes()) >= MAX_PENDING:
        return {"scheduled": False, "error": f"already {MAX_PENDING} wakes waiting; finish those first"}
    at = (_now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")
    task_id = operating.add_task(plan_id, f"Follow up: {note[:80]}", type="agent", note=note,
                                 meta={"not_before": at, "selfwake": True})
    return {"scheduled": True, "task_id": task_id, "wakes_at": at}
