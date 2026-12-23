"""Unit tests for GET /ops/benchmark/latest, POST /ops/benchmark, and QualityView UI card."""

from __future__ import annotations

import importlib
import json
import shutil
import subprocess
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from common import rbac
from orchestrator import event_bus
from orchestrator.api_routes import ops as ops_routes
from scripts import bench_ecosystem


def _make_rbac_client(monkeypatch):
    monkeypatch.setenv("API_KEY", "operator-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    monkeypatch.setenv(
        "RBAC_ROLE_KEYS",
        '{"viewer": "viewer-key", "operator": "operator-key", "admin": "admin-key"}',
    )
    importlib.reload(rbac)

    app = FastAPI()
    app.include_router(ops_routes.router)
    return TestClient(app)


def test_ops_benchmark_rbac_persistence_and_event_bus(tmp_path: Path, monkeypatch):
    bench_file = tmp_path / "logs" / "bench_latest.json"
    monkeypatch.setattr(ops_routes, "BENCH_LATEST_PATH", bench_file)
    monkeypatch.setenv("BENCH_LATEST_PATH", str(bench_file))
    event_bus.bus.reset()

    seen_live_flags: list[bool] = []

    def fake_run_benchmarks(*, live: bool = False, labels_path=None):
        seen_live_flags.append(bool(live))
        return {
            "timestamp": "2026-12-23T05:50:00+00:00",
            "mode": "live" if live else "offline",
            "elapsed_ms": 42.5,
            "router_accuracy": 0.9412,
            "retrieval_recall_at_5": 1.0,
            "retrieval_mrr": 0.9583,
            "asr_script_ready": True,
            "router": {"ok": True, "total": 68, "correct": 64, "accuracy": 0.9412},
            "retrieval": {"ok": True, "queries_total": 12, "recall_at_5": 1.0, "mrr": 0.9583},
            "asr": {"ok": True, "script_available": True},
            "live": (
                {
                    "qdrant": {"reachable": True, "status_code": 200, "latency_ms": 3.2},
                    "ollama": {"reachable": True, "status_code": 200, "latency_ms": 4.1},
                    "orchestrator": {"reachable": True, "status_code": 200, "latency_ms": 1.8},
                    "voice_service": {"reachable": False, "status_code": None, "latency_ms": 2.4},
                }
                if live
                else None
            ),
        }

    monkeypatch.setattr(bench_ecosystem, "run_benchmarks", fake_run_benchmarks)
    client = _make_rbac_client(monkeypatch)

    remote_anon = {"x-forwarded-for": "203.0.113.195"}
    remote_viewer = {"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-key"}
    remote_operator = {"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-key"}

    # Anonymous and viewer roles must receive 403 on both routes
    assert client.get("/ops/benchmark/latest", headers=remote_anon).status_code == 403
    assert client.get("/ops/benchmark/latest", headers=remote_viewer).status_code == 403
    assert client.post("/ops/benchmark", headers=remote_anon).status_code == 403
    assert client.post("/ops/benchmark", json={"live": True}, headers=remote_viewer).status_code == 403
    assert seen_live_flags == []
    assert not bench_file.exists()

    # Operator gets {"ok": True, "report": None} before any snapshot exists
    r_empty = client.get("/ops/benchmark/latest", headers=remote_operator)
    assert r_empty.status_code == 200
    assert r_empty.json() == {"ok": True, "report": None}

    # Operator POST /ops/benchmark with {"live": true} runs benchmark, saves JSON, emits SSE event
    r_live = client.post("/ops/benchmark", json={"live": True}, headers=remote_operator)
    assert r_live.status_code == 200
    body_live = r_live.json()
    assert body_live["ok"] is True
    assert body_live["report"]["mode"] == "live"
    assert body_live["report"]["router_accuracy"] == 0.9412
    assert body_live["report"]["live"]["qdrant"]["reachable"] is True
    assert seen_live_flags == [True]

    # Atomically persisted to logs/bench_latest.json
    assert bench_file.is_file()
    on_disk = json.loads(bench_file.read_text(encoding="utf-8"))
    assert on_disk == body_live["report"]

    # Published "benchmark" event on orchestrator.event_bus
    _, recent_events = event_bus.bus.recent_snapshot(limit=10, topics="benchmark")
    assert len(recent_events) == 1
    assert recent_events[0]["topic"] == "benchmark"
    assert recent_events[0]["data"]["router_accuracy"] == 0.9412

    # Subsequent GET /ops/benchmark/latest returns persisted snapshot
    r_latest = client.get("/ops/benchmark/latest", headers=remote_operator)
    assert r_latest.status_code == 200
    assert r_latest.json() == {"ok": True, "report": on_disk}

    # Empty-body POST /ops/benchmark defaults to offline mode (live=False)
    r_default = client.post("/ops/benchmark", headers=remote_operator)
    assert r_default.status_code == 200
    assert r_default.json()["report"]["mode"] == "offline"
    assert seen_live_flags == [True, False]


def test_ops_benchmark_executes_real_offline_suite_cleanly(tmp_path: Path, monkeypatch):
    bench_file = tmp_path / "logs" / "bench_latest.json"
    monkeypatch.setattr(ops_routes, "BENCH_LATEST_PATH", bench_file)
    monkeypatch.setenv("BENCH_LATEST_PATH", str(bench_file))

    client = _make_rbac_client(monkeypatch)
    remote_operator = {"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-key"}

    resp = client.post("/ops/benchmark", json={"live": False}, headers=remote_operator)
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["ok"] is True
    report = payload["report"]
    assert report["mode"] == "offline"
    assert 0.0 <= report["router_accuracy"] <= 1.0
    assert report["retrieval_recall_at_5"] >= 0.9
    assert report["live"] is None
    assert bench_file.is_file()


def test_quality_view_source_and_bundle_include_one_click_benchmark_card():
    repo_root = Path(__file__).resolve().parents[2]
    quality_src = (repo_root / "ui" / "src" / "views" / "system" / "QualityView.jsx").read_text(
        encoding="utf-8"
    )
    bundle_js = (repo_root / "ui" / "dist" / "command_centre.bundle.js").read_text(
        encoding="utf-8"
    )

    for token in (
        "Ecosystem Benchmark",
        "Run Benchmark",
        "/ops/benchmark/latest",
        "/ops/benchmark",
        "Hybrid Recall@5",
        "Retrieval MRR",
    ):
        assert token in quality_src, f"missing {token!r} in QualityView.jsx"
        assert token in bundle_js, f"missing {token!r} in rebuilt command_centre.bundle.js"


def test_quality_view_ecosystem_benchmark_card_renders_cleanly_in_node_ssr():
    repo_root = Path(__file__).resolve().parents[2]
    ui_dir = repo_root / "ui"
    node_bin = shutil.which("node")
    assert node_bin, "node binary required for UI SSR verification"

    harness = r"""
import * as esbuild from "./node_modules/esbuild/lib/main.js";
import vm from "node:vm";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const built = await esbuild.build({
  stdin: {
    contents: `
      import React from "react";
      import { renderToStaticMarkup } from "react-dom/server";
      import { QualityView } from "./src/views/system/QualityView.jsx";
      globalThis.__RENDER__ = () => renderToStaticMarkup(React.createElement(QualityView));
    `,
    resolveDir: process.cwd(),
    loader: "jsx",
  },
  bundle: true,
  write: false,
  format: "cjs",
  platform: "node",
  jsx: "automatic",
});

const sandbox = {
  console,
  process,
  Buffer,
  TextEncoder,
  TextDecoder,
  Headers,
  URL,
  URLSearchParams,
  AbortController,
  setTimeout,
  clearTimeout,
  require,
  window: {
    location: {
      protocol: "http:",
      port: "8000",
      origin: "http://localhost:8000",
      href: "http://localhost:8000/app/command_centre.html",
      search: "",
      pathname: "/app/command_centre.html",
      hash: "",
    },
    history: { replaceState() {} },
    addEventListener() {},
    removeEventListener() {},
    fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  },
  navigator: { onLine: true },
  document: { hidden: false, addEventListener() {}, removeEventListener() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(built.outputFiles[0].text, sandbox);
const html = sandbox.__RENDER__();
console.log(JSON.stringify({
  hasHeading: html.includes("Ecosystem Benchmark"),
  hasButton: html.includes("Run Benchmark"),
  hasLiveToggle: html.includes("Live probes"),
}));
"""
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", harness],
        cwd=str(ui_dir),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["hasHeading"] is True
    assert out["hasButton"] is True
    assert out["hasLiveToggle"] is True

