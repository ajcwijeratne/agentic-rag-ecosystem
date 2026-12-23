#!/usr/bin/env node
/**
 * Fast, zero-browser-binary Command Centre UI smoke verifier (<2s in CI on Windows/Linux).
 *
 * Checks:
 *  1. Core UI shell, offline bundle, CSS, service worker, and voice/output helpers exist & are non-empty.
 *  2. Zero external CDN URLs in ui/command_centre.html and ui/dist/command_centre.css.
 *  3. Syntax & boot sanity: evaluates ui/apex_voice.js, ui/apex_outputs.js, and
 *     ui/dist/command_centre.bundle.js inside a lightweight Node vm sandbox with minimal
 *     DOM/window stubs ( plus syntax check on ui/sw.js ).
 *  4. Responsive CSS guardrails in ui/dist/command_centre.css:
 *       - min-height:44px mobile touch targets
 *       - white-space:nowrap on .td-cap button
 *       - max-width:100vw and overflow:hidden on .cc-phone .apx-bar
 */

import fs from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const t0 = performance.now();
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootFlagIdx = process.argv.indexOf("--repo-root");
const REPO_ROOT =
  rootFlagIdx !== -1 && process.argv[rootFlagIdx + 1]
    ? path.resolve(process.argv[rootFlagIdx + 1])
    : path.resolve(__dirname, "..");

const failures = [];
const checks = [];

function recordPass(label) {
  checks.push(label);
}

function recordFail(label, detail) {
  failures.push(`${label}: ${detail}`);
}

// ---------------------------------------------------------------------------
// 1. Required UI assets exist and are non-empty
// ---------------------------------------------------------------------------
const REQUIRED_FILES = [
  "ui/command_centre.html",
  "ui/dist/command_centre.bundle.js",
  "ui/dist/command_centre.css",
  "ui/sw.js",
  "ui/apex_voice.js",
  "ui/apex_outputs.js",
];

const fileContents = new Map();

for (const rel of REQUIRED_FILES) {
  const full = path.join(REPO_ROOT, rel);
  try {
    const stat = fs.statSync(full);
    if (!stat.isFile()) {
      recordFail("asset", `${rel} is not a regular file`);
      continue;
    }
    if (stat.size <= 0) {
      recordFail("asset", `${rel} is empty (0 bytes)`);
      continue;
    }
    fileContents.set(rel, fs.readFileSync(full, "utf8"));
  } catch (err) {
    recordFail("asset", `${rel} missing or unreadable (${err.message})`);
  }
}

if (fileContents.size === REQUIRED_FILES.length) {
  recordPass(`assets present (${REQUIRED_FILES.length}/${REQUIRED_FILES.length} non-empty)`);
}

// ---------------------------------------------------------------------------
// 2. Zero external CDN URLs in command_centre.html and command_centre.css
// ---------------------------------------------------------------------------
const FORBIDDEN_CDN_TOKENS = [
  "cdnjs",
  "googleapis",
  "unpkg",
  "jsdelivr",
  "tailwind.min.js",
  "babel",
];

for (const rel of ["ui/command_centre.html", "ui/dist/command_centre.css"]) {
  const text = fileContents.get(rel);
  if (typeof text !== "string") continue;
  const lower = text.toLowerCase();
  const leaked = FORBIDDEN_CDN_TOKENS.filter((tok) => lower.includes(tok));
  if (leaked.length > 0) {
    recordFail("cdn-leak", `${rel} contains forbidden external CDN token(s): ${leaked.join(", ")}`);
    continue;
  }
  const strippedSvgNs = lower.replaceAll("http://www.w3.org/2000/svg", "");
  if (strippedSvgNs.includes("https://") || strippedSvgNs.includes("http://")) {
    recordFail("cdn-leak", `${rel} contains unexpected external http(s):// URL`);
    continue;
  }
  recordPass(`zero-cdn (${rel})`);
}

// ---------------------------------------------------------------------------
// 3. Syntax & VM boot sanity for bundle and companion scripts
// ---------------------------------------------------------------------------
function createSmokeSandbox() {
  const makeStorage = () => {
    const store = new Map();
    return {
      get length() {
        return store.size;
      },
      key(idx) {
        return Array.from(store.keys())[idx] ?? null;
      },
      getItem(k) {
        const key = String(k);
        return store.has(key) ? store.get(key) : null;
      },
      setItem(k, v) {
        store.set(String(k), String(v));
      },
      removeItem(k) {
        store.delete(String(k));
      },
      clear() {
        store.clear();
      },
    };
  };

  function makeElement(tag = "div") {
    const attrs = new Map();
    const classes = new Set();
    const el = {
      nodeType: 1,
      tagName: String(tag).toUpperCase(),
      nodeName: String(tag).toUpperCase(),
      namespaceURI: "http://www.w3.org/1999/xhtml",
      style: {},
      dataset: {},
      childNodes: [],
      children: [],
      parentNode: null,
      ownerDocument: null,
      innerHTML: "",
      textContent: "",
      value: "",
      disabled: false,
      checked: false,
      get className() {
        return Array.from(classes).join(" ");
      },
      set className(v) {
        classes.clear();
        for (const token of String(v || "").split(/\s+/).filter(Boolean)) {
          classes.add(token);
        }
      },
      classList: {
        add(...tokens) {
          for (const t of tokens) if (t) classes.add(String(t));
        },
        remove(...tokens) {
          for (const t of tokens) classes.delete(String(t));
        },
        toggle(token, force) {
          const k = String(token);
          const next = force === undefined ? !classes.has(k) : Boolean(force);
          if (next) classes.add(k);
          else classes.delete(k);
          return next;
        },
        contains(token) {
          return classes.has(String(token));
        },
      },
      setAttribute(k, v) {
        attrs.set(String(k), String(v));
      },
      getAttribute(k) {
        const key = String(k);
        return attrs.has(key) ? attrs.get(key) : null;
      },
      removeAttribute(k) {
        attrs.delete(String(k));
      },
      hasAttribute(k) {
        return attrs.has(String(k));
      },
      appendChild(child) {
        if (child && typeof child === "object") child.parentNode = el;
        el.childNodes.push(child);
        if (child && child.nodeType === 1) el.children.push(child);
        return child;
      },
      removeChild(child) {
        el.childNodes = el.childNodes.filter((c) => c !== child);
        el.children = el.children.filter((c) => c !== child);
        return child;
      },
      insertBefore(child) {
        return el.appendChild(child);
      },
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() {
        return true;
      },
      getBoundingClientRect() {
        return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0 };
      },
      getContext() {
        return null;
      },
      focus() {},
      blur() {},
    };
    return el;
  }

  const NativeEvent = globalThis.Event;
  const NativeEventTarget = globalThis.EventTarget;
  const CustomEventImpl =
    globalThis.CustomEvent ||
    class CustomEvent extends NativeEvent {
      constructor(type, init = {}) {
        super(type, init);
        this.detail = init.detail ?? null;
      }
    };

  const matchMedia = (query) => ({
    matches: false,
    media: String(query || ""),
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return false;
    },
  });

  const fetchStub = async () =>
    new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });

  const location = {
    protocol: "http:",
    host: "127.0.0.1:8000",
    hostname: "127.0.0.1",
    port: "8000",
    origin: "http://127.0.0.1:8000",
    pathname: "/app/command_centre.html",
    search: "",
    hash: "",
    href: "http://127.0.0.1:8000/app/command_centre.html",
    assign() {},
    replace() {},
    reload() {},
  };

  const history = {
    state: null,
    length: 1,
    pushState() {},
    replaceState() {},
  };

  const localStorage = makeStorage();
  const sessionStorage = makeStorage();

  const navigator = {
    userAgent: "Mozilla/5.0 (NodeSmokeCheck)",
    language: "en-AU",
    languages: ["en-AU", "en"],
    onLine: true,
    clipboard: { writeText: async () => {} },
    mediaDevices: {},
    serviceWorker: { register: async () => ({}) },
  };

  const documentElement = makeElement("html");
  const head = makeElement("head");
  const body = makeElement("body");
  // getElementById("root") returns null so top-level module evaluation, React/ReactDOM
  // initialization, Auth/EventBus boot, and window.fetch patching all run deterministically
  // without kicking off background network polling loops.
  const document = {
    nodeType: 9,
    readyState: "complete",
    hidden: false,
    visibilityState: "visible",
    title: "WijerCo Command Centre",
    documentElement,
    head,
    body,
    createElement: (tag) => makeElement(tag),
    createElementNS: (_ns, tag) => makeElement(tag),
    createTextNode: (t) => ({ nodeType: 3, nodeValue: String(t), textContent: String(t) }),
    createComment: (t) => ({ nodeType: 8, nodeValue: String(t) }),
    createDocumentFragment: () => makeElement("fragment"),
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => true,
  };
  documentElement.ownerDocument = document;
  head.ownerDocument = document;
  body.ownerDocument = document;

  let nextTimerId = 1;
  const noopTimer = () => nextTimerId++;
  const clearNoopTimer = () => {};
  const winEvents = new NativeEventTarget();

  const sandbox = {
    console: {
      log() {},
      info() {},
      debug() {},
      warn() {},
      error() {},
    },
    innerWidth: 1280,
    innerHeight: 800,
    devicePixelRatio: 1,
    addEventListener: winEvents.addEventListener.bind(winEvents),
    removeEventListener: winEvents.removeEventListener.bind(winEvents),
    dispatchEvent: winEvents.dispatchEvent.bind(winEvents),
    URL,
    URLSearchParams,
    Headers,
    Request,
    Response,
    FormData,
    Blob,
    AbortController,
    AbortSignal,
    TextEncoder,
    TextDecoder,
    ReadableStream,
    Event: NativeEvent,
    EventTarget: NativeEventTarget,
    CustomEvent: CustomEventImpl,
    performance,
    crypto: globalThis.crypto,
    queueMicrotask: () => {},
    setTimeout: noopTimer,
    clearTimeout: clearNoopTimer,
    setInterval: noopTimer,
    clearInterval: clearNoopTimer,
    requestAnimationFrame: noopTimer,
    cancelAnimationFrame: clearNoopTimer,
    atob: globalThis.atob,
    btoa: globalThis.btoa,
    structuredClone: globalThis.structuredClone,
    location,
    history,
    localStorage,
    sessionStorage,
    navigator,
    document,
    fetch: fetchStub,
    matchMedia,
    getComputedStyle: () => ({ getPropertyValue: () => "" }),
    speechSynthesis: { getVoices: () => [], speak() {}, cancel() {} },
    SpeechSynthesisUtterance: class {
      constructor(text = "") {
        this.text = text;
      }
    },
    ResizeObserver: class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
    IntersectionObserver: class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
    MutationObserver: class {
      observe() {}
      disconnect() {}
      takeRecords() {
        return [];
      }
    },
    WebSocket: class extends NativeEventTarget {
      close() {}
      send() {}
    },
    AudioContext: class {
      close() {}
    },
  };

  sandbox.window = sandbox;
  sandbox.self = sandbox;
  sandbox.globalThis = sandbox;
  sandbox.top = sandbox;
  sandbox.parent = sandbox;
  return vm.createContext(sandbox);
}

const swSource = fileContents.get("ui/sw.js");
if (typeof swSource === "string") {
  try {
    new vm.Script(swSource, { filename: "ui/sw.js" });
    recordPass("syntax (ui/sw.js)");
  } catch (err) {
    recordFail("syntax", `ui/sw.js failed to parse: ${err.stack || err.message}`);
  }
}

const bundleSource = fileContents.get("ui/dist/command_centre.bundle.js");
if (typeof bundleSource === "string") {
  try {
    const ctx = createSmokeSandbox();
    for (const helperRel of ["ui/apex_voice.js", "ui/apex_outputs.js"]) {
      const helperSrc = fileContents.get(helperRel);
      if (typeof helperSrc === "string") {
        const helperScript = new vm.Script(helperSrc, { filename: helperRel });
        helperScript.runInContext(ctx, { timeout: 3000 });
      }
    }
    const bundleScript = new vm.Script(bundleSource, {
      filename: "ui/dist/command_centre.bundle.js",
    });
    bundleScript.runInContext(ctx, { timeout: 5000 });

    if (typeof ctx.window.fetch !== "function") {
      recordFail("vm-boot", "window.fetch missing after bundle boot");
    } else if (!ctx.window.ApexVoice || !ctx.window.ApexOutputs) {
      recordFail("vm-boot", "ApexVoice or ApexOutputs failed to register on window");
    } else {
      recordPass("vm-boot (apex_voice.js + apex_outputs.js + command_centre.bundle.js)");
    }
  } catch (err) {
    recordFail(
      "vm-boot",
      `command_centre.bundle.js threw ${err?.name || "Error"}: ${err?.message || err}`
    );
  }
}

// ---------------------------------------------------------------------------
// 4. Responsive CSS guardrails in ui/dist/command_centre.css
// ---------------------------------------------------------------------------
function collectRuleBodies(cssText, targetSelectorRegex) {
  const bodies = [];
  // Match simple selectorList { declarations } blocks (handles rules nested inside @media too).
  const ruleRe = /([^{}@]+)\{([^{}]*)\}/g;
  let m;
  while ((m = ruleRe.exec(cssText)) !== null) {
    const selectors = m[1]
      .split(",")
      .map((s) => s.trim().replace(/\s+/g, " "))
      .filter(Boolean);
    if (selectors.some((sel) => targetSelectorRegex.test(sel))) {
      bodies.push(m[2]);
    }
  }
  return bodies.join(";");
}

const cssSource = fileContents.get("ui/dist/command_centre.css");
if (typeof cssSource === "string") {
  // 4a. Mobile touch target guardrail: min-height:44px
  const touchTargetMatches = cssSource.match(/min-height\s*:\s*44px\b/g) || [];
  if (touchTargetMatches.length >= 2) {
    recordPass(`css-guardrail (min-height:44px x${touchTargetMatches.length})`);
  } else {
    recordFail(
      "css-guardrail",
      `expected mobile min-height:44px touch target rules in ui/dist/command_centre.css (found ${touchTargetMatches.length})`
    );
  }

  // 4b. .td-cap button includes white-space:nowrap
  const tdCapBtnCss = collectRuleBodies(cssSource, /^\.td-cap button$/);
  if (/white-space\s*:\s*nowrap\b/.test(tdCapBtnCss)) {
    recordPass("css-guardrail (.td-cap button white-space:nowrap)");
  } else {
    recordFail(
      "css-guardrail",
      "missing white-space:nowrap on .td-cap button in ui/dist/command_centre.css"
    );
  }

  // 4c. .cc-phone .apx-bar includes max-width:100vw and overflow:hidden
  const phoneBarCss = collectRuleBodies(cssSource, /^\.cc-phone \.apx-bar$/);
  const hasMaxWidth100vw = /max-width\s*:\s*100vw\b/.test(phoneBarCss);
  const hasOverflowHidden = /overflow(?:-x)?\s*:\s*hidden\b/.test(phoneBarCss);
  if (hasMaxWidth100vw && hasOverflowHidden) {
    recordPass("css-guardrail (.cc-phone .apx-bar max-width:100vw + overflow:hidden)");
  } else {
    recordFail(
      "css-guardrail",
      `.cc-phone .apx-bar missing ${[
        !hasMaxWidth100vw ? "max-width:100vw" : null,
        !hasOverflowHidden ? "overflow:hidden" : null,
      ]
        .filter(Boolean)
        .join(" and ")} in ui/dist/command_centre.css`
    );
  }
}

// ---------------------------------------------------------------------------
// Summary & exit
// ---------------------------------------------------------------------------
const elapsedMs = Math.round(performance.now() - t0);

if (failures.length > 0) {
  console.error(`FAIL ui_smoke_check (${failures.length} failure(s), ${elapsedMs}ms):`);
  for (const f of failures) {
    console.error(`  - ${f}`);
  }
  process.exit(1);
}

console.log(
  `PASS ui_smoke_check: ${checks.length} checks ok in ${elapsedMs}ms (${checks.join("; ")})`
);
process.exit(0);
