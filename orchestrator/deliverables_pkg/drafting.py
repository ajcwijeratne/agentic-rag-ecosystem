"""Agentic drafting steps, retrieval, placeholder/gate checks, and pipeline runner."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import HTTPException

from common.security import audit_log

from .. import governance, production
from ..doc_types import GUARDRAILS, get_type, is_document
from .models import (
    DOC_NEXT,
    DRAFTING_STATES,
    GATE,
    STAGE_LABELS,
    _add_cost,
    _append_note,
    _deliverable_for,
    _facade,
    _latest_approval,
    _now,
    _one_line,
    _set_document,
)

logger = logging.getLogger(__name__)

_FEE_RE = re.compile(
    r"(\$\s?\d|\bAUD\s?\d|\bfees?\b|\bpric(?:e|es|ing)\b|\bday rate\b|\bper hour\b|\bcost estimate\b)",
    re.I,
)
_SECTION_WEIGHT = {
    "summary": 0.6,
    "decision sought": 0.5,
    "next steps": 0.5,
    "team": 0.7,
    "risks": 0.9,
    "findings": 1.6,
    "options": 1.7,
    "approach": 1.6,
    "deliverables and timeline": 1.3,
    "recommendation": 1.1,
    "recommendations": 1.1,
}


async def _call_agent(
    department: str,
    subagent: str | None,
    query: str,
    rag_context: list[dict] | None = None,
    force_model_key: str | None = None,
) -> dict[str, Any]:
    from ..wijerco_agent import call_wijerco_agent

    return await call_wijerco_agent(
        department=department,
        query=query,
        rag_context=rag_context or [],
        conversation_history=[],
        subagent=subagent,
        force_model_key=force_model_key,
        job="client",
    )


async def _agent(
    department: str,
    subagent: str | None,
    query: str,
    rag_context: list[dict] | None = None,
    model: str | None = None,
) -> tuple[str, float]:
    dl = _facade()
    if model:
        result = await dl._call_agent(department, subagent, query, rag_context, force_model_key=model)
    else:
        result = await dl._call_agent(department, subagent, query, rag_context)
    if not isinstance(result, dict):
        return str(result or ""), 0.0
    answer = str(result.get("answer") or "")
    if not answer.strip():
        raise RuntimeError(result.get("error") or f"{department}/{subagent} returned no output")
    return answer, float(result.get("cost_usd") or 0.0)


async def _retrieve(query: str, top_k: int = 8) -> list[dict[str, Any]]:
    if os.getenv("DELIVERABLES_RETRIEVAL", "on").strip().lower() in ("off", "0", "false"):
        return []

    def _search_in_own_loop() -> list[dict[str, Any]]:
        from rag.retriever import search

        return list(asyncio.run(search(query, top_k=top_k)))

    try:
        hits = await asyncio.wait_for(asyncio.to_thread(_search_in_own_loop), timeout=90)
    except Exception as exc:  # noqa: BLE001 - retrieval is best effort
        logger.info("deliverables retrieval skipped: %s", exc)
        return []
    try:
        from ..guard import note_context  # constitution rule data.work-local

        note_context(hits)
    except Exception as exc:
        logger.debug("guard.note_context failed in deliverables retrieval: %s", exc)
    return hits


def _house_style(md: str) -> str:
    md = re.sub(r"[ \t]*—[ \t]*", ", ", md or "")
    md = re.sub(r"[ \t]+–[ \t]+", ", ", md)
    lines = []
    for line in md.split("\n"):
        stripped = line.strip()
        if not stripped.startswith("|") and re.match(r"^\[(\d+|To confirm)", stripped):
            line = "- " + stripped
        lines.append(line)
    return "\n".join(lines)


def _clean_markdown(text: str, title: str) -> str:
    md = (text or "").strip()
    fence = re.match(r"^```[a-zA-Z]*\s*\n(.*)\n```\s*$", md, re.S)
    if fence:
        md = fence.group(1).strip()
    heading = re.search(r"(?m)^#{1,6} ", md)
    if heading and heading.start() > 0:
        md = md[heading.start():]
    md = _house_style(md)
    if not md.startswith("# "):
        md = f"# {title}\n\n{md}"
    return md.rstrip() + "\n"


def _inputs(prod: dict[str, Any]) -> dict[str, Any]:
    brief = prod.get("brief") or {}
    return dict((brief.get("input") or {}) if isinstance(brief, dict) else {})


def _context_block(prod: dict[str, Any], spec: dict[str, Any]) -> str:
    inp = _inputs(prod)
    lines = [
        f"Document type: {spec['label']} ({spec['length']})",
        f"Title: {prod.get('title')}",
        f"Client: {inp.get('client') or 'Not recorded'}",
        f"Audience: {inp.get('audience') or 'Not recorded'}",
    ]
    if inp.get("due"):
        lines.append(f"Due: {inp['due']}")
    if spec["sections"]:
        lines.append("Required sections, in order: " + "; ".join(spec["sections"]))
    lines.append(f"Guidance: {spec['guidance']}")
    lines.append("")
    lines.append("Brief from Aaron:")
    lines.append(inp.get("brief") or "Not recorded")
    if inp.get("sources"):
        lines.append("")
        lines.append("Sources Aaron listed:")
        lines.append(inp["sources"])
    return "\n".join(lines)


def _parse_json(text: Any) -> Any:
    """Agent JSON, tolerating a preamble or a code fence anywhere in the reply."""
    parsed = production._parse_agent_output(text)
    if not (isinstance(parsed, dict) and "_raw" in parsed):
        return parsed
    raw = str(parsed.get("_raw") or "")
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.S)
    candidates = [fenced.group(1)] if fenced else []
    if "{" in raw and "}" in raw:
        candidates.append(raw[raw.find("{") : raw.rfind("}") + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return parsed


def _as_json(value: Any, limit: int = 12000) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)[:limit]


def _word_range(spec: dict) -> tuple[int, int]:
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", str(spec.get("words") or ""))]
    if len(nums) >= 2:
        return nums[0], nums[1]
    return (nums[0], nums[0]) if nums else (1200, 2000)


def _norm_heading(value: Any) -> str:
    return re.sub(r"[^a-z]+", " ", str(value or "").lower()).strip()


def _section_plan(prod: dict, spec: dict) -> list[dict[str, Any]]:
    """Required sections (Sources excluded), each with outline points and word budget."""
    outline = (prod.get("script") or {}).get("outline") or {}
    entries = outline.get("sections") if isinstance(outline, dict) else None
    entries = [e for e in (entries or []) if isinstance(e, dict)]
    by_heading = {_norm_heading(e.get("heading")): e for e in entries}
    headings = [h for h in spec["sections"] if h.lower() != "sources"]
    low, high = _word_range(spec)
    total = (low + high) / 2
    weights = [_SECTION_WEIGHT.get(h.lower(), 1.0) for h in headings]
    plan = []
    for i, heading in enumerate(headings):
        entry = by_heading.get(_norm_heading(heading)) or (entries[i] if i < len(entries) else {})
        points = entry.get("points") if isinstance(entry.get("points"), list) else []
        words = max(120, int(round(total * weights[i] / sum(weights), -1)))
        plan.append({"heading": heading, "points": [str(p) for p in points][:8], "words": words})
    return plan


def _clean_section(text: str, heading: str) -> str:
    md = (text or "").strip()
    fence = re.match(r"^```[a-zA-Z]*\s*\n(.*)\n```\s*$", md, re.S)
    if fence:
        md = fence.group(1).strip()
    first = re.search(r"(?m)^#{1,6} ", md)
    if first and first.start() > 0 and not md[: first.start()].strip().startswith(("-", "|", "*")):
        md = md[first.start() :]
    md = "\n".join(line for line in md.split("\n") if not re.match(r"^# ", line.strip()))
    cut = re.search(r"(?mi)^#{1,3}\s*(sources|references)\s*$", md)
    if cut:
        md = md[: cut.start()]
    md = md.strip()
    head = re.match(r"^##\s+.*$", md.split("\n", 1)[0]) if md else None
    if head:
        md = f"## {heading}" + ("\n" + md.split("\n", 1)[1] if "\n" in md else "")
    else:
        md = f"## {heading}\n\n{md}"
    return _house_style(md).rstrip() + "\n"


def _cited_numbers(markdown: str) -> set[int]:
    cited: set[int] = set()
    for group in re.findall(r"\[(\d+(?:\s*[,;\-\u2013]\s*\d+)*)\]", markdown or ""):
        for n in re.findall(r"\d+", group):
            cited.add(int(n))
    return cited


def _sources_block(prod: dict, body: str = "") -> str:
    """The Sources section, built from the research step's source list."""
    evidence = (prod.get("research") or {}).get("evidence") or {}
    items = evidence.get("sources") if isinstance(evidence, dict) else None
    cited = _cited_numbers(body)
    lines = []
    for i, source in enumerate(items or [], start=1):
        if isinstance(source, dict):
            ref = str(source.get("ref") or f"[{i}]").strip()
            if not ref.startswith("["):
                ref = f"[{ref}]"
            title = str(source.get("title") or "").strip()
            if title.startswith("---") or "cap:" in title:
                title = "Retrieved vault note"
            text = ", ".join(x for x in (title, str(source.get("detail") or "").strip()) if x)
        else:
            ref, text = f"[{i}]", str(source).strip()
        number = re.search(r"\d+", ref)
        if cited and number and int(number.group(0)) not in cited:
            continue
        lines.append(f"- {ref} {text or 'Source recorded without a title'}")
    if not lines:
        lines = ["- [To confirm: no sources were recorded for this draft]"]
    return "## Sources\n\n" + "\n".join(lines) + "\n"


def _draft_model() -> str | None:
    value = os.getenv("DELIVERABLES_DRAFT_MODEL", "").strip()
    return value or None


async def _write_section(
    prod: dict,
    spec: dict,
    section: dict,
    plan: list[dict],
    shared: str,
    written: str,
) -> dict[str, Any]:
    dl = _facade()
    dept, sub = spec["drafting"]
    heading, words = section["heading"], section["words"]
    others = "; ".join(s["heading"] for s in plan if s["heading"] != heading)
    points = "\n".join(f"- {p}" for p in section["points"]) or "- Follow the brief and the evidence."
    earlier = (
        "\n\nAlready written above. Do not restate its figures or points; build on them and refer back "
        f"briefly where needed:\n{written[-7000:]}"
        if written.strip()
        else ""
    )
    ask = (
        f'Write only the "## {heading}" section of this {spec["label"].lower()}. About {words} words. '
        f'Start with the line "## {heading}". Cover:\n{points}\n'
        f"Other sections ({others}) are written separately: do not repeat their content, and do not add a "
        "title or a sources list. Cite evidence inline as [n] using the numbered sources. Use a markdown "
        "table if this section compares options or figures. Use short paragraphs and specific detail from "
        "the evidence. Return only the markdown for this section."
        + (
            " This is a proposal: include no fees, prices, rates or cost estimates at all."
            if prod.get("format") == "proposal"
            else ""
        )
    )
    model = _draft_model()
    cost = 0.0
    text, c = await dl._agent(dept, sub, f"{shared}{earlier}\n\nTask: {ask}", model=model)
    cost += c
    md = _clean_section(text, heading)
    dr = dl._render_module()
    got = dr.word_count(md)
    expanded = False
    if got < 0.6 * words:
        more, c = await dl._agent(
            dept,
            sub,
            f'{shared}{earlier}\n\nThis draft of the "## {heading}" section is {got} words; it needs about {words}. '
            "Expand it with more specific detail, examples and implications drawn from the evidence and the "
            "brief. Keep every citation and [To confirm] marker, do not invent facts, and do not add a title "
            f"or a sources list. Return only the expanded section.\n\n{md}",
            model=model,
        )
        cost += c
        longer = _clean_section(more, heading)
        if dr.word_count(longer) > got:
            md, got, expanded = longer, dr.word_count(longer), True
    return {"heading": heading, "target": words, "words": got, "expanded": expanded, "markdown": md, "cost": cost}


async def _step_brief(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    dl = _facade()
    dept, sub = spec["drafting"]
    query = (
        f"{_context_block(prod, spec)}\n\n{GUARDRAILS}\n\n"
        "Task: turn this into a structured brief for the writer. Return only JSON:\n"
        '{"purpose": "...", "audience": "...", "decision_or_ask": "...", "key_questions": ["..."], '
        '"sections": [{"heading": "...", "intent": "..."}], "must_include": ["..."], "open_questions": ["..."]}'
    )
    answer, cost = await dl._agent(dept, sub, query)
    parsed = _parse_json(answer)
    production.update_production(prod["production_id"], brief={"input": _inputs(prod), "brief": parsed})
    return {"note": f"brief by {dept}/{sub}", "cost": cost}


async def _step_research(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    dl = _facade()
    inp = _inputs(prod)
    if spec.get("needs_source"):
        src = inp.get("source_deliverable_id")
        text = ""
        if src:
            try:
                _p, _fm, body = dl.read_note(str(src))
                text = dl._render_module().split_working_notes(body)[0]
            except HTTPException:
                text = ""
        if not text.strip():
            raise RuntimeError("the source deliverable for this deck has no document text")
        production.update_production(
            prod["production_id"],
            research={"source_document": src, "excerpt": text[:20000]},
        )
        return {"note": f"source document {src} loaded", "cost": 0.0}

    brief = (prod.get("brief") or {}).get("brief") or {}
    questions = " ".join(str(q) for q in (brief.get("key_questions") or [])[:5]) if isinstance(brief, dict) else ""
    chunks = await dl._retrieve(f"{prod.get('title')}. {inp.get('brief', '')[:400]} {questions}".strip())
    dept, sub = spec.get("research") or spec["drafting"]
    query = (
        f"{_context_block(prod, spec)}\n\nStructured brief:\n{_as_json(brief)}\n\n"
        "Retrieved context, if any, is in your system prompt numbered [1] onwards.\n\n"
        f"{GUARDRAILS}\n\n"
        "Task: list the evidence the writer may use. Use only the retrieved context and the sources Aaron "
        "listed. Return only JSON:\n"
        '{"facts": [{"claim": "...", "source": "[n] or source name"}], '
        '"sources": [{"ref": "[n]", "title": "...", "detail": "file, section or URL"}], '
        '"gaps": ["evidence that is missing"]}'
    )
    answer, cost = await dl._agent(dept, sub, query, rag_context=chunks)
    parsed = _parse_json(answer)
    retrieved = [
        {"file": c.get("file") or c.get("source"), "section": c.get("section"), "score": c.get("score")}
        for c in chunks
    ]
    production.update_production(prod["production_id"], research={"retrieved": retrieved, "evidence": parsed})
    gaps = parsed.get("gaps") if isinstance(parsed, dict) else None
    if gaps:
        dl.update_note(did, body=_append_note("Evidence gaps", "\n".join(f"- {g}" for g in gaps[:12])))
    return {"note": f"research by {dept}/{sub}, {len(chunks)} retrieved chunks", "cost": cost}


async def _step_outline(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    dl = _facade()
    dept, sub = spec["drafting"]
    research = prod.get("research") or {}
    if spec.get("needs_source"):
        evidence = {"source_document_excerpt": str(research.get("excerpt") or "")[:12000]}
        shape = '{"slides": [{"title": "...", "message": "one sentence", "points": ["..."]}]}'
        ask = "Plan a deck of 8 to 12 slides, one message per slide, drawn only from the source document."
    else:
        evidence = research.get("evidence") or {}
        shape = '{"sections": [{"heading": "...", "points": ["..."]}]}'
        ask = "Outline the document section by section, following the required sections."
    query = (
        f"{_context_block(prod, spec)}\n\nStructured brief:\n{_as_json((prod.get('brief') or {}).get('brief'))}\n\n"
        f"Evidence:\n{_as_json(evidence)}\n\n{GUARDRAILS}\n\nTask: {ask} Return only JSON:\n{shape}"
    )
    answer, cost = await dl._agent(dept, sub, query)
    parsed = _parse_json(answer)
    production.update_production(prod["production_id"], script={"outline": parsed})
    return {"note": f"outline by {dept}/{sub}", "cost": cost}


async def _step_draft(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    dl = _facade()
    dr = dl._render_module()
    dept, sub = spec["drafting"]
    title = prod.get("title") or did
    research = prod.get("research") or {}
    outline = (prod.get("script") or {}).get("outline")
    brief_json = _as_json((prod.get("brief") or {}).get("brief"))
    cost = 0.0
    sections_meta: list[dict[str, Any]] = []
    if spec.get("needs_source"):
        fmt = (
            "Write the deck in this exact markdown format:\n"
            f"# {title}\nOne-line subtitle\n\n## The slide's message as a short title (no slide numbers)\n"
            "- up to five short bullets\n"
            "Notes: two to four sentences the presenter says out loud.\n\n"
            "Repeat the ## block for each of 8 to 12 slides. Every slide must have a Notes: line. "
            "Use only facts from the source document."
        )
        query = (
            f"{_context_block(prod, spec)}\n\nStructured brief:\n{brief_json}\n\n"
            f"Source document:\n{str(research.get('excerpt') or '')[:16000]}\n\nOutline:\n{_as_json(outline)}\n\n"
            f"{GUARDRAILS}\n\nTask: {fmt}\nReturn only the markdown document, with no preamble."
        )
        answer, cost = await dl._agent(dept, sub, query)
        markdown = _clean_markdown(answer, title)
        detail = "deck"
    else:
        plan = _section_plan(prod, spec)
        shared = (
            f"{_context_block(prod, spec)}\n\nStructured brief:\n{brief_json}\n\n"
            f"Evidence (cite as [n]):\n{_as_json(research.get('evidence') or {}, 9000)}\n\n"
            f"Outline of the whole document:\n{_as_json(outline, 5000)}\n\n{GUARDRAILS}"
        )
        results = []
        for section in plan:
            written = "\n".join(r["markdown"] for r in results)
            results.append(await _write_section(prod, spec, section, plan, shared, written))
        cost = sum(r["cost"] for r in results)
        parts = [f"# {title}\n"] + [r["markdown"] for r in results]
        if any(h.lower() == "sources" for h in spec["sections"]):
            parts.append(_sources_block(prod, "\n".join(r["markdown"] for r in results)))
        markdown = "\n".join(p.rstrip() + "\n" for p in parts)
        sections_meta = [{k: r[k] for k in ("heading", "target", "words", "expanded")} for r in results]
        expanded = sum(1 for r in results if r["expanded"])
        detail = f"{len(results)} sections" + (f", {expanded} expanded" if expanded else "")

    polished_by = ""
    if spec.get("polish"):
        pdept, psub = spec["polish"]
        before = dr.word_count(markdown)
        ptext, pcost = await dl._agent(
            pdept,
            psub,
            f"Edit this {spec['label'].lower()} for clarity and flow. Keep its length (within 10 percent), "
            "every heading, table, citation and [To confirm] marker. Do not add facts, fees or prices. "
            f"Return only the revised markdown.\n\n{GUARDRAILS}\n\n{markdown}",
        )
        cost += pcost
        polished = _clean_markdown(ptext, title)
        if dr.word_count(polished) >= 0.85 * before:
            markdown, polished_by = polished, f", polished by {pdept}/{psub}"

    words = dr.word_count(markdown)
    script = dict(prod.get("script") or {})
    script["draft"] = markdown
    if sections_meta:
        script["draft_sections"] = sections_meta
    production.update_production(prod["production_id"], script=script)
    dl.update_note(did, {"words": words}, body=_set_document(markdown))
    if prod.get("format") == "proposal":
        hits = sorted({m.group(0).strip() for m in _FEE_RE.finditer(markdown)})
        if hits:
            dl.update_note(
                did,
                body=_append_note(
                    "Check before approval",
                    "The proposal should carry no fees, but the draft mentions: " + ", ".join(hits[:8]),
                ),
            )
    return {"note": f"draft by {dept}/{sub}: {detail}, {words} words{polished_by}", "cost": cost}


async def _step_render(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    dl = _facade()
    rendered = await asyncio.to_thread(dl.render_version, did, final=False)
    production.update_production(
        prod["production_id"],
        edit_plan={"doc": {"version": rendered["version"], "file": rendered["file"], "final": False}},
    )
    skipped = " (asset_plan skipped for documents)" if prod.get("state") == "draft" else ""
    return {"note": f"rendered v{rendered['version']}{skipped}", "cost": 0.0, "render": rendered}


async def _step_review(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    dl = _facade()
    dept, sub = spec["reviewer"]
    _p, _fm, body = dl.read_note(did)
    doc_md = dl._render_module().split_working_notes(body)[0]
    sources = (
        ((prod.get("research") or {}).get("evidence") or {}).get("sources")
        if isinstance((prod.get("research") or {}).get("evidence"), dict)
        else None
    )
    required = "; ".join(spec["sections"]) or "title slide, 8 to 12 slides, notes on every slide"
    query = (
        f"Review this {spec['label'].lower()} before Aaron approves it for a client.\n"
        f"Check: evidence (every figure tied to a source), structure (required: {required}), audience fit "
        "(audience: " + str(_inputs(prod).get("audience") or "not recorded") + "), WijerCo voice (Australian "
        "English, short sentences, no em dashes), "
        + (
            "no fees, prices or rates anywhere (this is a proposal), "
            if prod.get("format") == "proposal"
            else "costs or prices stated only when a source supports them, "
        )
        + "no claims that anything was sent or agreed, and any [To confirm] markers left.\n"
        'Return only JSON: {"verdict": "pass" or "revise", "summary": "two sentences", '
        '"checks": {"evidence": "pass or fail: why", "structure": "...", "audience_fit": "...", '
        '"voice": "...", "costs": "..."}, "issues": ["specific fix"], '
        '"to_confirm": ["open item"]}\n\n'
        f"Sources available:\n{_as_json(sources or [], 4000)}\n\nDocument:\n{doc_md[:24000]}"
    )
    answer, cost = await dl._agent(dept, sub, query)
    parsed = _parse_json(answer)
    production.update_production(prod["production_id"], review=parsed)
    if isinstance(parsed, dict) and "_raw" not in parsed:
        checks = parsed.get("checks") or {}
        lines = [str(parsed.get("summary") or "").strip(), ""]
        lines.append(f"Verdict: {parsed.get('verdict') or 'not given'}")
        for key, value in checks.items():
            lines.append(f"- {key.replace('_', ' ').capitalize()}: {value}")
        issues = parsed.get("issues") or []
        if issues:
            lines += ["", "Fixes:"] + [f"- {x}" for x in issues[:10]]
        confirm = parsed.get("to_confirm") or []
        if confirm:
            lines += ["", "To confirm:"] + [f"- {x}" for x in confirm[:10]]
        text = "\n".join(lines).strip()
        evidence = str(checks.get("evidence") or "")
    else:
        text = str(parsed.get("_raw") if isinstance(parsed, dict) else parsed)
        evidence = ""
    ev_label = (
        "Strong evidence"
        if evidence.lower().startswith("pass")
        else "Check evidence"
        if evidence
        else "Not checked"
    )
    dl.update_note(did, {"evidence": ev_label}, body=_append_note(f"Quality review by {dept}/{sub}", text))
    return {
        "note": f"quality review by {dept}/{sub}: {(parsed or {}).get('verdict') if isinstance(parsed, dict) else 'done'}",
        "cost": cost,
    }


async def _step_publish(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    """Finalise after approval: clean final render, PDF, Client-ready record."""
    dl = _facade()
    rendered = await asyncio.to_thread(dl.render_version, did, final=True)
    pdf: dict[str, Any] = {"ok": False, "skipped": True}
    try:
        pdf = await asyncio.to_thread(dl._pdf_for, did, rendered["version"], Path(rendered["path"]))
    except Exception as exc:  # noqa: BLE001 - a PDF failure must not block approval
        pdf = {"ok": False, "error": str(exc)}
    approval = _latest_approval(prod["production_id"]) or {}
    fm = dl.update_note(
        did,
        {
            "approved_at": approval.get("at") or _now(),
            "approved_by": approval.get("actor") or "operator",
            "status": "Approved",
            "st": "st-good",
            "readiness": "Client-ready",
            "gate_status": "approved",
            "next_action": "Send it to the client yourself",
            "pdf_error": None if pdf.get("ok") or pdf.get("skipped") else _one_line(pdf.get("error"), 200),
        },
    )
    production.update_production(
        prod["production_id"],
        edit_plan={
            "doc": {
                "version": rendered["version"],
                "file": rendered["file"],
                "final": True,
                "pdf": fm.get("pdf_file") if pdf.get("ok") else None,
            }
        },
    )
    if prod.get("project"):
        try:
            from .. import operating

            operating.add_project_memory(
                prod["project"],
                f"Deliverable approved: {prod.get('title')} ({spec['label']}), v{rendered['version']}.",
                source="deliverables",
                meta={"deliverable_id": did, "production_id": prod["production_id"], "file": rendered["file"]},
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("deliverable %s project memory write failed: %s", did, exc)
    audit_log(
        "deliverable.finalise",
        {
            "deliverable_id": did,
            "production_id": prod["production_id"],
            "version": rendered["version"],
            "pdf": bool(pdf.get("ok")),
        },
    )
    pdf_note = "PDF ready" if pdf.get("ok") else ("no PDF" if pdf.get("skipped") else "PDF failed")
    return {"note": f"approved and finalised as v{rendered['version']}, {pdf_note}", "cost": 0.0}


async def _step_measure(prod: dict, did: str, spec: dict) -> dict[str, Any]:
    return {"note": "closed", "cost": 0.0}


STEPS: dict[tuple[str, str], Callable[[dict, str, dict], Awaitable[dict[str, Any]]]] = {
    ("idea", "brief"): _step_brief,
    ("brief", "research"): _step_research,
    ("research", "outline"): _step_outline,
    ("outline", "draft"): _step_draft,
    ("draft", "render"): _step_render,
    ("asset_plan", "render"): _step_render,
    ("render", "review"): _step_review,
    ("review", "publish"): _step_publish,
    ("publish", "measure"): _step_measure,
}


async def _notify(title: str, body: str) -> None:
    if os.getenv("DELIVERABLES_NOTIFY", "on").strip().lower() in ("off", "0", "false"):
        return
    url = os.getenv("NOTIFIER_URL", "http://localhost:8004")
    try:
        import httpx

        async with httpx.AsyncClient() as client:
            await client.post(
                f"{url}/notify",
                json={"title": title, "body": body, "tags": ["deliverables", "governance"]},
                timeout=5.0,
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("deliverables notification skipped: %s", exc)


async def advance_document(production_id: str, actor: str = "operator") -> dict[str, Any]:
    """Advance a document production by one state (constitution rule conduct.no-placeholders)."""
    dl = _facade()
    prod = production.get_production(production_id)
    if not prod:
        raise KeyError("production not found")
    state = prod.get("state") or "idea"
    if state in ("cancelled", "measure") or state not in DOC_NEXT:
        return {"production": prod, "agent_output": [], "done": True}
    nxt = DOC_NEXT[state]
    pending = governance.pending_gates(prod, nxt)
    if pending:
        return {"blocked": True, "gate": pending[0]["gate"], "pending": pending, "production": prod}
    did = _deliverable_for(prod)
    if not did:
        raise ValueError(
            "No Deliverables note is linked to this production. Create documents from the Deliverables section."
        )
    if state != "idea":
        from ..placeholders import find_in_text

        try:
            _p, _fm, body = dl.read_note(did)
        except Exception as exc:
            logger.debug("read_note failed during placeholder check for %s: %s", did, exc)
            body = ""
        held = find_in_text(body)
        if held:
            detail = "Unfilled template text: " + ", ".join(held) + ". Fill it in the note, then advance again."
            try:
                dl.update_note(did, {"last_error": detail})
            except Exception as exc:
                logger.debug("update_note last_error failed for %s: %s", did, exc)
            return {
                "blocked": True,
                "gate": None,
                "reason": "placeholders",
                "placeholders": held,
                "production": prod,
                "agent_output": [],
                "detail": detail,
            }
    spec = get_type(prod["format"])
    result = await dl.STEPS[(state, nxt)](prod, did, spec)
    _p, fm, _b = dl.read_note(did)
    dl.update_note(
        did,
        {
            "cost_usd": _add_cost(fm, result.get("cost", 0.0)),
            "meta": f"{spec['label']} · {STAGE_LABELS.get(nxt, nxt)}",
            "last_error": None,
            **({"status": "Drafting", "st": "st-warn", "readiness": "Drafting"} if nxt in DRAFTING_STATES else {}),
            **(
                {
                    "status": "Awaiting approval",
                    "st": "st-warn",
                    "readiness": "Awaiting approval",
                    "gate_status": "pending",
                    "next_action": "Approve for the client, or edit the note and re-render",
                }
                if nxt == "review"
                else {}
            ),
        },
    )
    updated = production.transition(production_id, nxt, actor, result.get("note") or f"advanced from {state}")
    if nxt == "review":
        await dl._notify(
            "Deliverable ready for approval",
            f"{prod.get('title')} ({spec['label']}) is ready. Approve it in the Command Centre "
            "Deliverables drawer or with /pending.",
        )
    return {"production": updated, "agent_output": [{"subagent": "deliverables", "field": nxt, "output": result}]}


async def run_pipeline(did: str, actor: str = "operator") -> dict[str, Any]:
    """Advance a document until it reaches review (or fails or blocks)."""
    dl = _facade()
    if did in dl._RUNNING:
        return {"ok": False, "reason": "already running"}
    dl._RUNNING.add(did)
    try:
        _p, fm, _b = dl.read_note(did)
        pid = fm.get("production_id")
        if not pid:
            raise RuntimeError("note has no production")
        for _ in range(12):
            prod = production.get_production(str(pid))
            if not prod or prod.get("state") not in DRAFTING_STATES:
                break
            last = await dl.advance_document(str(pid), actor=actor)
            if last.get("blocked") or last.get("done"):
                break
        return {"ok": True, "state": (production.get_production(str(pid)) or {}).get("state")}
    except Exception as exc:  # noqa: BLE001
        logger.exception("deliverable %s failed", did)
        try:
            _p, fm, _b = dl.read_note(did)
            pid = fm.get("production_id")
            prod = production.get_production(str(pid)) if pid else None
            if prod:
                production.record_event(
                    str(pid),
                    prod["state"],
                    prod["state"],
                    actor,
                    f"failed at {prod['state']}: {_one_line(exc, 240)}",
                )
            dl.update_note(
                did,
                {
                    "status": "Failed",
                    "st": "st-fail",
                    "readiness": "Blocked",
                    "last_error": _one_line(exc, 300),
                    "next_action": "Check the error, then Continue drafting",
                },
            )
        except Exception as rec_exc:  # noqa: BLE001
            logger.warning("deliverable %s failure state recording failed: %s", did, rec_exc)
        return {"ok": False, "error": str(exc)}
    finally:
        dl._RUNNING.discard(did)


def _spawn(coro: Awaitable[Any]) -> None:
    """Run a coroutine without blocking the caller."""
    dl = _facade()
    if os.getenv("DELIVERABLES_SYNC") == "1":
        thread = threading.Thread(target=lambda: asyncio.run(coro), daemon=True)
        thread.start()
        thread.join(timeout=300)
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(coro)
        dl._TASKS.add(task)
        task.add_done_callback(dl._TASKS.discard)
    else:
        threading.Thread(target=lambda: asyncio.run(coro), daemon=True).start()


def on_gate_decision(row: dict[str, Any]) -> None:
    """Called by governance.approve() for every decision."""
    dl = _facade()
    if row.get("gate") != GATE:
        return
    prod = production.get_production(str(row.get("target_id") or ""))
    if not prod or not is_document(prod.get("format")):
        return
    did = _deliverable_for(prod)
    if not did:
        return
    if row.get("status") == "rejected":
        dl.update_note(
            did,
            {
                "status": "Changes requested",
                "st": "st-fail",
                "readiness": "Changes requested",
                "gate_status": "rejected",
                "next_action": "Edit the note, re-render, then request approval again",
            },
            body=_append_note(
                f"Changes requested by {row.get('actor') or 'operator'}",
                row.get("note") or "No reason given.",
            ),
        )
        return
    if row.get("status") == "approved" and prod.get("state") == "review":
        dl._spawn(dl._finalise(prod["production_id"], str(row.get("actor") or "operator")))


async def _finalise(production_id: str, actor: str) -> None:
    dl = _facade()
    try:
        await dl.advance_document(production_id, actor=actor)
    except Exception as exc:  # noqa: BLE001
        logger.exception("finalise failed for %s", production_id)
        prod = production.get_production(production_id)
        did = _deliverable_for(prod) if prod else None
        if did:
            dl.update_note(did, {"last_error": _one_line(f"finalise failed: {exc}", 300)})
