from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .content_access import effective_permission
from .models import Board, Project, ProjectEventSequence, ProjectPresenceLease, User, UserProjectPreference


PRESENCE_TTL_SECONDS = 90
ACTIVE_WINDOW_SECONDS = 60


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def comparable(value: datetime) -> datetime:
    return value.replace(tzinfo=value.tzinfo or timezone.utc)


async def current_project_sequence(session: AsyncSession, project_id: UUID) -> int:
    return int(await session.scalar(
        select(ProjectEventSequence.sequence).where(ProjectEventSequence.project_id == project_id)
    ) or 0)


async def touch_presence(
    session: AsyncSession,
    *,
    connection_id: UUID,
    project_id: UUID,
    user_id: UUID,
    board_id: UUID | None = None,
    set_board: bool = False,
    activity: bool = False,
) -> ProjectPresenceLease:
    now = utc_now()
    lease = await session.get(ProjectPresenceLease, connection_id)
    if lease is None:
        lease = ProjectPresenceLease(
            id=connection_id,
            project_id=project_id,
            user_id=user_id,
            board_id=None,
            connected_at=now,
            last_seen_at=now,
            last_activity_at=now,
        )
        session.add(lease)
    lease.last_seen_at = now
    if activity:
        lease.last_activity_at = now
    if set_board and board_id is None:
        lease.board_id = None
    elif board_id is not None:
        valid_board = await session.scalar(select(Board.id).where(
            Board.id == board_id,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ))
        if valid_board is not None:
            permission = await effective_permission(
                session, project_id, user_id, "board", board_id
            )
            lease.board_id = board_id if permission != "none" else None
    await session.commit()
    return lease


async def remove_presence(session: AsyncSession, connection_id: UUID) -> None:
    await session.execute(delete(ProjectPresenceLease).where(ProjectPresenceLease.id == connection_id))
    await session.commit()


async def cleanup_expired_presence(session: AsyncSession) -> int:
    cutoff = utc_now() - timedelta(seconds=PRESENCE_TTL_SECONDS)
    result = await session.execute(
        delete(ProjectPresenceLease).where(ProjectPresenceLease.last_seen_at < cutoff)
    )
    await session.commit()
    return int(result.rowcount or 0)


async def presence_users(session: AsyncSession, project_id: UUID) -> list[dict[str, Any]]:
    now = utc_now()
    connected_cutoff = now - timedelta(seconds=PRESENCE_TTL_SECONDS)
    active_cutoff = now - timedelta(seconds=ACTIVE_WINDOW_SECONDS)
    rows = (await session.execute(
        select(ProjectPresenceLease, User, Board)
        .join(User, User.id == ProjectPresenceLease.user_id)
        .outerjoin(Board, Board.id == ProjectPresenceLease.board_id)
        .where(
            ProjectPresenceLease.project_id == project_id,
            ProjectPresenceLease.last_seen_at >= connected_cutoff,
            User.is_active.is_(True),
        )
        .order_by(User.display_name, ProjectPresenceLease.connected_at)
    )).all()
    aggregated: dict[UUID, dict[str, Any]] = {}
    for lease, user, board in rows:
        item = aggregated.setdefault(user.id, {
            "userId": str(user.id),
            "displayName": user.display_name,
            "status": "idle",
            "boards": {},
            "connectionCount": 0,
        })
        item["connectionCount"] += 1
        if comparable(lease.last_activity_at) >= active_cutoff:
            item["status"] = "active"
        if board is not None and board.deleted_at is None:
            item["boards"][str(board.id)] = board.name
    result: list[dict[str, Any]] = []
    for item in aggregated.values():
        item["boards"] = [
            {"id": board_id, "name": name}
            for board_id, name in sorted(item["boards"].items(), key=lambda value: value[1].casefold())
        ]
        result.append(item)
    return sorted(result, key=lambda item: (item["displayName"].casefold(), item["userId"]))


async def presence_event(session: AsyncSession, project_id: UUID) -> dict[str, Any]:
    users = await presence_users(session, project_id)
    # A project-wide broadcast has no single viewer against which board ACLs can
    # be evaluated. Presence therefore exposes who is online, but never leaks a
    # protected board's identity to other project members.
    for item in users:
        item["boards"] = []
    return {
        "type": "project.presence.changed",
        "projectId": str(project_id),
        "observedAt": utc_now().isoformat(),
        "users": users,
    }


async def cursor_sharing_allowed(session: AsyncSession, project_id: UUID, user_id: UUID) -> bool:
    project = await session.get(Project, project_id)
    if project is None or project.deleted_at is not None:
        return False
    project_enabled = bool((project.collaboration_settings or {}).get("live_cursors_enabled", False))
    if not project_enabled:
        return False
    preference = await session.scalar(select(UserProjectPreference).where(
        UserProjectPreference.project_id == project_id,
        UserProjectPreference.user_id == user_id,
    ))
    return bool((preference.collaboration_settings or {}).get("share_cursor", False)) if preference else False
