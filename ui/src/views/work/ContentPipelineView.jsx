import React, { useCallback, useEffect, useState } from "react";
import { API, markSample } from "../../api.js";
import { ViewHead } from "../../components/Shared.jsx";

const SEED_CONTENT = {
  Ideas: [
    {
      t: "Why TEQSA's teaching-qualification signal reshapes academic hiring",
      p: "LinkedIn",
      pillar: "Teaching quality and regulation",
      audience: "Academic leaders",
      intent: "Provoke",
      format: "Point-of-view post",
      priority: 86,
      confidence: "High",
      effort: "Medium",
      next_action: "Find one TEQSA source and turn the signal into a hiring-risk angle.",
      signal: "High relevance",
      source: "Sector intel",
      evidence: "Needs source",
      due: "This week",
    },
    {
      t: "The micro-credential demand gap nobody costs",
      p: "Article",
      pillar: "Micro-credentials and workforce demand",
      audience: "University executives",
      intent: "Educate",
      format: "Long-form article",
      priority: 91,
      confidence: "Medium",
      effort: "High",
      next_action: "Build the cost model and add a concrete workforce-demand example.",
      signal: "Strategic gap",
      source: "Idea backlog",
      evidence: "Partial",
      due: "Next week",
    },
  ],
  Drafts: [
    {
      t: "Adaptive versus technical: where education leaders misread the problem",
      p: "LinkedIn",
      m: "draft 2",
      pillar: "AI in academic operations",
      audience: "Education leaders",
      intent: "Provoke",
      format: "LinkedIn post",
      priority: 88,
      confidence: "High",
      effort: "Low",
      next_action:
        "Tighten the hook and add a sharper contrast between systems change and tooling.",
      signal: "Ready to sharpen",
      source: "Draft",
      evidence: "Strong",
      due: "Today",
    },
  ],
  Editing: [
    {
      t: "What AI agents already do in academic operations",
      p: "LinkedIn",
      m: "Tue 8:00am",
      pillar: "AI in academic operations",
      audience: "Operations leaders",
      intent: "Educate",
      format: "LinkedIn post",
      priority: 76,
      confidence: "High",
      effort: "Low",
      next_action: "Prepare a follow-up prompt for comments and save useful replies.",
      signal: "Good timing",
      source: "Calendar",
      evidence: "Strong",
      due: "Tue 8:00am",
    },
  ],
  Ready: [
    {
      t: "The university teaching deficit is an operating-model problem",
      p: "LinkedIn",
      m: "QA ready",
      pillar: "University leadership",
      audience: "Academic executives",
      intent: "Provoke",
      format: "LinkedIn post",
      priority: 82,
      confidence: "High",
      effort: "Low",
      next_action: "Run final QA review and prepare publish handoff.",
      signal: "Ready for QA",
      source: "Writing pipeline",
      evidence: "Performance signal",
      views: "3.1k views",
      engagement: "Strong",
    },
    {
      t: "Andragogy is not a footnote",
      p: "Article",
      m: "QA ready",
      pillar: "Teaching quality and regulation",
      audience: "Learning leaders",
      intent: "Educate",
      format: "Article",
      priority: 69,
      confidence: "High",
      effort: "Medium",
      next_action: "Run final QA review before publish.",
      signal: "Ready for QA",
      source: "Writing pipeline",
      evidence: "Performance signal",
      views: "1.2k reads",
      engagement: "Steady",
    },
  ],
};

const CONTENT_ORDER = ["Ideas", "Drafts", "Editing", "Ready", "Published"];
const CONTENT_PILLARS = [
  "AI in academic operations",
  "Teaching quality and regulation",
  "Micro-credentials and workforce demand",
  "University leadership",
  "Education system design",
];
const normText = (v) => String(v || "").toLowerCase();
const uniq = (arr) =>
  Array.from(new Set((arr || []).filter(Boolean))).sort((a, b) => a.localeCompare(b));

function contentStatusClass(stage, item) {
  if (stage === "Published") return "st-good";
  if (stage === "Ready")
    return /strong|high|review/i.test(item.engagement || item.m || item.signal || "")
      ? "st-good"
      : "st-mute";
  if (stage === "Editing") return "st-warn";
  if (/needs|partial|source|gap/i.test(item.evidence || "")) return "st-warn";
  return "st-good";
}

function scoreContentItem(item, stage) {
  let score = Number(item.priority ?? 54);
  if (stage === "Drafts") score += 8;
  if (stage === "Editing") score += 5;
  if (stage === "Ready")
    score += /strong|3\.1k|views|reads|review/i.test(
      item.engagement + " " + item.m + " " + item.signal
    )
      ? 9
      : 3;
  if (stage === "Published") score += 3;
  if (/high/i.test(item.confidence || "")) score += 5;
  if (/needs|missing/i.test(item.evidence || "")) score -= 8;
  if (/low/i.test(item.effort || "")) score += 4;
  return Math.max(0, Math.min(100, score));
}

function contentActionsFor(item, stage) {
  const actions = [];
  const add = (key, label, detail) => actions.push({ key, label, detail });
  if (stage === "Ideas") {
    add(
      "expand_idea",
      "Expand idea",
      `Shape this into a ${item.format || item.p || "content"} angle for ${item.audience || "the target audience"}.`
    );
    add(
      "find_evidence",
      "Find evidence",
      /strong|performance/i.test(item.evidence || "")
        ? "Attach the strongest source to the card."
        : "Add source material before drafting."
    );
    add(
      "recommend_format",
      "Recommend format",
      `${item.p || "LinkedIn"} remains the best first channel for this audience.`
    );
  } else if (stage === "Drafts") {
    add("improve_hook", "Improve hook", "Open with the tension, not the topic.");
    add(
      "voice_check",
      "Voice check",
      "Tighten the argument against the established thought-leadership style."
    );
    add(
      "move_to_editing",
      "Move to editing",
      "Send this through the voice pass once the draft is coherent."
    );
  } else if (stage === "Editing") {
    add(
      "tighten_voice",
      "Tighten voice",
      "Make the piece sharper, cleaner, and closer to the intended audience."
    );
    add("prepare_qa", "Prepare QA", "Confirm claims, evidence, and format before moving to ready.");
    add("resolve_gaps", "Resolve gaps", `Address ${item.evidence || "any evidence gaps"} before review.`);
  } else if (stage === "Ready") {
    add("qa_review", "QA review", "Check claims, audience fit, format, and brand readiness.");
    add("publish", "Publish", "Record publication details and move this piece to 04_Published.");
    add(
      "prepare_publish_handoff",
      "Prepare publish handoff",
      "Preserve final notes and publish guidance in the Markdown file."
    );
  } else {
    add(
      "record_outcome",
      "Record outcome",
      "Capture publish URL, performance signal, and follow-up opportunity."
    );
    add("archive_learning", "Archive learning", "Keep final notes in the vault for reuse.");
  }
  return actions;
}

function inferContentItem(item, stage, index) {
  const title = item.t || item.title || "Untitled content";
  const pillar =
    item.pillar ||
    item.theme ||
    (/AI|agent/i.test(title)
      ? "AI in academic operations"
      : /TEQSA|teaching|Andragogy/i.test(title)
        ? "Teaching quality and regulation"
        : /micro/i.test(title)
          ? "Micro-credentials and workforce demand"
          : "University leadership");
  const out = {
    ...item,
    id: item.id || `${stage}-${index}-${title}`,
    t: title,
    p: item.p || item.platform || item.channel || "LinkedIn",
    pillar,
    audience: item.audience || "Education leaders",
    intent:
      item.intent || (stage === "Ready" ? "Review" : stage === "Published" ? "Published" : "Educate"),
    format: item.format || item.type || item.p || "Post",
    confidence: item.confidence || (stage === "Ideas" ? "Medium" : "High"),
    effort: item.effort || (stage === "Ideas" ? "Medium" : "Low"),
    source: item.source || (stage === "Ready" || stage === "Published" ? "Writing pipeline" : stage),
    evidence: item.evidence || (stage === "Ideas" ? "Needs source" : "Partial"),
    next_action:
      item.next_action ||
      (stage === "Published"
        ? "Record performance and follow-up ideas."
        : stage === "Ready"
          ? "Run final QA review before publishing."
          : "Move this item to its next useful state."),
    signal:
      item.signal ||
      (stage === "Published"
        ? "Published"
        : stage === "Ready"
          ? "Ready for QA"
          : stage === "Drafts"
            ? "Needs polish"
            : "Priority candidate"),
    due: item.due || item.m || "",
    stage,
  };
  out.score = scoreContentItem(out, stage);
  out.st = contentStatusClass(stage, out);
  out.actions = item.actions || contentActionsFor(out, stage);
  out.related = item.related || [
    { label: "Pillar", value: out.pillar },
    { label: "Audience", value: out.audience },
    { label: "Intent", value: out.intent },
    { label: "Source", value: out.source },
  ];
  return out;
}

function flattenContent(cols) {
  return CONTENT_ORDER.flatMap((stage) =>
    (((cols || {})[stage]) || []).map((item, index) => inferContentItem(item, stage, index))
  );
}

const CONTENT_AGENT_ACTIONS = [
  { key: "brief", title: "Build content brief", hint: "Angle, audience, CTA", subagent: "brief-builder", department: "content_studio" },
  { key: "evidence", title: "Find evidence", hint: "Claims and sources", subagent: "research-producer", department: "content_studio" },
  { key: "draft", title: "Draft the piece", hint: "First usable version", subagent: "content-creator", department: "marketing_sales" },
  { key: "voice", title: "Tighten voice", hint: "Aaron-style edit", subagent: "copywriter", department: "marketing_sales" },
  { key: "review", title: "Run QA review", hint: "Claims and brand", subagent: "qa-brand-reviewer", department: "content_studio" },
  { key: "publish", title: "Publish", hint: "Move to published", subagent: "content-creator", department: "marketing_sales" },
];

function contentActionPrompt(action, item) {
  const brief = [
    `Content item: ${item.t}`,
    `Stage: ${item.stage}`,
    `Channel: ${item.p}`,
    `Strategic pillar: ${item.pillar}`,
    `Audience: ${item.audience}`,
    `Intent: ${item.intent}`,
    `Format: ${item.format}`,
    `Evidence status: ${item.evidence}`,
    `Priority score: ${item.score}/100`,
    `Current signal: ${item.signal}`,
    `Recommended next action: ${item.next_action}`,
  ].join("\n");
  const guardrail =
    "Use only the content metadata above. Do not invent metrics, source links, dates, client names, or facts. If a detail is missing, say it is not recorded. Return concise, ready-to-use output.";
  if (action.key === "brief")
    return `${brief}\n\n${guardrail}\nCreate a content brief with audience insight, central claim, angle, structure, CTA, and what must be true before drafting.`;
  if (action.key === "evidence")
    return `${brief}\n\n${guardrail}\nCreate an evidence plan. Identify claim risks, missing source types, search targets, and the minimum evidence needed before publication.`;
  if (action.key === "draft")
    return `${brief}\n\n${guardrail}\nDraft the content in the recommended format. Keep it sharp, useful, and appropriate for the channel.`;
  if (action.key === "voice")
    return `${brief}\n\n${guardrail}\nRewrite or shape the item in Aaron's thought-leadership voice: direct, analytical, and non-fluffy. Include a stronger hook and closing line.`;
  if (action.key === "review")
    return `${brief}\n\n${guardrail}\nRun a pre-publication QA review. Check claims, audience fit, format fit, tone, risk, and readiness. Give a publish/hold recommendation.`;
  if (action.key === "publish")
    return `${brief}\n\n${guardrail}\nCreate a publication record. Include publication checklist, suggested publish copy, final caveats, metadata to preserve, and the first follow-up signal to watch.`;
  return brief;
}

function ContentDrawer({ item, onClose, onChanged }) {
  const [busy, setBusy] = useState("");
  const [outputs, setOutputs] = useState({});
  useEffect(() => {
    setBusy("");
    setOutputs({});
  }, [item?.id]);
  if (!item) return null;
  const runContentAgentAction = async (action) => {
    setBusy(action.key);
    setOutputs((o) => ({ ...o, [action.key]: "Running..." }));
    try {
      const prompt = contentActionPrompt(action, item);
      const resp = await window.fetch(`${API}/content/action`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: action.key,
          query: prompt,
          department: action.department,
          subagent: action.subagent,
          item,
          conversation_history: [],
        }),
      });
      const d = await resp.json();
      if (!resp.ok || !d.ok) throw new Error(d.detail || d.error || "Agent service unavailable");
      if (!String(d.answer || "").trim()) throw new Error("Agent returned no generated output");
      if (!d.persisted) throw new Error("The action ran, but the vault write was not confirmed");
      const suffix = d.path ? `\n\nSaved to Obsidian: ${d.path}` : "";
      setOutputs((o) => ({
        ...o,
        [action.key]: { status: "done", text: d.answer + suffix, path: d.path || "" },
      }));
      if (onChanged) onChanged(d);
    } catch (e) {
      setOutputs((o) => ({
        ...o,
        [action.key]: {
          status: "error",
          text: `Could not run the agent action.\n\n${e.message || e}\n\nNo local placeholder was used. Start the orchestrator on ${API} and try again.`,
        },
      }));
    } finally {
      setBusy("");
    }
  };
  const runAssistedAction = async (action) => {
    const key = `assist-${action.key}`;
    setBusy(key);
    setOutputs((o) => ({ ...o, [key]: "Running..." }));
    try {
      const resp = await window.fetch(`${API}/content/assist`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: action.key,
          label: action.label,
          detail: action.detail,
          item,
        }),
      });
      const d = await resp.json();
      if (!resp.ok || !d.ok) throw new Error(d.detail || d.error || "Assisted action unavailable");
      if (!String(d.answer || "").trim()) throw new Error("Agent returned no improvement plan");
      if (!d.persisted) throw new Error("The improvement plan was not confirmed in the vault");
      const suffix = d.path ? `\n\nSaved to Obsidian: ${d.path}` : "";
      setOutputs((o) => ({
        ...o,
        [key]: { status: "done", text: d.answer + suffix, path: d.path || "" },
      }));
      if (onChanged) onChanged(d);
    } catch (e) {
      setOutputs((o) => ({
        ...o,
        [key]: {
          status: "error",
          text: `Could not run assisted action.\n\n${e.message || e}\n\nNo local placeholder was used.`,
        },
      }));
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="delivery-drawer-bg" onClick={onClose}>
      <aside
        className="delivery-drawer"
        onClick={(e) => e.stopPropagation()}
        aria-label="Content intelligence detail"
      >
        <div className="drawer-top">
          <div>
            <div className="cap-tag">
              {item.stage} · {item.pillar}
            </div>
            <h2 className="serif drawer-title">{item.t}</h2>
            <div className="delivery-meta">
              <span className={"stag " + item.st}>{item.signal}</span>
              <span className="tagx">{item.p}</span>
              <span className="tagx">{item.score}/100 priority</span>
            </div>
          </div>
          <button
            type="button"
            className="drawer-close"
            onClick={onClose}
            aria-label="Close content detail"
          >
            ×
          </button>
        </div>
        <div className="drawer-grid">
          <div className="drawer-tile">
            <div className="k">Audience</div>
            <div className="v">{item.audience}</div>
          </div>
          <div className="drawer-tile">
            <div className="k">Intent</div>
            <div className="v">{item.intent}</div>
          </div>
          <div className="drawer-tile">
            <div className="k">Format</div>
            <div className="v">{item.format}</div>
          </div>
          <div className="drawer-tile">
            <div className="k">Effort</div>
            <div className="v">{item.effort}</div>
          </div>
        </div>
        <div className="drawer-section">
          <div className="sec-h">
            <span className="t">Recommended next action</span>
            <span className="x">content system</span>
          </div>
          <div className="sticky">{item.next_action}</div>
        </div>
        <div className="drawer-section">
          <div className="sec-h">
            <span className="t">Execute with agent</span>
            <span className="x">{busy ? "running" : "ready"}</span>
          </div>
          <div className="agent-actions">
            {CONTENT_AGENT_ACTIONS.map((a) => (
              <button
                key={a.key}
                type="button"
                className="agent-action"
                disabled={Boolean(busy)}
                onClick={() => runContentAgentAction(a)}
              >
                <b>{busy === a.key ? "Running..." : a.title}</b>
                <span>{a.hint}</span>
              </button>
            ))}
          </div>
          {Object.entries(outputs).map(([k, v]) => {
            const out =
              typeof v === "string"
                ? { status: v === "Running..." ? "running" : "done", text: v }
                : v;
            return (
              <div
                key={k}
                className={
                  "agent-output " +
                  (out.status === "error"
                    ? "agent-output-error"
                    : out.status === "running"
                      ? "agent-output-running"
                      : "")
                }
              >
                <b>{(CONTENT_AGENT_ACTIONS.find((a) => a.key === k) || {}).title || k}</b>
                <span className="agent-output-label">
                  {out.status === "done"
                    ? "Generated output"
                    : out.status === "error"
                      ? "Execution error"
                      : "Running agent"}
                </span>
                {"\n"}
                {out.text}
              </div>
            );
          })}
        </div>
        <div className="drawer-section">
          <div className="sec-h">
            <span className="t">Assisted actions</span>
            <span className="x">{item.actions.length}</span>
          </div>
          <div className="agent-actions">
            {item.actions.map((x) => (
              <button
                key={x.key}
                type="button"
                className="agent-action"
                disabled={Boolean(busy)}
                onClick={() => runAssistedAction(x)}
              >
                <b>{busy === `assist-${x.key}` ? "Running..." : x.label}</b>
                <span>{x.detail}</span>
              </button>
            ))}
          </div>
        </div>
        <div className="drawer-section">
          <div className="sec-h">
            <span className="t">Signals</span>
            <span className="x">{item.confidence} confidence</span>
          </div>
          <div className="drawer-list">
            <div className="drawer-row">
              <span>Evidence</span>
              <span
                className={
                  "stag " +
                  (/strong|performance/i.test(item.evidence)
                    ? "st-good"
                    : /needs|missing/i.test(item.evidence)
                      ? "st-warn"
                      : "st-mute")
                }
              >
                {item.evidence}
              </span>
            </div>
            <div className="drawer-row">
              <span>Source material</span>
              <span className="mini">{item.source}</span>
            </div>
            <div className="drawer-row">
              <span>Timing</span>
              <span className="mini">{item.due || item.m || "No date set"}</span>
            </div>
            <div className="drawer-row">
              <span>Vault file</span>
              <span className="mini">{item.path || "Created on first agent action"}</span>
            </div>
          </div>
        </div>
        <div className="drawer-section">
          <div className="sec-h">
            <span className="t">Connected intelligence</span>
            <span className="x">system map</span>
          </div>
          <div className="drawer-linkgrid">
            {item.related.map((x) => (
              <div key={x.label} className="drawer-link">
                <b>{x.label}</b>
                <span>{x.value}</span>
              </div>
            ))}
          </div>
        </div>
      </aside>
    </div>
  );
}

export function ContentPipelineView() {
  const [cols, setCols] = useState(null);
  const [selected, setSelected] = useState(null);
  const [query, setQuery] = useState("");
  const [pillar, setPillar] = useState("All pillars");
  const [channel, setChannel] = useState("All channels");
  const [view, setView] = useState("Now");
  const [loadState, setLoadState] = useState("loading");
  const [newIdea, setNewIdea] = useState({
    title: "",
    p: "LinkedIn",
    pillar: "",
    audience: "",
    notes: "",
  });
  const [createBusy, setCreateBusy] = useState(false);
  const [createMsg, setCreateMsg] = useState("");
  const [intelIdea, setIntelIdea] = useState({
    count: 3,
    p: "Article",
    pillar: "",
    audience: "",
    source_query: "",
  });
  const [intelBusy, setIntelBusy] = useState(false);
  const [intelMsg, setIntelMsg] = useState("");

  const loadContent = useCallback(() => {
    setLoadState("loading");
    return window
      .fetch(`${API}/content/pipeline`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        setCols(d);
        setLoadState("ready");
        return d;
      })
      .catch(() => {
        markSample("Content");
        setCols(SEED_CONTENT);
        setLoadState("fallback");
        return SEED_CONTENT;
      });
  }, []);

  useEffect(() => {
    loadContent();
  }, [loadContent]);

  const createIdea = async () => {
    if (!newIdea.title.trim()) {
      setCreateMsg("Name the writing idea first.");
      return;
    }
    setCreateBusy(true);
    setCreateMsg("Creating idea...");
    try {
      const resp = await window.fetch(`${API}/content/ideas`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: newIdea.title.trim(),
          p: newIdea.p,
          pillar: newIdea.pillar.trim() || null,
          audience: newIdea.audience.trim() || null,
          notes: newIdea.notes.trim() || null,
        }),
      });
      const d = await resp.json();
      if (!resp.ok || !d.ok) throw new Error(d.detail || "Could not create writing idea");
      setCreateMsg(`Created in Obsidian: ${d.path}`);
      setNewIdea({ title: "", p: "LinkedIn", pillar: "", audience: "", notes: "" });
      await loadContent();
    } catch (e) {
      setCreateMsg(`${e.message || e}. No local placeholder was created.`);
    } finally {
      setCreateBusy(false);
    }
  };

  const generateIntelIdeas = async () => {
    setIntelBusy(true);
    setIntelMsg("Generating ideas from sector intel...");
    try {
      const resp = await window.fetch(`${API}/content/ideas/from-intel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          count: Number(intelIdea.count) || 3,
          p: intelIdea.p,
          pillar: intelIdea.pillar.trim() || null,
          audience: intelIdea.audience.trim() || null,
          source_query: intelIdea.source_query.trim() || null,
          use_agent: true,
        }),
      });
      const d = await resp.json();
      if (!resp.ok || !d.ok) throw new Error(d.detail || "Could not generate ideas from intel");
      setIntelMsg(`Created ${d.items.length} idea${d.items.length === 1 ? "" : "s"} in Obsidian.`);
      await loadContent();
    } catch (e) {
      setIntelMsg(`${e.message || e}. No local ideas were created.`);
    } finally {
      setIntelBusy(false);
    }
  };

  const all = flattenContent(cols || SEED_CONTENT);
  const channels = uniq(all.map((x) => x.p));
  const pillars = uniq([...CONTENT_PILLARS, ...all.map((x) => x.pillar)]);
  const rhythmViews = [
    "Now",
    "This week",
    "Needs evidence",
    "Needs voice",
    "Ready for QA",
    "Published",
  ];
  const filtered = all.filter((item) => {
    const hay = [
      item.t,
      item.p,
      item.pillar,
      item.audience,
      item.intent,
      item.signal,
      item.next_action,
      item.evidence,
    ]
      .map(normText)
      .join(" ");
    const rhythmOk =
      view === "Now"
        ? item.score >= 78 || item.stage === "Drafts" || item.stage === "Editing"
        : view === "This week"
          ? /today|week|tue|wed|thu|fri|mon|sat|sun/i.test(item.due || item.m || "") ||
            item.score >= 82
          : view === "Needs evidence"
            ? item.stage === "Ideas" ||
              /needs|partial|source|evidence/i.test(item.evidence + " " + item.signal)
            : view === "Needs voice"
              ? item.stage === "Drafts" ||
                /voice|polish|draft/i.test(item.signal + " " + item.next_action)
              : view === "Ready for QA"
                ? item.stage === "Editing" || item.stage === "Ready"
                : view === "Published"
                  ? item.stage === "Published"
                  : true;
    return (
      (!query.trim() || hay.includes(normText(query))) &&
      (pillar === "All pillars" || item.pillar === pillar) &&
      (channel === "All channels" || item.p === channel) &&
      rhythmOk
    );
  });
  const visibleByStage = CONTENT_ORDER.reduce(
    (acc, stage) => ({ ...acc, [stage]: filtered.filter((x) => x.stage === stage) }),
    {}
  );
  const nextBest = [...all].sort((a, b) => b.score - a.score)[0];
  const draftingCount = all.filter((x) => x.stage === "Drafts").length;
  const ideaCount = all.filter((x) => x.stage === "Ideas").length;
  const editingCount = all.filter((x) => x.stage === "Editing").length;
  const ready = all.filter((x) => x.stage === "Ready");
  const publishedCount = all.filter((x) => x.stage === "Published").length;
  const readySignal = ready.length ? `${ready.length} ready for QA` : "no ready items";
  const gaps = CONTENT_PILLARS.filter((p) => !all.some((x) => x.pillar === p));
  const summary = [
    {
      k: "Next best action",
      v: nextBest?.next_action || "Add a content item to start the system.",
      s: nextBest ? nextBest.t : "No pipeline data",
    },
    {
      k: "Pipeline health",
      v: draftingCount < 2 ? "Thin drafting" : "Balanced",
      s: `${ideaCount} ideas · ${draftingCount} drafts`,
    },
    {
      k: "Review queue",
      v: readySignal,
      s: ready.length ? "final quality gate" : "move edited work to QA",
    },
    {
      k: "Published",
      v: publishedCount,
      s: publishedCount ? "live content records" : "nothing published yet",
    },
  ];
  const maxPillar = Math.max(1, ...pillars.map((p) => all.filter((x) => x.pillar === p).length));
  const smartCards = [
    {
      k: "Content gap",
      v: gaps[0] || "No obvious gap",
      s: gaps[0]
        ? `Generate one idea for ${gaps[0]}.`
        : "All strategic pillars have representation.",
    },
    {
      k: "Draft pressure",
      v: draftingCount ? `${draftingCount} in draft` : "No drafts",
      s: draftingCount ? "Run voice pass when the draft is usable." : "Draft one idea into 01_Drafts.",
    },
    {
      k: "Editing queue",
      v: editingCount ? `${editingCount} in editing` : "No edits",
      s: editingCount ? "Run QA when voice is tight." : "Move drafts into 02_Editing after voice work.",
    },
    {
      k: "Publish queue",
      v: ready.length ? `${ready.length} ready` : "No ready items",
      s: ready.length
        ? "Use Publish to move finished work into 04_Published."
        : "QA-approved work will appear here.",
    },
  ];

  return (
    <div className="view-wrap">
      <div className="view-inner" style={{ maxWidth: 1120 }}>
        <ViewHead
          eyebrow="Thought leadership"
          title="Content command centre."
          lede="One Markdown file per piece, moving through the Obsidian writing pipeline from idea to QA-ready."
        />
        <div className="content-command">
          {summary.map((x) => (
            <div
              key={x.k}
              className={x.k === "Next best action" ? "content-action" : "content-health"}
            >
              <div className="k">{x.k}</div>
              <div className="v">{x.v}</div>
              <div className="s">{x.s}</div>
            </div>
          ))}
        </div>
        <div className="content-tabs" role="tablist" aria-label="Content operating rhythm">
          {rhythmViews.map((x) => (
            <button
              key={x}
              type="button"
              role="tab"
              aria-selected={view === x}
              className={"content-tab " + (view === x ? "active" : "")}
              onClick={() => setView(x)}
            >
              {x}
            </button>
          ))}
        </div>
        <div className="content-tools">
          <input
            className="delivery-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search content, signal, action"
            aria-label="Search content"
          />
          <select
            className="delivery-select"
            value={pillar}
            onChange={(e) => setPillar(e.target.value)}
            aria-label="Filter by pillar"
          >
            <option>All pillars</option>
            {pillars.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <select
            className="delivery-select"
            value={channel}
            onChange={(e) => setChannel(e.target.value)}
            aria-label="Filter by channel"
          >
            <option>All channels</option>
            {channels.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <select
            className="delivery-select"
            value={view}
            onChange={(e) => setView(e.target.value)}
            aria-label="Filter by rhythm"
          >
            {rhythmViews.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </div>
        <div className="content-create">
          <div className="sec-h">
            <span className="t">New writing idea</span>
            <span className="x">09_Writing Pipline/00_Ideas</span>
          </div>
          <div className="content-create-grid">
            <input
              className="delivery-input"
              value={newIdea.title}
              onChange={(e) => setNewIdea({ ...newIdea, title: e.target.value })}
              placeholder="Writing idea title"
            />
            <select
              className="delivery-select"
              value={newIdea.p}
              onChange={(e) => setNewIdea({ ...newIdea, p: e.target.value })}
            >
              <option>LinkedIn</option>
              <option>Article</option>
              <option>Newsletter</option>
              <option>Carousel</option>
              <option>Script</option>
            </select>
            <input
              className="delivery-input"
              value={newIdea.pillar}
              onChange={(e) => setNewIdea({ ...newIdea, pillar: e.target.value })}
              placeholder="Strategic pillar"
            />
            <input
              className="delivery-input"
              value={newIdea.audience}
              onChange={(e) => setNewIdea({ ...newIdea, audience: e.target.value })}
              placeholder="Audience"
            />
            <button
              type="button"
              className="content-save"
              disabled={createBusy}
              onClick={createIdea}
            >
              {createBusy ? "Creating..." : "Create idea"}
            </button>
          </div>
          <textarea
            className="delivery-input"
            style={{ marginTop: 8, width: "100%" }}
            value={newIdea.notes}
            onChange={(e) => setNewIdea({ ...newIdea, notes: e.target.value })}
            placeholder="Optional starting notes"
          />
          {createMsg && (
            <div className="mini" role="status" aria-live="polite" style={{ marginTop: 8 }}>
              {createMsg}
            </div>
          )}
        </div>
        <div className="content-create">
          <div className="sec-h">
            <span className="t">Generate from sector intel</span>
            <span className="x">creates 00_Ideas files</span>
          </div>
          <div className="content-create-grid">
            <input
              className="delivery-input"
              value={intelIdea.source_query}
              onChange={(e) => setIntelIdea({ ...intelIdea, source_query: e.target.value })}
              placeholder="Optional intel filter"
            />
            <select
              className="delivery-select"
              value={intelIdea.p}
              onChange={(e) => setIntelIdea({ ...intelIdea, p: e.target.value })}
            >
              <option>Article</option>
              <option>LinkedIn</option>
              <option>Newsletter</option>
              <option>Carousel</option>
              <option>Script</option>
            </select>
            <input
              className="delivery-input"
              value={intelIdea.pillar}
              onChange={(e) => setIntelIdea({ ...intelIdea, pillar: e.target.value })}
              placeholder="Strategic pillar"
            />
            <input
              className="delivery-input"
              value={intelIdea.audience}
              onChange={(e) => setIntelIdea({ ...intelIdea, audience: e.target.value })}
              placeholder="Audience"
            />
            <button
              type="button"
              className="content-save"
              disabled={intelBusy}
              onClick={generateIntelIdeas}
            >
              {intelBusy ? "Generating..." : "Generate ideas"}
            </button>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8 }}>
            <span className="mini">Ideas to create</span>
            <input
              className="delivery-input"
              style={{ width: 90 }}
              type="number"
              min="1"
              max="8"
              value={intelIdea.count}
              onChange={(e) => setIntelIdea({ ...intelIdea, count: e.target.value })}
            />
          </div>
          {intelMsg && (
            <div className="mini" role="status" aria-live="polite" style={{ marginTop: 8 }}>
              {intelMsg}
            </div>
          )}
        </div>
        {loadState === "fallback" && (
          <div className="mini" style={{ marginTop: 12 }}>
            Using local content intelligence until the content service responds.
          </div>
        )}
        <div className="content-grid">
          <div className="content-main">
            <div className="kan">
              {CONTENT_ORDER.map((k) => (
                <div key={k} className="kan-col">
                  <div className="kan-h">
                    <span>{k}</span>
                    <span>
                      {visibleByStage[k].length}/{all.filter((x) => x.stage === k).length}
                    </span>
                  </div>
                  {visibleByStage[k].length === 0 && (
                    <div className="content-empty">No items in this rhythm.</div>
                  )}
                  {visibleByStage[k].map((c) => (
                    <div
                      key={c.id}
                      className={"kan-card content-card " + (selected?.id === c.id ? "selected" : "")}
                      onClick={() => setSelected(c)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelected(c);
                        }
                      }}
                    >
                      <div className="content-title">{c.t}</div>
                      <div className="content-card-meta">
                        <span className="tagx">{c.p}</span>
                        <span className="tagx">{c.intent}</span>
                        <span className={"stag " + c.st}>{c.signal}</span>
                      </div>
                      <div className="signal-row">
                        <span className="mini">{c.pillar}</span>
                        <span className="signal-score">{c.score}</span>
                      </div>
                      {c.m && (
                        <div className="mini" style={{ marginTop: 7 }}>
                          {c.m}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
          <aside>
            <div className="content-panel">
              <div className="sec-h">
                <span className="t">Strategic pillars</span>
                <span className="x">{pillars.length}</span>
              </div>
              {pillars.map((p) => {
                const count = all.filter((x) => x.pillar === p).length;
                return (
                  <div key={p} className="pillar-row">
                    <div>
                      <div className="pillar-label">{p}</div>
                      <div className="pillar-track">
                        <i style={{ width: `${Math.max(5, (count / maxPillar) * 100)}%` }} />
                      </div>
                    </div>
                    <div className="pillar-count">{count}</div>
                  </div>
                );
              })}
            </div>
            <div className="content-panel">
              <div className="sec-h">
                <span className="t">System recommendations</span>
                <span className="x">live</span>
              </div>
              {smartCards.map((x) => (
                <div key={x.k} className="content-smart">
                  <div className="k">{x.k}</div>
                  <div className="v">{x.v}</div>
                  <div className="s">{x.s}</div>
                </div>
              ))}
            </div>
            {selected && (
              <div className="content-panel">
                <div className="sec-h">
                  <span className="t">Selected item</span>
                  <span className="x">{selected.score}/100</span>
                </div>
                <div className="content-title">{selected.t}</div>
                <div className="sticky" style={{ marginTop: 10 }}>
                  {selected.next_action}
                </div>
                <button
                  type="button"
                  className="content-tab active"
                  style={{ marginTop: 10 }}
                  onClick={() => setSelected(selected)}
                >
                  Open detail
                </button>
              </div>
            )}
          </aside>
        </div>
        <ContentDrawer
          item={selected}
          onClose={() => setSelected(null)}
          onChanged={async () => {
            await loadContent();
          }}
        />
      </div>
    </div>
  );
}
