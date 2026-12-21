"""
Dreamstate — Overnight Synthesis & Morning Brief (Second Brain Slice 2)
=======================================================================
Runs once per night from the operating daemon (`DREAMSTATE_HOUR`, default 05:00
Australia/Melbourne time) or on demand via `POST /dreamstate/run`.

Constitutional boundaries enforced here:
  * `memory.evidence-not-knowledge`: candidate facts are verified exclusively
    through `memory.consolidation.verify_candidates()`. Unverified evidence is
    never promoted or surfaced in the brief.
  * `authority.daemon-never-approves` & `change.self-improve-proposes`:
    Dreamstate reads pending governance gates and Self-Harness proposals to
    summarise what is waiting on Aaron. It NEVER approves a gate or accepts a
    proposal.
  * `change.only-aaron-amends`: Dreamstate never writes to `constitution/`,
    `orchestrator/guard.py`, or any path flagged by `guard.protected_path()`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel

from common.rbac import require_role

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_DATA_DIR = _ROOT / "data"
DATA_DIR = Path(os.getenv("DREAMSTATE_DATA_DIR", str(_DEFAULT_DATA_DIR)))

LATEST_FILENAME = "dreamstate_latest.json"
HISTORY_FILENAME = "dreamstate_history.jsonl"
VAULT_SUBDIR = "07_Command_Centre/Dreamstate"
DEFAULT_TZ = "Australia/Melbourne"

router = APIRouter(tags=["dreamstate"])


def _resolve_data_dir() -> Path:
    if DATA_DIR != _DEFAULT_DATA_DIR:
        return Path(DATA_DIR)
    env = os.getenv("DREAMSTATE_DATA_DIR", "").strip()
    return Path(env) if env else Path(DATA_DIR)


def _tz() -> Any:
    tz_name = (
        os.getenv("DREAMSTATE_TZ", "").strip()
        or os.getenv("RECORDS_TZ", "").strip()
        or DEFAULT_TZ
    )
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return timezone.utc


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_local_date(value: Any, tz: Any) -> date | None:
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        if len(s) == 10:
            return date.fromisoformat(s)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz).date()
    except Exception:
        return None


def _resolve_vault_root(vault_root: Path | None = None) -> Path | None:
    if vault_root is not None:
        p = Path(vault_root)
        return p if p.is_dir() else None
    env_val = os.environ.get("OBSIDIAN_VAULT_PATH")
    if env_val is not None:
        cleaned = env_val.strip()
        if not cleaned:
            return None
        p = Path(cleaned)
        return p if p.is_dir() else None
    try:
        from . import dashboard

        root = dashboard._vault_root()
        return Path(root) if root and Path(root).is_dir() else None
    except Exception as exc:
        logger.debug("dreamstate vault root lookup failed: %s", exc)
        return None


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Collectors (read-only except verify_candidates when not dry_run)
# ---------------------------------------------------------------------------

async def _run_memory_verification() -> tuple[int, int, str | None]:
    """Run candidate memory verification via memory.consolidation.verify_candidates().

    Returns (promoted_count, candidates_checked, warning_or_None).
    Never bypasses KB verification (constitution rule memory.evidence-not-knowledge).
    """
    try:
        from memory import consolidation

        res = await consolidation.verify_candidates()
        if not isinstance(res, dict):
            return 0, 0, None
        err = res.get("error")
        promoted = int(res.get("promoted") or 0)
        candidates = int(res.get("candidates") or 0)
        if err:
            return promoted, candidates, f"memory_verification: {str(err)[:240]}"
        return promoted, candidates, None
    except Exception as exc:
        logger.warning("dreamstate memory verification failed: %s", exc)
        return 0, 0, f"memory_verification: {str(exc)[:240]}"


def _collect_records_today() -> tuple[dict[str, Any], str | None]:
    try:
        from . import records

        data = records.today()
        return (data if isinstance(data, dict) else {}), None
    except Exception as exc:
        logger.warning("dreamstate records.today() failed: %s", exc)
        return {}, f"records: {str(exc)[:240]}"


def _collect_operating_brief() -> tuple[dict[str, Any], str | None]:
    try:
        from . import operating

        data = operating.daily_brief()
        return (data if isinstance(data, dict) else {}), None
    except Exception as exc:
        logger.warning("dreamstate operating.daily_brief() failed: %s", exc)
        return {}, f"operating_brief: {str(exc)[:240]}"


def _collect_pending_approvals() -> tuple[list[dict[str, Any]], str | None]:
    """Read pending governance gates. Never calls governance.approve()."""
    try:
        from . import governance

        fn = getattr(governance, "list_pending", None) or governance.pending
        raw = fn()
        if isinstance(raw, dict):
            items = list(raw.get("items") or [])
        elif isinstance(raw, list):
            items = list(raw)
        else:
            items = []
        return items, None
    except Exception as exc:
        logger.warning("dreamstate governance pending check failed: %s", exc)
        return [], f"governance: {str(exc)[:240]}"


def _collect_harness_proposals() -> tuple[list[dict[str, Any]], str | None]:
    """Read pending Self-Harness proposals. Never calls accept_proposal()."""
    try:
        from harness import store as harness_store

        items = harness_store.list_proposals(status="pending")
        return (list(items) if isinstance(items, list) else []), None
    except Exception as exc:
        logger.warning("dreamstate harness proposals check failed: %s", exc)
        return [], f"harness: {str(exc)[:240]}"


def _partition_commitments(
    rec_today: dict[str, Any],
    brief: dict[str, Any],
    ref_date: date,
    tz: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (due_today_items, overdue_items, upcoming_items, meetings_today)."""
    source = rec_today if rec_today else (brief.get("today") if isinstance(brief.get("today"), dict) else {})
    due_today: list[dict[str, Any]] = []
    overdue: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    explicit_overdue = source.get("overdue")
    if isinstance(explicit_overdue, list):
        for item in explicit_overdue:
            if isinstance(item, dict):
                overdue.append(item)
                rid = str(item.get("record_id") or item.get("title") or "")
                if rid:
                    seen_ids.add(rid)

    for item in source.get("due") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("record_id") or item.get("title") or "")
        if rid and rid in seen_ids:
            continue
        due_date = _parse_local_date(item.get("due_at"), tz)
        if due_date is not None and due_date < ref_date:
            overdue.append(item)
        else:
            due_today.append(item)
        if rid:
            seen_ids.add(rid)

    # Include open operating tasks with explicit due dates if not already represented.
    for task in brief.get("priorities") or []:
        if not isinstance(task, dict):
            continue
        if task.get("status") in ("done", "cancelled"):
            continue
        due_raw = task.get("due")
        if not due_raw:
            continue
        due_date = _parse_local_date(due_raw, tz)
        if due_date is None:
            continue
        key = str(task.get("task_id") or task.get("title") or "")
        if key and key in seen_ids:
            continue
        if due_date < ref_date:
            overdue.append({"title": task.get("title"), "due_at": str(due_raw)})
            if key:
                seen_ids.add(key)
        elif due_date == ref_date:
            due_today.append({"title": task.get("title"), "due_at": str(due_raw)})
            if key:
                seen_ids.add(key)

    upcoming = [i for i in (source.get("upcoming") or []) if isinstance(i, dict)]
    meetings = [m for m in (source.get("meetings") or []) if isinstance(m, dict)]
    return due_today, overdue, upcoming, meetings


# ---------------------------------------------------------------------------
# Brief synthesis & Markdown formatting
# ---------------------------------------------------------------------------

def _build_summary(
    *,
    date_str: str,
    due_today: int,
    overdue: int,
    meetings_count: int,
    pending_approvals: int,
    harness_proposals: int,
    memory_promoted: int,
    run_consolidation: bool,
    dry_run: bool,
    warnings: list[str],
) -> str:
    agenda_bits: list[str] = []
    if meetings_count:
        agenda_bits.append(f"{meetings_count} meeting{'s' if meetings_count != 1 else ''}")
    if due_today:
        agenda_bits.append(f"{due_today} item{'s' if due_today != 1 else ''} due today")
    if overdue:
        agenda_bits.append(f"{overdue} overdue commitment{'s' if overdue != 1 else ''}")

    prefix = f"Dry-run synthesis for {date_str}" if dry_run else f"Morning synthesis for {date_str}"
    if agenda_bits:
        s1 = f"{prefix}: {', '.join(agenda_bits)}."
    else:
        s1 = f"{prefix}: clear schedule with no due or overdue commitments."

    wait_bits: list[str] = []
    if pending_approvals:
        wait_bits.append(f"{pending_approvals} approval gate{'s' if pending_approvals != 1 else ''}")
    if harness_proposals:
        wait_bits.append(f"{harness_proposals} self-improve proposal{'s' if harness_proposals != 1 else ''}")
    if wait_bits:
        s2 = f"{' and '.join(wait_bits).capitalize()} waiting for your review."
    else:
        s2 = "No governance gates or self-improve proposals are waiting on you."

    if dry_run:
        s3 = "Preview only; nothing was written or promoted."
    elif not run_consolidation:
        s3 = "Candidate memory verification was skipped for this run."
    elif any(w.startswith("memory_verification:") for w in warnings):
        s3 = "Memory verification deferred while the knowledge base or local model was unavailable."
    else:
        s3 = f"Verified and promoted {memory_promoted} candidate fact{'s' if memory_promoted != 1 else ''} into durable memory."

    return f"{s1} {s2} {s3}"


def _short_titles(items: list[dict[str, Any]], key: str = "title", limit: int = 2) -> str:
    names = [str(i.get(key) or "").strip() for i in items if str(i.get(key) or "").strip()]
    if not names:
        return ""
    picked = [n[:60] for n in names[:limit]]
    extra = len(names) - len(picked)
    return ", ".join(picked) + (f" +{extra} more" if extra > 0 else "")


def _build_highlights(
    *,
    due_today_items: list[dict[str, Any]],
    overdue_items: list[dict[str, Any]],
    upcoming_items: list[dict[str, Any]],
    meetings: list[dict[str, Any]],
    approval_items: list[dict[str, Any]],
    proposal_items: list[dict[str, Any]],
    priorities: list[dict[str, Any]],
    memory_promoted: int,
    candidates_checked: int,
    run_consolidation: bool,
    dry_run: bool,
    warnings: list[str],
) -> list[str]:
    """Build 3-6 concise bullet strings for the Today card and vault brief."""
    bullets: list[str] = []

    due_n, over_n, up_n = len(due_today_items), len(overdue_items), len(upcoming_items)
    if over_n or due_n:
        sample = _short_titles([*overdue_items, *due_today_items])
        detail = f" ({sample})" if sample else ""
        bullets.append(f"Commitments: {due_n} due today, {over_n} overdue{detail}.")
    elif up_n:
        sample = _short_titles(upcoming_items)
        detail = f" ({sample})" if sample else ""
        bullets.append(f"Commitments: 0 due today, {up_n} upcoming in the next 7 days{detail}.")
    else:
        bullets.append("Commitments: 0 due today and 0 overdue.")

    if meetings:
        sample = _short_titles(meetings)
        bullets.append(f"Calendar: {len(meetings)} meeting{'s' if len(meetings) != 1 else ''} today ({sample}).")

    app_n = len(approval_items)
    if app_n:
        gates = ", ".join(
            sorted({str(a.get("gate") or "gate") for a in approval_items if isinstance(a, dict)})[:3]
        )
        bullets.append(f"Approvals waiting: {app_n} gate{'s' if app_n != 1 else ''} held for your decision ({gates}).")
    else:
        bullets.append("Approvals: 0 governance gates waiting.")

    prop_n = len(proposal_items)
    if prop_n:
        depts = ", ".join(
            sorted({str(p.get("department") or "general") for p in proposal_items if isinstance(p, dict)})[:3]
        )
        bullets.append(
            f"Self-Harness: {prop_n} proposal{'s' if prop_n != 1 else ''} awaiting review ({depts}); none auto-applied."
        )

    if dry_run:
        bullets.append("Memory verification: skipped in dry-run preview mode.")
    elif not run_consolidation:
        bullets.append("Memory verification: skipped by request.")
    elif any(w.startswith("memory_verification:") for w in warnings):
        bullets.append("Memory verification: deferred (Qdrant or Ollama unavailable).")
    else:
        bullets.append(
            f"Memory verification: {memory_promoted} fact{'s' if memory_promoted != 1 else ''} promoted from {candidates_checked} candidate{'s' if candidates_checked != 1 else ''}."
        )

    if len(bullets) < 6 and priorities:
        active = [t for t in priorities if isinstance(t, dict) and t.get("status") not in ("done", "cancelled")]
        if active:
            lead = str(active[0].get("title") or "task")[:60]
            bullets.append(f"Operating queue: {len(active)} active task{'s' if len(active) != 1 else ''}, led by {lead}.")

    if len(bullets) < 6 and warnings:
        bullets.append(f"Partial warnings ({len(warnings)}): {warnings[0][:100]}")

    return bullets[:6]


def render_markdown_brief(
    record: dict[str, Any],
    *,
    due_today_items: list[dict[str, Any]] | None = None,
    overdue_items: list[dict[str, Any]] | None = None,
    upcoming_items: list[dict[str, Any]] | None = None,
    approval_items: list[dict[str, Any]] | None = None,
    proposal_items: list[dict[str, Any]] | None = None,
) -> str:
    """Render the Obsidian Markdown brief for 07_Command_Centre/Dreamstate/."""
    due_today_items = due_today_items or []
    overdue_items = overdue_items or []
    upcoming_items = upcoming_items or []
    approval_items = approval_items or []
    proposal_items = proposal_items or []

    lines = [
        "---",
        'type: "dreamstate-brief"',
        f'run_id: "{record["run_id"]}"',
        f'date: "{record["date"]}"',
        f'created_at: "{record["created_at"]}"',
        f'status: "{record["status"]}"',
        f"memory_promoted: {record['memory_promoted']}",
        f"pending_approvals: {record['pending_approvals']}",
        f"harness_proposals: {record['harness_proposals']}",
        f"due_today: {record['due_today']}",
        f"overdue: {record['overdue']}",
        "tags: [dreamstate, command-centre, morning-brief]",
        "---",
        f"# Dreamstate Morning Brief ({record['date']})",
        "",
        record["summary"],
        "",
        "## Highlights",
        *[f"- {h}" for h in record.get("highlights") or []],
        "",
        "## Overnight Metrics",
        f"- Verified facts promoted: {record['memory_promoted']}",
        f"- Governance approvals waiting: {record['pending_approvals']}",
        f"- Self-Harness proposals waiting: {record['harness_proposals']}",
        f"- Due today: {record['due_today']}",
        f"- Overdue: {record['overdue']}",
        "",
        "## Waiting on Aaron",
    ]

    if approval_items:
        for item in approval_items[:10]:
            gate = item.get("gate") or "gate"
            title = item.get("title") or item.get("target_id") or "pending item"
            lines.append(f"- Approval ({gate}): {title}")
    else:
        lines.append("- No governance gates waiting.")

    if proposal_items:
        for prop in proposal_items[:10]:
            dept = prop.get("department") or "general"
            rule = str(prop.get("rule") or prop.get("failure_pattern") or "proposal").strip()[:120]
            lines.append(f"- Self-Harness proposal ({dept}): {rule}")
    else:
        lines.append("- No Self-Harness proposals waiting.")

    lines.extend(["", "## Commitments"])
    if overdue_items or due_today_items or upcoming_items:
        for item in overdue_items[:10]:
            lines.append(f"- Overdue ({item.get('due_at') or 'past due'}): {item.get('title') or 'Untitled'}")
        for item in due_today_items[:10]:
            lines.append(f"- Due today: {item.get('title') or 'Untitled'}")
        for item in upcoming_items[:8]:
            lines.append(f"- Upcoming ({item.get('due_at') or 'next 7d'}): {item.get('title') or 'Untitled'}")
    else:
        lines.append("- No open commitments due today or overdue.")

    if record.get("warnings"):
        lines.extend(["", "## Warnings"])
        for w in record["warnings"]:
            lines.append(f"- {w}")

    lines.append("")
    return "\n".join(lines)


def _write_vault_brief(
    record: dict[str, Any],
    root: Path,
    *,
    due_today_items: list[dict[str, Any]],
    overdue_items: list[dict[str, Any]],
    upcoming_items: list[dict[str, Any]],
    approval_items: list[dict[str, Any]],
    proposal_items: list[dict[str, Any]],
) -> str:
    from . import guard

    rel_path = f"{VAULT_SUBDIR}/{record['date']}-dreamstate.md"
    refusal = guard.protected_path(rel_path, root)
    if refusal:
        raise PermissionError(f"protected target refused: {refusal}")

    root_resolved = root.resolve()
    target = (root_resolved / rel_path).resolve()
    if root_resolved not in target.parents:
        raise PermissionError("vault brief target escapes vault root")

    markdown = render_markdown_brief(
        record,
        due_today_items=due_today_items,
        overdue_items=overdue_items,
        upcoming_items=upcoming_items,
        approval_items=approval_items,
        proposal_items=proposal_items,
    )
    _atomic_write_text(target, markdown)
    return target.relative_to(root_resolved).as_posix()


# ---------------------------------------------------------------------------
# Public Synthesis Runner & Readers
# ---------------------------------------------------------------------------

async def run_dreamstate(
    *,
    dry_run: bool = False,
    run_consolidation: bool = True,
    vault_root: Path | None = None,
) -> dict[str, Any]:
    """Execute overnight Dreamstate synthesis and return the structured run record."""
    tz = _tz()
    now_utc = _now_utc()
    now_local = now_utc.astimezone(tz)
    date_str = now_local.strftime("%Y-%m-%d")
    ref_date = now_local.date()

    warnings: list[str] = []
    memory_promoted = 0
    candidates_checked = 0

    if run_consolidation and not dry_run:
        memory_promoted, candidates_checked, mem_warn = await _run_memory_verification()
        if mem_warn:
            warnings.append(mem_warn)

    rec_today, rec_warn = await asyncio.to_thread(_collect_records_today)
    if rec_warn:
        warnings.append(rec_warn)

    brief, brief_warn = await asyncio.to_thread(_collect_operating_brief)
    if brief_warn:
        warnings.append(brief_warn)

    approval_items, gov_warn = await asyncio.to_thread(_collect_pending_approvals)
    if gov_warn:
        warnings.append(gov_warn)

    proposal_items, har_warn = await asyncio.to_thread(_collect_harness_proposals)
    if har_warn:
        warnings.append(har_warn)

    due_today_items, overdue_items, upcoming_items, meetings = _partition_commitments(
        rec_today, brief, ref_date, tz
    )
    priorities = list(brief.get("priorities") or []) if isinstance(brief.get("priorities"), list) else []

    due_today_count = len(due_today_items)
    overdue_count = len(overdue_items)
    pending_approvals_count = len(approval_items)
    harness_proposals_count = len(proposal_items)

    status = "dry_run" if dry_run else ("partial" if warnings else "ok")
    summary = _build_summary(
        date_str=date_str,
        due_today=due_today_count,
        overdue=overdue_count,
        meetings_count=len(meetings),
        pending_approvals=pending_approvals_count,
        harness_proposals=harness_proposals_count,
        memory_promoted=memory_promoted,
        run_consolidation=run_consolidation,
        dry_run=dry_run,
        warnings=warnings,
    )
    highlights = _build_highlights(
        due_today_items=due_today_items,
        overdue_items=overdue_items,
        upcoming_items=upcoming_items,
        meetings=meetings,
        approval_items=approval_items,
        proposal_items=proposal_items,
        priorities=priorities,
        memory_promoted=memory_promoted,
        candidates_checked=candidates_checked,
        run_consolidation=run_consolidation,
        dry_run=dry_run,
        warnings=warnings,
    )

    run_record: dict[str, Any] = {
        "run_id": str(uuid.uuid4()),
        "created_at": now_utc.isoformat(timespec="seconds"),
        "date": date_str,
        "status": status,
        "dry_run": bool(dry_run),
        "summary": summary,
        "highlights": highlights,
        "memory_promoted": memory_promoted,
        "pending_approvals": pending_approvals_count,
        "harness_proposals": harness_proposals_count,
        "due_today": due_today_count,
        "overdue": overdue_count,
        "note_path": "",
        "warnings": warnings,
    }

    if dry_run:
        return run_record

    # 1. Write Obsidian Markdown brief if vault root exists.
    resolved_vault = _resolve_vault_root(vault_root)
    if resolved_vault is not None:
        try:
            note_rel = await asyncio.to_thread(
                _write_vault_brief,
                run_record,
                resolved_vault,
                due_today_items=due_today_items,
                overdue_items=overdue_items,
                upcoming_items=upcoming_items,
                approval_items=approval_items,
                proposal_items=proposal_items,
            )
            run_record["note_path"] = note_rel
        except Exception as exc:
            logger.warning("dreamstate vault brief write failed: %s", exc)
            warnings.append(f"vault_note: {str(exc)[:240]}")
            run_record["status"] = "partial"

    # 2. Persist dreamstate_latest.json atomically and append dreamstate_history.jsonl.
    data_dir = _resolve_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    latest_path = data_dir / LATEST_FILENAME
    history_path = data_dir / HISTORY_FILENAME
    await asyncio.to_thread(
        _atomic_write_text,
        latest_path,
        json.dumps(run_record, ensure_ascii=False, indent=2),
    )
    line = json.dumps(run_record, ensure_ascii=False) + "\n"
    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(line)

    # 3. Record audit decision in the Guard ledger (conduct.one-ledger).
    try:
        from . import guard

        guard.record(
            "dreamstate",
            "overnight",
            run_record["status"],
            rule="change.self-improve-proposes",
            actor="dreamstate",
            detail={
                "run_id": run_record["run_id"],
                "date": run_record["date"],
                "memory_promoted": run_record["memory_promoted"],
                "pending_approvals": run_record["pending_approvals"],
                "harness_proposals": run_record["harness_proposals"],
                "due_today": run_record["due_today"],
                "overdue": run_record["overdue"],
                "note_path": run_record["note_path"],
                "warnings": run_record["warnings"],
            },
        )
    except Exception as exc:
        logger.warning("dreamstate guard.record failed: %s", exc)

    # 4. Publish live SSE update if event_bus is available.
    try:
        from . import event_bus  # type: ignore[attr-defined]

        event_bus.publish("dreamstate", run_record)
    except ImportError:
        pass
    except Exception as exc:
        logger.debug("dreamstate event_bus publish failed: %s", exc)

    return run_record


def load_latest() -> dict[str, Any] | None:
    path = _resolve_data_dir() / LATEST_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("failed reading %s: %s", path, exc)
        return None


def load_history(limit: int = 14) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit), 365))
    path = _resolve_data_dir() / HISTORY_FILENAME
    if not path.is_file():
        return []
    items: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception as exc:
        logger.warning("failed reading %s: %s", path, exc)
        return []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict):
            items.append(item)
            if len(items) >= capped:
                break
    return items


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------

class DreamstateRunRequest(BaseModel):
    dry_run: bool = False
    run_consolidation: bool = True


@router.get("/dreamstate/latest")
def get_dreamstate_latest() -> dict[str, Any]:
    return {"ok": True, "run": load_latest()}


@router.get("/dreamstate/history")
def get_dreamstate_history(limit: int = Query(default=14, ge=1, le=365)) -> dict[str, Any]:
    return {"ok": True, "items": load_history(limit=limit)}


@router.post("/dreamstate/run", dependencies=[Depends(require_role("operator"))])
async def post_dreamstate_run(
    body: DreamstateRunRequest | None = Body(default=None),
) -> dict[str, Any]:
    req = body or DreamstateRunRequest()
    run_record = await run_dreamstate(
        dry_run=req.dry_run,
        run_consolidation=req.run_consolidation,
    )
    return {"ok": True, "run": run_record}
