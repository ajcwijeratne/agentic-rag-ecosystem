import React, { useEffect, useState } from "react";
import { getApiKey } from "../api.js";
import { useAuth } from "../context.jsx";

export function AuthModal() {
  const { authOpen, authAlert, role, hasKey, closeAuth, saveKey, signOut } = useAuth();
  const [keyInput, setKeyInput] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (authOpen) {
      setKeyInput(getApiKey());
      setShowKey(false);
    }
  }, [authOpen]);

  useEffect(() => {
    if (!authOpen) return undefined;
    const onKey = (e) => {
      if (e.key === "Escape") closeAuth();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [authOpen, closeAuth]);

  if (!authOpen) return null;

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await saveKey(keyInput);
    } finally {
      setBusy(false);
    }
  };

  const handleSignOut = async () => {
    setBusy(true);
    try {
      await signOut();
      setKeyInput("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="modal-bg"
      onClick={closeAuth}
      role="dialog"
      aria-modal="true"
      aria-labelledby="cc-auth-title"
    >
      <div className="auth-modal" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 id="cc-auth-title">Operator &amp; Admin Access</h2>
          <button
            className="icon-btn"
            onClick={closeAuth}
            aria-label="Close authentication modal"
          >
            ✕
          </button>
        </div>

        <p className="auth-sub">
          Current role: <strong style={{ color: "var(--gold-soft)", textTransform: "uppercase" }}>{role}</strong>
          {hasKey ? " (API key stored in this browser)" : " (no API key stored on this device)"}.
          {" "}Enter your <code>API_KEY</code> (operator) or <code>ADMIN_API_KEY</code> (admin) to
          authenticate over Tailscale or rotate keys.
        </p>

        {authAlert && (
          <div className="auth-alert" role="alert">
            {authAlert}
          </div>
        )}

        <form onSubmit={submit}>
          <div className="auth-field">
            <label htmlFor="cc-api-key-input">X-API-Key</label>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                id="cc-api-key-input"
                className="auth-input"
                type={showKey ? "text" : "password"}
                value={keyInput}
                onChange={(e) => setKeyInput(e.target.value)}
                placeholder="Paste operator or admin API key…"
                autoComplete="off"
                autoFocus
              />
              <button
                type="button"
                className="dp-btn"
                onClick={() => setShowKey((s) => !s)}
                aria-label={showKey ? "Hide API key" : "Show API key"}
              >
                {showKey ? "Hide" : "Show"}
              </button>
            </div>
          </div>

          <div className="auth-actions">
            {hasKey && (
              <button
                type="button"
                className="dp-btn warn"
                disabled={busy}
                onClick={handleSignOut}
              >
                Sign out / clear key
              </button>
            )}
            <button type="button" className="dp-btn" onClick={closeAuth}>
              Cancel
            </button>
            <button type="submit" className="dp-btn go" disabled={busy}>
              {busy ? "Verifying…" : "Save key"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
