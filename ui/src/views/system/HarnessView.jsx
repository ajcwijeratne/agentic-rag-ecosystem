import React, { useEffect, useState } from "react";
import { API } from "../../api.js";

export function HarnessView() {
  const [proposals, setProposals] = useState([]);
  const [running, setRunning] = useState(false);
  const [lastRun, setLastRun] = useState(null);
  const [busy, setBusy] = useState(null);

  const load = () =>
    window
      .fetch(`${API}/harness/proposals?status=pending`)
      .then((r) => r.json())
      .then((d) => setProposals(Array.isArray(d) ? d : d.items || []))
      .catch(() => {});

  useEffect(() => {
    load();
  }, []);

  const run = async () => {
    setRunning(true);
    setLastRun(null);
    try {
      const r = await window.fetch(`${API}/harness/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const d = await r.json();
      setLastRun(d);
      load();
    } catch {
      setLastRun({ error: "Run failed — is the orchestrator up?" });
    } finally {
      setRunning(false);
    }
  };

  const decide = async (pid, action) => {
    setBusy(pid);
    try {
      await window.fetch(`${API}/harness/proposals/${pid}/${action}`, { method: "POST" });
    } catch {
      // ignore
    }
    setBusy(null);
    load();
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
          <h2 style={{ fontSize: 20, fontWeight: 700 }}>🧬 Self-Improve</h2>
          <button
            type="button"
            onClick={run}
            disabled={running}
            style={{
              background: running ? "var(--bg3)" : "var(--accent)",
              border: "none",
              color: running ? "var(--muted)" : "#03140f",
              borderRadius: 10,
              padding: "8px 16px",
              fontSize: 13,
              fontWeight: 700,
              cursor: running ? "default" : "pointer",
            }}
          >
            {running ? "Running loop…" : "Run optimization loop"}
          </button>
        </div>
        <div style={{ fontSize: 13, color: "var(--muted)", marginBottom: 18, lineHeight: 1.5 }}>
          The loop runs your agents on a held-out task set, finds recurring weaknesses against your
          style rules, drafts a fix, and regression-tests it. Winners appear below for your approval
          — nothing changes until you accept.
        </div>

        {running && (
          <div
            role="status"
            aria-live="polite"
            style={{
              background: "var(--bg2)",
              border: "1px solid var(--border)",
              borderRadius: 10,
              padding: 16,
              marginBottom: 16,
              fontSize: 13,
              color: "var(--muted)",
            }}
          >
            Running mining → proposal → validation across departments. This makes several model
            calls and can take a minute or two…
          </div>
        )}

        {lastRun && !lastRun.error && (
          <div
            style={{
              background: "var(--bg2)",
              border: "1px solid var(--border)",
              borderRadius: 10,
              padding: 16,
              marginBottom: 16,
            }}
          >
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
              Last run: {lastRun.proposals_queued} proposal(s) queued across {lastRun.departments}{" "}
              departments
            </div>
            {(lastRun.results || []).map((r, i) => (
              <div key={i} style={{ fontSize: 12, color: "var(--muted)", padding: "3px 0" }}>
                {r.department}:{" "}
                {r.status === "clean"
                  ? "✓ no weaknesses"
                  : r.queued
                    ? `⬆ ${r.failure_pattern} → +${r.heldin_gain}`
                    : r.failure_pattern
                      ? `tested, not queued (gain ${r.heldin_gain})`
                      : r.status || "—"}
              </div>
            ))}
          </div>
        )}
        {lastRun && lastRun.error && (
          <div style={{ color: "var(--red)", marginBottom: 16 }}>{lastRun.error}</div>
        )}

        <h3
          style={{
            fontSize: 13,
            fontWeight: 600,
            color: "var(--muted)",
            marginBottom: 10,
            letterSpacing: 0.5,
          }}
        >
          PENDING PROPOSALS
        </h3>
        {proposals.length === 0 && (
          <div style={{ fontSize: 13, color: "var(--muted)" }}>
            No proposals waiting. Run the loop to generate some.
          </div>
        )}
        {proposals.map((p) => (
          <div
            key={p.id}
            style={{
              background: "var(--bg2)",
              border: "1px solid var(--border)",
              borderRadius: 12,
              padding: 16,
              marginBottom: 12,
              boxShadow: "var(--shadow-sm)",
            }}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 8,
              }}
            >
              <span
                className="pill"
                style={{
                  background: "var(--accent-weak)",
                  color: "var(--accent-strong)",
                  border: "1px solid rgba(91,157,249,.35)",
                }}
              >
                {p.department}
              </span>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>
                weakness: {p.failure_pattern}
              </span>
            </div>
            <div
              style={{
                background: "var(--bg3)",
                borderLeft: "3px solid var(--green)",
                borderRadius: 6,
                padding: "10px 12px",
                fontSize: 13,
                marginBottom: 10,
              }}
            >
              <span style={{ color: "var(--muted)", fontSize: 11 }}>
                Proposed rule to add to <code>{p.target_file}</code>:
              </span>
              <br />
              <span style={{ fontWeight: 500 }}>{p.rule}</span>
            </div>
            <div
              style={{
                display: "flex",
                gap: 16,
                fontSize: 12,
                color: "var(--muted)",
                marginBottom: 12,
              }}
            >
              <span>
                held-in: {p.baseline_score} →{" "}
                <span style={{ color: "var(--green)" }}>{p.candidate_score}</span>
              </span>
              <span>
                held-out Δ: {p.heldout_delta >= 0 ? "+" : ""}
                {p.heldout_delta}
              </span>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                onClick={() => decide(p.id, "accept")}
                disabled={busy === p.id}
                style={{
                  background: "var(--green)",
                  border: "none",
                  color: "#03140f",
                  borderRadius: 8,
                  padding: "6px 16px",
                  fontSize: 13,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                ✓ Accept &amp; apply
              </button>
              <button
                type="button"
                onClick={() => decide(p.id, "reject")}
                disabled={busy === p.id}
                style={{
                  background: "none",
                  border: "1px solid var(--border)",
                  color: "var(--muted)",
                  borderRadius: 8,
                  padding: "6px 16px",
                  fontSize: 13,
                  cursor: "pointer",
                }}
              >
                Reject
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
