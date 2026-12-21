import React, { useCallback, useEffect, useRef, useState } from "react";
import { API } from "../../api.js";
import { Stamp } from "../../components/Shared.jsx";
import { useAdvanced, useEventBus, useEventSubscription, usePolling } from "../../context.jsx";

const GATE_LABELS = {
  client_sensitive: "Client document",
  clone_output: "Cloned voice or video",
  generated_image: "Generated image",
  publish: "Publish",
  external_publish: "External publish",
  public_claim: "Public claim",
  paid_job: "Paid job",
  spend: "Spend",
  external_send: "Send outside",
  google_action: "Gmail draft or calendar hold",
  tool_call: "Guard tool call",
};
const gateLabel = (g) => GATE_LABELS[g] || String(g || "gate").replace(/_/g, " ");

export function ApprovalsView({ setView, onCount }) {
  const advanced = useAdvanced();
  const { isLive } = useEventBus();
  const [loadedAt, setLoadedAt] = useState(0);
  const [sum, setSum] = useState(null);
  const [gates, setGates] = useState(null);
  const [props, setProps] = useState(null);
  const [note, setNote] = useState("");
  const [armed, setArmed] = useState("");
  const [busy, setBusy] = useState("");
  const [toast, setToast] = useState("");
  const [openRule, setOpenRule] = useState("");
  const armTimer = useRef(0);

  const load = useCallback(async () => {
    const get = async (u) => {
      try {
        const r = await window.fetch(`${API}${u}`);
        return r.ok ? await r.json() : null;
      } catch {
        return null;
      }
    };
    const [s, g, p] = await Promise.all([
      get("/status/summary"),
      get("/governance/pending"),
      get("/harness/proposals?status=pending"),
    ]);
    setSum(s);
    const gi = g ? (Array.isArray(g) ? g : g.items || []) : [];
    const pi = p ? (Array.isArray(p) ? p : p.items || []) : [];
    setGates(gi);
    setProps(pi);
    setLoadedAt(Date.now());
    if (onCount) onCount(gi.length + pi.length);
  }, [onCount]);

  const liveReloadTimer = useRef(0);
  useEffect(() => () => clearTimeout(liveReloadTimer.current), []);

  usePolling(load, isLive ? 120000 : 30000, { enabled: true, immediate: true });

  useEventSubscription(["approval", "guard_action"], () => {
    clearTimeout(liveReloadTimer.current);
    liveReloadTimer.current = setTimeout(() => {
      load();
    }, 180);
  });

  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(""), 3500);
    return () => clearTimeout(t);
  }, [toast]);

  const confirmThen = (key, fn) => {
    if (armed !== key) {
      setArmed(key);
      clearTimeout(armTimer.current);
      armTimer.current = setTimeout(() => setArmed(""), 4000);
      return;
    }
    setArmed("");
    clearTimeout(armTimer.current);
    fn();
  };

  const post = async (url, body) => {
    const r = await window.fetch(`${API}${url}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (!r.ok) {
      let d = "";
      try {
        d = (await r.json()).detail || "";
      } catch {
        // ignore
      }
      throw new Error(d || "HTTP " + r.status);
    }
  };

  const decideGate = (g, status) => async () => {
    const key = `${g.gate}:${g.target_id}`;
    setBusy(key);
    try {
      await post("/governance/approve", {
        gate: g.gate,
        target_id: g.target_id || g.production_id,
        actor: "Aaron (cockpit)",
        note,
        status,
      });
      setToast(status === "approved" ? "Approved." : "Rejected.");
      setNote("");
    } catch (e) {
      setToast("Could not update: " + e.message);
    }
    setBusy("");
    load();
  };

  const decideRule = (p, action) => async () => {
    setBusy("rule:" + p.id);
    try {
      await post(`/harness/proposals/${encodeURIComponent(p.id)}/${action}`);
      setToast(action === "accept" ? "Rule accepted." : "Rule rejected.");
    } catch (e) {
      setToast("Could not update: " + e.message);
    }
    setBusy("");
    load();
  };

  const daemon = async (action) => {
    try {
      await post(`/operating/daemon/${action}`, { actor: "Aaron (cockpit)" });
      setToast(action === "pause" ? "Daemon paused." : "Daemon resumed.");
    } catch (e) {
      setToast("Could not " + action + ": " + e.message);
    }
    load();
  };

  const n = (gates ? gates.length : 0) + (props ? props.length : 0);
  const dot = (ok) => (ok === true ? "ok" : ok === false ? "bad" : "mute");
  const d = sum && sum.daemon;

  return (
    <div className="phone-page">
      <div className="pa-head">
        <div>
          <div className="k">
            Approvals <Stamp at={loadedAt} />
          </div>
          <div className="t">
            {gates === null
              ? "Checking…"
              : n === 0
                ? "Nothing is waiting for you"
                : `${n} waiting for you`}
          </div>
        </div>
        <button type="button" className="dp-btn" onClick={load}>
          Refresh
        </button>
      </div>

      {n > 0 && (
        <input
          className="pa-note"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Optional note with your decision"
          aria-label="Approval decision note"
        />
      )}

      {(gates || []).map((g) => {
        const key = `${g.gate}:${g.target_id}`;
        return (
          <div key={key} className="pa-card">
            <div className="pa-tag">
              {gateLabel(g.gate)}
              {g.state ? ` · ${g.state}` : ""}
            </div>
            <div className="pa-title">{g.title || g.target_id}</div>
            {g.reason && <div className="pa-why">{g.reason}</div>}
            {g.qa && (
              <div className="pa-why">
                <b>QA review:</b> {g.qa}
              </div>
            )}
            {advanced && (
              <div className="pa-adv">
                {g.gate} · {g.target_id || g.production_id}
                {g.kind ? " · " + g.kind : ""}
                {g.state ? " · " + g.state : ""}
              </div>
            )}
            <div className="pa-acts">
              {g.gate === "client_sensitive" && (
                <button type="button" className="dp-btn" onClick={() => setView("library")}>
                  Read first
                </button>
              )}
              {g.gate === "tool_call" && (
                <button
                  type="button"
                  className="dp-btn"
                  onClick={() => setView("constitution")}
                >
                  Inspect Guard
                </button>
              )}
              <button
                type="button"
                className={"dp-btn warn" + (armed === key + ":r" ? " armed" : "")}
                disabled={busy === key}
                onClick={() => confirmThen(key + ":r", decideGate(g, "rejected"))}
              >
                {armed === key + ":r" ? "Tap to reject" : "Reject"}
              </button>
              <button
                type="button"
                className={"dp-btn go" + (armed === key + ":a" ? " armed" : "")}
                disabled={busy === key}
                onClick={() => confirmThen(key + ":a", decideGate(g, "approved"))}
              >
                {busy === key
                  ? "Saving…"
                  : armed === key + ":a"
                    ? "Tap to approve"
                    : "Approve"}
              </button>
            </div>
          </div>
        );
      })}

      {(props || []).map((p) => {
        const key = "rule:" + p.id;
        const delta =
          typeof p.heldout_delta === "number"
            ? (p.heldout_delta >= 0 ? "+" : "") +
              (p.heldout_delta * 100).toFixed(1) +
              " pts on held-out tasks"
            : "";
        return (
          <div key={key} className="pa-card">
            <div className="pa-tag">
              Self-improve rule · {String(p.department || "").replace(/_/g, " ")}
            </div>
            <div className="pa-title">{p.failure_pattern || "Proposed rule"}</div>
            <div
              className={"pa-rule" + (openRule === p.id ? " open" : "")}
              role="button"
              tabIndex={0}
              onClick={() => setOpenRule(openRule === p.id ? "" : p.id)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  setOpenRule(openRule === p.id ? "" : p.id);
                }
              }}
            >
              {p.rule}
            </div>
            {delta && <div className="pa-why">{delta}</div>}
            {advanced && (
              <div className="pa-adv">
                rule {p.id}
                {p.target_file ? " · " + p.target_file : ""}
                {p.department ? " · " + p.department : ""}
              </div>
            )}
            <div className="pa-acts">
              <button
                type="button"
                className={"dp-btn warn" + (armed === key + ":r" ? " armed" : "")}
                disabled={busy === key}
                onClick={() => confirmThen(key + ":r", decideRule(p, "reject"))}
              >
                {armed === key + ":r" ? "Tap to reject" : "Reject"}
              </button>
              <button
                type="button"
                className={"dp-btn go" + (armed === key + ":a" ? " armed" : "")}
                disabled={busy === key}
                onClick={() => confirmThen(key + ":a", decideRule(p, "accept"))}
              >
                {armed === key + ":a" ? "Tap to accept" : "Accept"}
              </button>
            </div>
          </div>
        );
      })}

      <div className="pa-sec">
        Status{sum ? ` · ${sum.overall === "ok" ? "all good" : sum.overall}` : ""}
      </div>
      {!sum && (
        <div className="pa-card">
          <div className="pa-why">
            Could not reach the status check. The brain may be restarting.
          </div>
        </div>
      )}
      {sum && (
        <div className="pa-card pa-status">
          {(sum.services || []).map((s) => (
            <div key={s.name} className="pa-row">
              <span className={"pa-dot " + dot(s.ok)} />
              <span className="n">{s.name}</span>
              <span className="v">{s.ok ? "ok" : s.detail || "down"}</span>
            </div>
          ))}
          <div className="pa-row">
            <span className={"pa-dot " + dot(sum.voice ? sum.voice.ok : null)} />
            <span className="n">Voice</span>
            <span className="v">{sum.voice ? sum.voice.detail : "unknown"}</span>
          </div>
          <div className="pa-row">
            <span
              className={
                "pa-dot " +
                (d && d.state === "running"
                  ? "ok"
                  : d && d.state === "paused"
                    ? "warn"
                    : "bad")
              }
            />
            <span className="n">Daemon</span>
            <span className="v">
              {d
                ? `${d.state}${d.cycles ? ` · ${d.cycles} cycles` : ""}${
                    d.budget && d.budget.enabled
                      ? ` · $${d.budget.spent_usd} of $${d.budget.budget_usd}`
                      : ""
                  }`
                : "unknown"}
            </span>
          </div>
          {d && (d.state === "running" || d.state === "paused") && (
            <div className="pa-acts" style={{ marginTop: 4 }}>
              <button
                type="button"
                className={"dp-btn" + (armed === "daemon" ? " armed" : "")}
                onClick={() =>
                  confirmThen("daemon", () =>
                    daemon(d.state === "paused" ? "resume" : "pause")
                  )
                }
              >
                {armed === "daemon"
                  ? "Tap to confirm"
                  : d.state === "paused"
                    ? "Resume daemon"
                    : "Pause daemon"}
              </button>
            </div>
          )}
          <div className="pa-row">
            <span className="pa-dot mute" />
            <span className="n">Spend today</span>
            <span className="v">
              {sum.spend
                ? `US$${Number(sum.spend.today_usd || 0).toFixed(4)} · ${sum.spend.calls_today} calls`
                : "unknown"}
            </span>
          </div>
          {sum.local_only && (
            <div className="pa-row">
              <span className="pa-dot ok" />
              <span className="n">Local-Independence</span>
              <span className="v">
                LOCAL ONLY{sum.local_model ? ` · ${sum.local_model}` : ""}
              </span>
            </div>
          )}
          {sum.outputs && sum.outputs.drafting > 0 && (
            <div className="pa-row">
              <span className="pa-dot warn" />
              <span className="n">Drafting</span>
              <span className="v">
                {sum.outputs.drafting} document{sum.outputs.drafting > 1 ? "s" : ""}
              </span>
            </div>
          )}
          <div className="pa-at">
            Checked at{" "}
            {new Date(sum.at).toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            })}
          </div>
        </div>
      )}
      {toast && (
        <div className="pa-toast" role="status" aria-live="polite">
          {toast}
        </div>
      )}
    </div>
  );
}
