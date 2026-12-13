"""The constitution test.

constitution/rules.yaml is what the code reads; constitution/CONSTITUTION.md
is what Aaron reads. This test fails when:

  * a rule is malformed, or two rules share an id
  * a rule names code (path::name) that does not exist
  * a rule names a test that does not exist (the test itself runs in this suite)
  * a rule claims more than it has: enforced_by empty without prose_only, or
    tests empty without untested, or the reverse
  * a rule id is missing from CONSTITUTION.md, or the readable version names
    a rule the code does not have

Names are found by reading the source with ast, so a missing module or a
heavy import can never hide a broken reference.
"""

from __future__ import annotations

import ast
import datetime as dt
import re
from functools import lru_cache
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
RULES_PATH = REPO / "constitution" / "rules.yaml"
TEXT_PATH = REPO / "constitution" / "CONSTITUTION.md"
ARTICLES = {"identity", "authority", "data", "spend", "memory", "conduct", "change"}
STATUSES = {"in_force", "proposed"}
REQUIRED = {"id", "article", "text", "source", "status", "enforced_by", "tests",
            "prose_only", "untested"}

DATA = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
RULES = DATA["rules"]
IDS = [r["id"] for r in RULES]


@lru_cache(maxsize=None)
def _names(path: str) -> frozenset[str]:
    """Every name defined in a module: top-level functions, classes and
    assignments, plus Class.attr for class bodies."""
    tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
    out: set[str] = set()

    def targets(node: ast.AST) -> list[str]:
        if isinstance(node, (ast.Assign,)):
            return [t.id for t in node.targets if isinstance(t, ast.Name)]
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            return [node.target.id]
        return []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
            if isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        out.add(f"{node.name}.{sub.name}")
                    for t in targets(sub):
                        out.add(f"{node.name}.{t}")
        out.update(targets(node))
    return frozenset(out)


def _split(ref: str) -> tuple[str, str]:
    assert "::" in ref, f"reference must be path::name, got {ref!r}"
    path, name = ref.split("::", 1)
    return path, name


def test_header():
    assert isinstance(DATA["version"], int) and DATA["version"] >= 1
    assert isinstance(DATA["adopted"], dt.date)
    assert RULES, "no rules"


def test_ids_are_unique_and_well_formed():
    assert len(IDS) == len(set(IDS)), "duplicate rule ids"
    for r in RULES:
        assert re.fullmatch(r"[a-z]+\.[a-z0-9-]+", r["id"]), r["id"]
        assert r["id"].split(".")[0] == r["article"], f"{r['id']} is filed under {r['article']}"


@pytest.mark.parametrize("r", RULES, ids=IDS)
def test_rule_shape(r):
    missing = REQUIRED - r.keys()
    assert not missing, f"{r['id']} lacks {sorted(missing)}"
    assert r["article"] in ARTICLES
    assert r["status"] in STATUSES
    assert len(r["text"].split()) >= 5
    assert "—" not in r["text"], "no em dashes in rule text"
    if "decided" in r:
        assert isinstance(r["decided"], dt.date), f"{r['id']}: decided must be YYYY-MM-DD"


@pytest.mark.parametrize("r", RULES, ids=IDS)
def test_rule_claims_only_what_it_has(r):
    assert r["prose_only"] == (not r["enforced_by"]), (
        f"{r['id']}: prose_only must be true exactly when enforced_by is empty")
    assert r["untested"] == (not r["tests"]), (
        f"{r['id']}: untested must be true exactly when tests is empty")
    if r["prose_only"] or r["untested"]:
        assert r.get("phase"), f"{r['id']}: an open gap must name the phase that closes it"


@pytest.mark.parametrize("r", RULES, ids=IDS)
def test_enforcement_points_exist(r):
    for ref in r["enforced_by"]:
        path, name = _split(ref)
        assert (REPO / path).is_file(), f"{r['id']}: no file {path}"
        assert name in _names(path), f"{r['id']}: {path} defines no {name}"


@pytest.mark.parametrize("r", RULES, ids=IDS)
def test_named_tests_exist(r):
    for ref in r["tests"]:
        path, name = _split(ref)
        assert path.startswith("tests/"), ref
        assert (REPO / path).is_file(), f"{r['id']}: no test file {path}"
        assert name.startswith("test_") and name in _names(path), f"{r['id']}: {path} has no {name}"


def test_readable_version_names_every_rule_and_only_those():
    text = TEXT_PATH.read_text(encoding="utf-8")
    named = set(re.findall(r"`((?:" + "|".join(sorted(ARTICLES)) + r")\.[a-z0-9-]+)`", text))
    assert set(IDS) - named == set(), f"missing from CONSTITUTION.md: {sorted(set(IDS) - named)}"
    assert named - set(IDS) == set(), f"CONSTITUTION.md names unknown rules: {sorted(named - set(IDS))}"
    assert "—" not in text, "no em dashes in CONSTITUTION.md"


def test_proposed_rules_are_marked_as_proposed_in_the_readable_version():
    text = TEXT_PATH.read_text(encoding="utf-8")
    for r in RULES:
        if r["status"] == "proposed":
            line = next(l for l in text.splitlines() if f"`{r['id']}`" in l)
            assert "Proposed" in line, f"{r['id']} is proposed but CONSTITUTION.md does not say so"


def test_loader_summary_matches_the_file():
    from orchestrator import constitution

    constitution._load.cache_clear()
    s = constitution.summary()
    assert s["rules"] == len(RULES)
    assert s["proposed"] == [r["id"] for r in RULES if r["status"] == "proposed"]
    assert {g["id"] for g in s["prose_only"]} == {r["id"] for r in RULES if r["prose_only"]}
    assert constitution.rule("memory.aaron-word")["decided"] == dt.date(2026, 12, 13)


def test_vault_copy_is_marked_read_only_and_kept_current(tmp_path):
    from orchestrator import constitution

    assert constitution.mirror_to_vault(tmp_path) == constitution.VAULT_NOTE
    note = tmp_path / constitution.VAULT_NOTE
    text = note.read_text(encoding="utf-8")
    assert text.startswith("> Read-only copy.")
    assert "`memory.evidence-not-knowledge`" in text
    note.write_text("edited in Obsidian", encoding="utf-8")
    constitution.mirror_to_vault(tmp_path)
    assert note.read_text(encoding="utf-8") == text


def test_vault_copy_is_skipped_without_a_vault(tmp_path):
    from orchestrator import constitution

    assert constitution.mirror_to_vault(tmp_path / "missing") is None
