from __future__ import annotations

import argparse
import asyncio
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select

from .database import SessionLocal
from .entitlements import enforce_project_member_capacity, lock_project_collaboration_boundary
from .models import OrganizationMembership, PlatformAuditEvent, ProjectMembership, User


async def grant_project_administrator_access(email: str, project_id: UUID) -> dict[str, str]:
    """Idempotently grant an existing active account access to a project's workspace."""
    normalized_email = email.strip().casefold()
    if not normalized_email:
        raise ValueError("An account email address is required")

    async with SessionLocal() as session:
        user = await session.scalar(
            select(User).where(func.lower(User.email) == normalized_email)
        )
        if user is None:
            raise ValueError(f"No existing account matches {normalized_email}")
        if not user.is_active:
            raise ValueError(f"The account {normalized_email} is suspended")

        try:
            project, _organization = await lock_project_collaboration_boundary(session, project_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise ValueError(f"No active project matches {project_id}") from exc
            raise
        user = await session.scalar(
            select(User).where(User.id == user.id, User.is_active.is_(True)).with_for_update()
        )
        if user is None:
            raise ValueError(f"The account {normalized_email} is suspended")

        if project.owner_id != user.id:
            await enforce_project_member_capacity(
                session,
                project,
                user.email,
                "administrator",
                prospective_user_id=user.id,
            )

        organization_membership = await session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == project.organization_id,
            OrganizationMembership.user_id == user.id,
        ).with_for_update())
        if organization_membership is None:
            organization_membership = OrganizationMembership(
                organization_id=project.organization_id, user_id=user.id, role="administrator"
            )
            session.add(organization_membership)
            await session.flush()
            session.add(PlatformAuditEvent(
                actor_id=None,
                event_type="organization.member_bootstrapped",
                entity_type="organization_membership",
                entity_id=organization_membership.id,
                data={
                    "organization_id": str(project.organization_id),
                    "user_id": str(user.id),
                    "role": "administrator",
                    "reason": "existing project access grant",
                },
            ))
        elif organization_membership.role == "member":
            organization_membership.role = "administrator"

        if project.owner_id != user.id:
            project_membership = await session.scalar(select(ProjectMembership).where(
                ProjectMembership.project_id == project.id,
                ProjectMembership.user_id == user.id,
            ).with_for_update())
            if project_membership is None:
                project_membership = ProjectMembership(
                    project_id=project.id, user_id=user.id, role="administrator"
                )
                session.add(project_membership)
                await session.flush()
                session.add(PlatformAuditEvent(
                    actor_id=None,
                    event_type="project.member_bootstrapped",
                    entity_type="project_membership",
                    entity_id=project_membership.id,
                    data={
                        "project_id": str(project.id),
                        "user_id": str(user.id),
                        "role": "administrator",
                        "reason": "existing project access grant",
                    },
                ))
            elif project_membership.role != "administrator":
                project_membership.role = "administrator"

        await session.commit()
        return {
            "email": user.email,
            "user_id": str(user.id),
            "organization_id": str(project.organization_id),
            "organization_role": organization_membership.role,
            "project_id": str(project.id),
            "project_role": "owner" if project.owner_id == user.id else "administrator",
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Grant an existing Costruct account administrator access to a project and its workspace."
    )
    parser.add_argument("--email", required=True)
    parser.add_argument("--project-id", required=True, type=UUID)
    arguments = parser.parse_args()
    result = asyncio.run(grant_project_administrator_access(arguments.email, arguments.project_id))
    print(
        f"{result['email']}: {result['organization_role']} of workspace "
        f"{result['organization_id']}; {result['project_role']} of project {result['project_id']}"
    )


if __name__ == "__main__":
    main()
