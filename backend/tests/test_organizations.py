from httpx import AsyncClient

from test_agent_runs import create_project


async def test_organization_administrators_manage_registered_members(client: AsyncClient, auth: dict[str, str]):
    organizations = await client.get("/api/v1/organizations", headers=auth)
    assert organizations.status_code == 200, organizations.text
    organization = organizations.json()[0]

    registration = await client.post("/api/v1/auth/register", json={
        "email": "org-member@example.com", "password": "member-password-strong", "display_name": "Org Member",
    })
    assert registration.status_code == 201, registration.text
    member_auth = {"Authorization": f"Bearer {registration.json()['access_token']}"}

    added = await client.post(
        f"/api/v1/organizations/{organization['id']}/members", headers=auth,
        json={"email": "org-member@example.com", "role": "administrator"},
    )
    assert added.status_code == 201, added.text
    assert added.json()["role"] == "administrator"

    member_list = await client.get(f"/api/v1/organizations/{organization['id']}/members", headers=member_auth)
    assert member_list.status_code == 200, member_list.text
    assert {item["email"] for item in member_list.json()} >= {"org-member@example.com"}

    changed = await client.patch(
        f"/api/v1/organizations/{organization['id']}/members/{added.json()['id']}", headers=auth,
        json={"role": "member"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["role"] == "member"
    assert (await client.get(f"/api/v1/organizations/{organization['id']}/members", headers=member_auth)).status_code == 404

    removed = await client.delete(f"/api/v1/organizations/{organization['id']}/members/{added.json()['id']}", headers=auth)
    assert removed.status_code == 204, removed.text


async def test_organization_owner_cannot_be_demoted_or_removed(client: AsyncClient, auth: dict[str, str]):
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    owner = next(item for item in (await client.get(f"/api/v1/organizations/{organization['id']}/members", headers=auth)).json() if item["role"] == "owner")
    demote = await client.patch(
        f"/api/v1/organizations/{organization['id']}/members/{owner['id']}", headers=auth, json={"role": "member"},
    )
    assert demote.status_code == 409
    assert (await client.delete(f"/api/v1/organizations/{organization['id']}/members/{owner['id']}", headers=auth)).status_code == 409


async def test_organization_ai_policy_bounds_every_project_policy(client: AsyncClient, auth: dict[str, str]):
    organization = (await client.get("/api/v1/organizations", headers=auth)).json()[0]
    updated = await client.patch(
        f"/api/v1/organizations/{organization['id']}/ai-policy", headers=auth,
        json={"is_enabled": True, "allowed_modes": ["advisor"], "max_credit_budget": 5, "allow_file_uploads": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["allowed_modes"] == ["advisor"]
    assert updated.json()["allow_file_uploads"] is False

    project = await create_project(client, auth)
    policy = await client.get(f"/api/v1/projects/{project['id']}/ai/configuration", headers=auth)
    assert policy.status_code == 200, policy.text
    assert policy.json()["organization_enabled"] is True
    assert policy.json()["allowed_modes"] == ["advisor"]
    assert policy.json()["max_credit_budget"] == 5
    assert policy.json()["allow_file_uploads"] is False
    blocked = await client.post(
        f"/api/v1/projects/{project['id']}/ai/conversations", headers=auth, json={"mode": "agent"},
    )
    assert blocked.status_code == 422
