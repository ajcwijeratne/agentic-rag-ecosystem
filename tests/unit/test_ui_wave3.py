"""Wave 3 UI regression tests: SSE Event Bus client, Dreamstate Morning Brief, and mobile UX polish."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_DIR = REPO_ROOT / "ui"


def test_wave3_sources_exist_and_are_bundled():
    events_src = UI_DIR / "src" / "events.js"
    dreamstate_src = UI_DIR / "src" / "views" / "today" / "DreamstateCard.jsx"
    js_bundle = UI_DIR / "dist" / "command_centre.bundle.js"

    assert events_src.is_file() and events_src.stat().st_size > 0, "ui/src/events.js missing"
    assert (
        dreamstate_src.is_file() and dreamstate_src.stat().st_size > 0
    ), "ui/src/views/today/DreamstateCard.jsx missing"
    assert js_bundle.is_file() and js_bundle.stat().st_size > 100_000, "command_centre.bundle.js missing"

    bundle_text = js_bundle.read_text(encoding="utf-8")
    required_tokens = (
        "/events/stream",
        "Last-Event-ID",
        "text/event-stream",
        "/dreamstate/latest",
        "/dreamstate/run",
        "Dreamstate Morning Brief",
        "Overnight Synthesis",
        "Review approvals",
        "Run synthesis",
        "runs nightly at 5:00 AM",
        "waiting approval",
        "self-improve",
        "LIVE",
        "SYNC",
    )
    for token in required_tokens:
        assert token in bundle_text, f"expected Wave 3 token {token!r} in command_centre.bundle.js"


def test_sse_event_bus_uses_header_auth_backoff_and_live_view_wiring():
    events_text = (UI_DIR / "src" / "events.js").read_text(encoding="utf-8")

    # Authenticated streaming fetch: X-API-Key and Last-Event-ID in headers, never API key in stream URL
    assert "window.fetch" in events_text
    assert "/events/stream" in events_text
    assert '"X-API-Key"' in events_text
    assert '"Last-Event-ID"' in events_text
    assert "getReader()" in events_text
    assert "api_key=" not in events_text and "?key=" not in events_text

    # Exponential backoff (2s -> 30s) and pause-when-hidden/offline/unauthenticated
    assert "2000" in events_text and "30000" in events_text
    assert "document.hidden" in events_text and "visibilitychange" in events_text
    assert '"online"' in events_text and '"offline"' in events_text
    assert "export function subscribe" in events_text
    assert "export function useEventBus" in events_text

    # Live wiring across required views + relaxed 120s safety polling
    approvals_text = (UI_DIR / "src" / "views" / "approve" / "ApprovalsView.jsx").read_text(encoding="utf-8")
    assert '"approval"' in approvals_text and '"guard_action"' in approvals_text
    assert "120000" in approvals_text

    daemon_text = (UI_DIR / "src" / "components" / "DaemonControl.jsx").read_text(encoding="utf-8")
    assert '"daemon"' in daemon_text
    assert "120000" in daemon_text

    guard_text = (UI_DIR / "src" / "views" / "system" / "ConstitutionGuardView.jsx").read_text(encoding="utf-8")
    assert '"ledger"' in guard_text and '"guard_action"' in guard_text

    overview_text = (UI_DIR / "src" / "views" / "today" / "OverviewView.jsx").read_text(encoding="utf-8")
    brief_text = (UI_DIR / "src" / "views" / "today" / "BriefView.jsx").read_text(encoding="utf-8")
    topbar_text = (UI_DIR / "src" / "components" / "TopBar.jsx").read_text(encoding="utf-8")
    assert "DreamstateCard" in overview_text and '"dreamstate"' in overview_text
    assert "DreamstateCard" in brief_text
    assert "stream-status-pill" in topbar_text and '"LIVE"' in topbar_text and '"SYNC"' in topbar_text

    # Service worker bumped to cc-shell-v15 and skips SSE stream interception
    sw_text = (UI_DIR / "sw.js").read_text(encoding="utf-8")
    assert '"cc-shell-v15"' in sw_text
    assert "/events/stream" in sw_text and "text/event-stream" in sw_text


def test_zero_external_cdns_in_html_and_compiled_css():
    html_text = (UI_DIR / "command_centre.html").read_text(encoding="utf-8")
    css_text = (UI_DIR / "dist" / "command_centre.css").read_text(encoding="utf-8")

    forbidden_cdn_hosts = (
        "cdnjs",
        "googleapis",
        "gstatic",
        "unpkg",
        "jsdelivr",
        "tailwindcss",
        "cdn.",
        "https://",
    )
    for label, content in (("command_centre.html", html_text), ("dist/command_centre.css", css_text)):
        low = content.lower()
        for host in forbidden_cdn_hosts:
            assert host not in low, f"forbidden external CDN reference {host!r} found in {label}"
        # Disallow any http:// URLs except inline SVG XML namespace declarations
        stripped = low.replace("http://www.w3.org/2000/svg", "")
        assert "http://" not in stripped, f"unexpected external http:// URL in {label}"
        assert "@import" not in low, f"unexpected external @import in {label}"


def test_mobile_touch_targets_sticky_headers_and_dreamstate_css_present():
    css_bundle = UI_DIR / "dist" / "command_centre.css"
    assert css_bundle.is_file() and css_bundle.stat().st_size > 10_000, "dist/command_centre.css missing"
    css_text = css_bundle.read_text(encoding="utf-8")

    # >=44px mobile touch target rules
    assert re.search(r"min-height:\s*44px", css_text), "expected min-height: 44px touch target rules in CSS"
    assert re.search(r"min-width:\s*44px", css_text), "expected min-width: 44px icon touch target rules in CSS"

    # Narrow-screen overflow protection & sticky headers
    assert re.search(r"overflow-x:\s*hidden", css_text), "expected overflow-x: hidden rules in CSS"
    assert re.search(r"position:\s*sticky", css_text), "expected sticky header rules in CSS"
    assert re.search(r"overflow-wrap:\s*anywhere", css_text), "expected long-path/ID wrapping rules in CSS"

    # Dreamstate Morning Brief, live stream status pill, and focus-visible selectors
    for selector in (
        ".dreamstate-card",
        ".dreamstate-head",
        ".dreamstate-summary",
        ".dreamstate-chips",
        ".dreamstate-chip",
        ".dreamstate-highlights",
        ".dreamstate-actions",
        ".dreamstate-feedback",
        ".stream-status-pill",
        ".modal-head",
        ":focus-visible",
    ):
        assert selector in css_text, f"expected Wave 3 CSS selector {selector!r} in dist/command_centre.css"


def test_event_bus_and_dreamstate_card_runtime_behavior():
    node_bin = shutil.which("node")
    assert node_bin, "node binary required for UI runtime verification"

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
      import { setApiKey } from "./src/api.js";
      import { eventBus, subscribe } from "./src/events.js";
      import { DreamstateCard } from "./src/views/today/DreamstateCard.jsx";
      globalThis.__TEST_EXPORTS__ = { React, renderToStaticMarkup, setApiKey, eventBus, subscribe, DreamstateCard };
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

const requests = [];
let streamMode = "sse";
const winListeners = {};
const docListeners = {};

const fakeWindow = {
  location: { protocol: "http:", port: "8000", origin: "http://localhost:8000", href: "http://localhost:8000/app/command_centre.html", search: "", pathname: "/app/command_centre.html", hash: "" },
  history: { replaceState() {} },
  addEventListener(ev, fn) { (winListeners[ev] ||= []).push(fn); },
  removeEventListener() {},
  fetch: async (url, init = {}) => {
    const hdrs = new Headers(init.headers || {});
    requests.push({
      url: String(url),
      apiKey: hdrs.get("X-API-Key"),
      lastEventId: hdrs.get("Last-Event-ID"),
      accept: hdrs.get("Accept"),
    });
    if (streamMode === "unauth") {
      return { ok: false, status: 401, body: null, json: async () => ({ detail: "unauth" }) };
    }
    const payload = [
      ": connected\r\n\r\n",
      ": keepalive\n\n",
      'id: 42\nevent: dreamstate\ndata: {"id":42,"topic":"dreamstate","ts":"2026-12-21T05:00:00Z","data":{"summary":"3 facts promoted"}}\n\n',
    ];
    let idx = 0;
    const enc = new TextEncoder();
    return {
      ok: true,
      status: 200,
      body: {
        getReader() {
          return {
            async read() {
              if (idx < payload.length) {
                return { done: false, value: enc.encode(payload[idx++]) };
              }
              return { done: true, value: undefined };
            },
          };
        },
      },
    };
  },
};

const storage = new Map();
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
  window: fakeWindow,
  navigator: { onLine: true },
  document: {
    hidden: false,
    addEventListener(ev, fn) { (docListeners[ev] ||= []).push(fn); },
    removeEventListener() {},
  },
  localStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
};
sandbox.globalThis = sandbox;

vm.runInNewContext(built.outputFiles[0].text, sandbox);
const { React, renderToStaticMarkup, setApiKey, eventBus, subscribe, DreamstateCard } = sandbox.__TEST_EXPORTS__;

// 1. Render DreamstateCard initial markup cleanly
const html = renderToStaticMarkup(React.createElement(DreamstateCard, { setView: () => {} }));

// 2. Authenticate and subscribe to dreamstate & daemon topics
const receivedDream = [];
const receivedDaemon = [];
const statuses = [];
setApiKey("op-secret-key");
const offSt = eventBus.onStatusChange((st) => statuses.push(st));
const offDream = subscribe("dreamstate", (ev) => receivedDream.push(ev));
const offDaemon = subscribe("daemon", (ev) => receivedDaemon.push(ev));

await new Promise((r) => setTimeout(r, 60));
// Trigger manual reconnect to verify Last-Event-ID is sent on subsequent stream request
eventBus.reconnect();
await new Promise((r) => setTimeout(r, 60));

// 3. Verify 401 pauses cleanly without retry loop
streamMode = "unauth";
eventBus.reconnect();
await new Promise((r) => setTimeout(r, 40));
const pausedUnauth = eventBus.unauthenticated && eventBus.getStatus() === "offline";

offSt();
offDream();
offDaemon();
eventBus.stop();

console.log(JSON.stringify({
  htmlHasTitle: html.includes("Dreamstate Morning Brief") && html.includes("Review approvals") && html.includes("Run synthesis"),
  reqCount: requests.length,
  firstReq: requests[0],
  secondReq: requests[1],
  statuses,
  dreamCount: receivedDream.length,
  firstDream: receivedDream[0],
  daemonCount: receivedDaemon.length,
  pausedUnauth,
}));
"""
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", harness],
        cwd=str(UI_DIR),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    result = json.loads(proc.stdout.strip().splitlines()[-1])

    assert result["htmlHasTitle"] is True
    assert result["reqCount"] >= 2
    assert "/events/stream" in result["firstReq"]["url"]
    assert "op-secret-key" not in result["firstReq"]["url"], "API key must never appear in SSE URL"
    assert result["firstReq"]["apiKey"] == "op-secret-key"
    assert result["firstReq"]["accept"] == "text/event-stream"
    assert result["secondReq"]["lastEventId"] == "42", "reconnect must send Last-Event-ID header"
    assert "live" in result["statuses"]
    assert result["dreamCount"] >= 1
    assert result["firstDream"]["id"] == 42
    assert result["firstDream"]["topic"] == "dreamstate"
    assert result["firstDream"]["data"]["summary"] == "3 facts promoted"
    assert result["daemonCount"] == 0, "topic filter must isolate subscribers"
    assert result["pausedUnauth"] is True, "401/403 must pause SSE client cleanly"

