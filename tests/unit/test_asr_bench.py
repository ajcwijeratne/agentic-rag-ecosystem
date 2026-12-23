"""Unit tests for ASR hardware recommendation engine (`scripts/bench_asr.py`) and batch helper."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from scripts.bench_asr import DRY_RUN_RESULTS, recommend_config

ROOT = Path(__file__).resolve().parent.parent.parent


def _subproc_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{existing}" if existing else str(ROOT)
    return env


def test_recommend_config_prefers_accuracy_within_latency_cap():
    results = [
        {"setting": "tiny.en beam1", "wer_pct": 11.5, "exact_pct": 68.0, "terms_pct": 70.0, "median_ms": 130},
        {"setting": "base.en beam1", "wer_pct": 4.2, "exact_pct": 88.0, "terms_pct": 92.0, "median_ms": 310},
        {"setting": "small.en beam1", "wer_pct": 2.1, "exact_pct": 94.0, "terms_pct": 98.0, "median_ms": 780},
    ]
    rec = recommend_config(results, max_latency_ms=1500.0)

    assert rec["candidates_evaluated"] == 3
    assert rec["within_latency_cap"] == 3
    assert rec["recommended"]["setting"] == "small.en beam1"
    assert rec["env_vars"]["ASR_ENGINE"] == "whisper"
    assert rec["env_vars"]["WHISPER_MODEL"] == "small.en"
    assert rec["env_vars"]["WHISPER_COMPUTE"] == "int8"
    assert rec["env_vars"]["WHISPER_BEAM_SIZE"] == "1"
    assert rec["env_vars"]["WHISPER_LANGUAGE"] == "en"
    assert "small.en" in rec["rationale"]


def test_recommend_config_breaks_accuracy_ties_by_fastest_median_latency():
    results = [
        {"setting": "base  beam5 en", "wer_pct": 3.5, "exact_pct": 90.0, "terms_pct": 95.0, "median_ms": 720},
        {"setting": "base  beam1 en", "wer_pct": 3.5, "exact_pct": 90.0, "terms_pct": 95.0, "median_ms": 245},
        {"setting": "base.en beam1", "wer_pct": 3.5, "exact_pct": 90.0, "terms_pct": 95.0, "median_ms": 265},
    ]
    rec = recommend_config(results, max_latency_ms=1500.0)

    assert rec["recommended"]["setting"] == "base  beam1 en"
    assert rec["recommended"]["median_ms"] == 245
    assert rec["env_vars"]["WHISPER_MODEL"] == "base"
    assert rec["env_vars"]["WHISPER_BEAM_SIZE"] == "1"
    assert rec["env_vars"]["WHISPER_LANGUAGE"] == "en"


def test_recommend_config_filters_candidates_exceeding_latency_cap():
    results = [
        # Highest accuracy, but too slow (> 1000 ms cap)
        {"setting": "small.en beam5", "wer_pct": 1.2, "exact_pct": 97.0, "median_ms": 1850},
        # Under cap and strong accuracy
        {"setting": "base.en beam1", "wer_pct": 3.0, "exact_pct": 91.0, "median_ms": 340},
        # Faster but less accurate
        {"setting": "vosk only", "wer_pct": 14.0, "exact_pct": 60.0, "median_ms": 45},
    ]
    rec = recommend_config(results, max_latency_ms=1000.0)

    assert rec["candidates_evaluated"] == 3
    assert rec["within_latency_cap"] == 2
    assert rec["recommended"]["setting"] == "base.en beam1"
    assert rec["recommended"]["within_latency_cap"] is True
    assert rec["env_vars"]["WHISPER_MODEL"] == "base.en"

    # When EVERY candidate exceeds the cap, fall back gracefully to the best over-cap option
    strict_rec = recommend_config(results, max_latency_ms=30.0)
    assert strict_rec["within_latency_cap"] == 0
    assert strict_rec["recommended"]["setting"] == "small.en beam5"
    assert "exceeding" in strict_rec["rationale"].lower()


def test_recommend_config_handles_empty_results_gracefully():
    rec = recommend_config([], max_latency_ms=1500.0)

    assert rec["recommended"] is None
    assert rec["candidates_evaluated"] == 0
    assert rec["within_latency_cap"] == 0
    assert rec["env_vars"]["WHISPER_MODEL"] == "base"
    assert rec["env_vars"]["WHISPER_COMPUTE"] == "int8"
    assert rec["env_vars"]["WHISPER_BEAM_SIZE"] == "5"
    assert isinstance(rec["rationale"], str) and len(rec["rationale"]) > 10
    assert "WHISPER_MODEL=base" in rec["env_block"]


def test_recommend_config_env_vars_for_vosk_hybrid_and_cuda_whisper():
    vosk_rec = recommend_config(
        [{"setting": "vosk only", "wer_pct": 5.0, "exact_pct": 85.0, "median_ms": 40}]
    )
    assert vosk_rec["env_vars"]["ASR_ENGINE"] == "vosk"
    assert "WHISPER_MODEL" in vosk_rec["env_vars"]
    assert "WHISPER_COMPUTE" in vosk_rec["env_vars"]
    assert "WHISPER_BEAM_SIZE" in vosk_rec["env_vars"]

    hybrid_rec = recommend_config(
        [{"setting": "trust vosk <= 4 words, conf >= 0.95", "wer_pct": 3.2, "exact_pct": 90.0, "median_ms": 180}]
    )
    assert hybrid_rec["env_vars"]["ASR_ENGINE"] == "hybrid"

    cuda_rec = recommend_config(
        [
            {
                "setting": "small.en cuda fp16 beam3",
                "wer_pct": 1.5,
                "exact_pct": 96.0,
                "median_ms": 120,
            }
        ]
    )
    assert cuda_rec["env_vars"]["ASR_ENGINE"] == "whisper"
    assert cuda_rec["env_vars"]["WHISPER_MODEL"] == "small.en"
    assert cuda_rec["env_vars"]["WHISPER_DEVICE"] == "cuda"
    assert cuda_rec["env_vars"]["WHISPER_COMPUTE"] == "float16"
    assert cuda_rec["env_vars"]["WHISPER_BEAM_SIZE"] == "3"
    assert cuda_rec["env_vars"]["WHISPER_LANGUAGE"] == "en"


def test_bench_asr_help_and_dry_run_recommend_cli(tmp_path):
    help_proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "bench_asr.py"), "--help"],
        cwd=str(ROOT),
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert help_proc.returncode == 0, f"bench_asr.py --help failed: {help_proc.stderr}"
    assert "--recommend-out" in help_proc.stdout
    assert "--dry-run-recommend" in help_proc.stdout
    assert "synth" in help_proc.stdout
    assert "record" in help_proc.stdout
    assert "run" in help_proc.stdout

    rec_json = tmp_path / "logs" / "asr_recommendation.json"
    dry_proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "bench_asr.py"),
            "--dry-run-recommend",
            "--recommend-out",
            str(rec_json),
        ],
        cwd=str(ROOT),
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert dry_proc.returncode == 0, f"--dry-run-recommend failed:\n{dry_proc.stderr}\n{dry_proc.stdout}"
    assert "WHISPER_MODEL=" in dry_proc.stdout
    assert rec_json.is_file()

    payload = json.loads(rec_json.read_text(encoding="utf-8"))
    assert payload["dry_run"] is True
    assert payload["candidates_evaluated"] == len(DRY_RUN_RESULTS)
    assert payload["recommended"]["setting"] == "small.en beam1"
    assert payload["env_vars"]["WHISPER_MODEL"] == "small.en"
    assert payload["env_vars"]["WHISPER_COMPUTE"] == "int8"
    assert payload["env_vars"]["WHISPER_BEAM_SIZE"] == "1"


def test_wijerco_asr_bench_bat_exists_and_references_bench_asr():
    bat_path = ROOT / "deploy" / "wijerco-asr-bench.bat"
    assert bat_path.is_file(), f"Missing {bat_path}"
    content = bat_path.read_text(encoding="utf-8")

    assert r"C:\dev\agentic-rag-ecosystem\.venv\Scripts\python.exe" in content
    assert r"C:\dev\agentic-rag\.venv\Scripts\python.exe" in content
    assert "bench_asr.py" in content
    assert r"--recommend-out logs\asr_recommendation.json" in content
    assert r"logs\asr_bench_latest.txt" in content
    assert "pause" in content.lower()
