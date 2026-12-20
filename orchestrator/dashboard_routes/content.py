"""Content Pipeline, Writing Pipeline, and Deliverables dashboard routes & helpers."""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from common.security import audit_log, backup_file, require_admin
from .vault import (
    SEED_DELIVERABLES,
    WRITING_PIPELINE_FOLDER,
    WRITING_STAGES,
    _dash,
    _parse_frontmatter,
    _slugify_title,
    _strip_frontmatter,
    _write_note,
    _writing_root,
)

router = APIRouter(tags=["dashboard"])

CONTENT_ACTION_STAGE = {
    "brief": "00_Ideas",
    "evidence": "00_Ideas",
    "draft": "01_Drafts",
    "voice": "02_Editing",
    "review": "03_Ready",
    "publish": "04_Published",
}
ASSISTED_ACTION_SECTIONS = {
    "expand_idea": "Idea Expansion Plan",
    "find_evidence": "Evidence Improvement Plan",
    "recommend_format": "Format Recommendation Plan",
    "improve_hook": "Hook Improvement Plan",
    "voice_check": "Voice Improvement Plan",
    "move_to_editing": "Editing Readiness Plan",
    "tighten_voice": "Voice Tightening Plan",
    "prepare_qa": "QA Preparation Plan",
    "resolve_gaps": "Gap Resolution Plan",
    "qa_review": "QA Action Plan",
    "publish": "Publish Action Plan",
    "prepare_publish_handoff": "Publish Handoff Plan",
    "record_outcome": "Outcome Tracking Plan",
    "archive_learning": "Archive Learning Plan",
}


class ContentActionRequest(BaseModel):
    action: str = Field(..., min_length=1)
    query: str = Field(..., min_length=1, max_length=8192)
    department: str | None = None
    subagent: str | None = None
    item: dict[str, Any] = Field(default_factory=dict)
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)


class ContentIdeaCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=220)
    p: str = "LinkedIn"
    pillar: str | None = None
    audience: str | None = None
    intent: str | None = None
    format: str | None = None
    priority: int = 50
    confidence: str = "Medium"
    effort: str = "Medium"
    signal: str = "New idea"
    evidence: str = "Needs source"
    next_action: str | None = None
    notes: str | None = None


class ContentIntelIdeasRequest(BaseModel):
    count: int = Field(3, ge=1, le=8)
    pillar: str | None = None
    audience: str | None = None
    p: str = "Article"
    source_query: str | None = None
    use_agent: bool = True


class ContentAssistRequest(BaseModel):
    action: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    detail: str = ""
    item: dict[str, Any] = Field(default_factory=dict)


def _note_frontmatter(item: dict[str, Any], stage_folder: str) -> dict[str, Any]:
    d = _dash()
    title = item.get("t") or item.get("title") or "Untitled content"
    pipeline = _writing_root(create=False)
    vault = d._vault_root()
    pipeline_name = WRITING_PIPELINE_FOLDER
    if pipeline and vault:
        try:
            pipeline_name = pipeline.relative_to(vault).as_posix()
        except ValueError:
            pipeline_name = pipeline.name
    fm = {
        "title": title,
        "pipeline": pipeline_name,
        "stage": stage_folder,
        "col": dict(WRITING_STAGES).get(stage_folder, "Ideas"),
        "p": item.get("p") or item.get("platform") or item.get("channel") or "LinkedIn",
        "pillar": item.get("pillar") or "",
        "audience": item.get("audience") or "",
        "intent": item.get("intent") or "",
        "format": item.get("format") or "",
        "priority": item.get("priority") or item.get("score") or 50,
        "confidence": item.get("confidence") or "Medium",
        "effort": item.get("effort") or "Medium",
        "signal": item.get("signal") or "",
        "source": item.get("source") or "Command Centre",
        "evidence": item.get("evidence") or "",
        "next_action": item.get("next_action") or "",
        "updated": datetime.now().isoformat(timespec="seconds"),
    }
    return {k: v for k, v in fm.items() if v not in ("", None)}


def _content_note_from_path(
    path: Path, stage_folder: str, stage_label: str, vault: Path
) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return None
    fm = _parse_frontmatter(text)
    title = fm.get("title") or fm.get("t") or path.stem
    body = _strip_frontmatter(text)
    rel = path.relative_to(vault).as_posix()
    item = {
        **fm,
        "id": rel,
        "path": rel,
        "file": path.name,
        "t": title,
        "title": title,
        "stage": stage_folder,
        "col": stage_label,
        "body_excerpt": body.strip()[:420],
    }
    if "p" not in item:
        item["p"] = fm.get("channel") or fm.get("platform") or "LinkedIn"
    return item


def _load_writing_pipeline() -> dict[str, list[dict[str, Any]]] | None:
    vault = _dash()._vault_root()
    pipeline = _writing_root(create=False)
    if not vault or not pipeline or not pipeline.is_dir():
        return None
    cols: dict[str, list[dict[str, Any]]] = {label: [] for _, label in WRITING_STAGES}
    for stage_folder, stage_label in WRITING_STAGES:
        stage_dir = pipeline / stage_folder
        if not stage_dir.is_dir():
            continue
        for path in sorted(stage_dir.glob("*.md")):
            item = _content_note_from_path(path, stage_folder, stage_label, vault)
            if item:
                cols[stage_label].append(item)
    return cols if any(cols.values()) else None


def _resolve_content_note(item: dict[str, Any], stage_folder: str) -> tuple[Path, bool]:
    vault = _dash()._vault_root()
    pipeline = _writing_root(create=True)
    if not vault or not pipeline:
        raise HTTPException(status_code=503, detail="OBSIDIAN_VAULT_PATH is not configured")

    raw_path = item.get("path") or item.get("id")
    if raw_path:
        candidate = (vault / str(raw_path)).resolve()
        try:
            candidate.relative_to(vault.resolve())
        except ValueError:
            raise HTTPException(status_code=403, detail="Content note path is outside the vault")
        if candidate.is_file():
            return candidate, False

    title = item.get("t") or item.get("title") or "Untitled content"
    target_dir = pipeline / stage_folder
    target_dir.mkdir(parents=True, exist_ok=True)
    candidate = target_dir / f"{_slugify_title(title)}.md"
    i = 2
    while candidate.exists():
        candidate = target_dir / f"{_slugify_title(title)}-{i}.md"
        i += 1
    fm = _note_frontmatter(item, stage_folder)
    body = f"# {title}\n\n## Working Notes\n\nCreated from the Command Centre content pipeline.\n"
    _write_note(candidate, fm, body)
    audit_log("content.note.create", {"path": str(candidate)})
    return candidate, True


def _move_content_note(path: Path, target_stage: str, item: dict[str, Any]) -> Path:
    vault = _dash()._vault_root()
    pipeline = _writing_root(create=True)
    if not vault or not pipeline:
        raise HTTPException(status_code=503, detail="OBSIDIAN_VAULT_PATH is not configured")
    target_dir = pipeline / target_stage
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / path.name
    if path.resolve() == target.resolve():
        return path
    i = 2
    while target.exists():
        target = target_dir / f"{path.stem}-{i}{path.suffix}"
        i += 1
    backup_file(path)
    shutil.move(str(path), str(target))
    audit_log("content.note.move", {"from": str(path), "to": str(target), "stage": target_stage})
    return target


def _append_agent_output(
    path: Path, action: str, result: str, stage_folder: str, item: dict[str, Any]
) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    body = _strip_frontmatter(text)
    fm = _parse_frontmatter(text)
    fm.update(_note_frontmatter({**fm, **item}, stage_folder))
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    section_title = {
        "brief": "Content Brief",
        "evidence": "Evidence Plan",
        "draft": "Draft",
        "voice": "Voice Edit",
        "review": "QA Review",
        "publish": "Publication Record",
    }.get(action, action.title())
    addition = f"\n\n## {section_title}\n\n_Generated {stamp}_\n\n{result.strip()}\n"
    backup_file(path)
    _write_note(path, fm, body.rstrip() + addition)


def _append_content_section(
    path: Path, section_title: str, result: str, item: dict[str, Any]
) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    body = _strip_frontmatter(text)
    fm = _parse_frontmatter(text)
    stage_folder = str(fm.get("stage") or item.get("stage") or "00_Ideas")
    fm.update(_note_frontmatter({**fm, **item}, stage_folder))
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    addition = f"\n\n## {section_title}\n\n_Generated {stamp}_\n\n{result.strip()}\n"
    backup_file(path)
    _write_note(path, fm, body.rstrip() + addition)


def _intel_items_for_ideas(limit: int = 8, query: str | None = None) -> list[dict[str, Any]]:
    items = _dash()._load_items("Sector Intel") or []
    if query:
        q = query.lower()
        items = [
            it for it in items
            if q in " ".join(str(v) for v in it.values()).lower()
        ]
    return items[:limit]


def _format_intel_context(items: list[dict[str, Any]]) -> str:
    lines = []
    for i, it in enumerate(items, 1):
        title = it.get("head") or it.get("title") or it.get("headline") or "Untitled signal"
        source = it.get("src") or it.get("source") or "Unknown source"
        date_s = it.get("date") or it.get("updated") or ""
        why = it.get("so") or it.get("why") or it.get("summary") or ""
        lines.append(f"{i}. {title}\n   Source: {source} {date_s}\n   Signal: {why}")
    return "\n".join(lines)


def _fallback_ideas_from_intel(items: list[dict[str, Any]], count: int) -> list[dict[str, str]]:
    ideas = []
    for it in items[:count]:
        title = it.get("head") or it.get("title") or it.get("headline") or "Sector signal"
        source = it.get("src") or it.get("source") or "sector intel"
        ideas.append({
            "title": f"What {title} changes for university leaders",
            "notes": (
                f"Source signal: {title}\nSource: {source}\n"
                f"Why it matters: {it.get('so') or it.get('summary') or 'Not recorded.'}"
            ),
        })
    return ideas


def _ideas_from_agent_text(text: str, count: int) -> list[dict[str, str]]:
    ideas: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        title_match = re.match(
            r"^(?:[-*]|\d+[.)])\s*(?:title:\s*)?[\"']?(.+?)[\"']?$", line, flags=re.I
        )
        label_match = re.match(r"^title:\s*(.+)$", line, flags=re.I)
        if label_match or (title_match and len(ideas) < count and len(line) < 180):
            if current:
                ideas.append(current)
                if len(ideas) >= count:
                    break
            title = (label_match.group(1) if label_match else title_match.group(1)).strip()
            current = {"title": title, "notes": ""}
            continue
        if current:
            current["notes"] = (current["notes"] + "\n" + line).strip()
    if current and len(ideas) < count:
        ideas.append(current)
    return [x for x in ideas if x.get("title")][:count]


@router.get("/deliverables")
async def deliverables(demo: bool = False) -> dict[str, Any]:
    """Real notes only. An empty folder is an empty list and a missing vault is
    an error the page shows; seed items appear only with ?demo=1."""
    if demo:
        return {"items": SEED_DELIVERABLES, "demo": True}
    from ..deliverables import list_items

    return list_items()


@router.get("/content/pipeline")
async def content_pipeline() -> Any:
    pipeline = _load_writing_pipeline()
    if pipeline:
        return pipeline

    items = _dash()._load_items("Content Pipeline")
    if not items:
        return {label: [] for _, label in WRITING_STAGES}
    cols: dict[str, list] = {label: [] for _, label in WRITING_STAGES}
    legacy_map = {
        "Ideas": "Ideas",
        "Drafting": "Drafts",
        "Scheduled": "Editing",
        "Published": "Ready",
    }
    for it in items:
        col = legacy_map.get(str(it.get("col", "Ideas")), "Ideas")
        cols.setdefault(col, [])
        cols[col].append({k: v for k, v in it.items() if k != "col"})
    return cols


@router.post("/content/action", dependencies=[Depends(require_admin)])
async def content_action(req: ContentActionRequest) -> dict[str, Any]:
    action = req.action.strip()
    target_stage = CONTENT_ACTION_STAGE.get(action)
    if not target_stage:
        raise HTTPException(status_code=422, detail=f"unknown content action: {action}")

    from ..wijerco_agent import call_wijerco_agent

    result = await call_wijerco_agent(
        department=req.department or "content_studio",
        query=req.query,
        conversation_history=req.conversation_history,
        subagent=req.subagent,
    )
    answer = result.get("answer") or ""
    if not answer.strip():
        raise HTTPException(status_code=502, detail=result.get("error") or "Agent returned no content")

    note, created = _resolve_content_note(req.item, target_stage)
    note = _move_content_note(note, target_stage, req.item)
    _append_agent_output(note, action, answer, target_stage, req.item)
    persisted_text = note.read_text(encoding="utf-8")
    if answer.strip() not in persisted_text:
        raise HTTPException(status_code=500, detail="Agent output was not persisted to the content note")

    vault = _dash()._vault_root()
    rel = note.relative_to(vault).as_posix() if vault else str(note)
    audit_log("content.action.execute", {
        "action": action,
        "department": req.department,
        "subagent": req.subagent,
        "path": rel,
        "created": created,
    })
    return {
        "ok": True,
        "answer": answer,
        "path": rel,
        "stage": target_stage,
        "created": created,
        "persisted": True,
        "department": result.get("department"),
        "subagent": req.subagent,
        "model": result.get("model_key"),
        "model_label": result.get("model_label"),
        "provider": result.get("provider"),
        "error": result.get("error"),
    }


@router.post("/content/ideas", dependencies=[Depends(require_admin)])
async def create_content_idea(req: ContentIdeaCreateRequest) -> dict[str, Any]:
    item = {
        "t": req.title.strip(),
        "p": req.p,
        "pillar": req.pillar or "Unassigned",
        "audience": req.audience or "Education leaders",
        "intent": req.intent or "Educate",
        "format": req.format or req.p,
        "priority": req.priority,
        "confidence": req.confidence,
        "effort": req.effort,
        "signal": req.signal,
        "evidence": req.evidence,
        "next_action": req.next_action or "Build content brief and find evidence.",
        "source": "Command Centre",
    }
    note, created = _resolve_content_note(item, "00_Ideas")
    if not created:
        raise HTTPException(status_code=409, detail="A writing idea with this path already exists")
    if req.notes:
        _append_agent_output(note, "notes", req.notes, "00_Ideas", item)
    vault = _dash()._vault_root()
    rel = note.relative_to(vault).as_posix() if vault else str(note)
    audit_log("content.idea.create", {"path": rel, "title": req.title})
    return {
        "ok": True,
        "path": rel,
        "item": {**item, "id": rel, "path": rel, "stage": "00_Ideas", "col": "Ideas"},
    }


@router.post("/content/ideas/from-intel", dependencies=[Depends(require_admin)])
async def create_content_ideas_from_intel(req: ContentIntelIdeasRequest) -> dict[str, Any]:
    intel = _intel_items_for_ideas(limit=max(req.count, 8), query=req.source_query)
    if not intel:
        raise HTTPException(status_code=404, detail="No sector intel signals found")
    context = _format_intel_context(intel)
    ideas: list[dict[str, str]] = []
    agent_answer = ""

    if req.use_agent:
        from ..wijerco_agent import call_wijerco_agent

        prompt = (
            "Generate article ideas from these sector-intelligence signals.\n"
            "Return one idea per line. Each line should be a strong article title, followed by a short rationale after a dash.\n"
            f"Audience: {req.audience or 'education leaders'}\n"
            f"Strategic pillar: {req.pillar or 'choose the strongest matching pillar'}\n"
            f"Format: {req.p}\n"
            f"Number of ideas: {req.count}\n\n"
            f"Sector intel:\n{context}"
        )
        result = await call_wijerco_agent(
            department="research_intelligence",
            subagent="insights-strategist",
            query=prompt,
            conversation_history=[],
        )
        agent_answer = result.get("answer") or ""
        ideas = _ideas_from_agent_text(agent_answer, req.count)

    if not ideas:
        ideas = _fallback_ideas_from_intel(intel, req.count)

    created_items = []
    for idea in ideas[: req.count]:
        item = {
            "t": idea["title"],
            "p": req.p,
            "pillar": req.pillar or "Sector intelligence",
            "audience": req.audience or "Education leaders",
            "intent": "Educate",
            "format": req.p,
            "priority": 72,
            "confidence": "Medium",
            "effort": "Medium",
            "signal": "Generated from sector intel",
            "evidence": "Needs source",
            "next_action": "Build content brief and find evidence.",
            "source": "Sector Intel",
        }
        note, _ = _resolve_content_note(item, "00_Ideas")
        notes = (
            f"Generated from sector intelligence.\n\n"
            f"Rationale:\n{idea.get('notes') or 'Not recorded.'}\n\n"
            f"Source signals:\n{context}"
        )
        _append_agent_output(note, "intel", notes, "00_Ideas", item)
        vault = _dash()._vault_root()
        rel = note.relative_to(vault).as_posix() if vault else str(note)
        created_items.append({**item, "id": rel, "path": rel, "stage": "00_Ideas", "col": "Ideas"})

    audit_log("content.ideas.from_intel", {"count": len(created_items), "source_query": req.source_query})
    return {
        "ok": True,
        "items": created_items,
        "agent_answer": agent_answer,
        "source_count": len(intel),
    }


@router.post("/content/assist", dependencies=[Depends(require_admin)])
async def content_assist(req: ContentAssistRequest) -> dict[str, Any]:
    item = req.item or {}
    path, _ = _resolve_content_note(item, str(item.get("stage") or "00_Ideas"))
    text = path.read_text(encoding="utf-8")
    body = _strip_frontmatter(text).strip()
    fm = _parse_frontmatter(text)

    from ..wijerco_agent import call_wijerco_agent

    prompt = (
        "Read the article draft below and produce an actionable improvement plan. "
        "Do not rewrite the whole article. Give concrete edits the writer should make, "
        "including where in the article the issue appears and what kind of change is needed.\n\n"
        f"Action: {req.label}\n"
        f"Action detail: {req.detail}\n"
        f"Title: {item.get('t') or fm.get('title') or path.stem}\n"
        f"Stage: {item.get('stage') or fm.get('stage') or ''}\n"
        f"Audience: {item.get('audience') or fm.get('audience') or 'Not recorded'}\n"
        f"Channel: {item.get('p') or fm.get('p') or 'Not recorded'}\n\n"
        "Return sections:\n"
        "1. Diagnosis\n"
        "2. Priority fixes\n"
        "3. Specific edit instructions\n"
        "4. Suggested replacement hook or sample language, if relevant\n"
        "5. Done-when checklist\n\n"
        f"Article Markdown:\n{body[:12000]}"
    )
    result = await call_wijerco_agent(
        department="content_studio",
        subagent="qa-brand-reviewer",
        query=prompt,
        conversation_history=[],
    )
    answer = result.get("answer") or ""
    if not answer.strip():
        raise HTTPException(
            status_code=502, detail=result.get("error") or "Agent returned no improvement plan"
        )

    section = ASSISTED_ACTION_SECTIONS.get(req.action, f"Improvement Plan - {req.label}")
    _append_content_section(path, section, answer, item)
    persisted_text = path.read_text(encoding="utf-8")
    if answer.strip() not in persisted_text:
        raise HTTPException(
            status_code=500, detail="Improvement plan was not persisted to the content note"
        )

    vault = _dash()._vault_root()
    rel = path.relative_to(vault).as_posix() if vault else str(path)
    audit_log("content.assist.execute", {"action": req.action, "label": req.label, "path": rel})
    return {
        "ok": True,
        "answer": answer,
        "path": rel,
        "persisted": True,
        "model": result.get("model_key"),
        "model_label": result.get("model_label"),
        "provider": result.get("provider"),
        "error": result.get("error"),
    }
