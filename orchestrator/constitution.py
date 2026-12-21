"""
Apex constitution: loading, status and the vault copy
=====================================================
The rules live in constitution/rules.yaml, the readable version in
constitution/CONSTITUTION.md. tests/unit/test_constitution.py keeps the two
in step and checks that every rule's code and tests exist.

This module reads the rules for the rest of the system:

  rules()            every rule as a dict
  rule(rule_id)      one rule
  summary()          counts and the open gaps, for GET /constitution
  mirror_to_vault()  copy CONSTITUTION.md to 07_Command_Centre/Constitution.md

The repo is the master copy (Aaron, 13 Dec 2026). The vault copy is
overwritten each time and starts with a line saying so, so an edit made in
Obsidian is not mistaken for an amendment.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent / "constitution"
RULES_PATH = ROOT / "rules.yaml"
TEXT_PATH = ROOT / "CONSTITUTION.md"
VAULT_NOTE = "07_Command_Centre/Constitution.md"
ARTICLES = ("identity", "authority", "data", "spend", "memory", "conduct", "change")

_VAULT_HEADER = (
    "> Read-only copy. The master is constitution/CONSTITUTION.md in the "
    "agentic-rag-ecosystem repo; this note is replaced every day. "
    "Changes made here are lost.\n\n"
)

router = APIRouter()


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    return yaml.safe_load(RULES_PATH.read_text(encoding="utf-8")) or {}


def rules() -> list[dict[str, Any]]:
    return list(_load().get("rules") or [])


def rule(rule_id: str) -> dict[str, Any] | None:
    return next((r for r in rules() if r.get("id") == rule_id), None)


def summary() -> dict[str, Any]:
    """What stands behind the rules today, and which gaps are open."""
    all_rules = rules()
    data = _load()
    return {
        "version": data.get("version"),
        "adopted": str(data.get("adopted")),
        "rules": len(all_rules),
        "in_force": sum(1 for r in all_rules if r.get("status") == "in_force"),
        "proposed": [r["id"] for r in all_rules if r.get("status") == "proposed"],
        "prose_only": [{"id": r["id"], "phase": r.get("phase")} for r in all_rules if r.get("prose_only")],
        "untested": [{"id": r["id"], "phase": r.get("phase")}
                     for r in all_rules if r.get("untested") and not r.get("prose_only")],
        "by_article": {a: [r["id"] for r in all_rules if r.get("article") == a] for a in ARTICLES},
    }


def mirror_to_vault(root: Path | None = None) -> str | None:
    """Write the read-only vault copy. Returns its vault-relative path, or
    None when no vault is configured. Never raises."""
    try:
        if root is None:
            from .dashboard import _vault_root
            root = _vault_root()
        if not root or not Path(root).is_dir():
            return None
        target = Path(root) / VAULT_NOTE
        target.parent.mkdir(parents=True, exist_ok=True)
        text = _VAULT_HEADER + TEXT_PATH.read_text(encoding="utf-8")
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            target.write_text(text, encoding="utf-8")
        return VAULT_NOTE
    except Exception as exc:
        logger.warning("constitution vault copy failed: %s", exc)
        return None


@router.get("/constitution")
def get_constitution() -> dict[str, Any]:
    return {**summary(), "items": rules()}
