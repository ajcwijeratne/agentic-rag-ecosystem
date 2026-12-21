"""Deliverables facade for documents drafted, rendered, reviewed and approved.

Domain logic lives under `orchestrator.deliverables_pkg`:
  - `models.py`: constants, Pydantic request schemas, vault note I/O, live state
  - `rendering.py`: versioned DOCX/PPTX and PDF conversion helpers
  - `drafting.py`: retrieval, section-budgeted drafting, pipeline steps, gate hooks
  - `routes.py`: FastAPI `/deliverables/*` endpoints

This module preserves all public, Constitution-enforced, and test-monkeypatched symbols.
"""

from __future__ import annotations

import logging

from common.security import audit_log, require_admin

from . import dashboard as dash
from . import governance, production
from .deliverables_pkg.drafting import (
    STEPS,
    _FEE_RE,
    _SECTION_WEIGHT,
    _agent,
    _as_json,
    _call_agent,
    _cited_numbers,
    _clean_markdown,
    _clean_section,
    _context_block,
    _draft_model,
    _finalise,
    _house_style,
    _inputs,
    _norm_heading,
    _notify,
    _parse_json,
    _retrieve,
    _section_plan,
    _sources_block,
    _spawn,
    _step_brief,
    _step_draft,
    _step_measure,
    _step_outline,
    _step_publish,
    _step_render,
    _step_research,
    _step_review,
    _word_range,
    _write_section,
    advance_document as _advance_document,
    on_gate_decision,
    run_pipeline,
)
from .deliverables_pkg.models import (
    ARCHIVE_DIR,
    DOC_NEXT,
    DRAFTING_STATES,
    DRAWER_ACTIONS,
    FILES_DIR,
    FOLDER,
    GATE,
    STAGE_LABELS,
    DeliverableAction,
    DeliverableActor,
    DeliverableCreate,
    _ID_RE,
    _MEDIA_TYPES,
    _NOTE_LOCKS,
    _NOTE_LOCKS_GUARD,
    _RUNNING,
    _TASKS,
    _VERSION_RE,
    _add_cost,
    _append_note,
    _check_id,
    _deliverable_for,
    _files_dir,
    _folder,
    _latest_approval,
    _note_lock,
    _note_path,
    _now,
    _one_line,
    _require_folder,
    _set_document,
    _today,
    _vault_rel,
    list_items,
    live_state,
    public_item,
    read_note,
    update_note,
)
from .deliverables_pkg.rendering import (
    _meta_for,
    _next_version,
    _pdf_for,
    _render_module,
    render_version,
    versions,
)
from .deliverables_pkg.routes import (
    archive_deliverable,
    continue_drafting,
    create_deliverable,
    deliverable_action,
    deliverable_types,
    download_deliverable,
    get_deliverable,
    rerender_deliverable,
    request_approval,
    router,
)
from .doc_types import DOC_TYPES, GUARDRAILS, get_type, is_document, public_types

logger = logging.getLogger(__name__)

# Reset active run set when importlib.reload(deliverables) runs in tests.
_RUNNING.clear()

# Top-level binding preserved for AST inspection by constitution/rules.yaml tests.
advance_document = _advance_document
