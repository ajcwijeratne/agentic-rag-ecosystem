import React, { useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

const SEED_KB = {
  demo: true,
  stats: { docs: 5, chunks: 1180, updated: "Demo data" },
  collections: [],
  sources: [
    { name: "WijerCo capability briefs", chunks: 210, fresh: "Current", st: "st-good" },
    { name: "TEQSA & AQF reference set", chunks: 340, fresh: "Current", st: "st-good" },
    { name: "QILT / HEIMS extracts", chunks: 180, fresh: "Stale · 90 days", st: "st-warn" },
    { name: "Client institutional data", chunks: 260, fresh: "Current", st: "st-good" },
    { name: "Sector literature", chunks: 190, fresh: "Gap · no 2026 sources", st: "st-warn" },
  ],
};

const SEED_MEMORY = [
  {
    g: "Identity",
    items: [
      "Aaron Wijeratne, Academic Director at OES, Swinburne Online",
      "Positioning for PVC or Academic Dean on a 12-month horizon",
      "PhD Organisational Behaviour; Business and Commerce (Hons)",
    ],
  },
  {
    g: "Preferences",
    items: [
      "Lead with the point; no preamble or filler",
      "Banned buzzwords enforced; no em dashes",
      "Claims backed by names, numbers, and dates",
    ],
  },
  {
    g: "Projects",
    items: [
      "WijerCo brand on hold while at OES (conflict of interest)",
      "Ship an adopted product or capability at OES this year",
      "Build a published thought-leadership profile",
    ],
  },
  {
    g: "Decisions",
    items: [
      "Routing ambiguity defaults to Strategy & Change",
      "Client work paused; internal Command Centre is the focus",
    ],
  },
];

const KB_REINDEX_TARGET = { obsidian_vault: "vault", wijerco_knowledge: "wijerco" };

function formatReindexDelta(res, target, elapsedMs) {
  if (!res || typeof res !== "object") return null;
  const total = res.chunks_total ?? res.chunks ?? null;
  const embedded = res.chunks_embedded ?? 0;
  const removed = res.chunks_removed ?? 0;
  const unchanged =
    res.chunks_unchanged != null
      ? res.chunks_unchanged
      : total != null
        ? Math.max(0, Number(total) - Number(embedded))
        : null;
  const notes = res.notes_indexed ?? res.files_indexed ?? res.docs ?? null;
  const durSec =
    res.duration_s != null
      ? Number(res.duration_s)
      : elapsedMs != null
        ? elapsedMs / 1000
        : null;
  return {
    target,
    collection: res.collection || target,
    notes_indexed: notes,
    chunks_total: total,
    chunks_embedded: embedded,
    chunks_unchanged: unchanged,
    chunks_removed: removed,
    full: Boolean(res.full),
    duration_label: durSec != null ? `${durSec.toFixed(1)}s` : null,
  };
}

export function KnowledgeBaseView() {
  const [d, setD] = useState(null);
  const [q, setQ] = useState(null);
  const [misses, setMisses] = useState([]);
  const [open, setOpen] = useState(null);
  const [files, setFiles] = useState({});
  const [attn, setAttn] = useState(false);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [reindexDelta, setReindexDelta] = useState(null);
  const [memGroups, setMemGroups] = useState(null);

  const load = () => {
    window
      .fetch(`${API}/kb/overview`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((res) => {
        if (res && res.demo) markSample("Knowledge base");
        setD(res);
      })
      .catch(() => {
        markSample("Knowledge base");
        setD(SEED_KB);
      });
    window
      .fetch(`${API}/kb/quality`)
      .then((r) => (r.ok ? r.json() : null))
      .then((x) => x && setQ(x))
      .catch(() => {});
    window
      .fetch(`${API}/kb/misses`)
      .then((r) => (r.ok ? r.json() : null))
      .then((x) => x && setMisses(x.items || []))
      .catch(() => {});
    window
      .fetch(`${API}/memory/overview`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((res) => setMemGroups(res.groups || res))
      .catch(() => {
        markSample("Memory");
        setMemGroups(SEED_MEMORY);
      });
  };

  useEffect(load, []);

  const s = (d || {}).stats || {};
  const cols = (d || {}).collections || [];
  const demo = Boolean((d || {}).demo);
  const allSources = (d || {}).sources || [];
  const sources = allSources.filter((x) => !attn || x.st === "st-warn" || x.st === "st-fail");
  const srcKey = (x) => (x.collection || "") + "/" + x.name;

  const toggle = (x) => {
    const key = srcKey(x);
    if (open === key) {
      setOpen(null);
      return;
    }
    setOpen(key);
    if (!files[key] && !demo) {
      window
        .fetch(
          `${API}/kb/source/${encodeURIComponent(x.name)}?collection=${encodeURIComponent(
            x.collection || ""
          )}`
        )
        .then((r) => (r.ok ? r.json() : null))
        .then((res) => res && setFiles((prev) => ({ ...prev, [key]: res.files || [] })))
        .catch(() => {});
    }
  };

  const reindex = (e, target) => {
    if (e) e.stopPropagation();
    if (busy) return;
    const t0 = performance.now();
    setBusy(target);
    setErr("");
    window
      .fetch(`${API}/kb/reindex`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target }),
      })
      .then((r) =>
        r.ok
          ? r.json()
          : r.json().then((x) => Promise.reject(x.detail || "Re-index failed"))
      )
      .then((json) => {
        const delta = formatReindexDelta(json, target, performance.now() - t0);
        setReindexDelta(delta);
        setBusy("");
        setFiles({});
        load();
      })
      .catch((x) => {
        setBusy("");
        setErr(String(x));
      });
  };

  const runQuality = () => {
    if (busy) return;
    setBusy("quality");
    setErr("");
    window
      .fetch(`${API}/kb/quality/run`, { method: "POST" })
      .then((r) =>
        r.ok
          ? r.json()
          : r.json().then((x) => Promise.reject(x.detail || "Quality run failed"))
      )
      .then((x) => {
        setQ(x);
        setBusy("");
      })
      .catch((x) => {
        setBusy("");
        setErr(String(x));
      });
  };

  const recall = q && q.recall_at_5 != null ? Math.round(q.recall_at_5 * 100) + "%" : "—";

  return (
    <div className="view-wrap">
      <div className="view-inner">
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 14,
            flexWrap: "wrap",
          }}
        >
          <ViewHead
            eyebrow="Retrieval corpus"
            title="Knowledge base."
            lede="What the agents draw on. Every number here is measured from the live index, not typed in."
          />
          <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
            <button
              type="button"
              className="dp-btn"
              disabled={Boolean(busy)}
              onClick={(e) => reindex(e, "vault")}
            >
              {busy === "vault" ? "Indexing vault…" : "Reindex vault"}
            </button>
            <button
              type="button"
              className="dp-btn"
              disabled={Boolean(busy)}
              onClick={(e) => reindex(e, "wijerco")}
            >
              {busy === "wijerco" ? "Indexing WijerCo…" : "Reindex WijerCo"}
            </button>
          </div>
        </div>

        {demo && (
          <div
            className="card"
            style={{ marginTop: 18, padding: "12px 18px", borderLeft: "3px solid var(--coral)" }}
          >
            <span className="stag st-fail">Demo data</span>
            <span className="mini" style={{ marginLeft: 10 }}>
              Qdrant is unreachable. Nothing below reflects the live corpus.
            </span>
          </div>
        )}

        {err && (
          <div className="card" role="alert" style={{ marginTop: 18, padding: "12px 18px" }}>
            <span className="stag st-fail">Error</span>
            <span className="mini" style={{ marginLeft: 10 }}>
              {err}
            </span>
          </div>
        )}

        {reindexDelta && (
          <div
            className="card"
            role="status"
            aria-live="polite"
            style={{
              marginTop: 18,
              padding: "14px 18px",
              borderLeft: "3px solid var(--teal)",
              background: "rgba(52,224,200,.07)",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 12,
              flexWrap: "wrap",
            }}
          >
            <div>
              <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--ink)" }}>
                Incremental index complete · <code>{reindexDelta.collection}</code>
                {reindexDelta.duration_label ? ` in ${reindexDelta.duration_label}` : ""}
              </div>
              <div
                style={{
                  display: "flex",
                  gap: 8,
                  flexWrap: "wrap",
                  marginTop: 8,
                  alignItems: "center",
                }}
              >
                {reindexDelta.notes_indexed != null && (
                  <span className="tagx">{reindexDelta.notes_indexed} notes indexed</span>
                )}
                <span className="stag st-good">
                  +{reindexDelta.chunks_embedded} embedded (new/changed)
                </span>
                {reindexDelta.chunks_unchanged != null && (
                  <span className="tagx">{reindexDelta.chunks_unchanged} unchanged</span>
                )}
                <span className={reindexDelta.chunks_removed > 0 ? "stag st-warn" : "tagx"}>
                  -{reindexDelta.chunks_removed} removed
                </span>
                {reindexDelta.chunks_total != null && (
                  <span className="mini">{reindexDelta.chunks_total} total chunks</span>
                )}
              </div>
            </div>
            <button
              type="button"
              className="dp-btn"
              onClick={() => setReindexDelta(null)}
            >
              Dismiss
            </button>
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
          <div className="card stat">
            <div className="k">Documents</div>
            <div className="v">{s.docs != null ? s.docs : "—"}</div>
            <div className="s">Distinct files in the index</div>
          </div>
          <div className="card stat">
            <div className="k">Chunks</div>
            <div className="v">{s.chunks != null ? s.chunks : "—"}</div>
            <div className="s">Across all collections</div>
          </div>
          <div className="card stat">
            <div className="k">Last indexed</div>
            <div className="v" style={{ fontSize: 19 }}>
              {s.updated || "—"}
            </div>
            <div className="s">Most recent index run</div>
          </div>
          <div className="card stat">
            <div className="k">Recall@5</div>
            <div className="v">{recall}</div>
            <div className="s">
              {q && q.ts_label
                ? `Checked ${q.ts_label}` +
                  (q.cases_evaluated != null
                    ? ` · ${q.cases_passed} of ${q.cases_evaluated}` +
                      (q.cases_skipped ? `, ${q.cases_skipped} skipped` : "")
                    : "")
                : "Never run"}
            </div>
          </div>
        </div>

        {cols.length > 0 && (
          <>
            <div className="row-head">
              <h3>Collections</h3>
              <span className="mini">{cols.length} in Qdrant</span>
            </div>
            <div className="card" style={{ padding: "4px 20px" }}>
              {cols.map((c, i) => (
                <div key={i} className="kv" style={{ alignItems: "center", flexWrap: "wrap" }}>
                  <span style={{ color: "var(--ink)", fontWeight: 500 }}>
                    {c.label}
                    <span className="mini" style={{ marginLeft: 8 }}>
                      {c.collection}
                    </span>
                    {(c.chunks_embedded != null ||
                      c.chunks_unchanged != null ||
                      c.chunks_removed != null) && (
                      <div className="mini" style={{ marginTop: 3 }}>
                        Last delta: +{c.chunks_embedded ?? 0} embedded ·{" "}
                        {c.chunks_unchanged ?? 0} unchanged · -{c.chunks_removed ?? 0} removed
                        {c.duration_s != null ? ` (${Number(c.duration_s).toFixed(1)}s)` : ""}
                      </div>
                    )}
                  </span>
                  <span style={{ display: "flex", gap: 14, alignItems: "center" }}>
                    <span className="mini">
                      {c.docs} docs · {c.chunks} chunks
                    </span>
                    <span className="mini">{c.last_indexed_label}</span>
                    {KB_REINDEX_TARGET[c.collection] && (
                      <button
                        type="button"
                        className="dp-btn"
                        disabled={busy === KB_REINDEX_TARGET[c.collection]}
                        onClick={(e) => reindex(e, KB_REINDEX_TARGET[c.collection])}
                      >
                        {busy === KB_REINDEX_TARGET[c.collection] ? "Indexing…" : "Index now"}
                      </button>
                    )}
                  </span>
                </div>
              ))}
            </div>
          </>
        )}

        <div className="row-head">
          <h3>Sources</h3>
          <span style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <button
              type="button"
              className="dp-btn"
              onClick={() => setAttn((v) => !v)}
            >
              {attn ? "Show all" : "Needs attention"}
            </button>
            <span className="mini">
              {sources.length} of {allSources.length}
            </span>
          </span>
        </div>
        <div className="card" style={{ padding: "4px 20px" }}>
          {sources.length === 0 && (
            <div className="kv">
              <span className="mini">Nothing needs attention.</span>
              <span />
            </div>
          )}
          {sources.map((x, i) => (
            <React.Fragment key={i}>
              <div
                className="kv"
                role={demo ? undefined : "button"}
                tabIndex={demo ? undefined : 0}
                style={{ alignItems: "center", cursor: demo ? "default" : "pointer" }}
                onClick={() => !demo && toggle(x)}
                onKeyDown={(e) => {
                  if (!demo && (e.key === "Enter" || e.key === " ")) {
                    e.preventDefault();
                    toggle(x);
                  }
                }}
              >
                <span style={{ color: "var(--ink)", fontWeight: 500 }}>
                  {x.name}
                  {x.collection_label && (
                    <span className="mini" style={{ marginLeft: 8 }}>
                      {x.collection_label}
                    </span>
                  )}
                </span>
                <span style={{ display: "flex", gap: 14, alignItems: "center" }}>
                  {x.docs != null && <span className="mini">{x.docs} docs</span>}
                  <span className="mini">{x.chunks} chunks</span>
                  <span className={"stag " + x.st}>{x.fresh}</span>
                </span>
              </div>
              {open === srcKey(x) && (
                <div style={{ padding: "2px 0 12px 14px" }}>
                  {!files[srcKey(x)] && <div className="mini">Loading files…</div>}
                  {(files[srcKey(x)] || []).map((f, j) => (
                    <div
                      key={j}
                      className="kv"
                      style={{ alignItems: "center", borderBottom: "none", padding: "5px 0" }}
                    >
                      <span className="mini" style={{ color: "var(--ink)" }}>
                        {f.file}
                      </span>
                      <span style={{ display: "flex", gap: 12, alignItems: "center" }}>
                        <span className="mini">{f.chunks} chunks</span>
                        <span className="mini">{f.modified_label}</span>
                        <span className={"stag " + f.st}>{f.fresh}</span>
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </React.Fragment>
          ))}
        </div>

        <div className="row-head">
          <h3>Retrieval quality</h3>
          <button
            type="button"
            className="dp-btn"
            disabled={busy === "quality"}
            onClick={runQuality}
          >
            {busy === "quality" ? "Running…" : "Run quality check"}
          </button>
        </div>
        <div className="card" style={{ padding: "4px 20px" }}>
          {(!q || !q.cases || q.cases.length === 0) && (
            <div className="kv">
              <span className="mini">
                No quality run recorded. Run one to measure recall against the live index.
              </span>
              <span />
            </div>
          )}
          {((q && q.cases) || []).map((c, i) => (
            <div key={i} className="kv" style={{ alignItems: "center" }}>
              <span className="mini" style={{ color: "var(--ink)" }}>
                {c.query}
              </span>
              <span style={{ display: "flex", gap: 12, alignItems: "center" }}>
                <span className="mini">{(c.expected || []).join(", ")}</span>
                {c.skipped ? (
                  <span className="stag st-warn" title={c.reason || ""}>
                    skipped
                  </span>
                ) : (
                  <span className={"stag " + (c.pass ? "st-good" : "st-fail")}>
                    {c.pass ? "found" : "missed"}
                  </span>
                )}
              </span>
            </div>
          ))}
        </div>

        <div className="row-head">
          <h3>Unanswered queries</h3>
          <span className="mini">{misses.length} recent</span>
        </div>
        <div className="card" style={{ padding: "4px 20px" }}>
          {misses.length === 0 && (
            <div className="kv">
              <span className="mini">
                No misses logged. Queries that retrieve nothing useful will appear here.
              </span>
              <span />
            </div>
          )}
          {misses.map((m, i) => (
            <div key={i} className="kv" style={{ alignItems: "center" }}>
              <span className="mini" style={{ color: "var(--ink)" }}>
                {m.query}
              </span>
              <span style={{ display: "flex", gap: 12, alignItems: "center" }}>
                <span className="mini">{m.collection}</span>
                <span className="mini">top score {m.dense_top}</span>
                <span className="mini">{m.ts_label || ""}</span>
              </span>
            </div>
          ))}
        </div>

        <div className="row-head">
          <h3>Memory</h3>
          <span className="mini">Facts and preferences carried between conversations</span>
        </div>
        <div className="grid-2" style={{ marginTop: 0, marginBottom: 8 }}>
          {(memGroups || []).map((g, i) => (
            <div key={i} className="card">
              <div className="cap-tag" style={{ color: "var(--pine)" }}>
                {g.g}
              </div>
              <div style={{ marginTop: 11, display: "flex", flexDirection: "column", gap: 10 }}>
                {(g.items || []).map((it, j) => (
                  <div
                    key={j}
                    style={{
                      display: "flex",
                      gap: 10,
                      fontSize: 13.5,
                      color: "var(--ink)",
                      lineHeight: 1.5,
                    }}
                  >
                    <span
                      style={{
                        width: 6,
                        height: 6,
                        borderRadius: "50%",
                        background: "var(--gold)",
                        flex: "none",
                        marginTop: 6,
                      }}
                    />
                    <span>{it}</span>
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
