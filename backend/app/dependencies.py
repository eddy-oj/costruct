from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .database import get_session
from .entitlements import EDITOR_ROLES, organization_allows_nonowner_editors
from .models import OrganizationMembership, Project, ProjectMembership, User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)
ROLE_LEVEL = {"viewer": 0, "editor": 1, "administrator": 2, "owner": 3}


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> User:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    try:
        payload = decode_token(credentials.credentials, "access")
        user_id = UUID(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token") from None
    user = await session.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive user")
    return user


async def require_platform_admin(
    user: User = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> User:
    if not user.is_platform_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Platform administrator access required")
    if not settings.platform_admin_mfa_required:
        return user
    if not user.mfa_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_setup_required"})
    try:
        payload = decode_token(credentials.credentials if credentials else "", "access")
        verified_at = datetime.fromtimestamp(int(payload["mfa_at"]), timezone.utc)
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, OSError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_required"}) from None
    if verified_at <= datetime.now(timezone.utc) - timedelta(minutes=10):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_required"})
    return user


async def project_role(session: AsyncSession, project_id: UUID, user_id: UUID) -> str | None:
    project = await session.scalar(select(Project).where(Project.id == project_id, Project.deleted_at.is_(None)))
    if not project:
        return None
    if project.owner_id == user_id:
        return "owner"
    assigned_role = await session.scalar(
        select(ProjectMembership.role).where(
            ProjectMembership.project_id == project_id,
            ProjectMembership.user_id == user_id,
        )
    )
    if assigned_role in EDITOR_ROLES and not await organization_allows_nonowner_editors(
        session, project.organization_id
    ):
        return "viewer"
    return assigned_role


async def require_project_role(
    session: AsyncSession, project_id: UUID, user: User, minimum: str = "viewer"
) -> str:
    role = await project_role(session, project_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if ROLE_LEVEL.get(role, -1) < ROLE_LEVEL[minimum]:
        raise HTTPException(status_code=403, detail="Insufficient project permission")
    return role


async def organization_project_role(
    session: AsyncSession, project_id: UUID, user_id: UUID
) -> str | None:
    """Return the user's organisation role for a live project, if any."""
    return await session.scalar(
        select(OrganizationMembership.role)
        .join(Project, Project.organization_id == OrganizationMembership.organization_id)
        .where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
            OrganizationMembership.user_id == user_id,
        )
    )


async def project_access_roles(
    session: AsyncSession, project_id: UUID, user_id: UUID
) -> tuple[str | None, str | None]:
    """Return explicit project access and workspace administration roles separately."""
    return (
        await project_role(session, project_id, user_id),
        await organization_project_role(session, project_id, user_id),
    )


async def require_project_roster_access(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    *,
    manage: bool = False,
) -> tuple[str | None, str | None]:
    """Authorize roster inspection or management without granting project content access.

    Every explicit project member may inspect the roster. Project owners/admins and
    organisation owners/admins may mutate it. An organisation administrator who is
    not a project member therefore has access-management rights only.
    """
    project_access, organization_access = await project_access_roles(
        session, project_id, user.id
    )
    organization_admin = organization_access in {"owner", "administrator"}
    project_admin = ROLE_LEVEL.get(project_access or "", -1) >= ROLE_LEVEL["administrator"]
    allowed = (project_admin or organization_admin) if manage else (
        project_access is not None or organization_admin
    )
    if not allowed:
        raise HTTPException(status_code=404, detail="Project not found")
    return project_access, organization_access
