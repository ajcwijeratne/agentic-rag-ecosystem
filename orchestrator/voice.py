"""Voice endpoints facade for the orchestrator.

Domain logic lives under `orchestrator.voice_pkg`:
  - `prompts.py`: persona framing, writing-style loading, and lean spoken system prompts
  - `streaming.py`: spoken memory commands, direct UI/screen routing, claim filtering, streaming answers
  - `ws_session.py`: `TurnRunner` cancellation controller, `answer_utterance`, and `/voice/ws` relay
  - `routes.py`: FastAPI `/voice/*` HTTP endpoints and proxy/in-process ASR dispatch

This module preserves all public, Constitution-enforced, and test-monkeypatched symbols.
"""

from __future__ import annotations

import os

from .voice_pkg.prompts import (
    load_writing_style as _load_writing_style,
    spoken_system_prompt,
    voice_system_prompt as _voice_system_prompt,
)
from .voice_pkg.routes import (
    _local_available,
    _service_headers,
    _service_up,
    _transcribe_upload,
    _unavailable,
    router as _router,
    voice_ask,
    voice_engines as _voice_engines,
    voice_metrics,
    voice_transcribe,
)
from .voice_pkg.streaming import (
    SPOKEN_CORRECTION as _SPOKEN_CORRECTION,
    _direct_answer,
    _run_hybrid,
    _speakable as _pkg_speakable,
    add_voice_turn as _add_voice_turn,
    answer_document as _answer_document,
    memory_command as _memory_command,
    stream_spoken_answer as _stream_spoken_answer,
)
from .voice_pkg.ws_session import (
    TurnRunner as _TurnRunner,
    answer_utterance as _answer_utterance,
    voice_ws,
)

# Refresh env-backed settings when importlib.reload(voice) runs in tests.
VOICE_SERVICE_URL: str = os.getenv("VOICE_SERVICE_URL", "http://localhost:8009")
VOICE_ENGINE: str = os.getenv("ASR_ENGINE", "whisper")
VOICE_TIMEOUT: float = float(os.getenv("VOICE_TIMEOUT_S", "300"))
VOICE_ALLOW_LOCAL: bool = os.getenv("VOICE_ALLOW_LOCAL", "true").lower() in ("1", "true", "yes")
AUTO_QUERY_MIN_CHARS: int = int(os.getenv("VOICE_AUTO_QUERY_MIN_CHARS", "8"))
VOICE_ASSISTANT_NAME: str = os.getenv("VOICE_ASSISTANT_NAME", "Apex")
VOICE_MAX_SENTENCES: int = int(os.getenv("VOICE_MAX_SENTENCES", "3"))
VOICE_MODEL_KEY: str = os.getenv("VOICE_MODEL_KEY", "anthropic/claude-sonnet-4-6").strip()
VOICE_CONTEXT_CHUNKS: int = int(os.getenv("VOICE_CONTEXT_CHUNKS", "4"))
VOICE_LEAN_PROMPT: bool = os.getenv("VOICE_LEAN_PROMPT", "true").lower() in ("1", "true", "yes")
VOICE_RETRIEVAL_TIMEOUT_S: float = float(os.getenv("VOICE_RETRIEVAL_TIMEOUT_S", "1.0"))
VOICE_ESSENTIAL_AGENTS: tuple = tuple(
    a.strip() for a in os.getenv("VOICE_ESSENTIAL_AGENTS", "local_data").split(",") if a.strip()
)
VOICE_ESSENTIAL_TIMEOUT_S: float = float(os.getenv("VOICE_ESSENTIAL_TIMEOUT_S", "15.0"))

_ws_url = VOICE_SERVICE_URL.replace("https://", "wss://").replace("http://", "ws://")
VOICE_WS_URL: str = f"{_ws_url.rstrip('/')}/ws/transcribe"

# Top-level bindings preserved for AST inspection by constitution/rules.yaml and test monkeypatching.
router = _router
SPOKEN_CORRECTION = _SPOKEN_CORRECTION
TurnRunner = _TurnRunner
load_writing_style = _load_writing_style
voice_system_prompt = _voice_system_prompt
memory_command = _memory_command
_speakable = _pkg_speakable
stream_spoken_answer = _stream_spoken_answer
answer_document = _answer_document
add_voice_turn = _add_voice_turn
answer_utterance = _answer_utterance
voice_engines = _voice_engines
