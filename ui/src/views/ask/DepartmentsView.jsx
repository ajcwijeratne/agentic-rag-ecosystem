import React, { useEffect, useState } from "react";
import { API } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

function DeptRunPill({ state }) {
  const map = {
    idle: ["st-mute", "Idle"],
    running: ["st-warn", "Running"],
    done: ["st-good", "Done"],
    blocked: ["st-fail", "Blocked"],
  };
  const [cls, label] = map[state] || map.idle;
  return <span className={"stag " + cls}>{label}</span>;
}

export function DepartmentsView() {
  const [roster, setRoster] = useState(null);
  const [sel, setSel] = useState(null);
  const [brief, setBrief] = useState("");
  const [agent, setAgent] = useState("");
  const [runs, setRuns] = useState({});
  const [suggest, setSuggest] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    window
      .fetch(`${API}/wijerco/roster`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setRoster)
      .catch(() => setRoster({ departments: [] }));
  }, []);

  const sessionFor = (key) => {
    const k = "cc_dept_session_" + key;
    let v = null;
    try {
      v = localStorage.getItem(k);
    } catch {
      // ignore
    }
    if (!v) {
      v = crypto.randomUUID();
      try {
        localStorage.setItem(k, v);
      } catch {
        // ignore
      }
    }
    return v;
  };

  const depts = (roster && roster.departments) || [];
  const current = depts.find((d) => d.key === sel) || null;
  const run = current ? runs[current.key] || {} : {};

  const preview = async () => {
    if (!brief.trim()) return;
    setSuggest({ loading: true });
    try {
      const r = await window
        .fetch(`${API}/classify`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query: brief }),
        })
        .then((res) => (res.ok ? res.json() : Promise.reject()));
      setSuggest(r);
    } catch {
      setSuggest({ failed: true });
    }
  };

  const dispatch = async () => {
    if (!current || !brief.trim() || busy) return;
    setBusy(true);
    const deptKey = current.key;
    setRuns((r) => ({
      ...r,
      [deptKey]: { ...(r[deptKey] || {}), state: "running", answer: "", error: null },
    }));
    let full = "";
    let meta = {};
    try {
      const body = {
        query: brief,
        department: deptKey,
        session_id: sessionFor(deptKey),
        conversation_history: [],
      };
      if (agent) body.subagent = agent;
      const resp = await window.fetch(`${API}/wijerco/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!resp.ok || !resp.body) throw new Error("HTTP " + resp.status);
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
          if (!raw) continue;
          let ev;
          try {
            ev = JSON.parse(raw);
          } catch {
            continue;
          }
          if (ev.type === "meta") {
            meta = { ...meta, ...ev };
          } else if (!ev.done && ev.token) {
            full += ev.token;
            setRuns((r) => ({
              ...r,
              [deptKey]: { ...(r[deptKey] || {}), state: "running", answer: full },
            }));
          } else if (ev.done) {
            meta = { ...meta, ...ev };
          }
        }
      }
      setRuns((r) => ({
        ...r,
        [deptKey]: {
          state: "done",
          answer: full,
          model: meta.model_label || meta.model_key,
          subagent: meta.subagent,
          tokens: meta.tokens_used,
          error: null,
          at: new Date().toLocaleTimeString(),
        },
      }));
    } catch (e) {
      setRuns((r) => ({
        ...r,
        [deptKey]: {
          state: "blocked",
          error: String((e && e.message) || e),
          answer: full,
          at: new Date().toLocaleTimeString(),
        },
      }));
    }
    setBusy(false);
  };

  return (
    <div className="view-wrap">
      <div className="view-inner">
        <ViewHead
          eyebrow="Agent layer"
          title="Departments."
          lede="Twelve departments, sixty-two agents. Choose one and give it a brief. The department is forced, not guessed."
        />

        <div
          style={{
            marginTop: 24,
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill,minmax(240px,1fr))",
            gap: 14,
          }}
        >
          {depts.map((d) => {
            const st = (runs[d.key] || {}).state || "idle";
            const on = sel === d.key;
            return (
              <div
                key={d.key}
                role="button"
                tabIndex={0}
                className="card card-i"
                onClick={() => {
                  setSel(d.key);
                  setAgent("");
                  setSuggest(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setSel(d.key);
                    setAgent("");
                    setSuggest(null);
                  }
                }}
                style={{
                  cursor: "pointer",
                  borderLeft: "3px solid " + d.color,
                  outline: on ? "2px solid var(--accent)" : "none",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                    gap: 8,
                  }}
                >
                  <div style={{ fontSize: 22, lineHeight: 1 }}>{d.emoji}</div>
                  <DeptRunPill state={st} />
                </div>
                <div
                  className="serif"
                  style={{ fontSize: 16, fontWeight: 500, color: "var(--ink)", margin: "8px 0 5px" }}
                >
                  {d.label}
                </div>
                <div className="mini" style={{ minHeight: 34 }}>
                  {d.blurb}
                </div>
                <div className="cap-tag" style={{ marginTop: 8 }}>
                  {d.count} agents
                </div>
              </div>
            );
          })}
          {!depts.length && (
            <div className="mini">Roster unavailable. Is the orchestrator running on port 8000?</div>
          )}
        </div>

        {current && (
          <div className="card" style={{ marginTop: 20, borderTop: "3px solid " + current.color }}>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 12,
                flexWrap: "wrap",
              }}
            >
              <div className="serif" style={{ fontSize: 18, fontWeight: 500, color: "var(--ink)" }}>
                {current.emoji} {current.label}
              </div>
              <DeptRunPill state={run.state || "idle"} />
            </div>

            <div className="mini" style={{ marginTop: 6 }}>
              {current.blurb}
            </div>

            <textarea
              value={brief}
              onChange={(e) => setBrief(e.target.value)}
              placeholder={"Brief for " + current.label + "..."}
              aria-label={`Brief for ${current.label}`}
              style={{
                width: "100%",
                minHeight: 88,
                marginTop: 14,
                padding: 10,
                borderRadius: 8,
                background: "var(--bg2)",
                color: "var(--ink)",
                border: "1px solid var(--border)",
                font: "inherit",
                fontSize: 14,
                resize: "vertical",
              }}
            />

            <div
              style={{
                display: "flex",
                gap: 10,
                alignItems: "center",
                marginTop: 10,
                flexWrap: "wrap",
              }}
            >
              <select
                className="delivery-select"
                style={{ maxWidth: 320 }}
                value={agent}
                onChange={(e) => setAgent(e.target.value)}
                aria-label="Choose subagent"
              >
                <option value="">Let the department choose an agent</option>
                {(current.agents || []).map((a) => (
                  <option key={a.slug} value={a.slug}>
                    {a.name} · {a.role}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="dp-btn"
                onClick={preview}
                disabled={!brief.trim()}
              >
                Preview routing
              </button>
              <button
                type="button"
                className="dp-btn"
                onClick={dispatch}
                disabled={!brief.trim() || busy}
                style={{
                  background: current.color,
                  borderColor: current.color,
                  color: "#0b1020",
                  fontWeight: 700,
                }}
              >
                {busy ? "Running..." : "Dispatch"}
              </button>
            </div>

            {suggest && (
              <div className="mini" style={{ marginTop: 10, opacity: 0.9 }}>
                {suggest.loading && "Classifying..."}
                {suggest.failed && "Routing preview unavailable."}
                {!suggest.loading && !suggest.failed && (
                  <>
                    Suggestion only, not what runs: the classifier would route this to{" "}
                    <b>{suggest.department || "no department"}</b> (
                    {Math.round((suggest.confidence || 0) * 100)}% confidence)
                    {suggest.subagent ? (
                      <>
                        {" "}
                        via <b>{suggest.subagent}</b>
                      </>
                    ) : null}
                    . Dispatch sends it to <b>{current.label}</b> regardless.
                  </>
                )}
              </div>
            )}

            {run.state && run.state !== "idle" && (
              <div
                style={{ marginTop: 16, paddingTop: 14, borderTop: "1px solid var(--border)" }}
                aria-live="polite"
              >
                {run.state !== "running" && (
                  <div className="cap-tag">
                    {run.subagent ? run.subagent + " · " : ""}
                    {run.model || ""}
                    {run.tokens ? " · " + run.tokens + " tokens" : ""}
                    {run.at ? " · " + run.at : ""}
                  </div>
                )}
                {run.error ? (
                  <div className="mini" style={{ marginTop: 8, color: "var(--coral)" }}>
                    {String(run.error)}
                  </div>
                ) : (
                  <div
                    style={{
                      marginTop: 8,
                      whiteSpace: "pre-wrap",
                      fontSize: 14,
                      lineHeight: 1.55,
                      color: "var(--ink)",
                    }}
                  >
                    {run.answer}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
