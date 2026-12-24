import React, { useCallback, useEffect, useState } from "react";
import { API, assistantName } from "../../api.js";
import {
  Avatar,
  DEPT_EMOJI,
  fmtCost,
  fmtDate,
  fmtMs,
  PROVIDER_COLORS,
} from "../../components/Shared.jsx";
import { useAdvanced } from "../../context.jsx";

export function SessionSidebar({ currentId, onSelect, onNew, tick }) {
  const [sessions, setSessions] = useState([]);
  const load = useCallback(() => {
    window
      .fetch(`${API}/sessions`)
      .then((r) => r.json())
      .then((d) =>
        setSessions(Array.isArray(d) ? d : d && Array.isArray(d.items) ? d.items : [])
      )
      .catch(() => {});
  }, []);
  useEffect(() => {
    load();
  }, [tick, load]);

  const del = (id, e) => {
    e.stopPropagation();
    window.fetch(`${API}/sessions/${id}`, { method: "DELETE" }).then(load);
    if (id === currentId) onNew();
  };

  return (
    <div
      style={{
        width: 220,
        minWidth: 220,
        background: "var(--bg2)",
        borderRight: "1px solid var(--border)",
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
      }}
    >
      <div
        style={{
          padding: "12px 10px",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <span style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)", letterSpacing: 1 }}>
          CONVERSATIONS
        </span>
        <button
          type="button"
          onClick={onNew}
          style={{
            background: "var(--accent)",
            border: "none",
            color: "#03140f",
            fontWeight: 700,
            borderRadius: 6,
            padding: "3px 10px",
            fontSize: 12,
            cursor: "pointer",
          }}
        >
          + New
        </button>
      </div>
      <div style={{ overflowY: "auto", flex: 1 }}>
        {sessions.length === 0 && (
          <div style={{ padding: 20, fontSize: 12, color: "var(--muted)", textAlign: "center" }}>
            No conversations yet
          </div>
        )}
        {sessions.map((s) => (
          <div
            key={s.id}
            role="button"
            tabIndex={0}
            className={`session-item${s.id === currentId ? " active" : ""}`}
            onClick={() => onSelect(s.id)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(s.id);
              }
            }}
          >
            <div
              style={{
                fontSize: 12,
                fontWeight: 500,
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {s.title}
            </div>
            <div
              style={{
                fontSize: 10,
                color: "var(--muted)",
                marginTop: 3,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <span>{fmtDate(s.updated_at)}</span>
              <button
                type="button"
                aria-label={`Delete conversation ${s.title || s.id}`}
                onClick={(e) => del(s.id, e)}
                style={{
                  background: "none",
                  border: "none",
                  color: "var(--muted)",
                  cursor: "pointer",
                  fontSize: 11,
                  padding: 0,
                  lineHeight: 1,
                }}
              >
                ✕
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Bubble({ msg }) {
  const isUser = msg.role === "user";
  const advanced = useAdvanced();
  const pColor = PROVIDER_COLORS[msg.provider] || "#aaa";
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: isUser ? "flex-end" : "flex-start",
        marginBottom: 18,
      }}
    >
      {!isUser && advanced && (
        <div
          style={{
            display: "flex",
            gap: 7,
            marginBottom: 6,
            alignItems: "center",
            flexWrap: "wrap",
          }}
        >
          {msg.dept && <span>{DEPT_EMOJI[msg.dept] || "🤖"}</span>}
          {msg.provider && (
            <span
              className="pill"
              style={{
                background: pColor + "22",
                color: pColor,
                border: `1px solid ${pColor}44`,
              }}
            >
              {msg.modelLabel || msg.provider}
            </span>
          )}
          {msg.cost_usd > 0 && (
            <span
              className="pill"
              style={{
                background: "rgba(31,122,82,.12)",
                color: "var(--green)",
                border: "1px solid rgba(31,122,82,.28)",
              }}
            >
              {fmtCost(msg.cost_usd)}
            </span>
          )}
          {msg.latency_ms > 0 && (
            <span style={{ fontSize: 10, color: "var(--muted)" }}>{fmtMs(msg.latency_ms)}</span>
          )}
          {msg.memory && (
            <span
              className="pill"
              style={{
                background: "#7c3aed14",
                color: "#7c3aed",
                border: "1px solid #7c3aed33",
              }}
            >
              🧠 memory
            </span>
          )}
        </div>
      )}
      {!isUser && msg.tools && msg.tools.length > 0 && (
        <div style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
          {msg.tools.map((t, i) => (
            <span
              key={i}
              className="pill"
              style={{
                background: "#0284c714",
                color: "#38bdf8",
                border: "1px solid #0284c733",
              }}
            >
              {t.status === "running"
                ? "⚙ running"
                : t.status === "done"
                  ? "✓ ran"
                  : "✕ failed"}{" "}
              · {t.name}
            </span>
          ))}
        </div>
      )}
      <div
        style={{
          maxWidth: "80%",
          padding: "11px 15px",
          fontSize: 14,
          lineHeight: 1.65,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
          borderRadius: isUser ? "16px 16px 4px 16px" : "16px 16px 16px 4px",
          background: isUser ? "var(--pine)" : msg.error ? "rgba(255,107,114,.12)" : "var(--bg2)",
          color: isUser ? "#f3f7f4" : msg.error ? "var(--coral)" : "var(--text)",
          border: isUser
            ? "none"
            : msg.error
              ? "1px solid rgba(255,107,114,.4)"
              : "1px solid var(--line)",
          boxShadow: isUser ? "0 4px 14px rgba(20,35,31,.22)" : "var(--shadow-sm)",
        }}
      >
        {msg.content}
        {msg.streaming && <span className="typing-cursor" />}
      </div>
    </div>
  );
}

export function WijercoGallery({ roster, dept, onDept, onAgent, onBack }) {
  if (!roster) return <div style={{ padding: 40, color: "var(--muted)" }}>Loading team…</div>;

  if (!dept) {
    return (
      <div style={{ flex: 1, overflowY: "auto", padding: "28px 32px" }}>
        <div style={{ maxWidth: 1000, margin: "0 auto" }}>
          <h2 style={{ fontSize: 22, fontWeight: 700, marginBottom: 4 }}>Your WijerCo team</h2>
          <div style={{ fontSize: 13, color: "var(--muted)", marginBottom: 24 }}>
            Pick a department, then choose who to work with.
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill,minmax(260px,1fr))",
              gap: 16,
            }}
          >
            {(roster.departments || []).map((d) => (
              <div
                key={d.key}
                role="button"
                tabIndex={0}
                onClick={() => onDept(d)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onDept(d);
                  }
                }}
                style={{
                  background: "var(--bg2)",
                  border: "1px solid var(--border)",
                  borderRadius: 16,
                  padding: 20,
                  cursor: "pointer",
                  boxShadow: "var(--shadow-sm)",
                  transition: "transform .15s, border-color .15s, box-shadow .15s",
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.borderColor = d.color;
                  e.currentTarget.style.transform = "translateY(-3px)";
                  e.currentTarget.style.boxShadow = "var(--shadow-md)";
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.borderColor = "var(--border)";
                  e.currentTarget.style.transform = "none";
                  e.currentTarget.style.boxShadow = "var(--shadow-sm)";
                }}
              >
                <div
                  style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10 }}
                >
                  <div
                    style={{
                      width: 40,
                      height: 40,
                      borderRadius: 10,
                      background: d.color + "22",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      fontSize: 20,
                    }}
                  >
                    {d.emoji}
                  </div>
                  <div>
                    <div style={{ fontSize: 15, fontWeight: 700 }}>{d.label}</div>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>
                      {d.count} {d.count === 1 ? "agent" : "agents"}
                    </div>
                  </div>
                </div>
                <div
                  style={{
                    fontSize: 13,
                    color: "var(--muted)",
                    lineHeight: 1.5,
                    marginBottom: 12,
                  }}
                >
                  {d.blurb}
                </div>
                <div style={{ display: "flex" }}>
                  {(d.agents || []).slice(0, 6).map((a, i) => (
                    <div key={a.slug} style={{ marginLeft: i ? -8 : 0 }}>
                      <Avatar agent={a} size={30} />
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "24px 32px" }}>
      <div style={{ maxWidth: 1000, margin: "0 auto" }}>
        <button
          type="button"
          onClick={onBack}
          style={{
            background: "none",
            border: "none",
            color: "var(--muted)",
            cursor: "pointer",
            fontSize: 13,
            marginBottom: 12,
          }}
        >
          ← All departments
        </button>
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 6 }}>
          <span style={{ fontSize: 24 }}>{dept.emoji}</span>
          <h2 style={{ fontSize: 22, fontWeight: 700 }}>{dept.label}</h2>
        </div>
        <div style={{ fontSize: 13, color: "var(--muted)", marginBottom: 22 }}>{dept.blurb}</div>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill,minmax(280px,1fr))",
            gap: 16,
          }}
        >
          {(dept.agents || []).map((a) => (
            <div
              key={a.slug}
              role="button"
              tabIndex={0}
              onClick={() => onAgent(a)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onAgent(a);
                }
              }}
              style={{
                background: "var(--bg2)",
                border: "1px solid var(--border)",
                borderRadius: 16,
                padding: 20,
                cursor: "pointer",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                textAlign: "center",
                boxShadow: "var(--shadow-sm)",
                transition: "transform .15s, border-color .15s, box-shadow .15s",
              }}
              onMouseEnter={(e) => {
                e.currentTarget.style.borderColor = a.color;
                e.currentTarget.style.transform = "translateY(-3px)";
                e.currentTarget.style.boxShadow = "var(--shadow-md)";
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.borderColor = "var(--border)";
                e.currentTarget.style.transform = "none";
                e.currentTarget.style.boxShadow = "var(--shadow-sm)";
              }}
            >
              <Avatar agent={a} size={72} />
              <div
                style={{
                  fontSize: 11,
                  color: a.color,
                  marginTop: 12,
                  fontWeight: 600,
                  letterSpacing: 0.5,
                }}
              >
                {a.role.toUpperCase()}
              </div>
              <div style={{ fontSize: 18, fontWeight: 700, marginTop: 2 }}>{a.name}</div>
              <div
                style={{
                  fontSize: 13,
                  color: "var(--muted)",
                  lineHeight: 1.5,
                  marginTop: 8,
                }}
              >
                {a.blurb}
              </div>
              <span
                style={{
                  marginTop: 14,
                  background: a.color,
                  color: "#fff",
                  borderRadius: 10,
                  padding: "7px 18px",
                  fontSize: 13,
                  fontWeight: 600,
                }}
              >
                Work with {a.name}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const QUICK = [
  "What are the latest trends in Australian higher education?",
  "Draft a proposal for a micro-credential in data literacy.",
  "What's the most cost-effective LinkedIn strategy for WijerCo?",
  "Summarise the key TEQSA compliance requirements for 2026.",
];

export function ChatView({
  isPhone,
  advanced,
  setShowSidebar,
  routeMode,
  setRouteMode,
  pinnedModel,
  setPinnedModel,
  models,
  useTools,
  setUseTools,
  newSession,
  roster,
  wjDept,
  setWjDept,
  wjAgent,
  setWjAgent,
  onSelectAgent,
  messages,
  bottomRef,
  chatError,
  setChatError,
  input,
  setInput,
  streaming,
  send,
  stop,
  attached,
  clearAttached,
  uploadMode,
  setUploadMode,
  uploading,
  fileRef,
  onPickFile,
  handleUpload,
  improving,
  handleImprove,
  voiceProps,
}) {
  const avail = Object.entries(models || {}).filter(([, v]) => v && v.available);
  const {
    recording,
    voiceState,
    speaking,
    thinking,
    partial,
    voiceErr,
    handsFree,
    wakeWord,
    asleep,
    speakReplies,
    setSpeakReplies,
    startVoice,
    toggleHandsFree,
    toggleWakeWord,
    shutUp,
  } = voiceProps;

  return (
    <>
      <div
        className="chat-toolbar"
        style={{
          background: "var(--bg2)",
          borderBottom: "1px solid var(--border)",
          padding: "8px 16px",
          display: "flex",
          gap: 10,
          alignItems: "center",
          flexShrink: 0,
          flexWrap: "wrap",
        }}
      >
        {isPhone && (
          <button
            type="button"
            className="dp-btn"
            onClick={() => setShowSidebar((v) => !v)}
            title="Conversations"
          >
            ☰
          </button>
        )}
        <div
          style={{
            display: "flex",
            gap: 2,
            background: "var(--bg3)",
            border: "1px solid var(--border)",
            borderRadius: 9,
            padding: 3,
          }}
        >
          {[
            ["auto", "🔀 Auto"],
            ["rag", "🔍 RAG only"],
            ["wijerco", "🏢 WijerCo"],
          ].map(([v, l]) => (
            <button
              key={v}
              type="button"
              onClick={() => {
                setRouteMode(v);
                if (v !== "wijerco") {
                  setWjAgent(null);
                  setWjDept(null);
                }
              }}
              style={{
                padding: "4px 11px",
                borderRadius: 6,
                border: "none",
                cursor: "pointer",
                fontSize: 12,
                fontWeight: 600,
                background: routeMode === v ? "var(--pine)" : "transparent",
                color: routeMode === v ? "#fff" : "var(--muted)",
                boxShadow: routeMode === v ? "0 1px 3px rgba(31,77,63,.4)" : "none",
                transition: "all .15s",
              }}
            >
              {l}
            </button>
          ))}
        </div>
        {advanced && (
          <select
            className="chat-desktop-only"
            value={pinnedModel}
            onChange={(e) => setPinnedModel(e.target.value)}
            aria-label="Pin model"
            style={{
              background: "var(--bg3)",
              border: "1px solid var(--border)",
              color: "var(--text)",
              borderRadius: 8,
              padding: "4px 10px",
              fontSize: 12,
              cursor: "pointer",
            }}
          >
            <option value="">🤖 Auto model</option>
            {avail.map(([key, spec]) => (
              <option key={key} value={key}>
                {spec.label}
              </option>
            ))}
          </select>
        )}
        <button
          type="button"
          className="chat-desktop-only"
          onClick={() => setUseTools((v) => !v)}
          title="Let agents run Command Centre actions and n8n workflows"
          style={{
            background: useTools ? "var(--gold-tint)" : "var(--bg3)",
            border: "1px solid " + (useTools ? "rgba(244,178,63,.4)" : "var(--border)"),
            color: useTools ? "var(--gold-soft)" : "var(--muted)",
            borderRadius: 8,
            padding: "4px 11px",
            fontSize: 12,
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          🔧 Actions {useTools ? "on" : "off"}
        </button>
        <div style={{ flex: 1 }} />
        <button
          type="button"
          onClick={newSession}
          style={{
            background: "none",
            border: "1px solid var(--border)",
            color: "var(--muted)",
            borderRadius: 8,
            padding: "4px 12px",
            cursor: "pointer",
            fontSize: 12,
          }}
        >
          + New chat
        </button>
      </div>

      {routeMode === "wijerco" && !wjAgent && (
        <WijercoGallery
          roster={roster}
          dept={wjDept}
          onDept={setWjDept}
          onAgent={onSelectAgent}
          onBack={() => setWjDept(null)}
        />
      )}

      {(routeMode !== "wijerco" || wjAgent) && (
        <>
          {wjAgent && (
            <div
              style={{
                background: "var(--bg2)",
                borderBottom: "1px solid var(--border)",
                padding: "8px 16px",
                display: "flex",
                alignItems: "center",
                gap: 10,
                flexShrink: 0,
              }}
            >
              <button
                type="button"
                onClick={() => setWjAgent(null)}
                style={{
                  background: "none",
                  border: "none",
                  color: "var(--muted)",
                  cursor: "pointer",
                  fontSize: 13,
                }}
              >
                ← Team
              </button>
              <Avatar agent={wjAgent} size={28} />
              <div>
                <span style={{ fontWeight: 700, fontSize: 14 }}>{wjAgent.name}</span>
                <span style={{ fontSize: 12, color: "var(--muted)", marginLeft: 8 }}>
                  {wjAgent.role}
                </span>
              </div>
            </div>
          )}

          {chatError && (
            <div
              role="alert"
              style={{
                margin: "10px 24px 0",
                padding: "10px 14px",
                borderRadius: 10,
                background: "rgba(255,107,114,.14)",
                border: "1px solid rgba(255,107,114,.4)",
                color: "var(--coral)",
                fontSize: 13,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 12,
              }}
            >
              <span>{chatError}</span>
              <button
                type="button"
                className="dp-btn warn"
                onClick={() => setChatError("")}
              >
                Dismiss
              </button>
            </div>
          )}

          <div
            style={{ flex: 1, overflowY: "auto", padding: "20px 24px" }}
            aria-live="polite"
            aria-relevant="additions text"
          >
            {messages.length === 0 && wjAgent && (
              <div style={{ textAlign: "center", marginTop: 50 }}>
                <div style={{ display: "flex", justifyContent: "center", marginBottom: 14 }}>
                  <Avatar agent={wjAgent} size={80} />
                </div>
                <div style={{ fontSize: 22, fontWeight: 700 }}>{wjAgent.name}</div>
                <div
                  style={{
                    fontSize: 12,
                    color: wjAgent.color,
                    fontWeight: 600,
                    letterSpacing: 0.5,
                    marginTop: 2,
                  }}
                >
                  {wjAgent.role.toUpperCase()}
                </div>
                <div
                  style={{
                    fontSize: 13,
                    color: "var(--muted)",
                    marginTop: 10,
                    maxWidth: 440,
                    marginInline: "auto",
                    lineHeight: 1.5,
                  }}
                >
                  {wjAgent.blurb} Ask {wjAgent.name} anything below.
                </div>
              </div>
            )}
            {messages.length === 0 && !wjAgent && (
              <div style={{ textAlign: "center", marginTop: 64 }}>
                <div
                  style={{
                    width: 64,
                    height: 64,
                    borderRadius: 16,
                    margin: "0 auto 20px",
                    background: "linear-gradient(135deg,var(--pine),var(--pine-deep))",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    boxShadow: "0 10px 26px rgba(20,35,31,.22)",
                    border: "1px solid rgba(255,255,255,.12)",
                  }}
                >
                  <span
                    className="serif"
                    style={{ fontSize: 30, fontWeight: 600, color: "var(--gold-soft)", lineHeight: 1 }}
                  >
                    W
                  </span>
                </div>
                <div
                  className="serif"
                  style={{ fontSize: 27, fontWeight: 500, marginBottom: 9, color: "var(--ink)" }}
                >
                  How can the team help today?
                </div>
                <div
                  style={{
                    fontSize: 13.5,
                    color: "var(--muted)",
                    marginBottom: 28,
                    maxWidth: "46ch",
                    marginInline: "auto",
                  }}
                >
                  Multi-model routing, your evidence base, and the WijerCo agent team, in one
                  place.
                </div>
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: 9,
                    justifyContent: "center",
                    maxWidth: 640,
                    margin: "0 auto",
                  }}
                >
                  {QUICK.map((p, i) => (
                    <button
                      key={i}
                      type="button"
                      onClick={() => setInput(p)}
                      onMouseEnter={(e) => {
                        e.currentTarget.style.borderColor = "var(--pine)";
                        e.currentTarget.style.transform = "translateY(-1px)";
                      }}
                      onMouseLeave={(e) => {
                        e.currentTarget.style.borderColor = "transparent";
                        e.currentTarget.style.transform = "none";
                      }}
                      style={{
                        padding: "9px 15px",
                        background: "var(--pine-tint)",
                        border: "1px solid transparent",
                        borderRadius: 999,
                        color: "var(--pine)",
                        cursor: "pointer",
                        fontSize: 13,
                        fontWeight: 500,
                        textAlign: "left",
                        transition: "border-color .16s, transform .12s",
                      }}
                    >
                      {p}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages
              .filter((m) => m.role !== "system")
              .map((m) => (
                <Bubble key={m.id} msg={m} />
              ))}
            <div ref={bottomRef} />
          </div>

          <div
            className="chat-composer"
            style={{
              background: "var(--bg2)",
              borderTop: "1px solid var(--border)",
              padding: "12px 16px",
              flexShrink: 0,
              boxShadow: "0 -2px 14px rgba(16,24,40,.05)",
            }}
          >
            {attached.length > 0 && (
              <div
                style={{
                  maxWidth: 900,
                  margin: "0 auto 8px",
                  display: "flex",
                  gap: 8,
                  flexWrap: "wrap",
                  alignItems: "center",
                }}
              >
                {attached.map((n, i) => (
                  <span
                    key={i}
                    className="pill"
                    style={{
                      background: "var(--pine-tint)",
                      color: "var(--pine)",
                      border: "1px solid rgba(52,224,200,.35)",
                    }}
                  >
                    📎 {n}
                  </span>
                ))}
                <button
                  type="button"
                  onClick={clearAttached}
                  style={{
                    background: "none",
                    border: "none",
                    color: "var(--muted)",
                    cursor: "pointer",
                    fontSize: 11,
                  }}
                >
                  clear
                </button>
              </div>
            )}
            {(speaking || thinking) && !voiceErr && (
              <div
                role="status"
                aria-live="polite"
                style={{
                  maxWidth: 900,
                  margin: "0 auto 8px",
                  padding: "7px 12px",
                  borderRadius: 9,
                  fontSize: 12.5,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  background: "var(--pine-tint)",
                  border: "1px solid rgba(52,224,200,.35)",
                  color: "var(--pine)",
                }}
              >
                <span>
                  {thinking
                    ? "◍ working on that…"
                    : "🔊 replying — microphone paused so it does not hear itself"}
                </span>
                {speaking && (
                  <button
                    type="button"
                    onClick={shutUp}
                    style={{
                      fontSize: 11,
                      padding: "2px 8px",
                      borderRadius: 6,
                      cursor: "pointer",
                      background: "var(--surface)",
                      border: "1px solid rgba(52,224,200,.35)",
                      color: "var(--pine)",
                    }}
                  >
                    Stop (Esc)
                  </button>
                )}
              </div>
            )}
            {(partial || voiceErr) && (
              <div
                role="status"
                aria-live="polite"
                style={{
                  maxWidth: 900,
                  margin: "0 auto 8px",
                  padding: "7px 12px",
                  borderRadius: 9,
                  fontSize: 12.5,
                  background: voiceErr ? "rgba(255,107,114,.14)" : "var(--gold-tint)",
                  border:
                    "1px solid " +
                    (voiceErr ? "rgba(255,107,114,.38)" : "rgba(244,178,63,.35)"),
                  color: voiceErr ? "var(--coral)" : "var(--gold-soft)",
                }}
              >
                {voiceErr ? (
                  <>
                    <b>Voice</b> · {voiceErr}
                  </>
                ) : (
                  <>
                    <span style={{ opacity: 0.7 }}>hearing…</span> {partial}
                  </>
                )}
              </div>
            )}
            <div
              style={{
                display: "flex",
                gap: 10,
                alignItems: "flex-end",
                maxWidth: 900,
                margin: "0 auto",
              }}
            >
              <div style={{ display: "flex", flexDirection: "column", gap: 4, alignItems: "center" }}>
                <input
                  ref={fileRef}
                  type="file"
                  onChange={handleUpload}
                  style={{ display: "none" }}
                  accept=".pdf,.docx,.txt,.md,.csv,.json"
                />
                <button
                  type="button"
                  onClick={onPickFile}
                  disabled={uploading}
                  title="Upload a file"
                  aria-label="Upload a file"
                  style={{
                    padding: "10px 12px",
                    background: "var(--bg3)",
                    border: "1px solid var(--border)",
                    borderRadius: 10,
                    color: "var(--text)",
                    cursor: "pointer",
                    fontSize: 16,
                    lineHeight: 1,
                  }}
                >
                  {uploading ? "…" : "📎"}
                </button>
                <select
                  className="chat-desktop-only"
                  value={uploadMode}
                  onChange={(e) => setUploadMode(e.target.value)}
                  title="Where uploads go"
                  aria-label="Upload destination"
                  style={{
                    background: "var(--bg3)",
                    border: "1px solid var(--border)",
                    color: "var(--muted)",
                    borderRadius: 6,
                    fontSize: 10,
                    padding: "1px 2px",
                    cursor: "pointer",
                  }}
                >
                  <option value="chat">this chat</option>
                  <option value="kb">to KB</option>
                </select>
              </div>

              <div
                className="chat-desktop-only"
                style={{ display: "flex", flexDirection: "column", gap: 4, alignItems: "center" }}
              >
                <button
                  type="button"
                  onClick={startVoice}
                  title={recording ? "Stop dictation" : "Dictate — speech is transcribed into the box"}
                  aria-label={recording ? "Stop voice capture" : "Start voice capture"}
                  style={{
                    padding: "10px 12px",
                    background: recording
                      ? voiceState === "speaking"
                        ? "var(--red)"
                        : "var(--gold-tint)"
                      : "var(--bg3)",
                    border:
                      "1px solid " +
                      (recording
                        ? voiceState === "speaking"
                          ? "var(--red)"
                          : "rgba(244,178,63,.45)"
                        : "var(--border)"),
                    borderRadius: 10,
                    color: recording && voiceState === "speaking" ? "#fff" : "var(--text)",
                    cursor: "pointer",
                    fontSize: 16,
                    lineHeight: 1,
                    transition: "all .15s",
                  }}
                >
                  {voiceState === "connecting" || voiceState === "reconnecting"
                    ? "…"
                    : recording
                      ? "■"
                      : "🎙"}
                </button>
                <span
                  className="chat-desktop-only"
                  style={{ fontSize: 9, color: "var(--muted)", letterSpacing: ".04em" }}
                >
                  {voiceState === "reconnecting"
                    ? "reconnecting"
                    : thinking
                      ? "thinking"
                      : speaking
                        ? "replying"
                        : voiceState === "speaking"
                          ? "speech"
                          : voiceState === "listening"
                            ? "listening"
                            : "voice"}
                </span>
                <button
                  type="button"
                  className="chat-desktop-only"
                  onClick={toggleHandsFree}
                  title={
                    handsFree
                      ? "Hands-free on — each utterance is answered automatically"
                      : "Hands-free off — dictation only, you press Send"
                  }
                  style={{
                    fontSize: 9,
                    padding: "2px 5px",
                    borderRadius: 5,
                    cursor: "pointer",
                    background: handsFree ? "var(--gold-tint)" : "var(--bg3)",
                    border:
                      "1px solid " +
                      (handsFree ? "rgba(244,178,63,.45)" : "var(--border)"),
                    color: handsFree ? "var(--gold-soft)" : "var(--muted)",
                    letterSpacing: ".04em",
                  }}
                >
                  {handsFree ? "hands-free" : "dictate"}
                </button>
                <button
                  type="button"
                  className="chat-desktop-only"
                  onClick={toggleWakeWord}
                  title={
                    wakeWord
                      ? `Wake word on — say "hey ${assistantName}" to address it; everything else is ignored`
                      : "Wake word off — every utterance is heard"
                  }
                  style={{
                    fontSize: 9,
                    padding: "2px 5px",
                    borderRadius: 5,
                    cursor: "pointer",
                    background: wakeWord ? "var(--pine-tint)" : "var(--bg3)",
                    border:
                      "1px solid " +
                      (wakeWord ? "rgba(52,224,200,.35)" : "var(--border)"),
                    color: wakeWord ? "var(--pine)" : "var(--muted)",
                    letterSpacing: ".04em",
                  }}
                >
                  {wakeWord ? (asleep ? "💤 waiting" : "👂 awake") : "wake off"}
                </button>
                <button
                  type="button"
                  className="chat-desktop-only"
                  onClick={() => {
                    if (speaking) shutUp();
                    setSpeakReplies((v) => !v);
                  }}
                  title={speakReplies ? "Spoken replies on (Esc interrupts)" : "Spoken replies off"}
                  style={{
                    fontSize: 9,
                    padding: "2px 5px",
                    borderRadius: 5,
                    cursor: "pointer",
                    background: "var(--bg3)",
                    border: "1px solid var(--border)",
                    color: speakReplies ? "var(--text)" : "var(--muted)",
                    letterSpacing: ".04em",
                  }}
                >
                  {speakReplies ? "🔊 on" : "🔇 off"}
                </button>
              </div>

              <textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    send();
                  }
                }}
                placeholder="Ask anything… (Enter to send, Shift+Enter for newline)"
                aria-label="Message input"
                rows={3}
                style={{
                  flex: 1,
                  background: "var(--bg3)",
                  border: "1px solid var(--border)",
                  borderRadius: 12,
                  padding: "10px 14px",
                  color: "var(--text)",
                  resize: "none",
                  fontSize: 14,
                  lineHeight: 1.5,
                  transition: "border-color .15s",
                }}
              />
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <button
                  type="button"
                  className="chat-desktop-only"
                  onClick={handleImprove}
                  disabled={!input.trim() || improving}
                  title="Improve this prompt"
                  style={{
                    padding: "8px 12px",
                    background: input.trim() ? "var(--gold-tint)" : "var(--bg3)",
                    border:
                      "1px solid " +
                      (input.trim() ? "rgba(244,178,63,.45)" : "var(--border)"),
                    borderRadius: 10,
                    color: input.trim() ? "var(--gold-soft)" : "var(--muted)",
                    cursor: input.trim() ? "pointer" : "default",
                    fontWeight: 600,
                    fontSize: 13,
                  }}
                >
                  {improving ? "…" : "✨ Improve"}
                </button>
                {streaming ? (
                  <button
                    type="button"
                    onClick={stop}
                    style={{
                      padding: "10px 20px",
                      background: "var(--red)",
                      border: "none",
                      borderRadius: 10,
                      color: "#fff",
                      cursor: "pointer",
                      fontWeight: 700,
                      fontSize: 14,
                    }}
                  >
                    ■ Stop
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={send}
                    disabled={!input.trim()}
                    style={{
                      padding: "10px 20px",
                      background: input.trim() ? "var(--accent)" : "var(--bg3)",
                      border: "1px solid var(--border)",
                      borderRadius: 10,
                      color: input.trim() ? "#03140f" : "var(--muted)",
                      cursor: input.trim() ? "pointer" : "default",
                      fontWeight: 700,
                      fontSize: 14,
                      transition: "all .15s",
                    }}
                  >
                    Send ↑
                  </button>
                )}
              </div>
            </div>
            <div
              className="chat-desktop-only"
              style={{ textAlign: "center", marginTop: 6, fontSize: 10, color: "var(--muted)" }}
            >
              {routeMode === "auto"
                ? "🔀 Auto-routing · "
                : routeMode === "rag"
                  ? "🔍 RAG-only · "
                  : "🏢 WijerCo · "}
              {pinnedModel
                ? `📌 ${models?.[pinnedModel]?.label || pinnedModel}`
                : "🤖 Optimal model auto-selected"}
              {" · Conversations saved automatically"}
              {handsFree ? " · 🔁 hands-free: speak and it answers" : ""}
            </div>
          </div>
        </>
      )}
    </>
  );
}
