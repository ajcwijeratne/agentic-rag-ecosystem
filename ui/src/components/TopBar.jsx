import React, { useEffect, useRef, useState } from "react";
import { API, assistantName } from "../api.js";
import { jobOf, useAuth, useEventBus, usePolling, VIEW_LABELS } from "../context.jsx";
import { getTheme, setTheme } from "../theme.js";
import { fmtCost } from "./Shared.jsx";

export function ApexMini() {
  const cvRef = useRef(null);
  const capRef = useRef(null);
  useEffect(() => {
    const cv = cvRef.current;
    if (!(cv && window.ApexVoice && window.ApexVoice.mini)) return undefined;
    window.ApexVoice.mini.mount(cv, capRef.current);
    return () => window.ApexVoice.mini.unmount(cv);
  }, []);
  if (!(window.ApexVoice && window.ApexVoice.mini)) return null;
  return (
    <button
      type="button"
      className="apx-mini"
      onClick={() => window.ApexVoice.mini.open()}
      title="Apex: open the voice view on the Overview"
    >
      <canvas ref={cvRef} aria-hidden="true" />
      <span className="cap" ref={capRef} style={{ display: "none" }} />
    </button>
  );
}

function ThemeToggle() {
  const [theme, setT] = useState(getTheme());
  useEffect(() => {
    const on = (e) => setT(e.detail);
    window.addEventListener("cc-theme", on);
    return () => window.removeEventListener("cc-theme", on);
  }, []);
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={() => setTheme(next)}
      title={`Switch to ${next} theme`}
      aria-label={`Switch to ${next} theme`}
    >
      {theme === "dark" ? "☀" : "☾"}
    </button>
  );
}

export function TopBar({ view, setView, sessionCost, voice, advanced, setAdvanced }) {
  const { role, openAuth, localOnly, localModel, statusSummary } = useAuth();
  const { status: busStatus, isLive } = useEventBus();
  const [queue, setQueue] = useState(null);
  const [spend, setSpend] = useState(null);
  const [clock, setClock] = useState("--:--");

  usePolling(
    () => {
      const d = new Date();
      setClock(
        String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0")
      );
    },
    20000,
    { enabled: true, immediate: true }
  );

  useEffect(() => {
    if (statusSummary?.queue && typeof statusSummary.queue.total === "number") {
      setQueue(statusSummary.queue.total);
    }
    if (statusSummary?.spend && typeof statusSummary.spend.today_usd === "number") {
      setSpend(statusSummary.spend.today_usd);
    }
  }, [statusSummary]);

  useEffect(() => {
    let live = true;
    (async () => {
      let q = 0;
      try {
        const r = await window.fetch(`${API}/governance/pending`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const it = Array.isArray(j) ? j : j.items || [];
          q += it.length;
        }
      } catch {
        // ignore
      }
      try {
        const r = await window.fetch(`${API}/harness/proposals?status=pending`, {
          skipAuthPrompt: true,
        });
        if (r.ok) {
          const j = await r.json();
          const it = Array.isArray(j) ? j : j.items || [];
          q += it.length;
        }
      } catch {
        // ignore
      }
      if (live) setQueue((prev) => (prev === null ? q : prev));
    })();
    (async () => {
      try {
        const r = await window.fetch(`${API}/cost`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const v = +(j.today ?? j.total ?? j.usd ?? NaN);
          if (!Number.isNaN(v) && live) setSpend(v);
        }
      } catch {
        // ignore
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  const roleKey = String(role || "viewer").toLowerCase();
  const roleClass =
    roleKey === "admin"
      ? "role-admin"
      : roleKey === "operator"
        ? "role-operator"
        : "role-viewer";

  return (
    <div className="apx-bar">
      <button type="button" className="apx-brand" onClick={() => setView("overview")}>
        <span className="w">WijerCo HQ</span>
        <span className="slash">/</span>
        <span className="a">Apex</span>
      </button>
      <span className="apx-crumb">
        {"/ " +
          jobOf(view).label +
          (view !== "overview" ? " / " + (VIEW_LABELS[view] || view) : "")}
      </span>

      <div className="apx-meters">
        <span
          className={`stream-status-pill ${
            isLive ? "live" : busStatus === "connecting" ? "connecting" : "offline"
          }`}
          role="status"
          aria-live="polite"
          title={
            isLive
              ? "Real-time SSE event stream connected"
              : busStatus === "connecting"
                ? "Connecting to real-time event stream — polling active"
                : "Polling fallback active (real-time SSE stream offline)"
          }
        >
          <span className="dot" aria-hidden="true" />
          <span>{isLive ? "LIVE" : "SYNC"}</span>
        </span>

        {localOnly && (
          <span
            className="local-only-pill"
            title={
              localModel
                ? `Local-Independence active (LLM_LOCAL_ONLY=1) · Ollama model: ${localModel}`
                : "Local-Independence active (LLM_LOCAL_ONLY=1) · Zero cloud calls"
            }
          >
            <span className="dot" aria-hidden="true" />
            LOCAL ONLY{advanced && localModel ? ` · ${localModel}` : ""}
          </span>
        )}

        <button
          type="button"
          className={`role-badge-btn ${roleClass}`}
          onClick={() => openAuth()}
          title={`Signed in as ${roleKey} — click to enter, rotate, or clear X-API-Key`}
        >
          <span>
            <span className="role-prefix">Role: </span>
            {roleKey}
          </span>
        </button>

        <ThemeToggle />

        {setAdvanced && (
          <button
            type="button"
            className={"adv-toggle" + (advanced ? " on" : "")}
            role="switch"
            aria-checked={advanced}
            onClick={() => setAdvanced(!advanced)}
            title="Show model, routing, sources, cost and trace detail on every item"
          >
            <span className="sw" aria-hidden="true" />
            Advanced
          </button>
        )}

        {view !== "overview" && <ApexMini />}

        {voice && (
          <button
            type="button"
            onClick={() => {
              if (voice.speaking) voice.shutUp();
              else if (voice.recording) voice.stopVoice(true);
              else voice.startVoice();
            }}
            title={
              !voice.recording
                ? "Voice off — click to start"
                : voice.speaking
                  ? `${assistantName} is speaking — click to stop it`
                  : voice.asleep
                    ? `Listening for "hey ${assistantName}"`
                    : "Awake and listening"
            }
            className="apx-meter apx-voice-meter"
            style={{
              border: "none",
              cursor: "pointer",
              font: "inherit",
              padding: "4px 8px",
              borderRadius: 6,
              background: voice.speaking
                ? "rgba(226,143,49,.18)"
                : voice.recording && !voice.asleep
                  ? "rgba(46,164,110,.18)"
                  : "transparent",
            }}
          >
            <span className="mk">{assistantName}</span>
            <span className="mv" style={{ display: "flex", alignItems: "center", gap: 5 }}>
              <span
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: "50%",
                  display: "inline-block",
                  background: !voice.recording
                    ? "#6b7a74"
                    : voice.speaking
                      ? "#e28f31"
                      : voice.asleep
                        ? "#8aa79b"
                        : "#2ea46e",
                  boxShadow:
                    voice.recording && !voice.asleep ? "0 0 6px #2ea46e" : "none",
                }}
              />
              {!voice.recording
                ? "off"
                : voice.speaking
                  ? "speaking"
                  : voice.asleep
                    ? "waiting"
                    : voice.partial
                      ? "hearing"
                      : "listening"}
            </span>
          </button>
        )}

        <div className="apx-meter">
          <span className="mk">Queue depth</span>
          <span className={"mv" + (queue > 0 ? " warn" : "")}>
            {queue === null ? "—" : queue}
          </span>
        </div>
        <div className="apx-meter">
          <span className="mk">Spend today</span>
          <span className="mv">
            {spend === null
              ? typeof sessionCost === "number"
                ? fmtCost(sessionCost)
                : "—"
              : fmtCost(spend)}
          </span>
        </div>
        <div className="apx-meter">
          <span className="mk">Local time</span>
          <span className="mv">{clock}</span>
        </div>
      </div>
    </div>
  );
}
