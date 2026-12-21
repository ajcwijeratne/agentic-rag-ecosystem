"""Deliverable constants, request schemas, vault note I/O, and live state helpers."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .. import dashboard as dash
from .. import governance, production
from ..doc_types import is_document

logger = logging.getLogger(__name__)

FOLDER = "Deliverables"
FILES_DIR = "_files"
ARCHIVE_DIR = "_archive"
GATE = "client_sensitive"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.()'&,-]{0,160}$")
_VERSION_RE = re.compile(r"-v(\d+)\.(docx|pptx|pdf)$", re.I)
_MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
}

DOC_NEXT = {
    "idea": "brief",
    "brief": "research",
    "research": "outline",
    "outline": "draft",
    "draft": "render",
    "asset_plan": "render",
    "render": "review",
    "review": "publish",
    "publish": "measure",
}
DRAFTING_STATES = ("idea", "brief", "research", "outline", "draft", "asset_plan", "render")
STAGE_LABELS = {
    "idea": "Queued",
    "brief": "Brief",
    "research": "Research",
    "outline": "Outline",
    "draft": "Draft",
    "render": "Rendered",
    "review": "Quality review done",
    "publish": "Approved",
    "measure": "Approved",
    "cancelled": "Cancelled",
}

DRAWER_ACTIONS: dict[str, dict[str, str]] = {
    "summary": {
        "department": "support",
        "subagent": "responder-agent",
        "label": "Handoff summary",
        "ask": "Write a short handoff summary for Aaron: purpose, how the client should use it, caveats, "
        "and the next step. Bullets, not an email.",
    },
    "quality": {
        "department": "operations",
        "subagent": "quality-reviewer",
        "label": "Quality review",
        "ask": "Review this document. Give a pass or fail signal for evidence, structure, audience fit, "
        "WijerCo voice and client readiness, then the three most important fixes.",
    },
    "evidence": {
        "department": "research_intelligence",
        "subagent": "research-analyst",
        "label": "Evidence check",
        "ask": "Check evidence coverage. List claims that need a source, sources that look weak, and what "
        "to attach before handoff.",
    },
    "reuse": {
        "department": "marketing_sales",
        "subagent": "content-creator",
        "label": "Reuse paths",
        "ask": "Suggest reuse: a template, content posts, proposal evidence, future client assets and "
        "retrieval tags.",
    },
}

_RUNNING: set[str] = set()
_TASKS: set[asyncio.Task] = set()
_NOTE_LOCKS: dict[str, threading.Lock] = {}
_NOTE_LOCKS_GUARD = threading.Lock()


class DeliverableCreate(BaseModel):
    doc_type: str
    title: str = Field(..., min_length=3, max_length=200)
    brief: str = Field("", max_length=8000)
    client: str | None = Field(None, max_length=160)
    project: str | None = Field(None, max_length=160)
    audience: str | None = Field(None, max_length=200)
    sources: str | None = Field(None, max_length=6000)
    due: str | None = Field(None, max_length=40)
    source_deliverable_id: str | None = Field(None, max_length=170)
    run: bool = True
    actor: str = "operator"


class DeliverableAction(BaseModel):
    action: str
    actor: str = "operator"


class DeliverableActor(BaseModel):
    actor: str = "operator"
    note: str = ""


def _facade():
    from .. import deliverables as _d

    return _d


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%d %B %Y").lstrip("0")


def _one_line(value: Any, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _folder(create: bool = False) -> Path | None:
    base = dash._base()
    if not base:
        return None
    folder = base / FOLDER
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def _require_folder(create: bool = False) -> Path:
    folder = _folder(create)
    if folder is None:
        raise HTTPException(status_code=503, detail="OBSIDIAN_VAULT_PATH is not configured")
    return folder


def _check_id(did: str) -> str:
    if not did or not _ID_RE.match(did) or ".." in did or "/" in did or "\\" in did:
        raise HTTPException(status_code=400, detail="invalid deliverable id")
    return did


def _note_path(did: str) -> Path:
    folder = _require_folder()
    path = folder / f"{_check_id(did)}.md"
    if path.resolve().parent != folder.resolve():
        raise HTTPException(status_code=400, detail="invalid deliverable id")
    return path


def _files_dir(did: str) -> Path:
    return _require_folder() / FILES_DIR / _check_id(did)


def _vault_rel(path: Path) -> str:
    vault = dash._vault_root()
    try:
        return path.resolve().relative_to(vault.resolve()).as_posix() if vault else path.name
    except ValueError:
        return path.name


def _note_lock(did: str) -> threading.Lock:
    with _NOTE_LOCKS_GUARD:
        return _NOTE_LOCKS.setdefault(did, threading.Lock())


def read_note(did: str) -> tuple[Path, dict[str, Any], str]:
    path = _note_path(did)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="deliverable not found")
    text = path.read_text(encoding="utf-8")
    return path, dash._parse_frontmatter(text), dash._strip_frontmatter(text)


def update_note(
    did: str,
    fm: dict[str, Any] | None = None,
    body: Callable[[str, str], tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Read-modify-write a note under a per-note lock."""
    dr = _facade()._render_module()
    with _note_lock(did):
        path, current, text = read_note(did)
        merged = dict(current)
        for key, value in (fm or {}).items():
            if value is None:
                merged.pop(key, None)
            elif isinstance(value, str):
                merged[key] = _one_line(value, 600)
            else:
                merged[key] = value
        merged["updated_at"] = _now()
        doc_md, notes = dr.split_working_notes(text)
        if body is not None:
            doc_md, notes = body(doc_md, notes)
        dash._write_note(path, merged, dr.join_working_notes(doc_md, notes))
        return merged


def _append_note(title: str, content: str) -> Callable[[str, str], tuple[str, str]]:
    entry = f"### {title}, {_today()}\n\n{(content or '').strip() or 'No output.'}"

    def apply(doc_md: str, notes: str) -> tuple[str, str]:
        return doc_md, (notes.rstrip() + "\n\n" + entry).strip()

    return apply


def _set_document(markdown: str) -> Callable[[str, str], tuple[str, str]]:
    def apply(_doc_md: str, notes: str) -> tuple[str, str]:
        return markdown, notes

    return apply


def _add_cost(fm: dict[str, Any], cost: float) -> float:
    try:
        return round(float(fm.get("cost_usd") or 0) + float(cost or 0), 4)
    except (TypeError, ValueError):
        return round(float(cost or 0), 4)


def _latest_approval(pid: str) -> dict[str, Any] | None:
    items = governance.list_approvals(target_id=pid, limit=20)
    for row in items:
        if row.get("gate") == GATE:
            return row
    return None


def live_state(fm: dict[str, Any], did: str) -> dict[str, Any]:
    pid = fm.get("production_id")
    if not pid or not is_document(fm.get("doc_type")):
        return {}
    prod = production.get_production(str(pid))
    if not prod:
        return {}
    state = prod.get("state") or "idea"
    running = did in _facade()._RUNNING
    approval = _latest_approval(str(pid))
    decision = (approval or {}).get("status")
    out: dict[str, Any] = {"stage": state, "stage_label": STAGE_LABELS.get(state, state), "running": running}
    if state == "cancelled":
        out.update(status="Cancelled", st="st-mute", readiness="Cancelled", gate_status="none")
    elif state in DRAFTING_STATES:
        if fm.get("status") == "Failed" and not running:
            out.update(status="Failed", st="st-fail", readiness="Blocked", gate_status="none")
        else:
            out.update(status="Drafting", st="st-warn", readiness="Drafting", gate_status="none")
    elif state == "review":
        if decision == "approved":
            out.update(status="Approved, finalising", st="st-warn", readiness="Finalising", gate_status="approved")
        elif decision == "rejected":
            out.update(status="Changes requested", st="st-fail", readiness="Changes requested", gate_status="rejected")
        else:
            out.update(status="Awaiting approval", st="st-warn", readiness="Awaiting approval", gate_status="pending")
    elif state in ("publish", "measure"):
        if decision == "approved":
            out.update(status="Approved", st="st-good", readiness="Client-ready", gate_status="approved")
        else:
            out.update(status="Published without approval", st="st-fail", readiness="Blocked", gate_status="missing")
    return out


def public_item(did: str, fm: dict[str, Any]) -> dict[str, Any]:
    item = {**fm, "id": did, "deliverable_id": fm.get("deliverable_id") or did}
    try:
        item.update(_facade().live_state(fm, did))
    except Exception as exc:  # noqa: BLE001 - a bad record must not break the list
        logger.warning("deliverable %s live state failed: %s", did, exc)
    if not is_document(fm.get("doc_type")):
        item.setdefault("legacy", True)
    return item


def list_items() -> dict[str, Any]:
    folder = _folder()
    if folder is None:
        return {"items": [], "demo": False, "error": "OBSIDIAN_VAULT_PATH is not configured"}
    if not folder.is_dir():
        return {"items": [], "demo": False, "source": "vault"}
    items: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.md")):
        try:
            fm = dash._parse_frontmatter(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("deliverable frontmatter parse failed for %s: %s", path, exc)
            continue
        if fm:
            items.append(public_item(path.stem, fm))
    items.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    return {"items": items, "demo": False, "source": "vault"}


def _deliverable_for(prod: dict[str, Any]) -> str | None:
    brief = prod.get("brief") or {}
    did = ((brief.get("input") or {}) if isinstance(brief, dict) else {}).get("deliverable_id")
    if did:
        return str(did)
    folder = _folder()
    if folder and folder.is_dir():
        for path in folder.glob("*.md"):
            try:
                if dash._parse_frontmatter(path.read_text(encoding="utf-8")).get("production_id") == prod.get("production_id"):
                    return path.stem
            except Exception as exc:  # noqa: BLE001
                logger.debug("deliverable production lookup failed for %s: %s", path, exc)
                continue
    return None
