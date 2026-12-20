from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.websocket_manager import (
    MAX_NOTIFY_BYTES,
    PostgresFanout,
    ProjectConnectionManager,
    notification_payload,
)


class FakeSocket:
    def __init__(self) -> None:
        self.accepted = None
        self.events = []

    async def accept(self, *, subprotocol=None):
        self.accepted = subprotocol

    async def send_json(self, event):
        self.events.append(event)


class FakeFanout:
    status = "healthy"

    def __init__(self) -> None:
        self.handler = None
        self.published = []
        self.closed = False

    async def start(self, handler):
        self.handler = handler

    async def publish(self, project_id, event):
        self.published.append((project_id, event))

    async def close(self):
        self.closed = True


class FailingFanout(FakeFanout):
    async def publish(self, project_id, event):
        raise RuntimeError("private database connection detail")


async def test_manager_delivers_locally_and_relays_remote_database_events():
    project_id = uuid4()
    fanout = FakeFanout()
    manager = ProjectConnectionManager(fanout)
    socket = FakeSocket()
    await manager.start()
    await manager.connect(
        project_id,
        socket,
        subprotocol="costruct",
        user_id=uuid4(),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    local_event = {"type": "board.updated", "projectId": str(project_id)}
    await manager.broadcast(project_id, local_event)
    remote_event = {"type": "project.version.created", "projectId": str(project_id)}
    await fanout.handler(project_id, remote_event)
    await manager.close()

    assert socket.accepted == "costruct"
    assert socket.events == [
        {**local_event, "source": "system"},
        {**remote_event, "source": "system"},
    ]
    assert fanout.published == [(project_id, {**local_event, "source": "system"})]
    assert fanout.closed is True


async def test_fanout_failure_does_not_fail_local_delivery_or_leak_details(caplog):
    project_id = uuid4()
    fanout = FailingFanout()
    manager = ProjectConnectionManager(fanout)
    socket = FakeSocket()
    await manager.connect(
        project_id,
        socket,
        user_id=uuid4(),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    event = {"type": "board.updated", "projectId": str(project_id)}
    await manager.broadcast(project_id, event)

    assert socket.events == [{**event, "source": "system"}]
    assert fanout.status == "degraded"
    assert "private database connection detail" not in caplog.text


def test_oversized_database_notification_becomes_bounded_invalidation():
    project_id = uuid4()
    payload = notification_payload("origin-test", project_id, {
        "type": "board.operations.committed",
        "projectSequence": 42,
        "board": {"large": "x" * 20_000},
    })
    decoded = json.loads(payload)

    assert len(payload.encode("utf-8")) <= MAX_NOTIFY_BYTES
    assert decoded["event"] == {
        "type": "project.invalidate",
        "projectId": str(project_id),
        "projectSequence": 42,
        "reason": "board.operations.committed",
    }


async def test_postgres_fanout_ignores_own_origin_and_invalid_messages():
    project_id = uuid4()
    fanout = PostgresFanout("postgresql+psycopg://costruct:password@database/costruct")
    received = []

    async def handler(remote_project_id, event):
        received.append((remote_project_id, event))

    fanout._handler = handler
    await fanout._receive(json.dumps({
        "origin": fanout.origin,
        "project_id": str(project_id),
        "event": {"type": "ignored"},
    }))
    await fanout._receive("not-json")
    await fanout._receive(json.dumps({
        "origin": "another-api",
        "project_id": str(project_id),
        "event": {"type": "board.updated"},
    }))

    assert received == [(project_id, {"type": "board.updated"})]


async def test_cursor_events_are_board_scoped_and_not_echoed_to_sender():
    project_id = uuid4()
    manager = ProjectConnectionManager(FakeFanout())
    sender = FakeSocket()
    same_board = FakeSocket()
    other_board = FakeSocket()
    board_id = uuid4()
    other_board_id = uuid4()
    for socket in (sender, same_board, other_board):
        await manager.connect(
            project_id,
            socket,
            user_id=uuid4(),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
    manager.update_board(project_id, sender, board_id)
    manager.update_board(project_id, same_board, board_id)
    manager.update_board(project_id, other_board, other_board_id)

    event = {
        "type": "project.cursor.moved",
        "source": "user",
        "projectId": str(project_id),
        "boardId": str(board_id),
        "userId": str(uuid4()),
        "x": 12.0,
        "y": 34.0,
    }
    await manager.broadcast(project_id, event, exclude=sender)

    assert sender.events == []
    assert same_board.events == [event]
    assert other_board.events == []
