import React, { useEffect, useState } from "react";
import { API } from "../../api.js";

export function N8nView() {
  const [health, setHealth] = useState(null);
  const [tools, setTools] = useState(null);
  const [err, setErr] = useState(null);
  const [args, setArgs] = useState({});
  const [running, setRunning] = useState(null);
  const [results, setResults] = useState({});

  const load = () => {
    window
      .fetch(`${API}/n8n/health`)
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => setHealth({ status: "down" }));
    window
      .fetch(`${API}/n8n/tools`)
      .then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(e))))
      .then((d) => {
        setTools(d.tools || []);
        setErr(null);
      })
      .catch((e) => setErr(e.detail || "Could not reach n8n"));
  };

  useEffect(() => {
    load();
  }, []);

  const run = async (name) => {
    setRunning(name);
    let parsed = {};
    try {
      if (args[name] && args[name].trim()) parsed = JSON.parse(args[name]);
    } catch {
      setResults((r) => ({ ...r, [name]: "⚠ Arguments must be valid JSON" }));
      setRunning(null);
      return;
    }
    try {
      const resp = await window.fetch(`${API}/n8n/call`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, arguments: parsed }),
      });
      const d = await resp.json();
      setResults((r) => ({
        ...r,
        [name]: typeof d.content === "string" ? d.content : JSON.stringify(d.content, null, 2),
      }));
    } catch {
      setResults((r) => ({ ...r, [name]: "Call failed" }));
    } finally {
      setRunning(null);
    }
  };

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "24px 28px" }}>
      <div style={{ maxWidth: 860, margin: "0 auto" }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: 6,
          }}
        >
          <h2 style={{ fontSize: 20, fontWeight: 700 }}>🔌 n8n Automations</h2>
          <button
            type="button"
            onClick={load}
            style={{
              background: "var(--bg3)",
              border: "1px solid var(--border)",
              color: "var(--text)",
              borderRadius: 8,
              padding: "5px 12px",
              fontSize: 12,
              cursor: "pointer",
            }}
          >
            Refresh
          </button>
        </div>
        <div style={{ fontSize: 13, marginBottom: 18 }}>
          {health && (
            <span style={{ color: health.status === "ok" ? "var(--green)" : "var(--red)" }}>
              {health.status === "ok" ? "● Connected" : "● Not connected"}{" "}
            </span>
          )}
          <span style={{ color: "var(--muted)" }}>{health?.url}</span>
          {health?.auth && <span style={{ color: "var(--muted)" }}> · authed</span>}
        </div>

        {err && (
          <div
            role="alert"
            style={{
              background: "#ef444422",
              border: "1px solid #ef444444",
              color: "var(--coral)",
              borderRadius: 10,
              padding: 14,
              fontSize: 13,
              lineHeight: 1.5,
            }}
          >
            {err}
            <br />
            <span style={{ color: "var(--muted)" }}>
              Check that n8n is running, the MCP Server Trigger workflow is active, and
              N8N_MCP_TOKEN in .env matches.
            </span>
          </div>
        )}

        {tools && tools.length === 0 && !err && (
          <div style={{ color: "var(--muted)", fontSize: 13 }}>
            Connected, but no workflow tools are exposed. Activate a workflow with an MCP Server
            Trigger node.
          </div>
        )}

        {(tools || []).map((t) => (
          <div
            key={t.name}
            style={{
              background: "var(--bg2)",
              border: "1px solid var(--border)",
              borderRadius: 12,
              padding: 16,
              marginBottom: 12,
              boxShadow: "var(--shadow-sm)",
            }}
          >
            <div style={{ fontSize: 15, fontWeight: 700 }}>{t.name}</div>
            {t.description && (
              <div
                style={{ fontSize: 13, color: "var(--muted)", marginTop: 4, lineHeight: 1.5 }}
              >
                {t.description}
              </div>
            )}
            <textarea
              value={args[t.name] || ""}
              onChange={(e) => setArgs((a) => ({ ...a, [t.name]: e.target.value }))}
              placeholder='Arguments as JSON, e.g. {"name":"value"} — leave blank if none'
              rows={2}
              style={{
                width: "100%",
                marginTop: 10,
                background: "var(--bg3)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "8px 10px",
                color: "var(--text)",
                fontSize: 12,
                fontFamily: "var(--font-mono)",
                resize: "vertical",
              }}
            />
            <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 8 }}>
              <button
                type="button"
                onClick={() => run(t.name)}
                disabled={running === t.name}
                style={{
                  background: "var(--accent)",
                  border: "none",
                  color: "#03140f",
                  borderRadius: 8,
                  padding: "6px 16px",
                  fontSize: 13,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                {running === t.name ? "Running…" : "▶ Run"}
              </button>
            </div>
            {results[t.name] && (
              <pre
                style={{
                  marginTop: 10,
                  background: "var(--bg3)",
                  border: "1px solid var(--border)",
                  borderRadius: 8,
                  padding: "10px 12px",
                  fontSize: 12,
                  maxHeight: 240,
                  overflow: "auto",
                  whiteSpace: "pre-wrap",
                }}
              >
                {results[t.name]}
              </pre>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
