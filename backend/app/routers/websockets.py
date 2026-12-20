from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from ..database import SessionLocal
from ..dependencies import project_role
from ..models import User
from ..presence import (
    current_project_sequence,
    cursor_sharing_allowed,
    presence_event,
    remove_presence,
    touch_presence,
)
from ..security import decode_token
from ..websocket_manager import connections

router = APIRouter(tags=["collaboration"])
AUTH_PROTOCOL_PREFIX = "costruct.jwt."
SELECTED_PROTOCOL = "costruct"
CURSOR_INTERVAL_SECONDS = 0.125
CURSOR_PERMISSION_CACHE_SECONDS = 2.0


def disconnected_socket_runtime_error(error: RuntimeError) -> bool:
    """Recognize Starlette's normal receive-after-disconnect signal."""
    return "WebSocket is not connected" in str(error)


def access_token_from_subprotocols(subprotocols: list[str]) -> str | None:
    for protocol in subprotocols:
        if protocol.startswith(AUTH_PROTOCOL_PREFIX):
            token = protocol.removeprefix(AUTH_PROTOCOL_PREFIX)
            return token or None
    return None


@router.websocket("/ws/projects/{project_id}")
async def project_socket(websocket: WebSocket, project_id: UUID) -> None:
    offered_protocols = list(websocket.scope.get("subprotocols") or [])
    access_token = access_token_from_subprotocols(offered_protocols)
    if not access_token or SELECTED_PROTOCOL not in offered_protocols:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        payload = decode_token(access_token, "access")
        user_id = UUID(payload["sub"])
        expires_at = datetime.fromtimestamp(int(payload["exp"]), timezone.utc)
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, OSError):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    async with SessionLocal() as session:
        user = await session.get(User, user_id)
        if not user or not user.is_active or await project_role(session, project_id, user_id) is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        display_name = user.display_name
    connection_id = uuid4()
    await connections.connect(
        project_id,
        websocket,
        user_id=user_id,
        expires_at=expires_at,
        connection_id=connection_id,
        subprotocol=SELECTED_PROTOCOL,
    )
    current_board_id: UUID | None = None
    last_cursor_at = 0.0
    cursor_allowed = False
    cursor_permission_checked_at = 0.0

    async def broadcast_presence() -> None:
        async with SessionLocal() as presence_session:
            await connections.broadcast(project_id, await presence_event(presence_session, project_id))

    async def refresh_authorization(*, force: bool = False) -> tuple[int, bool]:
        nonlocal cursor_allowed, cursor_permission_checked_at
        now = time.monotonic()
        async with SessionLocal() as auth_session:
            socket_user = await auth_session.get(User, user_id)
            if (
                not socket_user
                or not socket_user.is_active
                or await project_role(auth_session, project_id, user_id) is None
            ):
                raise PermissionError
            sequence = await current_project_sequence(auth_session, project_id)
            if force or now - cursor_permission_checked_at >= CURSOR_PERMISSION_CACHE_SECONDS:
                cursor_allowed = await cursor_sharing_allowed(auth_session, project_id, user_id)
                cursor_permission_checked_at = now
            return sequence, cursor_allowed

    def message_board_id(message: dict) -> UUID | None:
        raw_board_id = message.get("boardId")
        if not raw_board_id:
            return None
        try:
            return UUID(str(raw_board_id))
        except ValueError:
            return None

    try:
        async with SessionLocal() as session:
            await touch_presence(
                session,
                connection_id=connection_id,
                project_id=project_id,
                user_id=user_id,
            )
        sequence, cursor_allowed = await refresh_authorization(force=True)
        await websocket.send_json({
            "type": "connection.ready",
            "projectId": str(project_id),
            "projectSequence": sequence,
            "cursorSharingAllowed": cursor_allowed,
        })
        await broadcast_presence()
        while True:
            remaining = (expires_at - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                return
            try:
                message = await asyncio.wait_for(websocket.receive_json(), timeout=min(30, remaining))
            except TimeoutError:
                try:
                    sequence, cursor_allowed = await refresh_authorization(force=True)
                except PermissionError:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    return
                async with SessionLocal() as session:
                    await touch_presence(
                        session,
                        connection_id=connection_id,
                        project_id=project_id,
                        user_id=user_id,
                    )
                await websocket.send_json({
                    "type": "pong",
                    "projectSequence": sequence,
                    "cursorSharingAllowed": cursor_allowed,
                })
                await broadcast_presence()
                continue
            if not isinstance(message, dict):
                continue
            message_type = str(message.get("type") or "")
            if message_type == "ping":
                try:
                    sequence, cursor_allowed = await refresh_authorization()
                except PermissionError:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    return
                async with SessionLocal() as session:
                    await touch_presence(
                        session,
                        connection_id=connection_id,
                        project_id=project_id,
                        user_id=user_id,
                    )
                await websocket.send_json({
                    "type": "pong",
                    "projectSequence": sequence,
                    "cursorSharingAllowed": cursor_allowed,
                })
                continue
            if message_type in {"presence.view", "presence.activity"}:
                supplied_board = "boardId" in message
                board_id = message_board_id(message)
                async with SessionLocal() as session:
                    lease = await touch_presence(
                        session,
                        connection_id=connection_id,
                        project_id=project_id,
                        user_id=user_id,
                        board_id=board_id,
                        set_board=supplied_board,
                        activity=message_type == "presence.activity",
                    )
                    current_board_id = lease.board_id
                connections.update_board(project_id, websocket, current_board_id)
                await broadcast_presence()
                continue
            if message_type in {"project.cursor.move", "project.cursor.hide"}:
                now = time.monotonic()
                try:
                    _sequence, cursor_allowed = await refresh_authorization()
                except PermissionError:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    return
                if not cursor_allowed or current_board_id is None:
                    continue
                board_id = message_board_id(message)
                if board_id != current_board_id:
                    continue
                hidden = message_type == "project.cursor.hide"
                if not hidden:
                    if now - last_cursor_at < CURSOR_INTERVAL_SECONDS:
                        continue
                    x = message.get("x")
                    y = message.get("y")
                    layer_index = message.get("layerIndex", 0)
                    if (
                        not isinstance(x, (int, float))
                        or isinstance(x, bool)
                        or not isinstance(y, (int, float))
                        or isinstance(y, bool)
                        or not math.isfinite(float(x))
                        or not math.isfinite(float(y))
                        or abs(float(x)) > 10_000_000
                        or abs(float(y)) > 10_000_000
                        or not isinstance(layer_index, int)
                        or isinstance(layer_index, bool)
                        or abs(layer_index) > 1_000
                    ):
                        continue
                    last_cursor_at = now
                await connections.broadcast(project_id, {
                    "type": "project.cursor.moved",
                    "source": "user",
                    "projectId": str(project_id),
                    "boardId": str(current_board_id),
                    "userId": str(user_id),
                    "displayName": display_name,
                    "hidden": hidden,
                    **({
                        "x": float(message["x"]),
                        "y": float(message["y"]),
                        "layerIndex": int(message.get("layerIndex", 0)),
                    } if not hidden else {}),
                    "observedAt": datetime.now(timezone.utc).isoformat(),
                }, exclude=websocket)
    except WebSocketDisconnect:
        pass
    except RuntimeError as error:
        # A tab can close between wait_for scheduling and receive_json.  Newer
        # Starlette releases surface that normal disconnect as RuntimeError
        # instead of WebSocketDisconnect; do not emit a blocking traceback on
        # the shared interactive API event loop.
        if not disconnected_socket_runtime_error(error):
            raise
    except PermissionError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
    finally:
        connections.disconnect(project_id, websocket)
        try:
            async with SessionLocal() as session:
                await remove_presence(session, connection_id)
            await broadcast_presence()
        except Exception:
            # The lease expires automatically if the database is unavailable during disconnect.
            pass
