import React, { useCallback, useEffect, useState } from "react";
import { API, fetchJson } from "../../api.js";
import { Stamp } from "../../components/Shared.jsx";
import { useAdvanced, useEventSubscription } from "../../context.jsx";

export function DreamstateCard({ setView, compact = false, onUpdated }) {
  const advanced = useAdvanced();
  const [state, setState] = useState({
    loading: true,
    offline: false,
    run: null,
    at: 0,
  });
  const [running, setRunning] = useState(false);
  const [delivering, setDelivering] = useState(false);
  const [feedback, setFeedback] = useState(null); // { kind: "ok" | "err", text: string }

  const loadLatest = useCallback(async () => {
    try {
      const res = await window.fetch(`${API}/dreamstate/latest`, { skipAuthPrompt: true });
      if (res.status === 404) {
        setState({ loading: false, offline: false, run: null, at: Date.now() });
        return;
      }
      if (!res.ok) {
        setState((prev) => ({
          loading: false,
          offline: !prev.run,
          run: prev.run,
          at: Date.now(),
        }));
        return;
      }
      const data = await res.json();
      setState({
        loading: false,
        offline: false,
        run: data && data.run ? data.run : null,
        at: Date.now(),
      });
    } catch {
      setState((prev) => ({
        loading: false,
        offline: !prev.run,
        run: prev.run,
        at: Date.now(),
      }));
    }
  }, []);

  useEffect(() => {
    loadLatest();
  }, [loadLatest]);

  useEventSubscription("dreamstate", (ev) => {
    const incoming = ev && ev.data && (ev.data.run || (ev.data.summary ? ev.data : null));
    if (incoming) {
      setState({
        loading: false,
        offline: false,
        run: incoming,
        at: Date.now(),
      });
    } else {
      loadLatest();
    }
  });

  const handleRunSynthesis = async () => {
    if (running) return;
    setRunning(true);
    setFeedback(null);
    try {
      const data = await fetchJson("/dreamstate/run", {
        method: "POST",
        body: { dry_run: false, run_consolidation: true },
      });
      const nextRun = data && data.run ? data.run : null;
      if (nextRun) {
        setState({
          loading: false,
          offline: false,
          run: nextRun,
          at: Date.now(),
        });
      } else {
        await loadLatest();
      }
      setFeedback({
        kind: "ok",
        text: "Morning synthesis complete.",
      });
      if (onUpdated) onUpdated(nextRun);
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err && err.status === 404
            ? "Dreamstate endpoint is not available on this server yet."
            : `Could not run synthesis: ${(err && err.message) || "orchestrator unreachable"}`,
      });
    } finally {
      setRunning(false);
    }
  };

  const handleDeliverBrief = async () => {
    if (delivering || running || !state.run) return;
    setDelivering(true);
    setFeedback(null);
    try {
      const data = await fetchJson("/dreamstate/deliver", {
        method: "POST",
      });
      const nextRun = data && data.run ? data.run : null;
      if (nextRun) {
        setState({
          loading: false,
          offline: false,
          run: nextRun,
          at: Date.now(),
        });
      } else {
        await loadLatest();
      }
      if (data && (data.delivered || data.ok)) {
        setFeedback({
          kind: "ok",
          text: "Morning brief sent to Telegram.",
        });
      } else {
        setFeedback({
          kind: "err",
          text:
            (data && (data.error || data.message)) ||
            "Telegram channel is not configured yet.",
        });
      }
      if (onUpdated && nextRun) onUpdated(nextRun);
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err && err.status === 404
            ? "Dreamstate delivery endpoint is not available on this server yet."
            : `Could not send brief: ${(err && err.message) || "orchestrator unreachable"}`,
      });
    } finally {
      setDelivering(false);
    }
  };

  const run = state.run;
  const narrative = typeof run?.narrative === "string" ? run.narrative.trim() : "";
  const telegramDeliveredAt =
    typeof run?.telegram_delivered_at === "string" ? run.telegram_delivered_at.trim() : "";
  const highlights = Array.isArray(run?.highlights) ? run.highlights.filter(Boolean) : [];
  const memoryPromoted = Number(run?.memory_promoted ?? 0);
  const pendingApprovals = Number(run?.pending_approvals ?? 0);
  const harnessProposals = Number(run?.harness_proposals ?? 0);
  const dueToday = Number(run?.due_today ?? 0);
  const overdue = Number(run?.overdue ?? 0);
  const totalWaiting = pendingApprovals + harnessProposals;

  return (
    <section
      className={`dreamstate-card${compact ? " compact" : ""}`}
      aria-label="Dreamstate Morning Brief"
    >
      <div className="dreamstate-head">
        <div className="dreamstate-title-wrap">
          <div className="dreamstate-eyebrow">
            <span className="dreamstate-moon" aria-hidden="true">
              ✦
            </span>
            <span>Overnight Synthesis</span>
            {run?.date && <span className="dreamstate-date">· {run.date}</span>}
          </div>
          <h2 className="dreamstate-title">Dreamstate Morning Brief</h2>
        </div>
        <div className="dreamstate-meta">
          {telegramDeliveredAt && (
            <span
              className="dreamstate-chip accent-teal"
              title={`Delivered at ${telegramDeliveredAt}`}
            >
              Sent to Telegram
            </span>
          )}
          {run?.status && (
            <span
              className={
                "stag " +
                (run.status === "ok"
                  ? "st-good"
                  : run.status === "partial"
                    ? "st-warn"
                    : "st-mute")
              }
            >
              {run.status}
            </span>
          )}
          <Stamp at={state.at} />
        </div>
      </div>

      {state.loading ? (
        <div className="dreamstate-empty">Loading overnight synthesis…</div>
      ) : state.offline && !run ? (
        <div className="dreamstate-empty">
          Offline or unreachable — Dreamstate runs nightly at 5:00 AM and will appear once the
          orchestrator responds.
        </div>
      ) : !run ? (
        <div className="dreamstate-empty">
          Dreamstate hasn&rsquo;t run yet — runs nightly at 5:00 AM or click{" "}
          <strong>Run synthesis</strong> now.
        </div>
      ) : (
        <>
          <p className="dreamstate-summary">{run.summary || "Overnight synthesis completed."}</p>

          <div className="dreamstate-chips" aria-label="Dreamstate metrics">
            <span className={`dreamstate-chip${memoryPromoted > 0 ? " accent-teal" : ""}`}>
              <b>{memoryPromoted}</b> promoted {memoryPromoted === 1 ? "fact" : "facts"}
            </span>
            <span className={`dreamstate-chip${pendingApprovals > 0 ? " accent-gold" : ""}`}>
              <b>{pendingApprovals}</b> waiting approval
            </span>
            <span className={`dreamstate-chip${harnessProposals > 0 ? " accent-blue" : ""}`}>
              <b>{harnessProposals}</b> self-improve{" "}
              {harnessProposals === 1 ? "proposal" : "proposals"}
            </span>
            {(dueToday > 0 || overdue > 0) && (
              <span className={`dreamstate-chip${overdue > 0 ? " accent-coral" : ""}`}>
                <b>{dueToday}</b> due{overdue > 0 ? ` · ${overdue} overdue` : " today"}
              </span>
            )}
          </div>

          {narrative && (
            <p
              className="dreamstate-narrative"
              style={{
                margin: "11px 0 2px",
                padding: "9px 12px",
                borderLeft: "2px solid var(--gold, #f4b23f)",
                borderRadius: "0 8px 8px 0",
                background: "rgba(244, 178, 63, 0.06)",
                fontSize: compact ? "12.6px" : "13.2px",
                lineHeight: 1.55,
                color: "var(--ink)",
                overflowWrap: "anywhere",
              }}
            >
              {narrative}
            </p>
          )}

          {highlights.length > 0 && (
            <ul className="dreamstate-highlights">
              {highlights.slice(0, compact ? 4 : 6).map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          )}

          {advanced && run.note_path && (
            <div className="dreamstate-note-path" title={run.note_path}>
              Vault brief: <code>{run.note_path}</code>
            </div>
          )}
        </>
      )}

      <div className="dreamstate-actions">
        {setView && (
          <button
            type="button"
            className={"dp-btn" + (totalWaiting > 0 ? " armed" : "")}
            onClick={() => setView("approvals")}
          >
            Review approvals{totalWaiting > 0 ? ` (${totalWaiting})` : ""}
          </button>
        )}
        <button
          type="button"
          className="dp-btn"
          disabled={delivering || running || !run}
          onClick={handleDeliverBrief}
        >
          {delivering ? "Sending…" : "Send brief"}
        </button>
        <button
          type="button"
          className="dp-btn go"
          disabled={running || delivering}
          onClick={handleRunSynthesis}
        >
          {running ? "Synthesising…" : "Run synthesis"}
        </button>
      </div>

      {feedback && (
        <div
          className={`dreamstate-feedback ${feedback.kind}`}
          role="status"
          aria-live="polite"
        >
          {feedback.text}
        </div>
      )}
    </section>
  );
}
