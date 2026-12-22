"""FastAPI HTTP and WebSocket endpoints for /voice/* plus service/in-process ASR dispatch."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from common.rbac import require_role

from .prompts import _facade
from .ws_session import voice_ws

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["voice"])


def _service_headers() -> dict:
    """Forward our API key so a non-loopback voice service still answers."""
    key = os.getenv("API_KEY", "").strip()
    return {"X-API-Key": key} if key else {}


async def _service_up() -> bool:
    v = _facade()
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{v.VOICE_SERVICE_URL}/health", headers=v._service_headers())
            return r.status_code == 200
    except Exception as exc:
        logger.debug("voice service health check failed: %s", exc)
        return False


def _local_available() -> bool:
    """True when the media package can run recognition in this process."""
    if not _facade().VOICE_ALLOW_LOCAL:
        return False
    try:
        from media import asr  # noqa: F401

        return True
    except Exception as exc:
        logger.debug("local media.asr availability check failed: %s", exc)
        return False


def _unavailable() -> HTTPException:
    v = _facade()
    return HTTPException(
        status_code=503,
        detail=(
            f"Voice service unreachable at {v.VOICE_SERVICE_URL} and the local media "
            "package could not be loaded. Start it with "
            "`python -m media.voice_service --serve`."
        ),
    )


async def _transcribe_upload(
    filename: str,
    data: bytes,
    engine: str,
    language: str,
    vad_backend: str,
    use_vad: bool,
) -> dict:
    """Transcribe uploaded bytes via the service, falling back to in-process."""
    v = _facade()
    if await v._service_up():
        async with httpx.AsyncClient(timeout=v.VOICE_TIMEOUT) as client:
            response = await client.post(
                f"{v.VOICE_SERVICE_URL}/transcribe/upload",
                headers=v._service_headers(),
                files={"file": (filename, data, "application/octet-stream")},
                data={
                    "engine": engine,
                    "language": language,
                    "use_vad": str(use_vad).lower(),
                    "vad_backend": vad_backend,
                    "write_file": "false",
                },
            )
        if response.status_code >= 400:
            raise HTTPException(status_code=response.status_code, detail=response.text[:500])
        return response.json()

    if not v._local_available():
        raise v._unavailable()

    from media.asr import transcribe_pcm
    from media.audio import decode_bytes_to_pcm

    try:
        pcm = await asyncio.to_thread(decode_bytes_to_pcm, data)
        transcript = await asyncio.to_thread(
            transcribe_pcm, pcm, engine, language or None, use_vad, vad_backend
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"status": "ok", "filename": filename, **transcript.to_dict()}


@router.get("/engines")
async def voice_engines() -> dict:
    """What the voice stack can run — the UI greys out modes that are missing."""
    v = _facade()
    if await v._service_up():
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(f"{v.VOICE_SERVICE_URL}/engines", headers=v._service_headers())
            return {"mode": "proxy", "service": v.VOICE_SERVICE_URL, **r.json()}

    if v._local_available():
        from media.asr import engine_status

        return {"mode": "in-process", "service": None, **engine_status()}

    return {
        "mode": "unavailable",
        "service": v.VOICE_SERVICE_URL,
        "available": False,
        "detail": "Voice service is not running and media dependencies are missing.",
    }


@router.get("/metrics")
async def voice_metrics(last: int = 200) -> dict:
    """What spoken turns actually cost, as medians over recent turns."""
    from ..voice_metrics import summary

    return summary(last=last)


@router.post("/transcribe")
async def voice_transcribe(
    file: UploadFile = File(...),
    engine: str = Form(os.getenv("ASR_ENGINE", "whisper")),
    language: str = Form(""),
    vad_backend: str = Form("auto"),
    use_vad: bool = Form(True),
):
    """Upload a recording, get the text back. No agent involvement."""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="Empty audio upload")
    return await _facade()._transcribe_upload(
        file.filename or "recording.webm", data, engine, language, vad_backend, use_vad
    )


@router.post("/ask", dependencies=[Depends(require_role("operator"))])
async def voice_ask(
    file: UploadFile = File(...),
    engine: str = Form(os.getenv("ASR_ENGINE", "whisper")),
    language: str = Form(""),
    vad_backend: str = Form("auto"),
    session_id: str = Form(""),
    force_route: str = Form(""),
):
    """The whole loop in one call: audio in, routed answer out."""
    v = _facade()
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="Empty audio upload")

    session_id = session_id or str(uuid.uuid4())
    transcript = await v._transcribe_upload(
        file.filename or "recording.webm", data, engine, language, vad_backend, True
    )

    text = (transcript.get("text") or "").strip()
    if not text:
        return {
            "session_id": session_id,
            "transcript": transcript,
            "answer": "",
            "route": None,
            "error": "No speech detected in the recording.",
        }

    answer = await v._run_hybrid(text, session_id, force_route or None)
    return {"session_id": session_id, "transcript": transcript, **answer}


router.websocket("/ws")(voice_ws)
