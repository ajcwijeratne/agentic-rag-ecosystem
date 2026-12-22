"""Voice orchestrator package: prompts, streaming answers, live websocket turns, and routes."""

from .prompts import (
    load_writing_style,
    spoken_system_prompt,
    voice_system_prompt,
)
from .routes import (
    _local_available,
    _service_headers,
    _service_up,
    _transcribe_upload,
    _unavailable,
    router,
    voice_ask,
    voice_engines,
    voice_metrics,
    voice_transcribe,
)
from .streaming import (
    SPOKEN_CORRECTION,
    _direct_answer,
    _run_hybrid,
    _speakable,
    add_voice_turn,
    answer_document,
    memory_command,
    stream_spoken_answer,
)
from .ws_session import (
    TurnRunner,
    answer_utterance,
    voice_ws,
)

__all__ = [
    "SPOKEN_CORRECTION",
    "TurnRunner",
    "_direct_answer",
    "_local_available",
    "_run_hybrid",
    "_service_headers",
    "_service_up",
    "_speakable",
    "_transcribe_upload",
    "_unavailable",
    "add_voice_turn",
    "answer_document",
    "answer_utterance",
    "load_writing_style",
    "memory_command",
    "router",
    "spoken_system_prompt",
    "stream_spoken_answer",
    "voice_ask",
    "voice_engines",
    "voice_metrics",
    "voice_system_prompt",
    "voice_transcribe",
    "voice_ws",
]
