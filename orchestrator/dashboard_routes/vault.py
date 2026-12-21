"""Vault path helpers, frontmatter parsing/writing, note readers, and seed data."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from common.security import audit_log

CC_FOLDER = "07_Command_Centre"
WRITING_PIPELINE_FOLDER = "04_Content"
WRITING_PIPELINE_FALLBACKS = [
    "04_Content",
    "09_Writing Pipline",
    "09_Writing Pipeline",
]
WRITING_STAGES = [
    ("00_Ideas", "Ideas"),
    ("01_Drafts", "Drafts"),
    ("02_Editing", "Editing"),
    ("03_Ready", "Ready"),
    ("04_Published", "Published"),
]


def _dash():
    """Late reference to orchestrator.dashboard so monkeypatches on the facade take effect."""
    from .. import dashboard as _d

    return _d


def _vault_root() -> Path | None:
    p = os.getenv("OBSIDIAN_VAULT_PATH")
    if not p:
        try:
            env = Path(__file__).resolve().parents[2] / ".env"
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("OBSIDIAN_VAULT_PATH="):
                    p = line.split("=", 1)[1].strip()
                    break
        except Exception:
            pass
    return Path(p) if p else None


VAULT = _vault_root()


def _base() -> Path | None:
    root = _dash()._vault_root()
    return (root / CC_FOLDER) if root else None


_NUM_INT = re.compile(r"-?\d+")
_NUM_FLOAT = re.compile(r"-?\d+\.\d+")


def _coerce(v: str) -> Any:
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if _NUM_FLOAT.fullmatch(v):
        return float(v)
    if _NUM_INT.fullmatch(v):
        return int(v)
    if v in ("true", "false"):
        return v == "true"
    return v


def _parse_frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    block = text[3:end].strip("\n")
    out: dict[str, Any] = {}
    for line in block.splitlines():
        line = line.rstrip()
        if not line or ":" not in line or line.lstrip().startswith("#"):
            continue
        key, val = line.split(":", 1)
        out[key.strip()] = _coerce(val.strip())
    return out


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end == -1:
        return text
    return text[end + 4 :].lstrip("\n")


def _slugify_title(title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")
    return slug[:80] or "content-item"


def _yaml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


def _frontmatter_block(fm: dict[str, Any]) -> str:
    return "---\n" + "\n".join(f"{k}: {_yaml_value(v)}" for k, v in fm.items()) + "\n---\n"


def _write_note(path: Path, fm: dict[str, Any], body: str) -> None:
    path.write_text(_frontmatter_block(fm) + body.lstrip("\n"), encoding="utf-8")


def _load_items(folder: str) -> list[dict[str, Any]] | None:
    """Read every note in a source folder into a list of frontmatter dicts."""
    base = _dash()._base()
    if not base:
        return None
    d = base / folder
    if not d.is_dir():
        return None
    items: list[dict[str, Any]] = []
    for p in sorted(d.glob("*.md")):
        try:
            fm = _parse_frontmatter(p.read_text(encoding="utf-8"))
            if fm:
                items.append(fm)
        except Exception:
            continue
    return items or None


def create_deliverable_from_production(
    production: dict[str, Any], *, actor: str = "operator", note: str = ""
) -> dict[str, Any]:
    """Create a vault-backed Deliverables note from a completed production."""
    d = _dash()
    base = d._base()
    vault = d._vault_root()
    if not base or not vault:
        raise RuntimeError("OBSIDIAN_VAULT_PATH is not configured")
    folder = base / "Deliverables"
    folder.mkdir(parents=True, exist_ok=True)
    pid = production.get("production_id")
    if pid:
        # A document production already has its note: hand off by updating it
        # rather than creating a second record of the same deliverable.
        for existing in sorted(folder.glob("*.md")):
            try:
                text = existing.read_text(encoding="utf-8")
            except Exception:
                continue
            current = _parse_frontmatter(text)
            if current.get("production_id") != pid:
                continue
            current.update({
                "handoff_at": datetime.now().isoformat(timespec="seconds"),
                "handoff_by": actor,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            })
            if note:
                current["handoff_note"] = re.sub(r"\s+", " ", note).strip()[:300]
            _write_note(existing, current, _strip_frontmatter(text))
            audit_log("production.deliverable.update", {
                "production_id": pid,
                "path": existing.relative_to(vault).as_posix(),
                "actor": actor,
            })
            return {
                "ok": True,
                "path": existing.relative_to(vault).as_posix(),
                "item": current,
                "updated": True,
            }
    title = production.get("title") or "Untitled production"
    path = folder / f"{_slugify_title(title)}.md"
    i = 2
    while path.exists():
        path = folder / f"{_slugify_title(title)}-{i}.md"
        i += 1
    state = production.get("state") or ""
    review = production.get("review") or {}
    evidence = "Strong evidence" if production.get("research") else "Evidence not recorded"
    fm = {
        "title": title,
        "cap": "Content Studio",
        "type": production.get("format") or "Production",
        "status": "Reviewed" if state in ("publish", "measure") else state,
        "st": "st-good" if state in ("publish", "measure") else "st-warn",
        "meta": f"Production {state}",
        "production_id": production.get("production_id"),
        "project": production.get("project") or "",
        "source": "Production",
        "readiness": "Client-ready" if state in ("publish", "measure") else "Internal-ready",
        "evidence": evidence,
        "confidence": (production.get("intelligence") or {}).get("confidence") or "Medium",
        "next_action": "Prepare client handoff",
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    fm = {k: v for k, v in fm.items() if v not in ("", None)}
    body = "\n".join([
        f"# {title}",
        "",
        "## Production Handoff",
        "",
        f"- Production ID: {production.get('production_id')}",
        f"- State: {state}",
        f"- Format: {production.get('format')}",
        f"- Project: {production.get('project') or 'Not recorded'}",
        f"- Actor: {actor}",
        f"- Note: {note or 'Not recorded'}",
        "",
        "## Readiness",
        "",
        f"- Evidence: {evidence}",
        f"- Review recorded: {'yes' if review else 'no'}",
        f"- Linked assets: {len(production.get('linked_assets') or [])}",
        "",
        "## Source Summary",
        "",
        "This deliverable was created from a Content Studio production record. "
        "Use the production ID to inspect the full brief, research, script, asset plan, review, approvals, and events.",
        "",
    ])
    _write_note(path, fm, body)
    audit_log("production.deliverable.create", {
        "production_id": production.get("production_id"),
        "path": path.relative_to(vault).as_posix(),
        "actor": actor,
    })
    return {
        "ok": True,
        "path": path.relative_to(vault).as_posix(),
        "item": fm,
    }


def _writing_root(create: bool = False) -> Path | None:
    root = _dash()._vault_root()
    if not root:
        return None
    configured = os.getenv("WRITING_PIPELINE_PATH", "").strip()
    candidates = [configured] if configured else []
    candidates.extend(p for p in WRITING_PIPELINE_FALLBACKS if p not in candidates)
    pipeline = root / candidates[0]
    for rel in candidates:
        candidate = root / rel
        if candidate.is_dir():
            pipeline = candidate
            break
    if create:
        for folder, _ in WRITING_STAGES:
            (pipeline / folder).mkdir(parents=True, exist_ok=True)
    return pipeline


# ---------------------------------------------------------------------------
# Seed data — returned only if the vault or a folder is unavailable / demo=1
# ---------------------------------------------------------------------------

SEED_DELIVERABLES = [
    {"title": "Online retention: sector benchmark and drivers", "cap": "Sector Intelligence & Evidence",
     "type": "PDF briefing", "status": "Reviewed", "st": "st-good", "meta": "18 pages · 12 Jun"},
    {"title": "MPH curriculum map and outcomes alignment", "cap": "Learning & Curriculum Design",
     "type": "Curriculum map", "status": "Draft for review", "st": "st-warn", "meta": "9 Jun"},
]
SEED_CONTENT = {
    "Ideas": [
        {"t": "The micro-credential demand gap nobody costs", "p": "Article",
         "pillar": "Micro-credentials and workforce demand", "audience": "University executives",
         "intent": "Educate", "format": "Long-form article", "priority": 91,
         "confidence": "Medium", "effort": "High",
         "next_action": "Build the cost model and add a concrete workforce-demand example.",
         "signal": "Strategic gap", "source": "Idea backlog", "evidence": "Partial",
         "due": "Next week"},
    ],
    "Drafts": [
        {"t": "Adaptive versus technical: where education leaders misread the problem",
         "p": "LinkedIn", "m": "draft 2", "pillar": "AI in academic operations",
         "audience": "Education leaders", "intent": "Provoke", "format": "LinkedIn post",
         "priority": 88, "confidence": "High", "effort": "Low",
         "next_action": "Tighten the hook and add a sharper contrast between systems change and tooling.",
         "signal": "Ready to sharpen", "source": "Draft", "evidence": "Strong",
         "due": "Today"},
    ],
    "Editing": [
        {"t": "What AI agents already do in academic operations", "p": "LinkedIn",
         "m": "Tue 8:00am", "pillar": "AI in academic operations",
         "audience": "Operations leaders", "intent": "Educate", "format": "LinkedIn post",
         "priority": 76, "confidence": "High", "effort": "Low",
         "next_action": "Prepare a follow-up prompt for comments and save useful replies.",
         "signal": "Good timing", "source": "Calendar", "evidence": "Strong",
         "due": "Tue 8:00am"},
    ],
    "Ready": [
        {"t": "Andragogy is not a footnote", "p": "Article", "m": "1.2k reads",
         "pillar": "Teaching quality and regulation", "audience": "Learning leaders",
         "intent": "Educate", "format": "Article", "priority": 69,
         "confidence": "High", "effort": "Medium",
         "next_action": "Run final QA review before publish.",
         "signal": "Ready for QA", "source": "Writing pipeline",
         "evidence": "Performance signal", "views": "1.2k reads",
         "engagement": "Steady"},
    ],
}
SEED_ENG = [
    {"cap": "Sector Intelligence & Evidence", "title": "First-year online retention, read and recommendation",
     "lead": "Insights Strategist", "milestone": "Recommendation ready for sign-off",
     "st": "st-warn", "stl": "Awaiting review", "pct": 90},
]
SEED_INTEL = [
    {"src": "TEQSA", "date": "11 Jun",
     "head": "Consultation opens on teaching-qualification expectations for academic staff",
     "so": "The forcing function you have been writing about."},
]
SEED_KB_SOURCES = [
    {"name": "WijerCo capability briefs", "chunks": 210, "fresh": "Current", "st": "st-good"},
    {"name": "TEQSA & AQF reference set", "chunks": 340, "fresh": "Current", "st": "st-good"},
]
SEED_MEMORY_GROUPS = [
    {"g": "Identity", "items": ["Aaron Wijeratne, Academic Director at OES, Swinburne Online"]},
    {"g": "Preferences", "items": ["Lead with the point; no preamble or filler"]},
]
SEED_TRACE = [
    {"q": "Draft a proposal for a micro-credential in data literacy", "dept": "Learning & Curriculum Design",
     "model": "claude-opus-4.8", "conf": 91, "sources": 6, "ms": 4200, "cost": 0.021},
]
SEED_PRODUCTIVITY = {
    "tasks": {
        "overdue": [{"text": "Send Monash follow-up", "src": "2026-06-11", "due": "2026-06-13", "prio": "High"}],
        "today": [{"text": "Draft weekly scorecard", "src": "Week 23 - 2026", "due": None, "prio": "Medium"}],
        "priority": [{"text": "Submit Masters of Education application", "src": "05_Growth", "due": None, "prio": "Highest"}],
        "week": [{"text": "1-on-1 prep for staff reviews", "src": "Staff", "due": "2026-06-18", "prio": ""}],
    },
    "metrics": [
        {"key": "weight", "label": "Weight", "value": 98, "unit": "kg", "target": "Target 85kg", "st": "st-warn", "spark": [101, 100, 99, 98]},
        {"key": "protein", "label": "Protein (latest)", "value": 120, "unit": "g", "target": "Target 180g", "st": "st-mute", "spark": []},
        {"key": "workout", "label": "Workouts", "value": 3, "unit": "/7d", "target": "Target 6/wk", "st": "st-warn", "spark": []},
        {"key": "alcfree", "label": "Alcohol-free", "value": 4, "unit": "/7d", "target": "Target 4/wk", "st": "st-good", "spark": []},
    ],
    "okrs": [
        {"domain": "Professional", "focus": "Establishing the Foundation", "status": "Stablising", "st": "st-warn", "pct": 20, "done": 1, "total": 5},
        {"domain": "Physical", "focus": "Reach 85kg", "status": "Active", "st": "st-warn", "pct": 30, "done": 3, "total": 10},
    ],
    "projects": [
        {"title": "OLA 2.0", "status": "in progress", "st": "st-warn", "next": "Scope the redesign", "pct": 40},
        {"title": "MBA ReDesign", "status": "not started", "st": "st-mute", "next": "", "pct": 0},
    ],
    "weekly": {"title": "Week 23 - 2026", "focus": ["Hold the 5pm hard stop 4/5 days"], "revenue": None, "passive": None, "leads": None, "energy": None},
    "inbox": [{"text": "Idea: andragogy explainer thread", "src": "05_Knowledge", "due": None, "prio": ""}],
    "counts": {"open": 18, "surfaced": 6, "inbox": 3},
    "wip": {"count": 4, "limit": 3, "over": True, "flagged": 5},
    "goals": {"items": [{"tag": "OES", "count": 5, "weight": 14, "color": "#1f4d3f"}, {"tag": "Product", "count": 3, "weight": 7, "color": "#c28f1e"}, {"tag": "Profile", "count": 2, "weight": 6, "color": "#3f6f8f"}], "untagged": 4, "total": 10},
    "review": {
        "closed": [{"text": "Ship triage agent v1 to OES", "src": "2026-06-23", "done": "2026-06-23"}],
        "waiting": [{"text": "Platform team API spec", "src": "02_Projects", "sub": "started 9d ago"}],
        "attention": [{"text": "Review assessment-turnaround pilot data", "src": "2026-06-12", "sub": "overdue 5d"}],
        "momentum": {"this": 1, "prev": 3},
    },
    "vault": "Vault",
    "schedule": [
        {"time": "8:00", "title": "Writing block · LinkedIn", "meta": "Deep work · 60 min", "now": False},
        {"time": "9:30", "title": "OES product standup", "meta": "15 min · Delivery", "now": False},
        {"time": "11:00", "title": "Partner review · Swinburne Online", "meta": "45 min", "now": True},
        {"time": "1:00", "title": "1:1 · Course coordinator", "meta": "Capability · 30 min", "now": False},
        {"time": "3:30", "title": "Academic board prep", "meta": "Decision paper · 60 min", "now": False},
    ],
    "timeTracked": {
        "days": [
            {"d": "M", "deep": 3, "meet": 4}, {"d": "T", "deep": 5, "meet": 3},
            {"d": "W", "deep": 2, "meet": 5}, {"d": "T", "deep": 6, "meet": 2},
            {"d": "F", "deep": 1, "meet": 2},
        ],
        "deepHours": 17, "meetHours": 16, "weekHours": 33,
    },
    "reading": [
        {"title": "Leadership Without Easy Answers", "source": "Heifetz", "pct": 64},
        {"title": "The teaching-research nexus, revisited", "source": "Article", "pct": 20},
        {"title": "TEQSA 2026 consultation paper", "source": "Memo", "pct": 0},
        {"title": "Andragogy in practice", "source": "Up next", "pct": None},
    ],
}
