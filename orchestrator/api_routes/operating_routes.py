"""Production pipeline, governance approval gates, and autonomous operating layer routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from common.security import require_admin
from publishers import service as publication_service

router = APIRouter()


def _main():
    from .. import main as _m

    return _m


class ProductionGenerateRequest(BaseModel):
    capability: str
    brief: dict[str, Any] = Field(default_factory=dict)
    tool: str | None = None
    source_assets: list[str] | None = None
    rights: str = "owned"
    meta: dict[str, Any] = Field(default_factory=dict)


class ProductionGeneratePlanRequest(BaseModel):
    capabilities: list[str] | None = None
    include_video: bool = False
    max_jobs: int = 20
    dry_run: bool = False
    actor: str = "operator"


class ProductionCreateRequest(BaseModel):
    title: str = Field(..., min_length=1)
    project: str | None = None
    format: str
    owner: str | None = None
    publish_targets: list[Any] = Field(default_factory=list)


class ProductionTransitionRequest(BaseModel):
    to_state: str
    note: str = ""
    actor: str = "operator"


class ProductionActionRequest(BaseModel):
    action: str
    actor: str = "operator"


class ProductionHandoffRequest(BaseModel):
    actor: str = "operator"
    note: str = ""


class ProductionPublishRequest(BaseModel):
    channel: str
    actor: str = "operator"
    options: dict[str, Any] = Field(default_factory=dict)


class GovernanceApproveRequest(BaseModel):
    gate: str
    target_id: str
    note: str = ""
    actor: str = "operator"
    status: str = "approved"


class OperatingPlanCreateRequest(BaseModel):
    title: str = Field(..., min_length=1)
    project: str | None = None
    goal: str | None = None
    owner: str | None = None
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class OperatingPlanGenerateRequest(BaseModel):
    goal: str = Field(..., min_length=1)
    title: str | None = None
    project: str | None = None
    owner: str | None = None
    workflow: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    create: bool = True


class OperatingPlanPatchRequest(BaseModel):
    title: str | None = None
    project: str | None = None
    goal: str | None = None
    status: str | None = None
    owner: str | None = None
    meta: dict[str, Any] | None = None


class PlanCancelRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


class OperatingTaskCreateRequest(BaseModel):
    plan_id: str | None = None
    title: str = Field(..., min_length=1)
    type: str = "manual"
    status: str = "todo"
    assignee: str | None = None
    priority: int = 3
    due: str | None = None
    target_id: str | None = None
    note: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class OperatingTaskPatchRequest(BaseModel):
    title: str | None = None
    type: str | None = None
    status: str | None = None
    assignee: str | None = None
    priority: int | None = None
    due: str | None = None
    target_id: str | None = None
    note: str | None = None
    meta: dict[str, Any] | None = None


class ProjectMemoryRequest(BaseModel):
    project: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    source: str = "operator"
    meta: dict[str, Any] = Field(default_factory=dict)


class ObsidianPlanSyncRequest(BaseModel):
    overwrite: bool = True


class ObsidianImportRequest(BaseModel):
    project: str = Field(..., min_length=1)
    limit: int = 20


@router.get("/production")
async def list_production(state: str | None = None, project: str | None = None, limit: int = 200):
    return {
        "items": _main().production_store.list_productions(state=state, project=project, limit=limit)
    }


@router.get("/production/board")
async def production_board():
    return _main().production_store.board()


@router.get("/production/intelligence")
async def production_intelligence():
    return _main().production_store.intelligence()


@router.post("/production", dependencies=[Depends(require_admin)])
async def create_production(req: ProductionCreateRequest):
    ps = _main().production_store
    try:
        pid = ps.create_production(
            req.title, req.project, req.format, req.owner, req.publish_targets
        )
    except ps.DuplicateProduction as dup:
        raise HTTPException(
            status_code=409,
            detail={"message": str(dup), "production_id": dup.existing.get("production_id")},
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ps.get_production(pid)


@router.get("/production/{production_id}")
async def get_production(production_id: str):
    prod = _main().production_store.get_production(production_id)
    if not prod:
        raise HTTPException(status_code=404, detail="production not found")
    return prod


@router.post("/production/{production_id}/generate", dependencies=[Depends(require_admin)])
async def generate_for_production(production_id: str, req: ProductionGenerateRequest):
    try:
        return _main().production_media_store.generate_one_for_production(
            production_id,
            capability=req.capability,
            brief=req.brief,
            tool=req.tool,
            source_assets=req.source_assets,
            rights=req.rights,
            meta=req.meta,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="production not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/production/{production_id}/generate-plan", dependencies=[Depends(require_admin)])
async def generate_plan_for_production(production_id: str, req: ProductionGeneratePlanRequest):
    try:
        return _main().production_media_store.generate_plan_for_production(
            production_id,
            capabilities=req.capabilities,
            include_video=req.include_video,
            max_jobs=req.max_jobs,
            dry_run=req.dry_run,
            actor=req.actor,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="production not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/production/{production_id}/advance", dependencies=[Depends(require_admin)])
async def advance_production(production_id: str, actor: str = "operator"):
    try:
        return await _main().production_store.advance(production_id, actor=actor)
    except KeyError:
        raise HTTPException(status_code=404, detail="production not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/production/{production_id}/action", dependencies=[Depends(require_admin)])
async def run_production_action(production_id: str, req: ProductionActionRequest):
    try:
        return await _main().production_store.run_action(production_id, req.action, actor=req.actor)
    except KeyError:
        raise HTTPException(status_code=404, detail="production not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/production/{production_id}/transition", dependencies=[Depends(require_admin)])
async def transition_production(production_id: str, req: ProductionTransitionRequest):
    m = _main()
    prod = m.production_store.get_production(production_id)
    if not prod:
        raise HTTPException(status_code=404, detail="production not found")
    pending = m.governance_store.pending_gates(prod, req.to_state)
    if pending:
        return {
            "blocked": True,
            "gate": pending[0]["gate"],
            "pending": pending,
            "production": prod,
        }
    try:
        return m.production_store.transition(production_id, req.to_state, req.actor, req.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/production/{production_id}/handoff", dependencies=[Depends(require_admin)])
async def handoff_production(production_id: str, req: ProductionHandoffRequest):
    m = _main()
    prod = m.production_store.get_production(production_id)
    if not prod:
        raise HTTPException(status_code=404, detail="production not found")
    if prod.get("state") not in ("publish", "measure"):
        raise HTTPException(
            status_code=422, detail="production must be published before deliverable handoff"
        )
    try:
        deliverable = m.create_deliverable_from_production(prod, actor=req.actor, note=req.note)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    memory = None
    if prod.get("project"):
        memory_id = m.operating_store.add_project_memory(
            prod["project"],
            f"Production deliverable created: {prod.get('title')} ({prod.get('format')}). "
            f"Production ID: {production_id}.",
            source="production_handoff",
            meta={"production_id": production_id, "deliverable_path": deliverable.get("path")},
        )
        memory = {"memory_id": memory_id}
    m.production_store.record_event(
        production_id,
        prod.get("state"),
        prod.get("state"),
        req.actor,
        f"deliverable handoff: {deliverable.get('path')}",
    )
    return {
        "ok": True,
        "production": m.production_store.get_production(production_id),
        "deliverable": deliverable,
        "memory": memory,
    }


@router.post("/production/{production_id}/publish", dependencies=[Depends(require_admin)])
async def publish_production(production_id: str, req: ProductionPublishRequest):
    try:
        return await publication_service.publish(
            production_id, req.channel, actor=req.actor, options=req.options
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="production not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/governance/pending")
async def governance_pending():
    return _main().governance_store.pending()


@router.get("/governance/approvals")
async def governance_approvals(target_id: str | None = None, limit: int = 200):
    return {"items": _main().governance_store.list_approvals(target_id=target_id, limit=limit)}


@router.post("/governance/approve", dependencies=[Depends(require_admin)])
async def governance_approve(req: GovernanceApproveRequest):
    try:
        return _main().governance_store.approve(
            req.gate, req.target_id, req.actor, req.note, req.status
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/productions/{production_id}/preview")
async def production_preview(production_id: str):
    """Stream the newest rendered video for a production before clearing its gate."""
    m = _main()
    prod = m.production_store.get_production(production_id)
    if not prod:
        raise HTTPException(status_code=404, detail="production not found")
    preview = m.governance_store._preview_asset(prod)
    if not preview:
        raise HTTPException(status_code=404, detail="no video preview available")
    return FileResponse(
        preview["path"], media_type="video/mp4", filename=Path(preview["path"]).name
    )


@router.get("/operating/overview")
async def operating_overview():
    return _main().operating_store.overview()


@router.post("/operating/plans/{plan_id}/activate", dependencies=[Depends(require_admin)])
async def operating_activate_plan(plan_id: str):
    """Approve a proposed weekly plan: set it active and release its tasks."""
    try:
        return _main().operating_store.activate_plan(plan_id, actor="cockpit")
    except KeyError:
        raise HTTPException(status_code=404, detail="plan not found")


@router.post("/operating/plans/{plan_id}/cancel", dependencies=[Depends(require_admin)])
async def operating_cancel_plan(plan_id: str, req: PlanCancelRequest | None = None):
    """Retire a plan: archive it and cancel its open tasks. Completed tasks stay."""
    try:
        return _main().operating_store.cancel_plan(
            plan_id, actor="cockpit", reason=(req.reason if req else "")
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="plan not found")


@router.get("/operating/daily-brief")
async def operating_daily_brief():
    return _main().operating_store.daily_brief()


@router.get("/operating/plans")
async def operating_plans(status: str | None = None, project: str | None = None, limit: int = 100):
    return {"items": _main().operating_store.list_plans(status=status, project=project, limit=limit)}


@router.post("/operating/plans", dependencies=[Depends(require_admin)])
async def operating_create_plan(req: OperatingPlanCreateRequest):
    ops = _main().operating_store
    try:
        plan_id = ops.create_plan(
            req.title,
            project=req.project,
            goal=req.goal,
            owner=req.owner,
            tasks=req.tasks,
            meta=req.meta,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ops.get_plan(plan_id)


@router.post("/operating/plans/generate", dependencies=[Depends(require_admin)])
async def operating_generate_plan(req: OperatingPlanGenerateRequest):
    try:
        return _main().operating_store.generate_plan_from_goal(
            req.goal,
            title=req.title,
            project=req.project,
            owner=req.owner,
            workflow=req.workflow,
            context=req.context,
            create=req.create,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/operating/next-action")
async def operating_next_action(plan_id: str | None = None, project: str | None = None):
    return _main().operating_store.recommend_next_action(plan_id=plan_id, project=project)


@router.get("/operating/projects/obsidian-status")
async def operating_obsidian_status():
    try:
        return _main().obsidian_projects_store.status()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/operating/plans/{plan_id}/sync-obsidian", dependencies=[Depends(require_admin)])
async def operating_sync_plan_obsidian(plan_id: str, req: ObsidianPlanSyncRequest):
    try:
        return _main().obsidian_projects_store.sync_plan(plan_id, overwrite=req.overwrite)
    except KeyError:
        raise HTTPException(status_code=404, detail="plan not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/operating/projects/import-obsidian", dependencies=[Depends(require_admin)])
async def operating_import_obsidian(req: ObsidianImportRequest):
    try:
        return _main().obsidian_projects_store.import_project_notes(req.project, limit=req.limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/operating/plans/{plan_id}")
async def operating_get_plan(plan_id: str):
    plan = _main().operating_store.get_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="plan not found")
    return plan


@router.patch("/operating/plans/{plan_id}", dependencies=[Depends(require_admin)])
async def operating_patch_plan(plan_id: str, req: OperatingPlanPatchRequest):
    ops = _main().operating_store
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="no fields to update")
    try:
        ok = ops.update_plan(plan_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="plan not found")
    return ops.get_plan(plan_id)


@router.get("/operating/tasks")
async def operating_tasks(
    plan_id: str | None = None,
    status: str | None = None,
    project: str | None = None,
    limit: int = 200,
):
    return {
        "items": _main().operating_store.list_tasks(
            plan_id=plan_id, status=status, project=project, limit=limit
        )
    }


@router.post("/operating/tasks", dependencies=[Depends(require_admin)])
async def operating_create_task(req: OperatingTaskCreateRequest):
    ops = _main().operating_store
    try:
        task_id = ops.add_task(
            req.plan_id,
            req.title,
            type=req.type,
            status=req.status,
            assignee=req.assignee,
            priority=req.priority,
            due=req.due,
            target_id=req.target_id,
            note=req.note,
            meta=req.meta,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="plan not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"task_id": task_id, "items": ops.list_tasks(plan_id=req.plan_id, limit=500)}


@router.patch("/operating/tasks/{task_id}", dependencies=[Depends(require_admin)])
async def operating_patch_task(task_id: str, req: OperatingTaskPatchRequest):
    ops = _main().operating_store
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="no fields to update")
    try:
        ok = ops.update_task(task_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="task not found")
    return {"items": ops.list_tasks(limit=500)}


@router.post("/operating/sync-approvals", dependencies=[Depends(require_admin)])
async def operating_sync_approvals():
    return {"items": _main().operating_store.sync_approval_tasks()}


@router.post("/operating/sync-productions", dependencies=[Depends(require_admin)])
async def operating_sync_productions():
    return {"items": _main().operating_store.sync_production_tasks()}


@router.get("/operating/project-memory")
async def operating_project_memory(
    project: str | None = None, limit: int = 100, include_evidence: bool = False
):
    return {
        "items": _main().operating_store.list_project_memory(
            project=project, limit=limit, include_evidence=include_evidence
        )
    }


@router.post("/operating/project-memory", dependencies=[Depends(require_admin)])
async def operating_add_project_memory(req: ProjectMemoryRequest):
    ops = _main().operating_store
    memory_id = ops.add_project_memory(
        req.project,
        req.content,
        source=req.source,
        meta=req.meta,
    )
    return {"memory_id": memory_id, "items": ops.list_project_memory(project=req.project)}
