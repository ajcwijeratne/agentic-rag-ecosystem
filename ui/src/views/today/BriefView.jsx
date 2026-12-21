import React, { useCallback, useEffect, useState } from "react";
import { API } from "../../api.js";
import { Stamp, TodayCard } from "../../components/Shared.jsx";
import { DreamstateCard } from "./DreamstateCard.jsx";

export function WeeklyReportCard() {
  const [r, setR] = useState(null);
  const [at, setAt] = useState(0);
  useEffect(() => {
    window
      .fetch(`${API}/reports/weekly`)
      .then((x) =>
        x.ok ? x.json() : x.status === 404 ? { missing: true } : Promise.reject()
      )
      .then((d) => {
        setR(d);
        setAt(Date.now());
      })
      .catch(() => {
        setR(false);
        setAt(Date.now());
      });
  }, []);
  if (r === null) return null;
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="sec-h">
        <span className="t">Weekly report{r && r.period ? " · " + r.period : ""}</span>
        <Stamp at={at} />
      </div>
      {r === false ? (
        <div className="mini">Could not load the weekly report.</div>
      ) : r.missing ? (
        <div className="mini">
          No weekly report yet. The first one is built on Sunday evening.
        </div>
      ) : (
        <>
          <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)", lineHeight: 1.45 }}>
            {r.headline}
          </div>
          {(r.done?.titles || []).length > 0 && (
            <div style={{ marginTop: 12 }}>
              <div
                className="mini"
                style={{
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: ".06em",
                  marginBottom: 4,
                }}
              >
                Done
              </div>
              {r.done.titles.slice(-6).map((t, i) => (
                <div key={i} className="kv">
                  <span>{t}</span>
                </div>
              ))}
            </div>
          )}
          {(r.blocked || []).length > 0 && (
            <div style={{ marginTop: 12 }}>
              <div
                className="mini"
                style={{
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: ".06em",
                  marginBottom: 4,
                }}
              >
                Blocked
              </div>
              {r.blocked.map((b, i) => (
                <div key={i} className="kv">
                  <span>
                    {b.title}
                    <div className="mini" style={{ whiteSpace: "normal" }}>
                      {b.error}
                    </div>
                  </span>
                </div>
              ))}
            </div>
          )}
          {(r.waiting?.approval_items || []).length > 0 && (
            <div style={{ marginTop: 12 }}>
              <div
                className="mini"
                style={{
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: ".06em",
                  marginBottom: 4,
                }}
              >
                Waiting on you
              </div>
              {r.waiting.approval_items.map((a, i) => (
                <div key={i} className="kv">
                  <span>{a}</span>
                </div>
              ))}
            </div>
          )}
          <div className="mini" style={{ marginTop: 12 }}>
            Spend US${Number(r.spend?.week_usd || 0).toFixed(2)} this week; US$
            {Number(r.spend?.month_usd || 0).toFixed(2)} of US$
            {Number(r.spend?.budget_usd || 0).toFixed(2)} this month.
          </div>
        </>
      )}
    </div>
  );
}

export function BriefView({ setView }) {
  const [brief, setBrief] = useState(null);
  const [at, setAt] = useState(0);
  const load = useCallback(() => {
    window
      .fetch(`${API}/operating/daily-brief`, { skipAuthPrompt: true })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((b) => {
        setBrief(b);
        setAt(Date.now());
      })
      .catch(() => {
        setBrief(false);
        setAt(Date.now());
      });
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  return (
    <div className="brief-view">
      <div className="view-inner">
        <DreamstateCard setView={setView} onUpdated={load} />
        <WeeklyReportCard />
        <div className="card">
          <div className="sec-h">
            <span className="t">Daily brief</span>
            <Stamp at={at} />
          </div>
          <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)", lineHeight: 1.45 }}>
            {brief === null
              ? "Loading…"
              : brief === false
                ? "Could not load the brief."
                : brief.summary || "No brief yet."}
          </div>
          {brief && (brief.priorities || []).length > 0 && (
            <div style={{ marginTop: 14 }}>
              <div
                className="mini"
                style={{
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: ".06em",
                  marginBottom: 4,
                }}
              >
                Priorities
              </div>
              {brief.priorities.slice(0, 8).map((p, i) => (
                <div key={i} className="kv">
                  <span>{p.title || p.name || String(p)}</span>
                  <span className="mini">{p.status || ""}</span>
                </div>
              ))}
            </div>
          )}
        </div>
        {brief && <TodayCard today={brief.today} onChange={load} />}
      </div>
    </div>
  );
}
