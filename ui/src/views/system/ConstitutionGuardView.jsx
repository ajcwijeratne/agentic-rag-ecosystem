import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchJson } from "../../api.js";
import { Stamp, ViewHead } from "../../components/Shared.jsx";
import { useEventBus, useEventSubscription, usePolling } from "../../context.jsx";

const ARTICLE_TITLES = {
  identity: "1. Identity",
  authority: "2. Authority & Decision Rights",
  data: "3. Data & Privacy",
  spend: "4. Spend & Budget",
  memory: "5. Memory & Authority",
  conduct: "6. Conduct & Honesty",
  change: "7. Change & Amendment",
};

const TIER_BADGES = {
  act: ["st-good", "Act (autonomous)"],
  approve: ["st-warn", "Approve (gated)"],
  human: ["st-fail", "Human only"],
};

export function ConstitutionGuardView({ initialSection = "rules" }) {
  const { isLive } = useEventBus();
  const [section, setSection] = useState(initialSection); // rules | tools | actions | ledger
  const [constitution, setConstitution] = useState(null);
  const [toolsData, setToolsData] = useState(null);
  const [actions, setActions] = useState(null);
  const [ledger, setLedger] = useState(null);
  const [kindFilter, setKindFilter] = useState("");
  const [ruleFilter, setRuleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [openArticles, setOpenArticles] = useState({
    identity: true,
    authority: true,
    data: false,
    spend: false,
    memory: false,
    conduct: false,
    change: false,
  });
  const [err, setErr] = useState("");
  const [loadedAt, setLoadedAt] = useState(0);

  const loadStatic = useCallback(async () => {
    setErr("");
    try {
      const [c, t] = await Promise.all([
        fetchJson("/constitution").catch(() => null),
        fetchJson("/guard/tools").catch(() => null),
      ]);
      if (c) setConstitution(c);
      if (t) setToolsData(t);
      if (!c && !t) setErr("Could not load Constitution or Guard endpoints.");
      setLoadedAt(Date.now());
    } catch (e) {
      setErr(e.message || "Could not load Constitution.");
    }
  }, []);

  const loadDynamic = useCallback(async () => {
    const ledgerParams = new URLSearchParams({ limit: "100" });
    if (kindFilter) ledgerParams.set("kind", kindFilter);
    if (ruleFilter) ledgerParams.set("rule", ruleFilter);

    const actionParams = new URLSearchParams({ limit: "50" });
    if (statusFilter) actionParams.set("status", statusFilter);

    try {
      const [l, a] = await Promise.all([
        fetchJson(`/ledger?${ledgerParams.toString()}`).catch(() => null),
        fetchJson(`/guard/actions?${actionParams.toString()}`).catch(() => null),
      ]);
      if (l) setLedger(l.items || []);
      if (a) setActions(a.items || []);
      setLoadedAt(Date.now());
    } catch {
      // handled per panel
    }
  }, [kindFilter, ruleFilter, statusFilter]);

  useEffect(() => {
    loadStatic();
  }, [loadStatic]);

  const liveReloadTimer = useRef(0);
  useEffect(() => () => clearTimeout(liveReloadTimer.current), []);

  usePolling(loadDynamic, isLive ? 120000 : 20000, { enabled: true, immediate: true });

  useEventSubscription(["ledger", "guard_action"], () => {
    clearTimeout(liveReloadTimer.current);
    liveReloadTimer.current = setTimeout(() => {
      loadDynamic();
    }, 250);
  });

  const allRules = constitution?.items || [];
  const rulesByArticle = useMemo(() => {
    const grouped = {};
    for (const r of allRules) {
      const art = r.article || "other";
      if (!grouped[art]) grouped[art] = [];
      grouped[art].push(r);
    }
    return grouped;
  }, [allRules]);

  const ruleIds = useMemo(() => allRules.map((r) => r.id).filter(Boolean), [allRules]);
  const ledgerKinds = useMemo(() => {
    const base = new Set(["authority", "privacy", "safety", "tool_call", "memory", "approval"]);
    for (const row of ledger || []) {
      if (row.kind) base.add(row.kind);
    }
    return Array.from(base).sort();
  }, [ledger]);

  const proseGaps = (constitution?.prose_only || []).length;
  const testGaps = (constitution?.untested || []).length;
  const unplaced = toolsData?.unplaced || [];
  const toolItems = toolsData?.items || [];

  const toggleArticle = (art) =>
    setOpenArticles((prev) => ({ ...prev, [art]: !prev[art] }));

  return (
    <div className="view-wrap">
      <div className="view-inner" style={{ maxWidth: 1120 }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 16,
            flexWrap: "wrap",
          }}
        >
          <ViewHead
            eyebrow="Governance & Enforcement"
            title="Constitution & Guard."
            lede="The rules Apex is bound by (constitution/rules.yaml), the Guard tool-authority tiers (constitution/tools.yaml), queued tool actions, and the live decision ledger."
          />
          <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6 }}>
            <Stamp at={loadedAt} />
            <button
              type="button"
              className="dp-btn"
              onClick={() => {
                loadStatic();
                loadDynamic();
              }}
            >
              Refresh
            </button>
          </div>
        </div>

        {err && (
          <div
            className="card"
            role="alert"
            style={{
              marginTop: 16,
              borderColor: "rgba(255,107,114,.38)",
              background: "rgba(255,107,114,.12)",
              color: "var(--coral)",
              fontSize: 13,
            }}
          >
            {err}
          </div>
        )}

        <div className="const-grid">
          <div className="card stat">
            <div className="k">Constitution</div>
            <div className="v">
              {constitution ? `v${constitution.version}` : "—"}
            </div>
            <div className="s">
              {constitution?.adopted
                ? `Adopted ${constitution.adopted}`
                : "constitution/rules.yaml"}
            </div>
          </div>
          <div className="card stat">
            <div className="k">Rules in force</div>
            <div className="v">
              {constitution ? `${constitution.in_force}/${constitution.rules}` : "—"}
            </div>
            <div className="s">
              {proseGaps === 0 && testGaps === 0
                ? "100% code-enforced & tested"
                : `${proseGaps} prose-only · ${testGaps} untested`}
            </div>
          </div>
          <div className="card stat">
            <div className="k">Guard tools</div>
            <div className="v">{toolsData ? toolItems.length : "—"}</div>
            <div className="s">
              {unplaced.length > 0
                ? `${unplaced.length} unplaced (require approval)`
                : "All visible tools placed in tiers"}
            </div>
          </div>
          <div className="card stat">
            <div className="k">Guard ledger</div>
            <div className="v">{ledger ? ledger.length : "—"}</div>
            <div className="s">
              {(actions || []).filter((a) => a.status === "proposed").length} proposed action(s)
            </div>
          </div>
        </div>

        {unplaced.length > 0 && (
          <div
            className="card"
            role="status"
            style={{
              marginTop: 14,
              borderLeft: "3px solid var(--amber)",
              background: "rgba(245,160,94,.10)",
            }}
          >
            <div style={{ fontSize: 13, fontWeight: 600, color: "var(--amber)" }}>
              ⚠ Unplaced tools detected ({unplaced.length})
            </div>
            <div className="mini" style={{ marginTop: 4, color: "var(--ink)" }}>
              Under <code>authority.unknown-tool-needs-approval</code>, unplaced tools default to{" "}
              <b>approve</b> (or <b>human</b> if matching human-only keywords):{" "}
              <code>{unplaced.join(", ")}</code>
            </div>
          </div>
        )}

        <div className="const-tabs" role="tablist" aria-label="Constitution and Guard sections">
          {[
            ["rules", `Articles & Rules (${allRules.length})`],
            ["tools", `Tool Tiers (${toolItems.length})`],
            ["actions", `Guard Actions (${(actions || []).length})`],
            ["ledger", `Decision Ledger (${(ledger || []).length})`],
          ].map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={section === key}
              className={"content-tab " + (section === key ? "active" : "")}
              onClick={() => setSection(key)}
            >
              {label}
            </button>
          ))}
        </div>

        {section === "rules" && (
          <div style={{ marginTop: 12 }}>
            {!constitution && (
              <div className="card" style={{ marginTop: 12 }}>
                <div className="mini">Loading constitution articles…</div>
              </div>
            )}
            {Object.entries(rulesByArticle).map(([art, list]) => {
              const isOpen = Boolean(openArticles[art]);
              return (
                <div key={art} className="const-article">
                  <button
                    type="button"
                    className="const-article-head"
                    aria-expanded={isOpen}
                    onClick={() => toggleArticle(art)}
                  >
                    <div>
                      <div style={{ fontSize: 15, fontWeight: 600 }}>
                        {ARTICLE_TITLES[art] || art}
                      </div>
                      <div className="mini" style={{ marginTop: 2 }}>
                        {list.length} rule{list.length === 1 ? "" : "s"}
                      </div>
                    </div>
                    <span className="stag st-good">{isOpen ? "Hide ▲" : "Expand ▼"}</span>
                  </button>

                  {isOpen &&
                    list.map((r) => (
                      <div key={r.id} className="const-rule">
                        <div className="const-rule-head">
                          <span className="const-rule-id">{r.id}</span>
                          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            <span
                              className={
                                "stag " + (r.status === "in_force" ? "st-good" : "st-warn")
                              }
                            >
                              {r.status || "in_force"}
                            </span>
                            {r.prose_only ? (
                              <span className="stag st-warn">
                                prose only{r.phase ? ` (${r.phase})` : ""}
                              </span>
                            ) : (
                              <span className="stag st-good">
                                {(r.enforced_by || []).length} enforcer
                                {(r.enforced_by || []).length === 1 ? "" : "s"}
                              </span>
                            )}
                            {r.untested ? (
                              <span className="stag st-fail">
                                untested{r.phase ? ` (${r.phase})` : ""}
                              </span>
                            ) : (
                              <span className="stag st-good">
                                {(r.tests || []).length} test
                                {(r.tests || []).length === 1 ? "" : "s"}
                              </span>
                            )}
                          </div>
                        </div>
                        <div className="const-rule-text">{r.text}</div>
                        {r.source && (
                          <div className="mini" style={{ marginTop: 6 }}>
                            Source: {r.source}
                            {r.decided ? ` · Decided ${r.decided}` : ""}
                          </div>
                        )}
                        {((r.enforced_by || []).length > 0 || (r.tests || []).length > 0) && (
                          <div className="const-badges">
                            {(r.enforced_by || []).map((enf) => (
                              <span key={enf} className="const-code-badge" title="Enforcer">
                                ⚙ {enf}
                              </span>
                            ))}
                            {(r.tests || []).map((tst) => (
                              <span key={tst} className="const-code-badge" title="Verification test">
                                ✓ {tst}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                </div>
              );
            })}
          </div>
        )}

        {section === "tools" && (
          <div className="card" style={{ marginTop: 16 }}>
            <div className="sec-h">
              <span className="t">Guard tool tiers</span>
              <span className="x">
                {toolItems.length} visible · {unplaced.length} unplaced
              </span>
            </div>
            {toolItems.length === 0 && (
              <div className="mini">No tools returned by /guard/tools.</div>
            )}
            {toolItems.map((t) => {
              const [cls, label] = TIER_BADGES[t.tier] || ["st-warn", t.tier || "approve"];
              return (
                <div key={t.name} className="kv" style={{ alignItems: "center" }}>
                  <span style={{ minWidth: 0 }}>
                    <code style={{ color: "var(--ink)", fontWeight: 600 }}>{t.name}</code>
                    <div className="mini" style={{ marginTop: 2 }}>
                      {t.why}
                    </div>
                  </span>
                  <span style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0 }}>
                    {!t.placed && <span className="stag st-warn">unplaced</span>}
                    <span className={"stag " + cls}>{label}</span>
                  </span>
                </div>
              );
            })}
          </div>
        )}

        {section === "actions" && (
          <div className="card" style={{ marginTop: 16 }}>
            <div className="sec-h">
              <span className="t">Guard tool actions</span>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <select
                  className="delivery-select"
                  style={{ width: "auto", padding: "5px 10px", fontSize: 12 }}
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  aria-label="Filter Guard actions by status"
                >
                  <option value="">All statuses</option>
                  {["proposed", "approved", "running", "done", "rejected", "failed"].map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            {(!actions || actions.length === 0) && (
              <div className="mini">No Guard tool actions recorded for this filter.</div>
            )}
            {(actions || []).map((a) => {
              const stCls =
                a.status === "done" || a.status === "approved"
                  ? "st-good"
                  : a.status === "failed" || a.status === "rejected"
                    ? "st-fail"
                    : "st-warn";
              return (
                <div key={a.action_id} className="kv" style={{ alignItems: "flex-start" }}>
                  <span style={{ minWidth: 0 }}>
                    <div>
                      <strong style={{ color: "var(--ink)" }}>{a.display || a.tool}</strong>
                      <span className="mini" style={{ marginLeft: 8 }}>
                        tier: {a.tier} · route: {a.route || "—"}
                      </span>
                    </div>
                    {a.reason && (
                      <div className="mini" style={{ marginTop: 3, color: "var(--ink)" }}>
                        {a.reason}
                      </div>
                    )}
                    {a.args && Object.keys(a.args).length > 0 && (
                      <pre
                        style={{
                          marginTop: 6,
                          padding: "6px 8px",
                          background: "var(--surface-2)",
                          borderRadius: 6,
                          fontSize: 11,
                          overflowX: "auto",
                          maxWidth: "100%",
                        }}
                      >
                        {JSON.stringify(a.args)}
                      </pre>
                    )}
                  </span>
                  <span style={{ textAlign: "right", flexShrink: 0 }}>
                    <span className={"stag " + stCls}>{a.status}</span>
                    <div className="mini" style={{ marginTop: 4 }}>
                      {String(a.created_at || "").replace("T", " ").slice(0, 19)}
                    </div>
                  </span>
                </div>
              );
            })}
          </div>
        )}

        {section === "ledger" && (
          <div className="card" style={{ marginTop: 16 }}>
            <div className="ledger-filters">
              <strong style={{ fontSize: 13, color: "var(--ink)" }}>Live Guard Ledger</strong>
              <span style={{ flex: 1 }} />
              <select
                className="delivery-select"
                style={{ width: "auto", padding: "6px 10px", fontSize: 12 }}
                value={kindFilter}
                onChange={(e) => setKindFilter(e.target.value)}
                aria-label="Filter ledger by kind"
              >
                <option value="">All kinds</option>
                {ledgerKinds.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
              <select
                className="delivery-select"
                style={{ width: "auto", padding: "6px 10px", fontSize: 12 }}
                value={ruleFilter}
                onChange={(e) => setRuleFilter(e.target.value)}
                aria-label="Filter ledger by constitution rule"
              >
                <option value="">All rules</option>
                {ruleIds.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </div>

            {(!ledger || ledger.length === 0) && (
              <div className="mini">No ledger entries match the selected filters.</div>
            )}
            {(ledger || []).map((row) => {
              const verdictCls =
                row.result === "run" || row.result === "done" || row.result === "approved"
                  ? "st-good"
                  : row.result === "refuse" || row.result === "failed" || row.result === "corrected"
                    ? "st-fail"
                    : "st-warn";
              const detailText =
                row.detail && typeof row.detail === "object" && Object.keys(row.detail).length > 0
                  ? JSON.stringify(row.detail)
                  : "";
              return (
                <div key={row.id} className="ledger-row">
                  <span className="mono mini">
                    {String(row.at || "").replace("T", " ").slice(0, 19)}
                  </span>
                  <span>
                    <span className="tagx">{row.kind}</span>
                  </span>
                  <span style={{ minWidth: 0 }}>
                    <strong style={{ color: "var(--ink)" }}>{row.action || "—"}</strong>
                    {row.rule && (
                      <span
                        className="mono"
                        style={{ marginLeft: 8, fontSize: 11.5, color: "var(--gold-soft)" }}
                      >
                        [{row.rule}]
                      </span>
                    )}
                    {row.route && (
                      <span className="mini" style={{ marginLeft: 8 }}>
                        via {row.route}
                      </span>
                    )}
                    {detailText && (
                      <div
                        className="mini mono"
                        style={{
                          marginTop: 3,
                          wordBreak: "break-word",
                          color: "var(--muted)",
                        }}
                      >
                        {detailText.slice(0, 260)}
                      </div>
                    )}
                  </span>
                  <span>
                    <span className={"stag " + verdictCls}>{row.result || "recorded"}</span>
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
