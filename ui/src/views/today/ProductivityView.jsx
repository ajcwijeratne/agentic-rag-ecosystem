import React, { useCallback, useEffect, useRef, useState } from "react";
import { API, markSample } from "../../api.js";
import { usePolling } from "../../context.jsx";

const SEED_PROD = {
  tasks: {
    overdue: [{ text: "Send Monash follow-up", src: "2026-06-11", due: "2026-06-13", prio: "High" }],
    today: [{ text: "Draft weekly scorecard", src: "Week 23 - 2026", due: null, prio: "Medium" }],
    priority: [
      { text: "Submit Masters of Education application", src: "05_Growth", due: null, prio: "Highest" },
    ],
    week: [{ text: "1-on-1 prep for staff reviews", src: "Staff", due: "2026-06-18", prio: "" }],
  },
  metrics: [
    { key: "weight", label: "Weight", value: 98, unit: "kg", target: "Target 85kg", st: "st-warn", spark: [101, 100, 99, 98] },
    { key: "protein", label: "Protein (latest)", value: 120, unit: "g", target: "Target 180g", st: "st-mute", spark: [] },
    { key: "workout", label: "Workouts", value: 3, unit: "/7d", target: "Target 6/wk", st: "st-warn", spark: [] },
    { key: "alcfree", label: "Alcohol-free", value: 4, unit: "/7d", target: "Target 4/wk", st: "st-good", spark: [] },
  ],
  okrs: [
    { domain: "Professional", focus: "Establishing the Foundation", status: "Stablising", st: "st-warn", pct: 20, done: 1, total: 5 },
    { domain: "Physical", focus: "Reach 85kg", status: "Active", st: "st-warn", pct: 30, done: 3, total: 10 },
  ],
  projects: [
    { title: "OLA 2.0", status: "in progress", st: "st-warn", next: "Scope the redesign", pct: 40 },
    { title: "MBA ReDesign", status: "not started", st: "st-mute", next: "", pct: 0 },
  ],
  weekly: { title: "Week 23 - 2026", focus: ["Hold the 5pm hard stop 4/5 days"], revenue: null, passive: null, leads: null, energy: null },
  inbox: [{ text: "Idea: andragogy explainer thread", src: "07_Thinking" }],
  counts: { open: 18, surfaced: 6, inbox: 3 },
  vault: "Vault",
  schedule: [
    { time: "8:00", title: "Writing block · LinkedIn", meta: "Deep work · 60 min" },
    { time: "9:30", title: "OES product standup", meta: "15 min · Delivery" },
    { time: "11:00", title: "Partner review · Swinburne Online", meta: "Now · 45 min", now: true },
    { time: "1:00", title: "1:1 · Course coordinator", meta: "Capability · 30 min" },
    { time: "3:30", title: "Academic board prep", meta: "Decision paper · 60 min" },
  ],
  timeTracked: {
    days: [
      { d: "M", deep: 3, meet: 4 },
      { d: "T", deep: 5, meet: 3 },
      { d: "W", deep: 2, meet: 5 },
      { d: "T", deep: 6, meet: 2 },
      { d: "F", deep: 1, meet: 2 },
    ],
    deepHours: 17,
    meetHours: 16,
    weekHours: 33,
  },
  reading: [
    { title: "Leadership Without Easy Answers", source: "Heifetz", pct: 64 },
    { title: "The teaching-research nexus, revisited", source: "Article", pct: 20 },
    { title: "TEQSA 2026 consultation paper", source: "Memo", pct: 0 },
    { title: "Andragogy in practice", source: "Up next", pct: null },
  ],
  wip: { count: 4, limit: 3, over: true, flagged: 5 },
  goals: {
    items: [
      { tag: "OES", count: 5, weight: 14, color: "#1f4d3f" },
      { tag: "Product", count: 3, weight: 7, color: "#c28f1e" },
      { tag: "Profile", count: 2, weight: 6, color: "#3f6f8f" },
    ],
    untagged: 4,
    total: 10,
  },
  review: {
    closed: [{ text: "Ship triage agent v1 to OES", src: "2026-06-23", done: "2026-06-23" }],
    waiting: [{ text: "Platform team API spec", src: "05_Projects", sub: "started 9d ago" }],
    attention: [{ text: "Review assessment-turnaround pilot data", src: "2026-06-12", sub: "overdue 5d" }],
    momentum: { this: 1, prev: 3 },
  },
};

const STC = {
  "st-good": "var(--green)",
  "st-warn": "var(--yellow)",
  "st-fail": "var(--red)",
  "st-mute": "var(--muted-2)",
};

function Spark({ data, color }) {
  if (!data || data.length < 2) return null;
  const w = 88;
  const h = 24;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const rng = max - min || 1;
  const pts = data
    .map((v, i) => `${(i / (data.length - 1)) * w},${h - ((v - min) / rng) * (h - 4) - 2}`)
    .join(" ");
  return (
    <svg width={w} height={h} style={{ display: "block", marginTop: 8 }}>
      <polyline
        points={pts}
        fill="none"
        stroke={color}
        strokeWidth="1.6"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

// Local clock greeting bar (offline-clean: zero external weather API requests).
function GreetingBar() {
  const [now, setNow] = useState(() => new Date());
  usePolling(() => setNow(new Date()), 15000, { enabled: true, immediate: true });
  const hr = now.getHours();
  const greet = hr < 12 ? "Good morning" : hr < 17 ? "Good afternoon" : "Good evening";
  const dateStr = now
    .toLocaleDateString("en-AU", {
      weekday: "long",
      day: "numeric",
      month: "long",
      year: "numeric",
    })
    .toUpperCase();
  const timeStr = now.toLocaleTimeString("en-AU", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
  return (
    <div
      style={{
        display: "flex",
        alignItems: "flex-end",
        justifyContent: "space-between",
        gap: 20,
        flexWrap: "wrap",
      }}
    >
      <div>
        <div className="eyebrow" style={{ marginBottom: 10 }}>
          {dateStr}
        </div>
        <h1 className="view-title">
          {greet}, <span style={{ color: "var(--gold)", fontStyle: "italic" }}>Aaron</span>
        </h1>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
        <div className="serif" style={{ fontSize: 27, fontWeight: 500, color: "var(--ink)", lineHeight: 1 }}>
          {timeStr}
        </div>
      </div>
    </div>
  );
}

function DeepWork() {
  const TOTAL = 25 * 60;
  const [left, setLeft] = useState(TOTAL);
  const [run, setRun] = useState(false);
  const [done, setDone] = useState(1);
  const ref = useRef(null);
  useEffect(() => {
    if (run) {
      ref.current = setInterval(
        () =>
          setLeft((s) => {
            if (s <= 1) {
              clearInterval(ref.current);
              setRun(false);
              setDone((d) => Math.min(4, d + 1));
              return TOTAL;
            }
            return s - 1;
          }),
        1000
      );
    }
    return () => clearInterval(ref.current);
  }, [run, TOTAL]);
  const m = String(Math.floor(left / 60)).padStart(2, "0");
  const s = String(left % 60).padStart(2, "0");
  const R = 42;
  const C = 2 * Math.PI * R;
  const pct = 1 - left / TOTAL;
  return (
    <div
      className="card"
      style={{
        background: "var(--pine-deep)",
        border: "1px solid var(--pine)",
        display: "flex",
        alignItems: "center",
        gap: 18,
      }}
    >
      <div style={{ position: "relative", width: 104, height: 104, flex: "none" }}>
        <svg width="104" height="104" style={{ transform: "rotate(-90deg)" }}>
          <circle
            cx="52"
            cy="52"
            r={R}
            fill="none"
            stroke="var(--line-strong)"
            strokeWidth="6"
          />
          <circle
            cx="52"
            cy="52"
            r={R}
            fill="none"
            stroke="var(--gold-soft)"
            strokeWidth="6"
            strokeLinecap="round"
            strokeDasharray={C}
            strokeDashoffset={C * (1 - pct)}
            style={{ transition: "stroke-dashoffset 1s linear" }}
          />
        </svg>
        <div
          style={{
            position: "absolute",
            inset: 0,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <span className="serif" style={{ fontSize: 25, fontWeight: 500, color: "var(--ink)" }}>
            {m}:{s}
          </span>
        </div>
      </div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="cap-tag" style={{ color: "var(--gold-soft)" }}>
          Focus
        </div>
        <div
          className="serif"
          style={{ fontSize: 20, fontWeight: 500, color: "var(--ink)", margin: "2px 0 11px" }}
        >
          Deep work
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 5, marginBottom: 13 }}>
          {[0, 1, 2, 3].map((i) => (
            <span
              key={i}
              style={{
                width: 24,
                height: 5,
                borderRadius: 3,
                background: i < done ? "var(--gold-soft)" : "var(--line-strong)",
              }}
            />
          ))}
          <span className="mini" style={{ color: "var(--muted-2)", marginLeft: 6 }}>
            Session {Math.min(done + 1, 4)} of 4
          </span>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            type="button"
            onClick={() => setRun((r) => !r)}
            style={{
              background: "var(--gold)",
              border: "none",
              color: "#1a1410",
              borderRadius: 8,
              padding: "6px 18px",
              fontSize: 13,
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            {run ? "Pause" : "Start"}
          </button>
          <button
            type="button"
            onClick={() => {
              setRun(false);
              setLeft(TOTAL);
            }}
            style={{
              background: "var(--surface-2)",
              border: "1px solid var(--line-strong)",
              color: "var(--ink)",
              borderRadius: 8,
              padding: "6px 14px",
              fontSize: 13,
              cursor: "pointer",
            }}
          >
            Reset
          </button>
        </div>
      </div>
    </div>
  );
}

function Bars({ days }) {
  if (!days || !days.length) return <div className="mini">No time logged this week.</div>;
  const max = Math.max(...days.map((d) => (d.deep || 0) + (d.meet || 0)), 1);
  return (
    <div style={{ display: "flex", alignItems: "flex-end", gap: 10, marginTop: 4 }}>
      {days.map((d, i) => (
        <div
          key={i}
          style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 7 }}
        >
          <div
            style={{
              width: "100%",
              maxWidth: 34,
              display: "flex",
              flexDirection: "column",
              justifyContent: "flex-end",
              height: 96,
            }}
          >
            <div
              style={{
                height: ((d.deep || 0) / max) * 96 + "px",
                background: "var(--pine)",
                borderRadius: "4px 4px 0 0",
              }}
            />
            <div
              style={{
                height: ((d.meet || 0) / max) * 96 + "px",
                background: "var(--gold-soft)",
              }}
            />
          </div>
          <span className="mini">{d.d}</span>
        </div>
      ))}
    </div>
  );
}

const GOAL_LIST = [
  ["OES", "#1f4d3f"],
  ["Product", "#c28f1e"],
  ["Profile", "#3f6f8f"],
];
const PRIO_CYCLE = ["", "Highest", "High", "Medium", "Low", "Lowest"];

function EdTaskCard({ t, onOp, vault }) {
  const [editing, setEditing] = useState(null);
  const [val, setVal] = useState("");
  const checked = Boolean(t.done || t.checked);
  const raw = t.raw || "";
  const activeTags = GOAL_LIST.filter(([g]) =>
    raw.toLowerCase().includes("#" + g.toLowerCase())
  ).map(([g]) => g);
  const startText = () => {
    if (checked) return;
    setVal(t.text);
    setEditing("text");
  };
  const commitText = () => {
    const v = (val || "").trim();
    if (v && v !== t.text) onOp(t, "set_text", v);
    setEditing(null);
  };
  const cyclePrio = () => {
    const i = Math.max(0, PRIO_CYCLE.indexOf(t.prio || ""));
    onOp(t, "set_priority", PRIO_CYCLE[(i + 1) % PRIO_CYCLE.length]);
  };
  const startDue = () => {
    setVal(t.due || "");
    setEditing("due");
  };
  const fp = t.path || "";
  const ofile = fp.endsWith(".md") ? fp.slice(0, -3) : fp;
  const srcEl =
    vault && t.path ? (
      <a
        href={`obsidian://open?vault=${encodeURIComponent(vault)}&file=${encodeURIComponent(ofile)}`}
        title={"Open in Obsidian: " + t.src}
        onClick={(e) => e.stopPropagation()}
        className="mini"
        style={{
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
          maxWidth: 110,
          color: "var(--pine)",
          textDecoration: "none",
        }}
      >
        {t.src}
      </a>
    ) : (
      <span
        className="mini"
        style={{
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
          maxWidth: 110,
        }}
      >
        {t.src}
      </span>
    );
  return (
    <div className="kan-card">
      <div style={{ display: "flex", gap: 9, alignItems: "flex-start" }}>
        <span
          role="checkbox"
          aria-checked={checked}
          tabIndex={0}
          onClick={() => onOp(t, "toggle_done")}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onOp(t, "toggle_done");
            }
          }}
          title={checked ? "Reopen" : "Complete"}
          style={{
            flex: "none",
            width: 16,
            height: 16,
            marginTop: 1,
            borderRadius: 5,
            cursor: "pointer",
            border: "1.5px solid " + (checked ? "var(--pine)" : "var(--muted-2)"),
            background: checked ? "var(--pine)" : "transparent",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            color: "#fff",
            fontSize: 10,
            lineHeight: 1,
          }}
        >
          {checked ? "✓" : ""}
        </span>
        <div style={{ flex: 1, minWidth: 0 }}>
          {editing === "text" ? (
            <input
              autoFocus
              value={val}
              onChange={(e) => setVal(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitText();
                } else if (e.key === "Escape") {
                  setEditing(null);
                }
              }}
              onBlur={commitText}
              style={{
                width: "100%",
                fontSize: 12.5,
                fontWeight: 500,
                color: "var(--ink)",
                background: "var(--surface-2)",
                border: "1px solid var(--pine)",
                borderRadius: 6,
                padding: "4px 7px",
                outline: "none",
                fontFamily: "inherit",
                boxSizing: "border-box",
              }}
            />
          ) : (
            <div
              onClick={startText}
              title="Click to edit"
              style={{
                fontSize: 12.5,
                fontWeight: 500,
                color: "var(--ink)",
                lineHeight: 1.4,
                cursor: "text",
                textDecoration: checked ? "line-through" : "none",
                opacity: checked ? 0.55 : 1,
                wordBreak: "break-word",
              }}
            >
              {t.text}
            </div>
          )}
          {checked ? (
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8 }}>
              {t.done && <span className="tagx">✅ {t.done.slice(5)}</span>}
              <span style={{ flex: 1 }} />
              {srcEl}
              <button
                type="button"
                onClick={() => onOp(t, "delete")}
                title="Delete"
                style={{
                  flex: "none",
                  border: "none",
                  background: "transparent",
                  color: "var(--muted-2)",
                  cursor: "pointer",
                  fontSize: 15,
                  lineHeight: 1,
                  padding: "0 2px",
                }}
              >
                ×
              </button>
            </div>
          ) : (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: 6,
                marginTop: 8,
                alignItems: "center",
              }}
            >
              <span
                role="button"
                tabIndex={0}
                onClick={cyclePrio}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    cyclePrio();
                  }
                }}
                title="Priority, click to change"
                className="tagx"
                style={{
                  cursor: "pointer",
                  borderStyle: t.prio ? "solid" : "dashed",
                  color: t.prio ? "var(--pine)" : "var(--muted-2)",
                }}
              >
                {t.prio || "priority"}
              </span>
              {editing === "due" ? (
                <input
                  type="date"
                  autoFocus
                  value={val}
                  onChange={(e) => {
                    onOp(t, "set_due", e.target.value || "");
                    setEditing(null);
                  }}
                  onBlur={() => setEditing(null)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setEditing(null);
                  }}
                  style={{
                    fontSize: 11,
                    border: "1px solid var(--pine)",
                    borderRadius: 6,
                    padding: "2px 5px",
                    fontFamily: "inherit",
                    color: "var(--ink)",
                    background: "var(--surface-2)",
                  }}
                />
              ) : (
                <span
                  role="button"
                  tabIndex={0}
                  onClick={startDue}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      startDue();
                    }
                  }}
                  title="Due date, click to change"
                  className="tagx"
                  style={{
                    cursor: "pointer",
                    borderStyle: t.due ? "solid" : "dashed",
                    color: t.due ? "var(--ink)" : "var(--muted-2)",
                  }}
                >
                  {t.due ? "📅 " + t.due.slice(5) : "+ due"}
                </span>
              )}
              {GOAL_LIST.map(([g, c]) => {
                const on = activeTags.includes(g);
                return (
                  <span
                    key={g}
                    role="button"
                    tabIndex={0}
                    onClick={() => onOp(t, "toggle_tag", g)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onOp(t, "toggle_tag", g);
                      }
                    }}
                    title="Toggle goal tag"
                    className="tagx"
                    style={{
                      cursor: "pointer",
                      borderStyle: on ? "solid" : "dashed",
                      background: on ? c : "transparent",
                      color: on ? "#fff" : "var(--muted-2)",
                      borderColor: on ? c : "var(--line)",
                    }}
                  >
                    {g}
                  </span>
                );
              })}
              {t.sub && (
                <span className="tagx" style={{ color: "var(--gold)", borderColor: "var(--gold-soft)" }}>
                  {t.sub}
                </span>
              )}
              <span style={{ flex: 1 }} />
              {srcEl}
              <button
                type="button"
                onClick={() => onOp(t, "delete")}
                title="Delete"
                style={{
                  flex: "none",
                  border: "none",
                  background: "transparent",
                  color: "var(--muted-2)",
                  cursor: "pointer",
                  fontSize: 15,
                  lineHeight: 1,
                  padding: "0 2px",
                }}
              >
                ×
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function ProductivityView() {
  const [d, setD] = useState(null);
  const [cap, setCap] = useState("");
  const [capType, setCapType] = useState("task");
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState("");
  const load = useCallback(() => {
    window
      .fetch(`${API}/productivity/overview`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((res) => {
        if (res && res.demo) markSample("Productivity");
        setD(res);
      })
      .catch(() => {
        markSample("Productivity");
        setD(SEED_PROD);
      });
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const submit = async () => {
    const text = cap.trim();
    if (!text || saving) return;
    setSaving(true);
    try {
      const r = await window.fetch(`${API}/productivity/capture`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, type: capType }),
      });
      const j = await r.json();
      if (j.ok) {
        setToast(capType === "task" ? `Added to ${j.file}` : `Saved to 07_Thinking/${j.file}`);
        setCap("");
        setTimeout(load, 300);
      } else {
        setToast(j.error || "Could not save");
      }
    } catch {
      setToast("Capture failed. Is the orchestrator running on port 8000?");
    } finally {
      setSaving(false);
      setTimeout(() => setToast(""), 4500);
    }
  };

  const op = async (t, opName, value) => {
    if (!t.path || !t.raw) {
      setToast("Demo data. Start the orchestrator to edit live tasks.");
      setTimeout(() => setToast(""), 3500);
      return;
    }
    if (opName === "delete" && !window.confirm("Delete this task from its note?")) return;
    if (opName === "delete" || opName === "toggle_done") {
      setD((prev) => {
        if (!prev) return prev;
        const c = JSON.parse(JSON.stringify(prev));
        const strip = (arr) =>
          (arr || []).filter((x) => !(x.path === t.path && x.raw === t.raw));
        if (c.tasks) {
          for (const k in c.tasks) c.tasks[k] = strip(c.tasks[k]);
        }
        c.inbox = strip(c.inbox);
        if (c.review) {
          c.review.waiting = strip(c.review.waiting);
          c.review.attention = strip(c.review.attention);
        }
        return c;
      });
    }
    try {
      const r = await window.fetch(`${API}/productivity/task/update`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: t.path, raw: t.raw, op: opName, value: value || "" }),
      });
      const j = await r.json();
      if (j.ok) {
        load();
      } else {
        setToast(j.error || "Edit failed");
        setTimeout(() => setToast(""), 4000);
        load();
      }
    } catch {
      setToast("Edit failed. Is the orchestrator running on 8000?");
      setTimeout(() => setToast(""), 4000);
      load();
    }
  };

  const dd = d || {};
  const tasks = dd.tasks || {};
  const metrics = dd.metrics || [];
  const okrs = dd.okrs || [];
  const projects = dd.projects || [];
  const weekly = dd.weekly || {};
  const wip = dd.wip || { count: 0, limit: 3, over: false, flagged: 0 };
  const goals = dd.goals || { items: [], untagged: 0, total: 0 };
  const review = dd.review || { closed: [], waiting: [], attention: [] };
  const inbox = dd.inbox || [];
  const counts = dd.counts || {};
  const vault = dd.vault || "";
  const schedule = dd.schedule || [];
  const timeTracked = dd.timeTracked || { days: [] };
  const reading = dd.reading || [];
  const gval = (g) => (g.weight != null ? g.weight : g.count || 0);
  const gtot = (goals.items || []).reduce((n, g) => n + gval(g), 0) + (goals.untagged || 0) || 1;
  const buckets = [
    ["overdue", "🚨 Overdue"],
    ["today", "☀️ Due today"],
    ["priority", "🔥 High priority"],
    ["week", "📅 This week"],
  ];
  const surfaced =
    counts.surfaced != null
      ? counts.surfaced
      : buckets.reduce((n, [k]) => n + (tasks[k] || []).length, 0);
  const lane = (t) => {
    const r = (t.raw || "").toLowerCase();
    return r.includes("#am") || r.includes("#profile") ? "am" : "day";
  };

  return (
    <div className="view-wrap">
      <div className="view-inner" style={{ maxWidth: 1180 }}>
        <GreetingBar />

        <div className="prod3" style={{ marginTop: 24 }}>
          <div className="prod-col">
            <div className="card">
              <div className="sec-h">
                <span className="t">Today</span>
                <span className="x">{(tasks.today || []).length} open</span>
              </div>
              {(tasks.today || []).length === 0 ? (
                <div className="mini">
                  Nothing dated for today. Capture or schedule something below.
                </div>
              ) : (
                (tasks.today || []).map((t, i) => (
                  <div key={i} className="tline">
                    <span
                      role="checkbox"
                      aria-checked={Boolean(t.done || t.checked)}
                      tabIndex={0}
                      className={"chk" + (t.done || t.checked ? " on" : "")}
                      onClick={() => op(t, "toggle_done")}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          op(t, "toggle_done");
                        }
                      }}
                      title={t.done || t.checked ? "Reopen" : "Complete"}
                    >
                      {t.done || t.checked ? "✓" : ""}
                    </span>
                    <span
                      style={{
                        flex: 1,
                        minWidth: 0,
                        fontSize: 13.5,
                        color: "var(--ink)",
                        lineHeight: 1.4,
                        wordBreak: "break-word",
                      }}
                    >
                      {t.text}
                    </span>
                    {t.prio && <span className="tagx">{t.prio}</span>}
                  </div>
                ))
              )}
            </div>
            <div className="card">
              <div className="sec-h">
                <span className="t">Habits and metrics</span>
                <span className="x">vs 2026 targets</span>
              </div>
              {metrics.map((m, i) => (
                <div key={i} className="tline" style={{ justifyContent: "space-between" }}>
                  <span style={{ display: "flex", alignItems: "center", gap: 9, minWidth: 0 }}>
                    <span
                      className="habit-dot"
                      style={{ background: STC[m.st] || "var(--muted-2)" }}
                    />
                    <span style={{ fontSize: 13.5, color: "var(--ink)" }}>{m.label}</span>
                  </span>
                  <span style={{ display: "flex", alignItems: "center", gap: 12 }}>
                    {m.spark && m.spark.length > 1 && (
                      <Spark data={m.spark} color={STC[m.st] || "var(--pine)"} />
                    )}
                    <span className="mini" style={{ color: "var(--ink)", fontWeight: 600, whiteSpace: "nowrap" }}>
                      {m.value != null ? m.value : "—"}
                      {m.value != null ? m.unit : ""}{" "}
                      <span style={{ color: "var(--muted-2)", fontWeight: 400 }}>· {m.target}</span>
                    </span>
                  </span>
                </div>
              ))}
              {metrics.length === 0 && <div className="mini">No daily records found yet.</div>}
            </div>
          </div>

          <div className="prod-col">
            <div className="card">
              <div className="sec-h">
                <span className="t">Schedule</span>
                <span className="x">
                  {schedule.length ? `${schedule.length} today` : "latest daily note"}
                </span>
              </div>
              {schedule.length === 0 ? (
                <div className="mini">
                  No schedule in your latest daily note. Add a &ldquo;## Schedule&rdquo; section
                  with timed bullets.
                </div>
              ) : (
                schedule.map((s, i) => (
                  <div
                    key={i}
                    style={{
                      display: "flex",
                      gap: 11,
                      alignItems: "flex-start",
                      marginBottom: i < schedule.length - 1 ? 12 : 0,
                    }}
                  >
                    <span
                      className="mini"
                      style={{
                        width: 42,
                        flex: "none",
                        color: s.now ? "var(--pine)" : "var(--muted-2)",
                        fontWeight: s.now ? 600 : 400,
                        paddingTop: s.now ? 11 : 1,
                      }}
                    >
                      {s.time}
                    </span>
                    <span style={{ flex: "none", paddingTop: s.now ? 14 : 4 }}>
                      <span
                        style={{
                          display: "block",
                          width: 9,
                          height: 9,
                          borderRadius: "50%",
                          border: "1.5px solid " + (s.now ? "var(--pine)" : "var(--muted-2)"),
                          background: s.now ? "var(--pine)" : "transparent",
                        }}
                      />
                    </span>
                    {s.now ? (
                      <div
                        style={{
                          flex: 1,
                          minWidth: 0,
                          background: "var(--pine-tint)",
                          border: "1px solid rgba(52,224,200,.35)",
                          borderRadius: 10,
                          padding: "10px 13px",
                        }}
                      >
                        <div
                          style={{
                            fontSize: 14,
                            color: "var(--pine)",
                            fontWeight: 600,
                            lineHeight: 1.3,
                          }}
                        >
                          {s.title}
                        </div>
                        <div className="mini" style={{ marginTop: 3 }}>
                          <span style={{ color: "var(--pine)", fontWeight: 600 }}>Now</span>
                          {s.meta ? " · " + s.meta : ""}
                        </div>
                      </div>
                    ) : (
                      <div style={{ flex: 1, minWidth: 0, paddingTop: 1 }}>
                        <div
                          style={{
                            fontSize: 13.5,
                            color: "var(--ink)",
                            fontWeight: 500,
                            lineHeight: 1.3,
                          }}
                        >
                          {s.title}
                        </div>
                        <div className="mini" style={{ marginTop: 2 }}>
                          {s.meta}
                        </div>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
            <div className="card">
              <div className="sec-h">
                <span className="t">Time tracked</span>
                <span className="x">{timeTracked.weekHours || 0}h this week</span>
              </div>
              {(timeTracked.weekHours || 0) > 0 ? (
                <>
                  <Bars days={timeTracked.days || []} />
                  <div style={{ display: "flex", gap: 16, marginTop: 12 }}>
                    <span
                      className="mini"
                      style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                    >
                      <span className="habit-dot" style={{ background: "var(--pine)" }} />
                      Deep work {timeTracked.deepHours || 0}h
                    </span>
                    <span
                      className="mini"
                      style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                    >
                      <span className="habit-dot" style={{ background: "var(--gold-soft)" }} />
                      Meetings {timeTracked.meetHours || 0}h
                    </span>
                  </div>
                </>
              ) : (
                <div className="mini">
                  No hours logged this week. Add deep_work and meetings (in hours) to your daily
                  note frontmatter.
                </div>
              )}
            </div>
          </div>

          <div className="prod-col">
            <DeepWork />
            <div className="card">
              <div className="sec-h">
                <span className="t">Quarter goals</span>
                <span className="x">02_OKRs</span>
              </div>
              {okrs.map((o, i) => (
                <div key={i} style={{ marginBottom: i < okrs.length - 1 ? 13 : 0 }}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      marginBottom: 6,
                    }}
                  >
                    <span style={{ fontSize: 13.5, color: "var(--ink)" }}>{o.domain}</span>
                    <span className="mini" style={{ fontWeight: 600, color: "var(--pine)" }}>
                      {o.pct || 0}%
                    </span>
                  </div>
                  <div className="bar">
                    <i style={{ width: (o.pct || 0) + "%" }} />
                  </div>
                </div>
              ))}
              {okrs.length === 0 && <div className="mini">No OKR notes found in 02_OKRs.</div>}
            </div>
            <div className="card">
              <div className="sec-h">
                <span className="t">Work in progress</span>
                <span className="x">limit {wip.limit}</span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
                <div
                  style={{
                    width: 60,
                    height: 60,
                    borderRadius: "50%",
                    flex: "none",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    border: `3px solid ${wip.over ? "var(--red)" : "var(--pine)"}`,
                    background: wip.over ? "rgba(187,74,63,0.06)" : "var(--pine-tint)",
                  }}
                >
                  <div
                    className="serif"
                    style={{
                      fontSize: 21,
                      fontWeight: 500,
                      color: wip.over ? "var(--red)" : "var(--pine)",
                      lineHeight: 1,
                    }}
                  >
                    {wip.count}
                    <span style={{ fontSize: 11, color: "var(--muted)" }}>/{wip.limit}</span>
                  </div>
                </div>
                <div className="mini" style={{ lineHeight: 1.5 }}>
                  {wip.over
                    ? `Over by ${wip.count - wip.limit}. Finish or drop something started before pulling in more.`
                    : `Started tasks against a limit of ${wip.limit}.`}{" "}
                  {wip.flagged || 0} open at high priority.
                </div>
              </div>
              <div
                style={{
                  marginTop: 14,
                  borderTop: "1px solid var(--line-soft)",
                  paddingTop: 12,
                }}
              >
                <div className="mini" style={{ marginBottom: 8 }}>
                  Goal balance · open tasks, weighted by priority
                </div>
                <div className="bar" style={{ height: 10, display: "flex" }}>
                  {(goals.items || []).map(
                    (g, i) =>
                      gval(g) > 0 && (
                        <div
                          key={i}
                          style={{ width: (gval(g) / gtot) * 100 + "%", background: g.color }}
                          title={`${g.tag} ${g.count}`}
                        />
                      )
                  )}
                  {goals.untagged > 0 && (
                    <div
                      style={{
                        width: (goals.untagged / gtot) * 100 + "%",
                        background: "var(--muted-2)",
                      }}
                      title={`untagged ${goals.untagged}`}
                    />
                  )}
                </div>
                <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginTop: 10 }}>
                  {(goals.items || []).map((g, i) => (
                    <span
                      key={i}
                      className="mini"
                      style={{ display: "inline-flex", alignItems: "center", gap: 5 }}
                    >
                      <span className="habit-dot" style={{ background: g.color }} />
                      {g.tag} {g.count}
                    </span>
                  ))}
                  {goals.untagged > 0 && (
                    <span
                      className="mini"
                      style={{ display: "inline-flex", alignItems: "center", gap: 5 }}
                    >
                      <span className="habit-dot" style={{ background: "var(--muted-2)" }} />
                      untagged {goals.untagged}
                    </span>
                  )}
                </div>
              </div>
            </div>
            <div className="card">
              <div className="sec-h">
                <span className="t">Reading</span>
                <span className="x">{reading.length} queued</span>
              </div>
              {reading.map((r, i) => (
                <div
                  key={i}
                  style={{
                    padding: "9px 0",
                    borderBottom: i < reading.length - 1 ? "1px solid var(--line-soft)" : "none",
                  }}
                >
                  <div style={{ fontSize: 13.5, color: "var(--ink)", lineHeight: 1.35 }}>
                    {r.title}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 6 }}>
                    <span className="cap-tag" style={{ flex: "none" }}>
                      {r.source}
                    </span>
                    {r.pct != null && (
                      <span className="bar" style={{ flex: 1 }}>
                        <i style={{ width: r.pct + "%" }} />
                      </span>
                    )}
                    {r.pct != null && r.pct > 0 && (
                      <span className="mini" style={{ flex: "none" }}>
                        {r.pct}%
                      </span>
                    )}
                  </div>
                </div>
              ))}
              {reading.length === 0 && (
                <div className="mini">
                  No reading note found. Add a &ldquo;## Reading&rdquo; list to 13_Command
                  Centre/Reading.md.
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="row-head">
          <h3>Quick capture</h3>
          <span className="mini">
            {inbox.length} to triage · a jot drops straight into your vault
          </span>
        </div>
        {inbox.length > 0 && (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(3,1fr)",
              gap: 12,
              marginBottom: 14,
            }}
          >
            {inbox.map((t, i) => (
              <div
                key={i}
                className="sticky"
                style={{ borderLeftColor: ["var(--gold)", "var(--pine)", "#3f6f8f"][i % 3] }}
              >
                <div>{t.text}</div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 10 }}>
                  <span
                    className="mini"
                    style={{
                      flex: 1,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {t.src}
                  </span>
                  <button
                    type="button"
                    title="Complete"
                    onClick={() => op(t, "toggle_done")}
                    style={{
                      border: "none",
                      background: "none",
                      cursor: "pointer",
                      fontSize: 12,
                      color: "var(--pine)",
                    }}
                  >
                    ✓
                  </button>
                  <button
                    type="button"
                    title="Delete"
                    onClick={() => op(t, "delete")}
                    style={{
                      border: "none",
                      background: "none",
                      cursor: "pointer",
                      fontSize: 15,
                      color: "var(--muted-2)",
                      lineHeight: 1,
                    }}
                  >
                    ×
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
        <div className="card" style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <div
            style={{
              display: "flex",
              gap: 2,
              background: "var(--surface-2)",
              border: "1px solid var(--line)",
              borderRadius: 9,
              padding: 3,
            }}
          >
            {[
              ["task", "✓ Task"],
              ["capture", "💡 Capture"],
            ].map(([v, l]) => (
              <button
                key={v}
                type="button"
                onClick={() => setCapType(v)}
                style={{
                  padding: "5px 12px",
                  borderRadius: 6,
                  border: "none",
                  cursor: "pointer",
                  fontSize: 12.5,
                  fontWeight: 600,
                  background: capType === v ? "var(--pine)" : "transparent",
                  color: capType === v ? "#fff" : "var(--muted)",
                }}
              >
                {l}
              </button>
            ))}
          </div>
          <input
            value={cap}
            onChange={(e) => setCap(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submit();
            }}
            placeholder={
              capType === "task"
                ? "Jot something down…  e.g. Email Dean !1 fri #oes"
                : "Capture a thought into 07_Thinking…"
            }
            style={{
              flex: 1,
              minWidth: 220,
              background: "var(--surface-2)",
              border: "1px solid var(--line)",
              borderRadius: 10,
              padding: "9px 13px",
              fontSize: 14,
              color: "var(--ink)",
            }}
          />
          <button
            type="button"
            onClick={submit}
            disabled={!cap.trim() || saving}
            style={{
              background: cap.trim() ? "var(--accent)" : "var(--surface-2)",
              border: "1px solid var(--line)",
              color: cap.trim() ? "#03140f" : "var(--muted)",
              borderRadius: 10,
              padding: "9px 18px",
              fontSize: 13.5,
              fontWeight: 600,
              cursor: cap.trim() ? "pointer" : "default",
            }}
          >
            {saving ? "Saving…" : "Add"}
          </button>
          {toast && (
            <span className="mini" role="status" aria-live="polite" style={{ width: "100%", color: "var(--pine)" }}>
              {toast}
            </span>
          )}
          {capType === "task" && !toast && (
            <span className="mini" style={{ width: "100%", color: "var(--muted-2)" }}>
              Modifiers: !1-!5 priority · today / tomorrow / fri / +3d / 2026-07-01 due · #oes
              #product #profile
            </span>
          )}
        </div>

        <div className="row-head">
          <h3>Tasks</h3>
          <span className="mini">
            {surfaced} surfaced · {counts.open != null ? counts.open : surfaced} open ·{" "}
            {counts.inbox || 0} in inbox
          </span>
        </div>
        {surfaced === 0 ? (
          <div
            className="card"
            style={{ textAlign: "center", color: "var(--muted)", padding: "26px" }}
          >
            ✅ Nothing dated or flagged. Add due dates or priorities in your notes and they’ll
            appear here.
          </div>
        ) : (
          <div className="kan">
            {buckets.map(([k, label]) => (
              <div key={k} className="kan-col">
                <div className="kan-h">
                  <span>{label}</span>
                  <span>{(tasks[k] || []).length}</span>
                </div>
                {k === "today"
                  ? [
                      ["am", "Morning · writing / profile"],
                      ["day", "Day job · OES"],
                    ].map(([ln, lnl]) => {
                      const items = (tasks[k] || []).filter((t) => lane(t) === ln);
                      return items.length > 0 ? (
                        <div key={ln} style={{ marginBottom: 6 }}>
                          <div className="mini" style={{ color: "var(--muted-2)", margin: "2px 0 6px" }}>
                            {lnl}
                          </div>
                          {items.map((t, i) => (
                            <EdTaskCard key={i} t={t} onOp={op} vault={vault} />
                          ))}
                        </div>
                      ) : null;
                    })
                  : (tasks[k] || []).map((t, i) => (
                      <EdTaskCard key={i} t={t} onOp={op} vault={vault} />
                    ))}
                {(tasks[k] || []).length === 0 && (
                  <div className="mini" style={{ padding: "4px 2px" }}>
                    —
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {weekly.focus && weekly.focus.length > 0 && (
          <>
            <div className="row-head">
              <h3>This week</h3>
              <span className="mini">{weekly.title || "03_Weekly"}</span>
            </div>
            <div className="card" style={{ display: "flex", flexWrap: "wrap", gap: "10px 28px" }}>
              {weekly.focus.map((f, i) => (
                <span
                  key={i}
                  style={{
                    display: "flex",
                    gap: 9,
                    fontSize: 13.5,
                    color: "var(--ink)",
                    lineHeight: 1.5,
                    alignItems: "flex-start",
                  }}
                >
                  <span className="habit-dot" style={{ background: "var(--gold)", marginTop: 6 }} />
                  <span>{f}</span>
                </span>
              ))}
              {(weekly.revenue != null || weekly.passive != null || weekly.leads != null) && (
                <span
                  style={{
                    display: "flex",
                    gap: 18,
                    flexWrap: "wrap",
                    width: "100%",
                    borderTop: "1px solid var(--line-soft)",
                    paddingTop: 12,
                    marginTop: 2,
                  }}
                >
                  {weekly.revenue != null && (
                    <span>
                      <div className="mini">Consultancy</div>
                      <div className="serif" style={{ fontSize: 18, color: "var(--pine)" }}>
                        ${weekly.revenue}
                      </div>
                    </span>
                  )}
                  {weekly.passive != null && (
                    <span>
                      <div className="mini">Passive</div>
                      <div className="serif" style={{ fontSize: 18, color: "var(--pine)" }}>
                        ${weekly.passive}
                      </div>
                    </span>
                  )}
                  {weekly.leads != null && (
                    <span>
                      <div className="mini">Leads</div>
                      <div className="serif" style={{ fontSize: 18, color: "var(--pine)" }}>
                        {weekly.leads}
                      </div>
                    </span>
                  )}
                </span>
              )}
            </div>
          </>
        )}

        <div className="row-head">
          <h3>Projects</h3>
          <span className="mini">05_Projects</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {projects.map((p, i) => (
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
                <div className="serif" style={{ fontSize: 16, fontWeight: 500, color: "var(--ink)" }}>
                  {p.title}
                </div>
                {p.next && (
                  <div className="mini" style={{ marginTop: 5 }}>
                    Next: {p.next}
                  </div>
                )}
              </div>
              <div style={{ textAlign: "right", minWidth: 168 }}>
                <span className={"stag " + (p.st || "st-mute")}>{p.status}</span>
                <div className="bar" style={{ marginTop: 10 }}>
                  <i style={{ width: (p.pct || 0) + "%" }} />
                </div>
                <div className="mini" style={{ marginTop: 5 }}>
                  {p.pct || 0}% complete
                </div>
              </div>
            </div>
          ))}
          {projects.length === 0 && (
            <div className="card mini">No projects found in 05_Projects.</div>
          )}
        </div>

        <div className="row-head">
          <h3>Weekly review board</h3>
          <span className="mini">
            {(review.momentum && review.momentum.this) || 0} closed this week
            {review.momentum && review.momentum.prev != null
              ? `, ${review.momentum.prev} last week`
              : ""}{" "}
            · stuck · needs you
          </span>
        </div>
        <div className="kan" style={{ gridTemplateColumns: "repeat(3,1fr)" }}>
          {[
            ["closed", "✅ Closed this week", review.closed],
            ["waiting", "⏳ Waiting too long", review.waiting],
            ["attention", "⚠️ Needs attention", review.attention],
          ].map(([k, label, arr]) => (
            <div key={k} className="kan-col">
              <div className="kan-h">
                <span>{label}</span>
                <span>{(arr || []).length}</span>
              </div>
              {(arr || []).map((t, i) => (
                <EdTaskCard key={i} t={t} onOp={op} vault={vault} />
              ))}
              {(arr || []).length === 0 && (
                <div className="mini" style={{ padding: "4px 2px" }}>
                  —
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
