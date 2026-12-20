from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..content_access import effective_permission, require_content_permission
from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..events import next_project_sequence
from ..models import (
    Board,
    BpmnDefinition,
    CanvasEdge,
    CanvasNode,
    ModelObject,
    Project,
    ProjectDocument,
    ProjectVersion,
    User,
)
from ..schemas import BoardGuideDelete, BoardGuidePut
from ..websocket_manager import connections

router = APIRouter(prefix="/projects", tags=["board-guides"])


async def board_semantic_digest(session: AsyncSession, board: Board) -> str:
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board.id,
        CanvasNode.deleted_at.is_(None),
    ).order_by(CanvasNode.id)))
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
    ).order_by(CanvasEdge.id)))
    payload = {
        "board": {"id": str(board.id), "name": board.name},
        "nodes": [{
            "id": str(item.id),
            "model_object_id": str(item.model_object_id) if item.model_object_id else None,
            "source_model_object_id": str(item.source_model_object_id) if item.source_model_object_id else None,
            "node_type": item.node_type,
            "label": item.label,
            "style": item.style,
            "payload": item.payload,
            "parent_node_id": str(item.parent_node_id) if item.parent_node_id else None,
        } for item in nodes],
        "edges": [{
            "id": str(item.id),
            "model_object_id": str(item.model_object_id) if item.model_object_id else None,
            "source_node_id": str(item.source_node_id) if item.source_node_id else None,
            "target_node_id": str(item.target_node_id) if item.target_node_id else None,
            "label": item.label,
            "directed": item.directed,
            "style": item.style,
        } for item in edges],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _node_label(node: CanvasNode) -> str:
    if isinstance(node.label, dict):
        return str(node.label.get("text") or node.node_type)
    return str(node.label or node.node_type)


def guide_content_digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


async def resolve_references(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    references: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for reference in references:
        kind = reference.get("type")
        result: dict[str, Any] = {**reference, "available": False, "label": "Unavailable reference", "status": None}
        if kind == "board" and reference.get("board_id"):
            board_id = UUID(str(reference["board_id"]))
            if await effective_permission(session, project_id, user.id, "board", board_id) != "none":
                board = await session.scalar(select(Board).where(Board.id == board_id, Board.project_id == project_id, Board.deleted_at.is_(None)))
                if board:
                    result.update(available=True, label=board.name, status="current")
        elif kind == "board_node" and reference.get("board_id") and reference.get("node_id"):
            board_id = UUID(str(reference["board_id"]))
            if await effective_permission(session, project_id, user.id, "board", board_id) != "none":
                node = await session.scalar(select(CanvasNode).where(
                    CanvasNode.id == UUID(str(reference["node_id"])),
                    CanvasNode.board_id == board_id,
                    CanvasNode.deleted_at.is_(None),
                ))
                if node:
                    result.update(available=True, label=_node_label(node), status="current")
        elif kind == "model_object" and reference.get("model_object_id"):
            object_id = UUID(str(reference["model_object_id"]))
            if await effective_permission(session, project_id, user.id, "model_object", object_id) != "none":
                item = await session.scalar(select(ModelObject).where(
                    ModelObject.id == object_id, ModelObject.project_id == project_id, ModelObject.deleted_at.is_(None)
                ))
                if item:
                    result.update(available=True, label=item.name, status="current")
        elif kind == "definition_revision" and reference.get("definition_id") and reference.get("revision"):
            definition = await session.scalar(select(BpmnDefinition).where(
                BpmnDefinition.id == UUID(str(reference["definition_id"])),
                BpmnDefinition.project_id == project_id,
            ))
            if definition and await effective_permission(
                session, project_id, user.id, "model_object", definition.process_model_object_id
            ) != "none":
                item = await session.get(ModelObject, definition.process_model_object_id)
                referenced_revision = int(reference["revision"])
                if definition.revision == referenced_revision:
                    result.update(
                        available=True,
                        label=f"{item.name if item else 'BPMN definition'} - revision {referenced_revision}",
                        status="current",
                    )
                else:
                    from ..project_versions import reconstruct_version_state

                    versions = list(await session.scalars(select(ProjectVersion).where(
                        ProjectVersion.project_id == project_id,
                    ).order_by(ProjectVersion.sequence.desc())))
                    for version in versions:
                        state = await reconstruct_version_state(session, version)
                        row = state.get("sections", {}).get("bpmn_definitions", {}).get(str(definition.id))
                        if isinstance(row, dict) and row.get("revision") == referenced_revision:
                            result.update(
                                available=True,
                                label=f"{item.name if item else 'BPMN definition'} - revision {referenced_revision}",
                                status=f"saved in version {version.sequence}",
                            )
                            break
        elif kind == "project_version" and reference.get("project_version_id"):
            version = await session.scalar(select(ProjectVersion).where(
                ProjectVersion.id == UUID(str(reference["project_version_id"])), ProjectVersion.project_id == project_id
            ))
            if version:
                result.update(available=True, label=f"{version.label} - version {version.sequence}", status="saved")
        elif kind == "url" and reference.get("url"):
            parsed = urlparse(str(reference["url"]))
            if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}) or str(reference["url"]).startswith("/projects/"):
                result.update(available=True, label=parsed.hostname or "Project link", status="external")
        resolved.append(result)
    return resolved


async def guide_view(
    session: AsyncSession,
    guide: ProjectDocument,
    board: Board,
    user: User,
    *,
    include_content: bool,
) -> dict[str, Any]:
    current_digest = await board_semantic_digest(session, board)
    result: dict[str, Any] = {
        "id": str(guide.id),
        "project_id": str(guide.project_id),
        "board_id": str(board.id),
        "document_kind": "board_guide",
        "title": guide.title,
        "summary": guide.summary,
        "revision": guide.revision,
        "content_digest": guide.content_digest,
        "source_board_revision": guide.source_board_revision,
        "source_board_digest": guide.source_board_digest,
        "current_board_revision": board.revision,
        "current_board_digest": current_digest,
        # Camera, layer and pure layout changes can increment the board revision
        # without changing the meaning described by the guide. The semantic
        # digest includes names, identities, hierarchy and relationships, so it
        # is the authoritative freshness check.
        "freshness": "fresh" if guide.source_board_digest == current_digest else "stale",
        "references": await resolve_references(session, guide.project_id, user, guide.references or []),
        "created_by_id": str(guide.created_by_id),
        "updated_by_id": str(guide.updated_by_id),
        "created_at": guide.created_at.isoformat(),
        "updated_at": guide.updated_at.isoformat(),
    }
    if include_content:
        result["content"] = guide.content or ""
    return result


async def _board_for_user(session: AsyncSession, project_id: UUID, board_id: UUID, user: User, minimum: str) -> Board:
    board, _access = await require_content_permission(
        session, project_id, user, "board", board_id, "edit" if minimum == "edit" else "view"
    )
    return board


@router.get("/{project_id}/boards/{board_id}/guide")
async def get_board_guide(
    project_id: UUID,
    board_id: UUID,
    include_content: bool = Query(default=True),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user)
    board = await _board_for_user(session, project_id, board_id, user, "view")
    guide = await session.scalar(select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.board_id == board_id,
        ProjectDocument.document_kind == "board_guide",
        ProjectDocument.deleted_at.is_(None),
    ))
    if not guide:
        raise HTTPException(status_code=404, detail="Board guide not found")
    return await guide_view(session, guide, board, user, include_content=include_content)


@router.put("/{project_id}/boards/{board_id}/guide")
async def put_board_guide(
    project_id: UUID,
    board_id: UUID,
    payload: BoardGuidePut,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_role(session, project_id, user, "editor")
    project = await session.scalar(select(Project).where(
        Project.id == project_id, Project.deleted_at.is_(None)
    ).with_for_update().execution_options(populate_existing=True))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    await _board_for_user(session, project_id, board_id, user, "edit")
    board = await session.scalar(select(Board).where(
        Board.id == board_id, Board.project_id == project_id, Board.deleted_at.is_(None)
    ).with_for_update().execution_options(populate_existing=True))
    if not board:
        raise HTTPException(status_code=404, detail="Content resource not found")
    guide = await session.scalar(select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.board_id == board_id,
        ProjectDocument.document_kind == "board_guide",
        ProjectDocument.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True))
    if board.revision != payload.expected_board_revision:
        raise HTTPException(status_code=409, detail={
            "code": "board_guide_board_conflict",
            "message": "The board changed while this guide was being edited.",
            "current_board_revision": board.revision,
            "current_guide_revision": guide.revision if guide else None,
        })
    if guide and payload.expected_guide_revision != guide.revision:
        raise HTTPException(status_code=409, detail={
            "code": "board_guide_revision_conflict",
            "message": "The guide changed while this draft was open.",
            "current_board_revision": board.revision,
            "current_guide_revision": guide.revision,
        })
    if not guide and payload.expected_guide_revision is not None:
        raise HTTPException(status_code=409, detail={
            "code": "board_guide_missing_conflict",
            "message": "The guide no longer exists.",
            "current_board_revision": board.revision,
            "current_guide_revision": None,
        })
    references = [item.model_dump(mode="json", exclude_none=True) for item in payload.references]
    digest = await board_semantic_digest(session, board)
    created = guide is None
    if guide is None:
        guide = ProjectDocument(
            project_id=project_id,
            document_kind="board_guide",
            board_id=board_id,
            model_object_id=None,
            title=payload.title.strip(),
            summary=payload.summary.strip(),
            content=payload.content,
            references=references,
            revision=1,
            content_digest=guide_content_digest(payload.content),
            source_board_revision=board.revision,
            source_board_digest=digest,
            created_by_id=user.id,
            updated_by_id=user.id,
        )
        session.add(guide)
    else:
        guide.title = payload.title.strip()
        guide.summary = payload.summary.strip()
        guide.content = payload.content
        guide.references = references
        guide.revision += 1
        guide.content_digest = guide_content_digest(payload.content)
        guide.source_board_revision = board.revision
        guide.source_board_digest = digest
        guide.updated_by_id = user.id
    await session.flush()
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="board_guide.created" if created else "board_guide.updated",
        entity_type="board_guide", entity_id=guide.id,
        data={"board_id": str(board.id), "guide_revision": guide.revision, "source_board_revision": board.revision},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(guide)
    await connections.broadcast(project_id, {
        "type": "board_guide.created" if created else "board_guide.updated",
        "projectId": str(project_id), "projectSequence": sequence,
        "actorId": str(user.id), "entityType": "board_guide", "entityId": str(guide.id),
        "boardId": str(board.id), "guideRevision": guide.revision,
    })
    return await guide_view(session, guide, board, user, include_content=True)


@router.delete("/{project_id}/boards/{board_id}/guide", status_code=status.HTTP_204_NO_CONTENT)
async def delete_board_guide(
    project_id: UUID,
    board_id: UUID,
    payload: BoardGuideDelete,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    await require_project_role(session, project_id, user, "editor")
    board = await _board_for_user(session, project_id, board_id, user, "edit")
    guide = await session.scalar(select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.board_id == board_id,
        ProjectDocument.document_kind == "board_guide",
        ProjectDocument.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True))
    if not guide:
        raise HTTPException(status_code=404, detail="Board guide not found")
    if board.revision != payload.expected_board_revision or guide.revision != payload.expected_guide_revision:
        raise HTTPException(status_code=409, detail={
            "code": "board_guide_delete_conflict",
            "message": "The board or guide changed before deletion.",
            "current_board_revision": board.revision,
            "current_guide_revision": guide.revision,
        })
    guide.deleted_at = datetime.now(timezone.utc)
    guide.updated_by_id = user.id
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="board_guide.deleted", entity_type="board_guide", entity_id=guide.id,
        data={"board_id": str(board.id), "guide_revision": guide.revision},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "board_guide.deleted", "projectId": str(project_id),
        "projectSequence": sequence, "actorId": str(user.id),
        "entityType": "board_guide", "entityId": str(guide.id), "boardId": str(board.id),
    })
    return Response(status_code=status.HTTP_204_NO_CONTENT)
