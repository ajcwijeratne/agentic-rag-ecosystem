import React, { useEffect, useState } from "react";
import { API } from "../../api.js";
import { MiniStat, TodayCard, ViewHead } from "../../components/Shared.jsx";

export function OperatingView() {
  const [overview, setOverview] = useState(null);
  const [brief, setBrief] = useState(null);
  const [title, setTitle] = useState("");
  const [project, setProject] = useState("");
  const [goal, setGoal] = useState("");
  const [memory, setMemory] = useState("");
  const [toast, setToast] = useState("");
  const [pending, setPending] = useState([]);
  const [approvals, setApprovals] = useState([]);
  const [govNote, setGovNote] = useState("");

  const load = () => {
    window
      .fetch(`${API}/operating/overview`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setOverview)
      .catch(() => setOverview(null));
    window
      .fetch(`${API}/operating/daily-brief`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setBrief)
      .catch(() => setBrief(null));
    window
      .fetch(`${API}/governance/pending`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setPending(d.items || []))
      .catch(() => setPending([]));
    window
      .fetch(`${API}/governance/approvals`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setApprovals(d.items || []))
      .catch(() => setApprovals([]));
  };

  useEffect(() => {
    load();
  }, []);

  const decideGate = async (item, status = "approved") => {
    try {
      await window.fetch(`${API}/governance/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          gate: item.gate,
          target_id: item.target_id || item.production_id,
          note: govNote,
          actor: "command-centre",
          status,
        }),
      });
      setToast(status === "approved" ? "Gate approved." : "Gate rejected.");
      setGovNote("");
      load();
    } catch {
      setToast("Could not update gate.");
    }
  };
  const createPlan = async () => {
    if (!title.trim()) {
      setToast("Name the plan first.");
      return;
    }
    try {
      await window.fetch(`${API}/operating/plans`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          project: project.trim() || null,
          goal: goal.trim() || null,
          owner: "Command Centre",
        }),
      });
      setTitle("");
      setGoal("");
      setToast("Operating plan created.");
      load();
    } catch {
      setToast("Could not create plan.");
    }
  };
  const updateTask = async (task, status) => {
    try {
      await window.fetch(`${API}/operating/tasks/${task.task_id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      load();
    } catch {
      setToast("Could not update task.");
    }
  };
  const addMemory = async () => {
    if (!project.trim() || !memory.trim()) {
      setToast("Project and memory are required.");
      return;
    }
    try {
      await window.fetch(`${API}/operating/project-memory`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project: project.trim(),
          content: memory.trim(),
          source: "command-centre",
        }),
      });
      setMemory("");
      setToast("Project memory saved.");
      load();
    } catch {
      setToast("Could not save memory.");
    }
  };
  const syncProductions = async () => {
    try {
      const r = await window.fetch(`${API}/operating/sync-productions`, { method: "POST" });
      const d = await r.json();
      setToast(`${(d.items || []).length} production task(s) synced.`);
      load();
    } catch {
      setToast("Could not sync production tasks.");
    }
  };

  const stats = overview?.stats || {};
  return (
    <div className="view-wrap">
      <div className="view-inner" style={{ maxWidth: 1180 }}>
        <ViewHead
          eyebrow="Autonomous operations"
          title="Operating layer."
          lede="Planner, task state, approvals, daily brief, and project memory for controlled autonomous work."
        />
        {toast && (
          <div
            className="card"
            role="status"
            aria-live="polite"
            style={{ marginTop: 18, background: "var(--pine-tint)", color: "var(--pine)", fontSize: 13 }}
          >
            {toast}
          </div>
        )}
        <div
          className="grid-4"
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(5,1fr)",
            gap: 14,
            marginTop: 24,
          }}
        >
          <MiniStat label="Active plans" value={stats.active_plans || 0} />
          <MiniStat label="Doing" value={stats.doing || 0} />
          <MiniStat label="Blocked" value={stats.blocked || 0} />
          <MiniStat label="Approvals" value={stats.waiting_approval || 0} />
          <MiniStat label="Productions" value={stats.production_tasks || 0} />
        </div>
        <div className="card" style={{ marginTop: 16 }}>
          <div className="sec-h">
            <span className="t">Daily brief</span>
            <span className="x">{brief?.date || "today"}</span>
          </div>
          <div style={{ fontSize: 15, fontWeight: 650, color: "var(--ink)", lineHeight: 1.45 }}>
            {brief?.summary || "No daily brief loaded."}
          </div>
        </div>
        <TodayCard today={brief?.today} onChange={load} />
        <div className="grid-2" style={{ marginTop: 16, alignItems: "start" }}>
          <div className="card">
            <div className="sec-h">
              <span className="t">Operating plans</span>
              <span className="x">{(overview?.plans || []).length}</span>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 130px",
                gap: 8,
                marginBottom: 8,
              }}
            >
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Plan title"
                style={{
                  background: "var(--surface-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                  padding: "8px 9px",
                  fontSize: 12,
                  color: "var(--ink)",
                }}
              />
              <input
                value={project}
                onChange={(e) => setProject(e.target.value)}
                placeholder="Project"
                style={{
                  background: "var(--surface-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                  padding: "8px 9px",
                  fontSize: 12,
                  color: "var(--ink)",
                }}
              />
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr auto",
                gap: 8,
                marginBottom: 12,
              }}
            >
              <input
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                placeholder="Goal"
                style={{
                  background: "var(--surface-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                  padding: "8px 9px",
                  fontSize: 12,
                  color: "var(--ink)",
                }}
              />
              <button
                type="button"
                onClick={createPlan}
                style={{
                  background: "var(--pine)",
                  border: "none",
                  color: "#fff",
                  borderRadius: 8,
                  padding: "8px 12px",
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Create
              </button>
            </div>
            {(overview?.plans || []).map((p) => (
              <div key={p.plan_id} className="kv">
                <span>
                  <b>{p.title}</b>
                  <span className="mini" style={{ marginLeft: 8 }}>
                    {p.project || "no project"}
                  </span>
                </span>
                <span className="stag st-warn">{p.status}</span>
              </div>
            ))}
          </div>
          <div className="card">
            <div className="sec-h">
              <span className="t">Task state</span>
              <span className="x">{(overview?.tasks || []).length}</span>
            </div>
            {(overview?.tasks || []).slice(0, 12).map((t) => (
              <div key={t.task_id} className="kv" style={{ alignItems: "center" }}>
                <span style={{ minWidth: 0 }}>
                  <b>{t.title}</b>
                  <div className="mini">
                    {t.type} · {t.assignee || "unassigned"} · priority {t.priority}
                  </div>
                </span>
                <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <span
                    className={
                      "stag " +
                      (t.status === "done"
                        ? "st-good"
                        : t.status === "blocked" || t.status === "waiting_approval"
                          ? "st-warn"
                          : "st-mute")
                    }
                  >
                    {t.status}
                  </span>
                  {t.status !== "done" && (
                    <button
                      type="button"
                      onClick={() => updateTask(t, "done")}
                      style={{
                        background: "var(--surface-2)",
                        border: "1px solid var(--line)",
                        color: "var(--pine)",
                        borderRadius: 8,
                        padding: "5px 8px",
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      Done
                    </button>
                  )}
                </span>
              </div>
            ))}
          </div>
        </div>
        <div className="card" style={{ marginTop: 16 }}>
          <div className="sec-h">
            <span className="t">Production next-actions</span>
            <span className="x">{(overview?.production_tasks || []).length}</span>
          </div>
          <button
            type="button"
            onClick={syncProductions}
            style={{
              background: "var(--surface-2)",
              border: "1px solid var(--line)",
              color: "var(--pine)",
              borderRadius: 8,
              padding: "7px 11px",
              fontSize: 12,
              fontWeight: 600,
              cursor: "pointer",
              marginBottom: 10,
            }}
          >
            Sync productions
          </button>
          {(overview?.production_tasks || []).length === 0 && (
            <div className="mini">No production tasks are queued.</div>
          )}
          {(overview?.production_tasks || []).slice(0, 10).map((t) => {
            const p = (t.meta || {}).production || {};
            return (
              <div key={t.task_id} className="kv" style={{ alignItems: "center" }}>
                <span style={{ minWidth: 0 }}>
                  <b>{t.title}</b>
                  <div className="mini">
                    {p.state || "production"} · {p.format || "format"} · assets{" "}
                    {p.asset_status || "none"} · {p.confidence || "Low"} confidence
                  </div>
                </span>
                <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <span className="stag st-warn">P{p.priority_score || t.priority}</span>
                  <span className={"stag " + (t.status === "doing" ? "st-good" : "st-mute")}>
                    {t.status}
                  </span>
                  {t.status !== "done" && (
                    <button
                      type="button"
                      onClick={() => updateTask(t, "done")}
                      style={{
                        background: "var(--surface-2)",
                        border: "1px solid var(--line)",
                        color: "var(--pine)",
                        borderRadius: 8,
                        padding: "5px 8px",
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      Done
                    </button>
                  )}
                </span>
              </div>
            );
          })}
        </div>
        <div className="card" style={{ marginTop: 16 }}>
          <div className="sec-h">
            <span className="t">Project memory</span>
            <span className="x">{(overview?.project_memory || []).length}</span>
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "180px 1fr auto",
              gap: 8,
              marginBottom: 12,
            }}
          >
            <input
              value={project}
              onChange={(e) => setProject(e.target.value)}
              placeholder="Project"
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            />
            <input
              value={memory}
              onChange={(e) => setMemory(e.target.value)}
              placeholder="Remember this for the project"
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            />
            <button
              type="button"
              onClick={addMemory}
              style={{
                background: "var(--pine)",
                border: "none",
                color: "#fff",
                borderRadius: 8,
                padding: "8px 12px",
                fontSize: 12,
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              Save
            </button>
          </div>
          {(overview?.project_memory || []).map((m) => (
            <div key={m.memory_id} className="kv">
              <span>
                <b>{m.project}</b>
                <div className="mini" style={{ whiteSpace: "normal" }}>
                  {m.content}
                </div>
              </span>
              <span className="mini">{m.source}</span>
            </div>
          ))}
        </div>
        <div className="grid-2" style={{ marginTop: 16, alignItems: "start" }}>
          <div className="card">
            <div className="sec-h">
              <span className="t">Pending approvals</span>
              <span className="x">{pending.length}</span>
            </div>
            <input
              value={govNote}
              onChange={(e) => setGovNote(e.target.value)}
              placeholder="Approval note"
              style={{
                width: "100%",
                boxSizing: "border-box",
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                marginBottom: 12,
                color: "var(--ink)",
              }}
            />
            {pending.length === 0 && <div className="mini">No gates are waiting.</div>}
            {pending.map((p, i) => (
              <div
                key={`${p.gate}-${p.target_id}-${i}`}
                className="kv"
                style={{ alignItems: "center" }}
              >
                <span style={{ minWidth: 0 }}>
                  <span className="stag st-warn">{p.gate}</span>
                  <span style={{ marginLeft: 8, fontWeight: 600, color: "var(--ink)" }}>
                    {p.title || p.target_id}
                  </span>
                  <div className="mini" style={{ marginTop: 3 }}>
                    {p.reason} · {p.state || "adapter spend"}
                  </div>
                  {p.qa && (
                    <div className="mini" style={{ marginTop: 3, whiteSpace: "normal" }}>
                      <b>QA review:</b> {p.qa}
                    </div>
                  )}
                </span>
                <span style={{ display: "flex", gap: 6 }}>
                  <button
                    type="button"
                    onClick={() => decideGate(p, "approved")}
                    style={{
                      background: "var(--pine)",
                      border: "none",
                      color: "#fff",
                      borderRadius: 8,
                      padding: "6px 9px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    onClick={() => decideGate(p, "rejected")}
                    style={{
                      background: "var(--surface-2)",
                      border: "1px solid var(--line)",
                      color: "var(--muted)",
                      borderRadius: 8,
                      padding: "6px 9px",
                      fontSize: 12,
                      cursor: "pointer",
                    }}
                  >
                    Reject
                  </button>
                </span>
              </div>
            ))}
          </div>
          <div className="card">
            <div className="sec-h">
              <span className="t">Approval history</span>
              <span className="x">{approvals.length}</span>
            </div>
            {approvals.length === 0 && <div className="mini">No approvals recorded yet.</div>}
            {approvals.map((a) => (
              <div key={a.id} className="kv">
                <span style={{ minWidth: 0 }}>
                  <span className={"stag " + (a.status === "approved" ? "st-good" : "st-fail")}>
                    {a.status}
                  </span>
                  <span style={{ marginLeft: 8, fontWeight: 600, color: "var(--ink)" }}>
                    {a.gate}
                  </span>
                  <div className="mini" style={{ marginTop: 3 }}>
                    {a.target_id} · {a.actor || "unknown"} · {a.at}
                  </div>
                  {a.note && (
                    <div className="mini" style={{ marginTop: 3, whiteSpace: "normal" }}>
                      {a.note}
                    </div>
                  )}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
