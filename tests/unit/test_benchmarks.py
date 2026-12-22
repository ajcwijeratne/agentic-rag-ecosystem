"""Unit tests for `scripts/bench_asr.py` and `scripts/bench_ecosystem.py`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def _subproc_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{existing}" if existing else str(ROOT)
    return env


def test_bench_asr_help_exits_zero():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "bench_asr.py"), "--help"],
        cwd=str(ROOT),
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"bench_asr.py --help failed: {proc.stderr}"
    assert "synth" in proc.stdout
    assert "record" in proc.stdout
    assert "run" in proc.stdout


def test_bench_asr_scoring_helpers():
    from scripts import bench_asr

    assert bench_asr.word_errors("Set a timer for ten minutes.", "set a timer for 10 minutes") == (0, 6)
    got, wanted = bench_asr.term_hits(
        "What does TEQSA say about WijerCo micro-credential policy?",
        "what does teqsa say about wijerco micro credential policy",
    )
    assert got == wanted == 3


def test_bench_ecosystem_offline_function_import():
    from scripts.bench_ecosystem import format_report, run_benchmarks

    report = run_benchmarks(live=False)
    assert report["mode"] == "offline"
    assert report["live"] is None
    assert report["router_accuracy"] >= 0.70, f"router_accuracy too low: {report['router_accuracy']}"
    assert report["retrieval_recall_at_5"] >= 0.80, (
        f"retrieval_recall_at_5 too low: {report['retrieval_recall_at_5']}"
    )
    assert 0.0 < report["retrieval_mrr"] <= 1.0
    assert report["asr_script_ready"] is True

    # Structured router metrics
    router = report["router"]
    assert router["ok"] is True
    assert router["total"] >= 50
    assert "advisory" in router["per_class"]
    assert "precision" in router["per_class"]["advisory"]
    assert "recall" in router["per_class"]["advisory"]
    assert isinstance(router["misclassified"], list)

    # Structured retrieval & chunker metrics
    retrieval = report["retrieval"]
    cs = retrieval["chunk_stats"]
    assert cs["documents"] >= 6
    assert cs["indexable_chunks"] >= cs["documents"]
    assert cs["divider_chunks_filtered"] >= 1
    assert cs["tables_preserved"] >= 1
    assert cs["code_blocks_preserved"] >= 1

    # Structured ASR backend status
    backends = report["asr"]["backends"]
    assert set(backends.keys()) == {"faster-whisper", "vosk", "kokoro-onnx"}
    for info in backends.values():
        assert "installed" in info and "ready" in info

    rendered = format_report(report)
    assert "Router Calibration" in rendered
    assert "Hybrid Retrieval" in rendered
    assert "ASR Benchmark" in rendered


def test_bench_ecosystem_cli_subprocess_and_json_out(tmp_path):
    out_json = tmp_path / "reports" / "ecosystem_bench.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "bench_ecosystem.py"),
            "--offline",
            "--out",
            str(out_json),
        ],
        cwd=str(ROOT),
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"bench_ecosystem.py --offline failed:\n{proc.stderr}\n{proc.stdout}"
    assert "APEX / WIJERCO ECOSYSTEM BENCHMARK" in proc.stdout
    assert out_json.is_file(), "expected --out JSON file to be created"

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["mode"] == "offline"
    assert payload["router_accuracy"] >= 0.70
    assert payload["retrieval_recall_at_5"] >= 0.80
    assert payload["router"]["total"] >= 50
    assert payload["asr"]["script_available"] is True
