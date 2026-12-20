"""Tool risk classes and a pre-review for approval cards.

Borrowed from OpenWorker (coworker/risk.py, decision_reviewer.py) and fitted to
the Guard. Two things, both advisory:

  classify()      The intrinsic side-effect class of a tool: read, egress,
                  write_local, exec or external. It is recorded in the Guard
                  ledger beside the tier, so "why did Apex ask me" shows what
                  kind of action it was.
  review_call()   Cheap, deterministic flags on a tool call that is about to
                  wait for Aaron: credentials in the arguments, data leaving
                  the machine, bulk or destructive wording. The flags go on the
                  approval card.

Neither decides anything. Tiers stay in constitution/tools.yaml and only Aaron
places a tool (change.only-aaron-amends). OpenWorker's reviewer can auto-approve
routine actions; Apex deliberately does not, so there is no circuit breaker.
"""

from __future__ import annotations

import json
import re
from enum import Enum
from typing import Any

from .context_hygiene import redact_secrets


class Risk(str, Enum):
    READ = "read"
    EGRESS = "egress"            # reaches the network; the request can carry data out
    WRITE_LOCAL = "write_local"  # changes Apex's own records or files
    EXEC = "exec"                # runs commands
    EXTERNAL = "external"        # side effects off the machine (mail, calendar, publish, pay)


# Tools whose class is fixed by name. Everything else falls to the word rules.
_BY_NAME: dict[str, Risk] = {
    "web_search": Risk.EGRESS,
    "fetch_page": Risk.EGRESS,
    "propose_gmail_draft": Risk.EXTERNAL,
    "propose_calendar_hold": Risk.EXTERNAL,
}
_EXEC_WORDS = ("shell", "exec", "run_command", "powershell", "bash")
_EXTERNAL_WORDS = ("send", "email", "publish", "post_", "pay", "invoice", "webhook", "tweet", "upload")
_EGRESS_WORDS = ("fetch", "http", "url", "download", "browse", "search")
_WRITE_WORDS = ("create", "add_", "update", "write", "delete", "remove", "activate", "advance",
                "generate", "sync", "import", "remember", "set_", "save")
_READ_WORDS = ("get_", "list_", "read_", "view_")


def classify(tool: str) -> Risk:
    name = (tool or "").lower()
    if name in _BY_NAME:
        return _BY_NAME[name]
    if name.startswith("mcp__"):
        return Risk.EXTERNAL  # a stranger's tool: its reads can't be told from its writes
    for words, risk in ((_EXEC_WORDS, Risk.EXEC), (_EXTERNAL_WORDS, Risk.EXTERNAL),
                        (_EGRESS_WORDS, Risk.EGRESS)):
        if any(w in name for w in words):
            return risk
    if name.startswith(_READ_WORDS):
        return Risk.READ
    if any(w in name for w in _WRITE_WORDS):
        return Risk.WRITE_LOCAL
    return Risk.READ


_DESTRUCTIVE = re.compile(r"(?i)\b(delete|remove|drop|truncate|wipe|purge|overwrite|reset)\b")


def review_call(tool: str, args: dict[str, Any] | None) -> list[str]:
    """Plain-English flags for an approval card. Empty means nothing stood out."""
    flags: list[str] = []
    risk = classify(tool)
    if risk in (Risk.EXTERNAL, Risk.EXEC):
        flags.append(f"acts outside Apex ({risk.value})")
    elif risk is Risk.EGRESS:
        flags.append("reaches the internet; the request itself can carry data out")
    blob = json.dumps(args or {}, ensure_ascii=False, default=str)
    if redact_secrets(blob) != blob:
        flags.append("the arguments contain something that looks like a password or key")
    if _DESTRUCTIVE.search(blob) or _DESTRUCTIVE.search(tool or ""):
        flags.append("the wording suggests deleting or overwriting something")
    if len(blob) > 8000:
        flags.append("unusually large arguments")
    return flags
