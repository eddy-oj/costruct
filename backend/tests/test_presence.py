from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import select

from app.database import SessionLocal
from app.models import ProjectPresenceLease
from app.presence import cursor_sharing_allowed, presence_users, remove_presence, touch_presence


async def test_presence_deduplicates_tabs_and_tracks_board_activity(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Live project", "description": ""})).json()
    board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Coordination"})).json()
    user = (await client.get("/api/v1/auth/me", headers=auth)).json()
    project_id = UUID(project["id"])
    board_id = UUID(board["id"])
    user_id = UUID(user["id"])
    first_connection = uuid4()
    second_connection = uuid4()

    async with SessionLocal() as session:
        await touch_presence(session, connection_id=first_connection, project_id=project_id, user_id=user_id, board_id=board_id, set_board=True, activity=True)
        await touch_presence(session, connection_id=second_connection, project_id=project_id, user_id=user_id, board_id=board_id, set_board=True, activity=True)
        users = await presence_users(session, project_id)
        assert users == [{
            "userId": str(user_id),
            "displayName": user["display_name"],
            "status": "active",
            "boards": [{"id": str(board_id), "name": "Coordination"}],
            "connectionCount": 2,
        }]

        leases = list(await session.scalars(select(ProjectPresenceLease)))
        for lease in leases:
            lease.last_activity_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        await session.commit()
        assert (await presence_users(session, project_id))[0]["status"] == "idle"

        await remove_presence(session, first_connection)
        assert (await presence_users(session, project_id))[0]["connectionCount"] == 1


async def test_cursor_requires_both_project_and_user_opt_in(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Cursor project", "description": ""})).json()
    user = (await client.get("/api/v1/auth/me", headers=auth)).json()
    project_id = UUID(project["id"])
    user_id = UUID(user["id"])

    async with SessionLocal() as session:
        assert await cursor_sharing_allowed(session, project_id, user_id) is False
    assert (await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=auth, json={
        "user_collaboration": {"share_cursor": True},
    })).status_code == 200
    async with SessionLocal() as session:
        assert await cursor_sharing_allowed(session, project_id, user_id) is False
    assert (await client.put(f"/api/v1/projects/{project['id']}/preferences", headers=auth, json={
        "project_collaboration": {"live_cursors_enabled": True},
    })).status_code == 200
    async with SessionLocal() as session:
        assert await cursor_sharing_allowed(session, project_id, user_id) is True
