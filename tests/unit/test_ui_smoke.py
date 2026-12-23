"""FastAPI + Node Command Centre UI smoke tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import orchestrator.main as orchestrator_main

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "ui_smoke_check.mjs"


@pytest.fixture()
def loopback_client() -> TestClient:
    """Loopback TestClient mirroring local Command Centre cockpit requests."""
    return TestClient(orchestrator_main.app, client=("127.0.0.1", 5000))


def test_node_ui_smoke_check_passes():
    node_bin = shutil.which("node")
    assert node_bin, "node binary is required to run scripts/ui_smoke_check.mjs"
    assert SMOKE_SCRIPT.is_file(), f"missing smoke script: {SMOKE_SCRIPT}"

    proc = subprocess.run(
        [node_bin, str(SMOKE_SCRIPT)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, (
        f"ui_smoke_check.mjs exited {proc.returncode}\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "PASS ui_smoke_check" in proc.stdout


def test_node_ui_smoke_check_detects_cdn_vm_and_css_regressions(tmp_path: Path):
    node_bin = shutil.which("node")
    assert node_bin, "node binary is required to run scripts/ui_smoke_check.mjs"

    ui_dir = tmp_path / "ui"
    dist_dir = ui_dir / "dist"
    dist_dir.mkdir(parents=True)

    (ui_dir / "command_centre.html").write_text(
        '<!doctype html><script src="https://unpkg.com/react.js"></script>',
        encoding="utf-8",
    )
    (ui_dir / "sw.js").write_text("self.addEventListener('fetch', () => {});", encoding="utf-8")
    (ui_dir / "apex_voice.js").write_text("window.ApexVoice = {};", encoding="utf-8")
    (ui_dir / "apex_outputs.js").write_text("window.ApexOutputs = {};", encoding="utf-8")
    (dist_dir / "command_centre.bundle.js").write_text("nonExistentSymbol();", encoding="utf-8")
    (dist_dir / "command_centre.css").write_text(".td-cap button{color:red}", encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(SMOKE_SCRIPT), "--repo-root", str(tmp_path)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 1
    assert "FAIL ui_smoke_check" in proc.stderr
    assert "cdn-leak" in proc.stderr
    assert "ReferenceError" in proc.stderr
    assert "css-guardrail" in proc.stderr


@pytest.mark.parametrize("path", ["/", "/app", "/app/"])
def test_root_and_app_paths_redirect_to_command_centre_preserving_query(
    loopback_client: TestClient,
    path: str,
):
    res = loopback_client.get(path, follow_redirects=False)
    assert res.status_code == 307, f"expected 307 for {path}, got {res.status_code}: {res.text}"
    assert res.headers.get("location") == "/app/command_centre.html"

    res_with_key = loopback_client.get(f"{path}?key=abc", follow_redirects=False)
    assert res_with_key.status_code == 307, (
        f"expected 307 for {path}?key=abc, got {res_with_key.status_code}: {res_with_key.text}"
    )
    assert res_with_key.headers.get("location") == "/app/command_centre.html?key=abc"


@pytest.mark.parametrize(
    "asset_path",
    [
        "/app/command_centre.html",
        "/app/dist/command_centre.bundle.js",
        "/app/dist/command_centre.css",
        "/app/sw.js",
        "/app/manifest.webmanifest",
    ],
)
def test_static_pwa_shell_and_bundle_assets_return_200(
    loopback_client: TestClient,
    asset_path: str,
):
    res = loopback_client.get(asset_path)
    assert res.status_code == 200, f"expected 200 for {asset_path}, got {res.status_code}"
    assert len(res.content) > 0, f"expected non-empty body for {asset_path}"


def test_core_cockpit_api_endpoints_return_expected_top_level_keys(
    loopback_client: TestClient,
):
    const_res = loopback_client.get("/constitution")
    assert const_res.status_code == 200
    const_body = const_res.json()
    for key in ("version", "adopted", "rules", "in_force", "by_article", "items"):
        assert key in const_body, f"missing {key!r} in GET /constitution response"
    assert isinstance(const_body["items"], list) and len(const_body["items"]) > 0

    dream_res = loopback_client.get("/dreamstate/latest")
    assert dream_res.status_code == 200
    dream_body = dream_res.json()
    assert dream_body.get("ok") is True
    assert "run" in dream_body

    events_res = loopback_client.get("/events/recent")
    assert events_res.status_code == 200
    events_body = events_res.json()
    assert events_body.get("ok") is True
    assert isinstance(events_body.get("latest_id"), int)
    assert isinstance(events_body.get("items"), list)
