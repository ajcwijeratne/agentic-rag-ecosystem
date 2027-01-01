"""The ten memory questions (plan Phase C): they pass, and they would fail if memory broke.

Each run is a fresh Python process, because the golden runner points every
store at a temporary folder before anything is imported. That is also what keeps
it from ever touching live memory.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(code: str, setup: str = "") -> subprocess.CompletedProcess:
    source = textwrap.dedent(setup) + textwrap.dedent(code)
    return subprocess.run([sys.executable, "-I", "-c", source], cwd=ROOT,
                          capture_output=True, text=True, timeout=180)


_SETUP = """
import os, sys, tempfile
from pathlib import Path
tmp = tempfile.mkdtemp(prefix="memory-golden-test-")
os.environ.update({"MEMORY_GOLDEN_ISOLATED": "1", "MEDIA_DB_PATH": tmp + "/media.db",
    "RECORDS_DB_PATH": tmp + "/records.db", "LEDGER_DB_PATH": tmp + "/ledger.db",
    "CONSOLIDATION_STATE_PATH": tmp + "/c.json"})
for v in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(v, None)
sys.path.insert(0, %r)
"""


def test_the_script_passes_every_question():
    out = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "memory_golden.py")], cwd=ROOT,
                         capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "11 of 11 memory questions passed." in out.stdout
    assert out.stdout.count("PASS  ") == 11 and "FAIL" not in out.stdout


def test_the_runner_refuses_to_run_against_live_memory():
    out = _run("""
        import sys; sys.path.insert(0, %r)
        import asyncio
        from harness.memory_golden import run_all
        asyncio.run(run_all())
    """ % str(ROOT))
    assert out.returncode != 0 and "scripts/memory_golden.py" in out.stderr


def test_letting_agent_claims_through_fails_the_claim_questions():
    out = _run(setup=_SETUP % str(ROOT), code="""
        from orchestrator import operating
        real = operating.list_project_memory
        operating.list_project_memory = lambda *a, **k: real(*a, **{**k, "include_evidence": True})
        from harness.memory_golden import main
        raise SystemExit(main())
    """)
    assert out.returncode == 1, out.stdout
    assert "FAIL  agent-claim" in out.stdout and "FAIL  other-agent-remember" in out.stdout


def test_ignoring_forget_fails_the_forgotten_question():
    out = _run(setup=_SETUP % str(ROOT), code="""
        from orchestrator import operating
        operating.forget_project_memory = lambda *a, **k: None
        from harness.memory_golden import main
        raise SystemExit(main())
    """)
    assert out.returncode == 1, out.stdout
    assert "FAIL  forgotten" in out.stdout


def test_sending_work_content_to_the_cloud_fails_the_privacy_question():
    out = _run(setup=_SETUP % str(ROOT), code="""
        from orchestrator import guard
        guard.requires_local = lambda: False
        from harness.memory_golden import main
        raise SystemExit(main())
    """)
    assert out.returncode == 1, out.stdout
    assert "FAIL  work-stays-local" in out.stdout


def test_a_card_that_mixes_people_up_fails_the_person_question():
    out = _run(setup=_SETUP % str(ROOT), code="""
        from orchestrator import cards
        import re
        cards._tokens = lambda text: set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))
        from harness.memory_golden import main
        raise SystemExit(main())
    """)
    assert out.returncode == 1, out.stdout
    assert "FAIL  person-card" in out.stdout
