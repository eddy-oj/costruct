from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.security import create_access_token


async def register(client, email: str, display_name: str = "Test User") -> dict[str, str]:
    response = await client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "strong-test-password",
        "display_name": display_name,
    })
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_registration_creates_free_organization_and_enforces_project_limit(client):
    auth = await register(client, "owner@example.com", "Workspace Owner")
    organizations = await client.get("/api/v1/organizations", headers=auth)
    assert organizations.status_code == 200
    organization = organizations.json()[0]
    assert organization["name"] == "Workspace Owner's workspace"
    assert organization["plan_key"] == "free"
    assert organization["role"] == "owner"
    assert organization["limits"]["projects"] == 1
    assert organization["usage"]["projects"] == 0

    for index in range(1):
        created = await client.post("/api/v1/projects", headers=auth, json={
            "name": f"Project {index + 1}",
            "description": "",
            "organization_id": organization["id"],
        })
        assert created.status_code == 201, created.text
        assert created.json()["organization_id"] == organization["id"]

    blocked = await client.post("/api/v1/projects", headers=auth, json={
        "name": "Project 2", "description": "", "organization_id": organization["id"],
    })
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == {
        "code": "projects_limit_reached",
        "message": "The Evaluation plan allows 1 project.",
        "plan_key": "free",
        "limit": 1,
    }


async def test_pending_invitations_reserve_member_capacity(client):
    owner_auth = await register(client, "owner@example.com", "Workspace Owner")
    await register(client, "member@example.com")
    project = (await client.post(
        "/api/v1/projects", headers=owner_auth, json={"name": "Team project", "description": ""},
    )).json()

    member = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=owner_auth,
        json={"email": "member@example.com", "role": "viewer"},
    )
    assert member.status_code == 201, member.text
    invitation = await client.post(
        f"/api/v1/projects/{project['id']}/invitations",
        headers=owner_auth,
        json={"email": "invited@example.com", "role": "viewer"},
    )
    assert invitation.status_code == 201, invitation.text

    for index in range(2, 5):
        added = await client.post(
            f"/api/v1/projects/{project['id']}/invitations",
            headers=owner_auth,
            json={"email": f"viewer{index}@example.com", "role": "viewer"},
        )
        assert added.status_code == 201, added.text
    blocked = await client.post(
        f"/api/v1/projects/{project['id']}/invitations",
        headers=owner_auth,
        json={"email": "sixth-viewer@example.com", "role": "viewer"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "members_per_project_limit_reached"

    replacement = await client.post(
        f"/api/v1/projects/{project['id']}/invitations",
        headers=owner_auth,
        json={"email": "invited@example.com", "role": "viewer"},
    )
    assert replacement.status_code == 201, replacement.text


async def test_platform_admin_can_change_plan_and_unlock_capacity(client):
    auth = await register(client, "admin@example.com", "Platform Admin")
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "admin@example.com"))
        assert user
        user.is_platform_admin = True
        user.mfa_secret_encrypted = "fixture-enrolled-mfa-secret"
        user.mfa_enabled_at = datetime.now(timezone.utc)
        user_id = user.id
        await session.commit()
    auth = {"Authorization": f"Bearer {create_access_token(user_id, mfa_verified_at=datetime.now(timezone.utc))}"}

    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    changed = await client.patch(
        f"/api/v1/admin/organizations/{organization['id']}",
        headers=auth,
        json={"plan_key": "pro"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["plan_key"] == "pro"
    assert changed.json()["limits"]["projects"] is None
    assert changed.json()["limits"]["editors"] == 1

    for index in range(3):
        created = await client.post(
            "/api/v1/projects", headers=auth, json={"name": f"Project {index + 1}", "description": ""},
        )
        assert created.status_code == 201, created.text

    listed = await client.get("/api/v1/admin/organizations", headers=auth)
    assert listed.status_code == 200
    assert listed.json()[0]["plan_key"] == "pro"
    assert listed.json()[0]["usage"]["projects"] == 3
