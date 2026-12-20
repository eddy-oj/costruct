from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.billing_catalog_seed import ensure_billing_catalog
from app.database import SessionLocal
from app.grant_project_access import grant_project_administrator_access
from app.models import Organization, OrganizationMembership, Project, ProjectMembership, User
from app.security import hash_password


async def test_grant_project_access_is_idempotent_and_preserves_project_owner():
    async with SessionLocal() as session:
        owner = User(email="owner@example.com", display_name="Owner", password_hash=hash_password("owner-password"))
        member = User(email="member@example.com", display_name="Member", password_hash=hash_password("member-password"))
        session.add_all([owner, member])
        await session.flush()
        await ensure_billing_catalog(session, "test")
        organization = Organization(name="Existing workspace", plan_key="team", plan_source="manual")
        session.add(organization)
        await session.flush()
        session.add(OrganizationMembership(organization_id=organization.id, user_id=owner.id, role="owner"))
        project = Project(
            name="Existing project", owner_id=owner.id, organization_id=organization.id
        )
        session.add(project)
        await session.commit()
        project_id = project.id
        owner_id = owner.id

    first = await grant_project_administrator_access(" MEMBER@example.com ", project_id)
    second = await grant_project_administrator_access("member@example.com", project_id)
    assert first == second
    assert first["organization_role"] == "administrator"
    assert first["project_role"] == "administrator"

    async with SessionLocal() as session:
        project = await session.get(Project, project_id)
        organization_count = await session.scalar(select(func.count(OrganizationMembership.id)))
        project_count = await session.scalar(select(func.count(ProjectMembership.id)))
    assert project.owner_id == owner_id
    assert organization_count == 2
    assert project_count == 1


async def test_grant_project_access_rejects_unknown_accounts():
    with pytest.raises(ValueError, match="No existing account"):
        await grant_project_administrator_access("missing@example.com", uuid4())


async def test_grant_project_access_cannot_bypass_editor_seat_entitlements():
    async with SessionLocal() as session:
        owner = User(email="free-owner@example.com", display_name="Owner", password_hash=hash_password("owner-password"))
        member = User(email="free-member@example.com", display_name="Member", password_hash=hash_password("member-password"))
        session.add_all([owner, member])
        await session.flush()
        await ensure_billing_catalog(session, "test")
        organization = Organization(name="Free workspace")
        session.add(organization)
        await session.flush()
        session.add(OrganizationMembership(organization_id=organization.id, user_id=owner.id, role="owner"))
        project = Project(name="Free project", owner_id=owner.id, organization_id=organization.id)
        session.add(project)
        await session.commit()
        project_id = project.id

    with pytest.raises(HTTPException) as denied:
        await grant_project_administrator_access("free-member@example.com", project_id)
    assert denied.value.status_code == 403
    assert denied.value.detail["code"] == "editor_seat_limit_reached"

    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(ProjectMembership.id))) == 0
        assert await session.scalar(select(func.count(OrganizationMembership.id))) == 1
