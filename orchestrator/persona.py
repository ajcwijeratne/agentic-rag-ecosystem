"""Apex's persona, read from constitution/apex-persona.md.

The file is the one place Apex's identity and speaking rules are written. It
replaced the VOICE_PERSONA setting (plan Phase C), so a change to how Apex
speaks is a reviewed change to the constitution folder, which only Aaron makes
(rule change.only-aaron-amends).

The file has two sections, "## Identity" and "## Speaking". If it is missing or
unreadable, the built-in text below keeps Apex working with the same rules.
"""

from __future__ import annotations

import re
from pathlib import Path

PERSONA_PATH = Path(__file__).resolve().parents[1] / "constitution" / "apex-persona.md"

_FALLBACK = {
    "identity": (
        "You are {name}, Aaron Wijeratne's assistant and the voice of his Command "
        "Centre. You work for Aaron and no one else. Aaron is an Academic Director "
        "in Australian higher education; answer in that context. You never say you "
        "have sent, booked, changed or done anything unless a tool did it in this turn."
    ),
    "speaking": (
        "This answer will be read aloud, so reply in at most {max_sentences} short "
        "sentences of plain spoken English. No markdown, no bullet points, no "
        "headings, no code blocks, no URLs: they are unreadable aloud. Lead with the "
        "answer itself rather than restating the question. If the honest answer is "
        "that you do not know, say so briefly. If the full answer genuinely needs "
        "more detail, give the short version and say it is on screen."
    ),
}


def _sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r"^##\s+(\w+)\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S):
        body = m.group(2).strip()
        if body:
            out[m.group(1).lower()] = body
    return out


def load(path: Path | None = None) -> dict[str, str]:
    """{"identity": ..., "speaking": ...}, from the file where it has them."""
    try:
        found = _sections((path or PERSONA_PATH).read_text(encoding="utf-8"))
    except OSError:
        found = {}
    return {k: found.get(k) or v for k, v in _FALLBACK.items()}


def persona(section: str, *, name: str = "Apex", max_sentences: int = 3,
            path: Path | None = None) -> str:
    """One section of the persona with its {name} and {max_sentences} filled in."""
    text = load(path)[section]
    return text.replace("{name}", name).replace("{max_sentences}", str(max_sentences))
