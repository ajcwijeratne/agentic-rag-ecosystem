"""
Benchmark Apex's speech-to-text settings on short spoken commands.

Compares Whisper model size, beam width and language pinning against the
current default (base, beam 5, auto-detect), plus VOSK on its own and a
"trust VOSK for short confident commands" policy, on the same audio.

Reports, per setting: word error rate, exact-match rate, how often the domain
terms (WijerCo, TEQSA, ...) come through, warm per-utterance latency, and a
hardware-aware configuration recommendation + `.env` block.

Input is a folder of 16 kHz-or-anything WAV files plus a manifest.jsonl with
one {"file": "x.wav", "text": "what the speaker said"} per line.

    # 1. record your own voice (best: this is what Apex actually hears)
    python scripts/bench_asr.py record --out data/asr_bench
    # 2. or synthesise the command list with Piper voices
    python scripts/bench_asr.py synth --out data/asr_bench --voices path/to/*.onnx
    # 3. run the comparison + emit hardware recommendation
    python scripts/bench_asr.py run --data data/asr_bench --json logs/asr_bench.json --recommend-out logs/asr_recommendation.json
    # 4. smoke-check recommendation engine without live audio hardware
    python scripts/bench_asr.py --dry-run-recommend --recommend-out logs/asr_recommendation.json

Run from the repo root so `media` imports resolve.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from media import asr, vosk_engine  # noqa: E402
from media.audio import decode_to_pcm, duration_s, write_wav  # noqa: E402

# Short commands of the kind Apex gets, weighted towards the vocabulary the
# retrieval layer depends on.
COMMANDS = [
    "What is agentic RAG?",
    "Open the WijerCo dashboard.",
    "Summarise the latest TEQSA update.",
    "What level is a graduate diploma in the AQF?",
    "Search Qdrant for micro-credential policy.",
    "Read me today's calendar.",
    "Stop.",
    "Pause the music.",
    "What's the weather tomorrow?",
    "Send a message to Aaron Wijeratne.",
    "Open my Obsidian notes on Swinburne.",
    "How many students enrolled at OES this term?",
    "Draft an email to the learning design team.",
    "Set a timer for ten minutes.",
    "Show me the command centre.",
    "What changed in higher education policy this week?",
    "Index the WijerCo vault again.",
    "Cancel that.",
    "Next slide.",
    "Find the AQF level for a micro-credential.",
    "Who is my next meeting with?",
    "Turn the volume down.",
    "Remind me to call the client at three.",
    "What does TEQSA say about online assessment?",
    "Give me a one-line summary of the Swinburne proposal.",
]

DOMAIN_TERMS = [
    "wijerco", "teqsa", "aqf", "qdrant", "swinburne", "oes", "obsidian",
    "wijeratne", "micro-credential", "rag",
]

# (label, model, beam, language) — language None means auto-detect, as today.
WHISPER_CONFIGS = [
    ("base  beam5 auto (current)", "base",     5, None),
    ("base  beam1 auto",           "base",     1, None),
    ("base  beam5 en",             "base",     5, "en"),
    ("base  beam1 en",             "base",     1, "en"),
    ("tiny  beam5 auto",           "tiny",     5, None),
    ("tiny  beam1 en",             "tiny",     1, "en"),
    ("tiny.en beam1",              "tiny.en",  1, "en"),
    ("base.en beam1",              "base.en",  1, "en"),
    ("small.en beam5",             "small.en", 5, "en"),
    ("small.en beam1",             "small.en", 1, "en"),
]

DEFAULT_MAX_LATENCY_MS = 1500.0

_WHISPER_CONFIG_BY_LABEL = {
    label: (model, beam, lang) for label, model, beam, lang in WHISPER_CONFIGS
}

_WHISPER_MODEL_RE = re.compile(
    r"\b("
    r"large-v3-turbo|large-v3|large-v2|large"
    r"|distil-large-v3|distil-medium\.en|distil-small\.en"
    r"|medium\.en|medium|small\.en|small|base\.en|base|tiny\.en|tiny"
    r")\b",
    re.IGNORECASE,
)

# Representative synthetic benchmark table used by `--dry-run-recommend` so the
# recommendation pipeline can be smoke-checked without live audio hardware.
DRY_RUN_RESULTS = [
    {
        "setting": "base  beam5 auto (current)",
        "wer_pct": 6.4,
        "exact_pct": 80.0,
        "terms_pct": 90.0,
        "median_ms": 680,
        "p90_ms": 890,
        "mean_ms": 705,
        "clips": 25,
    },
    {
        "setting": "tiny.en beam1",
        "wer_pct": 9.8,
        "exact_pct": 68.0,
        "terms_pct": 75.0,
        "median_ms": 145,
        "p90_ms": 210,
        "mean_ms": 152,
        "clips": 25,
    },
    {
        "setting": "base.en beam1",
        "wer_pct": 3.6,
        "exact_pct": 88.0,
        "terms_pct": 95.0,
        "median_ms": 290,
        "p90_ms": 380,
        "mean_ms": 302,
        "clips": 25,
    },
    {
        "setting": "small.en beam1",
        "wer_pct": 2.4,
        "exact_pct": 92.0,
        "terms_pct": 100.0,
        "median_ms": 740,
        "p90_ms": 940,
        "mean_ms": 760,
        "clips": 25,
    },
    {
        "setting": "small.en beam5",
        "wer_pct": 2.0,
        "exact_pct": 94.0,
        "terms_pct": 100.0,
        "median_ms": 1820,
        "p90_ms": 2190,
        "mean_ms": 1865,
        "clips": 25,
    },
    {
        "setting": "vosk only",
        "wer_pct": 14.2,
        "exact_pct": 56.0,
        "terms_pct": 60.0,
        "median_ms": 48,
        "p90_ms": 75,
        "mean_ms": 52,
        "clips": 25,
    },
    {
        "setting": "trust vosk <= 4 words, conf >= 0.95",
        "wer_pct": 5.8,
        "exact_pct": 82.0,
        "terms_pct": 90.0,
        "median_ms": 390,
        "p90_ms": 790,
        "mean_ms": 410,
        "trusted_pct": 36.0,
        "clips": 25,
    },
]


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def normalise_strict(text: str) -> str:
    """Normalise without any spelling rescue, used for all scoring."""
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' -]", " ", text)
    text = text.replace("-", " ")
    words = re.sub(r"\s+", " ", text).strip().split()
    # number words vs digits are the same command
    nums = {"ten": "10", "three": "3", "one": "1"}
    return " ".join(nums.get(w, w) for w in words)


def word_errors(ref: str, hyp: str) -> tuple:
    """(edit distance in words, reference word count)."""
    r, h = normalise_strict(ref).split(), normalise_strict(hyp).split()
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hw in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw))
        prev = cur
    return prev[-1], len(r)


def term_hits(ref: str, hyp: str) -> tuple:
    r, h = normalise_strict(ref), " " + normalise_strict(hyp) + " "
    wanted = [t for t in DOMAIN_TERMS if f" {t.replace('-', ' ')} " in f" {r} "]
    got = [t for t in wanted if f" {t.replace('-', ' ')} " in h]
    return len(got), len(wanted)


# ---------------------------------------------------------------------------
# Hardware Recommendation Engine
# ---------------------------------------------------------------------------

def _parse_setting_env(entry: dict) -> dict[str, str]:
    """Derive canonical `.env` variables from a benchmark summary dict."""
    setting = str(entry.get("setting") or "").strip()
    s_low = setting.lower()

    engine = entry.get("engine")
    model = entry.get("model") or entry.get("whisper_model")
    beam = entry.get("beam_size") if entry.get("beam_size") is not None else entry.get("beam")
    has_explicit_lang = "language" in entry
    language = entry.get("language")
    device = entry.get("device")
    compute = entry.get("compute") or entry.get("compute_type")

    if setting in _WHISPER_CONFIG_BY_LABEL:
        cfg_model, cfg_beam, cfg_lang = _WHISPER_CONFIG_BY_LABEL[setting]
        engine = engine or "whisper"
        model = model or cfg_model
        if beam is None:
            beam = cfg_beam
        if not has_explicit_lang:
            language = cfg_lang

    if not engine:
        if "trust vosk" in s_low or "hybrid" in s_low:
            engine = "hybrid"
        elif "vosk" in s_low:
            engine = "vosk"
        else:
            engine = "whisper"

    if not model:
        m = _WHISPER_MODEL_RE.search(setting)
        model = m.group(1).lower() if m else "base"

    if beam is None:
        b = re.search(r"beam\s*[:=]?\s*(\d+)", s_low)
        beam = int(b.group(1)) if b else 5

    if not device:
        device = "cuda" if re.search(r"\b(cuda|gpu)\b", s_low) else "cpu"

    if not compute:
        if "int8_float16" in s_low:
            compute = "int8_float16"
        elif re.search(r"\b(float16|fp16)\b", s_low):
            compute = "float16"
        elif re.search(r"\b(float32|fp32)\b", s_low):
            compute = "float32"
        elif "int8" in s_low:
            compute = "int8"
        else:
            compute = "float16" if str(device).lower() == "cuda" else "int8"

    if not has_explicit_lang and language is None:
        if str(model).lower().endswith(".en"):
            language = "en"
        elif re.search(r"\bauto\b", s_low):
            language = ""
        elif re.search(r"\ben\b", s_low):
            language = "en"
        else:
            language = ""

    norm_lang = "" if language in (None, "auto") else str(language).strip()

    env_vars: dict[str, str] = {
        "ASR_ENGINE": str(engine).strip().lower(),
        "WHISPER_MODEL": str(model).strip(),
        "WHISPER_DEVICE": str(device).strip().lower(),
        "WHISPER_COMPUTE": str(compute).strip().lower(),
        "WHISPER_BEAM_SIZE": str(int(beam)),
        "WHISPER_LANGUAGE": norm_lang,
    }
    if entry.get("vosk_model"):
        env_vars["VOSK_MODEL_NAME"] = str(entry["vosk_model"]).strip()
    return env_vars


def _extract_metrics(entry: dict) -> tuple[float, float, float, float, float]:
    """Normalise (wer_pct, exact_pct, terms_pct, median_ms, p90_ms) from a result dict."""
    has_wer = "wer_pct" in entry or "wer" in entry
    has_exact = "exact_pct" in entry or "exact" in entry

    if "wer_pct" in entry and entry["wer_pct"] is not None:
        wer_pct = float(entry["wer_pct"])
    elif "wer" in entry and entry["wer"] is not None:
        raw_wer = float(entry["wer"])
        wer_pct = raw_wer * 100.0 if raw_wer <= 1.0 else raw_wer
    elif has_exact:
        raw_ex = float(entry.get("exact_pct", entry.get("exact", 0.0)))
        ex_pct = raw_ex * 100.0 if ("exact_pct" not in entry and raw_ex <= 1.0) else raw_ex
        wer_pct = max(0.0, 100.0 - ex_pct)
    else:
        wer_pct = 100.0

    if "exact_pct" in entry and entry["exact_pct"] is not None:
        exact_pct = float(entry["exact_pct"])
    elif "exact" in entry and entry["exact"] is not None:
        raw_exact = float(entry["exact"])
        exact_pct = raw_exact * 100.0 if raw_exact <= 1.0 else raw_exact
    elif has_wer:
        exact_pct = max(0.0, 100.0 - wer_pct)
    else:
        exact_pct = 0.0

    if "terms_pct" in entry and entry["terms_pct"] is not None:
        terms_pct = float(entry["terms_pct"])
    else:
        terms_pct = exact_pct

    raw_lat = entry.get("median_ms")
    if raw_lat is None:
        raw_lat = entry.get("mean_ms", entry.get("latency_ms"))
    median_ms = float(raw_lat) if raw_lat is not None else float("inf")

    raw_p90 = entry.get("p90_ms")
    p90_ms = float(raw_p90) if raw_p90 is not None else median_ms

    return wer_pct, exact_pct, terms_pct, median_ms, p90_ms


def format_env_block(env_vars: dict[str, str], setting: str | None = None) -> str:
    """Render a copy-pasteable `.env` block for the recommended ASR configuration."""
    header = (
        f"# Recommended ASR configuration ({setting})"
        if setting
        else "# Recommended ASR configuration (default fallback)"
    )
    lines = [header]
    for key, val in env_vars.items():
        lines.append(f"{key}={val}")
    return "\n".join(lines)


def recommend_config(
    results: list[dict],
    *,
    max_latency_ms: float = DEFAULT_MAX_LATENCY_MS,
) -> dict:
    """
    Rank benchmarked Whisper/VOSK settings and recommend the optimal `.env` config.

    Ranking priority:
      1. Prefer configurations whose median latency is `<= max_latency_ms`.
      2. Lowest word error rate (`wer_pct`) and highest exact-command match rate
         (`exact_pct`, then `terms_pct`).
      3. Fastest `median_ms` (then `p90_ms`) to break quality ties.
    """
    cap_ms = float(max_latency_ms)
    valid = [r for r in (results or []) if isinstance(r, dict) and r]

    if not valid:
        default_env = {
            "ASR_ENGINE": "whisper",
            "WHISPER_MODEL": "base",
            "WHISPER_DEVICE": "cpu",
            "WHISPER_COMPUTE": "int8",
            "WHISPER_BEAM_SIZE": "5",
            "WHISPER_LANGUAGE": "",
        }
        return {
            "recommended": None,
            "env_vars": default_env,
            "env_block": format_env_block(default_env),
            "rationale": (
                "No benchmark results were available to evaluate; falling back to "
                "default Whisper 'base' (int8, beam 5, auto language)."
            ),
            "candidates_evaluated": 0,
            "within_latency_cap": 0,
            "max_latency_ms": cap_ms,
        }

    scored_entries = []
    for idx, raw in enumerate(valid):
        wer_pct, exact_pct, terms_pct, median_ms, p90_ms = _extract_metrics(raw)
        under_cap = median_ms <= cap_ms

        quality_component = 0.65 * max(0.0, 100.0 - wer_pct) + 0.35 * max(0.0, min(100.0, exact_pct))
        if median_ms < float("inf") and cap_ms > 0:
            speed_ratio = max(0.0, 1.0 - min(median_ms, cap_ms) / cap_ms)
        else:
            speed_ratio = 0.0
        composite = quality_component + (0.03 * speed_ratio) - (0.0 if under_cap else 100.0)

        enriched = dict(raw)
        enriched.setdefault("setting", f"candidate_{idx + 1}")
        enriched["wer_pct"] = round(wer_pct, 2)
        enriched["exact_pct"] = round(exact_pct, 2)
        enriched["median_ms"] = round(median_ms, 1) if median_ms < float("inf") else median_ms
        enriched["within_latency_cap"] = under_cap
        enriched["composite_score"] = round(composite, 3)

        sort_key = (
            0 if under_cap else 1,
            round(wer_pct, 4),
            -round(exact_pct, 4),
            -round(terms_pct, 4),
            round(median_ms, 4),
            round(p90_ms, 4),
            idx,
        )
        scored_entries.append((sort_key, enriched))

    scored_entries.sort(key=lambda pair: pair[0])
    winner = scored_entries[0][1]
    under_cap_count = sum(1 for _, item in scored_entries if item["within_latency_cap"])
    env_vars = _parse_setting_env(winner)

    lat_text = (
        f"{winner['median_ms']} ms"
        if winner["median_ms"] != float("inf")
        else "unknown latency"
    )
    if winner["within_latency_cap"]:
        cap_clause = (
            f"within the {cap_ms:.0f} ms latency cap "
            f"({under_cap_count}/{len(scored_entries)} candidates under cap)"
        )
    else:
        cap_clause = (
            f"exceeding the {cap_ms:.0f} ms latency cap "
            f"(no candidate achieved <= {cap_ms:.0f} ms; best available selected)"
        )

    rationale = (
        f"Selected '{winner['setting']}' ({env_vars['ASR_ENGINE']}, "
        f"model={env_vars['WHISPER_MODEL']}, compute={env_vars['WHISPER_COMPUTE']}, "
        f"beam={env_vars['WHISPER_BEAM_SIZE']}) with {winner['wer_pct']}% WER, "
        f"{winner['exact_pct']}% exact command match, and {lat_text} median latency — "
        f"{cap_clause}."
    )

    return {
        "recommended": winner,
        "env_vars": env_vars,
        "env_block": format_env_block(env_vars, winner.get("setting")),
        "rationale": rationale,
        "candidates_evaluated": len(scored_entries),
        "within_latency_cap": under_cap_count,
        "max_latency_ms": cap_ms,
    }


def _emit_recommendation(
    results: list[dict],
    *,
    max_latency_ms: float = DEFAULT_MAX_LATENCY_MS,
    recommend_out: str | Path | None = None,
    dry_run: bool = False,
) -> dict:
    rec = recommend_config(results, max_latency_ms=max_latency_ms)
    mode_tag = " [DRY-RUN]" if dry_run else ""
    print(f"\n--- ASR Hardware Recommendation{mode_tag} ---")
    print(rec["rationale"])
    print()
    print(rec["env_block"])

    if recommend_out:
        out_path = Path(recommend_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {**rec, "dry_run": dry_run}
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote recommendation to {out_path}")
    return rec


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def load_set(folder: Path) -> list:
    items = []
    for line in (folder / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            pcm = decode_to_pcm(folder / row["file"])
            items.append({"file": row["file"], "text": row["text"], "pcm": pcm})
    return items


def cmd_synth(args) -> None:
    from piper import PiperVoice  # type: ignore
    import wave

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for vpath in args.voices:
        voice = PiperVoice.load(vpath)
        vname = Path(vpath).stem
        for i, text in enumerate(COMMANDS):
            raw = out / f"_{vname}_{i:02d}.wav"
            with wave.open(str(raw), "wb") as wf:
                voice.synthesize_wav(text, wf)
            name = f"{vname}_{i:02d}.wav"
            write_wav(decode_to_pcm(raw), out / name)
            raw.unlink()
            rows.append({"file": name, "text": text})
    (out / "manifest.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} clips to {out}")


def cmd_record(args) -> None:
    import numpy as np
    import sounddevice as sd  # type: ignore

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / "manifest.jsonl"
    rows = []
    for i, text in enumerate(COMMANDS):
        input(f"\n[{i + 1}/{len(COMMANDS)}] Press Enter, then say:  {text}")
        audio = sd.rec(int(args.seconds * 16000), samplerate=16000, channels=1, dtype="int16")
        sd.wait()
        pcm = np.asarray(audio).reshape(-1).tobytes()
        name = f"me_{i:02d}.wav"
        write_wav(pcm, out / name)
        rows.append({"file": name, "text": text})
    with manifest.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    print(f"recorded {len(rows)} clips to {out}")


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

def summarise(label, results, items) -> dict:
    errs = sum(r["err"] for r in results)
    words = sum(r["n"] for r in results)
    th = sum(r["th"] for r in results)
    tn = sum(r["tn"] for r in results)
    lat = [r["ms"] for r in results]
    exact = sum(1 for r in results if r["err"] == 0)
    return {
        "setting": label,
        "wer_pct": round(100 * errs / max(words, 1), 1),
        "exact_pct": round(100 * exact / len(results), 1),
        "terms_pct": round(100 * th / max(tn, 1), 1),
        "median_ms": round(statistics.median(lat)),
        "p90_ms": round(sorted(lat)[int(0.9 * (len(lat) - 1))]),
        "mean_ms": round(statistics.mean(lat)),
        "clips": len(results),
    }


def score(item, text, ms) -> dict:
    err, n = word_errors(item["text"], text)
    th, tn = term_hits(item["text"], text)
    return {"file": item["file"], "ref": item["text"], "hyp": text,
            "err": err, "n": n, "th": th, "tn": tn, "ms": ms}


def run_whisper(items, model_name, beam, lang, repeats) -> list:
    model = asr.load_whisper(model_name)
    asr.whisper_transcribe_pcm(items[0]["pcm"], language=lang, model=model, beam_size=beam)  # warm
    out = []
    for it in items:
        best = None
        for _ in range(repeats):
            t0 = time.perf_counter()
            parts, _ = asr.whisper_transcribe_pcm(it["pcm"], language=lang, model=model, beam_size=beam)
            ms = (time.perf_counter() - t0) * 1000
            best = ms if best is None else min(best, ms)
        out.append(score(it, " ".join(p.text for p in parts), best))
    return out


def run_vosk(items, repeats) -> list:
    model = vosk_engine.load_model()
    out = []
    for it in items:
        best, res = None, None
        for _ in range(repeats):
            t0 = time.perf_counter()
            res = vosk_engine.transcribe_pcm(it["pcm"], model=model)
            ms = (time.perf_counter() - t0) * 1000
            best = ms if best is None else min(best, ms)
        r = score(it, res.text, best)
        r["conf"] = res.confidence
        r["nwords"] = len(res.text.split())
        out.append(r)
    return out


def trust_vosk(vosk_res, fallback_res, max_words, min_conf) -> list:
    """
    Hybrid policy: when VOSK's final is short and confident, use it and skip
    Whisper. In live hybrid mode VOSK has already finished by the time the
    VAD closes, so a trusted utterance costs ~0 ms extra after end of speech.
    """
    out = []
    for v, w in zip(vosk_res, fallback_res):
        if v["nwords"] and v["nwords"] <= max_words and v["conf"] >= min_conf:
            out.append({**v, "ms": 0.0, "trusted": True})
        else:
            out.append({**w, "trusted": False})
    return out


def cmd_dry_run_recommend(args) -> dict:
    print("Dry-run ASR recommendation check (synthetic command benchmark table):\n")
    for row in DRY_RUN_RESULTS:
        print(_row(row))
    return _emit_recommendation(
        DRY_RUN_RESULTS,
        max_latency_ms=getattr(args, "max_latency_ms", DEFAULT_MAX_LATENCY_MS),
        recommend_out=getattr(args, "recommend_out", None),
        dry_run=True,
    )


def cmd_run(args) -> None:
    if getattr(args, "dry_run_recommend", False):
        cmd_dry_run_recommend(args)
        return
    if not getattr(args, "data", None):
        raise SystemExit("error: `run` requires --data <folder> (or --dry-run-recommend)")

    items = load_set(Path(args.data))
    print(f"{len(items)} clips, "
          f"{statistics.mean(duration_s(i['pcm']) for i in items):.1f}s mean length\n")

    table, detail = [], {}
    wanted = [c for c in WHISPER_CONFIGS if not args.only or any(o in c[0] for o in args.only)]
    for label, model, beam, lang in wanted:
        try:
            res = run_whisper(items, model, beam, lang, args.repeats)
        except Exception as exc:  # model not downloadable etc.
            print(f"skip {label}: {exc}")
            continue
        detail[label] = res
        row = summarise(label, res, items)
        row["device"] = asr.WHISPER_DEVICE
        row["compute"] = asr.WHISPER_COMPUTE
        table.append(row)
        print(_row(table[-1]))

    if vosk_engine.is_available():
        vres = run_vosk(items, args.repeats)
        detail["vosk only"] = vres
        table.append(summarise("vosk only", vres, items))
        print(_row(table[-1]))
        base = detail.get(WHISPER_CONFIGS[0][0])
        if base:
            for mw, mc in [(3, 0.9), (4, 0.95), (6, 0.95), (6, 0.98)]:
                lab = f"trust vosk <= {mw} words, conf >= {mc}"
                tres = trust_vosk(vres, base, mw, mc)
                s = summarise(lab, tres, items)
                s["trusted_pct"] = round(100 * sum(r["trusted"] for r in tres) / len(tres), 1)
                detail[lab] = tres
                table.append(s)
                print(_row(s))
    else:
        print("VOSK model not found; skipping VOSK rows")

    rec = _emit_recommendation(
        table,
        max_latency_ms=getattr(args, "max_latency_ms", DEFAULT_MAX_LATENCY_MS),
        recommend_out=getattr(args, "recommend_out", None),
        dry_run=False,
    )

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps({"summary": table, "recommendation": rec, "detail": detail}, indent=1),
            encoding="utf-8",
        )
        print(f"\nwrote {args.json}")


def _row(s) -> str:
    extra = f"  trusted {s['trusted_pct']}%" if "trusted_pct" in s else ""
    return (f"{s['setting']:<38} WER {s['wer_pct']:>5}%  exact {s['exact_pct']:>5}%  "
            f"terms {s['terms_pct']:>5}%  median {s['median_ms']:>5} ms  p90 {s['p90_ms']:>5} ms{extra}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--recommend-out",
        help="Write JSON hardware recommendation and suggested .env block to this path",
    )
    p.add_argument(
        "--dry-run-recommend",
        action="store_true",
        help="Evaluate recommendation engine on synthetic benchmark rows without audio hardware",
    )
    p.add_argument(
        "--max-latency-ms",
        type=float,
        default=DEFAULT_MAX_LATENCY_MS,
        help=f"Maximum acceptable median utterance latency in ms (default: {DEFAULT_MAX_LATENCY_MS:.0f})",
    )

    sub = p.add_subparsers(dest="cmd", required=False)
    s = sub.add_parser("synth")
    s.add_argument("--out", required=True)
    s.add_argument("--voices", nargs="+", required=True)

    r = sub.add_parser("record")
    r.add_argument("--out", required=True)
    r.add_argument("--seconds", type=float, default=4.0)

    x = sub.add_parser("run")
    x.add_argument("--data", required=False, help="Folder containing manifest.jsonl and WAV clips")
    x.add_argument("--json", help="Write full summary + per-clip detail JSON")
    x.add_argument("--repeats", type=int, default=2, help="take the fastest of N runs per clip")
    x.add_argument("--only", nargs="*", help="substring filter on setting labels")
    x.add_argument("--recommend-out", default=argparse.SUPPRESS, help="Write JSON hardware recommendation")
    x.add_argument(
        "--dry-run-recommend",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Evaluate recommendation engine without live audio hardware",
    )
    x.add_argument("--max-latency-ms", type=float, default=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> None:
    p = build_parser()
    a = p.parse_args(argv)
    if a.cmd is None:
        if a.dry_run_recommend:
            cmd_dry_run_recommend(a)
            return
        p.error("one of {synth,record,run} or --dry-run-recommend is required")
    if a.cmd == "run" and not a.dry_run_recommend and not a.data:
        p.error("run requires --data <folder> (unless --dry-run-recommend is set)")
    {"synth": cmd_synth, "record": cmd_record, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    main()
