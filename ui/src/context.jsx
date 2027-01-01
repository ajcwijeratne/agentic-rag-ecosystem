import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { API, clearApiKey, fetchJson, getApiKey, onAuthEvent, setApiKey } from "./api.js";
import {
  eventBus,
  EventBusCtx,
  subscribe,
  useEventBus,
  useEventSubscription,
} from "./events.js";

export { EventBusCtx, subscribe, useEventBus, useEventSubscription };

// Advanced mode switch (model, routing, sources, cost and trace detail).
export const AdvancedCtx = createContext(false);
export const useAdvanced = () => useContext(AdvancedCtx);

// Operator role, Local-Independence status, and shared status summary context.
export const AuthCtx = createContext({
  role: "viewer",
  hasKey: false,
  authOpen: false,
  authAlert: "",
  openAuth: () => {},
  closeAuth: () => {},
  saveKey: () => {},
  signOut: () => {},
  refreshIdentity: () => {},
  localOnly: false,
  localModel: "",
  statusSummary: null,
  refreshStatusSummary: () => {},
});
export const useAuth = () => useContext(AuthCtx);

/**
 * Shared polling hook that automatically pauses interval ticks while `document.hidden`
 * is true and refreshes immediately when the tab becomes visible again.
 */
export function usePolling(callback, intervalMs, { enabled = true, immediate = true } = {}) {
  const saved = useRef(callback);
  saved.current = callback;
  const didImmediateRef = useRef(false);

  useEffect(() => {
    if (!enabled) {
      didImmediateRef.current = false;
      return undefined;
    }
    if (
      immediate &&
      !didImmediateRef.current &&
      (typeof document === "undefined" || !document.hidden)
    ) {
      didImmediateRef.current = true;
      saved.current();
    }
    if (!intervalMs || intervalMs <= 0) return undefined;

    const id = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      saved.current();
    }, intervalMs);

    const onVis = () => {
      if (typeof document !== "undefined" && !document.hidden) {
        saved.current();
      }
    };
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVis);
    }
    return () => {
      clearInterval(id);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVis);
      }
    };
  }, [intervalMs, enabled, immediate]);
}

export const JOB_ICONS = {
  today: (
    <svg viewBox="0 0 24 24">
      <circle cx="12" cy="12" r="8" />
      <circle cx="12" cy="12" r="2.6" />
    </svg>
  ),
  ask: (
    <svg viewBox="0 0 24 24">
      <path d="M4 5h16v11H9l-4 4V5z" strokeLinejoin="round" />
    </svg>
  ),
  approve: (
    <svg viewBox="0 0 24 24">
      <path d="M5 12l4 4 10-10" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  work: (
    <svg viewBox="0 0 24 24">
      <path d="M5 4h11l3 3v13H5z" />
      <path d="M16 4v3h3" />
    </svg>
  ),
  system: (
    <svg viewBox="0 0 24 24">
      <path d="M4 19V5M4 19h16M8 16v-4M12 16V8M16 16v-2" strokeLinecap="round" />
    </svg>
  ),
};

// Five jobs; every surface is a sub-tab under one job (including Constitution & Guard under System).
export const JOBS = [
  {
    key: "today",
    label: "Today",
    tabs: [
      ["overview", "Overview"],
      ["productivity", "Planner"],
      ["brief", "Daily brief"],
    ],
  },
  {
    key: "ask",
    label: "Ask",
    tabs: [
      ["chat", "Chat"],
      ["departments", "Dispatch"],
    ],
  },
  {
    key: "approve",
    label: "Approve",
    tabs: [
      ["approvals", "Queue"],
      ["harness-proposals", "Self-improve"],
    ],
  },
  {
    key: "work",
    label: "Work",
    tabs: [
      ["library", "Documents"],
      ["content", "Content"],
      ["production", "Production"],
      ["media", "Media"],
      ["engagements", "Engagements"],
      ["intel", "Sector intel"],
      ["operating", "Plans"],
      ["outputs", "Outputs"],
    ],
  },
  {
    key: "system",
    label: "System",
    tabs: [
      ["admin", "Health and cost"],
      ["constitution", "Constitution & Guard"],
      ["ledger", "Ledger"],
      ["quality", "Quality"],
      ["kb", "Knowledge"],
      ["trace", "Routing"],
      ["schedule", "Schedules"],
      ["n8n", "Automations"],
      ["harness", "Self-improve"],
      ["connections", "Connections"],
    ],
  },
];

export const JOB_VIEWS = new Set(JOBS.flatMap((j) => j.tabs.map(([v]) => v)));
export const jobOf = (v) => JOBS.find((j) => j.tabs.some(([t]) => t === v)) || JOBS[0];

export const VIEW_LABELS = {
  brief: "Daily brief",
  "harness-proposals": "Self-improve proposals",
  connections: "Connections",
  constitution: "Constitution & Guard",
  ledger: "Ledger",
  overview: "Overview",
  chat: "Chat",
  approvals: "Approvals",
  departments: "Departments",
  admin: "Usage",
  quality: "Quality",
  productivity: "Productivity",
  harness: "Self-Improve",
  n8n: "Automations",
  operating: "Operating",
  library: "Deliverables",
  content: "Content pipeline",
  production: "Production",
  media: "Media library",
  engagements: "Engagements",
  kb: "Knowledge base",
  intel: "Sector intel",
  trace: "Routing",
  schedule: "Scheduled runs",
};

export function initialView() {
  try {
    const v = new URLSearchParams(window.location.search).get("view");
    if (v && JOB_VIEWS.has(v) && v !== "outputs") return v;
  } catch {
    // ignore
  }
  return "overview";
}

export const PHONE_MQ = "(max-width: 760px)";
export function useIsPhone() {
  const get = () => Boolean(window.matchMedia && window.matchMedia(PHONE_MQ).matches);
  const [phone, setPhone] = useState(get);
  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const mq = window.matchMedia(PHONE_MQ);
    const f = () => setPhone(mq.matches);
    if (mq.addEventListener) mq.addEventListener("change", f);
    else mq.addListener(f);
    return () => {
      if (mq.removeEventListener) mq.removeEventListener("change", f);
      else mq.removeListener(f);
    };
  }, []);
  useEffect(() => {
    document.body.classList.toggle("cc-phone", phone);
  }, [phone]);
  return phone;
}

export function AuthProvider({ children }) {
  const [role, setRole] = useState("viewer");
  const [hasKey, setHasKey] = useState(() => Boolean(getApiKey()));
  const [identityReady, setIdentityReady] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [authAlert, setAuthAlert] = useState("");
  const [statusSummary, setStatusSummary] = useState(null);
  const [localOnly, setLocalOnly] = useState(false);
  const [localModel, setLocalModel] = useState("");
  const [busStatus, setBusStatus] = useState(() => eventBus.getStatus());
  const [lastEventId, setLastEventId] = useState(() => eventBus.getLastEventId());

  const refreshIdentity = useCallback(async () => {
    try {
      const d = await fetchJson("/ops/me", { skipAuthPrompt: true });
      if (d && d.role) setRole(String(d.role));
    } catch {
      // keep existing role when offline
    } finally {
      setIdentityReady(true);
    }
  }, []);

  const refreshStatusSummary = useCallback(async () => {
    let summary = null;
    try {
      const r = await window.fetch(`${API}/status/summary`, { skipAuthPrompt: true });
      if (r.ok) {
        summary = await r.json();
        setStatusSummary(summary);
      }
    } catch {
      summary = null;
    }

    if (summary && typeof summary.local_only === "boolean") {
      setLocalOnly(Boolean(summary.local_only));
      setLocalModel(String(summary.local_model || ""));
      return summary;
    }

    // Fallback to /models/policy and /models when status/summary has not exposed local_only yet.
    let inferredLocal = false;
    let inferredModel = "";
    try {
      const pRes = await window.fetch(`${API}/models/policy`, { skipAuthPrompt: true });
      if (pRes.ok) {
        const policy = await pRes.json();
        const reasons = Object.values(policy || {}).map((j) => String(j?.reason || ""));
        if (reasons.some((r) => /local-only/i.test(r) && /not available here/i.test(r))) {
          // Check /models to distinguish true local-only (only ollama available) from missing cloud keys.
          const mRes = await window.fetch(`${API}/models`, { skipAuthPrompt: true });
          if (mRes.ok) {
            const models = await mRes.json();
            const entries = Object.entries(models || {});
            const avail = entries.filter(([, s]) => s && s.available);
            const ollama = entries.find(([, s]) => s && s.provider === "ollama" && s.available)
              || entries.find(([, s]) => s && s.provider === "ollama");
            if (ollama) inferredModel = ollama[1]?.label || ollama[0] || "";
            if (avail.length > 0 && avail.every(([, s]) => s.provider === "ollama")) {
              inferredLocal = true;
            }
          }
        }
      }
    } catch {
      // ignore fallback errors
    }
    setLocalOnly(inferredLocal);
    if (inferredModel) setLocalModel(inferredModel);
    return summary;
  }, []);

  usePolling(
    () => {
      refreshIdentity();
      refreshStatusSummary();
    },
    busStatus === "live" ? 120000 : 45000,
    { enabled: true, immediate: true }
  );

  useEffect(() => {
    eventBus.setAuthState({ role, hasKey, ready: identityReady });
  }, [role, hasKey, identityReady]);

  useEffect(() => {
    const offStatus = eventBus.onStatusChange((st, lastId) => {
      setBusStatus(st);
      setLastEventId(lastId || "");
    });
    let summaryTimer = 0;
    const offSummary = eventBus.subscribe(["approval", "guard_action", "daemon"], () => {
      clearTimeout(summaryTimer);
      summaryTimer = setTimeout(() => {
        refreshStatusSummary();
      }, 350);
    });
    return () => {
      clearTimeout(summaryTimer);
      offStatus();
      offSummary();
    };
  }, [refreshStatusSummary]);

  useEffect(() => {
    return onAuthEvent((ev) => {
      if (ev.type === "key_changed") {
        setHasKey(Boolean(ev.hasKey));
        refreshIdentity();
        refreshStatusSummary();
      } else if (ev.type === "auth_error") {
        const msg =
          ev.status === 401
            ? `Authentication required (401) for ${ev.path || "this action"}. Enter an operator or admin API key.`
            : `Permission denied (403) for ${ev.path || "this action"}. Your current role (${role}) needs a higher key (e.g. ADMIN_API_KEY).`;
        setAuthAlert(msg);
        setAuthOpen(true);
      }
    });
  }, [refreshIdentity, refreshStatusSummary, role]);

  const openAuth = useCallback((alertMsg = "") => {
    setAuthAlert(alertMsg);
    setAuthOpen(true);
  }, []);

  const closeAuth = useCallback(() => {
    setAuthOpen(false);
    setAuthAlert("");
  }, []);

  const saveKey = useCallback(
    async (key) => {
      setApiKey(key);
      await refreshIdentity();
      await refreshStatusSummary();
      setAuthOpen(false);
      setAuthAlert("");
    },
    [refreshIdentity, refreshStatusSummary]
  );

  const signOut = useCallback(async () => {
    clearApiKey();
    await refreshIdentity();
  }, [refreshIdentity]);

  const busValue = useMemo(
    () => ({
      status: busStatus,
      isLive: busStatus === "live",
      lastEventId,
      subscribe,
      reconnect: () => eventBus.reconnect(),
    }),
    [busStatus, lastEventId]
  );

  return (
    <AuthCtx.Provider
      value={{
        role,
        hasKey,
        authOpen,
        authAlert,
        openAuth,
        closeAuth,
        saveKey,
        signOut,
        refreshIdentity,
        localOnly,
        localModel,
        statusSummary,
        refreshStatusSummary,
      }}
    >
      <EventBusCtx.Provider value={busValue}>{children}</EventBusCtx.Provider>
    </AuthCtx.Provider>
  );
}
