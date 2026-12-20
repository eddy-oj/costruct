from __future__ import annotations

import hashlib
import json
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .content_access import effective_permission
from .content_access_bulk import effective_model_object_permissions
from .database import SessionLocal
from .domain_specialists import apply_specialist_operation
from .domain_specialists.board_folders import OrganizeBoardFolders
from .domain_specialists.item_folders import OrganizeItemFolders
from .domain_specialists.operations import (
    DomainConflictError,
    DomainPermissionError,
)
from .mcp_content import write_mcp_mutation
from .model_objects import AESTHETIC_MODEL_OBJECT_TYPES
from .models import Board, BoardFolder, ModelObject, ModelObjectFolder


def _state_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


async def _board_folder_state(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
) -> dict[str, Any]:
    folders = list(await session.scalars(
        select(BoardFolder).where(BoardFolder.project_id == project_id).order_by(
            BoardFolder.sort_order, BoardFolder.name, BoardFolder.id
        )
    ))
    boards = list(await session.scalars(
        select(Board).where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ).order_by(Board.name, Board.id)
    ))
    folders = [
        folder for folder in folders
        if await effective_permission(
            session, project_id, user_id, "board_folder", folder.id
        ) != "none"
    ]
    boards = [
        board for board in boards
        if await effective_permission(session, project_id, user_id, "board", board.id) != "none"
    ]
    visible_folder_ids = {folder.id for folder in folders}
    return {
        "folders": [{
            "id": str(folder.id),
            "name": folder.name,
            "parentFolderId": (
                str(folder.parent_folder_id)
                if folder.parent_folder_id in visible_folder_ids else None
            ),
            "sortOrder": folder.sort_order,
        } for folder in folders],
        "assignments": [{
            "id": str(board.id),
            "name": board.name,
            "folderId": str(board.folder_id) if board.folder_id in visible_folder_ids else None,
        } for board in boards],
    }


async def item_folder_state(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
) -> dict[str, Any]:
    folders = list(await session.scalars(
        select(ModelObjectFolder).where(ModelObjectFolder.project_id == project_id).order_by(
            ModelObjectFolder.sort_order, ModelObjectFolder.name, ModelObjectFolder.id
        )
    ))
    items = list(await session.scalars(
        select(ModelObject).where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
        ).order_by(ModelObject.object_type, ModelObject.name, ModelObject.id)
    ))
    folders = [
        folder for folder in folders
        if await effective_permission(
            session, project_id, user_id, "model_object_folder", folder.id
        ) != "none"
    ]
    permissions = await effective_model_object_permissions(
        session, project_id, user_id, {item.id for item in items},
    )
    items = [item for item in items if permissions.get(item.id, "none") != "none"]
    visible_folder_ids = {folder.id for folder in folders}
    return {
        "folders": [{
            "id": str(folder.id),
            "name": folder.name,
            "parentFolderId": (
                str(folder.parent_folder_id)
                if folder.parent_folder_id in visible_folder_ids else None
            ),
            "rootGroup": folder.root_group,
            "sortOrder": folder.sort_order,
        } for folder in folders],
        "assignments": [{
            "id": str(item.id),
            "name": item.name,
            "objectType": item.object_type,
            "folderId": str(item.folder_id) if item.folder_id in visible_folder_ids else None,
        } for item in items],
    }


async def read_project_folders(
    project_id: UUID,
    user_id: UUID,
    *,
    surface: Literal["boards", "items"],
    cursor: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    if cursor < 0:
        raise ValueError("cursor must be zero or greater")
    if limit < 1 or limit > 200:
        raise ValueError("limit must be between 1 and 200")
    async with SessionLocal() as session:
        state = (
            await _board_folder_state(session, project_id, user_id)
            if surface == "boards"
            else await item_folder_state(session, project_id, user_id)
        )
    assignments = state["assignments"]
    page = assignments[cursor:cursor + limit]
    return {
        "surface": surface,
        "folders": state["folders"],
        "assignments": page,
        "totalAssignments": len(assignments),
        "nextCursor": cursor + len(page) if cursor + len(page) < len(assignments) else None,
        "stateSha256": _state_sha256(state),
    }


def validate_board_folder_payload(payload: dict[str, Any]) -> dict[str, Any]:
    expected = str(payload.get("expected_state_sha256") or "").strip()
    if not expected.startswith("sha256:") or len(expected) != 71:
        raise ValueError("expected_state_sha256 must be the exact SHA-256 returned by read_project_folders")
    semantic = OrganizeBoardFolders.model_validate({
        "folders": payload.get("folders"),
        "assignments": payload.get("assignments"),
    })
    return {
        "expected_state_sha256": expected,
        **semantic.model_dump(mode="json"),
    }


def validate_item_folder_payload(payload: dict[str, Any]) -> dict[str, Any]:
    expected = str(payload.get("expected_state_sha256") or "").strip()
    if not expected.startswith("sha256:") or len(expected) != 71:
        raise ValueError("expected_state_sha256 must be the exact SHA-256 returned by read_project_folders")
    semantic = OrganizeItemFolders.model_validate({
        "folders": payload.get("folders"),
        "assignments": payload.get("assignments"),
    })
    return {
        "expected_state_sha256": expected,
        **semantic.model_dump(mode="json"),
    }


async def _require_edit(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    kind: Literal["board", "board_folder", "model_object", "model_object_folder"],
    resource_id: UUID,
) -> None:
    if await effective_permission(session, project_id, user_id, kind, resource_id) != "edit":
        raise DomainPermissionError("a folder or assigned resource is unavailable or read-only")


async def apply_board_folder_change_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    validated = validate_board_folder_payload(payload)
    current = await _board_folder_state(session, project_id, user_id)
    current_sha = _state_sha256(current)
    if current_sha != validated["expected_state_sha256"]:
        raise DomainConflictError(
            f"stale board-folder state: expected {validated['expected_state_sha256']}, current {current_sha}"
        )
    existing = list(await session.scalars(
        select(BoardFolder).where(BoardFolder.project_id == project_id).with_for_update()
    ))
    by_id = {folder.id: folder for folder in existing}
    by_name = {folder.name.casefold(): folder for folder in existing}
    for spec in validated["folders"]:
        folder = by_id.get(UUID(spec["existing_folder_id"])) if spec.get("existing_folder_id") else None
        folder = folder or by_name.get(spec["name"].casefold())
        if folder is not None:
            await _require_edit(session, project_id, user_id, "board_folder", folder.id)
    for assignment in validated["assignments"]:
        await _require_edit(
            session, project_id, user_id, "board", UUID(assignment["board_id"])
        )
    specialist_payload = {
        key: value for key, value in validated.items() if key != "expected_state_sha256"
    }
    result = await apply_specialist_operation(
        session,
        project_id=project_id,
        user_id=user_id,
        operation="organize_board_folders",
        payload=specialist_payload,
    )
    next_state = await _board_folder_state(session, project_id, user_id)
    result["stateSha256"] = _state_sha256(next_state)
    return result


async def apply_item_folder_change_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    validated = validate_item_folder_payload(payload)
    current = await item_folder_state(session, project_id, user_id)
    current_sha = _state_sha256(current)
    if current_sha != validated["expected_state_sha256"]:
        raise DomainConflictError(
            f"stale item-folder state: expected {validated['expected_state_sha256']}, current {current_sha}"
        )
    specialist_payload = {
        key: value for key, value in validated.items() if key != "expected_state_sha256"
    }
    result = await apply_specialist_operation(
        session,
        project_id=project_id,
        user_id=user_id,
        operation="organize_item_folders",
        payload=specialist_payload,
    )
    next_state = await item_folder_state(session, project_id, user_id)
    result["stateSha256"] = _state_sha256(next_state)
    return result


async def organize_board_folders(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    validated = validate_board_folder_payload(payload)

    async def mutation(session: AsyncSession) -> dict[str, Any]:
        return await apply_board_folder_change_in_session(
            session, project_id=project_id, user_id=user_id, payload=validated
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="organize_board_folders",
        idempotency_key=idempotency_key,
        payload=validated,
        mutation=mutation,
    )


async def organize_item_folders(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    validated = validate_item_folder_payload(payload)

    async def mutation(session: AsyncSession) -> dict[str, Any]:
        return await apply_item_folder_change_in_session(
            session, project_id=project_id, user_id=user_id, payload=validated
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="organize_item_folders",
        idempotency_key=idempotency_key,
        payload=validated,
        mutation=mutation,
    )
