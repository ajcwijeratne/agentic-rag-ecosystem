import React, { useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

const SEED_ENG = [
  {
    cap: "Sector Intelligence & Evidence",
    title: "First-year online retention, read and recommendation",
    lead: "Insights Strategist",
    milestone: "Recommendation ready for sign-off",
    st: "st-warn",
    stl: "Awaiting review",
    pct: 90,
  },
  {
    cap: "Learning & Curriculum Design",
    title: "Master of Public Health, rebuilt for online delivery",
    lead: "Instructional Designer",
    milestone: "Curriculum architecture, draft in 6 days",
    st: "st-good",
    stl: "In delivery",
    pct: 55,
  },
  {
    cap: "Academic Capability & Leadership",
    title: "Course coordinator capability program",
    lead: "Academic Trainer",
    milestone: "Design workshop, scheduled 28 Jul",
    st: "st-mute",
    stl: "Scheduled",
    pct: 20,
  },
];

export function EngagementsView() {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    window
      .fetch(`${API}/engagements`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setRows(d.items || d))
      .catch(() => {
        markSample("Engagements");
        setRows(SEED_ENG);
      });
  }, []);
  return (
    <div className="view-wrap">
      <div className="view-inner">
        <ViewHead
          eyebrow="Live work"
          title="Engagements in progress."
          lede="Every engagement shows the capability behind it, the lead, the next milestone, and where it sits today."
        />
        <div style={{ marginTop: 24, display: "flex", flexDirection: "column", gap: 12 }}>
          {(rows || []).map((e, i) => (
            <div
              key={i}
              className="card card-i"
              style={{
                display: "grid",
                gridTemplateColumns: "1fr auto",
                gap: 16,
                alignItems: "center",
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div className="cap-tag">{e.cap}</div>
                <div
                  className="serif"
                  style={{
                    fontSize: 17,
                    fontWeight: 500,
                    color: "var(--ink)",
                    margin: "5px 0 7px",
                  }}
                >
                  {e.title}
                </div>
                <div className="mini">
                  {e.lead} · {e.milestone}
                </div>
              </div>
              <div style={{ textAlign: "right", minWidth: 168 }}>
                <span className={"stag " + e.st}>{e.stl}</span>
                <div className="bar" style={{ marginTop: 10 }}>
                  <i style={{ width: e.pct + "%" }} />
                </div>
                <div className="mini" style={{ marginTop: 5 }}>
                  {e.pct}% complete
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
