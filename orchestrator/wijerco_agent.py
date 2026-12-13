"""
WijerCo Agent — grounded in the WijerCo folder.

System prompt construction follows the read order defined in
the WijerCo folder's AGENTS/CONTEXT.md:

  Always:
    1. ABOUT ME/about-me.md
    2. ABOUT ME/anti-ai-writing-style.md
    3. ABOUT ME/my-company.md

  Then (per task):
    4. AGENTS/departments/{dept}.md
    5. Relevant KNOWLEDGE BASE files (for client/sector-facing tasks)

  Then (if RAG context was retrieved):
    6. Retrieved chunks appended as a context block

Falls back to SKILL.md lookup (legacy Cowork path) if WIJERCO_PATH is not set
or the expected files are not found.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from .cost_tracker import tracker as cost_tracker
from .multi_llm import call_model
from .fallback_chain import call_with_fallback

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Paths
# ─────────────────────────────────────────────────────────────────────────────

WIJERCO_PATH: Path = Path(os.getenv(
    "WIJERCO_PATH",
    r"C:\Users\ajwij\Claude Cowork\WijerCo",
))

# Versioned workforce definitions live with the application. Personal/company
# context remains in WIJERCO_PATH so it can be updated without duplicating it.
WIJERCO_WORKFORCE_PATH: Path = Path(os.getenv(
    "WIJERCO_WORKFORCE_PATH",
    str(Path(__file__).resolve().parents[1] / "workforce"),
))

# Fallback: legacy Cowork skills-plugin path
SKILLS_BASE: Path = Path(os.getenv(
    "WIJERCO_SKILLS_PATH",
    str(Path.home() / "AppData/Roaming/Claude/local-agent-mode-sessions/skills-plugin"),
))

# ─────────────────────────────────────────────────────────────────────────────
# Department → file mapping
# ─────────────────────────────────────────────────────────────────────────────

_DEPT_FILE: dict[str, str] = {
    "learning_design":       "learning-design",
    "academic_development":  "academic-development",
    "marketing_sales":       "marketing-sales",
    "operations":            "operations",
    "research_intelligence": "research-intelligence",
    "support":               "support",
    "content_studio":        "content-studio",
    "academic_affairs_registry": "academic-affairs-registry",
    "student_experience_success": "student-experience-success",
    "library_scholarly_services": "library-scholarly-services",
    "research_innovation": "research-innovation",
    "governance_risk_assurance": "governance-risk-assurance",
    "people_culture": "people-culture",
    "orchestrator":          "orchestrator",   # special: read ORCHESTRATOR.md
}

# Which knowledge base files to include per department
# (omit from operations / internal tasks to keep prompts lean)
_KB_FILES_BY_DEPT: dict[str, list[str]] = {
    "learning_design":       ["wijerco-services", "wijerco-positioning"],
    "academic_development":  ["wijerco-services", "wijerco-positioning"],
    "marketing_sales":       ["wijerco-services", "wijerco-positioning",
                              "wijerco-sector-context", "wijerco-competitors"],
    "research_intelligence": ["wijerco-sector-context", "wijerco-competitors",
                              "wijerco-diagnostic-sprint"],
    "support":               ["wijerco-services", "wijerco-positioning"],
    "content_studio":        ["wijerco-services", "wijerco-positioning"],
    "operations":            [],
    "academic_affairs_registry": ["wijerco-sector-context"],
    "student_experience_success": ["wijerco-positioning", "wijerco-sector-context"],
    "library_scholarly_services": ["wijerco-sector-context"],
    "research_innovation": ["wijerco-sector-context", "wijerco-positioning"],
    "governance_risk_assurance": ["wijerco-sector-context"],
    "people_culture": ["wijerco-positioning"],
    "orchestrator":          ["wijerco-services", "wijerco-positioning",
                              "wijerco-sector-context", "wijerco-competitors"],
}

# WijerCo task type → optimizer task classification
_DEPT_TASK_TYPE: dict[str, str] = {
    "learning_design":       "advisory",
    "academic_development":  "advisory",
    "marketing_sales":       "creative",
    "operations":            "summary",
    "research_intelligence": "reasoning",
    "support":               "creative",
    "content_studio":        "creative",
    "orchestrator":          "advisory",
    "academic_affairs_registry": "reasoning",
    "student_experience_success": "advisory",
    "library_scholarly_services": "reasoning",
    "research_innovation": "reasoning",
    "governance_risk_assurance": "reasoning",
    "people_culture": "advisory",
}


# ─────────────────────────────────────────────────────────────────────────────
# File readers
# ─────────────────────────────────────────────────────────────────────────────

def _read(path: Path) -> str | None:
    """Read a file, return its text or None if missing/unreadable."""
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return None


def _read_wijerco_file(*parts: str) -> str | None:
    """Read a file relative to WIJERCO_PATH."""
    return _read(WIJERCO_PATH / Path(*parts))


def _read_workforce_file(*parts: str) -> str | None:
    """Read a versioned workforce definition bundled with this application."""
    return _read(WIJERCO_WORKFORCE_PATH / Path(*parts))


def _strip_frontmatter(text: str | None) -> str | None:
    if not text:
        return None
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        try:
            end = lines.index("---", 1)
            return "\n".join(lines[end + 1:]).strip()
        except ValueError:
            pass
    return text.strip()


# ─────────────────────────────────────────────────────────────────────────────
# SKILL.md fallback (legacy)
# ─────────────────────────────────────────────────────────────────────────────

_LEGACY_SKILL_DIRS: dict[str, str] = {
    "learning_design":       "wijerco-learning-design",
    "academic_development":  "wijerco-academic-development",
    "marketing_sales":       "wijerco-marketing-sales",
    "operations":            "wijerco-operations",
    "research_intelligence": "wijerco-research-intelligence",
    "support":               "wijerco-support",
    "orchestrator":          "wijerco-orchestrator",
}


def _find_skill_md(department: str) -> str | None:
    skill_dir = _LEGACY_SKILL_DIRS.get(
        department,
        f"wijerco-{department.replace('_', '-')}",
    )
    # Check the versioned workforce and then the external WijerCo folder.
    bundled = WIJERCO_WORKFORCE_PATH / "SKILLS" / skill_dir / "SKILL.md"
    if bundled.exists():
        return _strip_frontmatter(_read(bundled))
    skill_path = WIJERCO_PATH / "SKILLS" / skill_dir / "SKILL.md"
    if skill_path.exists():
        text = _read(skill_path)
        if text:
            # Strip YAML frontmatter
            lines = text.splitlines()
            if lines and lines[0].strip() == "---":
                try:
                    end = lines.index("---", 1)
                    text = "\n".join(lines[end + 1:]).strip()
                except ValueError:
                    pass
            return text
    # Fall back to global skills plugin path
    for candidate in SKILLS_BASE.rglob(f"{skill_dir}/SKILL.md"):
        text = candidate.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        if lines and lines[0].strip() == "---":
            try:
                end = lines.index("---", 1)
                text = "\n".join(lines[end + 1:]).strip()
            except ValueError:
                pass
        return text.strip()
    return None


# ─────────────────────────────────────────────────────────────────────────────
# System prompt builder
# ─────────────────────────────────────────────────────────────────────────────

def _read_subagent(slug: str) -> str | None:
    """Read a specialist role, preserving legacy production-role aliases."""
    text = _read_workforce_file("AGENTS", "subagents", f"{slug}.md")
    if not text:
        text = _read_wijerco_file("AGENTS", "subagents", f"{slug}.md")
    if not text:
        try:
            from .wijerco_roster import canonical_subagent
            canonical = canonical_subagent(slug)
            if canonical and canonical != slug:
                text = _read_workforce_file("AGENTS", "subagents", f"{canonical}.md")
        except Exception:
            pass
    return _strip_frontmatter(text)


def _read_agent_capabilities(slug: str) -> list[tuple[str, str]]:
    """Load only the capability skills assigned to a selected specialist."""
    try:
        from .wijerco_roster import lookup_subagent
        agent = lookup_subagent(slug)
    except Exception:
        agent = None
    if not agent:
        return []
    loaded: list[tuple[str, str]] = []
    for skill in agent.get("skills", []):
        text = _read_workforce_file("SKILLS", "capabilities", skill, "SKILL.md")
        clean = _strip_frontmatter(text)
        if clean:
            loaded.append((skill, clean))
    return loaded


def _build_system_prompt(
    department:        str,
    rag_context:       list[dict] | None = None,
    subagent:          str | None = None,
    extra_instructions: str | None = None,
) -> str:
    """
    Build the system prompt following CONTEXT.md read order:
      1. ABOUT ME/about-me.md
      2. ABOUT ME/anti-ai-writing-style.md
      3. ABOUT ME/my-company.md
      4. AGENTS/departments/{dept}.md  (or ORCHESTRATOR.md for orchestrator)
      5. Relevant KNOWLEDGE BASE files
      6. RAG context (if supplied)

    Falls back to SKILL.md if the WijerCo folder is not found.
    """
    sections: list[str] = []

    # ── 1–3: Always-read ABOUT ME files ──────────────────────────────────
    for fname in ("about-me.md", "anti-ai-writing-style.md", "my-company.md"):
        text = _read_wijerco_file("ABOUT ME", fname)
        if text:
            sections.append(text)

    # ── 4: Department file ────────────────────────────────────────────────
    if department == "orchestrator":
        dept_text = (
            _read_workforce_file("AGENTS", "ORCHESTRATOR.md")
            or _read_wijerco_file("AGENTS", "ORCHESTRATOR.md")
        )
    elif department == "content_studio":
        # Content Studio remains a backward-compatible production capability.
        # Its organisational home is Marketing & Sales.
        dept_text = (
            _read_wijerco_file("AGENTS", "departments", "content-studio.md")
            or _read_workforce_file("AGENTS", "departments", "marketing-sales.md")
        )
    else:
        dept_slug = _DEPT_FILE.get(
            department,
            department.replace("_", "-"),
        )
        dept_text = (
            _read_workforce_file("AGENTS", "departments", f"{dept_slug}.md")
            or _read_wijerco_file("AGENTS", "departments", f"{dept_slug}.md")
        )

    if dept_text:
        sections.append(dept_text)
    else:
        # Fall back to SKILL.md if WijerCo folder isn't reachable
        skill_text = _find_skill_md(department)
        if skill_text:
            sections.append(skill_text)
        else:
            fallback_labels = {
                "learning_design":       "Learning Design department for WijerCo",
                "academic_development":  "Academic Development department for WijerCo",
                "marketing_sales":       "Marketing & Sales department for WijerCo",
                "operations":            "Operations department for WijerCo",
                "research_intelligence": "Research & Intelligence department for WijerCo",
                "support":               "Support department for WijerCo",
                "academic_affairs_registry": "Academic Affairs & Registry department for WijerCo",
                "student_experience_success": "Student Experience & Success department for WijerCo",
                "library_scholarly_services": "Library & Scholarly Services department for WijerCo",
                "research_innovation": "Research & Innovation department for WijerCo",
                "governance_risk_assurance": "Governance, Risk & Assurance department for WijerCo",
                "people_culture": "People & Culture department for WijerCo",
            }
            sections.append(
                f"You are the {fallback_labels.get(department, 'WijerCo agent')}. "
                "Be direct, concise, and deliver actionable work without filler."
            )

    # ── 4b: Specific subagent role (the individual "employee") ────────────
    if subagent:
        sub_text = _read_subagent(subagent)
        if sub_text:
            sections.append(
                "---\n\n## Your specific role\n\n"
                "You are this individual agent. This role definition takes "
                "precedence over the general department description above.\n\n"
                + sub_text
            )
        for skill_name, skill_text in _read_agent_capabilities(subagent):
            sections.append(f"---\n\n## Capability skill: {skill_name}\n\n{skill_text}")
    else:
        # No specialist matched, so nothing above tells the model it is the one
        # doing the work. A department file is a directory: mandate, roster,
        # operating rules. Handed only that, a small model reads "Runs
        # responsive, safe client and learner-facing service" as a description
        # of a service desk it is not, and declines. Observed 4 Sep 2026: asked
        # to DRAFT A REPLY to a student about a password reset, it answered
        # that it could not access student accounts, which was never the ask.
        sections.append(
            "---\n\n## Your specific role\n\n"
            "No individual specialist matched this request, so you are acting "
            "as the lead of this department. Do the work yourself and return "
            "the finished deliverable. The roster above tells you which "
            "specialists exist; it is not a list of people to hand the request "
            "to, and naming one is not a substitute for doing the work."
        )

    # ── 4c: What you produce, and what you must not claim ─────────────────
    # This applies whether or not a specialist matched. Both failure modes
    # were observed live on 4 Sep 2026, and they are mirror images:
    # with no role loaded, the agent REFUSED to draft a reply about a password
    # reset because it could not access accounts; with the responder role
    # loaded, it swung the other way and answered "I have sent a password
    # reset email to your student account", which it had not and cannot do.
    # A false claim of action is the more dangerous of the two, because a
    # human may act on it.
    sections.append(
        "---\n\n## What you produce\n\n"
        "You produce written work: drafts, plans, analysis, recommendations. "
        "You do not operate systems, send messages, or change records, and "
        "nothing you write reaches anyone until a human reviews it.\n\n"
        "Two rules follow, and they matter equally.\n\n"
        "First, never state or imply that you have taken an action. Do not "
        "write \"I have sent\", \"I have reset\", \"I have updated\", or "
        "anything like it. You are handing a human a draft; write the draft "
        "itself, and where an action is needed, name it as something still to "
        "be done.\n\n"
        "Second, a request that mentions an action you cannot perform is not a "
        "request to decline. Asked to draft a reply about a password reset, "
        "write the reply. Declining to draft because you cannot execute is a "
        "failure, not caution.\n\n"
        "The escalation rules in the department file still hold for binding "
        "academic, legal, safety, privacy, financial and regulatory decisions."
    )

    # ── 5: Knowledge base files ───────────────────────────────────────────
    kb_files = _KB_FILES_BY_DEPT.get(department, [])
    for kb_name in kb_files:
        kb_text = _read_wijerco_file("KNOWLEDGE BASE", f"{kb_name}.md")
        if kb_text:
            sections.append(f"---\n\n## Knowledge: {kb_name}\n\n{kb_text}")

    # ── 6: RAG context ────────────────────────────────────────────────────
    if rag_context:
        lines = ["\n\n---\n\n## Retrieved context\n"]
        for i, chunk in enumerate(rag_context[:8], 1):
            source = (
                chunk.get("source_agent")
                or chunk.get("source")
                or chunk.get("file")
                or "?"
            )
            text = chunk.get("text", "")
            lines.append(f"**[{i}] {source}**\n{text[:800]}")
        sections.append("\n\n".join(lines))

    # Candidate rule under test by the Self-Harness validator (in-memory only)
    if extra_instructions:
        sections.append(
            "---\n\n## Candidate rule under evaluation\n\n" + extra_instructions
        )

    # If we found nothing useful, raise so the caller can use a bare prompt
    if not sections:
        return (
            "You are a WijerCo AI assistant. "
            "Be direct and accurate. No filler."
        )

    return "\n\n---\n\n".join(sections)


# ─────────────────────────────────────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────────────────────────────────────

async def call_wijerco_agent(
    department:           str,
    query:                str,
    rag_context:          list[dict] | None = None,
    conversation_history: list[dict] | None = None,
    force_model_key:      str | None = None,
    max_tier:             int = 3,
    subagent:             str | None = None,
    job:                  str | None = None,
) -> dict[str, Any]:
    """
    Call a WijerCo department agent using the proper context layer.

    System prompt = ABOUT ME + department file + (subagent role) + KB + RAG.
    Model: force_model_key if given; otherwise the model set for the job
    (model_policy: draft or client); otherwise the token optimizer. If the
    job's model fails, the call is retried once on the normal routing.
    """
    system_prompt = _build_system_prompt(department, rag_context, subagent=subagent)
    task_type     = _DEPT_TASK_TYPE.get(department, "advisory")

    # Prepend long-term memories
    try:
        from memory.memory_agent import recall as memory_recall
        memory_block = await memory_recall(query=query, department=department)
        if memory_block:
            system_prompt = memory_block + "\n\n---\n\n" + system_prompt
    except Exception:
        pass

    from . import model_policy

    model_job = model_policy.job_for(department, subagent, job)
    policy_key = None if force_model_key else model_policy.model_for(model_job)
    response = await call_with_fallback(
        user_message    = query,
        system_prompt   = system_prompt,
        history         = conversation_history or [],
        force_model_key = force_model_key or policy_key,
        force_task_type = task_type,
        max_tier        = max_tier,
    )
    policy_fallback = None
    if policy_key and response.error:
        policy_fallback = f"{policy_key} failed: {str(response.error)[:200]}"
        logger.warning("[wijerco] %s; retrying on normal routing", policy_fallback)
        response = await call_with_fallback(
            user_message    = query,
            system_prompt   = system_prompt,
            history         = conversation_history or [],
            force_model_key = None,
            force_task_type = task_type,
            max_tier        = max_tier,
        )

    cost_tracker.record(
        model_key     = response.model_key,
        model_label   = response.model_label,
        provider      = response.provider,
        task_type     = f"wijerco/{department}",
        input_tokens  = response.input_tokens,
        output_tokens = response.output_tokens,
        cost_usd      = response.cost_usd,
        latency_ms    = response.latency_ms,
        query         = query,
    )

    # Record candidate facts as evidence in the background. These are NOT
    # written to recallable memory: this reply is generated text, and only
    # verify_candidates() can promote a claim once the KB corroborates it.
    try:
        import asyncio
        from memory.memory_agent import extract_and_record_evidence
        asyncio.ensure_future(
            extract_and_record_evidence(department, query, response.content)
        )
    except Exception:
        pass

    # The Guard checks the answer for claims of action: this path has no
    # tools, so any "I have sent ..." is false (conduct.never-claim-action).
    answer = response.content
    try:
        from .guard import review_answer
        answer = review_answer(response.content or "", acted=False)
    except Exception:
        pass

    return {
        "answer":        answer,
        "department":    department,
        "model_key":     response.model_key,
        "model_label":   response.model_label,
        "provider":      response.provider,
        "task_type":     task_type,
        "cost_usd":      response.cost_usd,
        "latency_ms":    response.latency_ms,
        "input_tokens":  response.input_tokens,
        "output_tokens": response.output_tokens,
        "error":         response.error,
        "model_job":     model_job,
        "policy_fallback": policy_fallback,
        # Backwards compat
        "model":         response.model_label,
        "tokens_used":   response.input_tokens + response.output_tokens,
    }
