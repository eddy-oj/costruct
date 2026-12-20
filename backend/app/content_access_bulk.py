from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .content_access import (
    PERMISSION_LEVEL,
    ContentPermission,
    project_role_permission,
)
from .dependencies import ROLE_LEVEL, project_role
from .models import (
    Board,
    BoardFolder,
    ContentAccessGrant,
    ContentAccessPolicy,
    ModelObject,
    ModelObjectFolder,
)


async def effective_board_permissions(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    resource_ids: set[UUID],
    *,
    role: str | None = None,
) -> dict[UUID, ContentPermission]:
    """Resolve board permissions in a fixed number of queries."""

    if not resource_ids:
        return {}
    resolved_role = role if role is not None else await project_role(
        session, project_id, user_id,
    )
    if resolved_role is None:
        return {resource_id: "none" for resource_id in resource_ids}
    if ROLE_LEVEL.get(resolved_role, -1) >= ROLE_LEVEL["administrator"]:
        return {resource_id: "edit" for resource_id in resource_ids}

    records = (await session.execute(select(Board.id, Board.folder_id).where(
        Board.project_id == project_id,
        Board.id.in_(resource_ids),
        Board.deleted_at.is_(None),
    ))).all()
    live_ids = {resource_id for resource_id, _folder_id in records}
    if not live_ids:
        return {resource_id: "none" for resource_id in resource_ids}
    folders = list(await session.scalars(select(BoardFolder).where(
        BoardFolder.project_id == project_id,
    )))
    folder_parents = {folder.id: folder.parent_folder_id for folder in folders}
    policies = list(await session.scalars(select(ContentAccessPolicy).where(
        ContentAccessPolicy.project_id == project_id,
        ContentAccessPolicy.resource_type.in_(["board", "board_folder"]),
    )))
    policy_by_resource = {
        (policy.resource_type, policy.resource_id): policy
        for policy in policies
    }
    policy_ids = [policy.id for policy in policies]
    grants = list(await session.scalars(select(ContentAccessGrant).where(
        ContentAccessGrant.policy_id.in_(policy_ids),
        ContentAccessGrant.user_id == user_id,
    ))) if policy_ids else []
    grant_by_policy = {grant.policy_id: grant.permission for grant in grants}
    ceiling = project_role_permission(resolved_role)
    result: dict[UUID, ContentPermission] = {
        resource_id: "none" for resource_id in resource_ids
    }
    for resource_id, folder_id in records:
        policy = policy_by_resource.get(("board", resource_id))
        seen: set[UUID] = set()
        while policy is None and folder_id is not None and folder_id not in seen:
            seen.add(folder_id)
            policy = policy_by_resource.get(("board_folder", folder_id))
            folder_id = folder_parents.get(folder_id)
        if policy is None:
            result[resource_id] = ceiling
            continue
        granted = grant_by_policy.get(policy.id, "none")
        result[resource_id] = (
            granted
            if PERMISSION_LEVEL[granted] <= PERMISSION_LEVEL[ceiling]
            else ceiling
        )
    return result


async def effective_model_object_permissions(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    resource_ids: set[UUID],
    *,
    role: str | None = None,
    refresh: bool = False,
    include_deleted: bool = False,
) -> dict[UUID, ContentPermission]:
    """Resolve many catalogue permissions without repeating project queries."""
    if not resource_ids:
        return {}
    resolved_role = role if role is not None else await project_role(
        session, project_id, user_id
    )
    if resolved_role is None:
        return {resource_id: "none" for resource_id in resource_ids}
    if ROLE_LEVEL.get(resolved_role, -1) >= ROLE_LEVEL["administrator"]:
        return {resource_id: "edit" for resource_id in resource_ids}

    records = (await session.execute(
        select(ModelObject.id, ModelObject.folder_id).where(
            ModelObject.project_id == project_id,
            ModelObject.id.in_(resource_ids),
            *(() if include_deleted else (ModelObject.deleted_at.is_(None),)),
        )
    )).all()
    folders = list(await session.scalars(select(ModelObjectFolder).where(
        ModelObjectFolder.project_id == project_id,
    ).execution_options(populate_existing=refresh)))
    folder_parents = {folder.id: folder.parent_folder_id for folder in folders}
    policies = list(await session.scalars(select(ContentAccessPolicy).where(
        ContentAccessPolicy.project_id == project_id,
        ContentAccessPolicy.resource_type.in_(["model_object", "model_object_folder"]),
    ).execution_options(populate_existing=refresh)))
    policy_by_resource = {
        (policy.resource_type, policy.resource_id): policy
        for policy in policies
    }
    policy_ids = [policy.id for policy in policies]
    grants = list(await session.scalars(select(ContentAccessGrant).where(
        ContentAccessGrant.policy_id.in_(policy_ids),
        ContentAccessGrant.user_id == user_id,
    ).execution_options(populate_existing=refresh))) if policy_ids else []
    grant_by_policy = {grant.policy_id: grant.permission for grant in grants}
    ceiling = project_role_permission(resolved_role)
    result: dict[UUID, ContentPermission] = {
        resource_id: "none" for resource_id in resource_ids
    }
    for resource_id, folder_id in records:
        policy = policy_by_resource.get(("model_object", resource_id))
        seen: set[UUID] = set()
        while policy is None and folder_id is not None and folder_id not in seen:
            seen.add(folder_id)
            policy = policy_by_resource.get(("model_object_folder", folder_id))
            folder_id = folder_parents.get(folder_id)
        if policy is None:
            result[resource_id] = ceiling
            continue
        granted = grant_by_policy.get(policy.id, "none")
        result[resource_id] = (
            granted
            if PERMISSION_LEVEL[granted] <= PERMISSION_LEVEL[ceiling]
            else ceiling
        )
    return result


async def require_model_object_edit_permissions(session: AsyncSession, project_id: UUID,
    user_id: UUID, resource_ids: set[UUID], *, include_deleted: bool = False) -> None:
    """Authorize one locked writer's complete target set without per-row IO.

    Explicit receipt replay may include tombstones, still checking current
    folder/policy grants. Ordinary writes remain live-only by default.
    No result is cached or shared across requests. Existence/scope checks also
    apply to administrators, matching require_content_permission's ordering.
    """
    if not resource_ids:
        return
    from fastapi import HTTPException
    present = set(await session.scalars(select(ModelObject.id).where(
        ModelObject.project_id == project_id, ModelObject.id.in_(resource_ids),
        *(() if include_deleted else (ModelObject.deleted_at.is_(None),)))))
    if present != resource_ids:
        raise HTTPException(status_code=404, detail="Content resource not found")
    permissions = await effective_model_object_permissions(session,project_id,user_id,resource_ids,refresh=True,include_deleted=include_deleted)
    for resource_id in sorted(resource_ids,key=str):
        permission = permissions.get(resource_id,"none")
        if permission == "none":
            raise HTTPException(status_code=404,detail="Content resource not found")
        if PERMISSION_LEVEL[permission] < PERMISSION_LEVEL["edit"]:
            raise HTTPException(status_code=403,detail={"code":"content_access_read_only","required":"edit"})
