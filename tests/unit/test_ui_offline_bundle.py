"""Offline UI bundle, service worker, XSS, and modular architecture regression tests."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_DIR = REPO_ROOT / "ui"


def test_command_centre_html_is_lean_and_zero_cdn():
    html_path = UI_DIR / "command_centre.html"
    assert html_path.is_file(), "ui/command_centre.html missing"
    html = html_path.read_text(encoding="utf-8")
    lines = html.splitlines()
    assert 20 <= len(lines) <= 75, f"expected lean HTML shell (~35-60 lines), got {len(lines)}"

    forbidden = (
        "cdnjs",
        "googleapis",
        "gstatic",
        "unpkg",
        "jsdelivr",
        "tailwind.min.js",
        "babel",
        "text/babel",
        "http://",
        "https://",
        "ccDaemonPanel",
    )
    low = html.lower()
    for token in forbidden:
        assert token not in low, f"forbidden external/legacy reference {token!r} found in command_centre.html"

    for required in (
        "./dist/command_centre.css",
        "./apex_voice.js",
        "./apex_outputs.js",
        "./dist/command_centre.bundle.js",
    ):
        assert required in html, f"missing local asset {required!r} in command_centre.html"


def test_offline_bundle_exists_and_surfaces_constitution_guard_and_local_only():
    js_bundle = UI_DIR / "dist" / "command_centre.bundle.js"
    css_bundle = UI_DIR / "dist" / "command_centre.css"
    assert js_bundle.is_file() and js_bundle.stat().st_size > 100_000, "command_centre.bundle.js missing or empty"
    assert css_bundle.is_file() and css_bundle.stat().st_size > 10_000, "command_centre.css missing or empty"

    js_text = js_bundle.read_text(encoding="utf-8")
    css_text = css_bundle.read_text(encoding="utf-8")

    # Core new features & backend integrations present in compiled offline bundle
    for needle in (
        "Constitution & Guard",
        "/constitution",
        "/guard/tools",
        "/guard/actions",
        "/ledger",
        "LOCAL ONLY",
        "/ops/me",
        "/kb/reindex",
        "/google/sync",
        "Sync now",
        "Operator & Admin Access",
    ):
        assert needle in js_text, f"expected UI capability string {needle!r} in built bundle"

    # Zero public CDNs or localhost:8001..8006 browser probes in bundle
    for bad in (
        "cdnjs.cloudflare.com",
        "fonts.googleapis.com",
        "api.open-meteo.com",
        "http://localhost:8001",
        "http://localhost:8002",
        "http://localhost:8003",
        "http://localhost:8006",
    ):
        assert bad not in js_text, f"unexpected hardcoded URL {bad!r} in bundle"

    # Dead pre-Phase-3 symbols removed
    for dead in ("PhoneMore", "PHONE_ICONS", "ApxActivity"):
        assert dead not in js_text, f"dead code symbol {dead!r} still present in bundle"

    # Focus-visible accessibility and new component styles present in CSS
    for selector in (":focus-visible", ".local-only-pill", ".auth-modal", ".daemon-shell", ".const-grid"):
        assert selector in css_text, f"expected CSS rule {selector!r} in command_centre.css"


def test_modular_source_layout_matches_architecture():
    expected_files = [
        "build.mjs",
        "src/main.jsx",
        "src/api.js",
        "src/events.js",
        "src/context.jsx",
        "src/styles/command_centre.css",
        "src/components/Layout.jsx",
        "src/components/TopBar.jsx",
        "src/components/PhoneShell.jsx",
        "src/components/AuthModal.jsx",
        "src/components/DaemonControl.jsx",
        "src/components/DocPane.jsx",
        "src/components/Orbital.jsx",
        "src/components/Shared.jsx",
        "src/views/today/OverviewView.jsx",
        "src/views/today/DreamstateCard.jsx",
        "src/views/today/ProductivityView.jsx",
        "src/views/today/BriefView.jsx",
        "src/views/ask/ChatView.jsx",
        "src/views/ask/DepartmentsView.jsx",
        "src/views/approve/ApprovalsView.jsx",
        "src/views/work/DeliverablesView.jsx",
        "src/views/work/ContentPipelineView.jsx",
        "src/views/work/ProductionView.jsx",
        "src/views/work/MediaView.jsx",
        "src/views/work/EngagementsView.jsx",
        "src/views/work/SectorIntelView.jsx",
        "src/views/work/OperatingView.jsx",
        "src/views/system/AdminView.jsx",
        "src/views/system/QualityView.jsx",
        "src/views/system/KnowledgeBaseView.jsx",
        "src/views/system/RoutingInspectorView.jsx",
        "src/views/system/ScheduledRunsView.jsx",
        "src/views/system/N8nView.jsx",
        "src/views/system/HarnessView.jsx",
        "src/views/system/ConnectionsView.jsx",
        "src/views/system/ConstitutionGuardView.jsx",
    ]
    for rel in expected_files:
        p = UI_DIR / rel
        assert p.is_file() and p.stat().st_size > 0, f"missing modular UI file ui/{rel}"

    # Verify voice_commands.PAGES all exist in ui/src/context.jsx JOBS
    from orchestrator.voice_commands import PAGES

    ctx_text = (UI_DIR / "src" / "context.jsx").read_text(encoding="utf-8")
    ui_keys = set(re.findall(r'["\']([a-z0-9_-]+)["\']', ctx_text))
    missing_pages = set(PAGES) - ui_keys
    assert not missing_pages, f"voice command pages missing from JOBS in context.jsx: {missing_pages}"


def test_service_worker_precaches_bundle_guards_res_ok_and_scopes_html_fallback():
    sw_text = (UI_DIR / "sw.js").read_text(encoding="utf-8")
    assert '"cc-shell-v15"' in sw_text

    precached = (
        "/app/command_centre.html",
        "/app/manifest.webmanifest",
        "/app/dist/command_centre.bundle.js",
        "/app/dist/command_centre.css",
        "/app/apex_voice.js",
        "/app/apex_outputs.js",
        "/app/icons/icon-192.png",
    )
    for asset in precached:
        assert asset in sw_text, f"sw.js SHELL missing {asset}"

    assert "res.ok" in sw_text, "sw.js must guard cache writes with res.ok"
    assert 'req.mode === "navigate"' in sw_text, "sw.js must scope HTML fallback to navigation requests"
    assert "status: 503" in sw_text and '"offline"' in sw_text, "sw.js must return 503 JSON for offline API requests"
    assert "Response.error()" in sw_text, "sw.js must return network error for uncached non-navigation assets"


def test_apex_voice_uses_safe_dom_option_creation_without_innerhtml_xss():
    voice_js = (UI_DIR / "apex_voice.js").read_text(encoding="utf-8")
    assert "voiceSel.innerHTML" not in voice_js, "voiceSel must not assign innerHTML"
    assert "v.label" not in re.findall(r"\.innerHTML\s*=.*", voice_js).__repr__()
    assert 'document.createElement("option")' in voice_js
    assert "opt.textContent" in voice_js
