"""Unit tests for the real-time multiplexed SSE event bus (`orchestrator/event_bus.py`)
and publisher hooks in `orchestrator/governance.py` and `orchestrator/guard.py`.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import threading
import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common import rbac
from orchestrator import event_bus, guard


@pytest.fixture(autouse=True)
def _reset_event_bus():
    """Ensure every test starts and ends with an isolated singleton event bus."""
    event_bus.bus.reset()
    yield
    event_bus.bus.reset()


@pytest.fixture()
def rbac_app(tmp_path, monkeypatch) -> FastAPI:
    monkeypatch.setenv("LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("API_KEY", "operator-secret-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-secret-key")
    monkeypatch.setenv(
        "RBAC_ROLE_KEYS",
        json.dumps(
            {
                "viewer": "viewer-secret-key",
                "operator": "operator-secret-key",
                "admin": "admin-secret-key",
            }
        ),
    )
    importlib.reload(rbac)
    app = FastAPI()
    app.include_router(event_bus.router)
    return app


@pytest.fixture()
def media_governance(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    from media import registry
    from orchestrator import governance

    importlib.reload(registry)
    importlib.reload(governance)
    return governance


def _parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    """Parse raw SSE stream text into comments and structured event frames."""
    frames: list[dict[str, Any]] = []
    for block in raw_text.split("\n\n"):
        if not block.strip():
            continue
        if block.startswith(":"):
            frames.append({"comment": block[1:].strip()})
            continue
        frame: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("id:"):
                frame["id"] = int(line[3:].strip())
            elif line.startswith("event:"):
                frame["event"] = line[6:].strip()
            elif line.startswith("data:"):
                frame["data"] = json.loads(line[5:].strip())
        if frame:
            frames.append(frame)
    return frames


# ---------------------------------------------------------------------------
# Core EventBus: sync->async thread safety, topic filtering, ring buffer, slow consumer
# ---------------------------------------------------------------------------


def test_sync_thread_publish_delivers_to_async_subscriber_with_topic_filter():
    async def _scenario() -> None:
        with event_bus.bus.subscribe("approval,daemon") as filtered_q, event_bus.bus.subscribe("") as all_q:
            assert event_bus.bus.subscriber_count == 2

            def _worker() -> None:
                event_bus.publish("ledger", {"kind": "privacy"})
                event_bus.publish("approval", {"gate": "paid_job", "status": "approved"})
                event_bus.publish("dreamstate", {"status": "ok"})
                event_bus.publish("daemon", {"cycle": 7})

            t = threading.Thread(target=_worker)
            t.start()
            t.join(timeout=3.0)

            ev1 = await asyncio.wait_for(filtered_q.get(), timeout=2.0)
            ev2 = await asyncio.wait_for(filtered_q.get(), timeout=2.0)
            assert filtered_q.empty()

            assert ev1["id"] == 2
            assert ev1["topic"] == "approval"
            assert ev1["data"] == {"gate": "paid_job", "status": "approved"}
            assert "T" in ev1["ts"]

            assert ev2["id"] == 4
            assert ev2["topic"] == "daemon"
            assert ev2["data"] == {"cycle": 7}

            all_events = [await asyncio.wait_for(all_q.get(), timeout=2.0) for _ in range(4)]
            assert [e["topic"] for e in all_events] == ["ledger", "approval", "dreamstate", "daemon"]
            assert [e["id"] for e in all_events] == [1, 2, 3, 4]

        assert event_bus.bus.subscriber_count == 0

    asyncio.run(_scenario())


def test_ring_buffer_maxlen_and_replay_filtering():
    for idx in range(125):
        topic = "approval" if idx % 2 == 0 else "ledger"
        event_bus.publish(topic, {"seq": idx + 1})

    assert event_bus.bus.latest_id == 125
    latest_id, all_buffered = event_bus.bus.recent_snapshot(limit=500)
    assert latest_id == 125
    assert len(all_buffered) == 100
    assert all_buffered[0]["id"] == 26
    assert all_buffered[-1]["id"] == 125

    missed_approvals = event_bus.bus.replay(since=120, topics="approval")
    assert [e["id"] for e in missed_approvals] == [121, 123, 125]
    assert all(e["topic"] == "approval" for e in missed_approvals)


def test_full_queue_slow_consumer_drops_oldest_and_never_blocks():
    async def _scenario() -> None:
        async with event_bus.bus.subscribe("ledger", maxsize=3) as slow_q:
            # Publish 20 events from both current thread and a background thread without draining slow_q.
            for i in range(10):
                event_bus.publish("ledger", {"n": i})

            def _burst() -> None:
                for i in range(10, 20):
                    event_bus.publish("ledger", {"n": i})

            worker = threading.Thread(target=_burst)
            worker.start()
            worker.join(timeout=2.0)

            # Yield once so scheduled `call_soon_threadsafe` callbacks execute on the loop.
            await asyncio.sleep(0.05)

            assert slow_q.qsize() == 3
            received = [slow_q.get_nowait() for _ in range(3)]
            assert [e["data"]["n"] for e in received] == [17, 18, 19]

    asyncio.run(_scenario())


def test_closed_event_loop_subscriber_is_pruned_cleanly():
    temp_loop = asyncio.new_event_loop()
    try:
        temp_loop.run_until_complete(asyncio.sleep(0))
        event_bus.bus.subscribe("daemon", loop=temp_loop)
        assert event_bus.bus.subscriber_count == 1
    finally:
        temp_loop.close()

    # Publishing after a subscriber's loop closed must never raise and must prune the dead subscriber.
    ev = event_bus.publish("daemon", {"status": "tick"})
    assert ev["id"] == 1
    assert event_bus.bus.subscriber_count == 0


# ---------------------------------------------------------------------------
# FastAPI Routes: RBAC, /events/recent, /events/stream replay, live SSE & keepalive
# ---------------------------------------------------------------------------


def test_events_endpoints_enforce_operator_rbac(rbac_app: FastAPI):
    anon_headers = {"x-forwarded-for": "203.0.113.195"}
    viewer_headers = {"x-forwarded-for": "203.0.113.195", "x-api-key": "viewer-secret-key"}
    operator_headers = {"x-forwarded-for": "203.0.113.195", "x-api-key": "operator-secret-key"}
    admin_headers = {"x-forwarded-for": "203.0.113.195", "x-api-key": "admin-secret-key"}

    event_bus.publish("approval", {"gate": "tool_call", "status": "approved"})

    with TestClient(rbac_app) as client:
        # /events/recent RBAC
        assert client.get("/events/recent", headers=anon_headers).status_code == 403
        assert client.get("/events/recent", headers=viewer_headers).status_code == 403

        op_recent = client.get("/events/recent?limit=10&topics=approval", headers=operator_headers)
        assert op_recent.status_code == 200
        body = op_recent.json()
        assert body["ok"] is True
        assert body["latest_id"] == 1
        assert len(body["items"]) == 1
        assert body["items"][0]["topic"] == "approval"

        assert client.get("/events/recent", headers=admin_headers).status_code == 200

        # /events/stream RBAC
        assert client.get("/events/stream", headers=anon_headers).status_code == 403
        assert client.get("/events/stream", headers=viewer_headers).status_code == 403

        op_stream = client.get(
            "/events/stream?since=0&max_events=1",
            headers=operator_headers,
        )
        assert op_stream.status_code == 200
        assert op_stream.headers["content-type"].startswith("text/event-stream")
        assert op_stream.headers["cache-control"] == "no-cache"
        assert op_stream.headers["x-accel-buffering"] == "no"
        frames = _parse_sse_frames(op_stream.text)
        assert frames[0] == {"comment": "connected"}
        assert frames[1]["id"] == 1
        assert frames[1]["event"] == "approval"


def test_sse_stream_last_event_id_replay_live_delivery_keepalive_and_unsubscribe(
    rbac_app: FastAPI,
    monkeypatch,
):
    monkeypatch.setattr(event_bus, "KEEPALIVE_S", 0.04)

    # Pre-populate buffered history before reconnecting with Last-Event-ID: 1
    event_bus.publish("approval", {"step": "old-already-seen"})   # id 1
    event_bus.publish("ledger", {"step": "ignored-topic"})        # id 2
    event_bus.publish("approval", {"step": "missed-during-drop"}) # id 3

    async def _scenario() -> None:
        sent_messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        disconnect_trigger = asyncio.Event()
        request_delivered = False

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/events/stream",
            "raw_path": b"/events/stream",
            "query_string": b"topics=approval,dreamstate",
            "headers": [
                (b"x-forwarded-for", b"203.0.113.195"),
                (b"x-api-key", b"operator-secret-key"),
                (b"last-event-id", b"1"),
            ],
            "client": ("127.0.0.1", 5000),
            "server": ("testserver", 80),
        }

        async def receive() -> dict[str, Any]:
            nonlocal request_delivered
            if not request_delivered:
                request_delivered = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnect_trigger.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            await sent_messages.put(message)

        app_task = asyncio.create_task(rbac_app(scope, receive, send))
        collected_chunks: list[str] = []
        published_live = False

        try:
            start_msg = await asyncio.wait_for(sent_messages.get(), timeout=2.0)
            assert start_msg["type"] == "http.response.start"
            assert start_msg["status"] == 200
            assert event_bus.bus.subscriber_count == 1

            while True:
                msg = await asyncio.wait_for(sent_messages.get(), timeout=2.0)
                if msg["type"] != "http.response.body":
                    continue
                body_bytes = msg.get("body", b"")
                if body_bytes:
                    collected_chunks.append(body_bytes.decode("utf-8"))
                frames = _parse_sse_frames("".join(collected_chunks))

                has_replay = any(f.get("id") == 3 for f in frames)
                has_keepalive = any(f.get("comment") == "keepalive" for f in frames)
                if has_replay and has_keepalive and not published_live:
                    published_live = True
                    event_bus.publish("ledger", {"step": "filtered-out-live"})  # id 4
                    event_bus.publish("dreamstate", {"step": "morning-brief"})  # id 5

                if any(f.get("id") == 5 for f in frames):
                    break

            # Simulate client disconnect and confirm clean unsubscribe in `finally`
            disconnect_trigger.set()
            await asyncio.wait_for(app_task, timeout=2.0)
        finally:
            if not app_task.done():
                app_task.cancel()
                await asyncio.gather(app_task, return_exceptions=True)

        assert event_bus.bus.subscriber_count == 0

        frames = _parse_sse_frames("".join(collected_chunks))
        assert frames[0] == {"comment": "connected"}
        event_frames = [f for f in frames if "id" in f]
        assert [f["id"] for f in event_frames] == [3, 5]
        assert [f["event"] for f in event_frames] == ["approval", "dreamstate"]
        assert event_frames[0]["data"]["data"] == {"step": "missed-during-drop"}
        assert event_frames[1]["data"]["data"] == {"step": "morning-brief"}
        assert any(f.get("comment") == "keepalive" for f in frames)

    asyncio.run(_scenario())


# ---------------------------------------------------------------------------
# Publisher hooks: governance ("approval") and guard ("ledger", "guard_action")
# ---------------------------------------------------------------------------


def _wait_for_guard_status(action_id: str, statuses: set[str], timeout_s: float = 5.0) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        row = guard.get_action(action_id)
        if row and row["status"] in statuses:
            for t in list(threading.enumerate()):
                if t.name.startswith("guard-action-"):
                    t.join(timeout=2.0)
            return guard.get_action(action_id) or row
        time.sleep(0.03)
    return guard.get_action(action_id) or {}


def test_guard_and_governance_emit_events_across_full_lifecycle(media_governance, monkeypatch):
    from orchestrator import agent_executor as ae

    ran: list[tuple[str, dict[str, Any]]] = []

    async def fake_tool(name: str, args: dict[str, Any]) -> str:
        if args.get("boom"):
            raise RuntimeError("simulated tool failure")
        ran.append((name, args))
        return '{"ok": true}'

    monkeypatch.setattr(ae, "_LOCAL_TOOL_NAMES", {*ae._LOCAL_TOOL_NAMES, "share_file"})
    monkeypatch.setattr(ae, "_execute_local_tool", fake_tool)

    # 1. Explicit gate request + approval decision on governance
    req = media_governance.request_gate("paid_job", "job-99", actor="operator", note="render video")
    assert req["status"] == "requested"
    dec = media_governance.approve("paid_job", "job-99", actor="aaron", note="go ahead")
    assert dec["status"] == "approved"

    # 2. Propose -> approve -> execute ("done") guard_action
    proposed = guard.queue_tool_call("share_file", "Share File", {"file": "plan.md"}, tier="approve")
    aid_ok = proposed["action_id"]
    media_governance.approve("tool_call", aid_ok, actor="aaron")
    done_row = _wait_for_guard_status(aid_ok, {"done", "failed"})
    assert done_row["status"] == "done"
    assert ran == [("share_file", {"file": "plan.md"})]

    # 3. Propose -> execute ("failed") guard_action
    failing = guard.queue_tool_call("share_file", "Share File", {"boom": True}, tier="approve")
    aid_fail = failing["action_id"]
    asyncio.run(guard.execute_action(aid_fail))
    assert guard.get_action(aid_fail)["status"] == "failed"

    # 4. Propose -> reject ("rejected") guard_action
    rejected = guard.queue_tool_call("share_file", "Share File", {"file": "nope.md"}, tier="approve")
    aid_rej = rejected["action_id"]
    media_governance.approve("tool_call", aid_rej, actor="aaron", status="rejected")
    assert guard.get_action(aid_rej)["status"] == "rejected"

    _, all_events = event_bus.bus.recent_snapshot(limit=100)
    topics = {e["topic"] for e in all_events}
    assert {"approval", "ledger", "guard_action"} <= topics

    approval_events = [e["data"] for e in all_events if e["topic"] == "approval"]
    assert any(a["gate"] == "paid_job" and a["status"] == "requested" for a in approval_events)
    assert any(a["gate"] == "paid_job" and a["status"] == "approved" for a in approval_events)
    assert any(a["gate"] == "tool_call" and a["target_id"] == aid_ok and a["status"] == "approved" for a in approval_events)
    assert any(a["gate"] == "tool_call" and a["target_id"] == aid_rej and a["status"] == "rejected" for a in approval_events)

    action_statuses_ok = [
        e["data"]["status"]
        for e in all_events
        if e["topic"] == "guard_action" and e["data"].get("action_id") == aid_ok
    ]
    assert action_statuses_ok == ["proposed", "approved", "done"]

    action_statuses_fail = [
        e["data"]["status"]
        for e in all_events
        if e["topic"] == "guard_action" and e["data"].get("action_id") == aid_fail
    ]
    assert action_statuses_fail == ["proposed", "failed"]

    action_statuses_rej = [
        e["data"]["status"]
        for e in all_events
        if e["topic"] == "guard_action" and e["data"].get("action_id") == aid_rej
    ]
    assert action_statuses_rej == ["proposed", "rejected"]

    ledger_events = [e["data"] for e in all_events if e["topic"] == "ledger"]
    assert any(l["kind"] == "approval" and l["result"] == "approved" for l in ledger_events)
    assert any(l["kind"] == "tool_call" and l["result"] == "done" for l in ledger_events)
    assert any(l["kind"] == "tool_call" and l["result"] == "failed" for l in ledger_events)


def test_broken_event_bus_never_breaks_ledger_guard_or_governance(media_governance, monkeypatch):
    """Zero-failure guarantee (`conduct.one-ledger`): a broken event bus never raises
    or prevents ledger writes, guard actions, or governance approvals."""

    def _explode(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("simulated event bus failure")

    monkeypatch.setattr(event_bus, "publish", _explode)

    row_id = guard.record("authority", "test_tool", "refuse", rule="authority.decision-rights")
    assert row_id is not None
    assert guard.events(kind="authority")[0]["id"] == row_id

    queued = guard.queue_tool_call("test_tool", "Test Tool", {}, tier="approve")
    assert queued["action_id"]

    req = media_governance.request_gate("public_claim", "prod-1")
    assert req["status"] == "requested"

    approved = media_governance.approve("public_claim", "prod-1", actor="aaron")
    assert approved["status"] == "approved"
    assert media_governance.check("public_claim", {"target_id": "prod-1"})["ok"] is True
