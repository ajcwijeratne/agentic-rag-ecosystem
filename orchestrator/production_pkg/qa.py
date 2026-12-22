"""Quality checks, store-once echo stripping, placeholder detection, board, and intelligence."""

from __future__ import annotations

import json
import logging
from typing import Any

from ..doc_types import DOC_FORMATS
from .store import (
    JSON_FIELDS,
    STATES,
    STATE_ORDER,
    _DOC_NEXT_ACTIONS,
    _NEXT_ACTIONS,
    _facade,
)

logger = logging.getLogger(__name__)

_RECORD_KEYS = JSON_FIELDS | {
    "production_id",
    "title",
    "project",
    "format",
    "state",
    "owner",
    "created_at",
    "updated_at",
    "events",
    "intelligence",
}
_ECHO_MARKERS = frozenset({
    "production_id",
    "format",
    "state",
    "created_at",
    "updated_at",
    "events",
    "intelligence",
    "linked_assets",
    "publish_targets",
    "gates",
})
_STAGE_SLICES = ("brief", "research", "script", "asset_plan", "edit_plan", "review")
_PLACEHOLDER_SLICES = ("brief", "research", "script", "asset_plan", "edit_plan")


def _slice_ready(value: Any) -> bool:
    if isinstance(value, dict):
        return any(v not in ({}, [], "", None) for v in value.values())
    if isinstance(value, list):
        return bool(value)
    return bool(value)


def _asset_status(prod: dict[str, Any]) -> str:
    linked = prod.get("linked_assets") or []
    if linked:
        return f"{len(linked)} linked"
    if _slice_ready(prod.get("asset_plan")):
        return "planned"
    return "none"


def _priority(prod: dict[str, Any], pending_gates: list[dict[str, Any]]) -> int:
    state = prod.get("state") or "idea"
    base = 48 + (STATE_ORDER.get(state, 0) * 5)
    if state in {"review", "render"}:
        base += 12
    if pending_gates:
        base += 10
    if _slice_ready(prod.get("research")):
        base += 4
    if prod.get("project"):
        base += 4
    return max(1, min(100, base))


def _intelligence(prod: dict[str, Any]) -> dict[str, Any]:
    state = prod.get("state") or "idea"
    if state == "cancelled":
        label, actor, reason = _NEXT_ACTIONS["cancelled"]
        return {
            "next_action": label,
            "next_actor": actor,
            "next_reason": reason,
            "next_state": None,
            "gate_status": "cancelled",
            "pending_gates": [],
            "asset_status": _asset_status(prod),
            "missing_slices": [],
            "readiness": "cancelled",
            "confidence": "n/a",
            "priority": 0,
        }
    is_doc = prod.get("format") in DOC_FORMATS
    actions = _DOC_NEXT_ACTIONS if is_doc else _NEXT_ACTIONS
    label, actor, reason = actions.get(state, ("Review production", "operator", "Check the production state."))
    next_state = STATES[min(STATE_ORDER.get(state, 0) + 1, len(STATES) - 1)] if state in STATE_ORDER else state
    if is_doc and state in ("draft", "asset_plan"):
        next_state = "render"
    pending_gates: list[dict[str, Any]] = []
    try:
        from .. import governance

        pending_gates = governance.pending_gates(prod, next_state)
    except Exception as exc:
        logger.debug("governance.pending_gates check failed for %s: %s", prod.get("production_id"), exc)
        pending_gates = []
    slices = (
        ("brief", "research", "script", "edit_plan", "review")
        if is_doc
        else ("brief", "research", "script", "asset_plan", "edit_plan", "review")
    )
    missing = [key for key in slices if not _slice_ready(prod.get(key))]
    readiness = "blocked" if pending_gates else "ready" if state in {"publish", "measure"} else "in_progress"
    confidence = "High" if len(missing) <= 2 else "Medium" if len(missing) <= 4 else "Low"
    return {
        "next_action": label,
        "next_actor": actor,
        "next_reason": reason,
        "next_state": next_state,
        "gate_status": "blocked" if pending_gates else "clear",
        "pending_gates": pending_gates,
        "asset_status": _asset_status(prod),
        "missing_slices": missing,
        "readiness": readiness,
        "confidence": confidence,
        "priority": _priority(prod, pending_gates),
    }


def _parse_agent_output(text: Any) -> dict:
    if isinstance(text, dict):
        if "answer" in text and isinstance(text["answer"], str):
            return _parse_agent_output(text["answer"])
        return text
    raw = str(text or "").strip()
    if not raw:
        return {"_raw": ""}
    fenced = raw
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) >= 3:
            fenced = parts[1].strip()
            if fenced.lower().startswith("json"):
                fenced = fenced[4:].strip()
    try:
        return json.loads(fenced)
    except Exception as exc:
        logger.debug("production agent output JSON parse fell back to raw text: %s", exc)
        return {"_raw": raw}


def _is_echo(value: Any) -> bool:
    return isinstance(value, dict) and len(_ECHO_MARKERS & value.keys()) >= 3


def _own_part(value: Any, field: str, current: Any = None) -> Any:
    """What an agent actually produced for `field`, with echoes of the record removed."""
    if isinstance(value, list):
        return [_own_part(v, field, None) for v in value]
    if not isinstance(value, dict):
        return value
    if not _is_echo(value):
        return {k: _own_part(v, field, None) for k, v in value.items()}
    own: dict[str, Any] = {}
    new = value.get(field)
    if isinstance(new, dict):
        before = current if isinstance(current, dict) else {}
        for k, v in _own_part(new, field, None).items():
            if before.get(k) != v:
                own[k] = v
    elif new not in (None, "", [], {}):
        own[field] = _own_part(new, field, None)
    for k, v in value.items():
        if k not in _RECORD_KEYS:
            own[k] = _own_part(v, field, None)
    return own


def compact_production(production_id: str, apply: bool = False) -> dict[str, Any]:
    """Remove nested copies of the record from a stored production's stages."""
    f = _facade()
    prod = f.get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    before = {s: len(json.dumps(prod.get(s) or {}, ensure_ascii=False)) for s in _STAGE_SLICES}
    compacted = {s: _own_part(prod.get(s) or {}, s) for s in _STAGE_SLICES}
    after = {s: len(json.dumps(compacted[s], ensure_ascii=False)) for s in _STAGE_SLICES}
    changed = {s: compacted[s] for s in _STAGE_SLICES if after[s] != before[s]}
    if apply and changed:
        f.update_production(production_id, **changed)
    return {
        "production_id": production_id,
        "title": prod.get("title"),
        "applied": bool(apply and changed),
        "bytes_before": sum(before.values()),
        "bytes_after": sum(after.values()),
        "slices": {s: [before[s], after[s]] for s in _STAGE_SLICES if before[s] != after[s]},
    }


def placeholders_in(prod: dict) -> list[str]:
    """Unfilled template text in a production's working stages."""
    from ..placeholders import find

    return find({s: prod.get(s) for s in _PLACEHOLDER_SLICES})


def board() -> dict[str, list[dict[str, str]]]:
    f = _facade()
    columns: dict[str, list[dict[str, Any]]] = {
        "Ideas": [],
        "Drafting": [],
        "In Production": [],
        "Review": [],
        "Published": [],
        "Cancelled": [],
    }
    mapping = {
        "idea": "Ideas",
        "brief": "Ideas",
        "research": "Drafting",
        "outline": "Drafting",
        "draft": "Drafting",
        "asset_plan": "In Production",
        "render": "In Production",
        "review": "Review",
        "publish": "Published",
        "measure": "Published",
        "cancelled": "Cancelled",
    }
    for prod in f.list_productions(limit=500):
        state = prod["state"]
        intel = prod.get("intelligence") or {}
        st = (
            "st-fail"
            if intel.get("gate_status") == "blocked"
            else "st-good"
            if state in ("publish", "measure")
            else "st-warn"
            if state in ("review", "render")
            else "st-mute"
        )
        columns[mapping[state]].append({
            "title": prod["title"],
            "t": prod["title"],
            "cap": prod["format"],
            "p": prod["format"],
            "status": state,
            "st": st,
            "meta": prod.get("project") or prod.get("owner") or "",
            "m": state,
            "production_id": prod["production_id"],
            "next_action": intel.get("next_action", ""),
            "next_actor": intel.get("next_actor", ""),
            "gate_status": intel.get("gate_status", "clear"),
            "asset_status": intel.get("asset_status", "none"),
            "confidence": intel.get("confidence", "Low"),
            "priority": intel.get("priority", 1),
            "readiness": intel.get("readiness", "in_progress"),
            "updated_at": prod.get("updated_at", ""),
        })
    return columns


def intelligence() -> dict[str, Any]:
    """Summarise production health and recommend the next operating move."""
    f = _facade()
    productions = f.list_productions(limit=500)
    active = [p for p in productions if p.get("state") not in {"publish", "measure"}]
    blocked: list[dict[str, Any]] = []
    weak_evidence: list[dict[str, Any]] = []
    asset_gaps: list[dict[str, Any]] = []
    ready_to_generate: list[dict[str, Any]] = []
    ready_actions: list[dict[str, Any]] = []

    for prod in active:
        intel = prod.get("intelligence") or {}
        item = {
            "production_id": prod.get("production_id"),
            "title": prod.get("title"),
            "project": prod.get("project"),
            "format": prod.get("format"),
            "state": prod.get("state"),
            "priority": intel.get("priority", 0),
            "confidence": intel.get("confidence", "Low"),
            "next_action": intel.get("next_action", "Review production"),
            "next_actor": intel.get("next_actor", "operator"),
            "reason": intel.get("next_reason", ""),
            "gate_status": intel.get("gate_status", "clear"),
            "asset_status": intel.get("asset_status", "none"),
        }
        if intel.get("gate_status") == "blocked":
            blocked.append({**item, "pending_gates": intel.get("pending_gates", [])})
            continue
        ready_actions.append(item)
        state_index = STATE_ORDER.get(str(prod.get("state")), 0)
        if state_index >= STATE_ORDER["research"] and not _slice_ready(prod.get("research")):
            weak_evidence.append({
                **item,
                "reason": "Research slice is empty for a production beyond the research stage.",
            })
        if prod.get("format") in DOC_FORMATS:
            continue
        if prod.get("state") in {"draft", "asset_plan", "render", "review"} and intel.get("asset_status") == "none":
            asset_gaps.append({
                **item,
                "reason": "Production is approaching render/review without linked or planned assets.",
            })
        if prod.get("state") in {"asset_plan", "render", "review"} and intel.get("asset_status") == "planned":
            ready_to_generate.append({
                **item,
                "reason": "Asset plan exists and can be sent to media generation.",
            })

    sort_key = lambda x: (-int(x.get("priority") or 0), str(x.get("title") or ""))
    ready_actions.sort(key=sort_key)
    blocked.sort(key=sort_key)
    weak_evidence.sort(key=sort_key)
    asset_gaps.sort(key=sort_key)
    ready_to_generate.sort(key=sort_key)

    next_best = ready_actions[0] if ready_actions else (blocked[0] if blocked else None)
    daily_run = []
    if blocked:
        daily_run.append({
            "title": "Clear production approvals",
            "detail": f"{len(blocked)} production(s) are blocked by governance gates.",
            "type": "approval",
        })
    if next_best and next_best not in blocked:
        daily_run.append({
            "title": next_best.get("next_action"),
            "detail": next_best.get("title"),
            "type": "production",
            "production_id": next_best.get("production_id"),
        })
    if weak_evidence:
        daily_run.append({
            "title": "Repair weak evidence",
            "detail": f"{len(weak_evidence)} production(s) need evidence before review.",
            "type": "quality",
        })
    if ready_to_generate:
        daily_run.append({
            "title": "Generate planned media",
            "detail": f"{len(ready_to_generate)} production(s) have an asset plan ready for media tools.",
            "type": "media",
        })
    if asset_gaps:
        daily_run.append({
            "title": "Resolve asset gaps",
            "detail": f"{len(asset_gaps)} production(s) need asset planning or linked assets.",
            "type": "production",
        })

    return {
        "summary": {
            "active": len(active),
            "blocked": len(blocked),
            "weak_evidence": len(weak_evidence),
            "asset_gaps": len(asset_gaps),
            "ready_to_generate": len(ready_to_generate),
            "ready_actions": len(ready_actions),
        },
        "next_best": next_best,
        "blocked": blocked[:10],
        "weak_evidence": weak_evidence[:10],
        "asset_gaps": asset_gaps[:10],
        "ready_to_generate": ready_to_generate[:10],
        "daily_run": daily_run[:6],
    }
