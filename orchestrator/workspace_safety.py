"""Sensitive-path and secret-text checks for anything an agent or proposal writes.

From OpenWorker's coworker/workspace_safety.py, cut down to what Apex has: no
shell and no general file tools, but proposals, Obsidian sync and outputs do
write files. Guard.protected_path calls is_sensitive_path(). Every check fails
toward refusing.
"""

from __future__ import annotations

import re
from pathlib import PurePath

from .context_hygiene import redact_secrets

_SENSITIVE_NAME = re.compile(
    r"(?i)^(\.env(\..*)?|id_(rsa|dsa|ecdsa|ed25519)|.*\.(pem|key|p12|pfx|keystore)"
    r"|credentials(\.json)?|secrets?(\..*)?|token(s)?(\.json)?|.*\.(db|sqlite3?)-?(wal|shm)?"
    r"|ledger\.db|\.netrc|\.npmrc|\.pypirc)$")
_SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".kube"}


def is_sensitive_path(path: str) -> bool:
    p = PurePath(str(path).replace("\\", "/"))
    if any(part.lower() in _SENSITIVE_DIRS for part in p.parts):
        return True
    return bool(_SENSITIVE_NAME.match(p.name))


def has_secret_text(text: str) -> bool:
    return isinstance(text, str) and redact_secrets(text) != text
