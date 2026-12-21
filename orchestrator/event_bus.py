"""Real-time multiplexed Server-Sent Events (SSE) event bus for the Orchestrator.

Provides a thread-safe and async-safe in-process pub/sub bus (`bus` / `publish()`)
backed by a bounded ring buffer (`maxlen=100`) for `Last-Event-ID` reconnect replay,
plus FastAPI endpoints (`GET /events/stream` and `GET /events/recent`) protected by
operator RBAC.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from collections import deque
from collections.abc import AsyncGenerator, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from common.rbac import require_role

logger = logging.getLogger(__name__)

DEFAULT_MAXLEN = 100
DEFAULT_QUEUE_MAXSIZE = 64
KEEPALIVE_S: float = float(os.getenv("EVENT_BUS_KEEPALIVE_S", "25"))

router = APIRouter(tags=["events"])


def parse_topics(topics: str | Iterable[str] | None) -> frozenset[str]:
    """Normalize a comma-separated string or iterable of topics into a frozenset.

    An empty frozenset matches all topics.
    """
    if not topics:
        return frozenset()
    if isinstance(topics, str):
        parts = topics.split(",")
    else:
        parts = []
        for item in topics:
            parts.extend(str(item).split(","))
    return frozenset(p.strip() for p in parts if p and p.strip())


def format_sse(event: dict[str, Any]) -> str:
    """Format an event envelope as an SSE wire frame."""
    payload = json.dumps(event, ensure_ascii=False, default=str)
    return f"id: {event['id']}\nevent: {event['topic']}\ndata: {payload}\n\n"


def _deliver_on_loop(queue: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
    """Enqueue an event on its subscriber's event loop, dropping oldest if full."""
    try:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        queue.put_nowait(event)
    except Exception:  # noqa: BLE001 - slow/closed consumer never raises
        pass


@dataclass(frozen=True)
class Subscription:
    """Handle for an active async subscriber queue registered on an EventBus."""

    id: int
    bus: EventBus
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]]
    topics: frozenset[str]

    def close(self) -> None:
        self.bus.unsubscribe(self.id)

    def __enter__(self) -> asyncio.Queue[dict[str, Any]]:
        return self.queue

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    async def __aenter__(self) -> asyncio.Queue[dict[str, Any]]:
        return self.queue

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class EventBus:
    """Thread-safe + async-safe event bus with bounded ring buffer replay."""

    def __init__(
        self,
        maxlen: int = DEFAULT_MAXLEN,
        queue_maxsize: int = DEFAULT_QUEUE_MAXSIZE,
    ) -> None:
        self._maxlen = max(1, int(maxlen))
        self._queue_maxsize = max(1, int(queue_maxsize))
        self._lock = threading.Lock()
        self._buffer: deque[dict[str, Any]] = deque(maxlen=self._maxlen)
        self._latest_id: int = 0
        self._next_sub_id: int = 0
        self._subscribers: dict[int, Subscription] = {}

    @property
    def latest_id(self) -> int:
        with self._lock:
            return self._latest_id

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def reset(self) -> None:
        """Clear ring buffer, monotonic ID counter, and active subscribers (for tests)."""
        with self._lock:
            self._buffer.clear()
            self._latest_id = 0
            self._next_sub_id = 0
            self._subscribers.clear()

    def publish(self, topic: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Publish an event to the ring buffer and all matching async subscribers.

        Safe to call from synchronous threads or async coroutines. Never blocks
        on slow consumers and never raises delivery errors into the caller.
        """
        clean_topic = str(topic or "message").strip().replace("\r", "").replace("\n", "") or "message"
        if isinstance(data, Mapping):
            payload: dict[str, Any] = dict(data)
        elif data is None:
            payload = {}
        else:
            payload = {"value": data}

        ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with self._lock:
            self._latest_id += 1
            event: dict[str, Any] = {
                "id": self._latest_id,
                "topic": clean_topic,
                "ts": ts,
                "data": payload,
            }
            self._buffer.append(event)
            targets = [
                (sub.id, sub.loop, sub.queue)
                for sub in self._subscribers.values()
                if not sub.topics or clean_topic in sub.topics
            ]

        dead_ids: list[int] = []
        for sub_id, loop, queue in targets:
            try:
                if loop.is_closed():
                    dead_ids.append(sub_id)
                    continue
                loop.call_soon_threadsafe(_deliver_on_loop, queue, event)
            except RuntimeError:
                dead_ids.append(sub_id)
            except Exception as exc:  # noqa: BLE001 - never raise into publisher
                logger.debug("event_bus delivery failed for subscriber %s: %s", sub_id, exc)

        if dead_ids:
            with self._lock:
                for sub_id in dead_ids:
                    self._subscribers.pop(sub_id, None)

        return event

    def subscribe(
        self,
        topics: str | Iterable[str] | None = "",
        *,
        loop: asyncio.AbstractEventLoop | None = None,
        maxsize: int | None = None,
    ) -> Subscription:
        """Register an async subscriber on the running (or given) event loop."""
        sub, _, _ = self._subscribe_with_replay(
            topics=topics,
            replay_from=None,
            loop=loop,
            maxsize=maxsize,
        )
        return sub

    def _subscribe_with_replay(
        self,
        topics: str | Iterable[str] | None = "",
        *,
        replay_from: int | None = None,
        loop: asyncio.AbstractEventLoop | None = None,
        maxsize: int | None = None,
    ) -> tuple[Subscription, list[dict[str, Any]], int]:
        """Atomically snapshot missed events (`id > replay_from`) and subscribe."""
        active_loop = loop or asyncio.get_running_loop()
        q_size = max(1, int(maxsize)) if maxsize is not None else self._queue_maxsize
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=q_size)
        topic_set = parse_topics(topics)

        with self._lock:
            current_latest = self._latest_id
            if replay_from is not None:
                floor = max(0, int(replay_from))
                replayed = [
                    ev
                    for ev in self._buffer
                    if ev["id"] > floor and (not topic_set or ev["topic"] in topic_set)
                ]
            else:
                replayed = []

            self._next_sub_id += 1
            sub = Subscription(
                id=self._next_sub_id,
                bus=self,
                loop=active_loop,
                queue=queue,
                topics=topic_set,
            )
            self._subscribers[sub.id] = sub

        return sub, replayed, current_latest

    def unsubscribe(self, target: Subscription | int | asyncio.Queue[dict[str, Any]]) -> None:
        """Remove an active subscriber by Subscription, integer ID, or Queue."""
        with self._lock:
            if isinstance(target, Subscription):
                self._subscribers.pop(target.id, None)
            elif isinstance(target, int):
                self._subscribers.pop(target, None)
            else:
                to_remove = [sid for sid, sub in self._subscribers.items() if sub.queue is target]
                for sid in to_remove:
                    self._subscribers.pop(sid, None)

    def replay(
        self,
        since: int = 0,
        topics: str | Iterable[str] | None = "",
    ) -> list[dict[str, Any]]:
        """Return buffered events with `id > since` matching `topics` in order."""
        topic_set = parse_topics(topics)
        floor = max(0, int(since))
        with self._lock:
            return [
                ev
                for ev in self._buffer
                if ev["id"] > floor and (not topic_set or ev["topic"] in topic_set)
            ]

    def recent_snapshot(
        self,
        limit: int = 30,
        topics: str | Iterable[str] | None = "",
    ) -> tuple[int, list[dict[str, Any]]]:
        """Atomically return `(latest_id, items)` for the last `limit` matching events."""
        topic_set = parse_topics(topics)
        capped = max(0, min(int(limit), 500))
        with self._lock:
            latest = self._latest_id
            if capped == 0:
                return latest, []
            matching = [
                ev for ev in self._buffer if not topic_set or ev["topic"] in topic_set
            ]
            return latest, matching[-capped:]


bus = EventBus(maxlen=DEFAULT_MAXLEN, queue_maxsize=DEFAULT_QUEUE_MAXSIZE)


def publish(topic: str, data: dict[str, Any]) -> dict[str, Any]:
    """Publish an event onto the module-singleton `bus`."""
    return bus.publish(topic, data)


def _resolve_replay_from(request: Request, since: int) -> int | None:
    """Resolve `last_id` from `Last-Event-ID` header and/or `since` query param.

    Returns `None` on a fresh connection when neither `Last-Event-ID` nor `since`
    was supplied, so initial connects stream live events without dumping old history.
    """
    replay_from: int | None = None
    raw_header = request.headers.get("last-event-id", "").strip()
    if raw_header:
        try:
            replay_from = max(0, int(raw_header))
        except ValueError:
            pass

    if "since" in request.query_params or since > 0:
        since_val = max(0, int(since))
        replay_from = since_val if replay_from is None else max(replay_from, since_val)

    return replay_from


@router.get("/events/recent", dependencies=[Depends(require_role("operator"))])
def get_recent_events(limit: int = 30, topics: str = "") -> dict[str, Any]:
    """Return recent buffered events matching optional comma-separated `topics`."""
    latest_id, items = bus.recent_snapshot(limit=limit, topics=topics)
    return {"ok": True, "latest_id": latest_id, "items": items}


@router.get("/events/stream", dependencies=[Depends(require_role("operator"))])
async def stream_events(
    request: Request,
    topics: str = "",
    since: int = 0,
    max_events: int = Query(default=0, ge=0, include_in_schema=False),
) -> StreamingResponse:
    """Multiplexed Server-Sent Events stream with `Last-Event-ID` replay and keepalives."""
    replay_from = _resolve_replay_from(request, since)
    loop = asyncio.get_running_loop()
    sub, replayed, snapshot_latest = bus._subscribe_with_replay(
        topics=topics,
        replay_from=replay_from,
        loop=loop,
    )

    async def _gen() -> AsyncGenerator[str, None]:
        sent = 0
        last_sent_id = replay_from if replay_from is not None else snapshot_latest
        try:
            yield ": connected\n\n"
            for ev in replayed:
                if ev["id"] <= last_sent_id:
                    continue
                last_sent_id = ev["id"]
                yield format_sse(ev)
                sent += 1
                if max_events > 0 and sent >= max_events:
                    return

            while True:
                if await request.is_disconnected():
                    break
                timeout = max(0.01, float(KEEPALIVE_S))
                try:
                    ev = await asyncio.wait_for(sub.queue.get(), timeout=timeout)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if ev["id"] <= last_sent_id:
                    continue
                last_sent_id = ev["id"]
                yield format_sse(ev)
                sent += 1
                if max_events > 0 and sent >= max_events:
                    return
        finally:
            sub.close()

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
