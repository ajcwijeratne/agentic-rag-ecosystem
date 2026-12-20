// API base, dynamic X-API-Key auth manager, 401/403 event bus, fetchJson & SSE helpers.

const STATIC_PREVIEW_PORTS = new Set(["5179", "5500", "5501"]);
export const DEFAULT_API =
  typeof window !== "undefined" &&
  (window.location.protocol === "file:" || STATIC_PREVIEW_PORTS.has(window.location.port))
    ? "http://localhost:8000"
    : typeof window !== "undefined"
      ? window.location.origin
      : "http://localhost:8000";

function safeGet(key, fallback = "") {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v;
  } catch {
    return fallback;
  }
}

export const API = (safeGet("cc_api_base", "") || DEFAULT_API).replace(/\/$/, "");
export const WS_API = API.replace(/^http/, "ws");
export const assistantName = safeGet("cc_assistant_name", "apex") || "apex";

// Capture ?key=XXX from URL once on startup and strip it from the address bar.
(() => {
  try {
    const p = new URLSearchParams(window.location.search);
    const k = p.get("key");
    if (k !== null) {
      if (k) localStorage.setItem("cc_api_key", k);
      else localStorage.removeItem("cc_api_key");
      p.delete("key");
      const qs = p.toString();
      window.history.replaceState(
        null,
        "",
        window.location.pathname + (qs ? "?" + qs : "") + window.location.hash
      );
    }
  } catch {
    // ignore private browsing / missing history
  }
})();

let currentApiKey = safeGet("cc_api_key", "");
const authSubs = new Set();

export function getApiKey() {
  return currentApiKey;
}

export function setApiKey(nextKey) {
  currentApiKey = String(nextKey || "").trim();
  try {
    if (currentApiKey) localStorage.setItem("cc_api_key", currentApiKey);
    else localStorage.removeItem("cc_api_key");
  } catch {
    // ignore storage errors
  }
  emitAuthEvent({ type: "key_changed", hasKey: Boolean(currentApiKey) });
}

export function clearApiKey() {
  setApiKey("");
}

export function onAuthEvent(listener) {
  authSubs.add(listener);
  return () => authSubs.delete(listener);
}

export function emitAuthEvent(event) {
  for (const fn of authSubs) {
    try {
      fn(event);
    } catch {
      // listener failure must not break callers
    }
  }
}

export function voiceWsUrl() {
  const key = getApiKey();
  return `${WS_API}/voice/ws${key ? `?api_key=${encodeURIComponent(key)}` : ""}`;
}

// Patch window.fetch so every same-origin / API request carries the latest X-API-Key
// (including plain-JS apex_voice.js & apex_outputs.js) and triggers the 401/403 bus.
const nativeFetch = typeof window !== "undefined" ? window.fetch.bind(window) : fetch;

if (typeof window !== "undefined") {
  window.fetch = async (input, init = {}) => {
    const rawUrl = typeof input === "string" ? input : input?.url;
    let url = null;
    let apiUrl = null;
    try {
      url = rawUrl ? new URL(rawUrl, window.location.href) : null;
      apiUrl = new URL(API, window.location.href);
    } catch {
      url = null;
    }

    const isApiCall = Boolean(url && apiUrl && url.origin === apiUrl.origin);
    let finalInit = init;
    if (isApiCall && currentApiKey) {
      const headers = new Headers(
        init.headers || (typeof input !== "string" ? input?.headers : undefined)
      );
      if (!headers.has("X-API-Key")) {
        headers.set("X-API-Key", currentApiKey);
      }
      finalInit = { ...init, headers };
    }

    const res = await nativeFetch(input, finalInit);
    if (isApiCall && (res.status === 401 || res.status === 403) && !init?.skipAuthPrompt) {
      emitAuthEvent({
        type: "auth_error",
        status: res.status,
        path: url ? url.pathname : String(rawUrl || ""),
      });
    }
    return res;
  };
}

export async function fetchJson(path, options = {}) {
  const { method = "GET", body, headers = {}, signal, skipAuthPrompt = false } = options;
  const target = /^https?:\/\//i.test(path) ? path : `${API}${path}`;
  const reqHeaders = new Headers(headers);
  let payload = body;
  if (body !== undefined && body !== null && !(body instanceof FormData) && typeof body !== "string") {
    if (!reqHeaders.has("Content-Type")) reqHeaders.set("Content-Type", "application/json");
    payload = JSON.stringify(body);
  }
  const res = await window.fetch(target, {
    method,
    headers: reqHeaders,
    body: payload,
    signal,
    skipAuthPrompt,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail =
      (data && (typeof data.detail === "string" ? data.detail : data.error)) ||
      `HTTP ${res.status}`;
    const err = new Error(detail);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

export async function streamSse(path, { body, signal, onEvent } = {}) {
  const target = /^https?:\/\//i.test(path) ? path : `${API}${path}`;
  const resp = await window.fetch(target, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
    signal,
  });
  if (!resp.ok || !resp.body) {
    let detail = "";
    try {
      const errBody = await resp.json();
      detail = errBody?.detail || errBody?.error || "";
    } catch {
      detail = "";
    }
    const err = new Error(
      detail ||
        (resp.status === 401
          ? "Authentication required (HTTP 401). Enter your operator or admin API key."
          : resp.status === 403
            ? "Insufficient permissions (HTTP 403) for this route."
            : `Request failed (HTTP ${resp.status}).`)
    );
    err.status = resp.status;
    throw err;
  }

  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const parts = buf.split("\n\n");
    buf = parts.pop() || "";
    for (const part of parts) {
      if (!part.startsWith("data: ")) continue;
      const raw = part.slice(6).trim();
      if (!raw || raw === "[DONE]") continue;
      let ev;
      try {
        ev = JSON.parse(raw);
      } catch {
        continue;
      }
      if (onEvent) onEvent(ev);
    }
  }
}

// Sample data banner (Phase 0): never silently substitute seed data without flagging it.
const CC_SAMPLE = new Set();
export function markSample(name) {
  try {
    CC_SAMPLE.add(name);
    let el = document.getElementById("cc-sample-banner");
    if (!el) {
      el = document.createElement("div");
      el.id = "cc-sample-banner";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      el.style.cssText =
        "position:fixed;left:50%;bottom:76px;transform:translateX(-50%);z-index:9999;background:#7a1f1f;color:#fff;padding:8px 14px;border-radius:8px;font:13px/1.4 system-ui,sans-serif;box-shadow:0 4px 14px rgba(0,0,0,.35);max-width:92vw;cursor:pointer";
      el.title = "Click to hide";
      el.onclick = () => el.remove();
      document.body.appendChild(el);
    }
    el.textContent =
      "Sample data, not live: " + [...CC_SAMPLE].join(", ") + ". The server did not answer.";
  } catch {
    // ignore DOM errors
  }
}

export function pref(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v === "true";
  } catch {
    return fallback;
  }
}
