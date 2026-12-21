import React, { useCallback, useEffect, useRef, useState } from "react";
import { fetchJson } from "../api.js";
import { useEventBus, useEventSubscription, usePolling } from "../context.jsx";

export function DaemonControl() {
  const { isLive } = useEventBus();
  const [open, setOpen] = useState(false);
  const [st, setSt] = useState(null);
  const [err, setErr] = useState(false);
  const [busy, setBusy] = useState(false);
  const [inboxText, setInboxText] = useState("");
  const [inboxResult, setInboxResult] = useState("");
  const wrapRef = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const data = await fetchJson("/operating/daemon/status", { skipAuthPrompt: true });
      setSt(data);
      setErr(false);
    } catch {
      setErr(true);
    }
  }, []);

  usePolling(refresh, isLive ? 120000 : 30000, { enabled: true, immediate: true });

  useEventSubscription("daemon", () => {
    refresh();
  });

  useEffect(() => {
    if (!open) return undefined;
    const onDocClick = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const onKey = (e) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const paused = Boolean(st?.paused);
  const stale =
    !st?.last_heartbeat || Date.now() - Date.parse(st.last_heartbeat) > 10 * 60 * 1000;
  const stateLabel = err
    ? "unreachable"
    : !st
      ? "checking"
      : stale
        ? "offline"
        : paused
          ? "paused"
          : "running";

  const toggleDaemon = async () => {
    if (!st || busy) return;
    setBusy(true);
    try {
      const path = paused ? "/operating/daemon/resume" : "/operating/daemon/pause";
      await fetchJson(path, { method: "POST", body: { actor: "cockpit" } });
      await refresh();
    } catch (e) {
      setInboxResult(`Could not update daemon: ${e.message || e}`);
    } finally {
      setBusy(false);
    }
  };

  const sendInbox = async (e) => {
    e.preventDefault();
    const text = inboxText.trim();
    if (!text) return;
    setInboxText("");
    setInboxResult("Sending…");
    try {
      const data = await fetchJson("/inbox", {
        method: "POST",
        body: { channel: "cockpit", sender: "aaron", text },
      });
      if (data.kind === "answer") setInboxResult(data.answer);
      else if (data.kind === "task") setInboxResult(`Queued as task ${data.task_id}`);
      else if (data.kind === "plan")
        setInboxResult(`Plan ${data.plan_id} created (${data.task_count} tasks)`);
      else if (data.kind === "remember") setInboxResult(data.message || "Remembered.");
      else setInboxResult(JSON.stringify(data));
    } catch (errSend) {
      setInboxResult(`Failed: ${errSend.message || errSend}`);
    }
  };

  const budget = st?.budget || {};
  const lastSummary = st?.last_result
    ? String(st.last_result.action || JSON.stringify(st.last_result)).slice(0, 60)
    : "–";

  return (
    <div className="daemon-shell" ref={wrapRef}>
      <button
        type="button"
        className="daemon-pill"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-haspopup="dialog"
        title={`Operating daemon: ${stateLabel}`}
      >
        <span className={`daemon-dot ${stateLabel}`} aria-hidden="true" />
        <span>Daemon: {stateLabel}</span>
      </button>

      {open && (
        <div className="daemon-popover" role="dialog" aria-label="Operating daemon controls">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <strong style={{ fontSize: 13, color: "var(--ink)" }}>Operating Daemon</strong>
            <button type="button" className="dp-btn" onClick={refresh}>
              Refresh
            </button>
          </div>
          <div className="d-row">
            <span>Status</span>
            <b>{stateLabel}</b>
          </div>
          <div className="d-row">
            <span>Cycles</span>
            <b>{st?.cycles ?? "–"}</b>
          </div>
          <div className="d-row">
            <span>Heartbeat</span>
            <b>
              {st?.last_heartbeat ? new Date(st.last_heartbeat).toLocaleTimeString() : "none"}
            </b>
          </div>
          <div className="d-row">
            <span>Budget</span>
            <b>
              {budget.enabled
                ? `$${budget.spent_usd} / $${budget.budget_usd} (${budget.level})`
                : "off"}
            </b>
          </div>
          <div className="d-row">
            <span>Last action</span>
            <b>{lastSummary}</b>
          </div>

          <button
            type="button"
            className="dp-btn"
            style={{ width: "100%", marginTop: 10, padding: "7px 10px", textAlign: "center" }}
            disabled={!st || busy}
            onClick={toggleDaemon}
          >
            {busy ? "Updating…" : paused ? "Resume daemon" : "Pause daemon"}
          </button>

          <form className="d-inbox" onSubmit={sendInbox}>
            <input
              value={inboxText}
              onChange={(e) => setInboxText(e.target.value)}
              placeholder="Ask, task, or plan… (Enter)"
              aria-label="Send message to daemon inbox"
            />
            <div className="mini" style={{ marginTop: 5 }}>
              Questions answer here. Tasks and plans queue for the daemon.
            </div>
          </form>

          {inboxResult && (
            <div className="d-result" role="status" aria-live="polite">
              {inboxResult}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
