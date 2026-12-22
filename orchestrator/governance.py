"""Governance gates for production moves and paid adapter calls."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from common.db import ensure_schema, open_db
from media import registry

from orchestrator.doc_types import DOC_GATES, is_document

try:
    from common.security import audit_log
except Exception:
    def audit_log(event: str, detail: dict | None = None) -> None:
        return None

GATES = (
    "public_claim",
    "generated_image",
    "client_sensitive",
    "paid_job",
    "external_publish",
    "clone_output",
    # Gmail drafts and tentative calendar holds (orchestrator/google_actions.py).
    # Approval creates the draft or hold; nothing is ever sent.
    "google_action",
    # A tool call the Guard held for Aaron's one-tap approval: a tool not yet
    # placed in a tier, or one placed in the approve tier (orchestrator/guard.py,
    # constitution rule authority.tiered-when-present). Approval runs it once.
    "tool_call",
)

_DEFAULT_DB_PATH = Path(os.getenv("MEDIA_DB_PATH", "data/media.db"))
_DB_PATH = _DEFAULT_DB_PATH

logger = logging.getLogger(__name__)


def _db_path() -> Path:
    if _DB_PATH != _DEFAULT_DB_PATH:
        return Path(_DB_PATH)
    return Path(os.getenv("MEDIA_DB_PATH", "data/media.db"))


def _publish_approval(payload: dict[str, Any]) -> None:
    try:
        from orchestrator.event_bus import publish

        publish("approval", payload)
    except Exception as exc:  # noqa: BLE001 - event bus never affects governance
        logger.debug("governance event_bus publish failed: %s", exc)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gate_approvals (
            id        TEXT PRIMARY KEY,
            gate      TEXT NOT NULL,
            target_id TEXT NOT NULL,
            status    TEXT NOT NULL,
            actor     TEXT,
            at        TEXT NOT NULL,
            note      TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS ix_gate_target ON gate_approvals(gate,target_id,status)")


@contextmanager
def _db() -> Generator[sqlite3.Connection, None, None]:
    path = _db_path()
    with open_db(path) as conn:
        ensure_schema(conn, path, "orchestrator.governance", _init_schema)
        yield conn


def _approval(gate: str, target_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM gate_approvals WHERE gate=? AND target_id=? "
            "ORDER BY at DESC, rowid DESC LIMIT 1",
            (gate, target_id),
        ).fetchone()
    return dict(row) if row else None


def check(gate: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return whether a named gate is open for the target in context."""
    if gate not in GATES:
        raise ValueError(f"unknown gate: {gate}")
    context = context or {}
    target_id = context.get("target_id") or context.get("production_id") or context.get("job_id")
    if not target_id:
        return {"ok": False, "reason": "missing gate target"}
    approval = _approval(gate, str(target_id))
    if approval and approval.get("status") == "approved":
        return {"ok": True, "reason": "approved", "approval": approval}
    if approval and approval.get("status") == "rejected":
        return {"ok": False, "reason": "rejected", "approval": approval}
    return {"ok": False, "reason": f"{gate} approval required"}


def request_gate(
    gate: str,
    target_id: str,
    actor: str = "system",
    note: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Announce a gate request on the audit log and real-time event bus."""
    if gate not in GATES:
        raise ValueError(f"unknown gate: {gate}")
    payload = {
        "gate": gate,
        "target_id": str(target_id),
        "status": "requested",
        "actor": actor,
        "at": _now(),
        "note": note,
        "reason": reason or f"{gate} approval required",
    }
    audit_log("governance.request", payload)
    _publish_approval(payload)
    return payload


def approve(gate: str, target_id: str, actor: str = "operator", note: str = "", status: str = "approved") -> dict:
    if gate not in GATES:
        raise ValueError(f"unknown gate: {gate}")
    if status not in ("approved", "rejected"):
        raise ValueError("status must be approved or rejected")
    # The same decision twice within two minutes is one decision (29 Nov 2026:
    # one image approval was recorded twice, four seconds apart).
    last = _approval(gate, str(target_id))
    if last and last.get("status") == status:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(last.get("at")))).total_seconds()
        except Exception as exc:
            logger.debug("governance duplicate approval timestamp parse failed: %s", exc)
            age = None
        if age is not None and 0 <= age < 120:
            return {**last, "duplicate": True}
    row = {
        "id": str(uuid.uuid4()),
        "gate": gate,
        "target_id": target_id,
        "status": status,
        "actor": actor,
        "at": _now(),
        "note": note,
    }
    with _db() as conn:
        conn.execute(
            "INSERT INTO gate_approvals (id,gate,target_id,status,actor,at,note) "
            "VALUES (:id,:gate,:target_id,:status,:actor,:at,:note)",
            row,
        )
    if gate == "generated_image" and status == "approved":
        _mark_generated_assets_reviewed(target_id, actor, note)
    audit_log("governance.approve", row)
    try:
        from orchestrator import guard

        guard.record("approval", f"{gate}:{target_id}", status, rule="authority.gates",
                     actor=actor, detail={"note": note[:300]} if note else None)
    except Exception as exc:  # noqa: BLE001 - the ledger never blocks an approval
        logger.debug("governance ledger record failed: %s", exc)
    if gate == "tool_call":
        try:
            from orchestrator import guard

            guard.on_gate_decision(row)
        except Exception as exc:  # noqa: BLE001 - approval is recorded regardless
            audit_log("guard.hook_error", {"target_id": target_id, "error": str(exc)[:300]})
    if gate == "google_action":
        try:
            from orchestrator import google_actions

            google_actions.on_gate_decision(row)
        except Exception as exc:  # noqa: BLE001 - approval is recorded regardless
            audit_log("google_actions.hook_error", {"target_id": target_id, "error": str(exc)[:300]})
    if gate == "client_sensitive":
        # A document's approval finalises it (final render, PDF, Client-ready).
        # Whichever path approved it, drawer, Operating or Telegram, lands here.
        try:
            from orchestrator import deliverables

            deliverables.on_gate_decision(row)
        except Exception as exc:  # noqa: BLE001 - approval is recorded regardless
            audit_log("deliverables.hook_error", {"target_id": target_id, "error": str(exc)[:300]})
    _publish_approval({
        "id": row["id"],
        "gate": gate,
        "target_id": str(target_id),
        "status": status,
        "actor": actor,
        "at": row["at"],
        "note": note,
    })
    return row


def _has_client_confidential_asset(production: dict[str, Any]) -> bool:
    for asset_id in production.get("linked_assets") or []:
        asset = registry.get_asset(asset_id, with_relations=False)
        if asset and asset.get("rights") == "client_confidential":
            return True
    return False


def _clone_assets(production: dict[str, Any]) -> list[dict[str, Any]]:
    """Assets produced with Aaron's cloned voice or avatar."""
    items = []
    for asset_id in production.get("linked_assets") or []:
        asset = registry.get_asset(asset_id, with_relations=False)
        if not asset:
            continue
        meta = asset.get("meta") or {}
        if bool(meta.get("clone") or (meta.get("governance") or {}).get("clone")):
            items.append({
                "asset_id": asset_id,
                "type": asset.get("type"),
                "provider": meta.get("provider"),
                "path": asset.get("path"),
            })
    return items


def _generated_assets_requiring_review(production: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for asset_id in production.get("linked_assets") or []:
        asset = registry.get_asset(asset_id, with_relations=False)
        if not asset:
            continue
        meta = asset.get("meta") or {}
        tags = asset.get("tags") or []
        governance = meta.get("governance") or {}
        capability = governance.get("generation_capability") or meta.get("generation_capability")
        is_generated = bool(governance.get("generated") or "generated" in tags)
        needs_review = governance.get("review_status") != "approved"
        reviewable = asset.get("type") in {"image", "video"} or capability in {"image", "avatar", "animation", "video"}
        if is_generated and needs_review and reviewable:
            items.append({
                "asset_id": asset_id,
                "type": asset.get("type"),
                "capability": capability,
                "path": asset.get("path"),
            })
    return items


def _mark_generated_assets_reviewed(production_id: str, actor: str, note: str) -> None:
    try:
        from orchestrator import production

        prod = production.get_production(production_id)
    except Exception as exc:
        logger.debug("governance get_production(%s) failed: %s", production_id, exc)
        prod = None
    if not prod:
        return
    for item in _generated_assets_requiring_review(prod):
        asset = registry.get_asset(item["asset_id"], with_relations=False)
        if not asset:
            continue
        meta = asset.get("meta") or {}
        governance = meta.get("governance") or {}
        governance.update({
            "review_status": "approved",
            "reviewed_by": actor,
            "review_note": note,
            "reviewed_at": _now(),
        })
        meta["governance"] = governance
        registry.update_asset(item["asset_id"], meta=meta)


def required_for_transition(production: dict[str, Any], to_state: str) -> list[str]:
    required: list[str] = []
    if is_document(production.get("format")):
        # Documents are never sent or published by the system, so the only
        # gate is Aaron's client_sensitive approval before Client-ready.
        if production.get("state") == "review" and to_state == "publish":
            required.extend(DOC_GATES)
        return required
    if production.get("state") == "review" and to_state == "publish":
        required.extend(["public_claim", "external_publish"])
        if _has_client_confidential_asset(production):
            required.append("client_sensitive")
        if _generated_assets_requiring_review(production):
            required.append("generated_image")
    if to_state == "render":
        plan = production.get("asset_plan") or {}
        raw = json.dumps(plan).lower()
        if "generated_image" in raw or "needs_generation" in raw:
            required.append("generated_image")
    # Clone rule: any output made with Aaron's cloned voice or avatar stops at
    # a gate before moving past render. Applies to review, publish, and
    # measure, so clone output never leaves the system unapproved.
    if to_state in ("review", "publish", "measure") and _clone_assets(production):
        required.append("clone_output")
    return required


def pending_gates(production: dict[str, Any], to_state: str | None = None) -> list[dict[str, Any]]:
    target_id = production.get("production_id")
    if not target_id:
        return []
    if to_state is None:
        states = ("idea", "brief", "research", "outline", "draft", "asset_plan",
                  "render", "review", "publish", "measure")
        state = production.get("state")
        try:
            idx = states.index(state)
            to_state = states[idx + 1] if idx + 1 < len(states) else state
        except ValueError:
            to_state = state
    pending = []
    for gate in required_for_transition(production, to_state or ""):
        result = check(gate, {"target_id": target_id})
        if not result["ok"]:
            item: dict[str, Any] = {"gate": gate, "target_id": target_id, "reason": result["reason"]}
            if gate == "generated_image":
                item["assets"] = _generated_assets_requiring_review(production)
            if gate == "clone_output":
                item["assets"] = _clone_assets(production)
            pending.append(item)
    return pending


def list_approvals(target_id: str | None = None, limit: int = 200) -> list[dict]:
    params: list[Any] = []
    where = ""
    if target_id:
        where = "WHERE target_id=?"
        params.append(target_id)
    params.append(limit)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT * FROM gate_approvals {where} ORDER BY at DESC, rowid DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def _preview_asset(production: dict[str, Any]) -> dict[str, Any] | None:
    """Newest linked video asset with a readable file, for the approval preview."""
    for asset_id in reversed(production.get("linked_assets") or []):
        asset = registry.get_asset(asset_id, with_relations=False)
        if not asset or asset.get("type") != "video":
            continue
        path = str(asset.get("path") or "")
        if path and Path(path).is_file() and path.lower().endswith((".mp4", ".mov", ".webm")):
            return {"asset_id": asset_id, "path": path}
    return None


_QA_FIELDS = ("verdict", "decision", "status", "overall", "summary", "recommendation", "notes")


def qa_summary(production: dict[str, Any]) -> str | None:
    """A line or two from the QA review, for the approval card. None when the
    production has no review yet."""
    review = production.get("review") or {}
    if not isinstance(review, dict) or not review:
        return None
    qa = review.get("qa_brand_reviewer", review)
    if isinstance(qa, str):
        text = qa
    elif isinstance(qa, dict):
        if qa.get("_raw"):
            text = str(qa["_raw"])
        else:
            parts = [f"{k}: {qa[k]}" for k in _QA_FIELDS if isinstance(qa.get(k), (str, int, float)) and str(qa.get(k)).strip()]
            issues = qa.get("issues") or qa.get("risks") or qa.get("flags")
            if isinstance(issues, list) and issues:
                parts.append(f"{len(issues)} issue(s): " + "; ".join(
                    str(i.get("issue") or i.get("summary") or i) if isinstance(i, dict) else str(i) for i in issues[:3]))
            text = ". ".join(parts) or json.dumps(qa, ensure_ascii=False)
    else:
        return None
    text = " ".join(text.split())
    return text[:280] + ("..." if len(text) > 280 else "") if text else None


def pending() -> dict[str, list]:
    from orchestrator import production

    items = []
    for prod in production.list_productions(limit=500):
        preview = _preview_asset(prod)
        qa = qa_summary(prod)
        for gate in pending_gates(prod):
            item = {
                "production_id": prod["production_id"],
                "title": prod["title"],
                "state": prod["state"],
                **gate,
            }
            if qa:
                item["qa"] = qa
            if preview:
                item["preview"] = {
                    "asset_id": preview["asset_id"],
                    "url": f"/productions/{prod['production_id']}/preview",
                }
            items.append(item)
    try:
        from orchestrator import google_actions

        items.extend(google_actions.pending())
    except Exception as exc:  # noqa: BLE001 - production approvals still list
        audit_log("google_actions.pending_error", {"error": str(exc)[:300]})
    try:
        from orchestrator import guard

        items.extend(guard.pending())
    except Exception as exc:  # noqa: BLE001 - other approvals still list
        audit_log("guard.pending_error", {"error": str(exc)[:300]})
    return {"items": items}
