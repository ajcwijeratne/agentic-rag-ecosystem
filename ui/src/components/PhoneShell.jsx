import React from "react";
import { JOB_ICONS, JOBS, jobOf } from "../context.jsx";

export function PhoneTabs({ view, docOpen, setDocOpen, badge, goJob }) {
  const active = docOpen ? "work" : jobOf(view).key;
  return (
    <nav className="phone-tabs" aria-label="Main">
      {JOBS.map((j) => (
        <button
          key={j.key}
          type="button"
          className={"phone-tab" + (active === j.key ? " on" : "")}
          onClick={() => {
            setDocOpen(false);
            goJob(j.key);
          }}
          aria-current={active === j.key ? "page" : undefined}
        >
          {JOB_ICONS[j.key]}
          <span>{j.label}</span>
          {j.key === "approve" && badge > 0 ? (
            <span className="badge">{badge > 99 ? "99+" : badge}</span>
          ) : null}
        </button>
      ))}
    </nav>
  );
}

export function JobTabs({ view, setView, docOpen, setDocOpen }) {
  const job = jobOf(view);
  return (
    <div className="job-tabs" role="tablist" aria-label={job.label}>
      {job.tabs.map(([v, l]) => {
        const on =
          v === "outputs" ? docOpen : view === v && !(docOpen && job.key === "work");
        return (
          <button
            key={v}
            type="button"
            role="tab"
            aria-selected={on}
            className={"job-tab" + (on ? " on" : "")}
            onClick={() => {
              if (v === "outputs") {
                setDocOpen((o) => !o);
                return;
              }
              setDocOpen(false);
              setView(v);
            }}
          >
            {l}
          </button>
        );
      })}
    </div>
  );
}
