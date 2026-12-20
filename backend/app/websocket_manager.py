from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

import psycopg
from fastapi import WebSocket
from sqlalchemy import text

from .config import settings
from .database import engine

logger = logging.getLogger("costruct.realtime")

CHANNEL = "costruct_project_events"
MAX_NOTIFY_BYTES = 7_500
RemoteEventHandler = Callable[[UUID, dict], Awaitable[None]]


class RealtimeFanout(Protocol):
    status: str

    async def start(self, handler: RemoteEventHandler) -> None: ...

    async def publish(self, project_id: UUID, event: dict) -> None: ...

    async def close(self) -> None: ...


class LocalFanout:
    status = "local"

    async def start(self, _handler: RemoteEventHandler) -> None:
        pass

    async def publish(self, _project_id: UUID, _event: dict) -> None:
        pass

    async def close(self) -> None:
        pass


class PostgresFanout:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        self.origin = uuid4().hex
        self.status = "starting"
        self._handler: RemoteEventHandler | None = None
        self._listener: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    async def start(self, handler: RemoteEventHandler) -> None:
        if self._listener and not self._listener.done():
            return
        self._handler = handler
        self._stopping.clear()
        self._listener = asyncio.create_task(self._listen())

    async def publish(self, project_id: UUID, event: dict) -> None:
        payload = notification_payload(self.origin, project_id, event)
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_notify(:channel, :payload)"),
                {"channel": CHANNEL, "payload": payload},
            )

    async def close(self) -> None:
        self._stopping.set()
        if self._listener:
            self._listener.cancel()
            await asyncio.gather(self._listener, return_exceptions=True)
            self._listener = None
        self.status = "stopped"

    async def _listen(self) -> None:
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                async with await psycopg.AsyncConnection.connect(
                    self.database_url, autocommit=True
                ) as connection:
                    await connection.execute(f"LISTEN {CHANNEL}")
                    self.status = "healthy"
                    backoff = 1.0
                    async for notification in connection.notifies():
                        if self._stopping.is_set():
                            return
                        await self._receive(notification.payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.status = "degraded"
                logger.error("Realtime listener unavailable: error_type=%s", type(exc).__name__)
                try:
                    await asyncio.wait_for(self._stopping.wait(), timeout=backoff)
                except TimeoutError:
                    pass
                backoff = min(30.0, backoff * 2)

    async def _receive(self, payload: str) -> None:
        try:
            message = json.loads(payload)
            if message.get("origin") == self.origin:
                return
            project_id = UUID(str(message["project_id"]))
            event = message["event"]
            if not isinstance(event, dict) or not self._handler:
                return
            await self._handler(project_id, event)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            logger.warning("Discarded invalid realtime notification")


def notification_payload(origin: str, project_id: UUID, event: dict) -> str:
    message = {"origin": origin, "project_id": str(project_id), "event": event}
    encoded = json.dumps(message, separators=(",", ":"), default=str)
    if len(encoded.encode("utf-8")) <= MAX_NOTIFY_BYTES:
        return encoded
    fallback = {
        "type": "project.invalidate",
        "projectId": str(project_id),
        "projectSequence": event.get("projectSequence"),
        "reason": str(event.get("type") or "oversized_event")[:120],
    }
    return json.dumps(
        {"origin": origin, "project_id": str(project_id), "event": fallback},
        separators=(",", ":"),
    )


def configured_fanout() -> RealtimeFanout:
    if settings.realtime_backend == "postgres":
        return PostgresFanout(settings.database_url)
    return LocalFanout()


class ProjectConnectionManager:
    def __init__(self, fanout: RealtimeFanout | None = None) -> None:
        self._connections: dict[UUID, dict[WebSocket, SocketAuthorization]] = defaultdict(dict)
        self.fanout = fanout or configured_fanout()

    async def start(self) -> None:
        await self.fanout.start(self._broadcast_local)

    async def close(self) -> None:
        await self.fanout.close()

    async def connect(
        self,
        project_id: UUID,
        websocket: WebSocket,
        *,
        user_id: UUID,
        expires_at: datetime,
        connection_id: UUID | None = None,
        subprotocol: str | None = None,
    ) -> None:
        await websocket.accept(subprotocol=subprotocol)
        self._connections[project_id][websocket] = SocketAuthorization(
            user_id=user_id,
            expires_at=expires_at,
            connection_id=connection_id or uuid4(),
        )

    def update_board(self, project_id: UUID, websocket: WebSocket, board_id: UUID | None) -> None:
        authorization = self._connections.get(project_id, {}).get(websocket)
        if authorization is not None:
            authorization.board_id = board_id

    def disconnect(self, project_id: UUID, websocket: WebSocket) -> None:
        project_connections = self._connections.get(project_id)
        if not project_connections:
            return
        project_connections.pop(websocket, None)
        if not project_connections:
            self._connections.pop(project_id, None)

    async def disconnect_user(self, project_id: UUID, user_id: UUID) -> None:
        matches = [
            websocket
            for websocket, authorization in self._connections.get(project_id, {}).items()
            if authorization.user_id == user_id
        ]
        for websocket in matches:
            try:
                await websocket.close(code=1008)
            except Exception:
                pass
            self.disconnect(project_id, websocket)

    async def disconnect_user_everywhere(self, user_id: UUID) -> None:
        for project_id in tuple(self._connections):
            await self.disconnect_user(project_id, user_id)

    async def broadcast(self, project_id: UUID, event: dict, *, exclude: WebSocket | None = None) -> None:
        event = normalize_project_event(event)
        await self._broadcast_local(project_id, event, exclude=exclude)
        try:
            await self.fanout.publish(project_id, event)
        except Exception as exc:
            self.fanout.status = "degraded"
            logger.error("Realtime publish unavailable: error_type=%s", type(exc).__name__)

    async def _broadcast_local(
        self,
        project_id: UUID,
        event: dict,
        *,
        exclude: WebSocket | None = None,
    ) -> None:
        event = normalize_project_event(event)
        failed: list[WebSocket] = []
        disconnect_user_id: UUID | None = None
        if event.get("type") == "project.membership.changed" and event.get("affectedUserId"):
            try:
                disconnect_user_id = UUID(str(event["affectedUserId"]))
            except ValueError:
                pass
        cursor_board_id = str(event.get("boardId") or "") if event.get("type") == "project.cursor.moved" else ""
        for websocket, authorization in tuple(self._connections.get(project_id, {}).items()):
            if websocket is exclude:
                continue
            if cursor_board_id and str(authorization.board_id or "") != cursor_board_id:
                continue
            try:
                await websocket.send_json(event)
            except Exception:
                failed.append(websocket)
        for websocket in failed:
            self.disconnect(project_id, websocket)
        if disconnect_user_id:
            await self.disconnect_user(project_id, disconnect_user_id)


def normalize_project_event(event: dict) -> dict:
    normalized = dict(event)
    if "source" not in normalized and normalized.get("type") not in {
        "connection.ready", "pong", "project.presence.changed", "project.cursor.moved",
    }:
        event_type = str(normalized.get("type") or "")
        if event_type.startswith("mcp."):
            normalized["source"] = "mcp"
        elif event_type.startswith(("agent.", "agent_run.", "goal.")):
            normalized["source"] = "agent"
        elif normalized.get("actorId"):
            normalized["source"] = "user"
        else:
            normalized["source"] = "system"
    return normalized


@dataclass
class SocketAuthorization:
    user_id: UUID
    expires_at: datetime
    connection_id: UUID
    board_id: UUID | None = None


connections = ProjectConnectionManager()
