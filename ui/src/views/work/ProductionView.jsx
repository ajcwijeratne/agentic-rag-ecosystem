import React, { useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

const SEED_PRODUCTION = {
  Ideas: [
    {
      t: "Create a LinkedIn short from this week's sector notes",
      p: "linkedin_short",
      m: "idea",
      next_action: "Build brief",
      gate_status: "clear",
      asset_status: "none",
      confidence: "Low",
      priority: 52,
    },
  ],
  Drafting: [],
  "In Production": [],
  Review: [],
  Published: [],
};

export function ProductionView() {
  const [cols, setCols] = useState(null);
  const [intelPanel, setIntelPanel] = useState(null);
  const [selected, setSelected] = useState(null);
  const [toast, setToast] = useState("");
  const [mediaPlan, setMediaPlan] = useState(null);
  const [mediaBusy, setMediaBusy] = useState("");
  const [title, setTitle] = useState("");
  const [project, setProject] = useState("");
  const [format, setFormat] = useState("linkedin_short");
  const [moveTo, setMoveTo] = useState("draft");

  const loadBoard = () =>
    window
      .fetch(`${API}/production/board`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setCols)
      .catch(() => {
        markSample("Production");
        setCols(SEED_PRODUCTION);
      });
  const loadIntel = () =>
    window
      .fetch(`${API}/production/intelligence`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setIntelPanel)
      .catch(() => setIntelPanel(null));

  useEffect(() => {
    loadBoard();
    loadIntel();
  }, []);

  const inspect = (id) => {
    if (!id) return;
    window
      .fetch(`${API}/production/${id}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((p) => {
        setSelected(p);
        setMoveTo(p.state || "draft");
        setMediaPlan(null);
      })
      .catch(() => setToast("Could not load production."));
  };
  const create = async () => {
    if (!title.trim()) {
      setToast("Name the production first.");
      return;
    }
    try {
      const r = await window.fetch(`${API}/production`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          project: project.trim() || null,
          format,
          owner: "Command Centre",
        }),
      });
      const p = await r.json();
      setSelected(p);
      setTitle("");
      setProject("");
      setToast("Production created.");
      loadBoard();
      loadIntel();
    } catch {
      setToast("Could not create production.");
    }
  };
  const advance = async () => {
    if (!selected) return;
    setToast("Advancing production...");
    try {
      const r = await window.fetch(
        `${API}/production/${selected.production_id}/advance?actor=command-centre`,
        { method: "POST" }
      );
      const d = await r.json();
      if (d.blocked) {
        setToast(`Blocked by ${d.gate}.`);
        setSelected(d.production);
      } else {
        setSelected(d.production);
        setToast("Production advanced.");
      }
      loadBoard();
      loadIntel();
    } catch {
      setToast("Could not advance production.");
    }
  };
  const runAction = async (action) => {
    if (!selected) return;
    setToast("Running production action...");
    try {
      const r = await window.fetch(`${API}/production/${selected.production_id}/action`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, actor: "command-centre" }),
      });
      const d = await r.json();
      if (d.blocked) {
        setToast(`Blocked by ${d.gate}.`);
        setSelected(d.production);
      } else if (!r.ok) {
        setToast(d.detail || "Could not run action.");
      } else {
        setSelected(d.production);
        setToast(`${d.action?.label || "Action"} complete.`);
      }
      loadBoard();
      loadIntel();
    } catch {
      setToast("Could not run action.");
    }
  };
  const move = async () => {
    if (!selected) return;
    try {
      const r = await window.fetch(`${API}/production/${selected.production_id}/transition`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to_state: moveTo,
          note: "Manual Command Centre move",
          actor: "command-centre",
        }),
      });
      const d = await r.json();
      if (d.blocked) {
        setToast(`Blocked by ${d.gate}.`);
        setSelected(d.production);
      } else {
        setSelected(d);
        setToast("Production moved.");
      }
      loadBoard();
      loadIntel();
    } catch {
      setToast("Could not move production.");
    }
  };
  const handoff = async () => {
    if (!selected) return;
    setToast("Creating deliverable handoff...");
    try {
      const r = await window.fetch(`${API}/production/${selected.production_id}/handoff`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ actor: "command-centre", note: "Created from Production detail" }),
      });
      const d = await r.json();
      if (!r.ok) {
        setToast(d.detail || "Could not create handoff.");
        return;
      }
      setSelected(d.production);
      setToast(`Deliverable created: ${d.deliverable?.path || "saved"}`);
      loadBoard();
      loadIntel();
    } catch {
      setToast("Could not create handoff.");
    }
  };
  const previewMediaPlan = async () => {
    if (!selected) return;
    setMediaBusy("preview");
    try {
      const r = await window.fetch(
        `${API}/production/${selected.production_id}/generate-plan`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ dry_run: true, include_video: true, actor: "command-centre" }),
        }
      );
      const d = await r.json();
      if (!r.ok) {
        setToast(d.detail || "Could not preview media plan.");
      } else {
        setMediaPlan(d);
        setToast(`${(d.jobs || []).length} media job(s) planned.`);
      }
    } catch {
      setToast("Could not preview media plan.");
    } finally {
      setMediaBusy("");
    }
  };
  const generateMediaPlan = async () => {
    if (!selected) return;
    setMediaBusy("generate");
    try {
      const r = await window.fetch(
        `${API}/production/${selected.production_id}/generate-plan`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ include_video: false, actor: "command-centre" }),
        }
      );
      const d = await r.json();
      if (!r.ok) {
        setToast(d.detail || "Could not generate media.");
      } else {
        setMediaPlan(d);
        setSelected(d.production);
        setToast(`${(d.results || []).length} media result(s) returned.`);
        loadBoard();
        loadIntel();
      }
    } catch {
      setToast("Could not generate media.");
    } finally {
      setMediaBusy("");
    }
  };
  const generateRender = async () => {
    if (!selected) return;
    setMediaBusy("render");
    try {
      const r = await window.fetch(`${API}/production/${selected.production_id}/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ capability: "video", meta: { actor: "command-centre" } }),
      });
      const d = await r.json();
      if (!r.ok) {
        setToast(d.detail || "Could not generate render.");
      } else {
        setMediaPlan({
          jobs: [{ capability: "video", brief: { template: selected.format } }],
          results: [d.generation],
        });
        setSelected(d.production);
        setToast(`Render ${d.generation?.status || "returned"}.`);
        loadBoard();
        loadIntel();
      }
    } catch {
      setToast("Could not generate render.");
    } finally {
      setMediaBusy("");
    }
  };

  const order = ["Ideas", "Drafting", "In Production", "Review", "Published"];
  const states = [
    "idea",
    "brief",
    "research",
    "outline",
    "draft",
    "asset_plan",
    "render",
    "review",
    "publish",
    "measure",
  ];
  const formats = [
    "linkedin_short",
    "explainer_carousel",
    "talking_head_clip",
    "policy_briefing",
    "course_teaser",
    "proposal_walkthrough",
  ];
  const prodActions = [
    ["brief", "Build brief", "idea"],
    ["research", "Gather research", "brief"],
    ["outline", "Create outline", "research"],
    ["draft", "Draft script", "outline"],
    ["assets", "Plan assets", "draft"],
    ["render", "Prepare render", "asset_plan"],
    ["review", "Move to review", "render"],
    ["publish", "Approve publish", "review"],
    ["measure", "Record measures", "publish"],
  ];
  const intel = selected?.intelligence || {};
  const sliceReady = (k) => selected && selected[k] && Object.keys(selected[k] || {}).length;
  const fmtTime = (s) =>
    s
      ? new Date(s).toLocaleString([], {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        })
      : "no activity";

  return (
    <div className="view-wrap">
      <div className="view-inner" style={{ maxWidth: 1180 }}>
        <ViewHead
          eyebrow="Content Studio"
          title="Production board."
          lede="Agent-led productions from idea through publish, with approval gates shown before anything goes live."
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
        <div className="card" style={{ marginTop: 20 }}>
          <div className="sec-h">
            <span className="t">Create production</span>
            <span className="x">Phase 3</span>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1.5fr 150px 190px auto", gap: 8 }}>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Production title"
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
            <select
              value={format}
              onChange={(e) => setFormat(e.target.value)}
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            >
              {formats.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={create}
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
        </div>
        <div
          className="grid-2"
          style={{
            marginTop: 16,
            alignItems: "start",
            gridTemplateColumns: "minmax(0,1.7fr) minmax(300px,.8fr)",
          }}
        >
          <div className="kan" style={{ gridTemplateColumns: "repeat(5,1fr)" }}>
            {order.map((k) => (
              <div key={k} className="kan-col">
                <div className="kan-h">
                  <span>{k}</span>
                  <span>{(((cols || {})[k]) || []).length}</span>
                </div>
                {(((cols || {})[k]) || []).map((c, i) => (
                  <div
                    key={i}
                    className="kan-card"
                    role={c.production_id ? "button" : undefined}
                    tabIndex={c.production_id ? 0 : undefined}
                    onClick={() => inspect(c.production_id)}
                    onKeyDown={(e) => {
                      if (c.production_id && (e.key === "Enter" || e.key === " ")) {
                        e.preventDefault();
                        inspect(c.production_id);
                      }
                    }}
                    style={{ cursor: c.production_id ? "pointer" : "default" }}
                  >
                    <div style={{ fontSize: 13, fontWeight: 500, color: "var(--ink)", lineHeight: 1.4 }}>
                      {c.t || c.title}
                    </div>
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        marginTop: 9,
                      }}
                    >
                      <span className="tagx">{c.p || c.cap}</span>
                      <span className={"stag " + (c.st || "st-mute")}>{c.status || c.m}</span>
                    </div>
                    <div className="sticky" style={{ marginTop: 9, fontSize: 11, lineHeight: 1.35 }}>
                      {c.next_action || "Review production"}
                    </div>
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "1fr 1fr",
                        gap: 6,
                        marginTop: 8,
                      }}
                    >
                      <span className={"stag " + (c.gate_status === "blocked" ? "st-fail" : "st-good")}>
                        {c.gate_status || "clear"}
                      </span>
                      <span className="stag st-mute">assets {c.asset_status || "none"}</span>
                      <span className="stag st-mute">{c.confidence || "Low"} confidence</span>
                      <span className="stag st-warn">P{c.priority || 1}</span>
                    </div>
                    {c.meta && (
                      <div className="mini" style={{ marginTop: 8 }}>
                        {c.meta}
                      </div>
                    )}
                    {c.updated_at && (
                      <div className="mini" style={{ marginTop: 5 }}>
                        Updated {fmtTime(c.updated_at)}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="card">
            <div className="sec-h">
              <span className="t">System intelligence</span>
              <span className="x">{intelPanel?.summary?.active || 0} active</span>
            </div>
            {intelPanel?.next_best && (
              <div className="sticky" style={{ fontSize: 12, lineHeight: 1.45, marginBottom: 10 }}>
                <strong>{intelPanel.next_best.next_action}</strong>
                <div className="mini" style={{ marginTop: 4 }}>
                  {intelPanel.next_best.title} · P{intelPanel.next_best.priority}
                </div>
              </div>
            )}
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 1fr",
                gap: 7,
                marginBottom: 12,
              }}
            >
              <span className="stag st-warn">blocked {intelPanel?.summary?.blocked || 0}</span>
              <span className="stag st-mute">evidence {intelPanel?.summary?.weak_evidence || 0}</span>
              <span className="stag st-mute">assets {intelPanel?.summary?.asset_gaps || 0}</span>
              <span className="stag st-good">media {intelPanel?.summary?.ready_to_generate || 0}</span>
              <span className="stag st-good">ready {intelPanel?.summary?.ready_actions || 0}</span>
            </div>
            {(intelPanel?.daily_run || []).slice(0, 4).map((r, i) => (
              <div key={`${r.title}-${i}`} className="kv">
                <span style={{ minWidth: 0 }}>
                  <b>{r.title}</b>
                  <div className="mini" style={{ whiteSpace: "normal" }}>
                    {r.detail}
                  </div>
                </span>
                <span className="stag st-mute">{r.type}</span>
              </div>
            ))}
            <div className="sec-h" style={{ marginTop: 14 }}>
              <span className="t">Production detail</span>
              <span className="x">{selected?.state || "none"}</span>
            </div>
            {!selected && (
              <div className="mini">Select a production card to inspect and run it.</div>
            )}
            {selected && (
              <>
                <div style={{ fontSize: 17, fontWeight: 700, color: "var(--ink)", lineHeight: 1.25 }}>
                  {selected.title}
                </div>
                <div className="mini" style={{ marginTop: 4 }}>
                  {selected.format} · {selected.project || "no project"} · {selected.production_id}
                </div>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1fr 1fr",
                    gap: 8,
                    marginTop: 12,
                  }}
                >
                  <div className="kv">
                    <span>Priority</span>
                    <span className="mini">{intel.priority || 1}/100</span>
                  </div>
                  <div className="kv">
                    <span>Confidence</span>
                    <span className="mini">{intel.confidence || "Low"}</span>
                  </div>
                  <div className="kv">
                    <span>Gate</span>
                    <span className={"stag " + (intel.gate_status === "blocked" ? "st-fail" : "st-good")}>
                      {intel.gate_status || "clear"}
                    </span>
                  </div>
                  <div className="kv">
                    <span>Assets</span>
                    <span className="mini">{intel.asset_status || "none"}</span>
                  </div>
                </div>
                <div className="sec-h" style={{ marginTop: 14 }}>
                  <span className="t">Recommended next move</span>
                  <span className="x">{intel.next_actor || "operator"}</span>
                </div>
                <div className="sticky" style={{ fontSize: 12, lineHeight: 1.45 }}>
                  <strong>{intel.next_action || "Review production"}</strong>
                  <div className="mini" style={{ marginTop: 4 }}>
                    {intel.next_reason || "Check the production state."}
                  </div>
                </div>
                {(intel.pending_gates || []).length > 0 && (
                  <div style={{ marginTop: 10 }}>
                    {(intel.pending_gates || []).map((g, i) => (
                      <div key={`${g.gate}-${i}`} className="kv">
                        <span>{g.gate}</span>
                        <span className="mini">{g.reason}</span>
                      </div>
                    ))}
                  </div>
                )}
                <div className="sec-h" style={{ marginTop: 14 }}>
                  <span className="t">Workflow actions</span>
                  <span className="x">Content rhythm</span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 7 }}>
                  {prodActions.map(([key, label, from]) => {
                    const active = selected.state === from;
                    return (
                      <button
                        key={key}
                        type="button"
                        onClick={() => runAction(key)}
                        disabled={!active}
                        style={{
                          background: active ? "var(--pine)" : "var(--surface-2)",
                          border: "1px solid " + (active ? "var(--pine)" : "var(--line)"),
                          color: active ? "#fff" : "var(--muted-2)",
                          borderRadius: 8,
                          padding: "7px 9px",
                          fontSize: 12,
                          fontWeight: 600,
                          cursor: active ? "pointer" : "default",
                          textAlign: "left",
                        }}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
                <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    onClick={advance}
                    style={{
                      background: "var(--pine)",
                      border: "none",
                      color: "#fff",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    Advance
                  </button>
                  <select
                    value={moveTo}
                    onChange={(e) => setMoveTo(e.target.value)}
                    style={{
                      background: "var(--surface-2)",
                      border: "1px solid var(--line)",
                      borderRadius: 8,
                      padding: "7px 9px",
                      fontSize: 12,
                      color: "var(--ink)",
                    }}
                  >
                    {states.map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={move}
                    style={{
                      background: "var(--surface-2)",
                      border: "1px solid var(--line)",
                      color: "var(--pine)",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    Move
                  </button>
                  <button
                    type="button"
                    onClick={handoff}
                    disabled={!["publish", "measure"].includes(selected.state)}
                    style={{
                      background: ["publish", "measure"].includes(selected.state)
                        ? "var(--gold-tint)"
                        : "var(--surface-2)",
                      border:
                        "1px solid " +
                        (["publish", "measure"].includes(selected.state)
                          ? "rgba(244,178,63,.45)"
                          : "var(--line)"),
                      color: ["publish", "measure"].includes(selected.state)
                        ? "var(--gold-soft)"
                        : "var(--muted-2)",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: ["publish", "measure"].includes(selected.state)
                        ? "pointer"
                        : "default",
                    }}
                  >
                    Handoff
                  </button>
                </div>
                <div className="sec-h" style={{ marginTop: 14 }}>
                  <span className="t">Media tools</span>
                  <span className="x">{(selected.linked_assets || []).length} linked</span>
                </div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    onClick={previewMediaPlan}
                    disabled={Boolean(mediaBusy)}
                    style={{
                      background: "var(--surface-2)",
                      border: "1px solid var(--line)",
                      color: "var(--pine)",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: mediaBusy ? "default" : "pointer",
                    }}
                  >
                    Preview plan
                  </button>
                  <button
                    type="button"
                    onClick={generateMediaPlan}
                    disabled={Boolean(mediaBusy)}
                    style={{
                      background: "var(--pine)",
                      border: "none",
                      color: "#fff",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: mediaBusy ? "default" : "pointer",
                    }}
                  >
                    Generate media
                  </button>
                  <button
                    type="button"
                    onClick={generateRender}
                    disabled={Boolean(mediaBusy)}
                    style={{
                      background: "var(--gold-tint)",
                      border: "1px solid rgba(244,178,63,.45)",
                      color: "var(--gold-soft)",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: mediaBusy ? "default" : "pointer",
                    }}
                  >
                    Generate render
                  </button>
                </div>
                {mediaBusy && (
                  <div className="mini" style={{ marginTop: 8 }}>
                    Media tools running: {mediaBusy}
                  </div>
                )}
                {(mediaPlan?.jobs || []).length > 0 && (
                  <div style={{ marginTop: 10 }}>
                    {(mediaPlan.jobs || []).slice(0, 4).map((j, i) => (
                      <div key={`${j.capability}-${i}`} className="kv">
                        <span style={{ minWidth: 0 }}>
                          <span className="stag st-mute">{j.capability}</span>
                          <div className="mini" style={{ marginTop: 3, whiteSpace: "normal" }}>
                            {j.brief?.prompt ||
                              j.brief?.text ||
                              j.brief?.title ||
                              j.source ||
                              "planned job"}
                          </div>
                        </span>
                      </div>
                    ))}
                  </div>
                )}
                {(mediaPlan?.results || []).length > 0 && (
                  <div style={{ marginTop: 10 }}>
                    {(mediaPlan.results || []).slice(0, 4).map((r, i) => (
                      <div key={`${r.asset_id || r.status}-${i}`} className="kv">
                        <span style={{ minWidth: 0 }}>
                          <span
                            className={
                              "stag " +
                              (r.status === "completed"
                                ? "st-good"
                                : r.status === "blocked"
                                  ? "st-warn"
                                  : "st-mute")
                            }
                          >
                            {r.status || "returned"}
                          </span>
                          <span style={{ marginLeft: 8, fontWeight: 600, color: "var(--ink)" }}>
                            {r.asset_id || r.capability || "media result"}
                          </span>
                          {r.reason && (
                            <div className="mini" style={{ marginTop: 3, whiteSpace: "normal" }}>
                              {r.reason}
                            </div>
                          )}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
                {(selected.linked_assets || []).length > 0 && (
                  <div style={{ marginTop: 10, display: "flex", gap: 6, flexWrap: "wrap" }}>
                    {(selected.linked_assets || []).slice(0, 8).map((a) => (
                      <span key={a} className="stag st-good">
                        {a}
                      </span>
                    ))}
                  </div>
                )}
                <div style={{ marginTop: 14, display: "grid", gap: 8 }}>
                  {["brief", "research", "script", "asset_plan", "edit_plan", "review"].map((k) => (
                    <div key={k} className="kv">
                      <span>{k}</span>
                      <span className={"stag " + (sliceReady(k) ? "st-good" : "st-mute")}>
                        {sliceReady(k) ? "ready" : "empty"}
                      </span>
                    </div>
                  ))}
                </div>
                <div className="sec-h" style={{ marginTop: 14 }}>
                  <span className="t">Events</span>
                  <span className="x">{(selected.events || []).length}</span>
                </div>
                <div style={{ maxHeight: 190, overflow: "auto" }}>
                  {(selected.events || [])
                    .slice()
                    .reverse()
                    .map((e) => (
                      <div
                        key={e.id}
                        className="mini"
                        style={{ padding: "6px 0", borderBottom: "1px solid var(--line)" }}
                      >
                        {e.from_state || "start"} {"->"} {e.to_state} · {e.actor}
                      </div>
                    ))}
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
