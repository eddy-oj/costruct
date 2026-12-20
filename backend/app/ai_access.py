from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import OrganizationMembership, Project, ProjectMembership


@dataclass(frozen=True)
class EffectiveAIAccess:
    ai_enabled: bool
    goal_enabled: bool
    restriction_source: str | None
    organization_ai_enabled: bool
    organization_goal_enabled: bool
    project_ai_enabled: bool
    project_goal_enabled: bool


async def effective_member_ai_access(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
) -> EffectiveAIAccess:
    project = await session.scalar(select(Project).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    ))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    organization_membership = await session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == project.organization_id,
        OrganizationMembership.user_id == user_id,
    ))
    project_membership = await session.scalar(select(ProjectMembership).where(
        ProjectMembership.project_id == project_id,
        ProjectMembership.user_id == user_id,
    ))
    organization_ai = organization_membership.ai_enabled if organization_membership else True
    organization_goal = organization_membership.goal_enabled if organization_membership else True
    project_ai = project_membership.ai_enabled if project_membership else True
    project_goal = project_membership.goal_enabled if project_membership else True
    ai_enabled = organization_ai and project_ai
    goal_enabled = ai_enabled and organization_goal and project_goal
    source = None
    if not organization_ai or not organization_goal:
        source = "organization"
    elif not project_ai or not project_goal:
        source = "project"
    return EffectiveAIAccess(
        ai_enabled=ai_enabled,
        goal_enabled=goal_enabled,
        restriction_source=source,
        organization_ai_enabled=organization_ai,
        organization_goal_enabled=organization_goal,
        project_ai_enabled=project_ai,
        project_goal_enabled=project_goal,
    )


async def require_member_ai_access(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    *,
    goal: bool = False,
) -> EffectiveAIAccess:
    access = await effective_member_ai_access(session, project_id, user_id)
    allowed = access.goal_enabled if goal else access.ai_enabled
    if not allowed:
        capability = "Goal" if goal else "AI"
        raise HTTPException(status_code=403, detail={
            "code": "goal_access_blocked" if goal else "ai_access_blocked",
            "message": f"{capability} access is blocked for this member.",
            "restriction_source": access.restriction_source,
        })
    return access
