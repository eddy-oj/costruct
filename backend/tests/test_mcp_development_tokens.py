from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import ValidationError

from app.config import settings
from app.database import SessionLocal
from app.mcp_server import validate_bearer_token
from app.models import ProjectMembership, User
from app.schemas import MCPTokenCreate


@pytest.mark.parametrize("expiry", [{"expires_in_hours": 12}, {"expires_in_days": 30}])
def test_non_expiring_token_rejects_expiry(expiry):
    with pytest.raises(ValidationError, match="cannot also have an expiry"):
        MCPTokenCreate(name="Development", never_expires=True, **expiry)


def test_ordinary_token_keeps_default_expiry():
    assert MCPTokenCreate(name="Ordinary").expires_in_days == 90
    assert MCPTokenCreate(name="Development", never_expires=True).expires_in_days is None


async def test_development_token_is_project_bound_and_revocable(client, auth, monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Development token"})).json()
    route = f"/api/v1/projects/{project['id']}/mcp-tokens"
    response = await client.post(route, headers=auth, json={
        "name": "Local design automation", "access_level": "write", "never_expires": True,
        "capabilities": ["project.read", "bpmn.read", "bpmn.write"],
    })
    assert response.status_code == 201
    token = response.json()
    assert token["expires_at"] is None
    context = await validate_bearer_token(token["raw_token"])
    assert context is not None
    assert str(context.project_id) == project["id"]
    assert context.capabilities == frozenset({"project.read", "bpmn.read", "bpmn.write"})
    listed = await client.get(route, headers=auth)
    assert listed.status_code == 200
    assert "raw_token" not in listed.json()[0]
    async with SessionLocal() as session:
        creator = await session.get(User, UUID(token["created_by_id"]))
        assert creator is not None
        creator.is_active = False
        await session.commit()
    assert await validate_bearer_token(token["raw_token"]) is None
    async with SessionLocal() as session:
        creator = await session.get(User, UUID(token["created_by_id"]))
        assert creator is not None
        creator.is_active = True
        await session.commit()
    assert (await client.delete(f"{route}/{token['id']}", headers=auth)).status_code == 204
    assert await validate_bearer_token(token["raw_token"]) is None


@pytest.mark.parametrize("environment", ["test", "production"])
async def test_non_expiring_creation_denied_outside_development(client, auth, monkeypatch, environment):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Expiry policy"})).json()
    monkeypatch.setattr(settings, "environment", environment)
    response = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Not allowed", "access_level": "read", "never_expires": True,
    })
    assert response.status_code == 403
    assert response.json()["detail"] == "Non-expiring tokens are available only in development"


async def test_non_expiring_creation_requires_project_administrator(client, auth, monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Member expiry"})).json()
    registered = await client.post("/api/v1/auth/register", json={
        "email": "reader@example.com", "password": "reader-test-password", "display_name": "Reader",
    })
    assert registered.status_code == 201
    reader = registered.json()
    async with SessionLocal() as session:
        session.add(ProjectMembership(
            project_id=UUID(project["id"]), user_id=UUID(reader["user"]["id"]), role="viewer",
        ))
        await session.commit()
    response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers={"Authorization": "Bearer " + reader["access_token"]},
        json={"name": "Reader persistent token", "access_level": "read", "never_expires": True},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Administrator access is required for non-expiring tokens"
