import React, { useEffect, useRef, useState } from "react";
import { API, assistantName } from "../api.js";
import { fmtCost, fmtMs } from "./Shared.jsx";

export const APX_VOICE = { active: false, level: 0, wave: new Array(48).fill(0) };

const APX_CC = {
  idle: { hex: "#5b9df9", rgb: "91,157,249" },
  running: { hex: "#34e0c8", rgb: "52,224,200" },
  queued: { hex: "#f5a05e", rgb: "245,160,94" },
  blocked: { hex: "#ff6b72", rgb: "255,107,114" },
};

// Node colours follow the active theme (--orb-idle / --orb-run in pine_glass.css).
const hexToRgb = (h) => {
  const n = parseInt(h.replace("#", ""), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255].join(",");
};
const refreshOrbPalette = () => {
  const cs = getComputedStyle(document.documentElement);
  [["idle", "--orb-idle"], ["running", "--orb-run"]].forEach(([k, v]) => {
    const hex = cs.getPropertyValue(v).trim();
    if (/^#[0-9a-f]{6}$/i.test(hex)) APX_CC[k] = { hex, rgb: hexToRgb(hex) };
  });
};
refreshOrbPalette();
window.addEventListener("cc-theme", refreshOrbPalette);

// Inner ring = primary daily surfaces; outer ring = systems & operations.
export const APX_NODES = [
  { id: "chat", label: "Chat", ring: 1 },
  { id: "departments", label: "Departments", ring: 1 },
  { id: "productivity", label: "Productivity", ring: 1 },
  { id: "content", label: "Content", ring: 1 },
  { id: "production", label: "Production", ring: 1 },
  { id: "library", label: "Deliverables", ring: 1 },
  { id: "engagements", label: "Engagements", ring: 1 },
  { id: "kb", label: "Knowledge base", ring: 2 },
  { id: "intel", label: "Sector intel", ring: 2 },
  { id: "operating", label: "Operating", ring: 2 },
  { id: "n8n", label: "Automations", ring: 2 },
  { id: "schedule", label: "Scheduled", ring: 2 },
  { id: "trace", label: "Routing", ring: 2 },
  { id: "harness", label: "Self-Improve", ring: 2 },
  { id: "quality", label: "Quality", ring: 2 },
  { id: "admin", label: "Usage", ring: 2 },
  { id: "constitution", label: "Constitution", ring: 2 },
  { id: "media", label: "Media library", ring: 2 },
];

function apxSparkPath(vals, w, h, pad) {
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = max - min || 1;
  return vals
    .map((v, i) => {
      const x = (i / (vals.length - 1 || 1)) * w;
      const y = h - pad - ((v - min) / span) * (h - pad * 2);
      return (i ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
    })
    .join(" ");
}

function apxAreaSVG(vals, color, w, h) {
  const series = vals && vals.length ? vals : [0, 0];
  const d = apxSparkPath(series, w, h, 3);
  const uid = "ag" + Math.random().toString(36).slice(2, 8);
  return (
    '<svg viewBox="0 0 ' +
    w +
    " " +
    h +
    '" width="100%" height="' +
    h +
    '" preserveAspectRatio="none">' +
    '<defs><linearGradient id="' +
    uid +
    '" x1="0" y1="0" x2="0" y2="1">' +
    '<stop offset="0%" stop-color="' +
    color +
    '" stop-opacity="0.30"/>' +
    '<stop offset="100%" stop-color="' +
    color +
    '" stop-opacity="0"/></linearGradient></defs>' +
    '<path d="' +
    d +
    " L " +
    w +
    " " +
    h +
    " L 0 " +
    h +
    ' Z" fill="url(#' +
    uid +
    ')"/>' +
    '<path d="' +
    d +
    '" fill="none" stroke="' +
    color +
    '" stroke-width="1.25" stroke-linecap="round" ' +
    'stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>'
  );
}

export function ApxOrbital({ setView, statuses, hoverName, setHoverName }) {
  const cvRef = useRef(null);
  const rafRef = useRef(0);
  const stRef = useRef(statuses);
  stRef.current = statuses;
  const dockRef = useRef(null);

  useEffect(() => {
    const host = dockRef.current;
    if (!(host && window.ApexVoice && window.ApexVoice.dock)) return undefined;
    window.ApexVoice.dock.mount(host);
    return () => window.ApexVoice.dock.unmount(host);
  }, []);

  const [voiceWords, setVoiceWords] = useState("");
  useEffect(() => {
    if (!(window.ApexVoice && window.ApexVoice.bus && window.ApexVoice.core)) return undefined;
    const sync = () => setVoiceWords(window.ApexVoice.core.words());
    sync();
    const off = window.ApexVoice.bus.on(sync);
    return () => {
      off();
    };
  }, []);

  useEffect(() => {
    const cv = cvRef.current;
    if (!cv) return undefined;
    const ctx = cv.getContext("2d");
    if (!ctx) return undefined;
    const reduced =
      (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) ||
      false;
    let W = 0;
    let H = 0;
    let cx = 0;
    let cy = 0;
    let R = 0;
    let t = 0;
    let mouse = { x: -999, y: -999 };
    let hovered = null;
    const hits = [];
    const stars = Array.from({ length: 80 }, () => ({
      x: Math.random(),
      y: Math.random(),
      r: Math.random() * 1.1 + 0.2,
      a: Math.random() * 0.5 + 0.1,
    }));

    const ring1 = APX_NODES.filter((n) => n.ring === 1);
    const ring2 = APX_NODES.filter((n) => n.ring === 2);
    const nodes = APX_NODES.map((n) => {
      const grp = n.ring === 1 ? ring1 : ring2;
      const idx = grp.indexOf(n);
      return {
        ...n,
        angle: (idx / grp.length) * Math.PI * 2 + (n.ring === 2 ? 0.3 : 0),
        pulse: 0,
        packets: [],
      };
    });

    function resize() {
      const r = cv.getBoundingClientRect();
      if (!r.width) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      W = r.width;
      H = r.height;
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      cx = W / 2;
      cy = H / 2 + 6;
      R = Math.min(W, H * 1.5);
    }
    const ro = new ResizeObserver(resize);
    ro.observe(cv);
    resize();

    const statusOf = (id) => (stRef.current && stRef.current[id]) || "idle";
    let grow = 0;
    let phone = false;
    let coreR = 0;
    const geom = (n) => {
      const push = 1 + 0.3 * grow;
      const maxOuterRx = Math.max(80, cx - 84);
      const rx = Math.min((n.ring === 1 ? R * 0.25 : R * 0.37) * push, maxOuterRx);
      const ry = (n.ring === 1 ? R * 0.12 : R * 0.19) * push;
      return {
        x: cx + Math.cos(n.angle) * rx,
        y: cy + Math.sin(n.angle) * ry,
        depth: (Math.sin(n.angle) + 1) / 2,
      };
    };

    function drawCore() {
      if (window.ApexVoice && window.ApexVoice.core) {
        try {
          if (window.ApexVoice.core.draw(ctx, cx, cy, coreR)) return;
        } catch {
          // fall back
        }
      }
      const beat = 0.5 + 0.5 * Math.sin(t * 1.5);
      const active =
        Object.values(stRef.current || {}).some((v) => v === "running" || v === "queued") ||
        APX_VOICE.active;
      const rr = R * 0.075;
      const glowR = rr * 3.2 * (1 + (APX_VOICE.active ? Math.min(1, APX_VOICE.level * 1.4) * 0.5 : 0));
      const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, glowR);
      glow.addColorStop(0, "rgba(52,224,200," + (0.16 + beat * 0.06) + ")");
      glow.addColorStop(1, "rgba(52,224,200,0)");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, glowR, 0, Math.PI * 2);
      ctx.fill();

      const inner = ctx.createRadialGradient(cx, cy, 0, cx, cy, rr * 0.9);
      inner.addColorStop(0, "rgba(214,255,250," + (0.9 + beat * 0.1) + ")");
      inner.addColorStop(0.3, "rgba(52,224,200,0.62)");
      inner.addColorStop(1, "rgba(52,224,200,0)");
      ctx.fillStyle = inner;
      ctx.beginPath();
      ctx.arc(cx, cy, rr * 0.9, 0, Math.PI * 2);
      ctx.fill();

      ctx.beginPath();
      ctx.arc(cx, cy, rr, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(244,178,63," + (0.7 + beat * 0.3) + ")";
      ctx.lineWidth = 2.2;
      ctx.shadowColor = "#f4b23f";
      ctx.shadowBlur = 16 + beat * 14;
      ctx.stroke();
      ctx.shadowBlur = 0;

      if (APX_VOICE.active) {
        const wave = APX_VOICE.wave;
        const N = wave.length;
        ctx.strokeStyle = "rgba(52,224,200,0.8)";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        for (let i = 0; i <= N; i++) {
          const a = (i / N) * Math.PI * 2 - Math.PI / 2;
          const amp = wave[i % N] || 0;
          const rad = rr * 1.18 + amp * rr * 1.25;
          const x = cx + Math.cos(a) * rad;
          const y = cy + Math.sin(a) * rad;
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      } else {
        ctx.strokeStyle = "rgba(244,178,63,0.34)";
        ctx.lineWidth = 1;
        for (let i = 0; i < 36; i++) {
          const a = (i / 36) * Math.PI * 2 + t * 0.12;
          const long = i % 9 === 0;
          const r1 = rr * 1.2;
          const r2 = rr * (long ? 1.34 : 1.27);
          ctx.beginPath();
          ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
          ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
          ctx.stroke();
        }
      }
      const sp = active ? 1.6 : 0.4;
      ctx.beginPath();
      ctx.arc(cx, cy, rr * 1.5, t * sp, t * sp + 1.1);
      ctx.strokeStyle = active ? "rgba(52,224,200,0.6)" : "rgba(244,178,63,0.24)";
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }

    function drawNode(d, n) {
      const c = APX_CC[statusOf(n.id)];
      const isHot = hovered === n.id;
      if (statusOf(n.id) === "running") n.pulse = Math.min(1, n.pulse + 0.05);
      else n.pulse = Math.max(0, n.pulse - 0.03);
      const scale = 0.7 + d.depth * 0.55;
      const alpha = (0.45 + d.depth * 0.55) * (1 - 0.55 * grow);
      const r = (n.ring === 1 ? 5.6 : 4.2) * scale + n.pulse * 3;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(d.x, d.y);
      ctx.strokeStyle = "rgba(" + c.rgb + "," + (0.05 + n.pulse * 0.2 + (isHot ? 0.16 : 0)) + ")";
      ctx.lineWidth = 1;
      ctx.stroke();
      n.packets.forEach((p) => {
        const px = cx + (d.x - cx) * p.v;
        const py = cy + (d.y - cy) * p.v;
        const pg = ctx.createRadialGradient(px, py, 0, px, py, 6);
        pg.addColorStop(0, "rgba(" + c.rgb + ",0.9)");
        pg.addColorStop(1, "rgba(" + c.rgb + ",0)");
        ctx.fillStyle = pg;
        ctx.beginPath();
        ctx.arc(px, py, 6, 0, Math.PI * 2);
        ctx.fill();
      });
      const hg = ctx.createRadialGradient(d.x, d.y, 0, d.x, d.y, r * 4.5);
      hg.addColorStop(0, "rgba(" + c.rgb + "," + (0.3 * alpha + n.pulse * 0.3 + (isHot ? 0.2 : 0)) + ")");
      hg.addColorStop(1, "rgba(" + c.rgb + ",0)");
      ctx.fillStyle = hg;
      ctx.beginPath();
      ctx.arc(d.x, d.y, r * 4.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = c.hex;
      ctx.beginPath();
      ctx.arc(d.x, d.y, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
      if (isHot) {
        ctx.beginPath();
        ctx.arc(d.x, d.y, r + 6, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(" + c.rgb + ",0.55)";
        ctx.lineWidth = 1;
        ctx.stroke();
      }
      const right = d.x >= cx;
      ctx.font =
        (isHot ? "500 " : "400 ") +
        (9.5 + d.depth * 1.6).toFixed(1) +
        "px 'JetBrains Mono','Cascadia Code',monospace";
      ctx.fillStyle = "rgba(228,236,247," + alpha * (isHot ? 1 : 0.72) + ")";
      ctx.textAlign = right ? "left" : "right";
      ctx.textBaseline = "middle";
      ctx.fillText(n.label, d.x + (right ? r + 9 : -(r + 9)), d.y);
      hits.push({ id: n.id, x: d.x, y: d.y, r: Math.max(r + 10, 16) });
    }

    function frame() {
      try {
        if (W && !document.hidden) {
          ctx.clearRect(0, 0, W, H);
          hits.length = 0;
          stars.forEach((s) => {
            ctx.globalAlpha = s.a * (0.6 + 0.4 * Math.sin(t * 0.6 + s.x * 20));
            ctx.fillStyle = "#9fc0ee";
            ctx.beginPath();
            ctx.arc(s.x * W, s.y * H, s.r, 0, Math.PI * 2);
            ctx.fill();
          });
          ctx.globalAlpha = 1;
          for (let i = 0; i < 14; i++) {
            const p = i / 14;
            const rot = p * Math.PI * 2 + t * 0.045;
            const rx = R * (0.16 + p * 0.3) + Math.sin(t * 0.45 + i * 1.3) * R * 0.014;
            const ry = rx * (0.18 + (i % 5) * 0.09);
            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(rot);
            ctx.beginPath();
            ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
            const grd = ctx.createLinearGradient(-rx, 0, rx, 0);
            const a = 0.1 + 0.07 * Math.sin(t * 0.6 + i);
            grd.addColorStop(0, "rgba(52,224,200,0)");
            grd.addColorStop(0.45, "rgba(52,224,200," + a.toFixed(3) + ")");
            grd.addColorStop(0.72, "rgba(91,157,249," + (a * 0.7).toFixed(3) + ")");
            grd.addColorStop(1, "rgba(91,157,249,0)");
            ctx.strokeStyle = grd;
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.restore();
          }
          grow =
            window.ApexVoice && window.ApexVoice.core && window.ApexVoice.core.grow
              ? window.ApexVoice.core.grow()
              : 0;
          phone = document.body.classList.contains("cc-phone");
          if (phone) {
            cy = H * 0.42;
            coreR = Math.min(W, H) * 0.15;
          } else {
            cy = H / 2 + 6;
            coreR = R * 0.075;
          }
          const placed = nodes
            .map((n) => ({ n, g: geom(n) }))
            .sort((a, b) => a.g.depth - b.g.depth);
          if (!phone) placed.filter((p) => p.g.depth < 0.5).forEach((p) => drawNode(p.g, p.n));
          drawCore();
          if (!phone) placed.filter((p) => p.g.depth >= 0.5).forEach((p) => drawNode(p.g, p.n));
          let hv = null;
          if (
            window.ApexVoice &&
            window.ApexVoice.core &&
            window.ApexVoice.core.hit(mouse.x - cx, mouse.y - cy, coreR)
          ) {
            hv = "__apex";
          } else {
            for (const h of hits) {
              if (Math.hypot(mouse.x - h.x, mouse.y - h.y) < h.r) {
                hv = h.id;
                break;
              }
            }
          }
          if (hv !== hovered) {
            hovered = hv;
            cv.style.cursor = hv ? "pointer" : "default";
            if (setHoverName) {
              setHoverName(
                hv === "__apex"
                  ? "Apex voice"
                  : hv
                    ? (APX_NODES.find((n) => n.id === hv) || {}).label
                    : null
              );
            }
          }
          if (!reduced) {
            t += 0.016;
            nodes.forEach((n) => {
              n.angle += (n.ring === 1 ? 0.0016 : 0.0009) * (statusOf(n.id) === "running" ? 2.4 : 1);
              n.packets.forEach((p) => {
                p.v += 0.014;
              });
              n.packets = n.packets.filter((p) => p.v < 1);
              if (statusOf(n.id) === "running" && Math.random() < 0.03) n.packets.push({ v: 0 });
            });
          }
        }
      } catch {
        // never let a frame crash the app
      }
      if (!reduced) rafRef.current = requestAnimationFrame(frame);
    }
    frame();

    const onMove = (e) => {
      const r = cv.getBoundingClientRect();
      mouse = { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const onLeave = () => {
      mouse = { x: -999, y: -999 };
    };
    const onClick = (e) => {
      const r = cv.getBoundingClientRect();
      const mx = e.clientX - r.left;
      const my = e.clientY - r.top;
      if (
        window.ApexVoice &&
        window.ApexVoice.core &&
        window.ApexVoice.core.hit(mx - cx, my - cy, coreR)
      ) {
        window.ApexVoice.core.open();
        return;
      }
      for (const h of hits) {
        if (Math.hypot(mx - h.x, my - h.y) < h.r) {
          setView(h.id);
          return;
        }
      }
    };
    cv.addEventListener("mousemove", onMove);
    cv.addEventListener("mouseleave", onLeave);
    cv.addEventListener("click", onClick);
    return () => {
      cancelAnimationFrame(rafRef.current);
      try {
        ro.disconnect();
      } catch {
        // ignore
      }
      cv.removeEventListener("mousemove", onMove);
      cv.removeEventListener("mouseleave", onLeave);
      cv.removeEventListener("click", onClick);
    };
  }, [setHoverName, setView]);

  return (
    <div className="apxo-wrap">
      <canvas ref={cvRef} aria-hidden="true" />
      <div className="apxo-dock-host" ref={dockRef} />
      <div className="apxo-hud">
        <div className="n">Apex</div>
        <div className={"s" + (hoverName || voiceWords ? " live" : "")}>
          {hoverName ? "open " + hoverName : voiceWords || "orchestrator standing by"}
        </div>
      </div>
    </div>
  );
}

export function ApxKpis() {
  const [k, setK] = useState({
    tasks: "—",
    lat: "—",
    succ: "—",
    spend: "—",
    s1: [],
    s2: [],
    s3: [],
    s4: [],
  });
  useEffect(() => {
    let live = true;
    (async () => {
      const out = {
        tasks: "—",
        lat: "—",
        succ: "—",
        spend: "—",
        s1: [],
        s2: [],
        s3: [],
        s4: [],
      };
      try {
        const r = await window.fetch(`${API}/trace/recent`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const items = Array.isArray(j) ? j : j.items || [];
          const ms = items.map((x) => +x.ms).filter((n) => !Number.isNaN(n));
          if (ms.length) {
            const sorted = [...ms].sort((a, b) => a - b);
            const p95 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))];
            out.lat = fmtMs(p95);
            out.s2 = ms.slice(-14);
          }
          if (items.length) {
            out.tasks = String(items.length);
            out.s1 = items.map((_, i) => i + 1).slice(-14);
          }
        }
      } catch {
        // ignore
      }
      try {
        const r = await window.fetch(`${API}/cost`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const v = +(j.today ?? j.total ?? j.usd ?? j.session ?? NaN);
          if (!Number.isNaN(v)) out.spend = fmtCost(v);
        }
      } catch {
        // ignore
      }
      try {
        const r = await window.fetch(`${API}/quality/overview`, { skipAuthPrompt: true });
        if (r.ok) {
          const j = await r.json();
          const v = +(j.success ?? j.pass_rate ?? j.recall ?? (j.stats && j.stats.success) ?? NaN);
          if (!Number.isNaN(v)) out.succ = (v <= 1 ? Math.round(v * 100) : Math.round(v)) + "%";
        }
      } catch {
        // ignore
      }
      if (live) setK(out);
    })();
    return () => {
      live = false;
    };
  }, []);
  const card = (kk, v, u, series, color) => (
    <div className="apx-kpi">
      <div className="k">{kk}</div>
      <div className="apx-kpi-row">
        <span className="v">{v}</span>
        <span className="u">{u}</span>
      </div>
      <div
        className="chart"
        dangerouslySetInnerHTML={{
          __html: apxAreaSVG(series && series.length ? series : [1, 1], color, 120, 26),
        }}
      />
    </div>
  );
  return (
    <div className="apx-kpis">
      {card("Tasks / activity", k.tasks, "recent", k.s1, "#34e0c8")}
      {card("Route latency", k.lat, "p95", k.s2, "#5b9df9")}
      {card("Run success", k.succ, "%", k.s3, "#34e0c8")}
      {card("Token spend", k.spend, "", k.s4, "#f5a05e")}
    </div>
  );
}

export function ApxConsole({ onDispatch, voice }) {
  const [text, setText] = useState("");
  const [listening, setListening] = useState(false);
  const recRef = useRef(null);
  const audioRef = useRef(null);
  const useLocalVoice = Boolean(voice && voice.startVoice);
  const chips = [
    "Draft a proposal for a micro-credential in data literacy.",
    "Summarise this week’s TEQSA and sector signals.",
    "What needs a reply in client support today?",
    "Build a content brief from the latest sector intel.",
  ];
  const go = () => {
    const t = text.trim();
    if (t && onDispatch) onDispatch(t);
  };

  function stopAudio() {
    APX_VOICE.active = false;
    APX_VOICE.level = 0;
    APX_VOICE.wave.fill(0);
    const a = audioRef.current;
    if (a) {
      try {
        cancelAnimationFrame(a.raf);
      } catch {
        // ignore
      }
      try {
        a.ctx.close();
      } catch {
        // ignore
      }
      try {
        a.stream.getTracks().forEach((tr) => tr.stop());
      } catch {
        // ignore
      }
      audioRef.current = null;
    }
  }

  async function startAudio() {
    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const actx = new AC();
      const src = actx.createMediaStreamSource(stream);
      const an = actx.createAnalyser();
      an.fftSize = 128;
      src.connect(an);
      const data = new Uint8Array(an.frequencyBinCount);
      audioRef.current = { ctx: actx, stream, an, data, raf: 0 };
      const tick = () => {
        const a = audioRef.current;
        if (!a) return;
        a.an.getByteFrequencyData(a.data);
        const wave = APX_VOICE.wave;
        const N = wave.length;
        let sum = 0;
        for (let i = 0; i < N; i++) {
          const v = (a.data[i % a.data.length] || 0) / 255;
          wave[i] = v;
          sum += v;
        }
        APX_VOICE.level = sum / N;
        APX_VOICE.active = true;
        a.raf = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      // mic blocked or insecure context: degrade silently
    }
  }

  function toggleMic() {
    if (useLocalVoice) {
      if (voice.recording) {
        voice.stopVoice(true);
        stopAudio();
      } else {
        voice.startVoice();
        startAudio();
      }
      return;
    }
    if (listening) {
      setListening(false);
      try {
        if (recRef.current) recRef.current.stop();
      } catch {
        // ignore
      }
      stopAudio();
      return;
    }
    setListening(true);
    startAudio();
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SR) {
      try {
        const rec = new SR();
        rec.lang = "en-AU";
        rec.interimResults = true;
        rec.continuous = false;
        rec.onresult = (ev) => {
          let txt = "";
          for (let i = 0; i < ev.results.length; i++) txt += ev.results[i][0].transcript;
          setText(txt);
          if (ev.results[ev.results.length - 1].isFinal) {
            setListening(false);
            stopAudio();
            if (txt.trim() && onDispatch) onDispatch(txt.trim());
          }
        };
        rec.onerror = () => {
          setListening(false);
          stopAudio();
        };
        rec.onend = () => {
          setListening(false);
          stopAudio();
        };
        recRef.current = rec;
        rec.start();
      } catch {
        // keep waveform even if recognition unavailable
      }
    }
  }
  useEffect(() => () => stopAudio(), []);

  return (
    <div className="apx-console">
      <div className="apx-chips">
        {chips.map((c, i) => (
          <button key={i} type="button" className="apx-chip" onClick={() => setText(c)}>
            {c.length > 40 ? c.slice(0, 40) + "…" : c}
          </button>
        ))}
      </div>
      <div className="apx-input-row">
        <button
          type="button"
          className={"apx-mic" + ((useLocalVoice ? voice.recording : listening) ? " live" : "")}
          title={
            useLocalVoice
              ? voice.asleep
                ? `Listening for "hey ${assistantName}"`
                : voice.recording
                  ? "Apex is listening — click to stop"
                  : "Start voice"
              : "Voice input"
          }
          onClick={toggleMic}
          aria-label="Toggle voice input"
        >
          <svg
            width="15"
            height="15"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <rect x="9" y="2" width="6" height="12" rx="3" />
            <path d="M19 11a7 7 0 0 1-14 0M12 18v4" />
          </svg>
        </button>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              go();
            }
          }}
          placeholder={
            useLocalVoice && voice.recording
              ? voice.asleep
                ? `Say "hey ${assistantName}" — or type a brief`
                : voice.partial
                  ? voice.partial
                  : "Listening…"
              : "Brief Apex, or press the microphone"
          }
          aria-label="Brief for Apex"
        />
        <button type="button" className="apx-send" onClick={go} disabled={!text.trim()}>
          Dispatch
        </button>
      </div>
    </div>
  );
}
