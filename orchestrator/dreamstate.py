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
from contextlib import contextmanager
import json
import logging
import os
import re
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
DEFAULT_LLM_TIMEOUT_S = 25.0

_MODEL_ERROR_RE = re.compile(
    r"^\[(?:No model could be reached|[a-z0-9_.-]+/[^\]]+\berror:)",
    re.IGNORECASE,
)

_NARRATIVE_SYSTEM = (
    "You are Apex preparing Aaron Wijeratne's morning executive brief. "
    "Write one concise paragraph of 2 to 4 sentences (under 95 words) connecting "
    "what matters today: urgent or overdue commitments, today's meetings and recent "
    "emails, verified memory facts, and pending approvals or Self-Harness proposals "
    "waiting on his decision. Write in plain, direct language. Never use em dashes, "
    "markdown headings, bullet lists, or filler phrases. You only summarise and draft; "
    "never state or imply that you have sent, emailed, approved, scheduled, updated, "
    "or executed any action."
)

router = APIRouter(tags=["dreamstate"])


def _llm_enabled(use_llm: bool | None, dry_run: bool) -> bool:
    """Resolve whether to generate the optional LLM executive narrative.

    - Explicit `use_llm=True` enables LLM even when `dry_run=True`.
    - Explicit `use_llm=False` disables LLM.
    - When `use_llm is None`: skip LLM on `dry_run=True`; otherwise read
      `DREAMSTATE_LLM` ("1" default enabled, "0" to disable).
    """
    if use_llm is not None:
        return bool(use_llm)
    if dry_run:
        return False
    raw = os.getenv("DREAMSTATE_LLM", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _llm_timeout_s() -> float:
    raw = os.getenv("DREAMSTATE_LLM_TIMEOUT_S", "").strip()
    if not raw:
        return DEFAULT_LLM_TIMEOUT_S
    try:
        return max(0.5, float(raw))
    except ValueError:
        return DEFAULT_LLM_TIMEOUT_S


@contextmanager
def _dreamstate_guard_scope() -> Any:
    """Ensure a Guard DataScope is active so `guard.note_context(...)` enforces
    `data.work-local` even when Dreamstate runs inside the daemon or CLI."""
    from . import guard

    scope_var = getattr(guard, "_SCOPE", None)
    outer = scope_var.get() if scope_var is not None else None
    with guard.scope("dreamstate") as inner:
        if outer is not None and getattr(outer, "seen", None):
            inner.seen.update(outer.seen)
        yield inner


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


def _collect_recent_emails(rec_today: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """Read recent email source items from records (preserving data_class)."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in rec_today.get("emails") or []:
        if isinstance(item, dict):
            key = str(item.get("item_id") or item.get("title") or "")
            if key:
                seen.add(key)
            out.append(item)
    try:
        from . import records

        for item in records.list_items(kind="email", limit=limit):
            if not isinstance(item, dict):
                continue
            key = str(item.get("item_id") or item.get("title") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            out.append(item)
            if len(out) >= limit:
                break
    except Exception as exc:
        logger.debug("dreamstate recent emails lookup skipped: %s", exc)
    return out[:limit]


def _collect_promoted_facts(brief: dict[str, Any], limit: int = 6) -> list[dict[str, Any]]:
    """Read verified/stated durable project memory facts (never candidate evidence)."""
    raw_items: list[Any] = []
    if isinstance(brief.get("project_memory"), list) and brief.get("project_memory"):
        raw_items = list(brief["project_memory"])
    else:
        try:
            from . import operating

            raw_items = list(operating.list_project_memory(limit=limit))
        except Exception as exc:
            logger.debug("dreamstate project_memory lookup skipped: %s", exc)
            raw_items = []

    facts: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        kind = str((entry.get("meta") or {}).get("kind") or "").strip().lower()
        if kind in ("candidate", "agent_candidate", "evidence", "forgotten", "daily_digest"):
            continue
        content = str(entry.get("content") or "").strip()
        if not content:
            continue
        facts.append(entry)
        if len(facts) >= limit:
            break
    return facts


def _record_guard_chunk(item: dict[str, Any], default_origin: str = "records") -> dict[str, Any]:
    """Build a Guard context descriptor preserving `data_class` and `origin`."""
    dc = item.get("data_class")
    if not dc and item.get("record_id"):
        try:
            from . import records

            full = records.get_record(str(item["record_id"]))
            if isinstance(full, dict) and full.get("data_class"):
                dc = full["data_class"]
        except Exception:
            pass
    chunk: dict[str, Any] = {}
    if item.get("file") or item.get("path"):
        chunk["file"] = item.get("file") or item.get("path")
    if item.get("collection"):
        chunk["collection"] = item["collection"]
    if item.get("origin"):
        chunk["origin"] = str(item["origin"])
    elif not chunk.get("file"):
        chunk["origin"] = str(item.get("source") or default_origin)
    if dc:
        chunk["data_class"] = str(dc)
    elif not chunk.get("file"):
        chunk["data_class"] = "personal"
    return chunk


def _build_narrative_prompt(
    *,
    date_str: str,
    due_today_items: list[dict[str, Any]],
    overdue_items: list[dict[str, Any]],
    upcoming_items: list[dict[str, Any]],
    meetings: list[dict[str, Any]],
    recent_emails: list[dict[str, Any]],
    memory_facts: list[dict[str, Any]],
    approval_items: list[dict[str, Any]],
    proposal_items: list[dict[str, Any]],
    priorities: list[dict[str, Any]],
    memory_promoted: int,
) -> str:
    sections: list[str] = [f"Date: {date_str}"]

    if overdue_items:
        lines = [
            f"- {i.get('title') or 'Untitled'} (due {i.get('due_at') or 'past due'})"
            for i in overdue_items[:5]
        ]
        sections.append("Overdue commitments:\n" + "\n".join(lines))
    if due_today_items:
        lines = [f"- {i.get('title') or 'Untitled'}" for i in due_today_items[:5]]
        sections.append("Commitments due today:\n" + "\n".join(lines))
    if not overdue_items and not due_today_items and upcoming_items:
        lines = [
            f"- {i.get('title') or 'Untitled'} (due {i.get('due_at') or 'next 7d'})"
            for i in upcoming_items[:4]
        ]
        sections.append("Upcoming commitments:\n" + "\n".join(lines))

    if meetings:
        lines = [
            f"- {m.get('title') or 'Meeting'} ({m.get('start_at') or 'today'})"
            for m in meetings[:5]
        ]
        sections.append("Meetings today:\n" + "\n".join(lines))

    if recent_emails:
        lines = [
            f"- {e.get('title') or 'Email'}"
            + (f" from {e.get('sender')}" if e.get("sender") else "")
            for e in recent_emails[:4]
        ]
        sections.append("Recent emails:\n" + "\n".join(lines))

    fact_lines = [f"- {str(f.get('content') or '')[:160]}" for f in memory_facts[:4]]
    if memory_promoted or fact_lines:
        header = f"Durable memory ({memory_promoted} verified fact(s) promoted overnight):"
        body = "\n".join(fact_lines) if fact_lines else "- No additional project memory notes."
        sections.append(f"{header}\n{body}")

    wait_lines: list[str] = []
    for a in approval_items[:4]:
        wait_lines.append(
            f"- Approval gate ({a.get('gate') or 'gate'}): {a.get('title') or a.get('target_id') or 'item'}"
        )
    for p in proposal_items[:4]:
        rule = str(p.get("rule") or p.get("failure_pattern") or "proposal").strip()[:120]
        wait_lines.append(f"- Self-Harness proposal ({p.get('department') or 'general'}): {rule}")
    if wait_lines:
        sections.append("Waiting on Aaron's decision:\n" + "\n".join(wait_lines))
    else:
        sections.append("Waiting on Aaron's decision: none.")

    active_tasks = [
        t for t in priorities
        if isinstance(t, dict) and t.get("status") not in ("done", "cancelled")
    ]
    if active_tasks:
        lines = [f"- {t.get('title') or 'Task'} [{t.get('status') or 'todo'}]" for t in active_tasks[:3]]
        sections.append("Active operating queue:\n" + "\n".join(lines))

    sections.append(
        "Write the concise morning executive synthesis paragraph for Aaron now."
    )
    return "\n\n".join(sections)


async def _generate_executive_narrative(
    *,
    date_str: str,
    rec_today: dict[str, Any],
    due_today_items: list[dict[str, Any]],
    overdue_items: list[dict[str, Any]],
    upcoming_items: list[dict[str, Any]],
    meetings: list[dict[str, Any]],
    recent_emails: list[dict[str, Any]],
    memory_facts: list[dict[str, Any]],
    approval_items: list[dict[str, Any]],
    proposal_items: list[dict[str, Any]],
    priorities: list[dict[str, Any]],
    memory_promoted: int,
    dry_run: bool,
) -> tuple[str, str, str | None]:
    """Synthesize a plain, direct executive narrative with full Guard compliance.

    Returns (narrative, narrative_model, warning_or_None). Never raises.
    """
    from . import guard

    waiting_on = [i for i in (rec_today.get("waiting_on") or []) if isinstance(i, dict)]
    decisions = [i for i in (rec_today.get("decisions") or []) if isinstance(i, dict)]

    guard_chunks: list[dict[str, Any]] = []
    for item in (
        *overdue_items,
        *due_today_items,
        *upcoming_items,
        *meetings,
        *waiting_on,
        *decisions,
    ):
        guard_chunks.append(_record_guard_chunk(item, default_origin="records"))
    for email_item in recent_emails:
        guard_chunks.append(_record_guard_chunk(email_item, default_origin="email"))
    for mem_item in memory_facts:
        guard_chunks.append(_record_guard_chunk(mem_item, default_origin="memory"))

    system_prompt = _NARRATIVE_SYSTEM
    try:
        from .voice import load_writing_style

        style = load_writing_style()
        if style:
            system_prompt = f"{system_prompt}\n\nAaron's writing style rules:\n{style[:1500]}"
    except Exception:
        pass

    user_prompt = _build_narrative_prompt(
        date_str=date_str,
        due_today_items=due_today_items,
        overdue_items=overdue_items,
        upcoming_items=upcoming_items,
        meetings=meetings,
        recent_emails=recent_emails,
        memory_facts=memory_facts,
        approval_items=approval_items,
        proposal_items=proposal_items,
        priorities=priorities,
        memory_promoted=memory_promoted,
    )

    timeout_s = _llm_timeout_s()
    force_model = os.getenv("DREAMSTATE_MODEL", "").strip() or None

    try:
        with _dreamstate_guard_scope():
            guard.note_context(guard_chunks)
            call_fn = globals().get("call_with_fallback")
            if call_fn is None:
                from . import fallback_chain

                call_fn = fallback_chain.call_with_fallback

            resp = await asyncio.wait_for(
                call_fn(
                    user_message=user_prompt,
                    system_prompt=system_prompt,
                    force_model_key=force_model,
                    force_task_type="summary",
                    max_tier=2,
                    max_retries=2,
                ),
                timeout=timeout_s,
            )

            err = getattr(resp, "error", None)
            model_key = str(getattr(resp, "model_key", "") or "").strip()
            model_label = str(getattr(resp, "model_label", "") or "").strip()
            raw = str(getattr(resp, "content", "") or "").strip()
            if err:
                raise RuntimeError(str(err))
            if not raw or model_key == "none" or _MODEL_ERROR_RE.match(raw):
                raise RuntimeError(raw or "LLM returned empty narrative")

            if not dry_run:
                try:
                    from .cost_tracker import tracker as cost_tracker

                    cost_tracker.record(
                        model_key=model_key or model_label or "unknown",
                        model_label=model_label or model_key or "unknown",
                        provider=str(getattr(resp, "provider", "") or "unknown"),
                        task_type="dreamstate/brief",
                        input_tokens=int(getattr(resp, "input_tokens", 0) or 0),
                        output_tokens=int(getattr(resp, "output_tokens", 0) or 0),
                        cost_usd=float(getattr(resp, "cost_usd", 0.0) or 0.0),
                        latency_ms=int(getattr(resp, "latency_ms", 0) or 0),
                        query=f"dreamstate morning brief {date_str}",
                    )
                except Exception as exc:
                    logger.debug("dreamstate cost_tracker.record failed: %s", exc)

            cleaned = re.sub(r"\s*\u2014\s*", ", ", raw)
            cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
            reviewed = guard.review_answer(cleaned, acted=False, route="dreamstate")
            return reviewed, (model_key or model_label), None
    except asyncio.TimeoutError:
        warn = f"narrative: LLM timed out after {timeout_s:.1f}s"
        logger.warning("dreamstate %s", warn)
        return "", "", warn
    except Exception as exc:
        warn = f"narrative: {str(exc)[:240]}"
        logger.warning("dreamstate %s", warn)
        return "", "", warn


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

    narrative_text = str(record.get("narrative") or "").strip()
    narrative_model = str(record.get("narrative_model") or "").strip()

    frontmatter = [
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
    ]
    if narrative_model:
        frontmatter.append(f'narrative_model: "{narrative_model}"')
    frontmatter.extend([
        "tags: [dreamstate, command-centre, morning-brief]",
        "---",
    ])

    lines = [
        *frontmatter,
        f"# Dreamstate Morning Brief ({record['date']})",
        "",
        record["summary"],
        "",
    ]

    if narrative_text:
        lines.extend([
            "## Executive Narrative",
            narrative_text,
            "",
        ])

    lines.extend([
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
    ])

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
    use_llm: bool | None = None,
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

    narrative = ""
    narrative_model = ""
    if _llm_enabled(use_llm, dry_run):
        recent_emails = await asyncio.to_thread(_collect_recent_emails, rec_today)
        memory_facts = await asyncio.to_thread(_collect_promoted_facts, brief)
        narrative, narrative_model, llm_warn = await _generate_executive_narrative(
            date_str=date_str,
            rec_today=rec_today,
            due_today_items=due_today_items,
            overdue_items=overdue_items,
            upcoming_items=upcoming_items,
            meetings=meetings,
            recent_emails=recent_emails,
            memory_facts=memory_facts,
            approval_items=approval_items,
            proposal_items=proposal_items,
            priorities=priorities,
            memory_promoted=memory_promoted,
            dry_run=dry_run,
        )
        if llm_warn:
            warnings.append(llm_warn)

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
        "narrative": narrative,
        "narrative_model": narrative_model,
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
                "narrative_model": run_record["narrative_model"],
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


def latest_run() -> dict[str, Any] | None:
    """Return the latest persisted Dreamstate run record (alias for load_latest)."""
    return load_latest()


def format_telegram_brief(run: dict[str, Any]) -> tuple[str, str]:
    """Format a crisp, mobile-friendly Telegram summary for the morning brief."""
    date_str = str(run.get("date") or _now_utc().astimezone(_tz()).strftime("%Y-%m-%d"))
    title = f"Dreamstate Morning Brief ({date_str})"

    lead = str(run.get("narrative") or "").strip() or str(run.get("summary") or "").strip()
    if not lead:
        lead = f"Morning synthesis for {date_str}."

    highlights = [str(h).strip() for h in (run.get("highlights") or []) if str(h).strip()]
    pending_approvals = int(run.get("pending_approvals") or 0)
    harness_proposals = int(run.get("harness_proposals") or 0)
    due_today = int(run.get("due_today") or 0)
    overdue = int(run.get("overdue") or 0)

    parts: list[str] = [lead]
    if highlights:
        bullet_block = "\n".join(f"- {h}" for h in highlights[:4])
        parts.append(bullet_block)

    footer_bits = [f"Pending approvals: {pending_approvals}"]
    if harness_proposals:
        footer_bits.append(f"Proposals: {harness_proposals}")
    if due_today or overdue:
        footer_bits.append(f"Due today: {due_today} ({overdue} overdue)")
    parts.append(" | ".join(footer_bits))

    return title, "\n\n".join(parts)


async def deliver_morning_brief(run: dict[str, Any] | None = None) -> dict[str, Any]:
    """Deliver the Dreamstate morning brief via notifications.notifier.notify.

    Loads `latest_run()` when `run` is None. Records `telegram_delivered_at` in
    `dreamstate_latest.json` when delivery succeeds and publishes a `"dreamstate"`
    SSE event on `orchestrator.event_bus`. Never raises.
    """
    target_run = dict(run) if isinstance(run, dict) else latest_run()
    if not isinstance(target_run, dict):
        return {
            "ok": False,
            "delivered": False,
            "reason": "no_run",
            "message": "No Dreamstate brief has been generated yet.",
            "run": None,
        }

    title, body = format_telegram_brief(target_run)
    try:
        from notifications.notifier import notify

        notify_res = await notify(title=title, body=body, tags=["dreamstate", "morning-brief"])
    except Exception as exc:
        logger.warning("dreamstate morning brief delivery failed: %s", exc)
        return {
            "ok": False,
            "delivered": False,
            "error": str(exc)[:240],
            "title": title,
            "body": body,
            "run": target_run,
        }

    delivered = True
    err_msg: str | None = None
    reason: str | None = None
    if notify_res is False:
        delivered = False
        err_msg = "Notification channel returned false."
    elif isinstance(notify_res, dict):
        st = str(notify_res.get("status") or "").strip().lower()
        if notify_res.get("ok") is False or st in ("error", "failed"):
            delivered = False
            err_msg = str(notify_res.get("message") or notify_res.get("error") or "Notification delivery failed.")
        elif st == "warning" or ("sent" in notify_res and int(notify_res.get("sent") or 0) == 0):
            delivered = False
            reason = "no_channels"

    if not delivered:
        out: dict[str, Any] = {
            "ok": False,
            "delivered": False,
            "title": title,
            "body": body,
            "notify": notify_res,
            "run": target_run,
        }
        if reason:
            out["reason"] = reason
            if isinstance(notify_res, dict) and notify_res.get("message"):
                out["message"] = str(notify_res["message"])
        if err_msg:
            out["error"] = err_msg[:240]
        return out

    delivered_at = _now_utc().isoformat(timespec="seconds")
    target_run["telegram_delivered_at"] = delivered_at

    if not target_run.get("dry_run"):
        try:
            data_dir = _resolve_data_dir()
            data_dir.mkdir(parents=True, exist_ok=True)
            latest_path = data_dir / LATEST_FILENAME
            on_disk = load_latest()
            if isinstance(on_disk, dict) and (
                run is None or on_disk.get("run_id") == target_run.get("run_id")
            ):
                on_disk["telegram_delivered_at"] = delivered_at
                persisted_run = on_disk
            else:
                persisted_run = target_run
            await asyncio.to_thread(
                _atomic_write_text,
                latest_path,
                json.dumps(persisted_run, ensure_ascii=False, indent=2),
            )
            target_run = persisted_run
        except Exception as exc:
            logger.warning("dreamstate failed persisting telegram_delivered_at: %s", exc)

    try:
        from . import event_bus  # type: ignore[attr-defined]

        event_bus.publish("dreamstate", target_run)
    except ImportError:
        pass
    except Exception as exc:
        logger.debug("dreamstate delivery event_bus publish failed: %s", exc)

    return {
        "ok": True,
        "delivered": True,
        "telegram_delivered_at": delivered_at,
        "title": title,
        "body": body,
        "notify": notify_res,
        "run": target_run,
    }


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
    use_llm: bool | None = None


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
    kwargs: dict[str, Any] = {
        "dry_run": req.dry_run,
        "run_consolidation": req.run_consolidation,
    }
    if req.use_llm is not None:
        kwargs["use_llm"] = req.use_llm
    run_record = await run_dreamstate(**kwargs)
    return {"ok": True, "run": run_record}


@router.post("/dreamstate/deliver", dependencies=[Depends(require_role("operator"))])
async def post_dreamstate_deliver() -> dict[str, Any]:
    return await deliver_morning_brief()
