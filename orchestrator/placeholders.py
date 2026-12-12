"""
Unfilled template text
======================
Constitution rule conduct.no-placeholders: no placeholder text leaves a draft.

The 15 Nov 2026 audit found the "Sector Brief" production at the measure
stage with "[Specify Sector]" throughout its draft. Nothing had stopped a
placeholder document moving through every stage. This module finds that kind
of text so production.advance() and deliverables.advance_document() can hold
the work until a person fills it in.

It is deliberately narrow. A bracket is a placeholder only when it reads as
an instruction to the writer ("[Specify sector]", "[Insert date]") or names a
slot to fill ("[Client name]", "[CLIENT_NAME]", "{{client_name}}"). Citations
("[1]", "[2, 3]"), markdown links ("[source](url)"), task boxes ("[x]") and
named sources ("[QILT 2025]", "[wijerco-services.md]") are not placeholders.
"""

from __future__ import annotations

import re
from typing import Any

_BRACKET = re.compile(r"\[([^\[\]\n]{1,60})\](?!\()")
_MUSTACHE = re.compile(r"\{\{\s*[A-Za-z_][\w .-]{0,40}\s*\}\}")
_SNAKE_SLOT = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")

# The writer is being told to do something.
_INSTRUCTION_STARTS = (
    "specify", "insert", "enter ", "add ", "fill in", "fill ", "describe",
    "include ", "provide", "choose", "select ", "name of", "link to",
    "tbd", "tba", "todo", "to do", "placeholder", "your ", "xx",
)

# A slot named and left empty.
_SLOTS = {
    "name", "date", "client", "client name", "company", "company name",
    "organisation", "organization", "institution", "university", "sector",
    "amount", "number", "title", "location", "contact", "email", "phone",
    "url", "link", "audience", "topic", "subject", "author", "role",
}


def is_placeholder(body: str) -> bool:
    """True when the text inside one pair of brackets is a slot left unfilled."""
    b = " ".join(body.split()).lower()
    if not b or b in {"x", "-"}:
        return False
    if re.fullmatch(r"[\d,\s\-–]+", b):  # citations: [1], [2, 3], [4-6]
        return False
    if b.startswith(_INSTRUCTION_STARTS):
        return True
    if b in _SLOTS:
        return True
    return bool(_SNAKE_SLOT.match(body.strip()))


def find_in_text(text: str, limit: int = 10) -> list[str]:
    """Placeholders in one string, in order of first appearance, de-duplicated."""
    found: list[str] = []
    for m in _BRACKET.finditer(text or ""):
        if is_placeholder(m.group(1)):
            token = m.group(0)
            if token not in found:
                found.append(token)
    for m in _MUSTACHE.finditer(text or ""):
        if m.group(0) not in found:
            found.append(m.group(0))
    return found[:limit]


def find(value: Any, limit: int = 10) -> list[str]:
    """Placeholders anywhere in a string, dict or list (keys are not checked)."""
    found: list[str] = []

    def walk(x: Any) -> None:
        if len(found) >= limit:
            return
        if isinstance(x, str):
            for token in find_in_text(x, limit):
                if token not in found:
                    found.append(token)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)

    walk(value)
    return found[:limit]
