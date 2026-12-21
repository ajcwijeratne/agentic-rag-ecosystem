"""Autonomous operating layer facade.

Domain logic lives under `orchestrator.operating_pkg`:
  - `db.py`: WAL-enabled SQLite connection, schema caching, and row serialization
  - `plans.py`: operating plans, tasks, workflow templates, LLM goal planner, next-action engine
  - `memory_ops.py`: project memory, evidence/knowledge boundary, forget & restore
  - `briefs.py`: governance/production task sync, overview, and daily brief

This module preserves all public, Constitution-enforced, and test-monkeypatched symbols.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import selfwake
from .operating_pkg.briefs import (
    _task_priority_from_production,
    daily_brief,
    overview,
    sync_approval_tasks,
    sync_production_tasks,
)
from .operating_pkg.db import (
    PLAN_STATUSES,
    TASK_STATUSES,
    TASK_TYPES,
    _OPEN_TASK_STATUSES,
    _db,
    _init_schema,
    _loads,
    _now,
    _row,
)
from .operating_pkg.memory_ops import (
    CANDIDATE_KIND as _CANDIDATE_KIND,
    FORGOTTEN_KIND as _FORGOTTEN_KIND,
    _KIND_SQL,
    _STOP_TERMS,
    _terms,
    add_project_memory as _add_project_memory,
    find_project_memory,
    forget_project_memory as _forget_project_memory,
    list_project_memory as _list_project_memory,
    restore_project_memory,
)
from .operating_pkg.plans import (
    WORKFLOW_TEMPLATES,
    _PLANNER_SYSTEM,
    _TEMPLATE_TITLES,
    _llm_task_proposal,
    _llm_task_specs,
    _next_action_reason,
    _planner_llm_enabled,
    _risk_flags,
    _run_async,
    _strip_fences,
    _success_criteria,
    _task_specs_for_goal,
    _title_from_goal,
    _validate_llm_tasks,
    _with_counts,
    activate_plan,
    add_task,
    cancel_plan,
    create_plan,
    generate_plan_from_goal,
    get_plan,
    infer_workflow,
    list_plans,
    list_tasks,
    logger,
    recommend_next_action,
    update_plan,
    update_task,
)

# Refresh env-sensitive database path when importlib.reload(operating) runs in tests.
_DB_PATH = Path(os.getenv("MEDIA_DB_PATH", "data/media.db"))

# Top-level bindings preserved for AST inspection by constitution/rules.yaml tests.
CANDIDATE_KIND = _CANDIDATE_KIND
FORGOTTEN_KIND = _FORGOTTEN_KIND
add_project_memory = _add_project_memory
list_project_memory = _list_project_memory
forget_project_memory = _forget_project_memory
