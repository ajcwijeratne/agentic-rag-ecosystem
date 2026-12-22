"""Persona, writing-style, and lean system-prompt assembly for spoken turns."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _facade():
    from .. import voice as _v

    return _v


def load_writing_style() -> str:
    """Load Aaron's anti-ai-writing-style file if available."""
    try:
        from ..wijerco_agent import _read_wijerco_file, _read_workforce_file

        style = (
            _read_wijerco_file("ABOUT ME", "anti-ai-writing-style.md")
            or _read_workforce_file("ABOUT ME", "anti-ai-writing-style.md")
        )
        if style:
            return style.strip()
    except Exception as exc:
        logger.debug("voice load_writing_style failed: %s", exc)
    return ""


def voice_system_prompt() -> str:
    """The framing sent with every spoken turn: who Apex is and how it speaks."""
    from ..persona import persona

    v = _facade()
    kw = {"name": v.VOICE_ASSISTANT_NAME, "max_sentences": v.VOICE_MAX_SENTENCES}
    base = persona("identity", **kw) + "\n\n" + persona("speaking", **kw)
    style = v.load_writing_style()
    if style:
        return f"{base}\n\nWriting style:\n{style}"
    return base


def spoken_system_prompt(
    rag_context: list,
    memory: list | None = None,
    records_text: str = "",
) -> str:
    """A compact system prompt for spoken turns, built by the one context builder."""
    from ..context_builder import compose
    from ..persona import persona

    v = _facade()
    kw = {"name": v.VOICE_ASSISTANT_NAME, "max_sentences": v.VOICE_MAX_SENTENCES}
    lean = compose(
        identity=persona("identity", **kw),
        speaking=persona("speaking", **kw),
        memory=memory,
        records_text=records_text,
        rag_context=rag_context,
    )
    if not v.VOICE_LEAN_PROMPT:
        from ..wijerco_agent import _build_system_prompt

        return _build_system_prompt("research_intelligence", rag_context) + "\n\n---\n\n" + lean
    return lean
