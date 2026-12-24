import React, { useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

const SEED_INTEL = [
  {
    src: "TEQSA",
    date: "11 Jun",
    head: "Consultation opens on teaching-qualification expectations for academic staff",
    so: "The forcing function you have been writing about. Institutions that move first will set the benchmark.",
  },
  {
    src: "AQF",
    date: "6 Jun",
    head: "Review signals tighter alignment between micro-credentials and full qualifications",
    so: "Reinforces the demand-gap read. Full qualifications stay the unit of trust.",
  },
  {
    src: "QILT",
    date: "3 Jun",
    head: "2025 Student Experience Survey shows online satisfaction lagging on-campus by 9 points",
    so: "Direct evidence for the retention and experience engagements.",
  },
  {
    src: "Sector",
    date: "1 Jun",
    head: "Two Go8 universities announce academic-operations restructures",
    so: "Watch the adaptive-versus-technical pattern. Likely technical fixes for adaptive problems.",
  },
];

const SEED_SECTOR = {
  meta: {
    sample: true,
    status: "indicative",
    note: "Fallback seed. Dataset not reachable.",
    years: [2024],
    groups: ["Go8", "ATN", "IRU", "RUN", "Unaligned"],
  },
  domains: ["Students & demand"],
  metrics: [
    {
      metric_id: "A05",
      metric_name: "Online / external enrolment share",
      domain: "Students & demand",
      unit: "%",
      direction: "neutral",
      definition: "Share of student load studying externally or online.",
    },
  ],
  institutions: [
    {
      institution_id: "swinburne",
      institution_name: "Swinburne University of Technology",
      short: "Swinburne",
      provider_type: "Table A public",
      mission_group: "Unaligned",
      state: "VIC",
    },
  ],
  rows: [
    {
      institution_id: "swinburne",
      institution_name: "Swinburne University of Technology",
      provider_type: "Table A public",
      mission_group: "Unaligned",
      state: "VIC",
      domain: "Students & demand",
      metric_id: "A05",
      metric_name: "Online / external enrolment share",
      year: 2024,
      value: 24.9,
      unit: "%",
      sector_median: 23.2,
      group_median: 22.7,
      state_median: 22.1,
      percentile_rank: 60,
      yoy_change: 0.1,
      yoy_pct: 0.4,
      status: "indicative",
    },
  ],
};

async function SIload() {
  try {
    const r = await window.fetch(`${API}/sector/dataset`);
    if (r.ok) {
      const j = await r.json();
      if (j && j.rows && j.rows.length) return j;
    }
  } catch {
    // ignore
  }
  try {
    const r = await window.fetch("./sector_intel.json");
    if (r.ok) {
      const j = await r.json();
      if (j && j.rows && j.rows.length) return j;
    }
  } catch {
    // ignore
  }
  markSample("Sector intel");
  return SEED_SECTOR;
}

function SIindex(data) {
  const byKey = {};
  const metricsById = {};
  const instById = {};
  (data.metrics || []).forEach((m) => {
    metricsById[m.metric_id] = m;
  });
  (data.institutions || []).forEach((i) => {
    instById[i.institution_id] = i;
  });
  (data.rows || []).forEach((r) => {
    byKey[r.institution_id + "|" + r.metric_id + "|" + r.year] = r;
  });
  const years = [...new Set((data.rows || []).map((r) => r.year))].sort((a, b) => a - b);
  return { byKey, metricsById, instById, years, latest: years[years.length - 1] };
}

function SIrow(idx, iid, mid, y) {
  return idx.byKey[iid + "|" + mid + "|" + y];
}

function SIseries(data, iid, mid) {
  return (data.rows || [])
    .filter((r) => r.institution_id === iid && r.metric_id === mid)
    .sort((a, b) => a.year - b.year)
    .map((r) => ({ year: r.year, value: r.value }));
}

function SIfmt(v, unit) {
  if (v == null || v === "") return "—";
  if (unit === "%" || unit === "% positive") return `${v}%`;
  if (unit === "$m") return `$${Number(v).toLocaleString()}m`;
  if (unit === "ratio") return `${v}:1`;
  if (unit === "headcount" || unit === "EFTSL" || unit === "FTE")
    return Number(Math.round(v)).toLocaleString();
  return `${v}`;
}

function SIdir(value, median, direction) {
  if (value == null || median == null || direction === "neutral" || !direction) return null;
  if (Math.abs(value - median) < 1e-9) return { above: null, good: null, label: "at median" };
  const above = value > median;
  const good = direction === "higher" ? above : !above;
  return { above, good, label: above ? "above median" : "below median" };
}

function SISpark({ series, direction }) {
  if (!series || series.length < 2)
    return (
      <span className="mini" style={{ color: "var(--muted)" }}>
        —
      </span>
    );
  const w = 62;
  const h = 18;
  const vals = series.map((s) => s.value);
  const mn = Math.min(...vals);
  const mx = Math.max(...vals);
  const rng = mx - mn || 1;
  const pts = series
    .map((s, i) => `${(i / (series.length - 1)) * w},${(h - ((s.value - mn) / rng) * h).toFixed(1)}`)
    .join(" ");
  const up = vals[vals.length - 1] >= vals[0];
  const good = direction === "higher" ? up : direction === "lower" ? !up : null;
  const col = good == null ? "var(--muted)" : good ? "var(--pine)" : "var(--red)";
  return (
    <svg width={w} height={h} style={{ display: "block" }}>
      <polyline
        points={pts}
        fill="none"
        stroke={col}
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function SIMark({ d }) {
  if (!d)
    return (
      <span className="mini" style={{ color: "var(--muted)" }}>
        context
      </span>
    );
  if (d.good == null) return <span className="tagx">at median</span>;
  return (
    <span className={"stag " + (d.good ? "st-good" : "st-fail")}>
      {d.above ? "▲" : "▼"} {d.label}
    </span>
  );
}

function SIYoY({ v, pct, direction }) {
  if (v == null)
    return (
      <span className="mini" style={{ color: "var(--muted)" }}>
        —
      </span>
    );
  const rising = v > 0;
  const good = direction === "higher" ? rising : direction === "lower" ? !rising : null;
  const col = v === 0 || good == null ? "var(--muted)" : good ? "var(--pine)" : "var(--red)";
  const sign = v > 0 ? "+" : "";
  return (
    <span style={{ color: col, fontSize: 12, fontWeight: 600 }}>
      {sign}
      {v}
      {pct != null ? ` (${sign}${pct}%)` : ""}
    </span>
  );
}

function SIselect({ value, onChange, children, style }) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      style={{
        background: "var(--surface-2)",
        border: "1px solid var(--line)",
        borderRadius: 8,
        padding: "7px 10px",
        fontSize: 13,
        color: "var(--ink)",
        ...(style || {}),
      }}
    >
      {children}
    </select>
  );
}

function SIDash({ data, idx, year, onDrill, groupMetric, setGroupMetric }) {
  const y = year;
  const prev = idx.years[idx.years.indexOf(y) - 1];
  const rowsY = (data.rows || []).filter((r) => r.year === y);
  const medOf = (mid, yr) => {
    const vs = (data.rows || [])
      .filter((r) => r.metric_id === mid && r.year === yr && r.value != null)
      .map((r) => r.value)
      .sort((a, b) => a - b);
    if (!vs.length) return null;
    const n = vs.length;
    const m = Math.floor(n / 2);
    return n % 2 ? vs[m] : (vs[m - 1] + vs[m]) / 2;
  };
  const sumOf = (mid, yr) =>
    (data.rows || [])
      .filter((r) => r.metric_id === mid && r.year === yr && r.value != null)
      .reduce((a, r) => a + r.value, 0);
  const head = [
    {
      mid: "A01",
      label: "Sector enrolments",
      val: sumOf("A01", y),
      prev: sumOf("A01", prev),
      unit: "headcount",
      agg: "sum",
    },
    { mid: "A05", label: "Median online share", val: medOf("A05", y), prev: medOf("A05", prev), unit: "%" },
    {
      mid: "A06",
      label: "Median attrition",
      val: medOf("A06", y),
      prev: medOf("A06", prev),
      unit: "%",
      direction: "lower",
    },
    {
      mid: "B06",
      label: "Median grad employment",
      val: medOf("B06", y),
      prev: medOf("B06", prev),
      unit: "%",
      direction: "higher",
    },
    {
      mid: "D03",
      label: "Median intl fee dependence",
      val: medOf("D03", y),
      prev: medOf("D03", prev),
      unit: "%",
    },
  ];
  const groups = (data.meta && data.meta.groups) || ["Go8", "ATN", "IRU", "RUN", "Unaligned"];
  const gm = idx.metricsById[groupMetric];
  const groupMed = groups.map((g) => {
    const vs = rowsY
      .filter((r) => r.metric_id === groupMetric && r.mission_group === g && r.value != null)
      .map((r) => r.value)
      .sort((a, b) => a - b);
    const n = vs.length;
    const md = n ? (n % 2 ? vs[Math.floor(n / 2)] : (vs[n / 2 - 1] + vs[n / 2]) / 2) : null;
    return { g, md };
  });
  const gmax = Math.max(...groupMed.map((x) => x.md || 0), 1);

  return (
    <div>
      <div
        className="grid-4"
        style={{ display: "grid", gridTemplateColumns: "repeat(5,1fr)", gap: 12, marginTop: 20 }}
      >
        {head.map((h) => {
          const yoy = h.val != null && h.prev != null ? +(h.val - h.prev).toFixed(1) : null;
          const rising = yoy > 0;
          const good = h.direction === "higher" ? rising : h.direction === "lower" ? !rising : null;
          const col =
            yoy === 0 || good == null || yoy == null
              ? "var(--muted)"
              : good
                ? "var(--pine)"
                : "var(--red)";
          return (
            <div
              key={h.mid}
              role="button"
              tabIndex={0}
              className="card stat"
              style={{ cursor: "pointer" }}
              onClick={() => onDrill(h.mid)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onDrill(h.mid);
                }
              }}
              title="Open ranking"
            >
              <div className="k">{h.label}</div>
              <div className="v" style={{ fontSize: h.agg === "sum" ? 22 : 26 }}>
                {SIfmt(h.agg === "sum" ? Math.round(h.val) : h.val, h.unit)}
              </div>
              <div className="s" style={{ color: col, fontWeight: 600 }}>
                {yoy == null ? "—" : `${yoy > 0 ? "+" : ""}${yoy}${h.unit === "%" ? "pts" : ""} yoy`}
              </div>
            </div>
          );
        })}
      </div>
      <div className="grid-2" style={{ marginTop: 16, alignItems: "start" }}>
        <div className="card">
          <div className="sec-h">
            <span className="t">Mission group comparison</span>
            <SIselect
              value={groupMetric}
              onChange={setGroupMetric}
              style={{ padding: "4px 8px", fontSize: 12 }}
            >
              {(data.metrics || []).map((m) => (
                <option key={m.metric_id} value={m.metric_id}>
                  {m.metric_id} {m.metric_name}
                </option>
              ))}
            </SIselect>
          </div>
          <div className="mini" style={{ marginBottom: 10 }}>
            {gm ? gm.definition : ""}
          </div>
          {groupMed.map((x) => (
            <div key={x.g} style={{ marginBottom: 9 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: 13,
                  marginBottom: 3,
                }}
              >
                <span style={{ fontWeight: 600 }}>{x.g}</span>
                <span className="mini">{x.md != null && gm ? SIfmt(x.md, gm.unit) : "—"}</span>
              </div>
              <div className="bar">
                <i style={{ width: `${((x.md || 0) / gmax) * 100}%` }} />
              </div>
            </div>
          ))}
        </div>
        <div className="card">
          <div className="sec-h">
            <span className="t">Reading this view</span>
            <span className="x">{y}</span>
          </div>
          <div style={{ fontSize: 13.5, color: "var(--muted)", lineHeight: 1.55 }}>
            Each headline is the sector position for {y}, with the year-on-year move. Click any card
            to rank all universities on that measure. The group panel shows how Go8, ATN, IRU, RUN
            and Unaligned differ on a chosen metric.
          </div>
          <div className="mini" style={{ marginTop: 12 }}>
            Online share and international fee dependence are shown as context, not a score.
            Attrition reads lower-is-better; employment and experience read higher-is-better.
          </div>
        </div>
      </div>
    </div>
  );
}

function SIMarkdown({ md }) {
  const lines = (md || "").split("\n");
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    if (ln.startsWith("|")) {
      const tbl = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        tbl.push(lines[i]);
        i++;
      }
      const rows = tbl
        .filter((r) => !/^\|[\s|:-]+\|$/.test(r))
        .map((r) => r.split("|").slice(1, -1).map((c) => c.trim()));
      blocks.push(
        <table
          key={blocks.length}
          style={{ borderCollapse: "collapse", width: "100%", fontSize: 12, margin: "8px 0" }}
        >
          <tbody>
            {rows.map((r, ri) => (
              <tr key={ri}>
                {r.map((c, ci) =>
                  ri === 0 ? (
                    <th
                      key={ci}
                      style={{
                        textAlign: "left",
                        borderBottom: "1px solid var(--line)",
                        padding: "4px 6px",
                        color: "var(--muted)",
                        fontWeight: 600,
                      }}
                    >
                      {c}
                    </th>
                  ) : (
                    <td
                      key={ci}
                      style={{
                        borderBottom: "1px solid var(--line-soft)",
                        padding: "4px 6px",
                        color: "var(--ink)",
                      }}
                    >
                      {c}
                    </td>
                  )
                )}
              </tr>
            ))}
          </tbody>
        </table>
      );
      continue;
    }
    if (ln.startsWith("# ")) {
      blocks.push(
        <div
          key={blocks.length}
          className="serif"
          style={{ fontSize: 18, fontWeight: 700, color: "var(--ink)", marginTop: 6 }}
        >
          {ln.slice(2)}
        </div>
      );
    } else if (ln.startsWith("## ")) {
      blocks.push(
        <div
          key={blocks.length}
          style={{
            fontSize: 12,
            fontWeight: 700,
            color: "var(--pine)",
            marginTop: 12,
            textTransform: "uppercase",
            letterSpacing: ".4px",
          }}
        >
          {ln.slice(3)}
        </div>
      );
    } else if (ln.startsWith("- ")) {
      blocks.push(
        <div
          key={blocks.length}
          style={{ fontSize: 13, color: "var(--ink)", margin: "3px 0 3px 8px", lineHeight: 1.5 }}
        >
          • {ln.slice(2)}
        </div>
      );
    } else if (ln.trim() === "") {
      blocks.push(<div key={blocks.length} style={{ height: 4 }} />);
    } else {
      blocks.push(
        <div
          key={blocks.length}
          style={{ fontSize: 13.5, color: "var(--muted)", lineHeight: 1.55 }}
        >
          {ln}
        </div>
      );
    }
    i++;
  }
  return <div>{blocks}</div>;
}

function SIProfile({ data, idx, instId, setInstId, year, onToast }) {
  const inst = idx.instById[instId] || data.institutions[0];
  const id = inst.institution_id;
  const domains = data.domains || [...new Set((data.metrics || []).map((m) => m.domain))];
  const [brief, setBrief] = useState(null);
  const [bloading, setBloading] = useState(false);
  const [berr, setBerr] = useState("");
  useEffect(() => {
    setBrief(null);
    setBerr("");
  }, [id, year]);
  const gen = async () => {
    setBloading(true);
    setBerr("");
    setBrief(null);
    try {
      const r = await window.fetch(`${API}/sector/briefing`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ institution_id: id, year }),
      });
      if (!r.ok) throw new Error("Briefing service unavailable (run the orchestrator).");
      setBrief(await r.json());
    } catch (e) {
      setBerr(e.message || "Could not generate briefing");
    } finally {
      setBloading(false);
    }
  };
  const copy = () => {
    if (brief && navigator.clipboard) {
      navigator.clipboard.writeText(brief.markdown).then(() => onToast && onToast("Briefing copied."));
    }
  };
  return (
    <div>
      <div
        className="card"
        style={{
          marginTop: 20,
          display: "flex",
          justifyContent: "space-between",
          gap: 16,
          alignItems: "flex-start",
          flexWrap: "wrap",
        }}
      >
        <div style={{ minWidth: 240 }}>
          <SIselect
            value={id}
            onChange={setInstId}
            style={{ fontSize: 15, fontWeight: 600, minWidth: 260 }}
          >
            {(data.institutions || []).map((i) => (
              <option key={i.institution_id} value={i.institution_id}>
                {i.institution_name}
              </option>
            ))}
          </SIselect>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
            <span className="tagx">{inst.provider_type}</span>
            <span className="stag st-good">{inst.mission_group}</span>
            <span className="tagx">{inst.state}</span>
          </div>
          <div className="mini" style={{ marginTop: 8 }}>
            Registration status: query the TEQSA National Register on demand (not stored in this
            table).
          </div>
        </div>
        <button
          type="button"
          onClick={gen}
          disabled={bloading}
          style={{
            background: bloading ? "var(--bg3)" : "var(--pine)",
            border: "none",
            color: "#fff",
            borderRadius: 10,
            padding: "10px 15px",
            fontSize: 13,
            fontWeight: 600,
            cursor: bloading ? "default" : "pointer",
            whiteSpace: "nowrap",
          }}
        >
          {bloading ? "Generating…" : "Generate client briefing"}
        </button>
      </div>

      {berr && (
        <div
          className="card"
          style={{
            marginTop: 14,
            borderColor: "rgba(255,107,114,.35)",
            background: "rgba(255,107,114,.12)",
            color: "var(--coral)",
            fontSize: 13,
          }}
        >
          {berr}
        </div>
      )}
      {brief && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="sec-h">
            <span className="t">Client briefing</span>
            <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <span className={"stag " + (brief.source === "agent" ? "st-good" : "st-mute")}>
                {brief.source === "agent" ? "analyst agent" : "computed"}
              </span>
              {brief.saved && brief.saved.ok && <span className="tagx">saved to Deliverables</span>}
              <button
                type="button"
                onClick={copy}
                style={{
                  background: "var(--surface)",
                  border: "1px solid var(--line)",
                  color: "var(--pine)",
                  borderRadius: 7,
                  padding: "5px 10px",
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Copy
              </button>
            </span>
          </div>
          <SIMarkdown md={brief.markdown} />
        </div>
      )}

      {domains.map((dom) => {
        const ms = (data.metrics || []).filter((m) => m.domain === dom);
        return (
          <div key={dom} className="card" style={{ marginTop: 14 }}>
            <div className="sec-h">
              <span className="t">{dom}</span>
              <span className="x">{year}</span>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns:
                  "minmax(160px,1.4fr) 90px 150px 70px 110px 66px 130px",
                gap: 8,
                alignItems: "center",
                padding: "0 0 8px",
                borderBottom: "1px solid var(--line-soft)",
                fontSize: 11,
                color: "var(--muted)",
                fontWeight: 600,
              }}
            >
              <span>Metric</span>
              <span>Latest</span>
              <span>Benchmarks</span>
              <span>%ile</span>
              <span>YoY</span>
              <span>Trend</span>
              <span style={{ textAlign: "right" }}>vs sector</span>
            </div>
            {ms.map((m) => {
              const row = SIrow(idx, id, m.metric_id, year);
              const d = row ? SIdir(row.value, row.sector_median, m.direction) : null;
              return (
                <div
                  key={m.metric_id}
                  style={{
                    display: "grid",
                    gridTemplateColumns:
                      "minmax(160px,1.4fr) 90px 150px 70px 110px 66px 130px",
                    gap: 8,
                    alignItems: "center",
                    padding: "10px 0",
                    borderBottom: "1px solid var(--line-soft)",
                  }}
                >
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>
                      {m.metric_id} {m.metric_name}
                    </div>
                    <div className="mini" style={{ marginTop: 1 }}>
                      {m.direction === "neutral" ? "context" : m.direction + " is better"}
                    </div>
                  </div>
                  <div style={{ fontSize: 15, fontWeight: 700, color: "var(--pine)" }}>
                    {row ? SIfmt(row.value, m.unit) : "—"}
                  </div>
                  <div className="mini">
                    S {row ? SIfmt(row.sector_median, m.unit) : "—"}
                    <br />G {row ? SIfmt(row.group_median, m.unit) : "—"} · St{" "}
                    {row ? SIfmt(row.state_median, m.unit) : "—"}
                  </div>
                  <div className="mini">
                    {row && row.percentile_rank != null ? row.percentile_rank + "th" : "—"}
                  </div>
                  <div>
                    <SIYoY
                      v={row ? row.yoy_change : null}
                      pct={row ? row.yoy_pct : null}
                      direction={m.direction}
                    />
                  </div>
                  <div>
                    <SISpark series={SIseries(data, id, m.metric_id)} direction={m.direction} />
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <SIMark d={d} />
                  </div>
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

function SIRanking({
  data,
  idx,
  metricId,
  setMetricId,
  year,
  setYear,
  groupF,
  setGroupF,
  stateF,
  setStateF,
  instId,
  onPick,
}) {
  const m = idx.metricsById[metricId] || data.metrics[0];
  const groups = (data.meta && data.meta.groups) || ["Go8", "ATN", "IRU", "RUN", "Unaligned"];
  const states = [...new Set((data.institutions || []).map((i) => i.state))].sort();
  let rows = (data.rows || []).filter(
    (r) => r.metric_id === metricId && r.year === year && r.value != null
  );
  if (groupF !== "all") rows = rows.filter((r) => r.mission_group === groupF);
  if (stateF !== "all") rows = rows.filter((r) => r.state === stateF);
  const asc = m.direction === "lower";
  rows = [...rows].sort((a, b) => (asc ? a.value - b.value : b.value - a.value));
  return (
    <div>
      <div
        className="card"
        style={{ marginTop: 20, display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}
      >
        <SIselect value={metricId} onChange={setMetricId}>
          {(data.metrics || []).map((x) => (
            <option key={x.metric_id} value={x.metric_id}>
              {x.metric_id} {x.metric_name}
            </option>
          ))}
        </SIselect>
        <SIselect value={String(year)} onChange={(v) => setYear(+v)}>
          {idx.years.map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </SIselect>
        <SIselect value={groupF} onChange={setGroupF}>
          <option value="all">All groups</option>
          {groups.map((g) => (
            <option key={g} value={g}>
              {g}
            </option>
          ))}
        </SIselect>
        <SIselect value={stateF} onChange={setStateF}>
          <option value="all">All states</option>
          {states.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </SIselect>
        <span style={{ flex: 1 }} />
        <span className="mini">
          {m.direction === "neutral"
            ? "ranked high to low (context metric)"
            : asc
              ? "best = lowest"
              : "best = highest"}{" "}
          · {rows.length} shown
        </span>
      </div>
      <div className="card" style={{ marginTop: 14, padding: "6px 16px" }}>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "40px 1fr 110px 70px 120px",
            gap: 8,
            padding: "10px 0",
            borderBottom: "1px solid var(--line-soft)",
            fontSize: 11,
            color: "var(--muted)",
            fontWeight: 600,
          }}
        >
          <span>#</span>
          <span>Institution</span>
          <span>{m.metric_name.length > 18 ? m.metric_id : m.metric_name}</span>
          <span>%ile</span>
          <span>YoY</span>
        </div>
        {rows.map((r, i) => (
          <div
            key={r.institution_id}
            role="button"
            tabIndex={0}
            onClick={() => onPick(r.institution_id)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onPick(r.institution_id);
              }
            }}
            style={{
              display: "grid",
              gridTemplateColumns: "40px 1fr 110px 70px 120px",
              gap: 8,
              alignItems: "center",
              padding: "9px 0",
              borderBottom: "1px solid var(--line-soft)",
              cursor: "pointer",
              background: r.institution_id === instId ? "var(--pine-tint)" : "none",
              borderRadius: 6,
            }}
          >
            <span className="mini" style={{ fontWeight: 700 }}>
              {i + 1}
            </span>
            <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>
              {r.institution_name}{" "}
              <span className="mini" style={{ fontWeight: 400 }}>
                · {r.mission_group} · {r.state}
              </span>
            </span>
            <span style={{ fontSize: 14, fontWeight: 700, color: "var(--pine)" }}>
              {SIfmt(r.value, m.unit)}
            </span>
            <span className="mini">
              {r.percentile_rank != null ? r.percentile_rank + "th" : "—"}
            </span>
            <span>
              <SIYoY v={r.yoy_change} pct={r.yoy_pct} direction={m.direction} />
            </span>
          </div>
        ))}
        {rows.length === 0 && (
          <div className="mini" style={{ padding: "14px 0" }}>
            No institutions match these filters.
          </div>
        )}
      </div>
    </div>
  );
}

function SICompare({ data, idx, cmp, setCmp, year, trend, setTrend }) {
  const domains = data.domains || [...new Set((data.metrics || []).map((m) => m.domain))];
  const setSlot = (i, v) => {
    const n = [...cmp];
    n[i] = v;
    setCmp(n.filter(Boolean));
  };
  const slots = [...cmp];
  while (slots.length < 4) slots.push("");
  return (
    <div>
      <div
        className="card"
        style={{ marginTop: 20, display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}
      >
        {slots.map((s, i) => (
          <SIselect key={i} value={s} onChange={(v) => setSlot(i, v)} style={{ minWidth: 180 }}>
            <option value="">{i < 2 ? "Pick institution" : "Add institution"}</option>
            {(data.institutions || []).map((x) => (
              <option key={x.institution_id} value={x.institution_id}>
                {x.institution_name}
              </option>
            ))}
          </SIselect>
        ))}
        <span style={{ flex: 1 }} />
        <button
          type="button"
          onClick={() => setTrend((t) => !t)}
          style={{
            background: trend ? "var(--pine)" : "var(--surface-2)",
            border: "1px solid var(--line)",
            color: trend ? "#fff" : "var(--muted)",
            borderRadius: 8,
            padding: "7px 12px",
            fontSize: 12,
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          {trend ? "Showing trend" : "Show trend"}
        </button>
      </div>
      <div className="card" style={{ marginTop: 14, overflowX: "auto" }}>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: `minmax(180px,1.3fr) repeat(${cmp.length || 1},minmax(140px,1fr))`,
            gap: 8,
            padding: "6px 0 10px",
            borderBottom: "1px solid var(--line-soft)",
            fontSize: 12,
            fontWeight: 700,
            color: "var(--ink)",
          }}
        >
          <span className="mini" style={{ fontWeight: 600 }}>
            {year} · vs sector median
          </span>
          {cmp.map((id) => (
            <span key={id}>
              {idx.instById[id]
                ? idx.instById[id].short || idx.instById[id].institution_name
                : id}
            </span>
          ))}
        </div>
        {domains.map((dom) => (
          <div key={dom}>
            <div
              className="mini"
              style={{ fontWeight: 700, color: "var(--pine)", margin: "12px 0 4px" }}
            >
              {dom}
            </div>
            {(data.metrics || [])
              .filter((m) => m.domain === dom)
              .map((m) => (
                <div
                  key={m.metric_id}
                  style={{
                    display: "grid",
                    gridTemplateColumns: `minmax(180px,1.3fr) repeat(${cmp.length || 1},minmax(140px,1fr))`,
                    gap: 8,
                    alignItems: "center",
                    padding: "8px 0",
                    borderBottom: "1px solid var(--line-soft)",
                  }}
                >
                  <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
                    {m.metric_id} {m.metric_name}
                  </span>
                  {cmp.map((id) => {
                    const row = SIrow(idx, id, m.metric_id, year);
                    const d = row ? SIdir(row.value, row.sector_median, m.direction) : null;
                    return (
                      <span key={id}>
                        {trend ? (
                          <SISpark series={SIseries(data, id, m.metric_id)} direction={m.direction} />
                        ) : (
                          <span style={{ display: "flex", gap: 7, alignItems: "center" }}>
                            <b style={{ fontSize: 13.5, color: "var(--ink)" }}>
                              {row ? SIfmt(row.value, m.unit) : "—"}
                            </b>
                            {d && d.good != null && (
                              <span
                                style={{
                                  color: d.good ? "var(--pine)" : "var(--red)",
                                  fontSize: 12,
                                }}
                              >
                                {d.above ? "▲" : "▼"}
                              </span>
                            )}
                          </span>
                        )}
                      </span>
                    );
                  })}
                </div>
              ))}
          </div>
        ))}
      </div>
    </div>
  );
}

function SIFeed({ items }) {
  return (
    <div style={{ marginTop: 20, display: "flex", flexDirection: "column", gap: 12 }}>
      {(items || []).map((x, i) => (
        <div
          key={i}
          className="card card-i"
          style={{ display: "grid", gridTemplateColumns: "68px 1fr", gap: 16 }}
        >
          <div style={{ textAlign: "center" }}>
            <div className="serif" style={{ fontSize: 15, fontWeight: 600, color: "var(--pine)" }}>
              {x.src}
            </div>
            <div className="mini" style={{ marginTop: 2 }}>
              {x.date}
            </div>
          </div>
          <div>
            <div
              className="serif"
              style={{ fontSize: 16, fontWeight: 500, color: "var(--ink)", lineHeight: 1.3 }}
            >
              {x.head}
            </div>
            <div style={{ fontSize: 13.5, color: "var(--muted)", marginTop: 7, lineHeight: 1.5 }}>
              {x.so}
            </div>
          </div>
        </div>
      ))}
      {(!items || items.length === 0) && <div className="mini">No sector signals yet.</div>}
    </div>
  );
}

export function SectorIntelView() {
  const [data, setData] = useState(null);
  const [feed, setFeed] = useState(null);
  const [tab, setTab] = useState("dashboard");
  const [instId, setInstId] = useState(null);
  const [metricId, setMetricId] = useState("A05");
  const [groupMetric, setGroupMetric] = useState("A05");
  const [year, setYear] = useState(null);
  const [cmp, setCmp] = useState([]);
  const [groupF, setGroupF] = useState("all");
  const [stateF, setStateF] = useState("all");
  const [trend, setTrend] = useState(false);
  const [toast, setToast] = useState("");

  useEffect(() => {
    SIload().then((d) => {
      setData(d);
      const idx = SIindex(d);
      setYear(idx.latest);
      setInstId(d.institutions && d.institutions[0] ? d.institutions[0].institution_id : null);
      setCmp((d.institutions || []).slice(0, 3).map((i) => i.institution_id));
    });
    window
      .fetch(`${API}/intel/feed`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setFeed(d.items || d))
      .catch(() => {
        markSample("Intel");
        setFeed(SEED_INTEL);
      });
  }, []);

  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(""), 4200);
    return () => clearTimeout(t);
  }, [toast]);

  const TABS = [
    ["dashboard", "Dashboard"],
    ["profile", "Profile"],
    ["ranking", "Ranking"],
    ["compare", "Compare"],
    ["feed", "Feed"],
  ];
  const idx = data ? SIindex(data) : null;
  const sample = data && data.meta && data.meta.sample;

  return (
    <div className="view-wrap">
      <div className="view-inner">
        <ViewHead
          eyebrow="Sector intelligence"
          title="Where every university sits."
          lede="Benchmarked sector metrics for the 43 Australian universities, each read against sector, mission-group and state medians, plus this week's TEQSA, AQF and QILT signals."
        />
        <div style={{ display: "flex", gap: 6, marginTop: 18, flexWrap: "wrap" }}>
          {TABS.map(([v, l]) => (
            <button
              key={v}
              type="button"
              onClick={() => setTab(v)}
              style={{
                background: tab === v ? "var(--pine)" : "var(--surface-2)",
                border: "1px solid var(--line)",
                color: tab === v ? "#fff" : "var(--muted)",
                borderRadius: 9,
                padding: "7px 14px",
                fontSize: 13,
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              {l}
            </button>
          ))}
          <span style={{ flex: 1 }} />
          {tab !== "feed" && data && (
            <SIselect
              value={String(year || "")}
              onChange={(v) => setYear(+v)}
              style={{ padding: "6px 10px" }}
            >
              {(idx ? idx.years : []).map((y) => (
                <option key={y} value={y}>
                  {y}
                </option>
              ))}
            </SIselect>
          )}
        </div>

        {sample && (
          <div
            className="card"
            style={{
              marginTop: 14,
              borderColor: "rgba(244,178,63,.38)",
              background: "var(--gold-tint)",
              color: "var(--gold-soft)",
              fontSize: 12.5,
              display: "flex",
              gap: 10,
              alignItems: "center",
            }}
          >
            <b>Indicative sample data.</b>
            <span>
              Not real DoE/QILT figures — placeholder values so the module runs. Swap in the Phase
              2 pipeline output (sector_intel.json) to go live.
            </span>
          </div>
        )}
        {!sample && data && data.meta && data.meta.data_sources && (
          <div
            className="card"
            style={{ marginTop: 14, fontSize: 11.5, color: "var(--muted)", lineHeight: 1.6 }}
          >
            {data.meta.data_sources.map((s, i) => (
              <div key={i}>
                {s.attribution}
                {s.licence && !s.licence.startsWith("CC BY")
                  ? s.granted
                    ? ` — licensed through ${s.expires || "expiry TBC"}${
                        s.restriction === "no_raw_table_redistribution"
                          ? "; derived figures only, no raw table redistribution"
                          : ""
                      }`
                    : " — reuse pending permission"
                  : ""}
              </div>
            ))}
            <div style={{ marginTop: 4 }}>{data.meta.rights}</div>
          </div>
        )}
        {toast && (
          <div
            className="card"
            role="status"
            aria-live="polite"
            style={{
              marginTop: 14,
              borderColor: "var(--line)",
              background: "var(--pine-tint)",
              color: "var(--pine)",
              fontSize: 13,
            }}
          >
            {toast}
          </div>
        )}

        {!data && tab !== "feed" && (
          <div className="card" style={{ marginTop: 16 }}>
            <div className="mini">Loading sector dataset…</div>
          </div>
        )}

        {data && tab === "dashboard" && (
          <SIDash
            data={data}
            idx={idx}
            year={year}
            groupMetric={groupMetric}
            setGroupMetric={setGroupMetric}
            onDrill={(mid) => {
              setMetricId(mid);
              setTab("ranking");
            }}
          />
        )}
        {data && tab === "profile" && (
          <SIProfile
            data={data}
            idx={idx}
            instId={instId}
            setInstId={setInstId}
            year={year}
            onToast={setToast}
          />
        )}
        {data && tab === "ranking" && (
          <SIRanking
            data={data}
            idx={idx}
            metricId={metricId}
            setMetricId={setMetricId}
            year={year}
            setYear={setYear}
            groupF={groupF}
            setGroupF={setGroupF}
            stateF={stateF}
            setStateF={setStateF}
            instId={instId}
            onPick={(id) => {
              setInstId(id);
              setTab("profile");
            }}
          />
        )}
        {data && tab === "compare" && (
          <SICompare
            data={data}
            idx={idx}
            cmp={cmp}
            setCmp={setCmp}
            year={year}
            trend={trend}
            setTrend={setTrend}
          />
        )}
        {tab === "feed" && <SIFeed items={feed} />}
      </div>
    </div>
  );
}
