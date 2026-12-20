import React, { useEffect, useState } from "react";
import { API } from "../../api.js";
import { fmtCost, PROVIDER_COLORS } from "../../components/Shared.jsx";
import { useAuth } from "../../context.jsx";

function Breakdown({ title, obj, colorMap }) {
  const entries = Object.entries(obj || {}).sort((a, b) => b[1].cost_usd - a[1].cost_usd);
  const max = Math.max(...entries.map(([, v]) => v.cost_usd), 0.0001);
  return (
    <div
      style={{
        background: "var(--bg2)",
        border: "1px solid var(--border)",
        borderRadius: 12,
        padding: 16,
        boxShadow: "var(--shadow-sm)",
      }}
    >
      <div
        style={{
          fontSize: 12,
          fontWeight: 600,
          color: "var(--muted)",
          marginBottom: 12,
          letterSpacing: 0.5,
        }}
      >
        {title}
      </div>
      {entries.length === 0 && (
        <div style={{ fontSize: 12, color: "var(--muted)" }}>None</div>
      )}
      {entries.map(([k, v]) => {
        const c = colorMap?.[k] || "var(--accent)";
        return (
          <div key={k} style={{ marginBottom: 9 }}>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                fontSize: 12,
                marginBottom: 3,
              }}
            >
              <span style={{ color: colorMap ? c : "var(--text)" }}>{k}</span>
              <span style={{ color: "var(--muted)" }}>
                {v.calls} · {fmtCost(v.cost_usd)}
              </span>
            </div>
            <div style={{ height: 5, background: "var(--bg3)", borderRadius: 3 }}>
              <div
                style={{
                  height: "100%",
                  background: c,
                  borderRadius: 3,
                  width: `${(v.cost_usd / max) * 100}%`,
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function AdminView() {
  const { role, openAuth, localOnly, localModel, statusSummary } = useAuth();
  const [data, setData] = useState(null);
  const [policy, setPolicy] = useState(null);

  useEffect(() => {
    window
      .fetch(`${API}/usage/monthly?months=12`)
      .then((r) => r.json())
      .then(setData)
      .catch(() => {});
    window
      .fetch(`${API}/models/policy`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setPolicy)
      .catch(() => {});
  }, []);

  if (!data) return <div style={{ padding: 40, color: "var(--muted)" }}>Loading usage…</div>;
  const months = data.months || [];
  const maxMonthCost = Math.max(...months.map((m) => m.cost_usd), 0.0001);

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "24px 28px" }}>
      <div style={{ maxWidth: 940, margin: "0 auto" }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 14,
            flexWrap: "wrap",
            marginBottom: 18,
          }}
        >
          <div>
            <h2 style={{ fontSize: 20, fontWeight: 700, marginBottom: 4 }}>
              📊 Health, Independence &amp; Cost
            </h2>
            <div style={{ fontSize: 13, color: "var(--muted)" }}>
              Lifetime: {fmtCost(data.lifetime_cost || 0)} across {data.lifetime_calls || 0} calls
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            {localOnly ? (
              <span className="local-only-pill">
                <span className="dot" aria-hidden="true" />
                LOCAL ONLY{localModel ? ` · ${localModel}` : ""}
              </span>
            ) : (
              <span className="stag st-mute">Hybrid routing (cloud + local)</span>
            )}
            <button
              type="button"
              className={`role-badge-btn role-${String(role || "viewer").toLowerCase()}`}
              onClick={() => openAuth()}
            >
              Role: {role} · Manage key
            </button>
          </div>
        </div>

        {(statusSummary || policy) && (
          <div className="grid-2" style={{ marginBottom: 18, alignItems: "start" }}>
            {statusSummary && (
              <div className="card">
                <div className="sec-h">
                  <span className="t">Service health</span>
                  <span className="x">{statusSummary.overall || "unknown"}</span>
                </div>
                {(statusSummary.services || []).map((s) => (
                  <div key={s.name} className="kv" style={{ alignItems: "center" }}>
                    <span>{s.name}</span>
                    <span className={"stag " + (s.ok ? "st-good" : "st-fail")}>
                      {s.ok ? "ok" : s.detail || "down"}
                    </span>
                  </div>
                ))}
              </div>
            )}
            {policy && (
              <div className="card">
                <div className="sec-h">
                  <span className="t">Model policy</span>
                  <span className="x">{localOnly ? "local-only override" : "active"}</span>
                </div>
                {Object.entries(policy).map(([job, p]) => (
                  <div key={job} className="kv" style={{ alignItems: "center" }}>
                    <span>
                      <b style={{ textTransform: "capitalize" }}>{job}</b>
                      <div className="mini">{p.reason}</div>
                    </span>
                    <span className={"stag " + (p.in_use ? "st-good" : "st-mute")}>
                      {p.label || p.model_key || "auto"}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {months.length === 0 && (
          <div style={{ color: "var(--muted)" }}>
            No usage recorded yet. Send a few queries and come back.
          </div>
        )}

        {months.length > 0 && (
          <div
            style={{
              background: "var(--bg2)",
              border: "1px solid var(--border)",
              borderRadius: 12,
              padding: 18,
              marginBottom: 18,
              boxShadow: "var(--shadow-sm)",
            }}
          >
            <div style={{ fontSize: 13, fontWeight: 600, color: "var(--muted)", marginBottom: 14 }}>
              MONTHLY SPEND
            </div>
            {months.map((m) => (
              <div key={m.month} style={{ marginBottom: 10 }}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    fontSize: 13,
                    marginBottom: 4,
                  }}
                >
                  <span>{m.month}</span>
                  <span style={{ color: "var(--muted)" }}>
                    {m.calls} calls · {(m.total_tokens / 1000).toFixed(1)}k tok ·{" "}
                    {fmtCost(m.cost_usd)}
                  </span>
                </div>
                <div style={{ height: 8, background: "var(--bg3)", borderRadius: 4 }}>
                  <div
                    style={{
                      height: "100%",
                      background: "var(--accent)",
                      borderRadius: 4,
                      width: `${(m.cost_usd / maxMonthCost) * 100}%`,
                      transition: "width .4s",
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}

        {months[0] && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
            <Breakdown
              title={`BY PROVIDER · ${months[0].month}`}
              obj={months[0].by_provider}
              colorMap={PROVIDER_COLORS}
            />
            <Breakdown
              title={`BY DEPARTMENT · ${months[0].month}`}
              obj={months[0].by_department}
            />
            <div style={{ gridColumn: "1 / span 2" }}>
              <Breakdown title={`BY MODEL · ${months[0].month}`} obj={months[0].by_model} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
