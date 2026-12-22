"""Persistent content production pipeline facade.

Domain logic lives under `orchestrator.production_pkg`:
  - `store.py`: WAL-enabled SQLite connection, schema caching, duplicate guard, and CRUD
  - `qa.py`: store-once echo compaction, placeholder checks, board view, and intelligence
  - `lifecycle.py`: cross-process locking, subagent execution, gate handoffs, and state transitions

This module preserves all public, Constitution-enforced, and test-monkeypatched symbols.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from .doc_types import DOC_FORMATS, DOC_TYPES
from .production_pkg.lifecycle import (
    _advance,
    _agent_query,
    _merge_slice,
    _ping_blocked as _pkg_ping_blocked,
    _release_lock,
    _render_props,
    _run_agent,
    _try_lock,
    advance as _pkg_advance,
    call_wijerco_agent as _call_wijerco_agent,
    run_action,
)
from .production_pkg.qa import (
    _ECHO_MARKERS,
    _PLACEHOLDER_SLICES,
    _RECORD_KEYS,
    _STAGE_SLICES,
    _asset_status,
    _intelligence,
    _is_echo,
    _own_part,
    _parse_agent_output,
    _priority,
    _slice_ready,
    board,
    compact_production,
    intelligence,
    placeholders_in as _placeholders_in,
)
from .production_pkg.store import (
    ACTION_DEFINITIONS,
    DuplicateProduction as _DuplicateProduction,
    FORMATS,
    JSON_FIELDS,
    STATES,
    STATE_ORDER,
    VIDEO_FORMATS,
    _CLOSED_STATES,
    _DOC_NEXT_ACTIONS,
    _NEXT_ACTIONS,
    _TRANSITION_AGENTS,
    _db,
    _db_path,
    _init_schema,
    _loads,
    _norm_title,
    _now,
    _row_to_production,
    create_production,
    find_open_by_title,
    get_production,
    list_productions,
    record_event,
    transition,
    update_production,
)

logger = logging.getLogger(__name__)

# Refresh env-backed settings when importlib.reload(production) runs in tests.
_DEFAULT_DB_PATH = Path(os.getenv("MEDIA_DB_PATH", "data/media.db"))
_DB_PATH = _DEFAULT_DB_PATH
_LOCK_TTL_SEC = float(os.getenv("PRODUCTION_LOCK_TTL", "1800"))

# Top-level bindings preserved for AST inspection by constitution/rules.yaml and test monkeypatching.
DuplicateProduction = _DuplicateProduction
placeholders_in = _placeholders_in
call_wijerco_agent = _call_wijerco_agent
_ping_blocked = _pkg_ping_blocked
advance = _pkg_advance
