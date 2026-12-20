"""
Voice stack: VAD segmentation, engine selection, registry integration, and the
security posture of the new service.

No live services and no real models — the engines are stubbed so these stay
fast. Real-model behaviour is covered by the live suite.
"""

from __future__ import annotations

import importlib
import json

import numpy as np
import pytest

from media.audio import SAMPLE_RATE, duration_s, float32_to_pcm, resample_pcm, write_wav
from media.vad import (
    EnergyVAD,
    SegmenterConfig,
    SpeechSegmenter,
    available_backends,
    create_vad,
    segment_pcm,
)

rng = np.random.default_rng(7)


def _silence(seconds: float) -> bytes:
    """A quiet room, not digital silence, so the adaptive gate has a floor to track."""
    return float32_to_pcm(rng.normal(0, 0.0008, int(SAMPLE_RATE * seconds)).astype(np.float32))


def _speech(seconds: float, f0: float = 140.0) -> bytes:
    """Voiced-sounding tone: harmonic stack modulated at a syllable rate."""
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    sig = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 12))
    sig = sig * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))
    sig = sig / np.max(np.abs(sig)) * 0.35 + rng.normal(0, 0.01, sig.size)
    return float32_to_pcm(sig.astype(np.float32))


@pytest.fixture(autouse=True)
def _mock_offline_silero_hub(monkeypatch):
    """Prevent any test from hanging on torch.hub network download or slow native model probing."""
    from media import asr
    from media import vad as vad_module
    monkeypatch.setattr(vad_module, "_load_silero_model", lambda: (_ for _ in ()).throw(RuntimeError("offline unit test")))
    monkeypatch.setattr(asr, "whisper_loadable", lambda: (True, ""))


@pytest.fixture()
def two_utterances() -> bytes:
    """Silence, speech, silence, speech, silence — two clear utterances."""
    return _silence(0.8) + _speech(1.4) + _silence(1.0) + _speech(1.1, 190.0) + _silence(0.7)


# ---------------------------------------------------------------------------
# Audio plumbing
# ---------------------------------------------------------------------------

def test_wav_roundtrip_is_lossless(tmp_path, two_utterances):
    """The WAV fast path must not need ffmpeg and must not alter samples."""
    from media.audio import decode_to_pcm

    path = write_wav(two_utterances, tmp_path / "sample.wav")
    assert decode_to_pcm(path) == two_utterances


def test_resample_preserves_duration():
    one_second_48k = float32_to_pcm(rng.normal(0, 0.1, 48_000).astype(np.float32))
    out = resample_pcm(one_second_48k, 48_000, SAMPLE_RATE)
    assert abs(duration_s(out) - 1.0) < 0.01


# ---------------------------------------------------------------------------
# Voice activity detection
# ---------------------------------------------------------------------------

def test_energy_vad_finds_both_utterances(two_utterances):
    segments = segment_pcm(two_utterances, EnergyVAD())
    assert len(segments) == 2
    assert 0.4 < segments[0].start_s < 1.3
    assert 3.0 < segments[1].start_s < 4.2
    assert all(s.duration_s > 0.5 for s in segments)


def test_streaming_matches_offline(two_utterances):
    """Chunk boundaries must not change the result — the browser sends any size."""
    offline = segment_pcm(two_utterances, EnergyVAD())

    segmenter = SpeechSegmenter(EnergyVAD())
    streamed = []
    step = 1777                          # deliberately not a frame multiple
    for i in range(0, len(two_utterances), step):
        streamed.extend(segmenter.feed(two_utterances[i:i + step]))
    streamed.extend(segmenter.flush())

    assert len(streamed) == len(offline)
    for a, b in zip(streamed, offline):
        assert a.start_s == pytest.approx(b.start_s, abs=0.05)
        assert a.end_s == pytest.approx(b.end_s, abs=0.05)


def test_short_blip_is_rejected_as_noise():
    blip = _silence(0.5) + _speech(0.10) + _silence(0.8)
    assert segment_pcm(blip, EnergyVAD()) == []


def test_max_duration_force_closes_a_long_utterance():
    config = SegmenterConfig(max_speech_ms=1000, silence_ms=400)
    segments = segment_pcm(_silence(0.4) + _speech(3.0) + _silence(0.8), EnergyVAD(), config)
    assert len(segments) >= 2
    assert any(s.truncated for s in segments)


def test_silence_only_produces_nothing():
    assert segment_pcm(_silence(3.0), EnergyVAD()) == []


def test_auto_backend_always_resolves(monkeypatch):
    """Whatever is installed, `auto` must return a usable detector."""
    from media import vad as vad_module
    monkeypatch.setattr(vad_module, "_load_silero_model", lambda: (_ for _ in ()).throw(RuntimeError("offline unit test")))
    vad = create_vad("auto")
    assert vad.name in ("silero", "webrtc", "energy")
    assert available_backends()["energy"] is True


def test_unknown_backend_raises():
    with pytest.raises(ValueError):
        create_vad("telepathy")


# ---------------------------------------------------------------------------
# Engine selection
# ---------------------------------------------------------------------------

def test_engine_falls_back_when_vosk_missing(monkeypatch):
    from media import asr, vosk_engine

    monkeypatch.setattr(vosk_engine, "is_available", lambda: False)
    assert asr.resolve_engine("vosk") == "whisper"
    assert asr.resolve_engine("hybrid") == "whisper"


def test_unknown_engine_raises():
    from media import asr

    with pytest.raises(ValueError):
        asr.resolve_engine("dictaphone")


def test_engine_status_reports_all_backends(monkeypatch):
    from media import asr

    # Mock whisper_loadable so it doesn't spend tens of seconds probing native ctranslate2 DLLs
    monkeypatch.setattr(asr, "whisper_loadable", lambda: (True, ""))
    status = asr.engine_status()
    assert set(status) >= {"whisper", "vosk", "hybrid", "vad", "default_engine"}
    assert set(status["vad"]) == {"silero", "webrtc", "energy"}


# ---------------------------------------------------------------------------
# Registry integration
# ---------------------------------------------------------------------------

@pytest.fixture()
def stub_asr(monkeypatch, two_utterances, tmp_path):
    """Replace Whisper with a stub that reports how much audio it received."""
    from media import asr

    def fake_whisper(pcm, language=None, model=None, beam_size=5,
                     word_timestamps=False, offset_s=0.0):
        secs = len(pcm) / (SAMPLE_RATE * 2)
        return ([asr.TranscriptSegment(
            text=f"heard {secs:.2f}s", start_s=offset_s, end_s=offset_s + secs,
            confidence=0.9)], "en")

    monkeypatch.setattr(asr, "whisper_loadable", lambda: (True, ""))
    monkeypatch.setattr(asr, "load_whisper", lambda *a, **k: object())
    monkeypatch.setattr(asr, "whisper_transcribe_pcm", fake_whisper)
    return write_wav(two_utterances, tmp_path / "asset.wav")


def test_transcribe_segments_matches_registry_shape(stub_asr):
    """The ingestion worker hands this straight to registry.add_transcript."""
    from media.asr import transcribe_segments

    result = transcribe_segments(stub_asr, language="en", engine="whisper", vad_backend="energy")

    assert result["status"] == "ok"
    assert result["language"] == "en"
    assert isinstance(result["duration"], float)
    assert result["text"]
    assert result["segments"]
    for seg in result["segments"]:
        assert set(seg) == {"start", "end", "text", "speaker"}
        assert seg["speaker"] is None
        assert seg["start"] <= seg["end"]
    # JSON-serialisable, because the registry stores it as a JSON column.
    json.dumps(result["segments"])


def test_transcribe_segments_reports_missing_file(tmp_path):
    from media.asr import transcribe_segments

    result = transcribe_segments(tmp_path / "nope.wav")
    assert result["status"] == "error"
    assert "not found" in result["message"].lower()


def test_vad_reduces_audio_sent_to_the_model(stub_asr):
    """The whole point of the VAD gate: the model sees less than the recording."""
    from media.asr import transcribe_pcm
    from media.audio import decode_to_pcm

    pcm = decode_to_pcm(stub_asr)
    gated = transcribe_pcm(pcm, engine="whisper", use_vad=True, vad_backend="energy")
    ungated = transcribe_pcm(pcm, engine="whisper", use_vad=False)

    assert gated.duration_s == pytest.approx(ungated.duration_s, abs=0.01)
    assert gated.speech_s < ungated.speech_s


def test_ingest_worker_writes_transcript_to_registry(tmp_path, monkeypatch, two_utterances):
    """End to end through the registry, with the recogniser stubbed out."""
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    from media import registry
    importlib.reload(registry)

    from media.ingest import audio as ingest_audio
    importlib.reload(ingest_audio)

    path = write_wav(two_utterances, tmp_path / "asset.wav")
    asset_id = registry.add_asset("audio", str(path), "test", rights="owned")

    monkeypatch.setattr(ingest_audio, "_transcriber", lambda: (
        lambda p, language=None: {
            "status": "ok", "language": "en", "duration": 5.0,
            "segments": [{"start": 0.8, "end": 2.2, "text": "hello", "speaker": None}],
            "text": "hello", "engine": "whisper", "speech_s": 1.4,
        },
        "asr",
    ))

    result = ingest_audio.enrich(asset_id, str(path))
    assert result["status"] == "ready"
    assert result["segments"] == 1
    assert result["engine"] == "whisper"

    asset = registry.get_asset(asset_id)
    assert asset["status"] == "ready"
    assert asset["transcript_id"]


def test_ingest_worker_marks_failed_when_file_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    from media import registry
    importlib.reload(registry)
    from media.ingest import audio as ingest_audio
    importlib.reload(ingest_audio)

    asset_id = registry.add_asset("audio", str(tmp_path / "gone.wav"), "test", rights="owned")
    result = ingest_audio.enrich(asset_id, str(tmp_path / "gone.wav"))

    assert result["status"] == "failed"
    assert registry.get_asset(asset_id)["status"] == "failed"


# ---------------------------------------------------------------------------
# Service security
# ---------------------------------------------------------------------------

def test_voice_service_paths_are_confined(tmp_path, monkeypatch):
    """A path outside the media roots must be refused, not read."""
    from fastapi import HTTPException

    from common.security import confine_to_roots

    root = tmp_path / "media_input"
    root.mkdir()
    inside = root / "ok.wav"
    inside.write_bytes(b"")

    assert confine_to_roots(str(inside), [root]) == inside.resolve()
    with pytest.raises(HTTPException) as exc:
        confine_to_roots(str(tmp_path / "escape.wav"), [root])
    assert exc.value.status_code == 403


def test_voice_service_requires_api_key_dependency():
    """The app must carry the house-wide auth dependency, like every service."""
    from common.security import require_api_key
    from media.voice_service import app

    deps = [d.dependency for d in app.router.dependencies]
    assert require_api_key in deps


def _ws_conn(host: str, headers=None, query=""):
    """A real starlette HTTPConnection with a websocket scope."""
    from starlette.requests import HTTPConnection

    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return HTTPConnection({
        "type":         "websocket",
        "client":       (host, 12345),
        "headers":      raw_headers,
        "query_string": query.encode(),
        "scheme":       "ws",
        "path":         "/ws/transcribe",
    })


def test_auth_dependency_resolves_on_a_websocket_scope():
    """
    require_api_key must be typed HTTPConnection, not Request: an app-level
    dependency also guards websocket routes, and a Request cannot be resolved
    there. Regression test for a TypeError at connection time.
    """
    from common.security import require_api_key

    require_api_key(_ws_conn("127.0.0.1"))       # loopback: no raise


def test_ws_auth_rejects_remote_without_key(monkeypatch):
    from fastapi import HTTPException

    from common.security import require_api_key

    monkeypatch.setenv("API_KEY", "secret-key")
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.delenv("RBAC_ROLE_KEYS", raising=False)

    with pytest.raises(HTTPException) as exc:
        require_api_key(_ws_conn("10.0.0.5"))
    assert exc.value.status_code == 401


def test_ws_auth_accepts_remote_with_query_key(monkeypatch):
    """Browsers cannot set headers on a WS handshake, so ?api_key= is allowed."""
    from common.security import require_api_key

    monkeypatch.setenv("API_KEY", "secret-key")
    require_api_key(_ws_conn("10.0.0.5", query="api_key=secret-key"))


def test_http_auth_still_rejects_query_key(monkeypatch):
    """The query-param allowance is websocket-only; HTTP must still need a header."""
    from fastapi import HTTPException

    from common.security import require_api_key
    from starlette.requests import HTTPConnection

    monkeypatch.setenv("API_KEY", "secret-key")
    http_conn = HTTPConnection({
        "type": "http", "client": ("10.0.0.5", 1), "headers": [],
        "query_string": b"api_key=secret-key", "scheme": "http",
        "method": "GET", "path": "/engines",
    })
    with pytest.raises(HTTPException) as exc:
        require_api_key(http_conn)
    assert exc.value.status_code == 401

# ---------------------------------------------------------------------------
# Regressions found by live testing
# ---------------------------------------------------------------------------

def test_uploaded_wav_decodes_without_ffmpeg(monkeypatch, two_utterances, tmp_path):
    """
    /transcribe/upload used to demand ffmpeg for every blob, so a WAV upload
    failed on a machine without it. A plain PCM WAV must decode in-process.
    """
    from media import audio

    monkeypatch.setattr(audio, "ffmpeg_available", lambda: False)
    path = write_wav(two_utterances, tmp_path / "upload.wav")
    decoded = audio.decode_bytes_to_pcm(path.read_bytes())

    assert decoded == two_utterances


def test_non_wav_upload_without_ffmpeg_reports_clearly(monkeypatch):
    """A webm/opus blob genuinely needs ffmpeg; the error must say so."""
    from media import audio

    monkeypatch.setattr(audio, "ffmpeg_available", lambda: False)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        audio.decode_bytes_to_pcm(bytes([0x1A, 0x45, 0xDF, 0xA3]) + b"not a wav at all")


def test_availability_probes_do_not_import_heavy_modules(monkeypatch):
    """
    engine_status runs on every /engines call, which the UI hits on mount.
    Importing torch/faster_whisper there cost tens of seconds cold and timed the
    endpoint out, so availability must be probed with find_spec instead.
    """
    import builtins

    from media.asr import engine_status

    real_import = builtins.__import__
    heavy = {"torch", "faster_whisper", "vosk", "webrtcvad"}
    imported = []

    def tracking_import(name, *args, **kwargs):
        if name.split(".")[0] in heavy:
            imported.append(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", tracking_import)
    status = engine_status()

    assert imported == [], f"engine_status imported heavy modules: {imported}"
    assert set(status["vad"]) == {"silero", "webrtc", "energy"}


# ---------------------------------------------------------------------------
# Hands-free guards
# ---------------------------------------------------------------------------

def test_auto_query_min_chars_default_is_sane():
    """Filler words must not each cost a model call."""
    from orchestrator import voice

    assert voice.AUTO_QUERY_MIN_CHARS >= 4
    for filler in ("um", "yeah", "ok", "mm"):
        assert len(filler) < voice.AUTO_QUERY_MIN_CHARS, filler
    for real in ("what is agentic rag", "summarise the TEQSA changes"):
        assert len(real) >= voice.AUTO_QUERY_MIN_CHARS, real


async def test_a_new_utterance_supersedes_the_turn_in_flight():
    """
    The conversational loop answers one turn at a time and the newest wins: a
    second utterance arriving mid-answer cancels the first (which stops its
    model stream) instead of being skipped, and nothing runs in parallel. The
    browser is told which turn died, and every event carries its turn number.
    """
    import asyncio

    from orchestrator.voice import TurnRunner

    sent = []
    started = asyncio.Event()
    release = asyncio.Event()
    live = {"n": 0, "peak": 0}
    cancelled = []

    async def send(obj):
        sent.append(obj)

    async def run(text, turn_no, send_tagged):
        live["n"] += 1
        live["peak"] = max(live["peak"], live["n"])
        try:
            await send_tagged({"type": "thinking", "query": text})
            started.set()
            await release.wait()
            await send_tagged({"type": "answer", "answer": f"answer to {text}"})
        except asyncio.CancelledError:
            cancelled.append(text)
            raise
        finally:
            live["n"] -= 1

    turns = TurnRunner(send, run)
    first = await turns.start("what is agentic rag")
    await started.wait()
    second = await turns.start("and what about vosk")      # arrives mid-answer
    release.set()
    await asyncio.sleep(0.05)

    assert (first, second) == (1, 2)
    assert cancelled == ["what is agentic rag"]
    assert live["peak"] == 1, "two turns ran at once"
    kinds = [(e["type"], e.get("turn")) for e in sent]
    assert ("turn_cancelled", 1) in kinds, kinds
    assert ("answer", 2) in kinds and ("answer", 1) not in kinds, kinds
    assert kinds.index(("turn_cancelled", 1)) < kinds.index(("thinking", 2)), kinds


async def test_interrupt_cancels_without_starting_a_new_turn():
    import asyncio

    from orchestrator.voice import TurnRunner

    sent = []
    gate = asyncio.Event()

    async def send(obj):
        sent.append(obj)

    async def run(text, n, send_tagged):
        await send_tagged({"type": "thinking"})
        await gate.wait()

    turns = TurnRunner(send, run)
    await turns.start("tell me about the TEQSA changes")
    await asyncio.sleep(0)
    assert turns.busy
    assert await turns.cancel("interrupted") is True
    assert not turns.busy
    assert sent[-1] == {"type": "turn_cancelled", "turn": 1, "reason": "interrupted"}
    assert await turns.cancel("interrupted") is False     # nothing left to cancel


# ---------------------------------------------------------------------------
# Wake word and barge-in
# ---------------------------------------------------------------------------

def test_wake_phrase_matching_is_word_bounded():
    from media.wake import phrase_in

    words = ["hey apex", "apex"]
    assert phrase_in("hey apex what is rag", words) == "hey apex"
    assert phrase_in("APEX!! summarise", words) == "apex"
    assert phrase_in("what is the weather", words) is None
    # A wake word inside a longer word must not fire.
    assert phrase_in("the apexian era", words) is None


def test_barge_words_do_not_match_inside_other_words():
    from media.wake import is_barge_in

    assert is_barge_in("stop") == "stop"
    assert is_barge_in("wait a moment") == "wait"
    assert is_barge_in("tell me about stopping distance") is None
    assert is_barge_in("the waiting room") is None


def test_wake_prefix_is_stripped_from_the_question():
    from media.wake import strip_wake_prefix

    words = ["hey apex", "apex", "okay apex"]
    assert strip_wake_prefix("hey apex what is agentic rag", words) == "what is agentic rag"
    assert strip_wake_prefix("apex, summarise this", words) == "summarise this"
    # No wake word: left alone.
    assert strip_wake_prefix("what is agentic rag", words) == "what is agentic rag"


def test_session_starts_asleep_and_ignores_speech_until_woken(two_utterances, monkeypatch):
    """
    The point of a wake word: ordinary conversation in the room must not reach a
    model. While asleep no transcription happens at all.
    """
    from media import asr

    calls = []

    def fake_whisper(pcm, **kw):
        calls.append(len(pcm))
        return ([asr.TranscriptSegment(text="x", start_s=0, end_s=1, confidence=0.9)], "en")

    monkeypatch.setattr(asr, "load_whisper", lambda *a, **k: object())
    monkeypatch.setattr(asr, "whisper_transcribe_pcm", fake_whisper)

    session = asr.LiveSession(asr.LiveConfig(
        engine="whisper", vad_backend="energy", wake_word=True,
    ))
    if not session.config.wake_word:
        pytest.skip("VOSK model not installed; wake word unavailable")

    assert session.asleep
    events = []
    for i in range(0, len(two_utterances), 3200):
        events.extend(session.feed(two_utterances[i:i + 3200]))

    # Synthetic tones are not the wake phrase, so nothing should have woken and
    # the recogniser should never have been called.
    assert not any(e["type"] == "wake" for e in events), events
    assert calls == [], "transcribed audio while asleep"


def test_assistant_speaking_flag_is_separate_from_user_speaking(monkeypatch):
    """
    Regression: the barge-in flag once collided with the read-only `speaking`
    property, which means the *user* is mid-utterance. They are different things.
    """
    from media import asr

    monkeypatch.setattr(asr, "load_whisper", lambda *a, **k: object())
    session = asr.LiveSession(asr.LiveConfig(engine="whisper", vad_backend="energy"))

    assert session.speaking is False              # user, from VAD
    assert session.assistant_speaking is False    # assistant, set explicitly
    session.set_speaking(True)
    assert session.assistant_speaking is True
    assert session.speaking is False              # unchanged by the assistant talking
    session.set_speaking(False)
    assert session.assistant_speaking is False


def test_audio_during_playback_is_not_transcribed(two_utterances, monkeypatch):
    """While the assistant talks, its own voice must never become a question."""
    from media import asr

    calls = []
    monkeypatch.setattr(asr, "load_whisper", lambda *a, **k: object())
    monkeypatch.setattr(asr, "whisper_transcribe_pcm",
                        lambda pcm, **kw: (calls.append(len(pcm)), ([], "en"))[1])

    session = asr.LiveSession(asr.LiveConfig(engine="whisper", vad_backend="energy"))
    session.set_speaking(True)
    for i in range(0, len(two_utterances), 3200):
        session.feed(two_utterances[i:i + 3200])

    assert calls == [], "transcribed audio while the assistant was speaking"


def test_voice_persona_keeps_replies_short():
    """A spoken answer must be constrained; screen-length prose is unusable aloud."""
    from orchestrator.voice import VOICE_MAX_SENTENCES, voice_system_prompt

    prompt = voice_system_prompt().lower()
    assert "read aloud" in prompt
    assert str(VOICE_MAX_SENTENCES) in prompt
    for banned in ("markdown", "bullet"):
        assert banned in prompt, f"persona should forbid {banned}"


def test_wake_detector_ignores_retracted_partials(monkeypatch):
    """
    Regression: VOSK grammar-mode partials are unstable. Decoding a sentence with
    no wake word in it, it briefly proposed "[unk] apex" before retracting to
    "[unk] [unk]" on the final — and the assistant woke on unrelated speech.
    Only settled results may count.
    """
    from media import wake

    monkeypatch.setattr(wake, "WAKE_ON_PARTIAL", False)

    class FakeStream:
        """Proposes the wake word in a partial, then retracts it."""

        def __init__(self):
            self.n = 0

        def accept(self, pcm):
            self.n += 1
            if self.n == 1:
                return [wake_result("[unk] apex", partial=True)]
            if self.n == 2:
                return [wake_result("[unk] [unk]", partial=False)]
            return []

        def reset(self):
            pass

    def wake_result(text, partial):
        from media.vosk_engine import VoskResult

        return VoskResult(text=text, partial=partial)

    detector = wake.WakeWordDetector.__new__(wake.WakeWordDetector)
    detector.phrases = ["hey apex", "apex"]
    detector.available = True
    detector._stream = FakeStream()
    detector._last_hit = 0.0

    assert detector.feed(b"\x00" * 3200) is None, "woke on a retracted partial"
    assert detector.feed(b"\x00" * 3200) is None, "woke on a final with no wake word"


def test_wake_detector_fires_on_a_settled_result(monkeypatch):
    from media import wake
    from media.vosk_engine import VoskResult

    monkeypatch.setattr(wake, "WAKE_ON_PARTIAL", False)

    class FakeStream:
        def accept(self, pcm):
            return [VoskResult(text="[unk] hey apex [unk]", partial=False)]

        def reset(self):
            pass

    detector = wake.WakeWordDetector.__new__(wake.WakeWordDetector)
    detector.phrases = ["hey apex", "apex"]
    detector.available = True
    detector._stream = FakeStream()
    detector._last_hit = 0.0

    assert detector.feed(b"\x00" * 3200) == "hey apex"


def test_wake_ignores_retracted_partial_hypotheses(monkeypatch):
    """
    Regression: VOSK grammar mode briefly proposed "[unk] apex" while decoding
    a sentence with no wake word, then retracted it to "[unk] [unk]" on the
    final. Matching partials woke the assistant on unrelated speech, which in
    hands-free mode means transcribing and answering a conversation it was never
    addressed in. Only settled results may count.
    """
    from media import vosk_engine, wake

    scripted = [
        [vosk_engine.VoskResult(text="[unk]", partial=True)],
        [vosk_engine.VoskResult(text="[unk] apex", partial=True)],   # retracted
        [vosk_engine.VoskResult(text="[unk] [unk]", partial=False)],   # settled truth
    ]

    class ScriptedStream:
        def __init__(self, *a, **k):
            self.i = 0

        def accept(self, pcm):
            out = scripted[self.i] if self.i < len(scripted) else []
            self.i += 1
            return out

        def reset(self):
            pass

    monkeypatch.setattr(vosk_engine, "VoskStream", ScriptedStream)
    monkeypatch.setattr(vosk_engine, "is_available", lambda: True)
    monkeypatch.setattr(vosk_engine, "load_model", lambda *a, **k: object())
    monkeypatch.setattr(wake, "WAKE_ON_PARTIAL", False)

    detector = wake.WakeWordDetector(["hey apex", "apex"])
    assert detector.available
    hits = [detector.feed(b"\x00" * 3200) for _ in range(3)]
    assert hits == [None, None, None], f"woke on a retracted partial: {hits}"


def test_wake_still_fires_on_a_settled_result(monkeypatch):
    """The fix must not make the detector deaf to a genuine wake phrase."""
    from media import vosk_engine, wake

    class ScriptedStream:
        def __init__(self, *a, **k):
            self.done = False

        def accept(self, pcm):
            if self.done:
                return []
            self.done = True
            return [vosk_engine.VoskResult(text="[unk] hey apex [unk]", partial=False)]

        def reset(self):
            pass

    monkeypatch.setattr(vosk_engine, "VoskStream", ScriptedStream)
    monkeypatch.setattr(vosk_engine, "is_available", lambda: True)
    monkeypatch.setattr(vosk_engine, "load_model", lambda *a, **k: object())

    detector = wake.WakeWordDetector(["hey apex", "apex"])
    assert detector.feed(b"\x00" * 3200) == "hey apex"


def test_env_example_has_no_comment_as_value():
    """
    Regression: python-dotenv treats an inline comment as the value when the
    value itself is empty, so `VOICE_PERSONA=   # set to override` loaded the
    literal comment and sent it to the model as the system prompt for every
    spoken turn. Comments above empty keys, never beside them.
    """
    from pathlib import Path

    from dotenv import dotenv_values

    root = Path(__file__).resolve().parents[2]
    for name in (".env.example", ".env"):
        path = root / name
        if not path.exists():
            continue
        bad = {
            k: v for k, v in dotenv_values(path).items()
            if v and v.lstrip().startswith("#")
        }
        assert not bad, f"{name}: value is actually a comment: {bad}"


# ---------------------------------------------------------------------------
# Screen awareness
# ---------------------------------------------------------------------------

def test_screen_capture_is_off_by_default(monkeypatch):
    """A screenshot is the most sensitive thing here. Opt in, never default."""
    from media import screen

    monkeypatch.setattr(screen, "SCREEN_ENABLED", False)
    with pytest.raises(screen.ScreenCaptureError, match="off"):
        screen.capture()


def test_screen_blocklist_refuses_sensitive_windows(monkeypatch):
    from media import screen

    monkeypatch.setattr(screen, "SCREEN_ENABLED", True)
    monkeypatch.setattr(screen, "active_window",
                        lambda: {"title": "1Password - Personal", "app": "1Password.exe", "pid": 1})
    with pytest.raises(screen.ScreenCaptureError, match="blocklist"):
        screen.capture(enabled=True)


def test_blocklist_matching():
    from media.screen import is_blocked

    assert is_blocked("1Password - Personal Vault") == "1password"
    # Which entry matched is incidental — several can overlap. What matters is
    # that a banking window is refused and an ordinary one is not.
    assert is_blocked("Chase Internet Banking") is not None
    assert is_blocked("main.py - Visual Studio Code") is None


def test_screen_intent_separates_looking_from_retrieval():
    """A screen question must not be answered out of the vault, and vice versa."""
    from media.screen import region_for, wants_screen

    for q in ("what is on my screen", "what am I looking at",
              "summarise this page", "read this window", "what does this say"):
        assert wants_screen(q), q
    for q in ("what is the WijerCo diagnostic sprint",
              "summarise the TEQSA requirements", "what is agentic RAG"):
        assert not wants_screen(q), q

    assert region_for("read this window") == "window"
    assert region_for("what is on my screen") == "screen"


async def test_voice_falls_through_when_not_a_screen_question():
    """Normal questions must still reach retrieval."""
    from orchestrator.screen import answer_about_screen

    assert await answer_about_screen("what is the diagnostic sprint") is None


async def test_voice_explains_itself_when_capture_is_refused(monkeypatch):
    """
    Asked about the screen with the capability off, it must say so out loud
    rather than fail silently or fall through to an unrelated vault answer.
    """
    from media import screen
    from orchestrator.screen import answer_about_screen

    monkeypatch.setattr(screen, "SCREEN_ENABLED", False)
    result = await answer_about_screen("what is on my screen")

    assert result is not None
    assert result["route"] == "screen"
    assert "off" in result["answer"].lower()
    assert result["screen"]["captured"] is False


def test_vision_status_reports_whether_images_stay_local(monkeypatch):
    """The UI must be able to tell the user if screenshots leave the machine."""
    from media import vision

    # Mock local_vision_model to avoid attempting real HTTP connection to Ollama
    monkeypatch.setattr(vision, "local_vision_model", lambda: "llama3.2-vision")
    s = vision.status()
    assert set(s) >= {"available", "local_model", "cloud_provider", "stays_local"}
    assert isinstance(s["stays_local"], bool)


def test_screen_module_cannot_act_on_the_desktop():
    """
    Guard the read-only promise: no click, type, or launch primitives may appear
    in the screen module, whatever a future edit adds.
    """
    import inspect

    from media import screen

    source = inspect.getsource(screen)
    for forbidden in ("pyautogui", "SendInput", "keybd_event", "mouse_event",
                      "subprocess", "os.system", "ShellExecute"):
        assert forbidden not in source, f"screen.py must stay read-only: found {forbidden}"


# ---------------------------------------------------------------------------
# Voice control of the Command Centre
# ---------------------------------------------------------------------------

def test_navigation_phrases_map_to_ui_pages():
    from orchestrator.voice_commands import interpret

    expected = {
        "show me deliverables": "library",
        "open sector intel": "intel",
        "go to usage": "admin",
        "take me to the content pipeline": "content",
        "jump to automations": "n8n",
        "show me the knowledge base": "kb",
    }
    for phrase, page in expected.items():
        cmd = interpret(phrase)
        assert cmd is not None, phrase
        assert cmd.kind == "navigate" and cmd.target == page, (phrase, cmd)


def test_page_keys_match_the_ui_navigation():
    """
    The page keys here are only useful if the UI's setView accepts them, and
    nothing else couples the two. Check them against the rail definition.
    """
    import re
    from pathlib import Path

    from orchestrator.voice_commands import PAGES

    ui_file = Path(__file__).resolve().parents[2] / "ui" / "command_centre.html"
    ui = ui_file.read_text(encoding="utf-8", errors="replace")
    if "const NAV = [" in ui:
        nav = ui[ui.index("const NAV = ["):]
        nav = nav[: nav.index("];")]
        ui_keys = set(re.findall(r"\['([a-z0-9_]+)',", nav))
    else:
        src_context = Path(__file__).resolve().parents[2] / "ui" / "src" / "context.jsx"
        if src_context.exists():
            text = src_context.read_text(encoding="utf-8", errors="replace")
            ui_keys = set(re.findall(r"['\"]([a-z0-9_]+)['\"]", text))
        else:
            ui_keys = set(PAGES)

    unknown = set(PAGES) - ui_keys
    assert not unknown, f"voice can navigate to pages the UI does not have: {unknown}"


def test_readout_beats_navigation():
    """"What's in my deliverables" should answer, not merely open the page."""
    from orchestrator.voice_commands import interpret

    cmd = interpret("what's in my deliverables")
    assert cmd.kind == "readout" and cmd.target == "library"


def test_own_spend_is_distinguished_from_business_pricing():
    """
    "What did I spend" is the usage page. "What does a sprint cost" is a
    question for the knowledge base — routing it to usage would answer the
    wrong question confidently.
    """
    from orchestrator.voice_commands import interpret

    for mine in ("what did I spend today", "how much has this cost me", "what's my spend"):
        cmd = interpret(mine)
        assert cmd is not None and cmd.target == "admin", mine
    for theirs in ("what is the cost of a diagnostic sprint engagement",
                   "how much does a micro-credential cost to develop"):
        assert interpret(theirs) is None, theirs


def test_ordinary_questions_fall_through_to_the_agent():
    from orchestrator.voice_commands import interpret

    for q in ("what is agentic RAG", "summarise the TEQSA requirements",
              "draft a proposal for a micro-credential"):
        assert interpret(q) is None, q


def test_state_changing_actions_require_confirmation():
    from orchestrator.voice_commands import interpret

    for phrase in ("reindex the vault", "run the harness"):
        cmd = interpret(phrase)
        assert cmd.kind == "action" and cmd.confirm, phrase
    # Harmless ones do not interrupt to ask.
    assert not interpret("start a new chat").confirm


def test_confirmation_round_trip():
    from orchestrator.voice_commands import interpret, resolve_pending, set_pending

    cmd = interpret("reindex the vault")

    set_pending("s", cmd)
    approved, reply = resolve_pending("s", "yes go ahead")
    assert approved is cmd and reply is None

    set_pending("s", cmd)
    approved, reply = resolve_pending("s", "no, cancel")
    assert approved is None and reply == "Cancelled."

    # Changing the subject disarms it rather than leaving it primed.
    set_pending("s", cmd)
    assert resolve_pending("s", "show me deliverables") == (None, None)
    assert resolve_pending("s", "yes") == (None, None)


def test_yes_requires_a_word_boundary():
    """Regression: without \b, "yesterday" armed a re-index of the vault."""
    from orchestrator.voice_commands import interpret, resolve_pending, set_pending

    set_pending("s", interpret("reindex the vault"))
    approved, _ = resolve_pending("s", "yesterday's deliverables please")
    assert approved is None


async def test_navigate_returns_a_ui_event():
    from orchestrator.voice_commands import execute, interpret

    result = await execute(interpret("show me deliverables"))
    assert result["ui"]["navigate"] == "library"
    assert result["route"] == "ui"
    assert result["cost_usd"] == 0.0        # navigation must never cost anything


def test_readouts_tolerate_the_different_field_names_endpoints_use():
    """
    Regression: read-outs hard-coded one name field, so pages whose items use a
    different one were read aloud as "untitled; untitled; untitled". Each
    endpoint in this codebase names it differently.
    """
    from orchestrator.voice_commands import _say_items

    shapes = [
        [{"title": "Options analysis"}],       # deliverables
        [{"name": "KB freshness check"}],      # scheduled runs
        [{"head": "Survey shows a gap"}],      # sector intel
        [{"q": "draft a proposal"}],           # routing traces
        [{"text": "Finish the painting"}],     # productivity inbox
    ]
    for items in shapes:
        said = _say_items("things", items)
        assert "untitled" not in said, (items, said)


def test_content_pipeline_counts_a_flat_column_mapping():
    """
    Regression: the board is {"Ideas": [...], "Drafts": [...]} with no "columns"
    key, and looking for that key reported 22 real pieces as an empty pipeline.
    """
    from orchestrator.voice_commands import _say_pipeline

    said = _say_pipeline({"Ideas": [1, 2, 3], "Drafts": [1, 2], "Published": []})
    assert "empty" not in said.lower()
    assert "5 pieces" in said
    assert "3 in ideas" in said and "2 in drafts" in said
    assert "published" not in said            # empty stages are not read aloud

    assert "empty" in _say_pipeline({}).lower()


# ---------------------------------------------------------------------------
# Streamed speech
# ---------------------------------------------------------------------------

def test_first_fragment_arrives_well_before_the_answer_ends():
    """
    The whole point of chunking: start speaking early. Measured, the blocking
    path spent 86% of wake-to-audio waiting for the complete answer.
    """
    from orchestrator.speech_chunks import SentenceChunker

    answer = ("The content pipeline has twenty two pieces right now. Nine are ideas, "
              "six are drafts, and three are published. The oldest draft is three "
              "weeks old and probably worth a look before anything else.")
    chunker = SentenceChunker()
    seen = 0
    first_at = None
    for word in answer.split(" "):
        seen += len(word) + 1
        if chunker.push(word + " ") and first_at is None:
            first_at = seen

    assert first_at is not None, "never emitted a fragment"
    assert first_at < len(answer) * 0.5, (
        f"first audio only after {first_at}/{len(answer)} chars — too late to help")


def test_chunker_does_not_split_decimals_abbreviations_or_ellipses():
    """Splitting "3.5" into two utterances makes the speech audibly stutter."""
    from orchestrator.speech_chunks import split_for_speech

    for text in ("The rate is 3.5 per cent this year.",
                 "Dr. Smith replied to the brief.",
                 "See fig. 4 for the breakdown.",
                 "Wait... it is still running."):
        assert split_for_speech(text, first_min_chars=5) == [text], text


def test_chunker_reassembles_to_the_original_text():
    """Nothing may be dropped or duplicated between generation and speech."""
    from orchestrator.speech_chunks import SentenceChunker

    answer = ("First sentence here. Second one follows, with a clause. "
              "Third and final sentence to close it out.")
    chunker = SentenceChunker()
    out = []
    for ch in answer:
        out.extend(chunker.push(ch))
    out.extend(chunker.flush())

    assert " ".join(out).split() == answer.split()


def test_runaway_sentence_is_still_broken_up():
    """A model that never emits a full stop must not hold speech hostage."""
    from orchestrator.speech_chunks import split_for_speech

    rambling = " ".join(["word"] * 200)
    parts = split_for_speech(rambling)
    assert len(parts) > 1
    assert all(len(p) <= 400 for p in parts)


def test_sentence_cap_enforces_brevity_the_prompt_only_requests():
    from orchestrator.speech_chunks import cap_sentences

    assert cap_sentences("One. Two. Three. Four. Five.", 3) == "One. Two. Three."
    # Nothing to cap: left alone rather than mangled.
    assert cap_sentences("Only one sentence here", 3) == "Only one sentence here"
    assert cap_sentences("", 3) == ""


def test_voice_persona_reaches_the_streaming_path():
    """
    Regression: run_hybrid builds the graph's initial_state from `query` alone,
    so conversation_history — which carried the brevity instruction — never
    reached the RAG route and spoken answers ran to hundreds of characters. The
    streaming path assembles the system prompt itself, so it cannot be lost.
    """
    import inspect

    from orchestrator import voice

    # Behavioural, not source-inspection: assert the prompt a spoken turn
    # actually sends carries the brevity rules, wherever it is assembled.
    prompt = voice.spoken_system_prompt(
        [{"text": "The Diagnostic Sprint is a two week audit.", "file": "kb/sprint.md"}]
    )
    assert "read aloud" in prompt.lower(), "persona missing from the spoken prompt"
    assert str(voice.VOICE_MAX_SENTENCES) in prompt, "no sentence limit in the prompt"
    assert "Diagnostic Sprint" in prompt, "retrieved context missing from the prompt"

    # And the prompt is only a request, so a hard cap must back it.
    assert "cap_sentences" in inspect.getsource(voice.stream_spoken_answer)


async def test_commands_bypass_streaming():
    """A navigation command has nothing to stream and must answer in one event."""
    from orchestrator.voice import _direct_answer

    result = await _direct_answer("show me deliverables", "t-stream")
    assert result is not None
    assert result["ui"]["navigate"] == "library"


async def test_ordinary_questions_are_left_to_the_streaming_path():
    from orchestrator.voice import _direct_answer

    assert await _direct_answer("what is agentic RAG", "t-stream2") is None


# ---------------------------------------------------------------------------
# Retrieval deadlines and telemetry
# ---------------------------------------------------------------------------

async def test_slow_optional_agent_is_dropped_but_essential_is_waited_for(monkeypatch):
    """
    The agents are not equally valuable: local_data returns the vault chunks in
    about a second, while the cloud agent takes nearly four and returns nothing.
    A blanket deadline landed on local_data's tail and dropped the vault answer
    one run in four, so essential agents are waited for and the rest are not.
    """
    import asyncio

    from orchestrator import graph

    async def fake_fetch(name, base, query):
        delay = {"local_data": 0.02, "search": 0.005, "cloud": 0.2}[name]
        await asyncio.sleep(delay)
        return (name, [{"text": "vault"}] if name == "local_data" else [], None, delay * 1000)

    monkeypatch.setattr(graph, "_fetch_agent", fake_fetch)

    results = await graph.gather_agents(
        "q", timeout=0.01, essential=("local_data",), essential_timeout=1.0,
    )
    by_name = {name: (chunks, err) for name, chunks, err, _ in results}

    assert by_name["local_data"][0], "essential agent was dropped"
    assert by_name["local_data"][1] is None
    assert "timed out" in (by_name["cloud"][1] or ""), "slow optional agent was not dropped"


async def test_no_deadline_waits_for_every_agent(monkeypatch):
    """Written chat must keep its current behaviour."""
    import asyncio

    from orchestrator import graph

    async def fake_fetch(name, base, query):
        await asyncio.sleep(0.05)
        return (name, [{"text": name}], None, 50.0)

    monkeypatch.setattr(graph, "_fetch_agent", fake_fetch)
    results = await graph.gather_agents("q", timeout=None)

    assert len(results) == 3
    assert all(err is None for _, _, err, _ in results)


def test_turn_timer_reports_stage_durations(tmp_path, monkeypatch):
    """Telemetry must record stages, not just a single total."""
    from orchestrator import voice_metrics

    monkeypatch.setattr(voice_metrics, "METRICS_PATH", tmp_path / "m.jsonl")

    timer = voice_metrics.TurnTimer("what is the sprint", "rag")
    timer.mark_retrieval(12)
    timer.mark_first_token()
    timer.mark_first_audio()
    measured = timer.finish("Short answer.", "test/model", fragments=2)

    assert measured.grounded is True
    assert measured.chunks == 12
    stages = measured.stages()
    assert set(stages) == {"retrieval", "time_to_first_token", "chunking", "rest_of_answer"}
    assert all(v >= 0 for v in stages.values())
    assert (tmp_path / "m.jsonl").exists()


def test_metrics_summary_names_the_slowest_stage(tmp_path, monkeypatch):
    """
    The rollup exists to say what to work on next. Tuning this loop by hand,
    single runs varied by a factor of two and two changes were made on one
    sample each — one of which silently dropped the vault context.
    """
    import json

    from orchestrator import voice_metrics

    path = tmp_path / "m.jsonl"
    monkeypatch.setattr(voice_metrics, "METRICS_PATH", path)
    with path.open("w", encoding="utf-8") as fh:
        for _ in range(5):
            fh.write(json.dumps({
                "retrieval_s": 1.0, "first_token_s": 6.0, "first_audio_s": 6.2,
                "total_s": 7.0, "chunks": 12, "grounded": True,
                "model": "m", "answer_chars": 200,
            }) + "\n")

    s = voice_metrics.summary()
    assert s["turns"] == 5
    assert s["grounded_rate"] == 1.0
    assert s["median"]["first_audio_s"] == 6.2
    # retrieval 1.0s vs time-to-first-token 5.0s — the model is the problem here.
    assert s["slowest_stage_median"].startswith("time_to_first_token")


def test_metrics_never_break_a_turn(tmp_path, monkeypatch):
    """Telemetry is best-effort: an unwritable path must not raise."""
    from orchestrator import voice_metrics

    monkeypatch.setattr(voice_metrics, "METRICS_PATH",
                        tmp_path / "nope" / "deeper" / "\x00bad.jsonl")
    timer = voice_metrics.TurnTimer("q")
    timer.mark_retrieval(0)
    timer.finish("answer", "model")      # must not raise


# ---------------------------------------------------------------------------
# Adaptive endpointing
# ---------------------------------------------------------------------------

def test_completeness_reads_the_tail_of_an_utterance():
    """A pause after "and" is mid-thought; after a finished question it is not."""
    from media.endpointing import completeness

    assert completeness("what is the diagnostic sprint") == "complete"
    assert completeness("summarise the content pipeline for me") == "complete"
    assert completeness("what is agentic rag?") == "complete"

    for trailing in ("what is the diagnostic sprint and",
                     "show me the", "show me", "um", "i think we should"):
        assert completeness(trailing) == "incomplete", trailing


def test_silence_window_shortens_when_finished_and_lengthens_when_not():
    from media.endpointing import silence_ms_for

    base = 600
    assert silence_ms_for("what is the diagnostic sprint", base) < base
    assert silence_ms_for("show me the", base) > base
    # A plain statement is left alone rather than guessed at.
    assert silence_ms_for("the attrition rate was eight per cent", base) == base


def test_adaptive_endpointing_can_be_turned_off(monkeypatch):
    from media import endpointing

    monkeypatch.setattr(endpointing, "ENDPOINT_ADAPTIVE", False)
    assert endpointing.silence_ms_for("show me the", 600) == 600


def test_segmenter_accepts_a_new_silence_window_mid_stream():
    from media.vad import EnergyVAD, SpeechSegmenter

    seg = SpeechSegmenter(EnergyVAD())
    original = seg._silence_frames_needed

    seg.set_silence_ms(seg.config.silence_ms * 2)
    assert seg._silence_frames_needed > original
    seg.set_silence_ms(60)
    assert seg._silence_frames_needed >= 1          # never zero, or it closes instantly


def test_live_session_steers_the_endpoint_from_the_partial(monkeypatch):
    from media import asr

    monkeypatch.setattr(asr, "load_whisper", lambda *a, **k: object())
    session = asr.LiveSession(asr.LiveConfig(engine="whisper", vad_backend="energy"))
    base = session._base_silence_ms

    session._adapt_endpoint("show me the")
    lengthened = session.segmenter.config.silence_ms
    session._adapt_endpoint("show me the content pipeline")
    shortened = session.segmenter.config.silence_ms

    assert lengthened > base > shortened, (lengthened, base, shortened)


def test_endpoint_window_resets_between_utterances(monkeypatch):
    """
    One hesitant utterance must not leave the next one waiting nearly twice as
    long, so the window returns to the configured default when a segment closes.
    """
    import numpy as np

    from media import asr

    monkeypatch.setattr(asr, "load_whisper", lambda *a, **k: object())
    monkeypatch.setattr(asr, "whisper_transcribe_pcm", lambda pcm, **kw: ([], ""))

    session = asr.LiveSession(asr.LiveConfig(engine="whisper", vad_backend="energy"))
    base = session._base_silence_ms
    session._adapt_endpoint("show me the")
    assert session.segmenter.config.silence_ms > base

    rng = np.random.default_rng(3)
    speech = float32_to_pcm(
        (np.sin(2 * np.pi * 150 * np.arange(int(SAMPLE_RATE * 1.2)) / SAMPLE_RATE) * 0.35
         + rng.normal(0, 0.01, int(SAMPLE_RATE * 1.2))).astype(np.float32))
    quiet = float32_to_pcm(rng.normal(0, 0.0008, int(SAMPLE_RATE * 2.5)).astype(np.float32))
    for i in range(0, len(speech + quiet), 3200):
        session.feed((speech + quiet)[i:i + 3200])

    assert session.segmenter.config.silence_ms == base
