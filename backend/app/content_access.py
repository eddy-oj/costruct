from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .dependencies import ROLE_LEVEL, project_role
from .models import (
    Board,
    BoardFolder,
    ContentAccessGrant,
    ContentAccessPolicy,
    ModelObject,
    ModelObjectFolder,
    Project,
    ProjectMembership,
    User,
)

ContentResourceKind = Literal["board", "board_folder", "model_object_folder", "model_object"]
ContentPermission = Literal["none", "view", "edit"]
PERMISSION_LEVEL = {"none": -1, "view": 0, "edit": 1}


@dataclass(frozen=True)
class EffectiveContentAccess:
    permission: ContentPermission
    project_role: str | None
    policy: ContentAccessPolicy | None
    bypass: bool = False


async def resource_record(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
):
    model = {
        "board": Board,
        "board_folder": BoardFolder,
        "model_object_folder": ModelObjectFolder,
        "model_object": ModelObject,
    }[resource_type]
    resource = await session.get(model, resource_id)
    if not resource or resource.project_id != project_id or getattr(resource, "deleted_at", None):
        raise HTTPException(status_code=404, detail="Content resource not found")
    return resource


async def _folder_chain(
    session: AsyncSession,
    model: type[BoardFolder] | type[ModelObjectFolder],
    folder_id: UUID | None,
) -> list[UUID]:
    result: list[UUID] = []
    seen: set[UUID] = set()
    current_id = folder_id
    while current_id and current_id not in seen:
        seen.add(current_id)
        folder = await session.get(model, current_id)
        if folder is None:
            break
        result.append(folder.id)
        current_id = folder.parent_folder_id
    return result


async def resource_policy_candidates(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> list[tuple[str, UUID]]:
    resource = await resource_record(session, project_id, resource_type, resource_id)
    candidates: list[tuple[str, UUID]] = [(resource_type, resource_id)]
    if resource_type == "board":
        candidates.extend(
            ("board_folder", item)
            for item in await _folder_chain(session, BoardFolder, resource.folder_id)
        )
    elif resource_type == "board_folder":
        candidates.extend(
            ("board_folder", item)
            for item in (await _folder_chain(session, BoardFolder, resource.parent_folder_id))
        )
    elif resource_type == "model_object":
        candidates.extend(
            ("model_object_folder", item)
            for item in await _folder_chain(session, ModelObjectFolder, resource.folder_id)
        )
    elif resource_type == "model_object_folder":
        candidates.extend(
            ("model_object_folder", item)
            for item in (await _folder_chain(session, ModelObjectFolder, resource.parent_folder_id))
        )
    return candidates


async def nearest_policy(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> ContentAccessPolicy | None:
    for candidate_type, candidate_id in await resource_policy_candidates(
        session, project_id, resource_type, resource_id
    ):
        policy = await session.scalar(
            select(ContentAccessPolicy).where(
                ContentAccessPolicy.project_id == project_id,
                ContentAccessPolicy.resource_type == candidate_type,
                ContentAccessPolicy.resource_id == candidate_id,
            )
        )
        if policy is not None:
            return policy
    return None


def project_role_permission(role: str | None) -> ContentPermission:
    if role is None:
        return "none"
    return "edit" if ROLE_LEVEL.get(role, -1) >= ROLE_LEVEL["editor"] else "view"


async def effective_content_access(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> EffectiveContentAccess:
    role = await project_role(session, project_id, user_id)
    if role is None:
        return EffectiveContentAccess("none", None, None)
    if ROLE_LEVEL.get(role, -1) >= ROLE_LEVEL["administrator"]:
        return EffectiveContentAccess("edit", role, None, bypass=True)
    policy = await nearest_policy(session, project_id, resource_type, resource_id)
    ceiling = project_role_permission(role)
    if policy is None:
        return EffectiveContentAccess(ceiling, role, None)
    grant = await session.scalar(
        select(ContentAccessGrant).where(
            ContentAccessGrant.policy_id == policy.id,
            ContentAccessGrant.user_id == user_id,
        )
    )
    granted: ContentPermission = grant.permission if grant else "none"  # type: ignore[assignment]
    permission: ContentPermission = (
        granted
        if PERMISSION_LEVEL[granted] <= PERMISSION_LEVEL[ceiling]
        else ceiling
    )
    return EffectiveContentAccess(permission, role, policy)


async def effective_permission(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> ContentPermission:
    return (await effective_content_access(
        session, project_id, user_id, resource_type, resource_id
    )).permission


async def require_content_permission(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    resource_type: ContentResourceKind,
    resource_id: UUID,
    minimum: Literal["view", "edit"] = "view",
):
    resource = await resource_record(session, project_id, resource_type, resource_id)
    access = await effective_content_access(
        session, project_id, user.id, resource_type, resource_id
    )
    if access.permission == "none":
        raise HTTPException(status_code=404, detail="Content resource not found")
    if PERMISSION_LEVEL[access.permission] < PERMISSION_LEVEL[minimum]:
        raise HTTPException(
            status_code=403,
            detail={"code": "content_access_read_only", "required": minimum},
        )
    return resource, access


async def require_access_manager(
    session: AsyncSession, project_id: UUID, user: User
) -> str:
    role = await project_role(session, project_id, user.id)
    if role is None or ROLE_LEVEL.get(role, -1) < ROLE_LEVEL["administrator"]:
        raise HTTPException(status_code=403, detail="Project administrator access required")
    return role


async def resource_label(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> str:
    resource = await resource_record(session, project_id, resource_type, resource_id)
    return str(resource.name)


async def project_owner_id(session: AsyncSession, project_id: UUID) -> UUID:
    project = await session.get(Project, project_id)
    if project is None or project.deleted_at:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.owner_id


async def materialize_inherited_restrictions(
    session: AsyncSession, project_id: UUID, actor_id: UUID
) -> None:
    """Freeze inherited restrictions before a version restore changes folders."""
    members = list((await session.execute(
        select(ProjectMembership.user_id, ProjectMembership.role).where(
            ProjectMembership.project_id == project_id
        )
    )).all())
    resources: list[tuple[ContentResourceKind, UUID]] = [
        *(('board', item) for item in await session.scalars(select(Board.id).where(
            Board.project_id == project_id, Board.deleted_at.is_(None)
        ))),
        *(('model_object', item) for item in await session.scalars(select(ModelObject.id).where(
            ModelObject.project_id == project_id, ModelObject.deleted_at.is_(None)
        ))),
    ]
    for resource_type, resource_id in resources:
        inherited = await nearest_policy(session, project_id, resource_type, resource_id)
        if inherited is None or (
            inherited.resource_type == resource_type and inherited.resource_id == resource_id
        ):
            continue
        permissions = {
            user_id: await effective_permission(
                session, project_id, user_id, resource_type, resource_id
            )
            for user_id, role in members
            if ROLE_LEVEL.get(role, -1) < ROLE_LEVEL["administrator"]
        }
        policy = ContentAccessPolicy(
            project_id=project_id,
            resource_type=resource_type,
            resource_id=resource_id,
            created_by_id=actor_id,
            updated_by_id=actor_id,
        )
        session.add(policy)
        await session.flush()
        for user_id, permission in permissions.items():
            if permission != "none":
                session.add(ContentAccessGrant(
                    policy_id=policy.id, user_id=user_id, permission=permission
                ))
    await session.flush()
