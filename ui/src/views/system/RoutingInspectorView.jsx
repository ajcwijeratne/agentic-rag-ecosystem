import React, { useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { fmtCost, fmtMs, ViewHead } from "../../components/Shared.jsx";

const SEED_TRACE = [
  {
    q: "Draft a proposal for a micro-credential in data literacy",
    dept: "Learning & Curriculum Design",
    model: "claude-opus-4.8",
    conf: 91,
    sources: 6,
    ms: 4200,
    cost: 0.021,
  },
  {
    q: "What is driving first-year online attrition?",
    dept: "Sector Intelligence & Evidence",
    model: "gpt-5",
    conf: 88,
    sources: 9,
    ms: 5100,
    cost: 0.034,
  },
  {
    q: "Workshop plan for course coordinator capability",
    dept: "Academic Capability & Leadership",
    model: "claude-opus-4.8",
    conf: 84,
    sources: 3,
    ms: 3800,
    cost: 0.018,
  },
  {
    q: "Restructure academic operations ahead of council",
    dept: "Strategy & Change Advisory",
    model: "claude-opus-4.8",
    conf: 72,
    sources: 5,
    ms: 6400,
    cost: 0.041,
  },
];

export function RoutingInspectorView() {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    window
      .fetch(`${API}/trace/recent`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setRows(d.items || d))
      .catch(() => {
        markSample("Routing inspector");
        setRows(SEED_TRACE);
      });
  }, []);
  return (
    <div className="view-wrap">
      <div className="view-inner">
        <ViewHead
          eyebrow="Observability"
          title="Routing inspector."
          lede="Why each query went where it did. The agent and model chosen, the confidence, and how much it drew on retrieval."
        />
        <div style={{ marginTop: 24, display: "flex", flexDirection: "column", gap: 10 }}>
          {rows && rows.length === 0 && (
            <div className="mini" style={{ opacity: 0.75 }}>
              No requests traced yet.
            </div>
          )}
          {(rows || []).map((r, i) => (
            <div key={i} className="card card-i">
              <div style={{ fontSize: 14, fontWeight: 500, color: "var(--ink)" }}>{r.q}</div>
              <div
                style={{
                  display: "flex",
                  gap: 8,
                  flexWrap: "wrap",
                  marginTop: 10,
                  alignItems: "center",
                }}
              >
                {r.dept && <span className="stag st-good">{r.dept}</span>}
                {r.model && <span className="tagx">{r.model}</span>}
                {r.conf != null && <span className="tagx">{r.conf}% match</span>}
                {r.sources != null && <span className="tagx">{r.sources} sources</span>}
                <span style={{ flex: 1 }} />
                <span className="mini">
                  {fmtMs(r.ms)} · {fmtCost(r.cost)}
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
