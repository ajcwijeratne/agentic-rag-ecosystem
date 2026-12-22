"""
Benchmark Apex's speech-to-text settings on short spoken commands.

Compares Whisper model size, beam width and language pinning against the
current default (base, beam 5, auto-detect), plus VOSK on its own and a
"trust VOSK for short confident commands" policy, on the same audio.

Reports, per setting: word error rate, exact-match rate, how often the domain
terms (WijerCo, TEQSA, ...) come through, and warm per-utterance latency.

Input is a folder of 16 kHz-or-anything WAV files plus a manifest.jsonl with
one {"file": "x.wav", "text": "what the speaker said"} per line.

    # 1. record your own voice (best: this is what Apex actually hears)
    python scripts/bench_asr.py record --out data/asr_bench
    # 2. or synthesise the command list with Piper voices
    python scripts/bench_asr.py synth --out data/asr_bench --voices path/to/*.onnx
    # 3. run the comparison
    python scripts/bench_asr.py run --data data/asr_bench --json logs/asr_bench.json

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


def cmd_run(args) -> None:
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
        table.append(summarise(label, res, items))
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

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps({"summary": table, "detail": detail}, indent=1),
            encoding="utf-8",
        )
        print(f"\nwrote {args.json}")


def _row(s) -> str:
    extra = f"  trusted {s['trusted_pct']}%" if "trusted_pct" in s else ""
    return (f"{s['setting']:<38} WER {s['wer_pct']:>5}%  exact {s['exact_pct']:>5}%  "
            f"terms {s['terms_pct']:>5}%  median {s['median_ms']:>5} ms  p90 {s['p90_ms']:>5} ms{extra}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth"); s.add_argument("--out", required=True); s.add_argument("--voices", nargs="+", required=True)
    r = sub.add_parser("record"); r.add_argument("--out", required=True); r.add_argument("--seconds", type=float, default=4.0)
    x = sub.add_parser("run"); x.add_argument("--data", required=True); x.add_argument("--json")
    x.add_argument("--repeats", type=int, default=2, help="take the fastest of N runs per clip")
    x.add_argument("--only", nargs="*", help="substring filter on setting labels")
    a = p.parse_args()
    {"synth": cmd_synth, "record": cmd_record, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    main()
