from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..content_access import (
    ContentResourceKind,
    effective_content_access,
    effective_permission,
    nearest_policy,
    project_role_permission,
    require_access_manager,
    resource_label,
    resource_policy_candidates,
    resource_record,
)
from ..database import get_session
from ..dependencies import ROLE_LEVEL, get_current_user
from ..events import next_project_sequence
from ..models import (
    Board,
    BoardFolder,
    CanvasNode,
    ContentAccessGrant,
    ContentAccessPolicy,
    ModelObject,
    ModelObjectFolder,
    Project,
    ProjectMembership,
    User,
)
from ..schemas import ContentAccessPolicyUpdate, MixedVisibilityPreview
from ..websocket_manager import connections

router = APIRouter(prefix="/projects", tags=["content-access"])
RESOURCE_TYPES = {"board", "board_folder", "model_object_folder"}


def checked_resource_type(value: str) -> ContentResourceKind:
    if value not in RESOURCE_TYPES:
        raise HTTPException(status_code=404, detail="Content resource not found")
    return value  # type: ignore[return-value]


async def project_users(session: AsyncSession, project_id: UUID) -> list[tuple[User, str]]:
    project = await session.get(Project, project_id)
    if project is None or project.deleted_at:
        raise HTTPException(status_code=404, detail="Project not found")
    owner = await session.get(User, project.owner_id)
    rows = (await session.execute(
        select(User, ProjectMembership.role)
        .join(ProjectMembership, ProjectMembership.user_id == User.id)
        .where(ProjectMembership.project_id == project_id, User.is_active.is_(True))
        .order_by(User.display_name, User.email)
    )).all()
    result = [(user, role) for user, role in rows if user.id != project.owner_id]
    return ([(owner, "owner")] if owner and owner.is_active else []) + result


async def direct_policy(
    session: AsyncSession, project_id: UUID, resource_type: str, resource_id: UUID
) -> ContentAccessPolicy | None:
    return await session.scalar(select(ContentAccessPolicy).where(
        ContentAccessPolicy.project_id == project_id,
        ContentAccessPolicy.resource_type == resource_type,
        ContentAccessPolicy.resource_id == resource_id,
    ))


async def access_view(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> dict:
    resource = await resource_record(session, project_id, resource_type, resource_id)
    policy = await direct_policy(session, project_id, resource_type, resource_id)
    inherited = None if policy else await nearest_policy(session, project_id, resource_type, resource_id)
    grants = {
        item.user_id: item.permission
        for item in await session.scalars(
            select(ContentAccessGrant).where(ContentAccessGrant.policy_id == policy.id)
        )
    } if policy else {}
    members = []
    for member, role in await project_users(session, project_id):
        effective = await effective_content_access(
            session, project_id, member.id, resource_type, resource_id
        )
        members.append({
            "user_id": str(member.id),
            "display_name": member.display_name,
            "email": member.email,
            "project_role": role,
            "permission": "edit" if role in {"owner", "administrator"} else grants.get(member.id, "none"),
            "effective_permission": effective.permission,
            "fixed": role in {"owner", "administrator"},
        })
    return {
        "project_id": str(project_id),
        "resource_type": resource_type,
        "resource_id": str(resource.id),
        "resource_name": str(resource.name),
        "mode": "restricted" if policy else "inherit",
        "inherited_from": ({
            "resource_type": inherited.resource_type,
            "resource_id": str(inherited.resource_id),
        } if inherited else None),
        "members": members,
    }


async def subtree_resources(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
) -> tuple[set[UUID], set[UUID], set[UUID]]:
    """Return affected board ids, model-object ids, and folder ids."""
    await resource_record(session, project_id, resource_type, resource_id)
    if resource_type == "board":
        return {resource_id}, set(), set()
    if resource_type == "board_folder":
        folders = list(await session.scalars(select(BoardFolder).where(BoardFolder.project_id == project_id)))
        children: dict[UUID, list[UUID]] = defaultdict(list)
        for folder in folders:
            if folder.parent_folder_id:
                children[folder.parent_folder_id].append(folder.id)
        folder_ids, pending = {resource_id}, [resource_id]
        while pending:
            current = pending.pop()
            for child in children[current]:
                if child not in folder_ids:
                    folder_ids.add(child)
                    pending.append(child)
        board_ids = set(await session.scalars(select(Board.id).where(
            Board.project_id == project_id,
            Board.folder_id.in_(folder_ids),
            Board.deleted_at.is_(None),
        )))
        return board_ids, set(), folder_ids
    folders = list(await session.scalars(select(ModelObjectFolder).where(
        ModelObjectFolder.project_id == project_id
    )))
    children = defaultdict(list)
    for folder in folders:
        if folder.parent_folder_id:
            children[folder.parent_folder_id].append(folder.id)
    folder_ids, pending = {resource_id}, [resource_id]
    while pending:
        current = pending.pop()
        for child in children[current]:
            if child not in folder_ids:
                folder_ids.add(child)
                pending.append(child)
    object_ids = set(await session.scalars(select(ModelObject.id).where(
        ModelObject.project_id == project_id,
        ModelObject.folder_id.in_(folder_ids),
        ModelObject.deleted_at.is_(None),
    )))
    board_ids = set(await session.scalars(select(CanvasNode.board_id).where(
        CanvasNode.model_object_id.in_(object_ids),
        CanvasNode.deleted_at.is_(None),
    ))) if object_ids else set()
    return board_ids, object_ids, folder_ids


async def impact_view(
    session: AsyncSession,
    project_id: UUID,
    resource_type: ContentResourceKind,
    resource_id: UUID,
    payload: ContentAccessPolicyUpdate,
) -> dict:
    board_ids, object_ids, folder_ids = await subtree_resources(
        session, project_id, resource_type, resource_id
    )
    proposed = {grant.user_id: grant.permission for grant in payload.grants}
    affected_users = 0
    for member, role in await project_users(session, project_id):
        if ROLE_LEVEL.get(role, -1) >= ROLE_LEVEL["administrator"]:
            continue
        current = await effective_permission(session, project_id, member.id, resource_type, resource_id)
        if payload.mode == "inherit":
            continue
        grant = proposed.get(member.id, "none")
        ceiling = project_role_permission(role)
        next_permission = grant if grant == "none" or grant == ceiling or (grant == "view" and ceiling == "edit") else ceiling
        if next_permission != current:
            affected_users += 1
    return {
        "affected_user_count": affected_users,
        "affected_board_count": len(board_ids),
        "affected_item_count": len(object_ids),
        "affected_folder_count": len(folder_ids),
        "mixed_board_count": len(board_ids) if resource_type == "model_object_folder" else 0,
    }


@router.get("/{project_id}/content-access/{resource_type}/{resource_id}")
async def get_content_access(
    project_id: UUID,
    resource_type: str,
    resource_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_access_manager(session, project_id, user)
    return await access_view(session, project_id, checked_resource_type(resource_type), resource_id)


@router.post("/{project_id}/content-access/{resource_type}/{resource_id}/preview")
async def preview_content_access(
    project_id: UUID,
    resource_type: str,
    resource_id: UUID,
    payload: ContentAccessPolicyUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_access_manager(session, project_id, user)
    return await impact_view(
        session, project_id, checked_resource_type(resource_type), resource_id, payload
    )


@router.put("/{project_id}/content-access/{resource_type}/{resource_id}")
async def put_content_access(
    project_id: UUID,
    resource_type: str,
    resource_id: UUID,
    payload: ContentAccessPolicyUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    kind = checked_resource_type(resource_type)
    await require_access_manager(session, project_id, user)
    await resource_record(session, project_id, kind, resource_id)
    members = {member.id: role for member, role in await project_users(session, project_id)}
    seen: set[UUID] = set()
    for grant in payload.grants:
        if grant.user_id in seen or grant.user_id not in members:
            raise HTTPException(status_code=422, detail={"code": "invalid_access_grant"})
        seen.add(grant.user_id)
    policy = await direct_policy(session, project_id, kind, resource_id)
    if payload.mode == "inherit":
        if policy:
            await session.delete(policy)
    else:
        if policy is None:
            policy = ContentAccessPolicy(
                project_id=project_id,
                resource_type=kind,
                resource_id=resource_id,
                created_by_id=user.id,
                updated_by_id=user.id,
            )
            session.add(policy)
            await session.flush()
        policy.updated_by_id = user.id
        await session.execute(delete(ContentAccessGrant).where(
            ContentAccessGrant.policy_id == policy.id
        ))
        for grant in payload.grants:
            if grant.permission == "none" or members[grant.user_id] in {"owner", "administrator"}:
                continue
            session.add(ContentAccessGrant(
                policy_id=policy.id,
                user_id=grant.user_id,
                permission=grant.permission,
            ))
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="content_access.changed",
        entity_type=kind,
        entity_id=resource_id,
        data={"mode": payload.mode, "grant_count": len(payload.grants)},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "content.access.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
    })
    return await access_view(session, project_id, kind, resource_id)


@router.post("/{project_id}/content-access/placement-preview")
async def preview_mixed_visibility(
    project_id: UUID,
    payload: MixedVisibilityPreview,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await resource_record(session, project_id, "board", payload.board_id)
    object_ids = set(payload.model_object_ids)
    for object_id in object_ids:
        await resource_record(session, project_id, "model_object", object_id)
    target_board_ids = set(payload.target_board_ids)
    for board_id in target_board_ids:
        await resource_record(session, project_id, "board", board_id)
    affected: set[UUID] = set()
    for member, role in await project_users(session, project_id):
        if ROLE_LEVEL.get(role, -1) >= ROLE_LEVEL["administrator"]:
            continue
        if await effective_permission(session, project_id, member.id, "board", payload.board_id) == "none":
            continue
        if any(
            await effective_permission(session, project_id, member.id, "model_object", object_id) == "none"
            for object_id in object_ids
        ) or any(
            await effective_permission(session, project_id, member.id, "board", board_id) == "none"
            for board_id in target_board_ids
        ):
            affected.add(member.id)
    return {"warning": bool(affected), "affected_user_count": len(affected)}
