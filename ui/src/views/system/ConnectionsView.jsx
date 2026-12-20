import React, { useCallback, useEffect, useState } from "react";
import { API, fetchJson } from "../../api.js";
import { agoText, Stamp } from "../../components/Shared.jsx";
import { useAdvanced } from "../../context.jsx";

function b64ToBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

function summarizeGoogleSync(res) {
  if (!res || typeof res !== "object") return "Google sync completed.";
  if (res.skipped) return `Skipped: ${res.skipped}`;
  const parts = [];
  if (res.calendar) {
    parts.push(
      res.calendar.error
        ? `Calendar failed (${res.calendar.error})`
        : `${res.calendar.events ?? 0} calendar events (${res.calendar.new ?? 0} new)`
    );
  }
  if (res.gmail) {
    parts.push(
      res.gmail.error
        ? `Gmail failed (${res.gmail.error})`
        : `${res.gmail.listed ?? 0} emails (${res.gmail.new ?? 0} new)`
    );
  }
  if (res.drive) {
    parts.push(
      res.drive.error
        ? `Drive failed (${res.drive.error})`
        : `${res.drive.files ?? 0} Drive files (${res.drive.written ?? 0} updated)`
    );
  }
  return parts.length ? `Synced: ${parts.join(" · ")}` : "Google sync completed.";
}

export function ConnectionsView() {
  const advanced = useAdvanced();
  const [g, setG] = useState(null);
  const [ps, setPs] = useState(null);
  const [mine, setMine] = useState(null);
  const [msg, setMsg] = useState("");
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncResult, setSyncResult] = useState("");
  const [at, setAt] = useState(0);

  const supported =
    typeof navigator !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window;

  const load = useCallback(async () => {
    const get = async (u) => {
      try {
        const r = await window.fetch(`${API}${u}`);
        return r.ok ? await r.json() : null;
      } catch {
        return null;
      }
    };
    const [gs, pst] = await Promise.all([get("/google/status"), get("/push/status")]);
    setG(gs || false);
    setPs(pst || false);
    setAt(Date.now());
    if (supported) {
      try {
        const reg = await navigator.serviceWorker.getRegistration("/app/");
        setMine(reg ? await reg.pushManager.getSubscription() : null);
      } catch {
        setMine(null);
      }
    }
  }, [supported]);

  useEffect(() => {
    load();
  }, [load]);

  const post = async (u, body) => fetchJson(u, { method: "POST", body: body || {} });

  const syncGoogleNow = async () => {
    if (syncBusy) return;
    setSyncBusy(true);
    setSyncResult("");
    try {
      const res = await fetchJson("/google/sync", { method: "POST" });
      setSyncResult(summarizeGoogleSync(res));
      await load();
    } catch (e) {
      setSyncResult(`Sync failed: ${e.message || e}`);
    } finally {
      setSyncBusy(false);
    }
  };

  const turnOn = async () => {
    setMsg("");
    try {
      if (!window.isSecureContext)
        throw new Error("alerts need the secure address (https://...ts.net)");
      if (!ps || !ps.public_key)
        throw new Error("the server cannot send alerts yet (pywebpush not installed)");
      const perm = await Notification.requestPermission();
      if (perm !== "granted")
        throw new Error("notifications are blocked for this site in the browser settings");
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: b64ToBytes(ps.public_key),
      });
      await post("/push/subscribe", {
        subscription: sub.toJSON(),
        label: /Android/i.test(navigator.userAgent) ? "Android phone" : "browser",
      });
      setMsg("Alerts are on for this device.");
    } catch (e) {
      setMsg("Could not turn alerts on: " + e.message);
    }
    load();
  };

  const turnOff = async () => {
    try {
      if (mine) {
        await post("/push/unsubscribe", { endpoint: mine.endpoint });
        await mine.unsubscribe();
      }
      setMsg("Alerts are off for this device.");
    } catch (e) {
      setMsg("Could not turn alerts off: " + e.message);
    }
    load();
  };

  const test = async () => {
    try {
      const r = await post("/push/test");
      setMsg(
        r.sent
          ? `Test sent to ${r.sent} device${r.sent > 1 ? "s" : ""}.`
          : "No device is subscribed yet."
      );
    } catch (e) {
      setMsg("Test failed: " + e.message);
    }
  };

  const lr = g && g.last_run;
  const src = (k, label) => {
    const v = lr && lr[k];
    if (!v) return null;
    const txt = v.error
      ? "failed: " + v.error
      : k === "calendar"
        ? `${v.events} events`
        : k === "gmail"
          ? `${v.listed} listed, ${v.new} new`
          : k === "drive"
            ? `${v.files} files, ${v.written} updated`
            : k === "extract"
              ? `${v.read} read, ${v.skipped} skipped`
              : "ok";
    return (
      <div className="conn-kv" key={k}>
        <span className="k">{label}</span>
        <span>{txt}</span>
      </div>
    );
  };

  return (
    <div style={{ flex: 1, overflow: "auto", padding: "20px 24px" }}>
      <div className="conn-grid">
        <div className="card">
          <div className="sec-h">
            <span className="t">Google</span>
            <Stamp at={at} />
          </div>
          {g === null ? (
            <div className="mini">Checking…</div>
          ) : g === false ? (
            <div className="mini">Could not reach the brain.</div>
          ) : (
            <>
              <div className="conn-kv">
                <span className="k">Status</span>
                <span style={{ color: g.connected ? "var(--accent)" : "var(--amber)" }}>
                  {g.connected ? "connected" : "not connected"}
                </span>
              </div>
              {advanced && g.account && (
                <div className="conn-kv">
                  <span className="k">Account</span>
                  <span>{g.account}</span>
                </div>
              )}
              {lr && (
                <div className="conn-kv">
                  <span className="k">Last sync</span>
                  <span>{agoText(Date.parse(lr.at))}</span>
                </div>
              )}
              {src("calendar", "Calendar")}
              {src("gmail", "Gmail")}
              {src("drive", "Drive")}
              {advanced && src("extract", "Read by model")}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
                <button
                  type="button"
                  className="dp-btn go"
                  disabled={syncBusy || !g.connected}
                  onClick={syncGoogleNow}
                >
                  {syncBusy ? "Syncing Google…" : "Sync now"}
                </button>
              </div>
              {syncResult && (
                <div
                  className="mini"
                  role="status"
                  aria-live="polite"
                  style={{ marginTop: 8, color: "var(--ink)" }}
                >
                  {syncResult}
                </div>
              )}
              {!g.connected && (
                <div className="mini" style={{ marginTop: 8 }}>
                  {g.error ? g.error + ". " : ""}Run wijerco-google-connect.bat on wijerco to sign
                  in again.
                </div>
              )}
            </>
          )}
        </div>
        <div className="card">
          <div className="sec-h">
            <span className="t">Phone alerts</span>
            <Stamp at={at} />
          </div>
          <div className="mini" style={{ marginBottom: 8 }}>
            For approvals waiting, anything that fails, commitments due today, and the weekly report
            on Monday morning. Telegram alerts carry on as well.
          </div>
          {!supported ? (
            <div className="mini">This browser cannot receive alerts.</div>
          ) : ps === null ? (
            <div className="mini">Checking…</div>
          ) : (
            <>
              <div className="conn-kv">
                <span className="k">This device</span>
                <span style={{ color: mine ? "var(--accent)" : "var(--muted)" }}>
                  {mine ? "on" : "off"}
                </span>
              </div>
              {ps && (
                <div className="conn-kv">
                  <span className="k">Devices with alerts</span>
                  <span>{ps.devices}</span>
                </div>
              )}
              {ps && !ps.library && (
                <div className="mini" style={{ marginTop: 6, color: "var(--amber)" }}>
                  The server cannot send alerts yet: pywebpush is not installed on wijerco.
                </div>
              )}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
                {!mine ? (
                  <button type="button" className="dp-btn go" onClick={turnOn}>
                    Turn on alerts on this device
                  </button>
                ) : (
                  <button type="button" className="dp-btn" onClick={turnOff}>
                    Turn off on this device
                  </button>
                )}
                {ps && ps.devices > 0 && (
                  <button type="button" className="dp-btn" onClick={test}>
                    Send a test
                  </button>
                )}
              </div>
            </>
          )}
          {msg && (
            <div className="mini" role="status" aria-live="polite" style={{ marginTop: 8 }}>
              {msg}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
