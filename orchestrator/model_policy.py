"""Which model does which job (Phase 4, 29 Nov 2026).

Aaron's choice on 29 Nov 2026: drafts on a mid-tier model, client work on a
strong one. Until then every agent call took the cheapest capable model.

  draft   Content Studio production stages, department answers, and agent
          tool turns (the daemon and Apex chat).
          AGENT_MODEL_DRAFT, default google/gemini-3.7-flash
  client  Client deliverables (every stage) and QA reviews.
          AGENT_MODEL_CLIENT, default anthropic/claude-sonnet-5-5

Set either to "auto" to hand that job back to the cost-ordered routing. A
choice is used only when the model can run here: its key is set, independent
mode (LLM_LOCAL_ONLY) is off, and the month's budget is not used up.
Otherwise the normal routing decides, exactly as before. An explicit model
from the caller (the UI picker, TOOL_MODEL_KEY, DELIVERABLES_DRAFT_MODEL)
always wins over this policy.
"""

from __future__ import annotations

import os
from typing import Any

JOBS = ("draft", "client")
DEFAULTS = {
    "draft": "google/gemini-3.7-flash",
    "client": "anthropic/claude-sonnet-5-5",
}
ENV = {"draft": "AGENT_MODEL_DRAFT", "client": "AGENT_MODEL_CLIENT"}
QA_SUBAGENTS = frozenset({"qa-brand-reviewer", "quality-reviewer"})
_OFF = {"auto", "off", "none", "0", ""}


def job_for(department: str | None = None, subagent: str | None = None, job: str | None = None) -> str:
    """The job a call belongs to: client for deliverables and QA, else draft."""
    if job in JOBS:
        return job
    if job in ("qa", "deliverable") or (subagent or "").strip().lower() in QA_SUBAGENTS:
        return "client"
    return "draft"


def configured(job: str) -> str | None:
    """The model key set for a job, or None when the job is on auto."""
    raw = os.getenv(ENV[job])
    key = (DEFAULTS[job] if raw is None else raw).strip()
    return None if key.lower() in _OFF else key


def model_for(job: str) -> str | None:
    """The model to force for this job, or None to let the normal routing pick."""
    key = configured(job)
    if not key:
        return None
    from .llm_registry import MODELS, local_only

    spec = MODELS.get(key)
    if spec is None or local_only() or not spec.is_available():
        return None
    try:
        from .cost_tracker import budget_status

        if budget_status().get("level") == "stop":
            return None
    except Exception:
        pass
    return key


def describe() -> dict[str, Any]:
    """What each job uses now and why, for the status page."""
    from .llm_registry import MODELS

    out: dict[str, Any] = {}
    for job in JOBS:
        key = configured(job)
        live = model_for(job)
        spec = MODELS.get(key) if key else None
        if not key:
            reason = "auto: cheapest capable model"
        elif spec is None:
            reason = f"{key} is not in the model list"
        elif live is None:
            reason = "not available here (key, local-only mode or budget); normal routing applies"
        else:
            reason = "in use"
        out[job] = {"model_key": key, "label": spec.label if spec else None,
                    "in_use": live is not None, "reason": reason}
    return out
