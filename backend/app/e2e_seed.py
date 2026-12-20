"""Add the second authenticated identity required by isolated collaboration tests."""

from __future__ import annotations

import asyncio
import os

from sqlalchemy import select

from .database import SessionLocal
from .models import Organization, OrganizationMembership, Project, ProjectMembership, User
from .security import hash_password


async def seed_e2e_collaborator() -> None:
    if not os.environ.get("E2E_DATABASE_URL"):
        raise RuntimeError("E2E_DATABASE_URL is required for the collaboration seed")
    async with SessionLocal() as session:
        owner = await session.scalar(select(User).where(User.email == "demo@example.com"))
        project = await session.scalar(select(Project).where(Project.owner_id == owner.id)) if owner else None
        if owner is None or project is None:
            raise RuntimeError("Run app.seed before app.e2e_seed")
        organization = await session.get(Organization, project.organization_id)
        if organization is None:
            raise RuntimeError("Seeded organization was not found")
        organization.entitlement_override_plan_key = "team"
        organization.entitlement_override_reason = "E2E seeded entitlement"
        collaborator = await session.scalar(select(User).where(User.email == "collaborator@example.com"))
        if collaborator is None:
            collaborator = User(
                email="collaborator@example.com",
                display_name="Realtime Collaborator",
                password_hash=hash_password("collaborator-password"),
                first_run_welcome_status="viewed",
                canvas_tour_status="viewed",
                canvas_view_mode="2d",
            )
            session.add(collaborator)
            await session.flush()
        if not await session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization.id,
            OrganizationMembership.user_id == collaborator.id,
        )):
            session.add(OrganizationMembership(
                organization_id=organization.id,
                user_id=collaborator.id,
                role="member",
            ))
        if not await session.scalar(select(ProjectMembership).where(
            ProjectMembership.project_id == project.id,
            ProjectMembership.user_id == collaborator.id,
        )):
            session.add(ProjectMembership(
                project_id=project.id,
                user_id=collaborator.id,
                role="editor",
            ))
        await session.commit()


if __name__ == "__main__":
    asyncio.run(seed_e2e_collaborator())
