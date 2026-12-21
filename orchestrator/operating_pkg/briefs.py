"""Approval/production task synchronization, operating overview, and daily brief."""

from __future__ import annotations

import logging
from typing import Any

from .db import _facade, _now

logger = logging.getLogger(__name__)


def sync_approval_tasks() -> list[dict]:
    from .. import governance

    op = _facade()
    created: list[dict] = []
    pending = governance.pending().get("items", [])
    pending_keys = {
        f"{item.get('target_id') or item.get('production_id')}::{item.get('gate')}"
        for item in pending
    }
    waiting = [
        task for task in op.list_tasks(status="waiting_approval", limit=500)
        if task.get("type") == "approval"
        and task.get("target_id")
        and (task.get("meta") or {}).get("gate")
    ]
    existing = {
        f"{task.get('target_id')}::{(task.get('meta') or {}).get('gate')}"
        for task in waiting
    }
    for task in waiting:
        gate = (task.get("meta") or {}).get("gate")
        key = f"{task.get('target_id')}::{gate}"
        if key in pending_keys:
            continue
        meta = dict(task.get("meta") or {})
        meta["approval_sync"] = {
            "status": "cleared",
            "resolved_at": _now(),
        }
        note = (task.get("note") or "").rstrip()
        resolution = "Governance gate cleared; approval task closed automatically."
        if resolution not in note:
            note = f"{note}\n\n{resolution}".strip()
        op.update_task(task["task_id"], status="done", note=note, meta=meta)
    for item in pending:
        key = f"{item.get('target_id') or item.get('production_id')}::{item.get('gate')}"
        if key in existing:
            continue
        task_id = op.add_task(
            None,
            f"Approve {item.get('gate')} for {item.get('title') or item.get('target_id')}",
            type="approval",
            status="waiting_approval",
            assignee="operator",
            priority=5,
            target_id=item.get("target_id") or item.get("production_id"),
            note=item.get("reason"),
            meta={"gate": item.get("gate"), "production_id": item.get("production_id")},
        )
        created.append({"task_id": task_id, **item})
    return created


def _task_priority_from_production(value: Any) -> int:
    try:
        score = int(value or 0)
    except (TypeError, ValueError):
        score = 0
    if score >= 85:
        return 5
    if score >= 70:
        return 4
    if score >= 55:
        return 3
    return 2


def sync_production_tasks() -> list[dict]:
    """Mirror actionable production recommendations into operating tasks."""
    from .. import production
    from ..doc_types import DOC_FORMATS

    op = _facade()
    created: list[dict] = []
    active_statuses = {"todo", "doing", "blocked", "waiting_approval"}
    existing = {
        (
            t.get("target_id"),
            ((t.get("meta") or {}).get("production") or {}).get("state"),
            ((t.get("meta") or {}).get("production") or {}).get("next_action"),
        )
        for t in op.list_tasks(limit=500)
        if t.get("type") == "production" and t.get("target_id") and t.get("status") in active_statuses
    }

    for prod in production.list_productions(limit=500):
        state = prod.get("state")
        if state in {"publish", "measure", "cancelled"}:
            continue
        if prod.get("format") in DOC_FORMATS:
            continue
        intel = prod.get("intelligence") or {}
        if intel.get("gate_status") == "blocked":
            continue
        next_action = intel.get("next_action") or "Review production"
        key = (prod.get("production_id"), state, next_action)
        if key in existing:
            continue
        priority = _task_priority_from_production(intel.get("priority"))
        task_id = op.add_task(
            None,
            f"{next_action} for {prod.get('title')}",
            type="production",
            status="todo",
            assignee=intel.get("next_actor") or prod.get("owner") or "operator",
            priority=priority,
            target_id=prod.get("production_id"),
            note=intel.get("next_reason") or f"Production is in {state}.",
            meta={
                "production": {
                    "production_id": prod.get("production_id"),
                    "title": prod.get("title"),
                    "project": prod.get("project"),
                    "format": prod.get("format"),
                    "state": state,
                    "next_action": next_action,
                    "next_state": intel.get("next_state"),
                    "asset_status": intel.get("asset_status"),
                    "confidence": intel.get("confidence"),
                    "readiness": intel.get("readiness"),
                    "priority_score": intel.get("priority"),
                }
            },
        )
        created.append({"task_id": task_id, "production_id": prod.get("production_id"), "next_action": next_action})
    return created


def overview() -> dict[str, Any]:
    op = _facade()
    op.sync_approval_tasks()
    op.sync_production_tasks()
    plans = op.list_plans(status="active", limit=50)
    tasks = op.list_tasks(limit=100)
    waiting = [t for t in tasks if t["status"] == "waiting_approval"]
    blocked = [t for t in tasks if t["status"] == "blocked"]
    doing = [t for t in tasks if t["status"] == "doing"]
    production_tasks = [t for t in tasks if t["type"] == "production" and t["status"] in ("todo", "doing")]
    return {
        "stats": {
            "active_plans": len(plans),
            "doing": len(doing),
            "blocked": len(blocked),
            "waiting_approval": len(waiting),
            "production_tasks": len(production_tasks),
        },
        "plans": plans,
        "tasks": tasks,
        "approval_tasks": waiting,
        "production_tasks": production_tasks,
        "project_memory": op.list_project_memory(limit=20),
    }


def daily_brief() -> dict[str, Any]:
    from .. import governance, production

    op = _facade()
    op.sync_approval_tasks()
    op.sync_production_tasks()
    active_tasks = [t for t in op.list_tasks(limit=200) if t["status"] in ("todo", "doing", "blocked", "waiting_approval")]
    productions = production.list_productions(limit=20)
    pending = governance.pending().get("items", [])
    lines = []
    if pending:
        lines.append(f"{len(pending)} approval gate(s) need attention.")
    doing = [t for t in active_tasks if t["status"] == "doing"]
    if doing:
        lines.append(f"{len(doing)} task(s) are currently in motion.")
    production_tasks = [t for t in active_tasks if t["type"] == "production" and t["status"] in ("todo", "doing")]
    if production_tasks:
        lines.append(f"{len(production_tasks)} production next-action task(s) are queued.")
    review = [p for p in productions if p.get("state") == "review"]
    if review:
        lines.append(f"{len(review)} production(s) are waiting in review.")

    today: dict[str, Any] = {}
    try:
        from .. import records

        today = records.today()
        bits = []
        if today.get("meetings"):
            bits.append(f"{len(today['meetings'])} meeting(s) today")
        if today.get("due"):
            bits.append(f"{len(today['due'])} follow-up(s) due or overdue")
        if today.get("upcoming"):
            bits.append(f"{len(today['upcoming'])} due in the next 7 days")
        if bits:
            lines.insert(0, "; ".join(bits).capitalize() + ".")
    except Exception as exc:
        logger.debug("records.today() unavailable for daily_brief: %s", exc)
        today = {}

    if not lines:
        lines.append("No urgent operating blockers recorded.")

    performance = {}
    try:
        from .. import outcomes

        performance = outcomes.highlight(days=7)
        if performance.get("line"):
            lines.append(performance["line"])
    except Exception as exc:
        logger.debug("outcomes.highlight() unavailable for daily_brief: %s", exc)
        performance = {}

    return {
        "date": _now()[:10],
        "summary": " ".join(lines),
        "today": today,
        "priorities": active_tasks[:8],
        "pending_approvals": pending,
        "productions": productions[:8],
        "performance": performance,
        "project_memory": op.list_project_memory(limit=8),
    }
