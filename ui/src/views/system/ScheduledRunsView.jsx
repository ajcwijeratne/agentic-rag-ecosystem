import React, { useEffect, useState } from "react";
import { API } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

const SCHED_SRC = {
  daemon: "daemon",
  n8n: "n8n",
  "task-scheduler": "Task Scheduler",
  systemd: "systemd",
  registry: "registry",
};

export function ScheduledRunsView() {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    window
      .fetch(`${API}/schedule/list`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setRows(d.items || d))
      .catch(() => {
        setErr(true);
        setRows([]);
      });
  }, []);
  return (
    <div className="view-wrap">
      <div className="view-inner">
        <ViewHead
          eyebrow="Automation"
          title="Scheduled runs."
          lede="Everything that runs on its own, read live from the daemon, n8n and the OS scheduler. Last result, next run, and anything that needs a look."
        />
        <div className="card" style={{ marginTop: 24, padding: "4px 20px" }}>
          {rows === null && (
            <p className="mini" style={{ padding: "14px 0" }}>
              Reading schedulers…
            </p>
          )}
          {err && (
            <p className="mini" style={{ padding: "14px 0" }}>
              Couldn&rsquo;t reach the orchestrator, so no schedule state is shown.
            </p>
          )}
          {(rows || []).map((r, i) => (
            <div key={i} className="kv" style={{ alignItems: "center" }} title={r.detail || ""}>
              <span style={{ minWidth: 0 }}>
                <span style={{ color: "var(--ink)", fontWeight: 500 }}>{r.name}</span>
                <span className="mini" style={{ marginLeft: 10 }}>
                  {r.when}
                </span>
                {r.source && (
                  <span className="mini" style={{ marginLeft: 10, opacity: 0.7 }}>
                    · {SCHED_SRC[r.source] || r.source}
                  </span>
                )}
              </span>
              <span style={{ display: "flex", gap: 14, alignItems: "center" }}>
                {r.last && (
                  <span className="mini">
                    last{" "}
                    {new Date(r.last).toLocaleString([], {
                      day: "numeric",
                      month: "short",
                      hour: "numeric",
                      minute: "2-digit",
                    })}
                  </span>
                )}
                <span className="mini">next {r.next}</span>
                <span className={"stag " + r.st}>{r.stl}</span>
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
