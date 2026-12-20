from __future__ import annotations

import secrets
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import ProjectMembership, User
from .security import hash_password


PENDING_PROJECT_USER_DOMAIN = "pending.project-user.invalid"


def is_pending_project_user(user: User) -> bool:
    return user.email.casefold().endswith(f"@{PENDING_PROJECT_USER_DOMAIN}")


def project_user_email(user: User) -> str:
    return "" if is_pending_project_user(user) else user.email


async def ensure_named_project_user(
    session: AsyncSession,
    *,
    project_id: UUID,
    display_name: str,
    role: str = "viewer",
) -> tuple[User, ProjectMembership, bool]:
    """Resolve a project user by display name or create an email-pending placeholder."""
    if role != "viewer":
        raise ValueError("Named project-user placeholders may only be created as viewers")
    normalized = " ".join(display_name.split())[:160]
    memberships = (await session.execute(
        select(ProjectMembership, User)
        .join(User, User.id == ProjectMembership.user_id)
        .where(ProjectMembership.project_id == project_id)
    )).all()
    for membership, user in memberships:
        if user.display_name.strip().casefold() == normalized.casefold():
            return user, membership, False

    user = User(
        email=f"project-user-{uuid4().hex}@{PENDING_PROJECT_USER_DOMAIN}",
        display_name=normalized,
        password_hash=hash_password(secrets.token_urlsafe(48)),
        is_active=True,
    )
    session.add(user)
    await session.flush()
    membership = ProjectMembership(project_id=project_id, user_id=user.id, role=role)
    session.add(membership)
    await session.flush()
    return user, membership, True
