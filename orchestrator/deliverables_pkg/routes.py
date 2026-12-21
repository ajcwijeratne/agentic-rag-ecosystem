"""FastAPI routes for Deliverables CRUD, rendering, actions, approval, and archiving."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import FileResponse

from common.security import audit_log, require_admin

from .. import dashboard as dash
from .. import governance, production
from ..doc_types import DOC_TYPES, get_type, public_types
from .models import (
    ARCHIVE_DIR,
    DRAFTING_STATES,
    DRAWER_ACTIONS,
    FILES_DIR,
    DeliverableAction,
    DeliverableActor,
    DeliverableCreate,
    _MEDIA_TYPES,
    _add_cost,
    _append_note,
    _check_id,
    _facade,
    _files_dir,
    _note_lock,
    _now,
    _one_line,
    _require_folder,
    _today,
    _vault_rel,
)

router = APIRouter(tags=["deliverables"])


@router.get("/deliverables/types")
async def deliverable_types() -> dict[str, Any]:
    return {"items": public_types()}


@router.post("/deliverables", dependencies=[Depends(require_admin)])
async def create_deliverable(req: DeliverableCreate, background: BackgroundTasks) -> dict[str, Any]:
    dl = _facade()
    if req.doc_type not in DOC_TYPES:
        raise HTTPException(status_code=422, detail=f"doc_type must be one of {tuple(DOC_TYPES)}")
    spec = DOC_TYPES[req.doc_type]
    source_id = None
    if spec.get("needs_source"):
        if not req.source_deliverable_id:
            raise HTTPException(
                status_code=422,
                detail="A slide deck is built from an existing deliverable. Pick one.",
            )
        source_id = _check_id(req.source_deliverable_id)
        _p, _fm, body = dl.read_note(source_id)
        if not dl._render_module().split_working_notes(body)[0].strip():
            raise HTTPException(status_code=422, detail="The source deliverable has no document text yet.")
    elif len(req.brief.strip()) < 10:
        raise HTTPException(status_code=422, detail="Write a short brief: what the document is for and who reads it.")

    folder = _require_folder(create=True)
    base = dash._slugify_title(req.title)
    did, k = base, 2
    while (folder / f"{did}.md").exists() or (folder / FILES_DIR / did).exists():
        did, k = f"{base}-{k}", k + 1

    inputs = {
        "deliverable_id": did,
        "doc_type": req.doc_type,
        "brief": req.brief.strip(),
        "client": _one_line(req.client),
        "project": _one_line(req.project),
        "audience": _one_line(req.audience),
        "sources": (req.sources or "").strip(),
        "due": _one_line(req.due, 40),
        "source_deliverable_id": source_id,
    }
    pid = production.create_production(
        req.title.strip(),
        (req.project or req.client or None),
        req.doc_type,
        owner="Command Centre",
        allow_duplicate=True,
    )
    production.update_production(pid, brief={"input": inputs})

    fm = {
        "title": _one_line(req.title, 200),
        "cap": spec["cap"],
        "type": spec["label"],
        "status": "Queued",
        "st": "st-mute",
        "meta": f"{spec['label']} · Queued",
        "deliverable_id": did,
        "doc_type": req.doc_type,
        "production_id": pid,
        "project": inputs["project"],
        "client": inputs["client"],
        "audience": inputs["audience"],
        "due": inputs["due"],
        "source": "Production",
        "source_deliverable": source_id or "",
        "readiness": "Drafting",
        "evidence": "Not checked yet",
        "confidence": "Medium",
        "next_action": "Drafting runs automatically",
        "doc_version": 0,
        "cost_usd": 0.0,
        "gate_status": "none",
        "created_at": _now(),
        "updated_at": _now(),
    }
    fm = {k: v for k, v in fm.items() if v not in ("", None)}
    brief_note = f"### Brief, {_today()}\n\n{inputs['brief'] or 'Built from ' + str(source_id)}"
    if inputs["sources"]:
        brief_note += f"\n\nSources to use:\n\n{inputs['sources']}"
    dr = dl._render_module()
    placeholder = (
        f"# {req.title.strip()}\n\n"
        "_Drafting has not finished. This note becomes the document once the draft is written._\n"
    )
    dash._write_note(folder / f"{did}.md", fm, dr.join_working_notes(placeholder, brief_note))
    audit_log(
        "deliverable.create",
        {"deliverable_id": did, "production_id": pid, "doc_type": req.doc_type, "actor": req.actor},
    )
    if req.run:
        background.add_task(dl.run_pipeline, did, req.actor)
    return {"ok": True, "item": dl.public_item(did, fm), "production_id": pid, "running": req.run}


@router.get("/deliverables/{did}")
async def get_deliverable(did: str) -> dict[str, Any]:
    dl = _facade()
    path, fm, body = dl.read_note(did)
    doc_md, notes = dl._render_module().split_working_notes(body)
    pid = fm.get("production_id")
    prod = production.get_production(str(pid)) if pid else None
    summary = None
    gates: dict[str, Any] = {"pending": [], "approvals": []}
    if prod:
        summary = {
            "production_id": prod["production_id"],
            "state": prod.get("state"),
            "format": prod.get("format"),
            "review": prod.get("review") or {},
            "events": [
                {k: e.get(k) for k in ("at", "from_state", "to_state", "actor", "note")}
                for e in (prod.get("events") or [])[-30:]
            ],
        }
        gates = {
            "pending": governance.pending_gates(prod) if prod.get("state") == "review" else [],
            "approvals": governance.list_approvals(target_id=prod["production_id"], limit=10),
        }
    vault = dash._vault_root()
    uri = None
    if vault:
        rel = _vault_rel(path)
        uri = f"obsidian://open?vault={quote(vault.name)}&file={quote(rel[:-3] if rel.endswith('.md') else rel)}"
    return {
        "item": dl.public_item(did, fm),
        "body": doc_md,
        "working_notes": notes,
        "versions": dl.versions(did),
        "production": summary,
        "gates": gates,
        "running": did in dl._RUNNING,
        "obsidian_uri": uri,
        "path": _vault_rel(path),
    }


@router.post("/deliverables/{did}/render", dependencies=[Depends(require_admin)])
async def rerender_deliverable(did: str, req: DeliverableActor | None = None) -> dict[str, Any]:
    dl = _facade()
    actor = (req.actor if req else None) or "operator"
    _path, fm, body = dl.read_note(did)
    if did in dl._RUNNING:
        raise HTTPException(status_code=409, detail="Drafting is still running. Wait for it to reach review.")
    prod = production.get_production(str(fm["production_id"])) if fm.get("production_id") else None
    if prod and prod.get("state") in ("publish", "measure"):
        raise HTTPException(
            status_code=409,
            detail="This version is approved and locked. Create a new deliverable to change it.",
        )
    if prod and prod.get("state") in ("idea", "brief", "research", "outline"):
        raise HTTPException(status_code=409, detail="There is no draft to render yet.")
    if not dl._render_module().split_working_notes(body)[0].strip():
        raise HTTPException(status_code=422, detail="The note has no document text to render.")
    try:
        rendered = await asyncio.to_thread(dl.render_version, did, final=False)
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"Renderer unavailable on this machine: {exc}")
    if prod:
        production.record_event(
            prod["production_id"],
            prod["state"],
            prod["state"],
            actor,
            f"re-rendered v{rendered['version']} from the note",
        )
        if prod.get("state") == "review":
            dl.update_note(
                did,
                {
                    "status": "Awaiting approval",
                    "st": "st-warn",
                    "readiness": "Awaiting approval",
                    "gate_status": "pending",
                },
            )
    audit_log("deliverable.render", {"deliverable_id": did, "version": rendered["version"], "actor": actor})
    return {
        "ok": True,
        **{k: rendered[k] for k in ("version", "file")},
        "render": rendered["render"],
        "versions": dl.versions(did),
    }


@router.get("/deliverables/{did}/file/{version}")
async def download_deliverable(did: str, version: int, fmt: str = "docx") -> FileResponse:
    fmt = fmt.lower()
    if fmt not in _MEDIA_TYPES:
        raise HTTPException(status_code=422, detail="fmt must be docx, pptx or pdf")
    path = _files_dir(did) / f"{did}-v{int(version)}.{fmt}"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(str(path), media_type=_MEDIA_TYPES[fmt], filename=path.name)


@router.post("/deliverables/{did}/action", dependencies=[Depends(require_admin)])
async def deliverable_action(did: str, req: DeliverableAction) -> dict[str, Any]:
    dl = _facade()
    spec = DRAWER_ACTIONS.get(req.action)
    if not spec:
        raise HTTPException(status_code=422, detail=f"action must be one of {tuple(DRAWER_ACTIONS)}")
    _path, fm, body = dl.read_note(did)
    doc_md = dl._render_module().split_working_notes(body)[0]
    meta = "\n".join(
        f"{k}: {fm.get(k)}"
        for k in ("title", "type", "cap", "client", "audience", "status", "evidence")
        if fm.get(k)
    )
    query = (
        f"Deliverable metadata:\n{meta}\n\nDocument:\n{doc_md[:14000] or '(no document text recorded)'}\n\n"
        "Use only the document and metadata above. Do not invent names, clients, dates, evidence, approvals "
        "or correspondence. If something is not recorded, say so.\n\n" + spec["ask"]
    )
    try:
        answer, cost = await dl._agent(spec["department"], spec["subagent"], query)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Agent unavailable: {exc}")
    dl.update_note(
        did,
        {"cost_usd": _add_cost(fm, cost)},
        body=_append_note(f"{spec['label']} by {spec['department']}/{spec['subagent']}", answer),
    )
    return {"ok": True, "output": answer, "saved": True, "cost_usd": cost}


@router.post("/deliverables/{did}/request-approval", dependencies=[Depends(require_admin)])
async def request_approval(did: str) -> dict[str, Any]:
    dl = _facade()
    _path, fm, _body = dl.read_note(did)
    prod = production.get_production(str(fm.get("production_id") or ""))
    if not prod:
        raise HTTPException(status_code=409, detail="Only generated deliverables go through approval.")
    state = prod.get("state")
    if state in ("publish", "measure"):
        return {"ok": True, "already_approved": True}
    if state != "review":
        raise HTTPException(status_code=409, detail="Still drafting. Approval opens once the quality review is done.")
    dl.update_note(
        did,
        {
            "gate_status": "pending",
            "status": "Awaiting approval",
            "readiness": "Awaiting approval",
            "approval_requested_at": _now(),
        },
    )
    spec = get_type(prod["format"])
    await dl._notify(
        "Deliverable approval requested",
        f"{prod.get('title')} ({spec['label']}) is waiting for your approval. Use the Deliverables drawer or /pending.",
    )
    return {"ok": True, "pending": governance.pending_gates(prod)}


@router.post("/deliverables/{did}/run", dependencies=[Depends(require_admin)])
async def continue_drafting(
    did: str,
    background: BackgroundTasks,
    req: DeliverableActor | None = None,
) -> dict[str, Any]:
    dl = _facade()
    _path, fm, _body = dl.read_note(did)
    prod = production.get_production(str(fm.get("production_id") or ""))
    if not prod:
        raise HTTPException(status_code=409, detail="This note is not a generated deliverable.")
    if prod.get("state") not in DRAFTING_STATES:
        raise HTTPException(status_code=409, detail="Drafting is already complete.")
    if did in dl._RUNNING:
        return {"ok": True, "running": True}
    dl.update_note(did, {"status": "Drafting", "st": "st-warn", "readiness": "Drafting", "last_error": None})
    background.add_task(dl.run_pipeline, did, (req.actor if req else None) or "operator")
    return {"ok": True, "running": True}


@router.post("/deliverables/{did}/archive", dependencies=[Depends(require_admin)])
async def archive_deliverable(did: str, req: DeliverableActor | None = None) -> dict[str, Any]:
    dl = _facade()
    actor = (req.actor if req else None) or "operator"
    path, fm, _body = dl.read_note(did)
    if did in dl._RUNNING:
        raise HTTPException(status_code=409, detail="Drafting is still running.")
    folder = _require_folder()
    archive = folder / ARCHIVE_DIR
    archive.mkdir(parents=True, exist_ok=True)
    target = archive / path.name
    k = 2
    while target.exists():
        target = archive / f"{path.stem}-{k}.md"
        k += 1
    with _note_lock(did):
        path.replace(target)
    prod = production.get_production(str(fm.get("production_id") or "")) if fm.get("production_id") else None
    if prod and prod.get("state") not in ("publish", "measure", "cancelled"):
        production.transition(prod["production_id"], "cancelled", actor, "archived from Deliverables")
    audit_log("deliverable.archive", {"deliverable_id": did, "to": _vault_rel(target), "actor": actor})
    return {"ok": True, "archived_to": _vault_rel(target)}
