import React, { useCallback, useEffect, useRef, useState } from "react";
import { API, pref, streamSse, voiceWsUrl } from "../api.js";
import {
  AdvancedCtx,
  initialView,
  JOB_ICONS,
  JOB_VIEWS,
  JOBS,
  jobOf,
  PHONE_MQ,
  useAuth,
  useIsPhone,
  usePolling,
  VIEW_LABELS,
} from "../context.jsx";
import { ApprovalsView } from "../views/approve/ApprovalsView.jsx";
import { ChatView, SessionSidebar } from "../views/ask/ChatView.jsx";
import { DepartmentsView } from "../views/ask/DepartmentsView.jsx";
import { AdminView } from "../views/system/AdminView.jsx";
import { ConnectionsView } from "../views/system/ConnectionsView.jsx";
import { ConstitutionGuardView } from "../views/system/ConstitutionGuardView.jsx";
import { HarnessView } from "../views/system/HarnessView.jsx";
import { KnowledgeBaseView } from "../views/system/KnowledgeBaseView.jsx";
import { N8nView } from "../views/system/N8nView.jsx";
import { QualityView } from "../views/system/QualityView.jsx";
import { RoutingInspectorView } from "../views/system/RoutingInspectorView.jsx";
import { ScheduledRunsView } from "../views/system/ScheduledRunsView.jsx";
import { BriefView } from "../views/today/BriefView.jsx";
import { OverviewView } from "../views/today/OverviewView.jsx";
import { ProductivityView } from "../views/today/ProductivityView.jsx";
import { ContentPipelineView } from "../views/work/ContentPipelineView.jsx";
import { DeliverablesView } from "../views/work/DeliverablesView.jsx";
import { EngagementsView } from "../views/work/EngagementsView.jsx";
import { MediaView } from "../views/work/MediaView.jsx";
import { OperatingView } from "../views/work/OperatingView.jsx";
import { ProductionView } from "../views/work/ProductionView.jsx";
import { SectorIntelView } from "../views/work/SectorIntelView.jsx";
import { AuthModal } from "./AuthModal.jsx";
import { DaemonControl } from "./DaemonControl.jsx";
import { DocPane } from "./DocPane.jsx";
import { JobTabs, PhoneTabs } from "./PhoneShell.jsx";
import { CostModal, fmtCost, ServiceDot } from "./Shared.jsx";
import { TopBar } from "./TopBar.jsx";

const PCM_WORKLET = `
class PCMTap extends AudioWorkletProcessor {
  process(inputs){
    const ch = inputs[0] && inputs[0][0];
    if (ch && ch.length) this.port.postMessage(new Float32Array(ch));
    return true;
  }
}
registerProcessor('pcm-tap', PCMTap);
`;

const pickVoice = () => {
  const voices = window.speechSynthesis ? window.speechSynthesis.getVoices() : [];
  if (!voices.length) return null;
  let want = "";
  try {
    want = localStorage.getItem("cc_tts_voice") || "";
  } catch {
    want = "";
  }
  return (
    voices.find((v) => v.name === want) ||
    voices.find((v) => /en-AU/i.test(v.lang)) ||
    voices.find((v) => /en-GB/i.test(v.lang)) ||
    voices.find((v) => /^en/i.test(v.lang)) ||
    voices[0]
  );
};

const speakableText = (md) =>
  (md || "")
    .replace(/```[\s\S]*?```/g, " (code block omitted) ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/(^|\W)[*_]([^*_]+)[*_](\W|$)/g, "$1$2$3")
    .replace(/\s+/g, " ")
    .trim();

const speakText = (text, { maxChars = 1200 } = {}) =>
  new Promise((resolve) => {
    if (window.ApexVoice) {
      window.ApexVoice.cancel();
      window.ApexVoice.speakText(String(text || "").slice(0, maxChars)).then(resolve);
      return;
    }
    if (!window.speechSynthesis) {
      resolve("unsupported");
      return;
    }
    const clean = speakableText(text).slice(0, maxChars);
    if (!clean) {
      resolve("empty");
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(clean);
      const v = pickVoice();
      if (v) {
        u.voice = v;
        u.lang = v.lang;
      }
      u.rate = parseFloat(localStorage.getItem("cc_tts_rate") || "1.05");
      u.onend = () => resolve("done");
      u.onerror = () => resolve("error");
      window.speechSynthesis.speak(u);
    } catch {
      resolve("error");
    }
  });

let speechQueue = 0;
const enqueueSpeech = (text) => {
  if (window.ApexVoice) {
    window.ApexVoice.speakText(text);
    return;
  }
  if (!window.speechSynthesis) return;
  const clean = speakableText(text).slice(0, 1200);
  if (!clean) return;
  try {
    const u = new SpeechSynthesisUtterance(clean);
    const v = pickVoice();
    if (v) {
      u.voice = v;
      u.lang = v.lang;
    }
    u.rate = parseFloat(localStorage.getItem("cc_tts_rate") || "1.05");
    speechQueue += 1;
    const done = () => {
      speechQueue = Math.max(0, speechQueue - 1);
    };
    u.onend = done;
    u.onerror = done;
    window.speechSynthesis.speak(u);
  } catch {
    // speech unavailable
  }
};

const speechDone = (timeoutMs = 60000) =>
  new Promise((resolve) => {
    if (window.ApexVoice) {
      const cap = setTimeout(resolve, timeoutMs);
      window.ApexVoice.speechDone().then(() => {
        clearTimeout(cap);
        resolve();
      });
      return;
    }
    const t0 = Date.now();
    const poll = () => {
      const idle =
        speechQueue === 0 &&
        !(
          window.speechSynthesis &&
          (window.speechSynthesis.speaking || window.speechSynthesis.pending)
        );
      if (idle || Date.now() - t0 > timeoutMs) {
        resolve();
        return;
      }
      setTimeout(poll, 120);
    };
    poll();
  });

const cancelSpeech = () => {
  speechQueue = 0;
  if (window.ApexVoice) window.ApexVoice.cancel();
  try {
    if (window.speechSynthesis) window.speechSynthesis.cancel();
  } catch {
    // ignore
  }
};

let cueCtx = null;
const cue = (kind) => {
  try {
    cueCtx = cueCtx || new (window.AudioContext || window.webkitAudioContext)();
    const notes = kind === "wake" ? [[660, 0], [880, 0.09]] : [[440, 0]];
    for (const [freq, at] of notes) {
      const o = cueCtx.createOscillator();
      const g = cueCtx.createGain();
      o.frequency.value = freq;
      o.type = "sine";
      const t = cueCtx.currentTime + at;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.16, t + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.13);
      o.connect(g);
      g.connect(cueCtx.destination);
      o.start(t);
      o.stop(t + 0.15);
    }
  } catch {
    // ignore
  }
};

const floatToPCM16 = (f32) => {
  const out = new Int16Array(f32.length);
  for (let i = 0; i < f32.length; i++) {
    const s = Math.max(-1, Math.min(1, f32[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out.buffer;
};

const MAX_VOICE_RECONNECTS = 6;
const BASE_VOICE_BACKOFF_MS = 1200;
const MAX_VOICE_BACKOFF_MS = 30000;

export function Layout() {
  const { openAuth, statusSummary } = useAuth();
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [chatError, setChatError] = useState("");
  const [sessionCost, setSessionCost] = useState(0);
  const [showCost, setShowCost] = useState(false);
  const [showSidebar, setShowSidebar] = useState(true);
  const [routeMode, setRouteMode] = useState("auto");
  const [pinnedModel, setPinnedModel] = useState("");
  const [models, setModels] = useState({});
  const [sidebarTick, setSidebarTick] = useState(0);
  const [view, setViewRaw] = useState(initialView);
  const [advanced, setAdvancedRaw] = useState(() => {
    try {
      return localStorage.getItem("cc_advanced") === "1";
    } catch {
      return false;
    }
  });
  const setAdvanced = (v) => {
    setAdvancedRaw(v);
    try {
      localStorage.setItem("cc_advanced", v ? "1" : "0");
    } catch {
      // ignore
    }
  };
  const [jobTabs, setJobTabs] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem("cc_job_tabs") || "{}");
    } catch {
      return {};
    }
  });
  const setView = useCallback((v) => {
    setViewRaw(JOB_VIEWS.has(v) && v !== "outputs" ? v : "overview");
  }, []);

  useEffect(() => {
    const k = jobOf(view).key;
    setJobTabs((m) => {
      if (m[k] === view) return m;
      const n = { ...m, [k]: view };
      try {
        localStorage.setItem("cc_job_tabs", JSON.stringify(n));
      } catch {
        // ignore
      }
      return n;
    });
  }, [view]);

  const goJob = (k) => {
    const j = JOBS.find((x) => x.key === k) || JOBS[0];
    const last = jobTabs[k];
    setView(last && j.tabs.some(([t]) => t === last) ? last : j.tabs[0][0]);
  };

  const [attached, setAttached] = useState([]);
  const [uploadMode, setUploadMode] = useState("chat");
  const [uploading, setUploading] = useState(false);
  const [improving, setImproving] = useState(false);
  const [roster, setRoster] = useState(null);
  const [wjDept, setWjDept] = useState(null);
  const [wjAgent, setWjAgent] = useState(null);
  const [useTools, setUseTools] = useState(true);
  const [recording, setRecording] = useState(false);
  const [voiceState, setVoiceState] = useState("idle");
  const [partial, setPartial] = useState("");
  const [voiceErr, setVoiceErr] = useState("");
  const [voiceEngines, setVoiceEngines] = useState(null);
  const [handsFree, setHandsFree] = useState(() => pref("cc_hands_free", true));
  const [wakeWord, setWakeWord] = useState(() => pref("cc_wake_word", true));
  const [asleep, setAsleep] = useState(false);
  const [bargeOk, setBargeOk] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(true);
  const [speaking, setSpeaking] = useState(false);
  const [thinking, setThinking] = useState(false);

  const isPhone = useIsPhone();
  const [phoneQueue, setPhoneQueue] = useState(0);
  useEffect(() => {
    if (isPhone) setShowSidebar(false);
  }, [isPhone]);

  useEffect(() => {
    if (statusSummary?.queue && typeof statusSummary.queue.total === "number") {
      setPhoneQueue(statusSummary.queue.total);
    }
  }, [statusSummary]);

  usePolling(
    async () => {
      try {
        const r = await window.fetch(`${API}/status/summary`, { skipAuthPrompt: true });
        if (r.ok) {
          const d = await r.json();
          if (d.queue) setPhoneQueue(d.queue.total || 0);
        }
      } catch {
        // ignore
      }
    },
    60000,
    { enabled: true, immediate: true }
  );

  // ---- Outputs: documents Apex drafts on request ----
  const [doc, setDoc] = useState(null);
  const [docOpen, setDocOpen] = useState(false);
  useEffect(() => {
    document.body.classList.toggle("cc-doc-open", docOpen);
  }, [docOpen]);

  const onDoc = useCallback((m) => {
    if (!m || !m.type) return;
    if (m.type === "doc_start") {
      setDoc({
        id: m.id,
        title: m.title,
        kind: m.kind,
        content: "",
        status: m.status || "drafting",
        path: m.path,
        obsidian_uri: m.obsidian_uri,
        words: 0,
        source: m.source || "",
        error: "",
      });
      setDocOpen(true);
      return;
    }
    setDoc((d) => {
      if (!d || d.id !== m.id) return d;
      if (m.type === "doc_delta")
        return { ...d, content: m.replay ? m.text : d.content + m.text };
      if (m.type === "doc_done") return { ...d, status: "draft", words: m.words };
      if (m.type === "doc_stopped") return { ...d, status: "partial", words: m.words };
      if (m.type === "doc_error")
        return { ...d, status: "error", error: m.message || "The draft failed." };
      return d;
    });
    if (m.type === "doc_done" && m.cost_usd) setSessionCost((c) => c + m.cost_usd);
    if ((m.type === "doc_done" || m.type === "doc_stopped") && window.ApexOutputs) {
      window.ApexOutputs.get(m.id)
        .then((r) =>
          setDoc((d) =>
            d && d.id === m.id
              ? {
                  ...d,
                  content: r.content,
                  words: r.words,
                  path: r.path,
                  obsidian_uri: r.obsidian_uri,
                  status: r.status,
                }
              : d
          )
        )
        .catch(() => {});
    }
  }, []);

  const docEvent = useCallback(
    (m) => {
      if (window.ApexVoice && window.ApexVoice.docEvent) window.ApexVoice.docEvent(m);
      else onDoc(m);
    },
    [onDoc]
  );

  const runDocument = useCallback(
    async (text, source) => {
      if (!window.ApexOutputs) return false;
      const d = await window.ApexOutputs.detect(text);
      if (!d || !d.document) return false;
      try {
        const start = await window.ApexOutputs.draft(text, { session_id: sessionId, source });
        docEvent(start);
        window.ApexOutputs.follow(start.id, (ev) => {
          if (ev.type !== "doc_start") docEvent(ev);
        }).catch((e) =>
          docEvent({
            type: "doc_error",
            id: start.id,
            message: String((e && e.message) || e),
          })
        );
      } catch (e) {
        setDoc({
          id: "",
          title: d.title,
          kind: d.kind,
          content: "",
          status: "error",
          path: "",
          source,
          error: (e && e.message) || "Could not start the draft.",
        });
        setDocOpen(true);
      }
      return true;
    },
    [sessionId, docEvent]
  );

  const openOutput = useCallback(
    async (id) => {
      if (!window.ApexOutputs) return;
      try {
        const r = await window.ApexOutputs.get(id);
        setDoc({ ...r, content: r.content || "", error: "" });
        setDocOpen(true);
        if (r.status === "drafting") {
          window.ApexOutputs.follow(id, (ev) => {
            if (ev.type !== "doc_start") docEvent(ev);
          }).catch(() => {});
        }
      } catch {
        // ignore
      }
    },
    [docEvent]
  );

  // Today's Start buttons and task popup open a task's output in the pane.
  useEffect(() => {
    const h = (e) => {
      const id = e && e.detail && e.detail.id;
      if (id) openOutput(id);
    };
    window.addEventListener("cc-open-output", h);
    return () => window.removeEventListener("cc-open-output", h);
  }, [openOutput]);

  const bottomRef = useRef(null);
  const abortRef = useRef(null);
  const fileRef = useRef(null);
  const voiceRef = useRef({});
  const manualVoiceStopRef = useRef(false);
  const reconnectCountRef = useRef(0);
  const reconnectTimerRef = useRef(0);
  const mutedRef = useRef(false);
  const handsFreeRef = useRef(handsFree);
  const speakRepliesRef = useRef(speakReplies);
  const wakeWordRef = useRef(wakeWord);
  const bargeOkRef = useRef(bargeOk);
  const ackRef = useRef(null);
  const spokeThisTurnRef = useRef(false);

  useEffect(() => {
    wakeWordRef.current = wakeWord;
    try {
      localStorage.setItem("cc_wake_word", String(wakeWord));
    } catch {
      // ignore
    }
  }, [wakeWord]);
  useEffect(() => {
    bargeOkRef.current = bargeOk;
  }, [bargeOk]);
  useEffect(() => {
    handsFreeRef.current = handsFree;
    try {
      localStorage.setItem("cc_hands_free", String(handsFree));
    } catch {
      // ignore
    }
  }, [handsFree]);
  useEffect(() => {
    speakRepliesRef.current = speakReplies;
  }, [speakReplies]);

  useEffect(() => {
    window
      .fetch(`${API}/models`, { skipAuthPrompt: true })
      .then((r) => r.json())
      .then(setModels)
      .catch(() => {});
    window
      .fetch(`${API}/wijerco/roster`, { skipAuthPrompt: true })
      .then((r) => r.json())
      .then(setRoster)
      .catch(() => {});
    window
      .fetch(`${API}/voice/engines`, { skipAuthPrompt: true })
      .then((r) => r.json())
      .then(setVoiceEngines)
      .catch(() => setVoiceEngines(null));
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const loadSession = async (id) => {
    setSessionId(id);
    setChatError("");
    try {
      const d = await window.fetch(`${API}/sessions/${id}`).then((r) => r.json());
      setMessages(
        (d.messages || []).map((m, i) => ({
          id: i,
          role: m.role,
          content: m.content,
          modelLabel: m.model_key || "",
          cost_usd: m.cost_usd || 0,
          latency_ms: 0,
        }))
      );
      setSessionCost(d.total_cost_usd || 0);
    } catch {
      // ignore
    }
  };

  const newSession = () => {
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setSessionCost(0);
    setAttached([]);
    setChatError("");
  };

  // Fixed Chat send(): validates !resp.ok via streamSse before reading stream,
  // opens AuthModal on 401/403, and renders a clear error banner + message bubble.
  const send = async () => {
    const q = input.trim();
    if (!q || streaming) return;
    setInput("");
    setChatError("");
    const uid = Date.now();
    const aid = uid + 1;
    if (!wjAgent && (await runDocument(q, "chat"))) {
      setMessages((prev) => [
        ...prev,
        { id: uid, role: "user", content: q },
        {
          id: aid,
          role: "assistant",
          content:
            "Drafting it in the document pane. It saves to Outputs in the vault as it writes.",
        },
      ]);
      return;
    }
    setMessages((prev) => [
      ...prev,
      { id: uid, role: "user", content: q },
      { id: aid, role: "assistant", content: "", streaming: true },
    ]);
    setStreaming(true);

    const ep = routeMode === "rag" ? "/query/stream" : "/hybrid/stream";
    const body = {
      query: q,
      session_id: sessionId,
      system_prompt: "",
      conversation_history: [],
      force_model_key: pinnedModel || null,
      max_tier: 3,
      tools: useTools && routeMode !== "rag",
    };
    if (wjAgent) {
      body.subagent = wjAgent.slug;
      body.department = wjAgent.department;
    }

    let full = "";
    let meta = {};
    try {
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      await streamSse(ep, {
        body,
        signal: ctrl.signal,
        onEvent: (ev) => {
          if (ev.type === "tool_call") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aid
                  ? { ...m, tools: [...(m.tools || []), { name: ev.tool, status: "running" }] }
                  : m
              )
            );
          } else if (ev.type === "tool_result") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aid
                  ? {
                      ...m,
                      tools: (m.tools || []).map((t) =>
                        t.name === ev.tool && t.status === "running"
                          ? { ...t, status: ev.ok ? "done" : "error" }
                          : t
                      ),
                    }
                  : m
              )
            );
          } else if (ev.type === "meta" || ev.route) {
            meta = { ...meta, ...ev };
          } else if (!ev.done && ev.token) {
            full += ev.token;
            setMessages((prev) =>
              prev.map((m) => (m.id === aid ? { ...m, content: full } : m))
            );
          } else if (ev.done) {
            meta = { ...meta, ...ev };
          }
        },
      });
      const cost = meta.cost_usd || 0;
      setMessages((prev) =>
        prev.map((m) =>
          m.id === aid
            ? {
                ...m,
                streaming: false,
                provider: meta.provider,
                modelLabel: meta.model_label || meta.model_key,
                cost_usd: cost,
                latency_ms: meta.latency_ms || 0,
                dept: meta.route || meta.department,
                memory: Boolean(meta.memory_used),
              }
            : m
        )
      );
      setSessionCost((p) => p + cost);
      setSidebarTick((n) => n + 1);
    } catch (err) {
      if (err.name === "AbortError") {
        setMessages((prev) =>
          prev.map((m) => (m.id === aid ? { ...m, streaming: false } : m))
        );
      } else {
        const msg =
          err.status === 401
            ? "Authentication required (401). Please enter your operator or admin API key."
            : err.status === 403
              ? "Access denied (403). Your API key does not have permission for this action."
              : err.message ||
                "Connection error — check that the orchestrator is reachable.";
        if (err.status === 401 || err.status === 403) {
          openAuth(msg);
        }
        setChatError(msg);
        setMessages((prev) =>
          prev.map((m) =>
            m.id === aid
              ? {
                  ...m,
                  streaming: false,
                  error: true,
                  content: full ? `${full}\n\n[${msg}]` : `[${msg}]`,
                }
              : m
          )
        );
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const stop = () => {
    abortRef.current?.abort();
    setStreaming(false);
  };

  // ---- Voice WebSocket with bounded exponential-backoff auto-reconnect ----
  const teardownAudio = useCallback((closeSocket = false) => {
    const v = voiceRef.current;
    try {
      if (window.speechSynthesis) window.speechSynthesis.cancel();
    } catch {
      // ignore
    }
    mutedRef.current = false;
    setSpeaking(false);
    setThinking(false);
    try {
      v.node?.disconnect();
      v.source?.disconnect();
    } catch {
      // ignore
    }
    try {
      v.stream?.getTracks().forEach((t) => t.stop());
    } catch {
      // ignore
    }
    try {
      v.ctx?.close();
    } catch {
      // ignore
    }
    if (closeSocket) {
      try {
        v.ws?.close();
      } catch {
        // ignore
      }
    }
    if (window.ApexVoice) window.ApexVoice.untapMic();
    voiceRef.current = closeSocket ? {} : { ws: v.ws };
  }, []);

  const stopVoice = useCallback(
    (graceful = true, manual = true) => {
      if (manual) {
        manualVoiceStopRef.current = true;
        reconnectCountRef.current = 0;
        clearTimeout(reconnectTimerRef.current);
      }
      const v = voiceRef.current;
      try {
        if (graceful && v.ws?.readyState === 1) {
          v.ws.send(JSON.stringify({ type: "stop" }));
        }
      } catch {
        // ignore
      }
      teardownAudio(false);
      setRecording(false);
      setVoiceState("idle");
      setPartial("");
    },
    [teardownAudio]
  );

  const openVoiceSessionRef = useRef(null);

  const scheduleVoiceReconnect = useCallback(() => {
    if (manualVoiceStopRef.current || !handsFreeRef.current) return;
    if (reconnectCountRef.current >= MAX_VOICE_RECONNECTS) {
      setVoiceErr(
        `Voice connection dropped after ${MAX_VOICE_RECONNECTS} retries. Click the mic to reconnect.`
      );
      setVoiceState("error");
      return;
    }
    const attempt = reconnectCountRef.current;
    reconnectCountRef.current += 1;
    const delay = Math.min(
      MAX_VOICE_BACKOFF_MS,
      BASE_VOICE_BACKOFF_MS * Math.pow(2, attempt)
    );
    setVoiceState("reconnecting");
    setVoiceErr(
      `Voice socket disconnected — reconnecting in ${(delay / 1000).toFixed(1)}s (${
        attempt + 1
      }/${MAX_VOICE_RECONNECTS})…`
    );
    clearTimeout(reconnectTimerRef.current);
    reconnectTimerRef.current = setTimeout(() => {
      if (manualVoiceStopRef.current || !handsFreeRef.current) return;
      openVoiceSessionRef.current?.(true);
    }, delay);
  }, []);

  const openVoiceSession = useCallback(
    async (isReconnect = false) => {
      clearTimeout(reconnectTimerRef.current);
      if (!isReconnect) {
        manualVoiceStopRef.current = false;
        reconnectCountRef.current = 0;
        setVoiceErr("");
      }
      setVoiceState(isReconnect ? "reconnecting" : "connecting");

      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
      } catch {
        manualVoiceStopRef.current = true;
        setVoiceErr(
          "Microphone access denied. Allow it in the browser, and note that getUserMedia needs https:// or localhost."
        );
        setVoiceState("error");
        return;
      }

      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const source = ctx.createMediaStreamSource(stream);
      if (window.ApexVoice) window.ApexVoice.tapMic(stream);
      const ws = new WebSocket(voiceWsUrl());
      ws.binaryType = "arraybuffer";
      voiceRef.current = { ws, stream, ctx, source };

      const pump = (f32) => {
        if (mutedRef.current) return;
        if (window.ApexVoice && !window.ApexVoice.micGate()) return;
        if (ws.readyState === 1) ws.send(floatToPCM16(f32));
      };

      ws.onopen = async () => {
        reconnectCountRef.current = 0;
        setVoiceErr("");
        ws.send(
          JSON.stringify({
            engine: voiceEngines?.hybrid?.available ? "hybrid" : "whisper",
            sample_rate: Math.round(ctx.sampleRate),
            vad_backend: "auto",
            partials: true,
            auto_query: handsFreeRef.current,
            wake_word: window.ApexVoice
              ? window.ApexVoice.wakeWord(wakeWordRef.current)
              : wakeWordRef.current,
            session_id: sessionId,
          })
        );

        let node;
        try {
          const url = URL.createObjectURL(
            new Blob([PCM_WORKLET], { type: "application/javascript" })
          );
          await ctx.audioWorklet.addModule(url);
          URL.revokeObjectURL(url);
          node = new AudioWorkletNode(ctx, "pcm-tap");
          node.port.onmessage = (e) => pump(e.data);
        } catch {
          node = ctx.createScriptProcessor(4096, 1, 1);
          node.onaudioprocess = (e) => pump(e.inputBuffer.getChannelData(0));
          node.connect(ctx.destination);
        }
        source.connect(node);
        voiceRef.current.node = node;
        setRecording(true);
        setVoiceState("listening");
      };

      ws.onmessage = async (ev) => {
        let m;
        try {
          m = JSON.parse(ev.data);
        } catch {
          return;
        }
        if (window.ApexVoice && window.ApexVoice.onEvent(m) === false) return;

        if (m.type === "ready") {
          setAsleep(Boolean(m.asleep));
          setBargeOk(Boolean(m.barge_in));
        } else if (m.type === "wake") {
          setAsleep(false);
          cue("wake");
          setVoiceState("listening");
        } else if (m.type === "sleep") {
          setAsleep(true);
          cue("sleep");
          setPartial("");
        } else if (m.type === "barge_in") {
          cancelSpeech();
          setSpeaking(false);
          setVoiceState("listening");
        } else if (m.type === "speech_start") {
          setVoiceState("speaking");
        } else if (m.type === "speech_end") {
          setVoiceState((r) => (r === "speaking" ? "listening" : r));
        } else if (m.type === "partial") {
          setPartial(m.text);
        } else if (m.type === "final") {
          setPartial("");
          if (handsFreeRef.current) {
            setMessages((prev) => [...prev, { id: Date.now(), role: "user", content: m.text }]);
          } else {
            setInput((prev) => (prev ? prev.replace(/\s+$/, "") + " " : "") + m.text);
          }
        } else if (m.type === "thinking") {
          setThinking(true);
          cue("wake");
          clearTimeout(ackRef.current);
          ackRef.current = setTimeout(() => {
            if (speakRepliesRef.current && !spokeThisTurnRef.current) {
              speakText("One moment.");
            }
          }, 2500);
        } else if (m.type === "turn_cancelled") {
          clearTimeout(ackRef.current);
          spokeThisTurnRef.current = false;
          setThinking(false);
          cancelSpeech();
          setSpeaking(false);
        } else if (m.type === "speak") {
          clearTimeout(ackRef.current);
          if (m.index === 0) {
            spokeThisTurnRef.current = true;
            setThinking(false);
            setSpeaking(true);
            setVoiceState("replying");
            try {
              if (ws.readyState === 1) ws.send(JSON.stringify({ type: "speaking_start" }));
            } catch {
              // ignore
            }
            if (!bargeOkRef.current) mutedRef.current = true;
          }
          if (speakRepliesRef.current) enqueueSpeech(m.text);
        } else if (m.type === "skipped") {
          setPartial("");
          setVoiceErr(
            m.reason === "busy"
              ? "Still answering the previous question — that one was skipped."
              : `Too short to be a question: "${m.text}"`
          );
          setTimeout(() => setVoiceErr(""), 3000);
        } else if (m.type === "answer") {
          setThinking(false);
          if (m.ui && m.ui.navigate) {
            setView(m.ui.navigate);
            cue("wake");
          }
          const empty = !(m.answer || "").trim();
          const text = empty
            ? "I did not get an answer back. The retrieval or model services may be offline."
            : m.answer;
          setMessages((prev) => [
            ...prev,
            {
              id: Date.now(),
              role: "assistant",
              content: empty ? `⚠️ ${text}` : text,
              modelLabel: m.model || "",
              cost_usd: m.cost_usd || 0,
              streaming: false,
            },
          ]);
          clearTimeout(ackRef.current);
          if (speakRepliesRef.current) {
            if (!spokeThisTurnRef.current) {
              setSpeaking(true);
              setVoiceState("replying");
              try {
                if (ws.readyState === 1) ws.send(JSON.stringify({ type: "speaking_start" }));
              } catch {
                // ignore
              }
              if (!bargeOkRef.current) mutedRef.current = true;
              await speakText(text);
            } else {
              await speechDone();
            }
            setSpeaking(false);
            setTimeout(() => {
              mutedRef.current = false;
              try {
                if (ws.readyState === 1) ws.send(JSON.stringify({ type: "speaking_end" }));
              } catch {
                // ignore
              }
              setVoiceState((r) => (r === "replying" ? "listening" : r));
            }, 200);
          }
          spokeThisTurnRef.current = false;
        } else if (m.type === "transcript") {
          setPartial("");
          if (!handsFreeRef.current) {
            manualVoiceStopRef.current = true;
            try {
              ws.close();
            } catch {
              // ignore
            }
          }
        } else if (m.type === "error") {
          setThinking(false);
          setVoiceErr(m.message || "Voice service error");
          setVoiceState("error");
        }
      };

      let handledDrop = false;
      const handleUnexpectedDrop = () => {
        if (handledDrop) return;
        handledDrop = true;
        teardownAudio(true);
        setRecording(false);
        setPartial("");
        if (!manualVoiceStopRef.current && handsFreeRef.current) {
          scheduleVoiceReconnect();
        } else if (!manualVoiceStopRef.current) {
          setVoiceErr(
            "Could not reach the voice service. Start it with: python -m media.voice_service --serve"
          );
          setVoiceState("error");
        } else {
          setVoiceState("idle");
        }
      };

      ws.onerror = () => {
        handleUnexpectedDrop();
      };
      ws.onclose = () => {
        handleUnexpectedDrop();
      };
    },
    [sessionId, voiceEngines, setView, teardownAudio, scheduleVoiceReconnect]
  );

  useEffect(() => {
    openVoiceSessionRef.current = openVoiceSession;
  }, [openVoiceSession]);

  const startVoice = useCallback(() => {
    if (recording || voiceState === "reconnecting" || voiceState === "connecting") {
      stopVoice(true, true);
      return;
    }
    openVoiceSession(false);
  }, [recording, voiceState, stopVoice, openVoiceSession]);

  const startVoiceRef = useRef(startVoice);
  useEffect(() => {
    startVoiceRef.current = startVoice;
  }, [startVoice]);

  const shutUp = useCallback(() => {
    cancelSpeech();
    setSpeaking(false);
    const ws = voiceRef.current.ws;
    try {
      if (ws && ws.readyState === 1) {
        ws.send(JSON.stringify({ type: "speaking_end" }));
        ws.send(JSON.stringify({ type: "reset" }));
      }
    } catch {
      // ignore
    }
    mutedRef.current = false;
    setVoiceState((r) => (r === "replying" ? "listening" : r));
  }, []);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape" && speaking) {
        e.preventDefault();
        shutUp();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [speaking, shutUp]);

  const toggleHandsFree = useCallback(() => {
    const next = !handsFree;
    setHandsFree(next);
    handsFreeRef.current = next;
    if (!next) {
      clearTimeout(reconnectTimerRef.current);
    }
    if (recording) {
      stopVoice(true, true);
      setTimeout(() => openVoiceSessionRef.current?.(false), 400);
    }
  }, [handsFree, recording, stopVoice]);

  const toggleWakeWord = useCallback(() => {
    const next = !wakeWord;
    setWakeWord(next);
    wakeWordRef.current = next;
    if (recording) {
      stopVoice(true, true);
      setTimeout(() => openVoiceSessionRef.current?.(false), 400);
    }
  }, [wakeWord, recording, stopVoice]);

  useEffect(
    () => () => {
      clearTimeout(reconnectTimerRef.current);
      try {
        if (window.speechSynthesis) window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
      stopVoice(false, true);
    },
    [stopVoice]
  );

  const voiceApi = {
    recording,
    voiceState,
    asleep,
    partial,
    speaking,
    wakeWord,
    handsFree,
    voiceErr,
    engines: voiceEngines,
    startVoice,
    stopVoice,
    shutUp,
    setWakeWord,
    setHandsFree,
  };

  useEffect(() => {
    if (!window.ApexVoice) return;
    window.ApexVoice.attach({
      startVoice: () => startVoiceRef.current && startVoiceRef.current(),
      stopVoice: (graceful) => stopVoice(graceful, true),
      shutUp: () => shutUp(),
      send: (obj) => {
        const ws = voiceRef.current.ws;
        if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj));
      },
      isRecording: () => Boolean(voiceRef.current.node),
      onDoc: (m) => onDoc(m),
      showOverview: () => setView("overview"),
    });
  }, [stopVoice, shutUp, onDoc, setView]);

  const autoStarted = useRef(false);
  useEffect(() => {
    if (autoStarted.current || recording || !pref("cc_voice_autostart", true)) return;
    if (window.matchMedia && window.matchMedia(PHONE_MQ).matches) return;
    autoStarted.current = true;
    (async () => {
      try {
        const st = await navigator.permissions?.query({ name: "microphone" });
        if (st && st.state === "granted") openVoiceSessionRef.current?.(false);
      } catch {
        // permissions API unsupported
      }
    })();
  }, [recording]);

  const onPickFile = () => fileRef.current?.click();

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    const fd = new FormData();
    fd.append("file", file);
    fd.append("mode", uploadMode);
    fd.append("session_id", sessionId);
    try {
      const r = await window.fetch(`${API}/upload`, { method: "POST", body: fd });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (d.mode === "kb") {
        setMessages((prev) => [
          ...prev,
          {
            id: Date.now(),
            role: "assistant",
            content: `📥 Indexed "${d.file}" into the knowledge base (${d.chunks} chunks). It's now searchable across all conversations.`,
            streaming: false,
          },
        ]);
      } else {
        setAttached(d.attached || [file.name]);
      }
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: Date.now(),
          role: "assistant",
          error: true,
          content: "[Upload failed — check the file type and that the orchestrator is running.]",
          streaming: false,
        },
      ]);
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const clearAttached = async () => {
    try {
      await window.fetch(`${API}/upload/${sessionId}`, { method: "DELETE" });
    } catch {
      // ignore
    }
    setAttached([]);
  };

  const handleImprove = async () => {
    const draft = input.trim();
    if (!draft || improving) return;
    setImproving(true);
    try {
      const r = await window.fetch(`${API}/improve-prompt`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: draft, max_tier: 1 }),
      });
      if (r.ok) {
        const d = await r.json();
        if (d.improved) setInput(d.improved);
      }
    } catch {
      // ignore
    } finally {
      setImproving(false);
    }
  };

  return (
    <AdvancedCtx.Provider value={advanced}>
      <div style={{ display: "flex", flexDirection: "column", height: "100vh", overflow: "hidden" }}>
        <TopBar
          view={view}
          setView={setView}
          sessionCost={sessionCost}
          voice={voiceApi}
          advanced={advanced}
          setAdvanced={setAdvanced}
        />

        <div style={{ display: "flex", flex: "1 1 auto", minHeight: 0, overflow: "hidden" }}>
          <div className="rail">
            <div className="rail-brand">
              <span className="rail-mark">
                Wijer<span>Co</span>
              </span>
              <span className="rail-tag">Command Centre</span>
            </div>
            <div className="rail-divider" />
            <nav className="rail-nav" aria-label="Main">
              {JOBS.map((j) => (
                <button
                  key={j.key}
                  type="button"
                  className={`nav-item${jobOf(view).key === j.key ? " active" : ""}`}
                  onClick={() => goJob(j.key)}
                >
                  {JOB_ICONS[j.key]}
                  <span>{j.label}</span>
                  {j.key === "approve" && phoneQueue > 0 && (
                    <span className="nav-badge">{phoneQueue > 99 ? "99+" : phoneQueue}</span>
                  )}
                </button>
              ))}
            </nav>
            <div className="rail-foot">
              <div className="rail-card">
                <div className="rail-av">AW</div>
                <div>
                  <div
                    style={{
                      fontSize: 12.5,
                      fontWeight: 600,
                      color: "#eef4f0",
                      lineHeight: 1.25,
                    }}
                  >
                    WijerCo
                  </div>
                  <div style={{ fontSize: 10.5, color: "#8fa89b", marginTop: 1 }}>
                    Aaron Wijeratne
                  </div>
                </div>
              </div>
            </div>
          </div>

          {showSidebar &&
            view === "chat" &&
            (isPhone ? (
              <div className="sess-overlay">
                <SessionSidebar
                  currentId={sessionId}
                  onSelect={(id) => {
                    loadSession(id);
                    setShowSidebar(false);
                  }}
                  onNew={() => {
                    newSession();
                    setShowSidebar(false);
                  }}
                  tick={sidebarTick}
                />
                <div className="sess-scrim" onClick={() => setShowSidebar(false)} />
              </div>
            ) : (
              <SessionSidebar
                currentId={sessionId}
                onSelect={loadSession}
                onNew={newSession}
                tick={sidebarTick}
              />
            ))}

          <div
            className="cc-main"
            style={{
              flex: 1,
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              minWidth: 0,
            }}
          >
            <JobTabs
              view={view}
              setView={setView}
              docOpen={docOpen}
              setDocOpen={setDocOpen}
            />

            <div className="topbar">
              {view === "chat" && (
                <button
                  type="button"
                  className="icon-btn"
                  onClick={() => setShowSidebar((v) => !v)}
                  title="Toggle conversations"
                  aria-label="Toggle conversations"
                >
                  ☰
                </button>
              )}
              <div className="crumb">
                {jobOf(view).label} / <b>{VIEW_LABELS[view] || view}</b>
              </div>
              <div style={{ flex: 1 }} />
              {advanced && (
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                  {[
                    ["api", "API"],
                    ["data", "Data"],
                    ["search", "Search"],
                    ["cloud", "Cloud"],
                    ["ollama", "Ollama"],
                    ["qdrant", "Qdrant"],
                  ].map(([k, l]) => (
                    <ServiceDot key={k} serviceKey={k} label={l} />
                  ))}
                </div>
              )}
              <DaemonControl />
              <button
                type="button"
                className={"dp-btn" + (docOpen ? " on" : "")}
                onClick={() => setDocOpen((o) => !o)}
                title="Documents Apex has drafted"
              >
                Outputs
              </button>
              <button
                type="button"
                onClick={() => setShowCost(true)}
                style={{
                  background: "var(--pine-tint)",
                  border: "1px solid rgba(52,224,200,.35)",
                  color: "var(--pine)",
                  borderRadius: 999,
                  padding: "5px 14px",
                  cursor: "pointer",
                  fontSize: 13,
                  fontWeight: 600,
                }}
              >
                {fmtCost(sessionCost)}
              </button>
            </div>

            {view === "overview" && (
              <OverviewView
                setView={setView}
                voice={voiceApi}
                onDispatch={async (t) => {
                  if (await runDocument(t, "overview")) return;
                  setInput(t);
                  setView("chat");
                }}
              />
            )}
            {view === "approvals" && (
              <ApprovalsView setView={setView} onCount={setPhoneQueue} />
            )}
            {view === "brief" && <BriefView />}
            {view === "connections" && <ConnectionsView />}
            {view === "constitution" && <ConstitutionGuardView />}
            {view === "harness-proposals" && <HarnessView />}
            {view === "departments" && <DepartmentsView />}
            {view === "admin" && <AdminView />}
            {view === "quality" && <QualityView />}
            {view === "productivity" && <ProductivityView />}
            {view === "harness" && <HarnessView />}
            {view === "n8n" && <N8nView />}
            {view === "operating" && <OperatingView />}
            {view === "library" && <DeliverablesView />}
            {view === "content" && <ContentPipelineView />}
            {view === "production" && <ProductionView />}
            {view === "media" && <MediaView />}
            {view === "engagements" && <EngagementsView />}
            {view === "kb" && <KnowledgeBaseView />}
            {view === "intel" && <SectorIntelView />}
            {view === "trace" && <RoutingInspectorView />}
            {view === "schedule" && <ScheduledRunsView />}

            {view === "chat" && (
              <ChatView
                isPhone={isPhone}
                advanced={advanced}
                setShowSidebar={setShowSidebar}
                routeMode={routeMode}
                setRouteMode={setRouteMode}
                pinnedModel={pinnedModel}
                setPinnedModel={setPinnedModel}
                models={models}
                useTools={useTools}
                setUseTools={setUseTools}
                newSession={newSession}
                roster={roster}
                wjDept={wjDept}
                setWjDept={setWjDept}
                wjAgent={wjAgent}
                setWjAgent={setWjAgent}
                onSelectAgent={(a) => {
                  setWjAgent(a);
                  setMessages([]);
                  setSessionId(crypto.randomUUID());
                  setSessionCost(0);
                  setAttached([]);
                  setChatError("");
                }}
                messages={messages}
                bottomRef={bottomRef}
                chatError={chatError}
                setChatError={setChatError}
                input={input}
                setInput={setInput}
                streaming={streaming}
                send={send}
                stop={stop}
                attached={attached}
                clearAttached={clearAttached}
                uploadMode={uploadMode}
                setUploadMode={setUploadMode}
                uploading={uploading}
                fileRef={fileRef}
                onPickFile={onPickFile}
                handleUpload={handleUpload}
                improving={improving}
                handleImprove={handleImprove}
                voiceProps={{
                  recording,
                  voiceState,
                  speaking,
                  thinking,
                  partial,
                  voiceErr,
                  handsFree,
                  wakeWord,
                  asleep,
                  speakReplies,
                  setSpeakReplies,
                  startVoice,
                  toggleHandsFree,
                  toggleWakeWord,
                  shutUp,
                }}
              />
            )}
          </div>

          {docOpen && (
            <DocPane
              doc={doc}
              setDoc={setDoc}
              onClose={() => setDocOpen(false)}
              openOutput={openOutput}
            />
          )}
        </div>

        {isPhone && (
          <PhoneTabs
            view={view}
            docOpen={docOpen}
            setDocOpen={setDocOpen}
            badge={phoneQueue}
            goJob={goJob}
          />
        )}
        {showCost && <CostModal onClose={() => setShowCost(false)} />}
        <AuthModal />
      </div>
    </AdvancedCtx.Provider>
  );
}
