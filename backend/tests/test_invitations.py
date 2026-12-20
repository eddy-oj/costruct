from __future__ import annotations

import re
from uuid import UUID

from httpx import AsyncClient

from app.database import SessionLocal
from app.models import Organization, User
from app.project_users import ensure_named_project_user


async def create_project(client: AsyncClient, auth: dict[str, str]) -> dict:
    response = await client.post(
        "/api/v1/projects", headers=auth,
        json={"name": "Invited project", "description": ""},
    )
    assert response.status_code == 201, response.text
    project = response.json()
    async with SessionLocal() as session:
        organization = await session.get(Organization, UUID(project["organization_id"]))
        assert organization is not None
        organization.plan_key = "team"
        organization.plan_source = "manual"
        await session.commit()
    return project


async def register(client: AsyncClient, email: str) -> tuple[dict, dict[str, str]]:
    response = await client.post("/api/v1/auth/register", json={
        "email": email, "password": "strong-test-password", "display_name": email.split("@")[0],
    })
    assert response.status_code == 201, response.text
    return response.json()["user"], {"Authorization": f"Bearer {response.json()['access_token']}"}


def invitation_token(message: str) -> str:
    match = re.search(r"(invite_[A-Za-z0-9_-]+)", message)
    assert match
    return match.group(1)


async def test_unknown_user_can_preview_and_accept_hashed_project_invitation(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    project = await create_project(client, auth)
    delivered: list[str] = []

    async def capture(_recipient: str, _subject: str, text: str) -> None:
        delivered.append(text)

    monkeypatch.setattr("app.routers.invitations.send_account_email", capture)
    invited = await client.post(
        f"/api/v1/projects/{project['id']}/invitations", headers=auth,
        json={"email": "new.member@example.com", "role": "editor"},
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["status"] == "pending"
    assert "token" not in invited.json()
    assert len(delivered) == 1
    assert "/invitation#token=" in delivered[0]
    assert "/invitation?token=" not in delivered[0]
    raw = invitation_token(delivered[0])

    preview = await client.post("/api/v1/invitations/preview", json={"token": raw})
    assert preview.status_code == 200, preview.text
    assert preview.json()["project_name"] == "Invited project"
    assert preview.json()["role"] == "editor"

    _user, member_auth = await register(client, "new.member@example.com")
    accepted = await client.post("/api/v1/invitations/accept", headers=member_auth, json={"token": raw})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["project_id"] == project["id"]
    assert accepted.json()["role"] == "editor"
    assert (await client.post("/api/v1/invitations/preview", json={"token": raw})).status_code == 400
    projects = await client.get("/api/v1/projects", headers=member_auth)
    assert [item["id"] for item in projects.json()] == [project["id"]]

    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    event_types = [event["event_type"] for event in audit.json()]
    assert "membership.invited" in event_types
    assert "membership.invitation_accepted" in event_types


async def test_invitation_is_email_bound_replaceable_and_revocable(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    project = await create_project(client, auth)
    delivered: list[str] = []

    async def capture(_recipient: str, _subject: str, text: str) -> None:
        delivered.append(text)

    monkeypatch.setattr("app.routers.invitations.send_account_email", capture)
    first = await client.post(
        f"/api/v1/projects/{project['id']}/invitations", headers=auth,
        json={"email": "bound@example.com", "role": "viewer"},
    )
    first_token = invitation_token(delivered[-1])
    second = await client.post(
        f"/api/v1/projects/{project['id']}/invitations", headers=auth,
        json={"email": "bound@example.com", "role": "administrator"},
    )
    second_token = invitation_token(delivered[-1])
    assert first.status_code == second.status_code == 201
    assert (await client.post("/api/v1/invitations/preview", json={"token": first_token})).status_code == 400

    _wrong, wrong_auth = await register(client, "wrong@example.com")
    wrong = await client.post("/api/v1/invitations/accept", headers=wrong_auth, json={"token": second_token})
    assert wrong.status_code == 403

    invitations = await client.get(f"/api/v1/projects/{project['id']}/invitations", headers=auth)
    assert [item["status"] for item in invitations.json()] == ["pending", "revoked"]
    revoked = await client.delete(
        f"/api/v1/projects/{project['id']}/invitations/{second.json()['id']}", headers=auth,
    )
    assert revoked.status_code == 204
    assert (await client.post("/api/v1/invitations/preview", json={"token": second_token})).status_code == 400


async def test_project_admin_cannot_change_a_registered_members_global_email(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    victim, _victim_auth = await register(client, "victim@example.com")
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": victim["email"], "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text

    attack = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{membership.json()['id']}",
        headers=auth,
        json={"email": "attacker@example.com", "role": "viewer"},
    )
    assert attack.status_code == 422, attack.text
    async with SessionLocal() as session:
        persisted = await session.get(User, UUID(victim["id"]))
        assert persisted is not None
        assert persisted.email == "victim@example.com"


async def test_pending_project_user_is_merged_only_after_email_bound_claim_acceptance(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    project = await create_project(client, auth)
    async with SessionLocal() as session:
        placeholder, membership, _created = await ensure_named_project_user(
            session,
            project_id=UUID(project["id"]),
            display_name="Imported Person",
        )
        placeholder_id = placeholder.id
        membership_id = membership.id
        await session.commit()

    delivered: list[str] = []

    async def capture(_recipient: str, _subject: str, text: str) -> None:
        delivered.append(text)

    monkeypatch.setattr("app.routers.invitations.send_account_email", capture)
    claim = await client.post(
        f"/api/v1/projects/{project['id']}/memberships/{membership_id}/claim-invitation",
        headers=auth,
        json={"email": "imported.person@example.com", "role": "viewer"},
    )
    assert claim.status_code == 201, claim.text
    assert claim.json()["claim_membership_id"] == str(membership_id)

    _target, target_auth = await register(client, "imported.person@example.com")
    accepted = await client.post(
        "/api/v1/invitations/accept",
        headers=target_auth,
        json={"token": invitation_token(delivered[0])},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["membership_id"] == str(membership_id)
    async with SessionLocal() as session:
        assert await session.get(User, placeholder_id) is None
