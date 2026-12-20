import React, { useEffect, useState } from "react";
import { API } from "../api.js";
import { useAuth, usePolling } from "../context.jsx";

export const PROVIDER_COLORS = {
  anthropic: "#7c3aed",
  openai: "#059669",
  google: "#2563eb",
  ollama: "#ea580c",
  deepseek: "#db2777",
  none: "#64748b",
};

export const DEPT_EMOJI = {
  learning_design: "📚",
  academic_development: "🎓",
  marketing_sales: "📣",
  operations: "⚙️",
  research_intelligence: "🔬",
  support: "🛟",
  rag: "🔍",
  hybrid: "🔀",
};

export const fmtCost = (v) =>
  v >= 0.001 ? `$${Number(v).toFixed(4)}` : v > 0 ? "<$0.001" : "$0.00";
export const fmtMs = (ms) =>
  ms >= 1000 ? `${(Number(ms) / 1000).toFixed(1)}s` : `${Number(ms || 0)}ms`;
export const fmtDate = (ts) =>
  new Date(Number(ts) * 1000).toLocaleString("en-AU", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

export function agoText(at) {
  if (!at) return "";
  const s = Math.max(0, Math.round((Date.now() - at) / 1000));
  return s < 45
    ? "just now"
    : s < 3600
      ? `${Math.round(s / 60)} min ago`
      : s < 86400
        ? `${Math.round(s / 3600)} h ago`
        : `${Math.round(s / 86400)} d ago`;
}

export function Stamp({ at, label }) {
  const [, tick] = useState(0);
  usePolling(() => tick((x) => x + 1), 30000, { enabled: Boolean(at), immediate: false });
  if (!at) return null;
  return <span className="cc-stamp">{(label || "updated") + " " + agoText(at)}</span>;
}

export function ViewHead({ eyebrow, title, lede }) {
  return (
    <>
      <div className="eyebrow">{eyebrow}</div>
      <h1 className="view-title">{title}</h1>
      {lede && <p className="view-lede">{lede}</p>}
    </>
  );
}

export function MiniStat({ label, value }) {
  return (
    <div
      style={{
        background: "var(--surface-2)",
        border: "1px solid var(--line-soft)",
        borderRadius: 8,
        padding: 10,
      }}
    >
      <div className="mini">{label}</div>
      <div style={{ fontSize: 15, fontWeight: 700, color: "var(--pine)", marginTop: 4 }}>
        {value}
      </div>
    </div>
  );
}

export function Avatar({ agent, size = 72 }) {
  const avatarSrc = agent.avatar || (agent.slug ? `/app/avatars/${agent.slug}.svg` : null);
  return (
    <div
      style={{
        width: size,
        height: size,
        borderRadius: "50%",
        flexShrink: 0,
        background: `linear-gradient(135deg, ${agent.color}, ${agent.color}99)`,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        color: "#fff",
        fontWeight: 700,
        fontSize: size * 0.4,
        overflow: "hidden",
        position: "relative",
        border: "1px solid rgba(255,255,255,.42)",
        boxShadow: `0 4px 14px ${agent.color}55`,
      }}
    >
      <span
        style={{
          position: "absolute",
          inset: 0,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {agent.initial}
      </span>
      {avatarSrc ? (
        <img
          src={avatarSrc}
          alt={`${agent.name} avatar`}
          loading="lazy"
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            display: "block",
            position: "relative",
            zIndex: 1,
          }}
          onError={(e) => {
            e.currentTarget.style.display = "none";
          }}
        />
      ) : null}
    </div>
  );
}

// Remote-safe ServiceDot: reads server-probed status from /status/summary (or /health/deep fallback)
// instead of probing http://localhost:8000..8006 from the browser, which fails over Tailscale.
const SERVICE_KEY_MATCH = {
  api: ["orchestrator"],
  data: ["local data agent", "local_data"],
  search: ["search agent", "search"],
  cloud: ["cloud agent", "cloud"],
  ollama: ["local models", "ollama"],
  qdrant: ["vector store", "qdrant"],
};

export function ServiceDot({ serviceKey, label }) {
  const { statusSummary } = useAuth();
  const [deep, setDeep] = useState(null);

  usePolling(
    async () => {
      if (statusSummary && Array.isArray(statusSummary.services)) return;
      try {
        const r = await window.fetch(`${API}/health/deep`, { skipAuthPrompt: true });
        if (r.ok) setDeep(await r.json());
      } catch {
        setDeep(false);
      }
    },
    30000,
    { enabled: !statusSummary, immediate: !statusSummary }
  );

  let ok = null;
  let detail = label;
  const matchers = SERVICE_KEY_MATCH[serviceKey] || [String(serviceKey || "").toLowerCase()];

  if (statusSummary && Array.isArray(statusSummary.services)) {
    const hit = statusSummary.services.find((s) => {
      const nm = String(s.name || "").toLowerCase();
      return matchers.some((m) => nm.includes(m));
    });
    if (hit) {
      ok = hit.ok;
      detail = `${hit.name}: ${hit.ok ? "ok" : hit.detail || "down"}`;
    }
  } else if (deep && typeof deep === "object") {
    if (serviceKey === "api") {
      ok = true;
    } else {
      const checks = deep.checks || {};
      const entry = Object.entries(checks).find(([k]) =>
        matchers.some((m) => k.toLowerCase().includes(m))
      );
      if (entry) ok = Boolean(entry[1]?.ok);
    }
  } else if (deep === false) {
    ok = false;
  }

  return (
    <span
      title={detail}
      style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, color: "var(--muted)" }}
    >
      <span
        style={{
          width: 7,
          height: 7,
          borderRadius: "50%",
          background: ok === null ? "#555" : ok ? "var(--green)" : "var(--red)",
          display: "inline-block",
        }}
      />
      {label}
    </span>
  );
}

export function CostModal({ onClose }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    window
      .fetch(`${API}/cost`)
      .then((r) => r.json())
      .then(setData)
      .catch(() => {});
  }, []);
  if (!data) {
    return (
      <div className="modal-bg" onClick={onClose}>
        <div
          style={{
            background: "var(--bg2)",
            padding: 32,
            borderRadius: 16,
            boxShadow: "var(--shadow-lg)",
          }}
        >
          Loading…
        </div>
      </div>
    );
  }
  const providers = Object.entries(data.by_provider || {});
  const maxCost = Math.max(...providers.map(([, v]) => v.cost_usd), 0.0001);
  return (
    <div className="modal-bg" onClick={onClose} role="dialog" aria-modal="true" aria-label="Session Cost">
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: "var(--bg2)",
          borderRadius: 16,
          border: "1px solid var(--border)",
          width: 600,
          maxWidth: "100%",
          maxHeight: "80vh",
          overflow: "auto",
          padding: 24,
          boxShadow: "var(--shadow-lg)",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 20 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>💰 Session Cost</h2>
          <button
            onClick={onClose}
            aria-label="Close cost modal"
            style={{
              background: "none",
              border: "none",
              color: "var(--muted)",
              fontSize: 20,
              cursor: "pointer",
            }}
          >
            ✕
          </button>
        </div>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(3,1fr)",
            gap: 12,
            marginBottom: 20,
          }}
        >
          {[
            ["Total", fmtCost(data.total_cost_usd || 0)],
            ["Calls", data.total_calls || 0],
            ["Tokens", ((data.total_tokens || 0) / 1000).toFixed(1) + "k"],
          ].map(([k, v]) => (
            <div
              key={k}
              style={{
                background: "var(--bg3)",
                padding: 14,
                borderRadius: 10,
                border: "1px solid var(--border)",
                textAlign: "center",
              }}
            >
              <div style={{ fontSize: 22, fontWeight: 700, color: "var(--accent)" }}>{v}</div>
              <div style={{ fontSize: 11, color: "var(--muted)" }}>{k}</div>
            </div>
          ))}
        </div>
        {providers.map(([prov, info]) => (
          <div key={prov} style={{ marginBottom: 10 }}>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                marginBottom: 4,
                fontSize: 13,
              }}
            >
              <span style={{ color: PROVIDER_COLORS[prov] || "var(--text)" }}>{prov}</span>
              <span style={{ color: "var(--muted)" }}>
                {info.calls} calls · {fmtCost(info.cost_usd)}
              </span>
            </div>
            <div style={{ height: 6, background: "var(--bg3)", borderRadius: 3 }}>
              <div
                style={{
                  height: "100%",
                  background: PROVIDER_COLORS[prov] || "var(--accent)",
                  borderRadius: 3,
                  width: `${(info.cost_usd / maxCost) * 100}%`,
                  transition: "width .4s",
                }}
              />
            </div>
          </div>
        ))}
        {(data.recent || []).slice(0, 8).map((c, i) => (
          <div
            key={i}
            style={{
              display: "flex",
              gap: 8,
              fontSize: 11,
              padding: "4px 0",
              borderBottom: "1px solid var(--border)",
              alignItems: "center",
            }}
          >
            <span
              className="pill"
              style={{
                background: (PROVIDER_COLORS[c.provider] || "#555") + "22",
                color: PROVIDER_COLORS[c.provider] || "#aaa",
              }}
            >
              {c.model_label}
            </span>
            <span
              style={{
                color: "var(--muted)",
                flex: 1,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {(c.query || "").slice(0, 50)}
            </span>
            <span style={{ color: "var(--green)" }}>{fmtCost(c.cost_usd)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export class ApxErrorBoundary extends React.Component {
  constructor(p) {
    super(p);
    this.state = { err: null };
  }
  static getDerivedStateFromError(err) {
    return { err };
  }
  componentDidCatch(err, info) {
    try {
      console.error("Command Centre UI error:", err, info);
    } catch {
      // ignore
    }
  }
  render() {
    if (this.state.err) {
      return (
        <div
          style={{
            padding: "26px",
            fontFamily: "var(--font-mono)",
            color: "#e4ecf7",
            background: "#070e1c",
            height: "100vh",
            overflow: "auto",
          }}
        >
          <div
            style={{
              color: "#f4b23f",
              fontSize: 16,
              marginBottom: 12,
              letterSpacing: ".04em",
            }}
          >
            Command Centre hit an error while loading
          </div>
          <div style={{ color: "#8fa0bd", fontSize: 12, marginBottom: 14 }}>
            The rest of the app is fine. Refresh or inspect the trace below.
          </div>
          <pre
            style={{
              whiteSpace: "pre-wrap",
              color: "#ff6b72",
              fontSize: 12,
              lineHeight: 1.5,
            }}
          >
            {String((this.state.err && this.state.err.stack) || this.state.err)}
          </pre>
        </div>
      );
    }
    return this.props.children;
  }
}

/* ---- Today card (used by BriefView and OperatingView) ---- */
export function TodayCard({ today, onChange }) {
  const [gs, setGs] = useState(null);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    window
      .fetch(`${API}/google/status`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setGs)
      .catch(() => setGs(null));
  }, []);
  const t = today || {};
  const fmtTime = (v) => {
    if (!v) return "";
    if (v.length === 10) return "All day";
    try {
      return new Date(v).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    } catch {
      return v;
    }
  };
  const fmtDay = (v) => {
    if (!v) return "";
    try {
      return new Date(v.length === 10 ? v + "T00:00" : v).toLocaleDateString([], {
        weekday: "short",
        day: "numeric",
        month: "short",
      });
    } catch {
      return v;
    }
  };
  const setStatus = async (r, status) => {
    setBusy(r.record_id);
    try {
      await window.fetch(`${API}/records/${r.record_id}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
    } catch {
      // ignore
    }
    setBusy("");
    if (onChange) onChange();
  };
  const row = (r, right, actions) => (
    <div key={r.record_id} className="kv" style={{ alignItems: "center" }}>
      <span style={{ minWidth: 0 }}>
        <span style={{ fontWeight: 600, color: "var(--ink)" }}>{r.title}</span>
        {(r.counterparty || r.detail) && (
          <div className="mini" style={{ marginTop: 2 }}>
            {[r.counterparty, r.detail].filter(Boolean).join(" · ")}
          </div>
        )}
      </span>
      <span style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0 }}>
        <span className="mini">{right}</span>
        {actions && (
          <>
            <button
              className="icon-btn"
              style={{ width: "auto", padding: "3px 10px", fontSize: 12 }}
              disabled={busy === r.record_id}
              onClick={() => setStatus(r, "done")}
            >
              Done
            </button>
            <button
              className="icon-btn"
              style={{ width: "auto", padding: "3px 10px", fontSize: 12 }}
              disabled={busy === r.record_id}
              onClick={() => setStatus(r, "dismissed")}
            >
              Dismiss
            </button>
          </>
        )}
      </span>
    </div>
  );
  const section = (label, items, render) =>
    items &&
    items.length > 0 && (
      <React.Fragment key={label}>
        <div
          className="mini"
          style={{
            marginTop: 12,
            marginBottom: 2,
            fontWeight: 600,
            textTransform: "uppercase",
            letterSpacing: ".06em",
          }}
        >
          {label} · {items.length}
        </div>
        {items.map(render)}
      </React.Fragment>
    );
  const empty =
    !(t.meetings || []).length &&
    !(t.due || []).length &&
    !(t.upcoming || []).length &&
    !(t.waiting_on || []).length &&
    !(t.decisions || []).length;
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="sec-h">
        <span className="t">Today</span>
        <span className="x">
          {gs === null
            ? ""
            : gs.connected
              ? `Google: ${gs.account || "connected"}`
              : "Google not connected"}
        </span>
      </div>
      {gs && !gs.connected && (
        <div className="mini">
          Google Calendar and Gmail are not linked on this machine yet
          {gs.error ? ` (${gs.error})` : ""}. Run google-connect on wijerco.
        </div>
      )}
      {gs && gs.connected && empty && <div className="mini">Nothing scheduled or due today.</div>}
      {section("Meetings", t.meetings, (r) =>
        row(r, `${fmtTime(r.start_at)}${r.location ? " · " + r.location : ""}`, false)
      )}
      {section("Due or overdue", t.due, (r) => row(r, fmtDay(r.due_at), true))}
      {section("Next 7 days", t.upcoming, (r) => row(r, fmtDay(r.due_at), true))}
      {section("Waiting on others", t.waiting_on, (r) =>
        row(r, r.due_at ? fmtDay(r.due_at) : "", true)
      )}
      {section("Recent decisions", t.decisions, (r) => row(r, "", false))}
    </div>
  );
}
