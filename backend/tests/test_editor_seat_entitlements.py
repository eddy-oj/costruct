from __future__ import annotations

import re
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select

from app.database import SessionLocal
from app.entitlements import EDITOR_SEAT_ENFORCEMENT_POLICY, organization_editor_seat_identities
from app.models import Organization, OrganizationSubscription, ProjectInvitation, ProjectMembership, User


async def register(client: AsyncClient, email: str) -> dict[str, str]:
    response = await client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "strong-test-password",
        "display_name": email.split("@", 1)[0],
    })
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def create_project(client: AsyncClient, auth: dict[str, str], name: str = "Seat project") -> dict:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": name, "description": ""},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def set_plan(organization_id: str, plan_key: str, plan_source: str = "manual") -> None:
    async with SessionLocal() as session:
        organization = await session.get(Organization, UUID(organization_id))
        assert organization is not None
        organization.plan_key = plan_key
        organization.plan_source = plan_source
        await session.commit()


async def set_paid_team_seats(organization_id: str, seats: int) -> None:
    """A Stripe-backed hosted Team paying for ``seats`` editor seats."""
    await set_plan(organization_id, "team", "stripe")
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(organization_id),
            mode="test",
            plan_key="team",
            status="active",
            stripe_subscription_id=f"sub_seats_{organization_id}",
            seat_quantity=seats,
        ))
        await session.commit()


async def noop_email(_recipient: str, _subject: str, _text: str) -> None:
    return None


def invitation_token(message: str) -> str:
    match = re.search(r"(invite_[A-Za-z0-9_-]+)", message)
    assert match is not None
    return match.group(1)


async def test_free_and_pro_are_owner_only_and_block_role_promotion(client: AsyncClient):
    owner_auth = await register(client, "seat-owner@example.com")
    member_auth = await register(client, "seat-member@example.com")
    project = await create_project(client, owner_auth)

    blocked = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=owner_auth,
        json={"email": "seat-member@example.com", "role": "editor"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == {
        "code": "editor_seat_limit_reached",
        "message": (
            "The Evaluation plan includes one editor. Invite this person as a viewer "
            "(viewers are unlimited on paid plans), or move to Team for more editors."
        ),
        "plan_key": "free",
        "used_seats": 1,
        "limit": 1,
        "policy": EDITOR_SEAT_ENFORCEMENT_POLICY,
    }

    viewer = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=owner_auth,
        json={"email": "seat-member@example.com", "role": "viewer"},
    )
    assert viewer.status_code == 201, viewer.text
    promoted = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{viewer.json()['id']}",
        headers=owner_auth,
        json={"role": "administrator"},
    )
    assert promoted.status_code == 403

    await set_plan(project["organization_id"], "pro")
    still_blocked = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{viewer.json()['id']}",
        headers=owner_auth,
        json={"role": "editor"},
    )
    assert still_blocked.status_code == 403
    assert still_blocked.json()["detail"]["plan_key"] == "pro"
    assert (await client.get(f"/api/v1/projects/{project['id']}", headers=member_auth)).status_code == 200


async def test_team_pending_invitations_are_unique_org_wide_and_tenth_editor_is_last(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr("app.routers.invitations.send_account_email", noop_email)
    owner_auth = await register(client, "pending-seat-owner@example.com")
    first = await create_project(client, owner_auth, "First")
    await set_paid_team_seats(first["organization_id"], 10)
    second = await create_project(client, owner_auth, "Second")

    # Ten paid seats cover the owner plus nine more editors.
    for index in range(9):
        response = await client.post(
            f"/api/v1/projects/{first['id']}/invitations",
            headers=owner_auth,
            json={"email": f"pending-editor-{index}@example.com", "role": "editor"},
        )
        assert response.status_code == 201, response.text

    duplicate_identity = await client.post(
        f"/api/v1/projects/{second['id']}/invitations",
        headers=owner_auth,
        json={"email": "PENDING-EDITOR-0@example.com", "role": "administrator"},
    )
    assert duplicate_identity.status_code == 201, duplicate_identity.text

    eleventh = await client.post(
        f"/api/v1/projects/{second['id']}/invitations",
        headers=owner_auth,
        json={"email": "pending-editor-9@example.com", "role": "editor"},
    )
    assert eleventh.status_code == 403
    assert eleventh.json()["detail"]["used_seats"] == 10
    assert eleventh.json()["detail"]["limit"] == 10
    assert "All 10 editor seats this workspace pays for are in use" in eleventh.json()["detail"]["message"]


async def test_team_membership_seats_dedupe_users_across_projects(client: AsyncClient):
    owner_auth = await register(client, "direct-seat-owner@example.com")
    first = await create_project(client, owner_auth, "First")
    await set_paid_team_seats(first["organization_id"], 10)
    second = await create_project(client, owner_auth, "Second")
    for index in range(10):
        await register(client, f"direct-editor-{index}@example.com")

    first_editor = await client.post(
        f"/api/v1/projects/{first['id']}/memberships",
        headers=owner_auth,
        json={"email": "direct-editor-0@example.com", "role": "editor"},
    )
    assert first_editor.status_code == 201, first_editor.text
    repeated_editor = await client.post(
        f"/api/v1/projects/{second['id']}/memberships",
        headers=owner_auth,
        json={"email": "direct-editor-0@example.com", "role": "administrator"},
    )
    assert repeated_editor.status_code == 201, repeated_editor.text

    for index in range(1, 9):
        response = await client.post(
            f"/api/v1/projects/{first['id']}/memberships",
            headers=owner_auth,
            json={"email": f"direct-editor-{index}@example.com", "role": "editor"},
        )
        assert response.status_code == 201, response.text

    over_allowance = await client.post(
        f"/api/v1/projects/{second['id']}/memberships",
        headers=owner_auth,
        json={"email": "direct-editor-9@example.com", "role": "administrator"},
    )
    assert over_allowance.status_code == 403
    async with SessionLocal() as session:
        identities, owner_ids = await organization_editor_seat_identities(
            session, UUID(first["organization_id"])
        )
    assert len(identities) + len(owner_ids) == 10


async def test_invitation_acceptance_rechecks_entitlement_and_downgrade_removes_edit_access(
    client: AsyncClient,
    monkeypatch,
):
    delivered: list[str] = []

    async def capture(_recipient: str, _subject: str, text: str) -> None:
        delivered.append(text)

    monkeypatch.setattr("app.routers.invitations.send_account_email", capture)
    owner_auth = await register(client, "accept-seat-owner@example.com")
    project = await create_project(client, owner_auth)
    await set_plan(project["organization_id"], "team")
    invited = await client.post(
        f"/api/v1/projects/{project['id']}/invitations",
        headers=owner_auth,
        json={"email": "accept-seat-editor@example.com", "role": "editor"},
    )
    assert invited.status_code == 201, invited.text
    token = invitation_token(delivered[-1])
    member_auth = await register(client, "accept-seat-editor@example.com")

    await set_plan(project["organization_id"], "free", "system")
    rejected = await client.post("/api/v1/invitations/accept", headers=member_auth, json={"token": token})
    assert rejected.status_code == 403
    async with SessionLocal() as session:
        invitation = await session.get(ProjectInvitation, UUID(invited.json()["id"]))
        membership = await session.scalar(select(ProjectMembership).where(
            ProjectMembership.project_id == UUID(project["id"]),
        ))
        assert invitation is not None and invitation.accepted_at is None
        assert membership is None

    await set_plan(project["organization_id"], "team")
    accepted = await client.post("/api/v1/invitations/accept", headers=member_auth, json={"token": token})
    assert accepted.status_code == 200, accepted.text
    await set_plan(project["organization_id"], "free", "system")

    readable = await client.get(f"/api/v1/projects/{project['id']}", headers=member_auth)
    assert readable.status_code == 200
    denied_edit = await client.post(
        f"/api/v1/projects/{project['id']}/model-objects",
        headers=member_auth,
        json={
            "name": "Blocked item",
            "icon": "x",
            "node_shape": "rectangle",
            "fill_color": "#112233",
            "border_color": "#445566",
            "text_color": "#ddeeff",
        },
    )
    assert denied_edit.status_code == 403


async def test_enterprise_is_unlimited_only_as_an_explicit_custom_entitlement(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr("app.routers.invitations.send_account_email", noop_email)
    owner_auth = await register(client, "enterprise-seat-owner@example.com")
    project = await create_project(client, owner_auth)
    await set_plan(project["organization_id"], "enterprise", "system")
    unentitled = await client.post(
        f"/api/v1/projects/{project['id']}/invitations",
        headers=owner_auth,
        json={"email": "enterprise-editor-0@example.com", "role": "editor"},
    )
    assert unentitled.status_code == 403

    await set_plan(project["organization_id"], "enterprise", "manual")
    for index in range(7):
        response = await client.post(
            f"/api/v1/projects/{project['id']}/invitations",
            headers=owner_auth,
            json={"email": f"enterprise-editor-{index}@example.com", "role": "administrator"},
        )
        assert response.status_code == 201, response.text


async def test_revoked_stripe_team_state_fails_closed(client: AsyncClient):
    owner_auth = await register(client, "revoked-seat-owner@example.com")
    await register(client, "revoked-seat-editor@example.com")
    project = await create_project(client, owner_auth)
    await set_plan(project["organization_id"], "team", "stripe")
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(project["organization_id"]),
            mode="test",
            plan_key="team",
            status="canceled",
            stripe_subscription_id="sub_revoked_seat_test",
        ))
        await session.commit()

    blocked = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=owner_auth,
        json={"email": "revoked-seat-editor@example.com", "role": "editor"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["limit"] == 1


async def test_active_stripe_team_state_entitles_the_included_seats(client: AsyncClient):
    owner_auth = await register(client, "active-stripe-seat-owner@example.com")
    member_auth = await register(client, "active-stripe-seat-editor@example.com")
    project = await create_project(client, owner_auth)
    await set_plan(project["organization_id"], "team", "stripe")
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(project["organization_id"]),
            mode="test",
            plan_key="team",
            status="active",
            stripe_subscription_id="sub_active_seat_test",
        ))
        await session.commit()

    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=owner_auth,
        json={"email": "active-stripe-seat-editor@example.com", "role": "editor"},
    )
    assert membership.status_code == 201, membership.text
    editable = await client.post(
        f"/api/v1/projects/{project['id']}/model-objects",
        headers=member_auth,
        json={
            "name": "Entitled item",
            "icon": "x",
            "node_shape": "rectangle",
            "fill_color": "#112233",
            "border_color": "#445566",
            "text_color": "#ddeeff",
        },
    )
    assert editable.status_code == 201, editable.text


async def test_legacy_over_capacity_team_keeps_existing_roles_but_blocks_new_identities(
    client: AsyncClient,
):
    owner_auth = await register(client, "legacy-seat-owner@example.com")
    first = await create_project(client, owner_auth, "Legacy first")
    await set_paid_team_seats(first["organization_id"], 10)
    second = await create_project(client, owner_auth, "Legacy second")
    editor_auth: dict[str, str] | None = None
    for index in range(11):
        auth = await register(client, f"legacy-editor-{index}@example.com")
        if index == 0:
            editor_auth = auth

    async with SessionLocal() as session:
        editor_rows = list(await session.scalars(select(User).where(
            User.email.in_([f"legacy-editor-{index}@example.com" for index in range(10)])
        )))
        assert len(editor_rows) == 10
        session.add_all([
            ProjectMembership(project_id=UUID(first["id"]), user_id=editor.id, role="editor")
            for editor in editor_rows
        ])
        await session.commit()

    assert editor_auth is not None
    existing_editor = await client.post(
        f"/api/v1/projects/{second['id']}/memberships",
        headers=owner_auth,
        json={"email": "legacy-editor-0@example.com", "role": "administrator"},
    )
    assert existing_editor.status_code == 201, existing_editor.text
    new_identity = await client.post(
        f"/api/v1/projects/{second['id']}/memberships",
        headers=owner_auth,
        json={"email": "legacy-editor-10@example.com", "role": "editor"},
    )
    assert new_identity.status_code == 403
    assert new_identity.json()["detail"]["used_seats"] == 11
    still_effective = await client.post(
        f"/api/v1/projects/{first['id']}/model-objects",
        headers=editor_auth,
        json={
            "name": "Legacy entitled item",
            "icon": "x",
            "node_shape": "rectangle",
            "fill_color": "#112233",
            "border_color": "#445566",
            "text_color": "#ddeeff",
        },
    )
    assert still_effective.status_code == 201, still_effective.text


async def test_team_has_no_editor_cap_beyond_paid_seats(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr("app.routers.invitations.send_account_email", noop_email)
    owner_auth = await register(client, "large-team-owner@example.com")
    project = await create_project(client, owner_auth)
    # An administrator-granted Team has no plan cap: 60 editors all fit.
    await set_plan(project["organization_id"], "team")
    for index in range(59):
        response = await client.post(
            f"/api/v1/projects/{project['id']}/invitations",
            headers=owner_auth,
            json={"email": f"large-team-editor-{index}@example.com", "role": "editor"},
        )
        assert response.status_code == 201, response.text
    viewer = await client.post(
        f"/api/v1/projects/{project['id']}/invitations",
        headers=owner_auth,
        json={"email": "large-team-viewer@example.com", "role": "viewer"},
    )
    assert viewer.status_code == 201, viewer.text


async def test_self_hosted_subscription_never_unlocks_hosted_editors(client: AsyncClient):
    owner_auth = await register(client, "self-hosted-seat-owner@example.com")
    await register(client, "self-hosted-seat-editor@example.com")
    project = await create_project(client, owner_auth)
    await set_plan(project["organization_id"], "team", "stripe")
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=UUID(project["organization_id"]),
            mode="test",
            plan_key="team",
            deployment_type="self_hosted",
            status="active",
            stripe_subscription_id="sub_self_hosted_seat_test",
        ))
        await session.commit()

    blocked = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=owner_auth,
        json={"email": "self-hosted-seat-editor@example.com", "role": "editor"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["limit"] == 1
