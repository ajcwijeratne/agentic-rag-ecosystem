"""State-machine advancement, cross-process locking, subagent execution, and notifications."""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any

from ..doc_types import DOC_FORMATS
from .qa import _own_part, _slice_ready
from .store import _facade

logger = logging.getLogger(__name__)


async def call_wijerco_agent(**kwargs):
    from ..wijerco_agent import call_wijerco_agent as _call_wijerco_agent

    return await _call_wijerco_agent(**kwargs)


def _merge_slice(existing: Any, output: dict, from_state: str, to_state: str, subagent: str) -> dict:
    base = existing if isinstance(existing, dict) else {}
    key = "outline" if to_state == "outline" else ("draft" if to_state == "draft" else subagent.replace("-", "_"))
    if not base:
        return output
    merged = dict(base)
    merged[key] = output
    return merged


def _agent_query(prod: dict, from_state: str, to_state: str, subagent: str) -> str:
    record = {k: v for k, v in prod.items() if k not in ("events", "intelligence")}
    return (
        f"Advance this content production from {from_state} to {to_state}.\n"
        f"Subagent: {subagent}.\n"
        "Return JSON that matches your role contract. Return only your own work "
        "for this stage; do not repeat the production record.\n\n"
        f"Production record:\n{json.dumps(record, ensure_ascii=False, indent=2)}"
    )


async def _run_agent(prod: dict, from_state: str, to_state: str, subagent: str) -> dict:
    f = _facade()
    result = await f.call_wijerco_agent(
        department="content_studio",
        query=_agent_query(prod, from_state, to_state, subagent),
        rag_context=[],
        conversation_history=[],
        subagent=subagent,
    )
    return f._parse_agent_output(result.get("answer") if isinstance(result, dict) else result)


async def _ping_blocked(production_id: str, gate: str) -> None:
    notifier_url = os.getenv("NOTIFIER_URL", "http://localhost:8004")
    try:
        import httpx

        async with httpx.AsyncClient() as client:
            await client.post(
                f"{notifier_url}/notify",
                json={
                    "title": "Production gate needs approval",
                    "body": f"{gate} is blocking production {production_id}",
                    "tags": ["production", "governance"],
                },
                timeout=5.0,
            )
    except Exception as exc:
        logger.debug("Blocked production notification failed for %s: %s", production_id, exc)


def _try_lock(production_id: str, holder: str) -> bool:
    """Take the cross-process advance lock for a production through media.db."""
    f = _facade()
    now = time.time()
    with f._db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT until FROM production_locks WHERE production_id=?",
            (production_id,),
        ).fetchone()
        if row and float(row["until"]) > now:
            return False
        conn.execute(
            "INSERT OR REPLACE INTO production_locks (production_id, holder, until) VALUES (?,?,?)",
            (production_id, holder, now + f._LOCK_TTL_SEC),
        )
    return True


def _release_lock(production_id: str, holder: str) -> None:
    f = _facade()
    try:
        with f._db() as conn:
            conn.execute(
                "DELETE FROM production_locks WHERE production_id=? AND holder=?",
                (production_id, holder),
            )
    except Exception as exc:
        logger.warning("Failed to release production lock for %s: %s", production_id, exc)


async def advance(production_id: str, actor: str = "operator") -> dict:
    """Advance a production by one state under a per-production lock."""
    f = _facade()
    holder = uuid.uuid4().hex
    if not f._try_lock(production_id, holder):
        prod = f.get_production(production_id)
        if not prod:
            raise KeyError("production not found")
        return {
            "busy": True,
            "production": prod,
            "agent_output": [],
            "detail": "Another step for this production is already running.",
        }
    try:
        return await f._advance(production_id, actor)
    finally:
        f._release_lock(production_id, holder)


async def _advance(production_id: str, actor: str = "operator") -> dict:
    from media import render as render_service

    from .. import governance

    f = _facade()
    prod = f.get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    if prod.get("format") in DOC_FORMATS:
        from ..deliverables import advance_document

        return await advance_document(production_id, actor=actor)
    state = prod["state"]
    idx = f.STATE_ORDER[state]
    if idx >= len(f.STATES) - 1:
        return {"production": prod, "agent_output": {}, "done": True}
    next_state = f.STATES[idx + 1]

    held = f.placeholders_in(prod)
    if held:
        return {
            "blocked": True,
            "gate": None,
            "reason": "placeholders",
            "placeholders": held,
            "production": prod,
            "agent_output": [],
            "detail": (
                "Unfilled template text: "
                + ", ".join(held)
                + ". Nothing moves on until it is filled. Cancel the production, or move it on by hand "
                "if the brackets are meant to stay."
            ),
        }

    agent_outputs: list[dict[str, Any]] = []
    if next_state == "publish" and not _slice_ready(prod.get("review")):
        output = _own_part(
            await f._run_agent(prod, "render", "review", "qa-brand-reviewer"),
            "review",
            prod.get("review"),
        )
        f.update_production(
            production_id,
            review=_merge_slice(prod.get("review"), output, "render", "review", "qa-brand-reviewer"),
        )
        prod = f.get_production(production_id) or prod
        agent_outputs.append({"subagent": "qa-brand-reviewer", "field": "review", "output": output})

    pending = governance.pending_gates(prod, next_state)
    if pending:
        await f._ping_blocked(production_id, pending[0]["gate"])
        return {
            "blocked": True,
            "gate": pending[0]["gate"],
            "pending": pending,
            "production": prod,
            "agent_output": agent_outputs,
        }

    for subagent, field in f._TRANSITION_AGENTS.get((state, next_state), []):
        current = prod.get(field) or {}
        output = _own_part(await f._run_agent(prod, state, next_state, subagent), field, current)
        f.update_production(
            production_id,
            **{field: _merge_slice(current, output, state, next_state, subagent)},
        )
        prod = f.get_production(production_id) or prod
        agent_outputs.append({"subagent": subagent, "field": field, "output": output})

    if state == "asset_plan" and next_state == "render":
        render_result = render_service.render(production_id, prod["format"], f._render_props(prod))
        if render_result.get("asset_id"):
            linked = list(prod.get("linked_assets") or [])
            linked.append(render_result["asset_id"])
            f.update_production(production_id, linked_assets=linked)
        agent_outputs.append({"subagent": "render-service", "field": "linked_assets", "output": render_result})

    updated = f.transition(production_id, next_state, actor, f"advanced from {state}")
    if next_state == "publish" and updated.get("publish_targets"):
        from publishers import service as publication_service

        publication_results = await publication_service.publish_targets(updated, actor=actor)
        agent_outputs.append({
            "subagent": "publication-service",
            "field": "publications",
            "output": publication_results,
        })
    return {"production": updated, "agent_output": agent_outputs}


async def run_action(production_id: str, action: str, actor: str = "operator") -> dict:
    f = _facade()
    action_key = (action or "").strip().lower()
    if action_key not in f.ACTION_DEFINITIONS:
        raise ValueError(f"action must be one of {tuple(f.ACTION_DEFINITIONS)}")
    prod = f.get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    spec = f.ACTION_DEFINITIONS[action_key]
    if prod.get("state") != spec["from"]:
        raise ValueError(
            f"{spec['label']} can only run from {spec['from']}; "
            f"production is currently {prod.get('state')}"
        )
    result = await f.advance(production_id, actor=actor)
    result["action"] = {"key": action_key, **spec}
    return result


def _render_props(prod: dict) -> dict:
    from media import render as render_service

    return render_service.build_props(prod)
