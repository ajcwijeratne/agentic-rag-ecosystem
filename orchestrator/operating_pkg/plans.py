"""Operating plans, tasks, workflow inference, LLM planner, and next-action engine."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import re
import uuid
from typing import Any

from .db import (
    PLAN_STATUSES,
    TASK_STATUSES,
    TASK_TYPES,
    _OPEN_TASK_STATUSES,
    _facade,
    _now,
    _row,
)

logger = logging.getLogger("operating.planner")

WORKFLOW_TEMPLATES: dict[str, list[dict[str, Any]]] = {
    "content_studio": [
        {"key": "brief", "title": "Clarify brief, audience, channel, and success measure", "type": "agent", "priority": 5},
        {"key": "research", "title": "Gather source evidence and project memory", "type": "agent", "priority": 5, "depends_on": ["brief"]},
        {"key": "script", "title": "Draft script or narrative structure", "type": "production", "priority": 4, "depends_on": ["research"]},
        {"key": "storyboard", "title": "Create storyboard and asset plan", "type": "production", "priority": 4, "depends_on": ["script"]},
        {"key": "render", "title": "Render draft asset or content package", "type": "production", "priority": 3, "depends_on": ["storyboard"]},
        {"key": "review", "title": "Review factual claims, rights, and approvals", "type": "approval", "priority": 5, "depends_on": ["render"]},
        {"key": "publish", "title": "Publish and record outcome", "type": "manual", "priority": 3, "depends_on": ["review"]},
    ],
    "deployment": [
        {"key": "scope", "title": "Confirm deployment scope, owners, and rollback point", "type": "manual", "priority": 5},
        {"key": "migrate", "title": "Run migrations and verify schema status", "type": "agent", "priority": 5, "depends_on": ["scope"]},
        {"key": "backup", "title": "Create database backup and release snapshot", "type": "agent", "priority": 5, "depends_on": ["migrate"]},
        {"key": "rehearse", "title": "Run restore and rollback dry runs", "type": "agent", "priority": 5, "depends_on": ["backup"]},
        {"key": "monitor", "title": "Check monitoring, traces, and approval queues", "type": "agent", "priority": 4, "depends_on": ["rehearse"]},
        {"key": "promote", "title": "Promote release only after rehearsal passes", "type": "approval", "priority": 5, "depends_on": ["monitor"]},
    ],
    "incident": [
        {"key": "triage", "title": "Triage impact, symptoms, and affected services", "type": "agent", "priority": 5},
        {"key": "contain", "title": "Contain the issue and pause risky automation", "type": "manual", "priority": 5, "depends_on": ["triage"]},
        {"key": "diagnose", "title": "Inspect traces, recent changes, and dependency health", "type": "agent", "priority": 5, "depends_on": ["contain"]},
        {"key": "recover", "title": "Apply fix, restore, or rollback path", "type": "manual", "priority": 5, "depends_on": ["diagnose"]},
        {"key": "verify", "title": "Verify recovery with tests and monitoring", "type": "agent", "priority": 4, "depends_on": ["recover"]},
        {"key": "postmortem", "title": "Record root cause and prevention memory", "type": "memory", "priority": 3, "depends_on": ["verify"]},
    ],
    "general": [
        {"key": "define", "title": "Define the outcome, constraints, and decision owner", "type": "manual", "priority": 5},
        {"key": "context", "title": "Collect relevant context, memory, and existing state", "type": "agent", "priority": 4, "depends_on": ["define"]},
        {"key": "plan", "title": "Break work into deliverables and acceptance checks", "type": "agent", "priority": 4, "depends_on": ["context"]},
        {"key": "execute", "title": "Execute the first deliverable", "type": "manual", "priority": 3, "depends_on": ["plan"]},
        {"key": "review", "title": "Review output, blockers, and next action", "type": "approval", "priority": 4, "depends_on": ["execute"]},
        {"key": "close", "title": "Close the loop and update project memory", "type": "memory", "priority": 3, "depends_on": ["review"]},
    ],
}

_TEMPLATE_TITLES = {
    step["title"].strip().lower()
    for steps in WORKFLOW_TEMPLATES.values()
    for step in steps
}

_PLANNER_SYSTEM = (
    "You break a goal into the smallest set of concrete tasks that would actually "
    "deliver it.\n"
    "Reply with JSON only, no prose and no code fences:\n"
    '{"tasks": [{"title": "...", "type": "agent|manual|approval|production|memory", '
    '"depends_on": [0], "success_criteria": ["..."]}]}\n'
    "Rules:\n"
    "- Between 3 and 7 tasks.\n"
    "- Every title names the specific work for THIS goal. Never generic steps such as "
    "'Define the outcome', 'Collect relevant context' or 'Execute the first deliverable'.\n"
    "- Titles under 90 characters, imperative, one task each.\n"
    "- type 'agent' for work an AI agent can do alone: research, drafting, analysis, "
    "summarising, checking. Prefer it.\n"
    "- type 'manual' ONLY when a human must decide or act outside the system.\n"
    "- type 'approval' for a human sign-off gate.\n"
    "- depends_on holds 0-based indexes of earlier tasks only."
)


def _with_counts(plan: dict) -> dict:
    op = _facade()
    if "tasks" in plan:
        tasks = plan["tasks"]
    else:
        tasks = op.list_tasks(plan_id=plan["plan_id"], limit=500)
    plan["task_counts"] = {
        status: sum(1 for task in tasks if task.get("status") == status)
        for status in TASK_STATUSES
    }
    return plan


def create_plan(
    title: str,
    *,
    project: str | None = None,
    goal: str | None = None,
    owner: str | None = None,
    tasks: list[dict] | None = None,
    meta: dict | None = None,
) -> str:
    op = _facade()
    plan_id = str(uuid.uuid4())
    now = _now()
    with op._db() as conn:
        conn.execute(
            "INSERT INTO operating_plans (plan_id,title,project,goal,status,owner,created_at,updated_at,meta) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (plan_id, title, project, goal, "active", owner, now, now, json.dumps(meta or {})),
        )
    for task in tasks or []:
        op.add_task(
            plan_id,
            task.get("title") or "Untitled task",
            type=task.get("type") or "manual",
            status=task.get("status") or "todo",
            assignee=task.get("assignee"),
            priority=int(task.get("priority") or 3),
            due=task.get("due"),
            target_id=task.get("target_id"),
            note=task.get("note"),
            meta=task.get("meta") or {},
        )
    return plan_id


def list_plans(*, status: str | None = None, project: str | None = None, limit: int = 100) -> list[dict]:
    op = _facade()
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status=?")
        params.append(status)
    if project:
        clauses.append("project=?")
        params.append(project)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with op._db() as conn:
        rows = conn.execute(
            f"SELECT * FROM operating_plans {where} ORDER BY updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_with_counts(_row(r)) for r in rows]


def get_plan(plan_id: str) -> dict | None:
    op = _facade()
    with op._db() as conn:
        row = conn.execute("SELECT * FROM operating_plans WHERE plan_id=?", (plan_id,)).fetchone()
    if not row:
        return None
    plan = _row(row)
    plan["tasks"] = op.list_tasks(plan_id=plan_id, limit=500)
    return _with_counts(plan)


def update_plan(plan_id: str, **fields: Any) -> bool:
    op = _facade()
    allowed = {"title", "project", "goal", "status", "owner", "meta"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"field {key!r} is not editable")
        if key == "status" and value not in PLAN_STATUSES:
            raise ValueError(f"status must be one of {PLAN_STATUSES}")
        if key == "meta":
            value = json.dumps(value or {})
        sets.append(f"{key}=?")
        params.append(value)
    if not sets:
        return False
    sets.append("updated_at=?")
    params.append(_now())
    params.append(plan_id)
    with op._db() as conn:
        cur = conn.execute(f"UPDATE operating_plans SET {', '.join(sets)} WHERE plan_id=?", params)
    return cur.rowcount > 0


def add_task(
    plan_id: str | None,
    title: str,
    *,
    type: str = "manual",
    status: str = "todo",
    assignee: str | None = None,
    priority: int = 3,
    due: str | None = None,
    target_id: str | None = None,
    note: str | None = None,
    meta: dict | None = None,
) -> str:
    op = _facade()
    if type not in TASK_TYPES:
        raise ValueError(f"type must be one of {TASK_TYPES}")
    if status not in TASK_STATUSES:
        raise ValueError(f"status must be one of {TASK_STATUSES}")
    task_id = str(uuid.uuid4())
    now = _now()
    with op._db() as conn:
        if plan_id and not conn.execute("SELECT 1 FROM operating_plans WHERE plan_id=?", (plan_id,)).fetchone():
            raise KeyError("plan not found")
        conn.execute(
            "INSERT INTO operating_tasks (task_id,plan_id,title,type,status,assignee,priority,due,target_id,note,created_at,updated_at,meta) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, plan_id, title, type, status, assignee, priority, due, target_id, note, now, now, json.dumps(meta or {})),
        )
        if plan_id:
            conn.execute("UPDATE operating_plans SET updated_at=? WHERE plan_id=?", (now, plan_id))
    return task_id


def list_tasks(*, plan_id: str | None = None, status: str | None = None, project: str | None = None, limit: int = 200) -> list[dict]:
    op = _facade()
    clauses: list[str] = []
    params: list[Any] = []
    joins = ""
    if plan_id:
        clauses.append("t.plan_id=?")
        params.append(plan_id)
    if status:
        clauses.append("t.status=?")
        params.append(status)
    if project:
        joins = "LEFT JOIN operating_plans p ON p.plan_id=t.plan_id"
        clauses.append("p.project=?")
        params.append(project)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with op._db() as conn:
        rows = conn.execute(
            f"SELECT t.* FROM operating_tasks t {joins} {where} "
            "ORDER BY CASE t.status WHEN 'blocked' THEN 0 WHEN 'waiting_approval' THEN 1 WHEN 'doing' THEN 2 ELSE 3 END, "
            "t.priority DESC, t.updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row(r) for r in rows]


def update_task(task_id: str, **fields: Any) -> bool:
    op = _facade()
    allowed = {"title", "type", "status", "assignee", "priority", "due", "target_id", "note", "meta"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"field {key!r} is not editable")
        if key == "type" and value not in TASK_TYPES:
            raise ValueError(f"type must be one of {TASK_TYPES}")
        if key == "status" and value not in TASK_STATUSES:
            raise ValueError(f"status must be one of {TASK_STATUSES}")
        if key == "meta":
            value = json.dumps(value or {})
        sets.append(f"{key}=?")
        params.append(value)
    if not sets:
        return False
    sets.append("updated_at=?")
    params.append(_now())
    params.append(task_id)
    with op._db() as conn:
        cur = conn.execute(f"UPDATE operating_tasks SET {', '.join(sets)} WHERE task_id=?", params)
    return cur.rowcount > 0


def activate_plan(plan_id: str, actor: str = "operator") -> dict[str, Any]:
    """Turn a proposed (paused) plan live: set it active and release its blocked tasks."""
    op = _facade()
    plan = op.get_plan(plan_id)
    if not plan:
        raise KeyError("plan not found")
    op.update_plan(plan_id, status="active")
    released = 0
    for task in op.list_tasks(plan_id=plan_id, limit=500):
        if task.get("status") == "blocked":
            op.update_task(task["task_id"], status="todo")
            released += 1
    return {"plan_id": plan_id, "status": "active", "released_tasks": released, "actor": actor}


def cancel_plan(plan_id: str, actor: str = "operator", reason: str = "") -> dict[str, Any]:
    """Retire a plan: archive it and cancel every task still open."""
    op = _facade()
    plan = op.get_plan(plan_id)
    if not plan:
        raise KeyError("plan not found")
    cancelled = 0
    for task in plan.get("tasks", []):
        if task.get("status") in _OPEN_TASK_STATUSES:
            op.update_task(task["task_id"], status="cancelled")
            cancelled += 1
    meta = dict(plan.get("meta") or {})
    meta["cancelled"] = {"at": _now(), "by": actor, "reason": reason, "tasks_cancelled": cancelled}
    op.update_plan(plan_id, status="archived", meta=meta)
    return {"plan_id": plan_id, "status": "archived", "cancelled_tasks": cancelled, "actor": actor}


def infer_workflow(goal: str, workflow: str | None = None) -> dict[str, Any]:
    """Classify a goal into a planner workflow using transparent heuristics."""
    requested = (workflow or "").strip().lower()
    if requested in WORKFLOW_TEMPLATES:
        return {"workflow": requested, "confidence": 1.0, "reason": "workflow requested explicitly"}

    text = goal.lower()
    scores = {
        "content_studio": sum(1 for word in ("content", "script", "storyboard", "render", "publish", "campaign", "video") if word in text),
        "deployment": sum(1 for word in ("deploy", "deployment", "release", "rollback", "backup", "migration", "hardening", "rehearsal", "monitoring") if word in text),
        "incident": sum(1 for word in ("incident", "outage", "broken", "failure", "recover", "urgent", "error", "degraded") if word in text),
    }
    best = max(scores, key=scores.get)
    if scores[best] <= 0:
        return {"workflow": "general", "confidence": 0.45, "reason": "no specialised workflow keywords found"}
    confidence = min(0.95, 0.55 + (scores[best] * 0.12))
    return {"workflow": best, "confidence": round(confidence, 2), "reason": f"matched {scores[best]} workflow signal(s)"}


def _risk_flags(goal: str, workflow: str) -> list[str]:
    text = goal.lower()
    flags = []
    if workflow == "deployment" or any(word in text for word in ("deploy", "release", "rollback", "backup", "migration")):
        flags.extend(["state_change", "rollback_required"])
    if workflow == "content_studio" or any(word in text for word in ("publish", "public", "client", "generated image")):
        flags.extend(["approval_required", "rights_review"])
    if workflow == "incident" or any(word in text for word in ("urgent", "incident", "outage", "failure")):
        flags.extend(["time_sensitive", "service_impact"])
    return sorted(set(flags))


def _planner_llm_enabled() -> bool:
    """Off unless PLANNER_LLM is truthy, so offline tests keep the template path."""
    return os.getenv("PLANNER_LLM", "").strip().lower() in ("1", "true", "yes", "on")


def _run_async(coro: Any) -> Any:
    """Run a coroutine from sync code, whether or not a loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _strip_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"```\s*$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        cleaned = cleaned[start:end + 1]
    return cleaned.strip()


def _validate_llm_tasks(raw: str) -> list[dict[str, Any]]:
    """Parse and validate a model proposal. Raises ValueError on anything suspect."""
    payload = json.loads(_strip_fences(raw))
    tasks = payload.get("tasks") if isinstance(payload, dict) else None
    if not isinstance(tasks, list):
        raise ValueError("no tasks list")
    if not 3 <= len(tasks) <= 7:
        raise ValueError(f"task count {len(tasks)} outside 3-7")

    seen: set[str] = set()
    clean: list[dict[str, Any]] = []
    for index, task in enumerate(tasks):
        if not isinstance(task, dict):
            raise ValueError("task is not an object")
        title = str(task.get("title", "")).strip()
        if not 5 <= len(title) <= 90:
            raise ValueError(f"title length {len(title)}")
        lowered = title.lower()
        if lowered in _TEMPLATE_TITLES:
            raise ValueError(f"generic template title: {title}")
        if lowered in seen:
            raise ValueError(f"duplicate title: {title}")
        seen.add(lowered)

        task_type = str(task.get("type", "agent")).strip().lower()
        if task_type not in TASK_TYPES:
            raise ValueError(f"unknown type: {task_type}")

        deps = task.get("depends_on") or []
        if not isinstance(deps, list):
            raise ValueError("depends_on is not a list")
        dep_indexes = []
        for dep in deps:
            if not isinstance(dep, int) or not 0 <= dep < index:
                raise ValueError(f"dependency {dep} is not an earlier task")
            dep_indexes.append(dep)

        criteria = task.get("success_criteria") or []
        if not isinstance(criteria, list):
            raise ValueError("success_criteria is not a list")

        clean.append({
            "title": title,
            "type": task_type,
            "depends_on": dep_indexes,
            "success_criteria": [str(c).strip() for c in criteria if str(c).strip()][:3],
        })
    return clean


def _llm_task_proposal(goal: str, workflow: str, risks: list[str]) -> list[dict[str, Any]] | None:
    """Ask a model for goal-specific tasks. Returns None on any failure."""
    op = _facade()
    if not op._planner_llm_enabled():
        return None
    from ..fallback_chain import call_with_fallback

    prompt = (
        f"Goal: {goal}\n"
        f"Closest standard workflow: {workflow}\n"
        f"Risk flags: {', '.join(risks) if risks else 'none'}\n\n"
        "Produce the task list."
    )
    try:
        response = op._run_async(call_with_fallback(
            user_message=prompt,
            system_prompt=_PLANNER_SYSTEM,
            force_task_type="reasoning",
        ))
        content = getattr(response, "content", "") or ""
        if getattr(response, "error", None):
            raise ValueError(str(response.error))
        tasks = op._validate_llm_tasks(content)
        logger.info("planner: %d goal-specific tasks from %s", len(tasks), getattr(response, "model", "?"))
        return tasks
    except Exception as exc:
        logger.warning("planner: falling back to template (%s)", exc)
        return None


def _llm_task_specs(
    goal: str,
    workflow: str,
    risks: list[str],
    context: dict[str, Any],
    proposal: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Turn a validated proposal into task specs, with gates forced back in."""
    keys = [f"llm{index + 1}" for index in range(len(proposal))]
    specs = []
    for index, task in enumerate(proposal):
        meta = {
            "planner": {
                "key": keys[index],
                "sequence": index + 1,
                "depends_on_keys": [keys[dep] for dep in task["depends_on"]],
                "success_criteria": task["success_criteria"] or [f"'{task['title']}' has a clear done state"],
                "risk_flags": risks,
                "source": "llm",
            }
        }
        if context:
            meta["planner"]["context"] = context
        specs.append({
            "title": task["title"],
            "type": task["type"],
            "status": "todo",
            "assignee": context.get("assignee") or context.get("owner"),
            "priority": 5 if index == 0 else max(3, 5 - index // 2),
            "note": f"Generated from goal: {goal}",
            "meta": meta,
        })

    if risks and not any(spec["type"] == "approval" for spec in specs):
        gate_key = "llm_gate"
        specs.append({
            "title": "Human sign-off before anything leaves the system",
            "type": "approval",
            "status": "todo",
            "assignee": context.get("assignee") or context.get("owner"),
            "priority": 5,
            "note": f"Forced gate. Risk flags: {', '.join(risks)}. Goal: {goal}",
            "meta": {
                "planner": {
                    "key": gate_key,
                    "sequence": len(specs) + 1,
                    "depends_on_keys": [keys[-1]] if keys else [],
                    "success_criteria": ["a human has approved or rejected, explicitly"],
                    "risk_flags": risks,
                    "source": "forced_gate",
                }
            },
        })
    if "state_change" in risks and specs and specs[0]["type"] != "manual":
        specs[0]["type"] = "manual"
        specs[0]["meta"]["planner"]["forced_manual"] = "state_change risk"
    return specs


def _success_criteria(key: str, workflow: str) -> list[str]:
    criteria = {
        "brief": ["brief has audience, channel, format, and outcome"],
        "research": ["evidence and source assets are linked or recorded"],
        "script": ["script is ready for review"],
        "storyboard": ["scenes and required assets are listed"],
        "render": ["draft render or package exists"],
        "review": ["approval gates are cleared or blockers are recorded"],
        "publish": ["published output and outcome are recorded"],
        "scope": ["scope and rollback point are confirmed"],
        "migrate": ["schema status is current"],
        "backup": ["database backup and release snapshot paths are recorded"],
        "rehearse": ["restore and rollback dry runs pass"],
        "monitor": ["monitoring summary is readable and acceptable"],
        "promote": ["release decision is explicitly approved"],
        "triage": ["impact and affected services are known"],
        "contain": ["risky automation is paused or constrained"],
        "diagnose": ["probable cause is identified"],
        "recover": ["recovery action is applied"],
        "verify": ["tests or monitoring confirm recovery"],
        "postmortem": ["root cause and prevention are saved as memory"],
    }
    return criteria.get(key, [f"{workflow} step '{key}' has a clear done state"])


def _task_specs_for_goal(goal: str, workflow: str, context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    context = context or {}
    risks = _risk_flags(goal, workflow)
    specs = []
    for index, template in enumerate(WORKFLOW_TEMPLATES.get(workflow, WORKFLOW_TEMPLATES["general"]), start=1):
        meta = {
            "planner": {
                "key": template["key"],
                "sequence": index,
                "depends_on_keys": template.get("depends_on", []),
                "success_criteria": _success_criteria(template["key"], workflow),
                "risk_flags": risks,
            }
        }
        if context:
            meta["planner"]["context"] = context
        specs.append({
            "title": template["title"],
            "type": template["type"],
            "status": "todo",
            "assignee": context.get("assignee") or context.get("owner"),
            "priority": template["priority"],
            "note": f"Generated from goal: {goal}",
            "meta": meta,
        })
    return specs


def _title_from_goal(goal: str) -> str:
    clean = " ".join(goal.strip().split())
    if len(clean) <= 72:
        return clean
    return clean[:69].rstrip() + "..."


def generate_plan_from_goal(
    goal: str,
    *,
    title: str | None = None,
    project: str | None = None,
    owner: str | None = None,
    workflow: str | None = None,
    context: dict[str, Any] | None = None,
    create: bool = True,
) -> dict[str, Any]:
    op = _facade()
    if not goal.strip():
        raise ValueError("goal is required")
    inferred = op.infer_workflow(goal, workflow)
    selected_workflow = inferred["workflow"]
    context = {"owner": owner, **(context or {})}
    risks = _risk_flags(goal, selected_workflow)
    proposal = op._llm_task_proposal(goal, selected_workflow, risks)
    if proposal:
        task_specs = _llm_task_specs(goal, selected_workflow, risks, context, proposal)
        task_source = "llm"
    else:
        task_specs = _task_specs_for_goal(goal, selected_workflow, context)
        task_source = "template"
    planner_meta = {
        "planner": {
            "generated": True,
            "workflow": selected_workflow,
            "confidence": inferred["confidence"],
            "reason": inferred["reason"],
            "risk_flags": risks,
            "task_source": task_source,
        }
    }
    if not create:
        return {
            "created": False,
            "workflow": selected_workflow,
            "confidence": inferred["confidence"],
            "rationale": inferred["reason"],
            "plan": {"title": title or _title_from_goal(goal), "project": project, "goal": goal, "meta": planner_meta},
            "tasks": task_specs,
            "next_action": task_specs[0] if task_specs else None,
        }

    plan_id = op.create_plan(
        title or _title_from_goal(goal),
        project=project,
        goal=goal,
        owner=owner,
        meta=planner_meta,
    )
    key_to_task_id: dict[str, str] = {}
    for spec in task_specs:
        planner = spec["meta"]["planner"]
        task_id = op.add_task(
            plan_id,
            spec["title"],
            type=spec["type"],
            status=spec["status"],
            assignee=spec.get("assignee"),
            priority=spec["priority"],
            note=spec["note"],
            meta=spec["meta"],
        )
        key_to_task_id[planner["key"]] = task_id
    for task in op.list_tasks(plan_id=plan_id, limit=500):
        planner = (task.get("meta") or {}).get("planner") or {}
        dep_ids = [key_to_task_id[k] for k in planner.get("depends_on_keys", []) if k in key_to_task_id]
        if dep_ids:
            meta = task.get("meta") or {}
            meta["planner"] = {**planner, "depends_on": dep_ids}
            op.update_task(task["task_id"], meta=meta)

    plan = op.get_plan(plan_id)
    return {
        "created": True,
        "workflow": selected_workflow,
        "confidence": inferred["confidence"],
        "rationale": inferred["reason"],
        "plan": plan,
        "tasks": plan.get("tasks", []) if plan else [],
        "next_action": op.recommend_next_action(plan_id=plan_id).get("task"),
    }


def _next_action_reason(task: dict | None) -> str:
    if not task:
        return "No task selected."
    if task.get("status") == "waiting_approval":
        return "Approval is the highest-leverage unblocker."
    if task.get("status") == "doing":
        return "Task is already in progress and should be driven to completion."
    return "Task has no unmet dependencies and the highest current priority."


def recommend_next_action(
    *,
    plan_id: str | None = None,
    project: str | None = None,
    exclude_ids: set[str] | None = None,
) -> dict[str, Any]:
    op = _facade()
    tasks = op.list_tasks(plan_id=plan_id, project=project, limit=500)
    by_id = {task["task_id"]: task for task in tasks}
    exclude_ids = exclude_ids or set()
    blocked = []
    candidates = []
    for task in tasks:
        if task["task_id"] in exclude_ids:
            continue
        if task["status"] not in ("todo", "doing", "waiting_approval"):
            continue
        if op.selfwake.not_yet_due(task):
            continue
        planner = (task.get("meta") or {}).get("planner") or {}
        deps = planner.get("depends_on") or []
        unmet = [dep for dep in deps if by_id.get(dep, {}).get("status") != "done"]
        if unmet:
            blocked.append({"task": task, "unmet_dependencies": unmet})
            continue
        candidates.append(task)
    candidates.sort(key=lambda t: (
        0 if t["status"] == "waiting_approval" else 1 if t["status"] == "doing" else 2,
        -int(t.get("priority") or 0),
        t.get("created_at") or "",
    ))
    task = candidates[0] if candidates else None
    return {
        "task": task,
        "reason": _next_action_reason(task) if task else "No unblocked actionable task found.",
        "blocked": blocked[:10],
    }
