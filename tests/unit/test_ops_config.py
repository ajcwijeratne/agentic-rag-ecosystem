from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_docker_compose_ports_and_healthchecks():
    compose_path = REPO_ROOT / "docker-compose.yml"
    assert compose_path.exists(), "docker-compose.yml must exist"

    with compose_path.open("r", encoding="utf-8") as f:
        compose = yaml.safe_load(f)

    services = compose.get("services", {})
    required_services = ["qdrant", "ollama", "n8n", "searxng"]

    for name in required_services:
        assert name in services, f"Service {name} missing from docker-compose.yml"
        svc = services[name]

        # 1. Image is configurable via env var so deployments can pin safely
        image = svc.get("image", "")
        assert image, f"Service {name} missing image"
        assert image.startswith("${") and "_IMAGE:-" in image, (
            f"Service {name} image {image!r} should be env-overridable (${{..._IMAGE:-...}})"
        )

        # 2. Host ports bound to 127.0.0.1
        ports = svc.get("ports", [])
        assert ports, f"Service {name} has no ports defined"
        for port in ports:
            port_str = str(port)
            assert port_str.startswith("127.0.0.1:"), (
                f"Service {name} port {port_str!r} is not bound to 127.0.0.1 (exposing on 0.0.0.0)"
            )

        # 3. Healthcheck defined with test command
        hc = svc.get("healthcheck", {})
        assert hc, f"Service {name} missing healthcheck"
        test_cmd = hc.get("test")
        assert test_cmd, f"Service {name} healthcheck missing test command"


def test_powershell_scripts_syntax():
    if sys.platform != "win32":
        pytest.skip("PowerShell parser test runs on Windows only")

    powershell = shutil.which("powershell.exe") or shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        pytest.skip("powershell executable not available in PATH")

    ps_cmd = (
        "$errors = @(); "
        "Get-ChildItem -Path scripts/*.ps1, deploy/*.ps1 | ForEach-Object { "
        "$tokens = $null; $parseErrors = $null; "
        "[System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$tokens, [ref]$parseErrors) | Out-Null; "
        "if ($parseErrors -and $parseErrors.Count -gt 0) { "
        "foreach ($e in $parseErrors) { $errors += \"$($_.Name): line $($e.Extent.StartLineNumber): $($e.Message)\" } "
        "} "
        "}; "
        "if ($errors.Count -gt 0) { Write-Error ($errors -join \"`n\"); exit 1 } "
        "Write-Output 'OK'"
    )

    proc = subprocess.run(
        [powershell, "-NoProfile", "-Command", ps_cmd],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"PowerShell syntax validation failed:\n{proc.stderr}\n{proc.stdout}"
