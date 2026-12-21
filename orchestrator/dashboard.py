"""
Dashboard facade for Command Centre pages.

Routes and domain helpers live under `orchestrator.dashboard_routes`:
  - `vault.py`: vault paths, frontmatter parsing/writing, note readers, seed data
  - `content.py`: Content Pipeline, Writing Pipeline, Deliverables routes
  - `engagements.py`: Engagements, Sector Intel, Schedule list routes
  - `knowledge.py`: Knowledge Base, Memory overview, Traces routes
  - `today.py`: Today feed, Daily Planner schedule, Productivity cockpit routes

This module combines the sub-routers into `router` and re-exports public and
test-referenced symbols so existing imports and monkeypatches continue to work.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta

from common.security import audit_log, backup_file
from .dashboard_routes import build_router
from .dashboard_routes.content import (
    ASSISTED_ACTION_SECTIONS, CONTENT_ACTION_STAGE, ContentActionRequest, ContentAssistRequest,
    ContentIdeaCreateRequest, ContentIntelIdeasRequest, _append_agent_output,
    _append_content_section, _content_note_from_path, _fallback_ideas_from_intel,
    _format_intel_context, _ideas_from_agent_text, _intel_items_for_ideas,
    _load_writing_pipeline, _move_content_note, _note_frontmatter, _resolve_content_note,
    content_action, content_assist, content_pipeline, create_content_idea,
    create_content_ideas_from_intel, deliverables,
)
from .dashboard_routes.engagements import (
    _SECTOR_PATHS, _SEED_SECTOR, SectorBriefingRequest, _save_sector_briefing,
    engagements as engagements_route, intel_feed, schedule_list, sector_briefing, sector_dataset,
)
from .dashboard_routes.knowledge import (
    KB_CACHE_TTL, KB_COLLECTIONS, KB_FRESH_DAYS, KB_INDEXER_URL, KB_MISS_LOG, KB_QDRANT_URL,
    KB_QUALITY_PATH, KB_RUNS_PATH, KB_STALE_DAYS, KBReindexRequest, _KB_RECALL_OPTIONAL,
    _kb_cache, _kb_collection_exists, _kb_fmt_dt, _kb_freshness, _kb_last_runs,
    _kb_scroll_files, _kb_snapshot, _kb_top_folder, kb_misses, kb_overview, kb_quality,
    kb_quality_run, kb_reindex, kb_source, memory_overview, trace_recent,
)
from .dashboard_routes.today import (
    DAILY_FOLDER, GOAL_TAGS, OKR_FOLDER, PRIORITY_EMOJI, PROD_EXCLUDE_DIRS, PROJECTS_FOLDER,
    THINKING_FOLDER, WEEKLY_FOLDER, WIP_LIMIT, CaptureIn, TaskOpIn, _TODAY_TTL, _clean_task,
    _collect_productivity, _collect_tasks, _count_tasks, _daily_frontmatter, _daily_records,
    _daily_schedule, _latest_daily_note, _metric_cards, _next_weekday, _num, _okr_domains,
    _parse_capture, _prod_extras, _projects, _read_daily_planner, _reading, _reading_note_path,
    _rewrite_task_line, _sched_minutes, _schedule_items, _status_class, _task_dates, _task_goal,
    _task_priority, _time_tracked, _to_date, _today_cache, _today_invalidate, _today_vault,
    _truthy, _weekly, productivity_capture, productivity_overview, productivity_today, task_update,
)
from .dashboard_routes.vault import (
    CC_FOLDER, SEED_CONTENT, SEED_DELIVERABLES, SEED_ENG, SEED_INTEL, SEED_KB_SOURCES,
    SEED_MEMORY_GROUPS, SEED_PRODUCTIVITY, SEED_TRACE, WRITING_PIPELINE_FALLBACKS,
    WRITING_PIPELINE_FOLDER, WRITING_STAGES, _base, _coerce, _frontmatter_block, _load_items,
    _parse_frontmatter, _slugify_title, _strip_frontmatter, _vault_root, _write_note,
    _writing_root, create_deliverable_from_production,
)

# Refresh env-sensitive globals when importlib.reload(dashboard) runs in tests.
VAULT = _vault_root()
KB_QDRANT_URL = os.getenv("QDRANT_URL", KB_QDRANT_URL)
KB_INDEXER_URL = os.getenv("INDEXER_URL", KB_INDEXER_URL)
KB_COLLECTIONS = [
    (os.getenv("QDRANT_COLLECTION", "obsidian_vault"), "Obsidian vault"),
    (os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge"), "WijerCo"),
    (os.getenv("UPLOADS_COLLECTION", "uploaded_docs"), "Uploaded documents"),
]
engagements = engagements_route

router = build_router()
