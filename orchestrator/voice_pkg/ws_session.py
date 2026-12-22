"""TurnRunner concurrency controller and live /voice/ws websocket relay."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from typing import Any

from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from .prompts import _facade

logger = logging.getLogger(__name__)


class TurnRunner:
    """One spoken turn at a time, and the newest wins."""

    def __init__(self, send, run):
        self._send = send
        self._run = run
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self.n = 0

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    async def cancel(self, reason: str = "interrupted") -> bool:
        """Stop the turn in flight, if any, and tell the browser which one died."""
        task = self._task
        if task is None or task.done():
            return False
        task.cancel()
        await asyncio.wait({task})
        try:
            await self._send({"type": "turn_cancelled", "turn": self.n, "reason": reason})
        except Exception as exc:  # noqa: BLE001 — the socket may already be gone
            logger.debug("TurnRunner cancel send failed: %s", exc)
        return True

    async def start(self, text: str) -> int:
        """Cancel whatever is running and answer `text` as a new turn."""
        async with self._lock:
            await self.cancel("superseded")
            self.n += 1
            n = self.n

            async def tagged(event: dict) -> None:
                await self._send({**event, "turn": n})

            self._task = asyncio.create_task(self._run(text, n, tagged))
            return n


async def answer_utterance(
    text: str,
    turn_no: int,
    send,
    *,
    session_id: str = "",
    force_route: str | None = None,
    send_untagged=None,
    doc_followers: set | None = None,
) -> None:
    """Run one spoken utterance through the pipeline, as turn `turn_no`."""
    from .. import guard

    v = _facade()
    untagged = send_untagged if send_untagged is not None else send
    followers = doc_followers if doc_followers is not None else set()
    with guard.scope(f"voice:turn:{turn_no}"):
        try:
            await send({"type": "thinking", "query": text, "session_id": session_id})

            direct = await v._direct_answer(text, session_id, force_route)
            if direct is not None:
                await send({"type": "answer", "session_id": session_id, **direct})
                return

            if await v.answer_document(text, session_id, send, untagged, followers):
                return

            async for event in v.stream_spoken_answer(text, session_id, force_route):
                await send({"session_id": session_id, **event})
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — keep the socket alive
            await send({"type": "error", "message": f"Query failed: {exc}"})


async def voice_ws(client: WebSocket):
    """Proxy the browser mic stream to the voice service and relay events back."""
    v = _facade()
    await client.accept()

    try:
        import websockets
    except ImportError:
        await client.send_json(
            {"type": "error", "message": "The `websockets` package is required for /voice/ws"}
        )
        await client.close()
        return

    try:
        first = await client.receive_text()
        config: dict[str, Any] = json.loads(first)
    except (WebSocketDisconnect, json.JSONDecodeError) as exc:
        logger.debug("voice_ws initial config frame failed: %s", exc)
        await client.close()
        return

    auto_query = bool(config.pop("auto_query", False))
    session_id = str(config.pop("session_id", "") or uuid.uuid4())
    force_route = config.pop("force_route", None)
    auto_query_min_chars = int(config.pop("auto_query_min_chars", v.AUTO_QUERY_MIN_CHARS))
    wake_word = bool(config.get("wake_word", False))
    wake_phrases = list(config.get("wake_phrases") or [])

    key = os.getenv("API_KEY", "").strip()
    upstream_url = f"{v.VOICE_WS_URL}?api_key={key}" if key else v.VOICE_WS_URL

    try:
        upstream = await websockets.connect(upstream_url, max_size=None)
    except Exception as exc:
        await client.send_json(
            {"type": "error", "message": f"Voice service unreachable at {v.VOICE_WS_URL}: {exc}"}
        )
        await client.close()
        return

    send_lock = asyncio.Lock()
    doc_followers: set = set()

    async def send_json(obj: dict) -> None:
        async with send_lock:
            await client.send_json(obj)

    async def send_text(raw: str) -> None:
        async with send_lock:
            await client.send_text(raw)

    async def _run_turn(text: str, turn_no: int, send) -> None:
        await v.answer_utterance(
            text,
            turn_no,
            send,
            session_id=session_id,
            force_route=force_route,
            send_untagged=send_json,
            doc_followers=doc_followers,
        )

    turns = v.TurnRunner(send_json, _run_turn)

    async def pump_up() -> None:
        """Browser -> voice service, intercepting the commands we handle here."""
        while True:
            message = await client.receive()

            text_frame = message.get("text")
            if text_frame:
                try:
                    parsed = json.loads(text_frame)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict) and parsed.get("type") == "ask":
                    asked = (parsed.get("text") or "").strip()
                    if asked:
                        asyncio.create_task(turns.start(asked))
                    continue
                if isinstance(parsed, dict) and parsed.get("type") == "interrupt":
                    asyncio.create_task(turns.cancel("interrupted"))
                    continue
                if isinstance(parsed, dict) and parsed.get("type") == "doc_stop":
                    from ..outputs import stop as stop_document

                    try:
                        stop_document(str(parsed.get("id") or ""))
                    except HTTPException as exc:
                        logger.debug("voice_ws doc_stop ignored: %s", exc)
                    continue
            if message.get("type") == "websocket.disconnect":
                await upstream.close()
                return
            if message.get("bytes") is not None:
                await upstream.send(message["bytes"])
            elif message.get("text") is not None:
                await upstream.send(message["text"])

    async def pump_down() -> None:
        """Voice service -> browser."""
        async for raw in upstream:
            if isinstance(raw, bytes):
                continue
            await send_text(raw)

            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue

            if event.get("type") == "barge_in":
                await turns.cancel("barge_in")
                continue

            if not auto_query or event.get("type") != "final":
                continue

            text = (event.get("text") or "").strip()
            if wake_word and text:
                from media.wake import strip_wake_prefix

                text = strip_wake_prefix(text, wake_phrases) or text

            if len(text) < auto_query_min_chars:
                await send_json({
                    "type": "skipped",
                    "reason": "too_short",
                    "text": text,
                    "detail": f"Under {auto_query_min_chars} characters; treated as noise.",
                })
                continue

            await turns.start(text)

    try:
        await send_json({"type": "connected", "session_id": session_id, "auto_query": auto_query})
        await upstream.send(json.dumps(config))

        up = asyncio.create_task(pump_up())
        down = asyncio.create_task(pump_down())
        done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc and not isinstance(exc, WebSocketDisconnect):
                raise exc

    except WebSocketDisconnect as exc:
        logger.debug("voice_ws disconnected: %s", exc)
    except Exception as exc:  # noqa: BLE001
        try:
            await client.send_json({"type": "error", "message": str(exc)})
        except Exception as send_exc:
            logger.debug("voice_ws error send failed: %s", send_exc)
    finally:
        try:
            await turns.cancel("closed")
        except Exception as exc:
            logger.debug("voice_ws turns.cancel on close failed: %s", exc)
        for task in list(doc_followers):
            task.cancel()
        try:
            await upstream.close()
        except Exception as exc:
            logger.debug("voice_ws upstream.close failed: %s", exc)
        try:
            await client.close()
        except Exception as exc:
            logger.debug("voice_ws client.close failed: %s", exc)
