import { createContext, useContext, useEffect, useRef } from "react";
import { API, getApiKey, onAuthEvent } from "./api.js";

const DEFAULT_TOPICS = "approval,ledger,guard_action,daemon,dreamstate";
const BASE_BACKOFF_MS = 2000;
const MAX_BACKOFF_MS = 30000;

/**
 * Resilient authenticated SSE Event Bus client powered by window.fetch streaming
 * so X-API-Key and Last-Event-ID are always transmitted via HTTP headers (never in URLs).
 */
class EventBusClient {
  constructor() {
    this.status = "offline"; // "live" | "connecting" | "offline"
    this.lastEventId = "";
    this.attempt = 0;
    this.subscribers = new Set(); // Set<{ topics: Set<string> | null, handler: Function }>
    this.statusListeners = new Set();
    this.abortCtrl = null;
    this.reconnectTimer = 0;
    this.started = false;
    this.connecting = false;
    this.unauthenticated = false;
    this.authState = { role: "viewer", hasKey: Boolean(getApiKey()), ready: false };

    this._onOnline = () => {
      this.attempt = 0;
      this._maybeConnect();
    };
    this._onOffline = () => {
      this._pause("offline");
    };
    this._onVisibility = () => {
      if (typeof document !== "undefined" && document.hidden) {
        this._pause("offline");
      } else {
        this.attempt = 0;
        this._maybeConnect();
      }
    };

    if (typeof window !== "undefined") {
      window.addEventListener("online", this._onOnline);
      window.addEventListener("offline", this._onOffline);
    }
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", this._onVisibility);
    }

    onAuthEvent((ev) => {
      if (ev.type === "key_changed") {
        this.authState.hasKey = Boolean(ev.hasKey);
        this.unauthenticated = false;
        this.attempt = 0;
        this._abortActive();
        this._maybeConnect();
      }
    });
  }

  _setStatus(next) {
    if (this.status === next) return;
    this.status = next;
    for (const fn of this.statusListeners) {
      try {
        fn(this.status, this.lastEventId);
      } catch {
        // listener errors must not break bus
      }
    }
  }

  _notifyLastEventId() {
    for (const fn of this.statusListeners) {
      try {
        fn(this.status, this.lastEventId);
      } catch {
        // ignore
      }
    }
  }

  getStatus() {
    return this.status;
  }

  getLastEventId() {
    return this.lastEventId;
  }

  onStatusChange(listener) {
    this.statusListeners.add(listener);
    this.start();
    return () => {
      this.statusListeners.delete(listener);
      this._checkIdleStop();
    };
  }

  /**
   * Subscribe to one or more event topics (e.g. "daemon", ["approval", "guard_action"], or "*").
   */
  subscribe(topics, handler) {
    if (typeof handler !== "function") return () => {};
    let topicSet = null;
    if (topics && topics !== "*") {
      const list = Array.isArray(topics) ? topics : String(topics).split(",");
      const cleaned = list.map((t) => String(t).trim()).filter(Boolean);
      if (cleaned.length > 0 && !cleaned.includes("*")) {
        topicSet = new Set(cleaned);
      }
    }
    const entry = { topics: topicSet, handler };
    this.subscribers.add(entry);
    this.start();
    return () => {
      this.subscribers.delete(entry);
      this._checkIdleStop();
    };
  }

  setAuthState({ role, hasKey, ready = true } = {}) {
    const prevRole = this.authState.role;
    const prevKey = this.authState.hasKey;
    const nextRole = String(role || "viewer").toLowerCase();
    const nextHasKey = Boolean(hasKey);
    this.authState = { role: nextRole, hasKey: nextHasKey, ready: Boolean(ready) };

    if (nextRole === "operator" || nextRole === "admin") {
      this.unauthenticated = false;
      if (prevRole !== nextRole || prevKey !== nextHasKey || this.status === "offline") {
        this.attempt = 0;
        this._maybeConnect();
      }
    } else if (ready && nextRole === "viewer" && !nextHasKey) {
      // Viewer without operator/admin session or key: pause cleanly without 403 polling loops.
      this.unauthenticated = true;
      this._pause("offline");
    }
  }

  start() {
    if (!this.started) {
      this.started = true;
    }
    this._maybeConnect();
  }

  stop() {
    this.started = false;
    this._pause("offline");
  }

  reconnect() {
    this.unauthenticated = false;
    this.attempt = 0;
    this._abortActive();
    this._maybeConnect();
  }

  _checkIdleStop() {
    if (this.subscribers.size === 0 && this.statusListeners.size === 0) {
      this.stop();
    }
  }

  _shouldPause() {
    if (!this.started) return true;
    if (typeof window === "undefined") return true;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return true;
    if (typeof document !== "undefined" && document.hidden) return true;
    if (this.unauthenticated) return true;
    if (
      this.authState.ready &&
      this.authState.role === "viewer" &&
      !this.authState.hasKey &&
      !getApiKey()
    ) {
      return true;
    }
    return false;
  }

  _clearTimer() {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = 0;
    }
  }

  _abortActive() {
    this._clearTimer();
    if (this.abortCtrl) {
      try {
        this.abortCtrl.abort();
      } catch {
        // ignore
      }
      this.abortCtrl = null;
    }
    this.connecting = false;
  }

  _pause(nextStatus = "offline") {
    this._abortActive();
    this._setStatus(nextStatus);
  }

  _scheduleReconnect() {
    this._clearTimer();
    if (this._shouldPause()) {
      this._setStatus("offline");
      return;
    }
    const delay = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * Math.pow(2, this.attempt));
    this.attempt += 1;
    this._setStatus("offline");
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = 0;
      this._maybeConnect();
    }, delay);
  }

  _dispatch(eventObj) {
    const topic = eventObj.topic || "message";
    for (const sub of this.subscribers) {
      if (!sub.topics || sub.topics.has(topic)) {
        try {
          sub.handler(eventObj);
        } catch {
          // subscriber failure must not kill stream loop
        }
      }
    }
  }

  async _maybeConnect() {
    if (this.connecting || this.abortCtrl) return;
    if (this._shouldPause()) {
      this._setStatus("offline");
      return;
    }

    this._clearTimer();
    this.connecting = true;
    if (this.attempt === 0) {
      this._setStatus("connecting");
    }

    const ctrl = new AbortController();
    this.abortCtrl = ctrl;

    const headers = {
      Accept: "text/event-stream",
      "Cache-Control": "no-cache",
    };
    const apiKey = getApiKey();
    if (apiKey) {
      headers["X-API-Key"] = apiKey;
    }
    if (this.lastEventId) {
      headers["Last-Event-ID"] = String(this.lastEventId);
    }

    const streamUrl = `${API}/events/stream?topics=${encodeURIComponent(DEFAULT_TOPICS)}`;

    try {
      const resp = await window.fetch(streamUrl, {
        method: "GET",
        headers,
        signal: ctrl.signal,
        skipAuthPrompt: true,
      });

      if (ctrl.signal.aborted) return;

      if (resp.status === 401 || resp.status === 403) {
        this.unauthenticated = true;
        this.abortCtrl = null;
        this.connecting = false;
        this._setStatus("offline");
        return;
      }

      if (!resp.ok || !resp.body) {
        throw new Error(`SSE HTTP ${resp.status}`);
      }

      this.attempt = 0;
      this._setStatus("live");

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let eventId = "";
      let eventType = "";
      let dataLines = [];

      const flushFrame = () => {
        if (eventId) {
          this.lastEventId = String(eventId);
          this._notifyLastEventId();
        }
        if (dataLines.length > 0) {
          const raw = dataLines.join("\n").trim();
          if (raw) {
            let parsed = null;
            try {
              parsed = JSON.parse(raw);
            } catch {
              parsed = { data: raw };
            }
            if (parsed && parsed.id !== undefined && parsed.id !== null) {
              this.lastEventId = String(parsed.id);
              this._notifyLastEventId();
            }
            const topic = (parsed && parsed.topic) || eventType || "message";
            this._dispatch({
              id: (parsed && parsed.id) ?? (eventId || null),
              topic,
              ts: (parsed && parsed.ts) || "",
              data: parsed && parsed.data !== undefined ? parsed.data : parsed,
              raw: parsed,
            });
          }
        }
        eventId = "";
        eventType = "";
        dataLines = [];
      };

      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (let rawLine of lines) {
          if (rawLine.endsWith("\r")) {
            rawLine = rawLine.slice(0, -1);
          }
          if (rawLine === "") {
            flushFrame();
          } else if (rawLine.startsWith(":")) {
            // SSE keepalive or comment frame (`: connected`, `: keepalive`)
            continue;
          } else {
            const sep = rawLine.indexOf(":");
            const field = sep === -1 ? rawLine : rawLine.slice(0, sep);
            let val = sep === -1 ? "" : rawLine.slice(sep + 1);
            if (val.startsWith(" ")) val = val.slice(1);

            if (field === "id") {
              eventId = val;
            } else if (field === "event") {
              eventType = val;
            } else if (field === "data") {
              dataLines.push(val);
            }
          }
        }
      }

      if (dataLines.length > 0 || eventId) {
        flushFrame();
      }
    } catch (err) {
      if (ctrl.signal.aborted || (err && err.name === "AbortError")) {
        return;
      }
    } finally {
      if (this.abortCtrl === ctrl) {
        this.abortCtrl = null;
        this.connecting = false;
      }
    }

    if (!ctrl.signal.aborted) {
      this._scheduleReconnect();
    }
  }
}

export const eventBus = new EventBusClient();

export function subscribe(topics, handler) {
  return eventBus.subscribe(topics, handler);
}

export function getEventBusStatus() {
  return eventBus.getStatus();
}

export const EventBusCtx = createContext({
  status: "offline",
  isLive: false,
  lastEventId: "",
  subscribe,
  reconnect: () => eventBus.reconnect(),
});

export function useEventBus() {
  return useContext(EventBusCtx);
}

/**
 * Declarative hook to subscribe to SSE event bus topics with an always-fresh callback ref.
 */
export function useEventSubscription(topics, handler, { enabled = true } = {}) {
  const { subscribe: sub } = useEventBus();
  const savedHandler = useRef(handler);
  savedHandler.current = handler;

  const topicKey = Array.isArray(topics) ? topics.join(",") : String(topics || "");

  useEffect(() => {
    if (!enabled || !topicKey) return undefined;
    return sub(topicKey, (ev) => {
      if (savedHandler.current) savedHandler.current(ev);
    });
  }, [sub, topicKey, enabled]);
}
