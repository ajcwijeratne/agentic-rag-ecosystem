import React, { useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { fmtCost, fmtDate, fmtMs, MiniStat, ViewHead } from "../../components/Shared.jsx";

const SEED_QUALITY = {
  traces: {
    total: 0,
    avg_latency_ms: 0,
    avg_cost_usd: 0,
    avg_confidence: 0,
    citation_rate: 0,
    error_rate: 0,
    providers: [],
    agents: [],
    top_errors: [],
  },
  latest_eval: null,
  eval_runs: [],
  recommendations: ["Run the offline routing eval to establish a quality baseline."],
};

const pct = (v) => `${Math.round((Number(v) || 0) * 100)}%`;

function QualityWorkQueue({ items, savingCase, onUpdate, onVerify, onTask, onOpenRun }) {
  const statuses = ["new", "triaged", "fixed", "verified"];
  const openItems = (items || []).filter((x) => x.status !== "verified");
  const grouped = statuses.reduce(
    (acc, s) => ({ ...acc, [s]: (items || []).filter((x) => x.status === s) }),
    {}
  );
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="sec-h">
        <span className="t">Quality work queue</span>
        <span className="x">{openItems.length} open</span>
      </div>
      {openItems.length === 0 && (
        <div className="mini">
          No open eval issues. Fresh failures will appear here after the next eval run.
        </div>
      )}
      <div className="kan" style={{ gridTemplateColumns: "repeat(4,1fr)" }}>
        {statuses.map((s) => (
          <div key={s} className="kan-col">
            <div className="kan-h">
              <span>{s}</span>
              <span>{grouped[s].length}</span>
            </div>
            {grouped[s].slice(0, 8).map((c) => (
              <div key={`${c.suite}:${c.case_id}`} className="kan-card">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 8,
                    alignItems: "center",
                  }}
                >
                  <span style={{ fontSize: 13, fontWeight: 700, color: "var(--ink)" }}>
                    {c.case_id}
                  </span>
                  <span className="tagx">{Math.round((c.score || 0) * 100)}%</span>
                </div>
                <div className="mini" style={{ marginTop: 4 }}>
                  {c.suite} · {c.target || "untargeted"}
                </div>
                {(c.issues || [])[0] && (
                  <div
                    style={{
                      fontSize: 12,
                      color: "var(--muted)",
                      marginTop: 7,
                      lineHeight: 1.35,
                    }}
                  >
                    {(c.issues || [])[0]}
                  </div>
                )}
                {c.note && (
                  <div className="sticky" style={{ marginTop: 8, padding: 8, fontSize: 12 }}>
                    {c.note}
                  </div>
                )}
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1fr auto",
                    gap: 6,
                    marginTop: 9,
                  }}
                >
                  <select
                    value={c.status || "new"}
                    disabled={savingCase === `${c.suite}:${c.case_id}`}
                    onChange={(e) => onUpdate(c, { status: e.target.value })}
                    style={{
                      background: "var(--surface-2)",
                      border: "1px solid var(--line)",
                      borderRadius: 7,
                      padding: "5px 6px",
                      fontSize: 11,
                      color: "var(--ink)",
                      minWidth: 0,
                    }}
                  >
                    {statuses.map((x) => (
                      <option key={x} value={x}>
                        {x}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() =>
                      onTask(
                        `Quality eval ${c.case_id}: ${(c.issues || [])[0] || "review case"} #Product !high`
                      )
                    }
                    style={{
                      background: "var(--surface)",
                      border: "1px solid var(--line)",
                      color: "var(--pine)",
                      borderRadius: 7,
                      padding: "5px 7px",
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    Task
                  </button>
                </div>
                {c.status === "fixed" && (
                  <button
                    type="button"
                    onClick={() => onVerify(c)}
                    disabled={savingCase === `${c.suite}:${c.case_id}`}
                    style={{
                      background: "var(--pine)",
                      border: "none",
                      color: "#fff",
                      borderRadius: 7,
                      padding: "5px 7px",
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: "pointer",
                      marginTop: 7,
                      width: "100%",
                    }}
                  >
                    Re-run verification
                  </button>
                )}
                <input
                  defaultValue={c.note || ""}
                  placeholder="Note"
                  onBlur={(e) => {
                    if (e.target.value !== (c.note || "")) onUpdate(c, { note: e.target.value });
                  }}
                  style={{
                    background: "var(--surface-2)",
                    border: "1px solid var(--line)",
                    borderRadius: 7,
                    padding: "5px 7px",
                    fontSize: 11,
                    color: "var(--ink)",
                    width: "100%",
                    marginTop: 7,
                  }}
                />
                <button
                  type="button"
                  onClick={() => onOpenRun(c.latest_run_id)}
                  style={{
                    background: "none",
                    border: "none",
                    color: "var(--muted)",
                    fontSize: 11,
                    cursor: "pointer",
                    padding: "7px 0 0",
                  }}
                >
                  Open run
                </button>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

function TraceBars({ title, rows }) {
  const max = Math.max(...(rows || []).map((r) => r.count || 0), 1);
  return (
    <div style={{ marginBottom: 14 }}>
      <div className="mini" style={{ marginBottom: 6 }}>
        {title}
      </div>
      {(rows || []).slice(0, 4).map((r) => (
        <div key={r.name} style={{ marginBottom: 7 }}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              fontSize: 12,
              marginBottom: 3,
            }}
          >
            <span>{r.name}</span>
            <span className="mini">{r.count}</span>
          </div>
          <div className="bar">
            <i style={{ width: `${((r.count || 0) / max) * 100}%` }} />
          </div>
        </div>
      ))}
      {(!rows || rows.length === 0) && <div className="mini">No data yet.</div>}
    </div>
  );
}

const BENCH_LIVE_SERVICES = [
  ["qdrant", "Qdrant"],
  ["ollama", "Ollama"],
  ["orchestrator", "Orchestrator"],
  ["voice_service", "Voice"],
];

function EcosystemBenchmarkCard({
  report,
  loading,
  running,
  liveMode,
  onToggleLive,
  onRun,
  error,
}) {
  const routerAcc =
    typeof report?.router_accuracy === "number"
      ? report.router_accuracy
      : typeof report?.router?.accuracy === "number"
        ? report.router.accuracy
        : null;
  const recallAt5 =
    typeof report?.retrieval_recall_at_5 === "number"
      ? report.retrieval_recall_at_5
      : typeof report?.retrieval?.recall_at_5 === "number"
        ? report.retrieval.recall_at_5
        : null;
  const mrr =
    typeof report?.retrieval_mrr === "number"
      ? report.retrieval_mrr
      : typeof report?.retrieval?.mrr === "number"
        ? report.retrieval.mrr
        : null;
  const liveBlock = report && typeof report.live === "object" ? report.live : null;
  const stampText = report?.timestamp
    ? (() => {
        const d = new Date(report.timestamp);
        return Number.isNaN(d.getTime())
          ? String(report.timestamp)
          : d.toLocaleString("en-AU", {
              day: "numeric",
              month: "short",
              hour: "2-digit",
              minute: "2-digit",
            });
      })()
    : "";

  return (
    <div className="card" style={{ marginTop: 16 }} aria-label="Ecosystem Benchmark">
      <div
        className="sec-h"
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 12,
          flexWrap: "wrap",
        }}
      >
        <div>
          <span className="t">Ecosystem Benchmark</span>
          <span className="mini" style={{ marginLeft: 10 }}>
            {report
              ? `${report.mode || "offline"} · ${stampText}${
                  report.elapsed_ms ? ` · ${fmtMs(Math.round(report.elapsed_ms))}` : ""
                }`
              : loading
                ? "Loading latest snapshot..."
                : "No snapshot saved yet"}
          </span>
        </div>
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <label
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              fontSize: 12,
              color: "var(--muted)",
              cursor: running ? "default" : "pointer",
              userSelect: "none",
            }}
          >
            <input
              type="checkbox"
              checked={liveMode}
              disabled={running}
              onChange={(e) => onToggleLive(e.target.checked)}
            />
            Live probes
          </label>
          <button
            type="button"
            onClick={onRun}
            disabled={running}
            style={{
              background: running ? "var(--bg3)" : "var(--pine)",
              border: "none",
              color: "#fff",
              borderRadius: 9,
              padding: "8px 14px",
              fontSize: 12.5,
              fontWeight: 600,
              cursor: running ? "default" : "pointer",
              whiteSpace: "nowrap",
            }}
          >
            {running ? "Running benchmark..." : "Run Benchmark"}
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          style={{
            marginTop: 10,
            padding: "8px 11px",
            borderRadius: 8,
            border: "1px solid rgba(255,107,114,.35)",
            background: "rgba(255,107,114,.12)",
            color: "var(--coral)",
            fontSize: 12,
          }}
        >
          {error}
        </div>
      )}

      {!report ? (
        <div className="mini" style={{ marginTop: 8 }}>
          {loading
            ? "Checking logs/bench_latest.json..."
            : "Run the unified ecosystem benchmark to measure router accuracy, hybrid retrieval Recall@5 / MRR, and live service health."}
        </div>
      ) : (
        <>
          <div className="grid-3" style={{ marginTop: 12 }}>
            <MiniStat
              label={`Router accuracy (${report.router?.correct ?? 0}/${report.router?.total ?? 0})`}
              value={routerAcc !== null ? `${(routerAcc * 100).toFixed(1)}%` : "—"}
            />
            <MiniStat
              label={`Hybrid Recall@5 (${report.retrieval?.queries_total ?? 0} queries)`}
              value={recallAt5 !== null ? `${(recallAt5 * 100).toFixed(1)}%` : "—"}
            />
            <MiniStat
              label="Retrieval MRR"
              value={mrr !== null ? mrr.toFixed(3) : "—"}
            />
          </div>

          <div
            style={{
              display: "flex",
              gap: 8,
              flexWrap: "wrap",
              alignItems: "center",
              marginTop: 12,
            }}
            aria-label="Benchmark service status chips"
          >
            <span
              className={
                "stag " +
                (routerAcc !== null && routerAcc >= 0.9 ? "st-good" : "st-warn")
              }
            >
              Router {routerAcc !== null && routerAcc >= 0.9 ? "≥90%" : "<90%"}
            </span>
            <span
              className={
                "stag " +
                (recallAt5 !== null && recallAt5 >= 0.9 ? "st-good" : "st-warn")
              }
            >
              Recall@5 {recallAt5 !== null && recallAt5 >= 0.9 ? "≥90%" : "<90%"}
            </span>
            {BENCH_LIVE_SERVICES.map(([svcKey, svcLabel]) => {
              const svc = liveBlock ? liveBlock[svcKey] : null;
              const probed = Boolean(svc && typeof svc === "object" && "reachable" in svc);
              const ok = probed && Boolean(svc.reachable);
              const ms =
                probed && typeof svc.latency_ms === "number"
                  ? ` ${Math.round(svc.latency_ms)}ms`
                  : "";
              const cls = !probed ? "st-mute" : ok ? "st-good" : "st-fail";
              const stateText = !probed ? "not probed" : ok ? `online${ms}` : "unreachable";
              return (
                <span key={svcKey} className={"stag " + cls}>
                  {svcLabel}: {stateText}
                </span>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}

export function QualityView() {
  const [data, setData] = useState(null);
  const [queue, setQueue] = useState([]);
  const [running, setRunning] = useState(false);
  const [benchReport, setBenchReport] = useState(null);
  const [benchLoading, setBenchLoading] = useState(true);
  const [benchRunning, setBenchRunning] = useState(false);
  const [benchLive, setBenchLive] = useState(true);
  const [benchErr, setBenchErr] = useState("");
  const [selectedRun, setSelectedRun] = useState(null);
  const [caseFilter, setCaseFilter] = useState("failed");
  const [savingCase, setSavingCase] = useState("");
  const [err, setErr] = useState("");
  const [toast, setToast] = useState("");

  const loadBenchmark = () =>
    window
      .fetch(`${API}/ops/benchmark/latest`, { skipAuthPrompt: true })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d && d.report) {
          setBenchReport(d.report);
        }
        setBenchLoading(false);
      })
      .catch(() => {
        setBenchLoading(false);
      });

  const load = () =>
    window
      .fetch(`${API}/quality/overview`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        setData(d);
        setErr("");
      })
      .catch(() => {
        markSample("Quality");
        setData(SEED_QUALITY);
        setErr("Quality service unavailable; showing sample data.");
      });
  const loadQueue = () =>
    window
      .fetch(`${API}/evals/work-queue`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setQueue(d.items || []))
      .catch(() => setQueue([]));

  useEffect(() => {
    load();
    loadQueue();
    loadBenchmark();
  }, []);

  const runEcosystemBenchmark = async () => {
    if (benchRunning) return;
    setBenchRunning(true);
    setBenchErr("");
    setToast("");
    try {
      const r = await window.fetch(`${API}/ops/benchmark`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ live: benchLive }),
      });
      let payload = null;
      try {
        payload = await r.json();
      } catch {
        payload = null;
      }
      if (!r.ok) {
        const detail =
          (payload && (payload.detail || payload.error)) ||
          (r.status === 403
            ? "Operator or admin API key required to run benchmarks."
            : `Benchmark failed (HTTP ${r.status})`);
        throw new Error(detail);
      }
      if (payload && payload.report) {
        setBenchReport(payload.report);
      } else {
        await loadBenchmark();
      }
      setToast("Ecosystem benchmark complete and saved to logs/bench_latest.json.");
    } catch (e) {
      setBenchErr(e.message || "Benchmark run failed");
    } finally {
      setBenchRunning(false);
    }
  };

  const runBaseline = async () => {
    setRunning(true);
    setErr("");
    try {
      const r = await window.fetch(`${API}/evals/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ suite: "routing", live: false }),
      });
      if (!r.ok) throw new Error("Eval run failed");
      await load();
      await loadQueue();
    } catch (e) {
      setErr(e.message || "Eval run failed");
    } finally {
      setRunning(false);
    }
  };

  const openRun = async (id) => {
    setErr("");
    try {
      const r = await window.fetch(`${API}/evals/runs/${id}`);
      if (!r.ok) throw new Error("Could not load eval run");
      setSelectedRun(await r.json());
    } catch (e) {
      setErr(e.message || "Could not load eval run");
    }
  };

  const createTask = async (text) => {
    setToast("");
    try {
      const r = await window.fetch(`${API}/productivity/capture`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type: "task", text }),
      });
      const j = await r.json();
      setToast(j.ok ? `Task added to ${j.file}` : j.error || "Could not create task");
    } catch {
      setToast("Could not create task");
    }
  };

  const updateCaseState = async (c, patch) => {
    const key = `${c.suite}:${c.case_id}`;
    setSavingCase(key);
    setToast("");
    try {
      const r = await window.fetch(
        `${API}/evals/cases/${encodeURIComponent(c.suite)}/${encodeURIComponent(c.case_id)}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        }
      );
      if (!r.ok) throw new Error("Could not update case");
      const updated = await r.json();
      setSelectedRun((run) =>
        run
          ? {
              ...run,
              results: (run.results || []).map((x) =>
                x.suite === c.suite && x.case_id === c.case_id
                  ? {
                      ...x,
                      case_status: updated.status,
                      case_note: updated.note,
                      case_updated_at: updated.updated_at,
                    }
                  : x
              ),
            }
          : run
      );
      setQueue((q) =>
        q
          .map((x) =>
            x.suite === c.suite && x.case_id === c.case_id
              ? {
                  ...x,
                  status: updated.status,
                  note: updated.note,
                  updated_at: updated.updated_at,
                  case_status: updated.status,
                  case_note: updated.note,
                  case_updated_at: updated.updated_at,
                }
              : x
          )
          .filter((x) => x.status !== "verified")
      );
      setToast(`Case ${c.case_id} marked ${updated.status}`);
    } catch (e) {
      setErr(e.message || "Could not update case");
    } finally {
      setSavingCase("");
    }
  };

  const verifyCase = async (c) => {
    const key = `${c.suite}:${c.case_id}`;
    setSavingCase(key);
    setToast("");
    try {
      const r = await window.fetch(
        `${API}/evals/cases/${encodeURIComponent(c.suite)}/${encodeURIComponent(c.case_id)}/verify`,
        { method: "POST" }
      );
      if (!r.ok) throw new Error("Verification failed");
      const d = await r.json();
      const state = d.case_state || {};
      setSelectedRun((run) =>
        run
          ? {
              ...run,
              results: (run.results || []).map((x) =>
                x.suite === c.suite && x.case_id === c.case_id
                  ? {
                      ...x,
                      case_status: state.status,
                      case_note: state.note,
                      case_updated_at: state.updated_at,
                    }
                  : x
              ),
            }
          : run
      );
      setQueue((q) =>
        q
          .map((x) =>
            x.suite === c.suite && x.case_id === c.case_id
              ? {
                  ...x,
                  status: state.status,
                  note: state.note,
                  updated_at: state.updated_at,
                  case_status: state.status,
                  case_note: state.note,
                }
              : x
          )
          .filter((x) => x.status !== "verified")
      );
      setToast(d.passed ? `Case ${c.case_id} verified` : `Case ${c.case_id} still failing`);
      await load();
    } catch (e) {
      setErr(e.message || "Verification failed");
    } finally {
      setSavingCase("");
    }
  };

  const t = (data || SEED_QUALITY).traces || SEED_QUALITY.traces;
  const latest = (data || SEED_QUALITY).latest_eval;
  const summary = latest?.summary || {};
  const runs = (data || SEED_QUALITY).eval_runs || [];
  const recs = (data || SEED_QUALITY).recommendations || [];
  const health = [
    {
      k: "Eval pass",
      v: latest ? pct(summary.pass_rate) : "Not run",
      s: latest ? `${summary.passed || 0}/${summary.total || 0} cases` : "Baseline needed",
      st: latest ? (summary.pass_rate >= 0.85 ? "st-good" : "st-warn") : "st-mute",
    },
    {
      k: "Citations",
      v: pct(t.citation_rate),
      s: `${t.total || 0} traced requests`,
      st: t.citation_rate >= 0.7 ? "st-good" : t.total ? "st-warn" : "st-mute",
    },
    {
      k: "Errors",
      v: pct(t.error_rate),
      s: "recent trace rate",
      st: t.error_rate > 0.05 ? "st-fail" : "st-good",
    },
    {
      k: "Confidence",
      v: pct(t.avg_confidence),
      s: `avg ${fmtMs(Math.round(t.avg_latency_ms || 0))}`,
      st: t.avg_confidence >= 0.65 ? "st-good" : t.total ? "st-warn" : "st-mute",
    },
  ];

  return (
    <div className="view-wrap">
      <div className="view-inner">
        <div
          style={{
            display: "flex",
            gap: 18,
            alignItems: "flex-start",
            justifyContent: "space-between",
          }}
        >
          <ViewHead
            eyebrow="Quality"
            title="Quality cockpit."
            lede="The live read on routing accuracy, citation discipline, errors, confidence, latency, and what needs attention next."
          />
          <button
            type="button"
            onClick={runBaseline}
            disabled={running}
            style={{
              marginTop: 6,
              background: running ? "var(--bg3)" : "var(--pine)",
              border: "none",
              color: "#fff",
              borderRadius: 10,
              padding: "9px 15px",
              fontSize: 13,
              fontWeight: 600,
              cursor: running ? "default" : "pointer",
              whiteSpace: "nowrap",
            }}
          >
            {running ? "Running baseline..." : "Run routing baseline"}
          </button>
        </div>
        {err && (
          <div
            className="card"
            role="alert"
            style={{
              marginTop: 18,
              borderColor: "rgba(255,107,114,.35)",
              background: "rgba(255,107,114,.12)",
              color: "var(--coral)",
              fontSize: 13,
            }}
          >
            {err}
          </div>
        )}
        {toast && (
          <div
            className="card"
            role="status"
            aria-live="polite"
            style={{
              marginTop: 18,
              borderColor: "var(--line)",
              background: "var(--pine-tint)",
              color: "var(--pine)",
              fontSize: 13,
            }}
          >
            {toast}
          </div>
        )}
        <div
          className="grid-4"
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(4,1fr)",
            gap: 14,
            marginTop: 24,
          }}
        >
          {health.map((x) => (
            <div key={x.k} className="card stat">
              <div className="k">{x.k}</div>
              <div className="v" style={{ fontSize: 28 }}>
                {x.v}
              </div>
              <div
                className="s"
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  gap: 8,
                  alignItems: "center",
                }}
              >
                <span>{x.s}</span>
                <span className={"stag " + x.st}>
                  {x.st === "st-good" ? "OK" : x.st === "st-fail" ? "Watch" : "Review"}
                </span>
              </div>
            </div>
          ))}
        </div>

        <EcosystemBenchmarkCard
          report={benchReport}
          loading={benchLoading}
          running={benchRunning}
          liveMode={benchLive}
          onToggleLive={setBenchLive}
          onRun={runEcosystemBenchmark}
          error={benchErr}
        />

        <QualityWorkQueue
          items={queue}
          savingCase={savingCase}
          onUpdate={updateCaseState}
          onVerify={verifyCase}
          onTask={createTask}
          onOpenRun={openRun}
        />

        <div className="grid-2" style={{ marginTop: 16, alignItems: "start" }}>
          <div className="card">
            <div className="sec-h">
              <span className="t">Latest eval</span>
              <span className="x">{latest ? latest.mode : "none"}</span>
            </div>
            {!latest && <div className="mini">No eval run recorded yet.</div>}
            {latest && (
              <>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 12,
                    alignItems: "center",
                  }}
                >
                  <div>
                    <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)" }}>
                      {latest.suite}
                    </div>
                    <div className="mini" style={{ marginTop: 4 }}>
                      {fmtDate(latest.started_at)} · {latest.status}
                    </div>
                  </div>
                  <div className="serif" style={{ fontSize: 32, color: "var(--pine)" }}>
                    {pct(summary.pass_rate)}
                  </div>
                </div>
                <div className="bar" style={{ marginTop: 14 }}>
                  <i style={{ width: pct(summary.pass_rate) }} />
                </div>
                <div className="grid-3" style={{ marginTop: 14 }}>
                  <MiniStat label="Score" value={(summary.avg_score || 0).toFixed(2)} />
                  <MiniStat label="Cost" value={fmtCost(summary.cost_usd || 0)} />
                  <MiniStat
                    label="Latency"
                    value={fmtMs(Math.round(summary.avg_latency_ms || 0))}
                  />
                </div>
              </>
            )}
          </div>

          <div className="card">
            <div className="sec-h">
              <span className="t">Recommendations</span>
              <span className="x">{recs.length}</span>
            </div>
            {recs.length === 0 && <div className="mini">No recommendations right now.</div>}
            {recs.map((r, i) => (
              <div key={i} className="sticky" style={{ marginBottom: 9 }}>
                <div>{r}</div>
                <button
                  type="button"
                  onClick={() => createTask(`Quality: ${r} #Product !high`)}
                  style={{
                    marginTop: 10,
                    background: "var(--surface)",
                    border: "1px solid var(--gold-soft)",
                    color: "var(--gold-soft)",
                    borderRadius: 7,
                    padding: "5px 9px",
                    fontSize: 11,
                    fontWeight: 600,
                    cursor: "pointer",
                  }}
                >
                  Create task
                </button>
              </div>
            ))}
          </div>

          <div className="card">
            <div className="sec-h">
              <span className="t">Trace mix</span>
              <span className="x">{t.total || 0} requests</span>
            </div>
            <TraceBars title="Providers" rows={t.providers || []} />
            <TraceBars title="Agents" rows={t.agents || []} />
          </div>

          <div className="card">
            <div className="sec-h">
              <span className="t">Top issues</span>
              <span className="x">evals + traces</span>
            </div>
            {(summary.top_issues || []).slice(0, 5).map((x, i) => (
              <div key={i} className="kv">
                <span>{x.issue}</span>
                <span className="mini">{x.count}</span>
              </div>
            ))}
            {(summary.top_issues || []).length === 0 &&
              (t.top_errors || []).length === 0 && <div className="mini">No issues recorded.</div>}
            {(t.top_errors || []).slice(0, 5).map((x, i) => (
              <div key={`e${i}`} className="kv">
                <span style={{ color: "var(--red)" }}>{x.error}</span>
                <span className="mini">{x.count}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="card" style={{ marginTop: 16, padding: "4px 20px" }}>
          <div className="sec-h" style={{ margin: "12px 0" }}>
            <span className="t">Recent eval runs</span>
            <span className="x">{runs.length}</span>
          </div>
          {runs.length === 0 && (
            <div className="mini" style={{ paddingBottom: 14 }}>
              Run the baseline to populate this history.
            </div>
          )}
          {runs.slice(0, 8).map((r) => (
            <div
              key={r.id}
              role="button"
              tabIndex={0}
              className="kv"
              onClick={() => openRun(r.id)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  openRun(r.id);
                }
              }}
              style={{ alignItems: "center", cursor: "pointer" }}
            >
              <span>
                <span style={{ fontWeight: 600 }}>{r.suite}</span>
                <span className="mini" style={{ marginLeft: 10 }}>
                  {fmtDate(r.started_at)} · {r.mode}
                </span>
              </span>
              <span style={{ display: "flex", gap: 10, alignItems: "center" }}>
                <span
                  className={
                    "stag " + ((r.summary?.pass_rate || 0) >= 0.85 ? "st-good" : "st-warn")
                  }
                >
                  {pct(r.summary?.pass_rate || 0)}
                </span>
                <span className="mini">{r.summary?.total || 0} cases</span>
              </span>
            </div>
          ))}
        </div>

        {selectedRun && (
          <div className="card" style={{ marginTop: 16 }}>
            <div className="sec-h">
              <span className="t">Eval case detail</span>
              <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
                {["failed", "all", "passed"].map((v) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setCaseFilter(v)}
                    style={{
                      background: caseFilter === v ? "var(--pine)" : "var(--surface-2)",
                      border: "1px solid var(--line)",
                      color: caseFilter === v ? "#fff" : "var(--muted)",
                      borderRadius: 7,
                      padding: "4px 9px",
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    {v}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setSelectedRun(null)}
                  className="icon-btn"
                  title="Close"
                >
                  ×
                </button>
              </span>
            </div>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                gap: 12,
                alignItems: "center",
                marginBottom: 12,
              }}
            >
              <div>
                <div style={{ fontSize: 16, fontWeight: 700, color: "var(--ink)" }}>
                  {selectedRun.suite}
                </div>
                <div className="mini">
                  {fmtDate(selectedRun.started_at)} · {selectedRun.mode} · {selectedRun.status}
                </div>
              </div>
              <span
                className={
                  "stag " +
                  ((selectedRun.summary?.pass_rate || 0) >= 0.85 ? "st-good" : "st-warn")
                }
              >
                {pct(selectedRun.summary?.pass_rate || 0)} pass
              </span>
            </div>
            {(selectedRun.results || [])
              .filter((c) => caseFilter === "all" || (caseFilter === "failed" ? !c.passed : c.passed))
              .map((c) => (
                <div
                  key={c.case_id}
                  style={{ borderTop: "1px solid var(--line-soft)", padding: "12px 0" }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      gap: 12,
                      alignItems: "flex-start",
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 14, fontWeight: 700, color: "var(--ink)" }}>
                        {c.case_id}{" "}
                        <span className="mini" style={{ fontWeight: 400 }}>
                          · {c.target || "untargeted"}
                        </span>
                      </div>
                      {c.detail?.prompt && (
                        <div
                          style={{
                            fontSize: 13,
                            color: "var(--muted)",
                            marginTop: 5,
                            lineHeight: 1.45,
                          }}
                        >
                          {c.detail.prompt}
                        </div>
                      )}
                      {c.issues?.length > 0 && (
                        <div
                          style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}
                        >
                          {c.issues.slice(0, 4).map((x, i) => (
                            <span key={i} className="stag st-warn">
                              {x}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                    <div
                      style={{ display: "flex", gap: 8, alignItems: "center", flex: "none" }}
                    >
                      <span className={"stag " + (c.passed ? "st-good" : "st-fail")}>
                        {c.passed ? "passed" : "failed"}
                      </span>
                      <span className="tagx">{Math.round((c.score || 0) * 100)}%</span>
                      {!c.passed && (
                        <button
                          type="button"
                          onClick={() =>
                            createTask(
                              `Quality eval failure ${c.case_id}: ${
                                (c.issues || [])[0] || "review failed case"
                              } #Product !high`
                            )
                          }
                          style={{
                            background: "var(--pine)",
                            border: "none",
                            color: "#fff",
                            borderRadius: 7,
                            padding: "5px 9px",
                            fontSize: 11,
                            fontWeight: 600,
                            cursor: "pointer",
                          }}
                        >
                          Task
                        </button>
                      )}
                    </div>
                  </div>
                  {c.detail?.reason && (
                    <div className="mini" style={{ marginTop: 7 }}>
                      Reason: {c.detail.reason}
                    </div>
                  )}
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "150px 1fr auto",
                      gap: 8,
                      alignItems: "center",
                      marginTop: 10,
                    }}
                  >
                    <select
                      value={c.case_status || "new"}
                      disabled={savingCase === `${c.suite}:${c.case_id}`}
                      onChange={(e) => updateCaseState(c, { status: e.target.value })}
                      style={{
                        background: "var(--surface-2)",
                        border: "1px solid var(--line)",
                        borderRadius: 7,
                        padding: "6px 8px",
                        fontSize: 12,
                        color: "var(--ink)",
                      }}
                    >
                      {["new", "triaged", "fixed", "verified"].map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                    <input
                      defaultValue={c.case_note || ""}
                      placeholder="Add a short triage note"
                      onBlur={(e) => {
                        if (e.target.value !== (c.case_note || "")) {
                          updateCaseState(c, { note: e.target.value });
                        }
                      }}
                      style={{
                        background: "var(--surface-2)",
                        border: "1px solid var(--line)",
                        borderRadius: 7,
                        padding: "6px 9px",
                        fontSize: 12,
                        color: "var(--ink)",
                        width: "100%",
                      }}
                    />
                    <button
                      type="button"
                      onClick={() => verifyCase(c)}
                      disabled={savingCase === `${c.suite}:${c.case_id}`}
                      style={{
                        background: "var(--surface)",
                        border: "1px solid var(--line)",
                        color: "var(--pine)",
                        borderRadius: 7,
                        padding: "6px 9px",
                        fontSize: 11,
                        fontWeight: 600,
                        cursor: "pointer",
                      }}
                    >
                      Verify
                    </button>
                  </div>
                </div>
              ))}
            {(selectedRun.results || []).filter(
              (c) => caseFilter === "all" || (caseFilter === "failed" ? !c.passed : c.passed)
            ).length === 0 && <div className="mini">No cases match this filter.</div>}
          </div>
        )}
      </div>
    </div>
  );
}
