from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.routers.websockets import (
    access_token_from_subprotocols,
    disconnected_socket_runtime_error,
)
from app.websocket_manager import LocalFanout, ProjectConnectionManager


def test_websocket_token_comes_from_subprotocol_not_url_query():
    assert access_token_from_subprotocols([
        "costruct", "costruct.jwt.header.payload.signature",
    ]) == "header.payload.signature"
    assert access_token_from_subprotocols(["costruct"]) is None
    assert access_token_from_subprotocols(["costruct.jwt."]) is None


def test_only_starlette_disconnect_runtime_errors_are_suppressed():
    assert disconnected_socket_runtime_error(RuntimeError(
        'WebSocket is not connected. Need to call "accept" first.',
    ))
    assert not disconnected_socket_runtime_error(RuntimeError("unexpected application failure"))


class FakeWebSocket:
    def __init__(self):
        self.accepted = False
        self.sent: list[dict] = []
        self.closed: list[int] = []

    async def accept(self, *, subprotocol=None):
        self.accepted = True

    async def send_json(self, event: dict):
        self.sent.append(event)

    async def close(self, *, code: int):
        self.closed.append(code)


async def test_membership_change_disconnects_affected_users_across_realtime_fanout():
    manager = ProjectConnectionManager(LocalFanout())
    project_id = uuid4()
    affected_user_id = uuid4()
    websocket = FakeWebSocket()
    await manager.connect(
        project_id,
        websocket,  # type: ignore[arg-type]
        user_id=affected_user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        subprotocol="costruct",
    )
    await manager._broadcast_local(project_id, {
        "type": "project.membership.changed",
        "affectedUserId": str(affected_user_id),
    })
    assert websocket.sent
    assert websocket.closed == [1008]
    assert project_id not in manager._connections
