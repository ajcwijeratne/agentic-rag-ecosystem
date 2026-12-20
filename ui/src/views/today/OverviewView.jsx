import React, { useCallback, useEffect, useState } from "react";
import { API } from "../../api.js";
import { ApxConsole, ApxKpis, ApxOrbital } from "../../components/Orbital.jsx";
import { Stamp } from "../../components/Shared.jsx";
import { useAdvanced, usePolling } from "../../context.jsx";

export function useToday() {
  const [d, setD] = useState({
    records: null,
    vault: null,
    approvals: null,
    google: null,
    at: 0,
    err: false,
  });
  const load = useCallback(async () => {
    const get = async (u) => {
      try {
        const r = await window.fetch(`${API}${u}`, { skipAuthPrompt: true });
        return r.ok ? await r.json() : null;
      } catch {
        return null;
      }
    };
    const [rec, vault, gov, props, g] = await Promise.all([
      get("/records/today"),
      get("/productivity/today"),
      get("/governance/pending"),
      get("/harness/proposals?status=pending"),
      get("/google/status"),
    ]);
    const gi = gov ? (Array.isArray(gov) ? gov : gov.items || []) : [];
    const pi = props ? (Array.isArray(props) ? props : props.items || []) : [];
    setD({
      records: rec,
      vault,
      approvals: [
        ...gi.map((x) => x.title || x.target_id),
        ...pi.map((x) => x.failure_pattern || "Self-improve rule"),
      ],
      google: g,
      at: Date.now(),
      err: !rec && !vault,
    });
  }, []);

  usePolling(load, 60000, { enabled: true, immediate: true });
  return { ...d, reload: load };
}

const _todayISO = () => {
  const n = new Date();
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(
    n.getDate()
  ).padStart(2, "0")}`;
};
const _normTitle = (x) =>
  String(x || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();

export function mergeSchedule(vault, meetings) {
  const rows = [];
  for (const s of (vault && vault.schedule) || []) {
    const [start, end] = String(s.time || "").split(/\s*[-–—]\s*/);
    rows.push({
      key: "p" + rows.length,
      min: s.start_min,
      tm: start || s.time,
      title: s.title,
      sub: [end ? "until " + end : "", s.meta].filter(Boolean).join(" · "),
      src: "planner",
    });
  }
  for (const m of meetings || []) {
    const allDay = !m.start_at || m.start_at.length === 10;
    let min = null;
    let tm = "all day";
    if (!allDay) {
      try {
        const dt = new Date(m.start_at);
        min = dt.getHours() * 60 + dt.getMinutes();
        tm = dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
      } catch {
        // ignore
      }
    }
    const t = _normTitle(m.title);
    const dup = rows.some(
      (r) =>
        r.src === "planner" &&
        r.min === min &&
        (_normTitle(r.title).includes(t) || t.includes(_normTitle(r.title)))
    );
    if (!dup) {
      rows.push({
        key: "g" + m.record_id,
        min,
        tm,
        title: m.title,
        sub: m.location || "",
        src: "google",
        rec: m,
      });
    }
  }
  rows.sort((x, y) => (x.min == null ? -1 : x.min) - (y.min == null ? -1 : y.min));
  const now = new Date();
  const nm = now.getHours() * 60 + now.getMinutes();
  let cur = -1;
  rows.forEach((r, i) => {
    if (r.min != null && r.min <= nm) cur = i;
  });
  if (cur >= 0) rows[cur].now = true;
  return rows;
}

const CAP_QUEUE = "cc_capture_queue";
function capQueue() {
  try {
    return JSON.parse(localStorage.getItem(CAP_QUEUE) || "[]");
  } catch {
    return [];
  }
}
function setCapQueue(q) {
  try {
    localStorage.setItem(CAP_QUEUE, JSON.stringify(q));
  } catch {
    // ignore
  }
}
async function sendCapture(item) {
  const r = await window.fetch(`${API}/productivity/capture`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: item.type || "task", text: item.text }),
  });
  if (!r.ok) throw new Error("HTTP " + r.status);
}
async function flushCaptures() {
  let q = capQueue();
  let sent = 0;
  while (q.length) {
    try {
      await sendCapture(q[0]);
      sent++;
      q = q.slice(1);
      setCapQueue(q);
    } catch {
      break;
    }
  }
  return { sent, left: q.length };
}

export function CaptureBox() {
  const inputId = "td-cap-" + React.useId().replace(/:/g, "");
  const [text, setText] = useState("");
  const [left, setLeft] = useState(() => capQueue().length);
  const [note, setNote] = useState("");

  useEffect(() => {
    const go = async () => {
      if (!capQueue().length) return;
      const r = await flushCaptures();
      setLeft(r.left);
      if (r.sent) setNote(`${r.sent} saved capture${r.sent > 1 ? "s" : ""} sent.`);
    };
    go();
    window.addEventListener("online", go);
    return () => window.removeEventListener("online", go);
  }, []);

  const submit = async (e) => {
    e.preventDefault();
    const t = text.trim();
    if (!t) return;
    const item = { type: "task", text: t, at: Date.now() };
    setText("");
    try {
      if (navigator.onLine === false) throw new Error("offline");
      await sendCapture(item);
      setNote("Captured.");
    } catch {
      const q = [...capQueue(), item];
      setCapQueue(q);
      setLeft(q.length);
      setNote("No connection. Saved on this device; it sends when you are back online.");
    }
  };
  return (
    <>
      <form className="td-cap" onSubmit={submit}>
        <label htmlFor={inputId} style={{ position: "absolute", left: -9999 }}>
          Capture
        </label>
        <input
          id={inputId}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Capture a task, note or idea"
        />
        <button type="submit">Capture</button>
      </form>
      {(note || left > 0) && (
        <div className="td-capnote" role="status" aria-live="polite">
          {note}
          {left > 0 ? ` ${left} waiting to send.` : ""}
        </div>
      )}
    </>
  );
}

export function TodayBlocks({ t, setView }) {
  const advanced = useAdvanced();
  const [busy, setBusy] = useState("");
  const r = t.records || {};
  const v = t.vault;
  const today = _todayISO();
  const fmtDay = (x) => {
    if (!x) return "";
    try {
      return new Date(x.length === 10 ? x + "T00:00" : x).toLocaleDateString([], {
        weekday: "short",
        day: "numeric",
        month: "short",
      });
    } catch {
      return x;
    }
  };
  const recDone = async (rec, status) => {
    setBusy(rec.record_id);
    try {
      await window.fetch(`${API}/records/${rec.record_id}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
    } catch {
      // ignore
    }
    setBusy("");
    t.reload();
  };
  const taskDone = async (task) => {
    const id = "v:" + task.path + task.raw;
    setBusy(id);
    try {
      await window.fetch(`${API}/productivity/task/update`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: task.path, raw: task.raw, op: "toggle_done" }),
      });
    } catch {
      // ignore
    }
    setBusy("");
    t.reload();
  };
  const recAdv = (rec) =>
    advanced && (rec.source_item_id || rec.link) ? (
      <div className="td-adv">
        {rec.source_item_id}
        {rec.link ? (
          <>
            {" "}
            ·{" "}
            <a href={rec.link} target="_blank" rel="noreferrer">
              open
            </a>
          </>
        ) : null}
      </div>
    ) : null;
  const recActs = (rec) => (
    <>
      <button
        type="button"
        disabled={busy === rec.record_id}
        onClick={() => recDone(rec, "done")}
      >
        Done
      </button>
      {advanced && (
        <button
          type="button"
          disabled={busy === rec.record_id}
          onClick={() => recDone(rec, "dismissed")}
        >
          Dismiss
        </button>
      )}
    </>
  );
  const [shown, setShown] = useState({});
  const loading = t.records === null && t.vault === null && !t.err;
  const card = (title, items, render, empty, opts = {}) => {
    const all = items || [];
    const n = Math.max(opts.count || 0, all.length);
    const max = shown[title] ? all.length : opts.max || 6;
    return (
      <section className="td-card">
        <h2 className="td-h">
          {title}
          {n > 0 ? <span className="n">{n}</span> : null}
          <Stamp at={t.at} />
        </h2>
        {loading ? (
          <div className="td-empty">Loading…</div>
        ) : all.length === 0 ? (
          <div className="td-empty">{empty}</div>
        ) : (
          all.slice(0, max).map(render)
        )}
        {all.length > max && (
          <button
            type="button"
            className="td-more"
            onClick={() => setShown((o) => ({ ...o, [title]: true }))}
          >
            Show {all.length - max} more
          </button>
        )}
        {shown[title] && all.length > (opts.max || 6) && (
          <button
            type="button"
            className="td-more"
            onClick={() => setShown((o) => ({ ...o, [title]: false }))}
          >
            Show fewer
          </button>
        )}
        {shown[title] && n > all.length && (
          <div className="td-empty" style={{ marginTop: 4 }}>
            {all.length} of {n} shown. The rest are in Obsidian.
          </div>
        )}
      </section>
    );
  };

  const sched = mergeSchedule(v, r.meetings);
  const schedEmpty =
    v && v.vault && !v.note
      ? "No Daily Planner note for today, and nothing in your Google calendar."
      : "Nothing scheduled today.";

  const vaultRow = (task) => ({
    kind: "vault",
    key: "v:" + task.path + task.raw,
    task,
    when: task.when,
    date: task.due || task.sched || today,
    title: task.text,
    sub: [
      task.when === "overdue" ? (
        <span key="o" className="od">
          {"due " + fmtDay(task.due)}
        </span>
      ) : null,
      task.origin === "daily"
        ? "Daily note"
        : task.origin === "meeting"
          ? "Meeting: " + task.src
          : task.src,
      task.prio ? task.prio + " priority" : null,
    ],
  });
  const recRow = (c) => {
    const d = (c.due_at || "").slice(0, 10);
    const od = d && d < today;
    return {
      kind: "rec",
      key: "r:" + c.record_id,
      rec: c,
      when: od ? "overdue" : "today",
      date: d || today,
      title: c.title,
      sub: [
        od || d ? (
          <span key="o" className={od ? "od" : ""}>
            {"due " + fmtDay(c.due_at)}
          </span>
        ) : null,
        "Email",
        c.counterparty || null,
      ],
    };
  };
  const vt = (v && v.tasks) || [];
  const dueRows = [
    ...vt.filter((x) => x.origin !== "meeting").map(vaultRow),
    ...(r.due || []).map(recRow),
  ];
  const rank = { today: 0, overdue: 1 };
  dueRows.sort(
    (a, b) =>
      rank[a.when] - rank[b.when] ||
      (a.when === "overdue" ? (b.date < a.date ? -1 : b.date > a.date ? 1 : 0) : 0)
  );
  const meetRows = vt
    .filter((x) => x.origin === "meeting")
    .map((task) => ({
      ...vaultRow(task),
      sub: [
        task.when === "today" ? "today" : task.sched ? "from " + fmtDay(task.sched) : null,
        task.src,
        task.confirm ? "confirm owner" : null,
      ],
    }));
  const weekRows = [
    ...((v && v.week) || []).map((task) => ({
      kind: "vault",
      key: "v:" + task.path + task.raw,
      task,
      date: task.due || task.sched,
      title: task.text,
      sub: [
        fmtDay(task.due || task.sched),
        task.origin === "daily" ? "Daily note" : task.src,
        task.prio ? task.prio + " priority" : null,
      ],
    })),
    ...(r.upcoming || []).map((c) => ({
      kind: "rec",
      key: "r:" + c.record_id,
      rec: c,
      date: (c.due_at || "").slice(0, 10),
      title: c.title,
      sub: [fmtDay(c.due_at), "Email", c.counterparty || null],
    })),
  ];
  weekRows.sort((a, b) =>
    (a.date || "") < (b.date || "") ? -1 : (a.date || "") > (b.date || "") ? 1 : 0
  );

  const taskRow = (row) => (
    <div key={row.key} className="td-row">
      <div style={{ flex: "1 1 auto", minWidth: 0 }}>
        <div>{row.title}</div>
        <div className="sub">
          {row.sub
            .filter(Boolean)
            .reduce((acc, x, i) => (i ? [...acc, " · ", x] : [x]), [])}
        </div>
        {row.kind === "rec"
          ? recAdv(row.rec)
          : advanced
            ? <div className="td-adv">{row.task.path}</div>
            : null}
      </div>
      {row.kind === "rec" ? (
        recActs(row.rec)
      ) : (
        <button
          type="button"
          disabled={busy === row.key}
          onClick={() => taskDone(row.task)}
        >
          Done
        </button>
      )}
    </div>
  );
  const vc = (v && v.counts) || {};
  const g = t.google;
  const ap = t.approvals || [];
  return (
    <>
      {t.err && (
        <div className="td-card">
          <div className="td-empty">Could not reach the brain. It may be restarting.</div>
        </div>
      )}
      {g && !g.connected && (
        <div className="td-card">
          <div className="td-empty">
            Google is not connected, so Google meetings and mail are missing. See System,
            Connections.
          </div>
        </div>
      )}
      {v && v.vault === false && (
        <div className="td-card">
          <div className="td-empty">
            The Obsidian vault was not found on wijerco, so Daily Planner tasks are missing.
          </div>
        </div>
      )}
      {card(
        "Schedule today",
        sched,
        (row) => (
          <div key={row.key} className={"td-row" + (row.now ? " now" : "")}>
            <span className="tm">{row.tm}</span>
            <div style={{ minWidth: 0 }}>
              <div>{row.title}</div>
              {row.sub && <div className="sub">{row.sub}</div>}
              {advanced && (
                <div className="td-adv">
                  {row.src === "planner" ? "Daily Planner" : "Google Calendar"}
                </div>
              )}
            </div>
          </div>
        ),
        schedEmpty,
        { max: 12 }
      )}
      {card("Due and overdue", dueRows, taskRow, "Nothing due today.", {
        count: (vc.due || 0) + (r.due || []).length,
      })}
      {card("Meeting actions", meetRows, taskRow, "No open meeting actions.", {
        count: vc.meeting || 0,
      })}
      {weekRows.length > 0 &&
        card("Next 7 days", weekRows, taskRow, "", {
          count: (vc.week || 0) + (r.upcoming || []).length,
        })}
      {card(
        "Waiting on others",
        r.waiting_on,
        (c) => (
          <div key={c.record_id} className="td-row">
            <div style={{ flex: "1 1 auto", minWidth: 0 }}>
              <div>{c.title}</div>
              <div className="sub">
                {c.counterparty || ""}
                {c.due_at ? " · due " + fmtDay(c.due_at) : ""}
              </div>
              {recAdv(c)}
            </div>
            {recActs(c)}
          </div>
        ),
        "Nobody owes you anything right now."
      )}
      <section className="td-card gold">
        <h2 className="td-h">
          Waiting for your approval
          {ap.length > 0 ? <span className="n">{ap.length}</span> : null}
          <Stamp at={t.at} />
        </h2>
        {ap.length === 0 ? (
          <div className="td-empty">Nothing is waiting.</div>
        ) : (
          ap.slice(0, 3).map((x, i) => (
            <div key={i} className="td-row">
              {x}
            </div>
          ))
        )}
        {ap.length > 0 && (
          <button
            type="button"
            className="dp-btn"
            style={{ marginTop: 8 }}
            onClick={() => setView("approvals")}
          >
            Open Approve
          </button>
        )}
      </section>
      <CaptureBox />
    </>
  );
}

export function OverviewView({ setView, onDispatch, voice }) {
  const advanced = useAdvanced();
  const today = useToday();
  const [statuses, setStatuses] = useState({});
  const [hoverName, setHoverName] = useState(null);
  const [engaged, setEngaged] = useState(Boolean(window.ApexVoice && window.ApexVoice.engaged));

  useEffect(() => {
    if (!(window.ApexVoice && window.ApexVoice.bus)) return undefined;
    const off = window.ApexVoice.bus.on(() =>
      setEngaged(Boolean(window.ApexVoice && window.ApexVoice.engaged))
    );
    return () => {
      off();
    };
  }, []);

  useEffect(() => {
    let live = true;
    (async () => {
      const st = {};
      try {
        const r = await window.fetch(`${API}/governance/pending`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const it = Array.isArray(j) ? j : j.items || [];
          if (it.length) st.governance = "queued";
        }
      } catch {
        // ignore
      }
      try {
        const r = await window.fetch(`${API}/schedule/list`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const it = Array.isArray(j) ? j : j.items || [];
          if (it.some((x) => (x.st || "") === "st-fail")) st.schedule = "blocked";
          else if (it.length) st.schedule = "running";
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
          if (it.length) st.harness = "queued";
        }
      } catch {
        // ignore
      }
      try {
        const r = await window.fetch(`${API}/intel/feed`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const it = Array.isArray(j) ? j : j.items || [];
          if (it.length) st.intel = "running";
        }
      } catch {
        // ignore
      }
      if (live) setStatuses(st);
    })();
    return () => {
      live = false;
    };
  }, []);

  return (
    <div className={"apx-stage" + (engaged ? " engaged" : "")}>
      <div className="apx-field">
        <ApxOrbital
          setView={setView}
          statuses={statuses}
          hoverName={hoverName}
          setHoverName={setHoverName}
        />
        {advanced && <ApxKpis />}
        <ApxConsole onDispatch={onDispatch} voice={voice} />
        <div className="today-stack">
          <TodayBlocks t={today} setView={setView} />
        </div>
      </div>
      <aside className="apx-rail-r today-rail">
        <TodayBlocks t={today} setView={setView} />
      </aside>
    </div>
  );
}
