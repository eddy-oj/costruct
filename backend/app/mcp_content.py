from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .board_revisions import BoardRevisionConflict, claim_board_revision
from .canvas_edge_geometry import infer_node_border_endpoints
from .canvas_placement import (
    CanvasPlacementPolicy,
    CanvasRect,
    resolve_board_placement,
)
from .canvas_relationships import (
    VISUAL_GROUP_CREATION_DISABLED,
    is_visual_group_payload,
    relationship_neighborhood,
    relationship_views,
)
from .canvas_semantics import (
    canvas_node_semantics,
    is_model_object_placement,
    semantic_payload_for_placement,
)
from .content_access import effective_permission
from .content_links import CONTENT_LINKS_KEY, MAX_CONTENT_LINKS, canonicalize_content_links, readable_content_links, validate_content_link_targets, visible_content_links
from .database import SessionLocal
from .domain_specialists.registry import (
    assert_generic_model_object_type,
    is_managed_model_object_type,
)
from .definition_sync import DefinitionSyncError, pin_definition_placement
from .events import next_project_sequence
from .model_objects import (
    AESTHETIC_MODEL_OBJECT_TYPES,
    create_model_object,
    model_object_view,
)
from .models import (
    Board,
    BpmnDefinition,
    CanvasEdge,
    CanvasNode,
    DefinitionIdentity,
    DefinitionRevision,
    DefinitionSource,
    IdempotencyRecord,
    ModelObject,
    Project,
    ProjectDocument,
    Task,
    Timeline,
    TimelineTask,
    User,
)
from .routers.boards import (
    board_view,
    bpmn_process_root,
    edge_view,
    node_view,
    require_bpmn_root_write,
)
from .serialization import model_dict
from .websocket_manager import connections

NODE_TYPES = {
    "rect", "circle", "icon", "image", "text", "code", "container",
}
BPMN_CONTENT_TYPES = {
    "bpmnStartEvent", "bpmnTask", "bpmnIntermediateEvent", "bpmnEndEvent",
    "bpmnGateway", "bpmnDataObject", "bpmnAnnotation",
}
MCP_CANONICAL_BPMN_PAYLOAD_KEYS = frozenset({
    "bpmn_kind",
    "bpmn_profile",
    "bpmn_process_container_id",
    "bpmn_semantic_key",
})


def _bpmn_node_size(node_type: str) -> tuple[float, float]:
    if node_type in {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnEndEvent"}:
        return 64, 64
    if node_type == "bpmnGateway":
        return 80, 80
    if node_type == "bpmnDataObject":
        return 100, 120
    if node_type == "bpmnAnnotation":
        return 180, 100
    return 160, 90


def _bpmn_node_style(node_type: str) -> dict[str, Any]:
    stroke = "#28c76f" if node_type == "bpmnStartEvent" else "#f59e0b" if node_type == "bpmnGateway" else "#2647ff"
    return {
        "fill": "#15130e" if node_type == "bpmnAnnotation" else "#ffffff",
        "stroke": stroke,
        "textColor": "#e9e3d6" if node_type == "bpmnAnnotation" else "#15130e",
        "headerFill": "#15130e",
    }


def _uuid(value: str, label: str) -> UUID:
    try:
        return UUID(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a valid UUID") from None


async def _project(
    session: AsyncSession,
    project_id: UUID,
    *,
    lock: bool = False,
) -> Project:
    query = select(Project).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    project = await session.scalar(query)
    if not project:
        raise ValueError("Project not found")
    return project


async def _board(
    session: AsyncSession,
    project_id: UUID,
    board_id: str,
    *,
    lock: bool = False,
) -> Board:
    query = select(Board).where(Board.id == _uuid(board_id, "board_id"))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    board = await session.scalar(query)
    if not board or board.deleted_at is not None or board.project_id != project_id:
        raise ValueError("Board not found in this project")
    return board


async def _writable_board(
    session: AsyncSession,
    project_id: UUID,
    board_id: str,
) -> Board:
    """Lock and claim a Board after its Project serialization boundary."""

    board = await _board(session, project_id, board_id, lock=True)
    try:
        return await claim_board_revision(
            session,
            board_id=board.id,
            project_id=project_id,
            expected_revision=board.revision,
        )
    except BoardRevisionConflict as error:  # pragma: no cover - Project lock invariant
        raise ValueError("Board revision changed during the MCP mutation") from error


async def _definition_backed_root(
    session: AsyncSession,
    *,
    project_id: UUID,
    node: CanvasNode,
) -> CanvasNode | None:
    root = await bpmn_process_root(session, node)
    if root is None or root.model_object_id is None:
        return None
    definition_id = await session.scalar(select(BpmnDefinition.id).where(
        BpmnDefinition.project_id == project_id,
        BpmnDefinition.process_model_object_id == root.model_object_id,
    ))
    return root if definition_id is not None else None


async def _belongs_to_bpmn_process(session: AsyncSession, node: CanvasNode) -> bool:
    if node.node_type.startswith("bpmn"):
        return True
    parent_id = node.parent_node_id
    seen: set[UUID] = set()
    while parent_id and parent_id not in seen:
        seen.add(parent_id)
        parent = await session.get(CanvasNode, parent_id)
        if parent is None or parent.deleted_at is not None:
            return False
        if parent.node_type == "bpmnContainer":
            return True
        parent_id = parent.parent_node_id
    return False


def _generic_connection_style(value: dict[str, Any] | None, *, semantic: bool) -> dict[str, Any]:
    if value is not None and not isinstance(value, dict):
        raise ValueError("style must be an object")
    style = dict(value or {})
    if any(not isinstance(key, str) for key in style):
        raise ValueError("style keys must be strings")
    if any(key.startswith("bpmn") for key in style):
        raise ValueError("BPMN connector fields can only be authored through the BPMN graph API")
    if style.get("orgChartReporting") is True or style.get("hierarchyRelationship") is True:
        raise ValueError("Specialist relationship fields require their specialist authoring API")
    if not semantic and style.get("semanticRelationship") is True:
        raise ValueError("Use connect_model_objects for a semantic relationship")
    if not style:
        style = {"stroke": "#004fbd", "strokeWidth": 2}
    if semantic:
        style["semanticRelationship"] = True
    return style


async def _normative_owned_model_object(
    session: AsyncSession,
    *,
    project_id: UUID,
    model_object_id: UUID,
) -> bool:
    if await session.scalar(select(BpmnDefinition.id).where(
        BpmnDefinition.project_id == project_id,
        BpmnDefinition.process_model_object_id == model_object_id,
    )) is not None:
        return True
    placements = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.model_object_id == model_object_id,
        CanvasNode.deleted_at.is_(None),
    )))
    for placement in placements:
        if await _definition_backed_root(
            session,
            project_id=project_id,
            node=placement,
        ) is not None:
            return True
    return False


_ROADMAP_DOCUMENT_MARKER = re.compile(
    r"^<!-- costruct-managed:mcp-roadmap:v1:([A-Za-z0-9][A-Za-z0-9._:-]{0,79}):progress -->"
)


async def get_project_context(project_id: UUID, user_id: UUID | None = None) -> dict[str, Any]:
    """Return compact discovery context; large catalogues have dedicated tools."""

    async with SessionLocal() as session:
        project = await _project(session, project_id)
        boards = list(await session.scalars(
            select(Board).where(Board.project_id == project_id, Board.deleted_at.is_(None)).order_by(Board.updated_at.desc())
        ))
        from .models import BoardFolder
        board_folders = list(await session.scalars(
            select(BoardFolder).where(BoardFolder.project_id == project_id).order_by(
                BoardFolder.sort_order, BoardFolder.name
            )
        ))
        if user_id is not None:
            boards = [board for board in boards if await effective_permission(session, project_id, user_id, "board", board.id) != "none"]
            board_folders = [folder for folder in board_folders if await effective_permission(session, project_id, user_id, "board_folder", folder.id) != "none"]
        object_ids = list(await session.scalars(select(ModelObject.id).where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
            ModelObject.object_type != "dbmlTableContract",
        )))
        documents = list(await session.scalars(select(ProjectDocument).where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
        )))
        if user_id is not None:
            object_ids = [
                object_id for object_id in object_ids
                if await effective_permission(session, project_id, user_id, "model_object", object_id) != "none"
            ]
            documents = [
                document for document in documents
                if not document.model_object_id
                or await effective_permission(
                    session, project_id, user_id, "model_object", document.model_object_id,
                ) != "none"
            ]
        object_count = len(object_ids)
        document_count = len(documents)
        roadmap_documents = list(await session.scalars(
            select(ProjectDocument).where(
                ProjectDocument.project_id == project_id,
                ProjectDocument.document_kind == "ordinary",
                ProjectDocument.deleted_at.is_(None),
                ProjectDocument.content.startswith(
                    "<!-- costruct-managed:mcp-roadmap:v1:", autoescape=True,
                ),
            ).order_by(ProjectDocument.id)
        ))
        roadmap_title_by_key: dict[str, str] = {}
        for document in roadmap_documents:
            match = _ROADMAP_DOCUMENT_MARKER.match(document.content or "")
            if match:
                roadmap_title_by_key[match.group(1)] = document.title
        timelines = list(await session.scalars(select(Timeline).where(
            Timeline.project_id == project_id,
            Timeline.deleted_at.is_(None),
            Timeline.display_config["_costruct_mcp_roadmap"]["version"].as_integer() == 1,
        ).order_by(Timeline.id)))
        board_by_id = {str(board.id): board for board in boards}
        managed_roadmaps: list[dict[str, Any]] = []
        for timeline in timelines:
            marker = (
                timeline.display_config.get("_costruct_mcp_roadmap")
                if isinstance(timeline.display_config, dict) else None
            )
            if not isinstance(marker, dict) or marker.get("kind") != "timeline":
                continue
            roadmap_key = str(marker.get("roadmapKey") or "")
            board_id = str(marker.get("boardId") or "")
            registry = marker.get("registry") if isinstance(marker.get("registry"), dict) else {}
            board = board_by_id.get(board_id)
            managed_roadmaps.append({
                "roadmapKey": roadmap_key,
                "title": roadmap_title_by_key.get(roadmap_key, timeline.name),
                "boardId": board_id,
                "boardName": board.name if board else None,
                "timelineId": str(timeline.id),
                "timelineRevision": timeline.revision,
                "counts": {
                    "lanes": len(registry.get("lanes") or {}),
                    "tasks": len(registry.get("tasks") or {}),
                    "dependencies": len(registry.get("dependencies") or {}),
                },
            })
        return {
            "project": model_dict(project, "id", "name", "description", "owner_id", "created_at", "updated_at"),
            "counts": {
                "boards": len(boards),
                "modelObjects": object_count,
                "documents": document_count,
                "managedRoadmaps": len(managed_roadmaps),
            },
            "boards": [model_dict(
                item, "id", "project_id", "folder_id", "name", "revision", "updated_at",
            ) for item in boards],
            "boardFolders": [model_dict(
                item, "id", "project_id", "parent_folder_id", "name", "sort_order", "created_at", "updated_at"
            ) for item in board_folders],
            "managedRoadmaps": managed_roadmaps,
            "authoringModel": (
                "Model objects are canonical project identities. Canvas nodes are placements; the same "
                "model_object_id may be placed on the same or different boards many times. Visual-only "
                "shapes and connectors are not returned in the model object catalogue. A node's parent_node_id "
                "expresses automatic parent-child containment without a separate connector. Other "
                "edge labels express relationship intent and direction is returned explicitly."
            ),
        }


async def get_definition_role_catalogue(
    project_id: UUID,
    user_id: UUID | None = None,
) -> dict[str, Any]:
    """Return exact current Role Manager projection revisions for drift checks."""

    async with SessionLocal() as session:
        await _project(session, project_id)
        rows = (
            await session.execute(
                select(DefinitionSource, DefinitionIdentity, DefinitionRevision)
                .join(
                    DefinitionIdentity,
                    DefinitionIdentity.source_id == DefinitionSource.id,
                )
                .join(
                    DefinitionRevision,
                    DefinitionRevision.id == DefinitionIdentity.current_revision_id,
                )
                .where(
                    DefinitionSource.project_id == project_id,
                    DefinitionSource.deleted_at.is_(None),
                    DefinitionIdentity.project_id == project_id,
                )
                .order_by(DefinitionIdentity.semantic_key)
            )
        ).all()
        items = []
        for source, identity, revision in rows:
            payload = revision.payload if isinstance(revision.payload, dict) else {}
            if identity.definition_kind != "business_role":
                continue
            items.append(
                {
                    "source_id": str(source.id),
                    "source_state": source.state,
                    "source_verification_state": source.verification_state,
                    "role_binding_policy": source.role_binding_policy,
                    "identity_id": str(identity.id),
                    "definition_kind": identity.definition_kind,
                    "revision_id": str(revision.id),
                    "semantic_key": identity.semantic_key,
                    "canonical_name": identity.canonical_name,
                    "source_version": revision.source_version,
                    "semantic_digest": revision.semantic_digest,
                    "digest_contract_version": revision.digest_contract_version,
                    "verification_state": identity.verification_state,
                    "source_lifecycle": identity.source_lifecycle,
                    "tombstone": identity.tombstone,
                    "payload": payload,
                }
            )
        return {"items": items, "count": len(items)}


async def search_project_documents(
    project_id: UUID,
    query: str = "",
    model_object_id: str | None = None,
    user_id: UUID | None = None,
) -> list[dict[str, Any]]:
    clean_query = query.strip()
    if len(clean_query) > 200:
        raise ValueError("query must be at most 200 characters")
    async with SessionLocal() as session:
        statement = select(ProjectDocument).where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
        )
        if clean_query:
            statement = statement.where(
                ProjectDocument.title.icontains(clean_query, autoescape=True)
                | ProjectDocument.content.icontains(clean_query, autoescape=True)
            )
        if model_object_id:
            statement = statement.where(ProjectDocument.model_object_id == _uuid(model_object_id, "model_object_id"))
        documents = list(await session.scalars(statement.order_by(ProjectDocument.updated_at.desc()).limit(20)))
        from .mcp_documents import (
            managed_document_external_key,
            managed_document_sha256,
        )

        result: list[dict[str, Any]] = []
        for document in documents:
            if user_id is not None and document.model_object_id and await effective_permission(session, project_id, user_id, "model_object", document.model_object_id) == "none":
                continue
            external_key = managed_document_external_key(document)
            result.append({
                "id": str(document.id),
                "title": document.title,
                "modelObjectId": str(document.model_object_id) if document.model_object_id else None,
                "content": (document.content or "")[:12_000],
                "contentTruncated": len(document.content or "") > 12_000,
                "managedExternalKey": external_key,
                "contentSha256": (
                    managed_document_sha256(document, external_key) if external_key else None
                ),
                "updatedAt": document.updated_at.isoformat(),
            })
        return result


async def _model_object_usage_count(session: AsyncSession, item: ModelObject) -> int:
    node_count = await session.scalar(select(func.count(CanvasNode.id)).where(
        or_(CanvasNode.model_object_id == item.id, CanvasNode.source_model_object_id == item.id),
        CanvasNode.deleted_at.is_(None),
    )) or 0
    edge_count = await session.scalar(select(func.count(CanvasEdge.id)).where(
        CanvasEdge.model_object_id == item.id, CanvasEdge.deleted_at.is_(None),
    )) or 0
    schedule_count = await session.scalar(
        select(func.count(TimelineTask.id)).join(Task, Task.id == TimelineTask.task_id)
        .where(Task.model_object_id == item.id, Task.deleted_at.is_(None))
    ) or 0
    return node_count + edge_count + schedule_count


async def _model_object_placement_views(
    session: AsyncSession, item: ModelObject, user_id: UUID | None,
) -> list[dict[str, Any]]:
    rows = (await session.execute(
        select(CanvasNode, Board).join(Board, Board.id == CanvasNode.board_id).where(
            Board.project_id == item.project_id, Board.deleted_at.is_(None), CanvasNode.deleted_at.is_(None),
            or_(CanvasNode.model_object_id == item.id, CanvasNode.source_model_object_id == item.id),
        ).order_by(Board.name, CanvasNode.sort_order, CanvasNode.id)
    )).all()
    allowed_board_ids = {
        board.id for _, board in rows
        if user_id is None or await effective_permission(session, item.project_id, user_id, "board", board.id) != "none"
    }
    context_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id.in_(allowed_board_ids), CanvasNode.deleted_at.is_(None),
    ))) if allowed_board_ids else []
    visible_nodes = []
    for node in context_nodes:
        if user_id is not None and node.model_object_id and await effective_permission(session, item.project_id, user_id, "model_object", node.model_object_id) == "none":
            continue
        if user_id is not None and node.source_model_object_id and await effective_permission(session, item.project_id, user_id, "model_object", node.source_model_object_id) == "none":
            continue
        visible_nodes.append(node)
    visible_ids = {node.id for node in visible_nodes}
    changed = True
    while changed:
        retained = [node for node in visible_nodes if not node.parent_node_id or node.parent_node_id in visible_ids]
        next_ids = {node.id for node in retained}
        changed = next_ids != visible_ids
        visible_nodes, visible_ids = retained, next_ids
    nodes_by_id = {node.id: node for node in visible_nodes}

    def context(node: CanvasNode) -> tuple[CanvasNode | None, CanvasNode | None, CanvasNode | None]:
        process = pool = lane = None
        current: CanvasNode | None = node
        seen: set[UUID] = set()
        while current is not None and current.id not in seen:
            seen.add(current.id)
            if current.node_type == "bpmnContainer" and process is None: process = current
            elif current.node_type == "bpmnPool" and pool is None: pool = current
            elif current.node_type == "bpmnLane" and lane is None: lane = current
            current = nodes_by_id.get(current.parent_node_id) if current.parent_node_id else None
        return process, pool, lane

    result = []
    for node, board in rows:
        if board.id not in allowed_board_ids or node.id not in visible_ids:
            continue
        process, pool, lane = context(node)
        result.append({
            "board_id": str(board.id), "board_name": board.name, "canvas_node_id": str(node.id),
            "node_type": node.node_type, "label": str((node.label or {}).get("text") or ""),
            "link_type": "primary" if node.model_object_id == item.id else "bpmn_source",
            "process_id": str(process.id) if process else None,
            "process_name": str((process.label or {}).get("text") or "") if process else None,
            "pool_id": str(pool.id) if pool else None,
            "pool_name": str((pool.label or {}).get("text") or "") if pool else None,
            "lane_id": str(lane.id) if lane else None,
            "lane_name": str((lane.label or {}).get("text") or "") if lane else None,
        })
    return result


async def list_model_objects(
    project_id: UUID,
    *,
    query: str = "",
    object_type: str | None = None,
    cursor: int = 0,
    limit: int = 50,
    detail: str = "summary",
    user_id: UUID | None = None,
) -> dict[str, Any]:
    clean_query = query.strip()
    if len(clean_query) > 200:
        raise ValueError("query must be at most 200 characters")
    if cursor < 0:
        raise ValueError("cursor must be zero or greater")
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100")
    if detail not in {"summary", "full"}:
        raise ValueError("detail must be summary or full")
    if detail == "full" and limit > 25:
        raise ValueError("full detail is limited to 25 model objects per page")
    async with SessionLocal() as session:
        statement = select(ModelObject).where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
            ModelObject.object_type != "dbmlTableContract",
        )
        count_statement = select(func.count(ModelObject.id)).where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
            ModelObject.object_type != "dbmlTableContract",
        )
        if clean_query:
            predicate = ModelObject.name.icontains(clean_query, autoescape=True)
            statement = statement.where(predicate)
            count_statement = count_statement.where(predicate)
        if object_type:
            statement = statement.where(ModelObject.object_type == object_type)
            count_statement = count_statement.where(ModelObject.object_type == object_type)
        if user_id is not None:
            accessible_items = []
            for item in list(await session.scalars(
                statement.order_by(ModelObject.object_type, ModelObject.name, ModelObject.id)
            )):
                if await effective_permission(
                    session, project_id, user_id, "model_object", item.id,
                ) != "none":
                    accessible_items.append(item)
            total = len(accessible_items)
            items = accessible_items[cursor:cursor + limit]
        else:
            total = int(await session.scalar(count_statement) or 0)
            items = list(await session.scalars(
                statement.order_by(ModelObject.object_type, ModelObject.name, ModelObject.id)
                .offset(cursor).limit(limit)
            ))
        next_cursor = cursor + len(items) if cursor + len(items) < total else None
        item_views = []
        for item in items:
            value = model_object_view(item) if detail == "full" else model_dict(
                item, "id", "folder_id", "object_type", "name", "updated_at",
            )
            if detail == "full":
                value["usage_count"] = await _model_object_usage_count(session, item)
                value["placements"] = await _model_object_placement_views(session, item, user_id)
            item_views.append(value)
        return {
            "items": item_views,
            "total": total,
            "nextCursor": next_cursor,
        }


async def get_board_snapshot(project_id: UUID, board_id: str, user_id: UUID | None = None) -> dict[str, Any]:
    async with SessionLocal() as session:
        board = await _board(session, project_id, board_id)
        if user_id is not None and await effective_permission(session, project_id, user_id, "board", board.id) == "none":
            raise ValueError("Board not found in this project")
        nodes = list(await session.scalars(
            select(CanvasNode).where(CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None)).order_by(CanvasNode.sort_order)
        ))
        edges = list(await session.scalars(
            select(CanvasEdge).where(CanvasEdge.board_id == board.id, CanvasEdge.deleted_at.is_(None)).order_by(CanvasEdge.sort_order)
        ))
        if user_id is not None:
            visible_nodes = []
            for node in nodes:
                if node.model_object_id and await effective_permission(session, project_id, user_id, "model_object", node.model_object_id) == "none":
                    continue
                if node.source_model_object_id and await effective_permission(session, project_id, user_id, "model_object", node.source_model_object_id) == "none":
                    continue
                payload = node.payload if isinstance(node.payload, dict) else {}
                target_board_id = payload.get("targetBoardId") if payload.get("boardReference") is True else None
                if target_board_id:
                    try:
                        target_board = await session.get(Board, UUID(str(target_board_id)))
                    except (TypeError, ValueError):
                        target_board = None
                    if (
                        target_board is None
                        or target_board.deleted_at is not None
                        or target_board.project_id != project_id
                        or await effective_permission(session, project_id, user_id, "board", target_board.id) == "none"
                    ):
                        continue
                visible_nodes.append(node)
            visible_ids = {node.id for node in visible_nodes}
            changed = True
            while changed:
                changed = False
                retained = []
                for node in visible_nodes:
                    if node.parent_node_id and node.parent_node_id not in visible_ids:
                        visible_ids.discard(node.id)
                        changed = True
                    else:
                        retained.append(node)
                visible_nodes = retained
            nodes = visible_nodes
            visible_ids = {node.id for node in nodes}
            edges = [edge for edge in edges if (edge.source_node_id is None or edge.source_node_id in visible_ids) and (edge.target_node_id is None or edge.target_node_id in visible_ids) and (not edge.model_object_id or await effective_permission(session, project_id, user_id, "model_object", edge.model_object_id) != "none")]
        object_ids = {item.model_object_id for item in [*nodes, *edges] if item.model_object_id}
        object_ids.update(node.source_model_object_id for node in nodes if node.source_model_object_id)
        objects = list(await session.scalars(select(ModelObject).where(
            ModelObject.id.in_(object_ids),
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
        ))) if object_ids else []
        resolvable_ids = {item.id for item in objects}
        definitions = list(await session.scalars(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
            BpmnDefinition.process_model_object_id.in_(object_ids),
        ).order_by(BpmnDefinition.created_at))) if object_ids else []
        nodes_by_id = {node.id: node for node in nodes}
        node_values = []
        placements = []
        annotations = []
        stock_items = []
        invalid_hybrids = []
        for item in nodes:
            value = node_view(item)
            if isinstance(value.get("payload"), dict) and CONTENT_LINKS_KEY in value["payload"]:
                value["payload"] = {
                    **value["payload"],
                    CONTENT_LINKS_KEY: await visible_content_links(
                        session,
                        project_id=project_id,
                        user_id=user_id,
                        value=value["payload"].get(CONTENT_LINKS_KEY),
                    ),
                }
            semantics = canvas_node_semantics(item, resolvable_model_object_ids=resolvable_ids)
            value["node_semantics"] = semantics
            node_values.append(value)
            if semantics == "model_object_placement":
                placements.append(value)
            elif semantics == "canvas_annotation":
                annotations.append(value)
                if (item.payload or {}).get("canvasStockItem") is True:
                    stock_items.append(value)
            else:
                invalid_hybrids.append(value)
        return {
            "board": board_view(board),
            "nodes": node_values,
            "edges": [edge_view(item) for item in edges],
            "relationships": relationship_views(edges, nodes_by_id, {board.id: board}),
            "modelObjects": [model_object_view(item) for item in objects],
            "modelObjectPlacements": placements,
            "canvasAnnotations": annotations,
            "stockCanvasItems": stock_items,
            "invalidHybridNodes": invalid_hybrids,
            "bpmnDefinitions": [{
                "id": str(item.id),
                "processModelObjectId": str(item.process_model_object_id),
                "standardVersion": item.standard_version,
                "conformanceClass": item.conformance_class,
                "revision": item.revision,
                "semanticDocument": item.semantic_document,
                "canonicalXml": item.canonical_xml,
                "validationReport": item.validation_report,
                "validatedVersionId": str(item.validated_version_id) if item.validated_version_id else None,
                "updatedAt": item.updated_at.isoformat(),
            } for item in definitions],
        }


async def get_model_object_relationships(
    project_id: UUID,
    model_object_id: str,
    *,
    board_id: str | None = None,
    scope: str = "project",
    depth: int = 1,
    user_id: UUID | None = None,
) -> dict[str, Any]:
    async with SessionLocal() as session:
        object_id = _uuid(model_object_id, "model_object_id")
        if user_id is not None and await effective_permission(session, project_id, user_id, "model_object", object_id) == "none":
            raise ValueError("No matching item placements were found")
        result = await relationship_neighborhood(
            session,
            project_id,
            model_object_id=object_id,
            board_id=_uuid(board_id, "board_id") if board_id else None,
            scope=scope,
            depth=depth,
        )
        if user_id is None:
            return result
        visible_nodes = []
        for node in result["nodes"]:
            if await effective_permission(session, project_id, user_id, "board", UUID(node["boardId"])) == "none":
                continue
            if node.get("modelObjectId") and await effective_permission(session, project_id, user_id, "model_object", UUID(node["modelObjectId"])) == "none":
                continue
            visible_nodes.append(node)
        visible_ids = {node["id"] for node in visible_nodes}
        result["nodes"] = visible_nodes
        result["relationships"] = [item for item in result["relationships"] if item.get("source") in visible_ids and item.get("target") in visible_ids]
        return result


Mutation = Callable[[AsyncSession], Awaitable[dict[str, Any]]]


async def _claim_mcp_idempotency(
    session: AsyncSession,
    *,
    user_id: UUID,
    request_id: str,
    operation_type: str,
    request_digest: str,
) -> tuple[IdempotencyRecord, dict[str, Any] | None]:
    """Claim one globally scoped MCP request key before doing content work."""

    now = datetime.now(timezone.utc)
    while True:
        dialect = session.get_bind().dialect.name
        insert = (
            postgresql_insert
            if dialect == "postgresql"
            else sqlite_insert
            if dialect == "sqlite"
            else None
        )
        inserted_id = None
        if insert is not None:
            inserted_id = await session.scalar(
                insert(IdempotencyRecord)
                .values(
                    id=uuid4(),
                    user_id=user_id,
                    request_id=request_id,
                    operation_type=operation_type,
                    result={"requestDigest": request_digest, "response": None},
                    expires_at=now + timedelta(days=7),
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        IdempotencyRecord.user_id,
                        IdempotencyRecord.request_id,
                        IdempotencyRecord.operation_type,
                    ]
                )
                .returning(IdempotencyRecord.id)
            )
            if inserted_id is not None:
                record = await session.get(IdempotencyRecord, inserted_id)
                if record is None:  # pragma: no cover - insert invariant
                    raise RuntimeError("The MCP idempotency claim disappeared")
                return record, None
        else:  # pragma: no cover - supported deployments use PostgreSQL/SQLite
            existing = await session.scalar(select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.request_id == request_id,
                IdempotencyRecord.operation_type == operation_type,
            ).with_for_update())
            if existing is None:
                record = IdempotencyRecord(
                    user_id=user_id,
                    request_id=request_id,
                    operation_type=operation_type,
                    result={"requestDigest": request_digest, "response": None},
                    expires_at=now + timedelta(days=7),
                )
                session.add(record)
                await session.flush()
                return record, None
        existing = await session.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.request_id == request_id,
                IdempotencyRecord.operation_type == operation_type,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing is None:
            continue
        expires_at = existing.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            await session.delete(existing)
            await session.flush()
            continue
        if existing.result.get("requestDigest") != request_digest:
            raise ValueError("idempotency_key was already used with different input")
        response = existing.result.get("response")
        if not isinstance(response, dict):  # pragma: no cover - conflict waits for commit
            raise RuntimeError("The MCP idempotency result is incomplete")
        return existing, dict(response)


async def _write(
    *,
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    operation: str,
    idempotency_key: str,
    payload: dict[str, Any],
    mutation: Mutation,
    access_boundary: Callable[[AsyncSession], AbstractAsyncContextManager[Any]] | None = None,
) -> dict[str, Any]:
    key = idempotency_key.strip()
    if not key or len(key) > 100:
        raise ValueError("idempotency_key is required and must be at most 100 characters")
    digest = hashlib.sha256(json.dumps(
        {
            "project_id": str(project_id),
            "operation": operation,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode()).hexdigest()
    operation_type = f"mcp:{token_id}:{operation}"
    async with SessionLocal() as session:
        # Native editing locks Organisation before Project. Its server-owned
        # boundary also checks current authority on replay and holds the SQLite
        # writer queue until this complete MCP transaction commits or rolls back.
        async with access_boundary(session) if access_boundary else nullcontext():
            idempotency, replay = await _claim_mcp_idempotency(
                session,
                user_id=user_id,
                request_id=key,
                operation_type=operation_type,
                request_digest=digest,
            )
            if replay is not None:
                await session.rollback()
                return replay

            # Serialize every project-content mutation before any Board,
            # catalogue, or versioned-row write.
            await _project(session, project_id, lock=True)
            for key, kind in (("board_id", "board"), ("boardId", "board"), ("model_object_id", "model_object"), ("modelObjectId", "model_object"), ("database_model_object_id", "model_object")):
                raw_id = payload.get(key)
                if not raw_id:
                    continue
                try:
                    resource_id = UUID(str(raw_id))
                except ValueError:
                    continue
                if await effective_permission(session, project_id, user_id, kind, resource_id) != "edit":
                    raise ValueError("Content resource is unavailable or read-only")
            result = await mutation(session)
            no_op = bool(result.pop("_mcpNoOp", False))
            if not no_op:
                sequence = await next_project_sequence(session, project_id)
                result["projectSequence"] = sequence
            idempotency.result = {"requestDigest": digest, "response": result}
            idempotency.expires_at = datetime.now(timezone.utc) + timedelta(days=7)
            await session.commit()

    if no_op:
        return result

    event = {
        "type": "mcp.content.committed",
        "projectId": str(project_id),
        "projectSequence": result["projectSequence"],
        "actorId": str(user_id),
        "operation": operation,
    }
    for key in (
        "roadmapKey", "architectureKey", "boardId", "boardRevision", "timelineId",
        "timelineRevision", "ownershipNodeId", "specSha256",
        "documentId", "externalKey", "contentSha256", "processId", "definitionId",
        "projectVersionId", "semanticSha256", "diagramSha256", "versionId",
        "versionSequence", "checksum", "releaseStatus", "reviewStatus",
    ):
        if key in result:
            event[key] = result[key]
    await connections.broadcast(project_id, event)
    return result


# Shared governed mutation boundary for specialised MCP surfaces. Existing
# content helpers retain the private name; new domains import this explicit
# alias rather than duplicating idempotency, project locking, sequencing, and
# post-commit broadcast behaviour.
write_mcp_mutation = _write


async def apply_content_mutation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    """Apply one existing MCP operation inside the caller's transaction."""
    # Direct callers and change-set callers share the same Project-first
    # serialization boundary. Re-locking an already-held row is harmless.
    await _project(session, project_id, lock=True)
    if operation == "create_board":
        clean_name = str(payload.get("name") or "").strip()
        if not clean_name:
            raise ValueError("name is required")
        board = Board(project_id=project_id, name=clean_name[:200], camera={}, layers=[])
        session.add(board)
        await session.flush()
        return {"board": board_view(board)}

    if operation == "create_model_object":
        name = str(payload.get("name") or "")
        clean_type = assert_generic_model_object_type(
            str(payload.get("object_type") or "item")
        )
        if clean_type in AESTHETIC_MODEL_OBJECT_TYPES:
            raise ValueError("Visual-only types belong on a canvas; use create_canvas_node instead")
        item = await create_model_object(
            session,
            project_id=project_id,
            object_type=clean_type,
            name=name,
            metadata_values=payload.get("metadata") or {},
        )
        return {"modelObject": model_object_view(item)}

    if operation == "update_model_object":
        item = await session.get(
            ModelObject,
            _uuid(str(payload.get("model_object_id") or ""), "model_object_id"),
        )
        if not item or item.project_id != project_id or item.deleted_at is not None:
            raise ValueError("Canonical model object not found in this project")
        if is_managed_model_object_type(item.object_type):
            raise ValueError("Managed model objects can only be changed through their specialist authoring API")
        if await session.scalar(select(DefinitionIdentity.id).where(
            DefinitionIdentity.project_id == project_id,
            DefinitionIdentity.model_object_id == item.id,
        )) is not None:
            raise ValueError("Source-managed items can only be changed by definition synchronisation")
        if payload.get("name") is not None:
            clean_name = str(payload["name"]).strip()
            if not clean_name:
                raise ValueError("name must not be blank")
            item.name = clean_name[:300]
        if payload.get("metadata") is not None:
            if not isinstance(payload["metadata"], dict):
                raise ValueError("metadata must be an object")
            item.metadata_values = payload["metadata"]
        await session.flush()
        return {"modelObject": model_object_view(item)}

    if operation == "place_model_object":
        board = await _writable_board(session, project_id, str(payload.get("board_id") or ""))
        item = await session.get(ModelObject, _uuid(str(payload.get("model_object_id") or ""), "model_object_id"))
        if (
            not item or item.project_id != project_id or item.deleted_at is not None
            or item.object_type in AESTHETIC_MODEL_OBJECT_TYPES
        ):
            raise ValueError("Canonical model object not found in this project")
        if is_managed_model_object_type(item.object_type):
            raise ValueError("This model object is managed by a specialised project authoring workflow")
        if await _normative_owned_model_object(
            session,
            project_id=project_id,
            model_object_id=item.id,
        ):
            raise ValueError(
                "Normative BPMN catalogue objects can only be placed through the BPMN graph API"
            )
        order = await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        )) or 0
        glyph = (item.metadata_values or {}).get("glyph") or "◆"
        x = float(payload.get("x") or 0)
        y = float(payload.get("y") or 0)
        width = max(40, float(payload.get("width") or 150))
        height = max(30, float(payload.get("height") or 100))
        placement = await resolve_board_placement(
            session,
            board,
            CanvasRect(x, y, width, height),
            policy=placement_policy,
            requested_anchor=(x, y),
        )
        node = CanvasNode(
            model_object_id=item.id,
            board_id=board.id,
            node_type="icon",
            x=placement.resolved_bounds.x,
            y=placement.resolved_bounds.y,
            width=width,
            height=height,
            style=payload.get("style") or {"fill": "#132033", "stroke": "#67e8f9", "strokeWidth": 1.5},
            label={"text": str(payload.get("label") or item.name)[:300], "anchor": "inside", "fontSize": 14},
            payload={
                "modelObjectReference": True,
                "modelObjectType": item.object_type,
                "icon": glyph,
            },
            sort_order=int(order),
        )
        session.add(node)
        await session.flush()
        try:
            await pin_definition_placement(
                session,
                project_id=project_id,
                node=node,
                reject_unavailable=True,
            )
        except DefinitionSyncError as error:
            raise ValueError(str(error)) from error
        return {
            "node": node_view(node),
            "boardRevision": board.revision,
            "modelObject": model_object_view(item),
            "placement": placement.as_dict(),
        }

    if operation == "create_canvas_node":
        board = await _writable_board(session, project_id, str(payload.get("board_id") or ""))
        node_type = str(payload.get("node_type") or "")
        label = str(payload.get("label") or "")
        if node_type not in NODE_TYPES:
            raise ValueError(f"node_type must be one of: {', '.join(sorted(NODE_TYPES))}")
        raw_payload = payload.get("payload") or {}
        if not isinstance(raw_payload, dict):
            raise ValueError("payload must be an object")
        if MCP_CANONICAL_BPMN_PAYLOAD_KEYS.intersection(raw_payload):
            raise ValueError(
                "Canonical BPMN payload fields can only be authored through the BPMN graph API"
            )
        order = await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        )) or 0
        if (
            raw_payload.get("modelObjectReference") is True
            or raw_payload.get("model_object_id") is not None
            or payload.get("model_object_id") is not None
        ):
            raise ValueError("Canvas annotations cannot carry model-object identity")
        resolved_label = label[:300]
        x = float(payload.get("x") or 0)
        y = float(payload.get("y") or 0)
        width = max(20, float(payload.get("width") or 160))
        height = max(20, float(payload.get("height") or 80))
        placement = await resolve_board_placement(
            session,
            board,
            CanvasRect(x, y, width, height),
            policy=placement_policy,
            requested_anchor=(x, y),
        )
        node = CanvasNode(
            model_object_id=None,
            board_id=board.id,
            node_type=node_type,
            x=placement.resolved_bounds.x,
            y=placement.resolved_bounds.y,
            width=width,
            height=height,
            style=payload.get("style") or {"fill": "#132033", "stroke": "#94a3b8", "strokeWidth": 1.5},
            label={"text": resolved_label, "anchor": "center", "fontSize": 14},
            payload=raw_payload,
            sort_order=int(order),
        )
        session.add(node)
        await session.flush()
        return {
            "node": node_view(node),
            "boardRevision": board.revision,
            "placement": placement.as_dict(),
        }

    if operation == "create_bpmn_process":
        raise ValueError(
            "MCP canvas-only BPMN creation is disabled; use the canonical BPMN authoring API"
        )
    if operation == "_disabled_create_bpmn_process":  # pragma: no cover - legacy source retained for migration review
        board = await _writable_board(session, project_id, str(payload.get("board_id") or ""))
        name = str(payload.get("name") or "").strip()
        raw_nodes = payload.get("nodes")
        raw_edges = payload.get("edges")
        if not name or not isinstance(raw_nodes, list) or not 2 <= len(raw_nodes) <= 50:
            raise ValueError("A BPMN process requires a name and between 2 and 50 nodes")
        if not isinstance(raw_edges, list) or len(raw_edges) > 80:
            raise ValueError("BPMN process edges must be a list with at most 80 entries")
        actor = await session.get(User, user_id)
        if not actor:
            raise ValueError("Proposal creator is no longer active")

        process_x = float(payload.get("x", 120))
        process_y = float(payload.get("y", 120))
        process_width = max(360, float(payload.get("width", 900)))
        process_height = max(240, float(payload.get("height", 480)))
        node_order = await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        )) or 0
        process_id = uuid4()
        process_object = await create_model_object(
            session, project_id=project_id, object_type="bpmnContainer", name=name[:200],
        )
        process = CanvasNode(
            id=process_id,
            model_object_id=process_object.id,
            board_id=board.id,
            node_type="bpmnContainer",
            x=process_x,
            y=process_y,
            width=process_width,
            height=process_height,
            style={
                "fill": "#09111f", "stroke": "#2647ff", "textColor": "#e9e3d6",
                "headerFill": "#15130e",
            },
            label={"text": process_object.name, "anchor": "header", "fontSize": 50},
            lift=-3,
            payload={
                "bpmn_process_container_id": str(process_id),
                "bpmn_financial_controls_access": {"enabled": False, "authorized_user_ids": []},
            },
            sort_order=int(node_order),
        )
        session.add(process)

        created_by_key: dict[str, CanvasNode] = {}
        keys: set[str] = set()
        for offset, raw_node in enumerate(raw_nodes, start=1):
            if not isinstance(raw_node, dict):
                raise ValueError("Each BPMN node must be an object")
            key = str(raw_node.get("key") or "").strip()
            node_type = str(raw_node.get("node_type") or "").strip()
            label = str(raw_node.get("label") or "").strip()
            if not key or key in keys or node_type not in BPMN_CONTENT_TYPES or not label:
                raise ValueError("BPMN node key, type, or label is invalid")
            relative_x = float(raw_node.get("x", 0))
            relative_y = float(raw_node.get("y", 0))
            if abs(relative_x) > 100_000 or abs(relative_y) > 100_000:
                raise ValueError("BPMN node coordinates are outside the supported range")
            width, height = _bpmn_node_size(node_type)
            metadata = {"bpmn_task_type": "task"} if node_type == "bpmnTask" else {}
            item = await create_model_object(
                session, project_id=project_id, object_type=node_type, name=label[:200],
                metadata_values=metadata,
            )
            node = CanvasNode(
                model_object_id=item.id,
                board_id=board.id,
                node_type=node_type,
                x=process_x + relative_x,
                y=process_y + relative_y,
                width=width,
                height=height,
                style=_bpmn_node_style(node_type),
                label={"text": item.name, "anchor": "inside", "fontSize": 16},
                parent_node_id=process_id,
                payload={
                    "bpmn_process_container_id": str(process_id),
                    **metadata,
                },
                sort_order=int(node_order + offset),
            )
            session.add(node)
            created_by_key[key] = node
            keys.add(key)
        await session.flush()

        edge_order = await session.scalar(select(func.count()).select_from(CanvasEdge).where(
            CanvasEdge.board_id == board.id, CanvasEdge.deleted_at.is_(None),
        )) or 0
        created_edges: list[CanvasEdge] = []
        for offset, raw_edge in enumerate(raw_edges):
            if not isinstance(raw_edge, dict):
                raise ValueError("Each BPMN edge must be an object")
            source = created_by_key.get(str(raw_edge.get("source_key") or "").strip())
            target = created_by_key.get(str(raw_edge.get("target_key") or "").strip())
            if not source or not target or source.id == target.id:
                raise ValueError("BPMN edge endpoints must reference distinct process nodes")
            edge = CanvasEdge(
                model_object_id=None,
                board_id=board.id,
                source_node_id=source.id,
                target_node_id=target.id,
                source={},
                target={},
                waypoints=[],
                routing="smoothstep",
                style={"stroke": "#2647ff", "strokeWidth": 2, "bpmnFlow": True},
                label=str(raw_edge.get("label") or "")[:500],
                directed=True,
                rewirable=True,
                sort_order=int(edge_order + offset),
            )
            session.add(edge)
            created_edges.append(edge)
        await session.flush()
        return {
            "process": node_view(process),
            "nodes": [node_view(node) for node in created_by_key.values()],
            "edges": [edge_view(edge) for edge in created_edges],
            "boardRevision": board.revision,
        }

    if operation in {"connect_nodes", "connect_model_objects"}:
        board = await _writable_board(session, project_id, str(payload.get("board_id") or ""))
        routing = str(payload.get("routing") or "smoothstep")
        if routing not in {"straight", "smoothstep", "curved"}:
            raise ValueError("routing must be straight, smoothstep, or curved")
        source = await session.get(CanvasNode, _uuid(str(payload.get("source_node_id") or ""), "source_node_id"))
        target = await session.get(CanvasNode, _uuid(str(payload.get("target_node_id") or ""), "target_node_id"))
        if any(not node or node.board_id != board.id or node.deleted_at is not None for node in (source, target)):
            raise ValueError("Both endpoint nodes must be active nodes on the selected board")
        for endpoint in (source, target):
            if await _belongs_to_bpmn_process(session, endpoint):
                raise ValueError("BPMN endpoints can only be connected through the BPMN graph API")
        if operation == "connect_model_objects" and any(
            not is_model_object_placement(node) for node in (source, target)
        ):
            raise ValueError("Semantic relationships require two model-object placement endpoints")
        edge_style = _generic_connection_style(
            payload.get("style"), semantic=operation == "connect_model_objects",
        )
        actor = await session.get(User, user_id)
        if not actor:
            raise ValueError("Token user is no longer active")
        checked_roots: set[UUID] = set()
        for endpoint in (source, target):
            root = await _definition_backed_root(
                session,
                project_id=project_id,
                node=endpoint,
            )
            if root is not None:
                raise ValueError(
                    "Definition-backed BPMN endpoints can only be connected through the BPMN graph API"
                )
            root = await bpmn_process_root(session, endpoint)
            if root and root.id not in checked_roots:
                require_bpmn_root_write(root, actor)
                checked_roots.add(root.id)
        order = await session.scalar(select(func.count()).select_from(CanvasEdge).where(
            CanvasEdge.board_id == board.id, CanvasEdge.deleted_at.is_(None),
        )) or 0
        source_endpoint, target_endpoint = infer_node_border_endpoints(source, target)
        edge = CanvasEdge(
            model_object_id=None,
            board_id=board.id,
            source_node_id=source.id,
            target_node_id=target.id,
            source=source_endpoint,
            target=target_endpoint,
            waypoints=[],
            routing=routing,
            style=edge_style,
            label=str(payload.get("label") or "")[:500],
            directed=bool(payload.get("directed", True)),
            rewirable=True,
            sort_order=int(order),
        )
        session.add(edge)
        await session.flush()
        return {"edge": edge_view(edge), "boardRevision": board.revision}

    raise ValueError("Unsupported proposal operation")


async def create_board(
    project_id: UUID, user_id: UUID, token_id: UUID, *, name: str, idempotency_key: str,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("name is required")
        board = Board(project_id=project_id, name=clean_name[:200], camera={}, layers=[])
        session.add(board)
        await session.flush()
        return {"board": board_view(board)}

    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id, operation="create_board",
        idempotency_key=idempotency_key, payload={"name": name}, mutation=mutate,
    )


async def create_semantic_object(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    name: str,
    object_type: str,
    metadata: dict[str, Any] | None,
    idempotency_key: str,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        clean_type = assert_generic_model_object_type(object_type)
        if clean_type in AESTHETIC_MODEL_OBJECT_TYPES:
            raise ValueError("Visual-only types belong on a canvas; use create_canvas_node instead")
        item = await create_model_object(
            session, project_id=project_id, object_type=clean_type, name=name,
            metadata_values=metadata or {},
        )
        return {"modelObject": model_object_view(item)}

    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id, operation="create_model_object",
        idempotency_key=idempotency_key,
        payload={"name": name, "object_type": object_type, "metadata": metadata or {}}, mutation=mutate,
    )


async def update_semantic_object(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    model_object_id: str,
    name: str | None,
    metadata: dict[str, Any] | None,
    idempotency_key: str,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        item = await session.get(ModelObject, _uuid(model_object_id, "model_object_id"))
        if not item or item.project_id != project_id or item.deleted_at is not None:
            raise ValueError("Canonical model object not found in this project")
        if is_managed_model_object_type(item.object_type):
            raise ValueError("Managed model objects can only be changed through their specialist authoring API")
        if await session.scalar(select(DefinitionIdentity.id).where(
            DefinitionIdentity.project_id == project_id,
            DefinitionIdentity.model_object_id == item.id,
        )) is not None:
            raise ValueError("Source-managed items can only be changed by definition synchronisation")
        if name is not None:
            clean_name = name.strip()
            if not clean_name:
                raise ValueError("name must not be blank")
            item.name = clean_name[:300]
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise ValueError("metadata must be an object")
            item.metadata_values = metadata
        await session.flush()
        return {"modelObject": model_object_view(item)}

    payload = {"model_object_id": model_object_id, "name": name, "metadata": metadata}
    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id,
        operation="update_model_object", idempotency_key=idempotency_key,
        payload=payload, mutation=mutate,
    )


async def place_semantic_object(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    model_object_id: str,
    x: float,
    y: float,
    width: float,
    height: float,
    label: str | None,
    style: dict[str, Any] | None,
    idempotency_key: str,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await _writable_board(session, project_id, board_id)
        item = await session.get(ModelObject, _uuid(model_object_id, "model_object_id"))
        if (
            not item or item.project_id != project_id or item.deleted_at is not None
            or item.object_type in AESTHETIC_MODEL_OBJECT_TYPES
        ):
            raise ValueError("Canonical model object not found in this project")
        if is_managed_model_object_type(item.object_type):
            raise ValueError("This model object is managed by a specialised project authoring workflow")
        if await _normative_owned_model_object(
            session,
            project_id=project_id,
            model_object_id=item.id,
        ):
            raise ValueError(
                "Normative BPMN catalogue objects can only be placed through the BPMN graph API"
            )
        order = await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        )) or 0
        glyph = (item.metadata_values or {}).get("glyph") or "◆"
        node = CanvasNode(
            model_object_id=item.id,
            board_id=board.id,
            node_type="icon",
            x=x, y=y, width=max(40, width), height=max(30, height),
            style=style or {"fill": "#132033", "stroke": "#67e8f9", "strokeWidth": 1.5},
            label={"text": (label or item.name)[:300], "anchor": "inside", "fontSize": 14},
            payload={
                "modelObjectReference": True,
                "modelObjectType": item.object_type,
                "icon": glyph,
            },
            sort_order=int(order),
        )
        session.add(node)
        await session.flush()
        try:
            await pin_definition_placement(
                session,
                project_id=project_id,
                node=node,
                reject_unavailable=True,
            )
        except DefinitionSyncError as error:
            raise ValueError(str(error)) from error
        return {"node": node_view(node), "boardRevision": board.revision, "modelObject": model_object_view(item)}

    payload = {
        "board_id": board_id, "model_object_id": model_object_id, "x": x, "y": y,
        "width": width, "height": height, "label": label, "style": style or {},
    }
    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id, operation="place_model_object",
        idempotency_key=idempotency_key, payload=payload, mutation=mutate,
    )


async def create_canvas_node(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    node_type: str,
    label: str,
    x: float,
    y: float,
    width: float,
    height: float,
    style: dict[str, Any] | None,
    payload: dict[str, Any] | None,
    idempotency_key: str,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await _writable_board(session, project_id, board_id)
        if node_type not in NODE_TYPES:
            raise ValueError(f"node_type must be one of: {', '.join(sorted(NODE_TYPES))}")
        raw_payload = payload or {}
        if is_visual_group_payload(raw_payload):
            raise ValueError(VISUAL_GROUP_CREATION_DISABLED)
        if CONTENT_LINKS_KEY in raw_payload:
            links = canonicalize_content_links(raw_payload.get(CONTENT_LINKS_KEY))
            await validate_content_link_targets(session, project_id=project_id, user_id=user_id, links=links)
            raw_payload = {**raw_payload, CONTENT_LINKS_KEY: links}
        if MCP_CANONICAL_BPMN_PAYLOAD_KEYS.intersection(raw_payload):
            raise ValueError(
                "Canonical BPMN payload fields can only be authored through the BPMN graph API"
            )
        order = await session.scalar(select(func.count()).select_from(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        )) or 0
        if raw_payload.get("modelObjectReference") is True or raw_payload.get("model_object_id") is not None:
            raise ValueError("Canvas annotations cannot declare model-object identity")
        resolved_label = label[:300]
        node = CanvasNode(
            model_object_id=None, board_id=board.id, node_type=node_type,
            x=x, y=y, width=max(20, width), height=max(20, height),
            style=style or {"fill": "#132033", "stroke": "#94a3b8", "strokeWidth": 1.5},
            label={"text": resolved_label, "anchor": "center", "fontSize": 14},
            payload=raw_payload, sort_order=int(order),
        )
        session.add(node)
        await session.flush()
        return {"node": node_view(node), "boardRevision": board.revision}

    request = {
        "board_id": board_id, "node_type": node_type, "label": label, "x": x, "y": y,
        "width": width, "height": height, "style": style or {}, "payload": payload or {},
    }
    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id, operation="create_canvas_node",
        idempotency_key=idempotency_key, payload=request, mutation=mutate,
    )


async def list_content_links(
    project_id: UUID,
    board_id: str,
    node_id: str,
    user_id: UUID,
) -> dict[str, Any]:
    async with SessionLocal() as session:
        board = await _board(session, project_id, board_id)
        if await effective_permission(session, project_id, user_id, "board", board.id) == "none":
            raise ValueError("Board not found in this project")
        node = await session.get(CanvasNode, _uuid(node_id, "node_id"))
        if node is None or node.deleted_at is not None or node.board_id != board.id:
            raise ValueError("Canvas element not found on this board")
        if node.model_object_id and await effective_permission(session, project_id, user_id, "model_object", node.model_object_id) == "none":
            raise ValueError("Canvas element not found on this board")
        return {
            "boardId": str(board.id),
            "boardRevision": board.revision,
            "nodeId": str(node.id),
            "links": await visible_content_links(
                session,
                project_id=project_id,
                user_id=user_id,
                value=(node.payload or {}).get(CONTENT_LINKS_KEY),
            ),
        }


async def upsert_content_link(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    node_id: str,
    link: dict[str, Any],
    expected_board_revision: int,
    idempotency_key: str,
) -> dict[str, Any]:
    canonical = canonicalize_content_links([link])[0]

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await _board(session, project_id, board_id, lock=True)
        if board.revision != expected_board_revision:
            raise ValueError(f"Board revision conflict: expected {expected_board_revision}, current {board.revision}")
        board = await claim_board_revision(session, board_id=board.id, project_id=project_id, expected_revision=expected_board_revision)
        node = await session.get(CanvasNode, _uuid(node_id, "node_id"), with_for_update=True)
        if node is None or node.deleted_at is not None or node.board_id != board.id:
            raise ValueError("Canvas element not found on this board")
        if node.model_object_id and await effective_permission(session, project_id, user_id, "model_object", node.model_object_id) != "edit":
            raise ValueError("Canvas element is unavailable or read-only")
        root = await _definition_backed_root(session, project_id=project_id, node=node)
        if root is not None:
            actor = await session.get(User, user_id)
            if actor is None:
                raise ValueError("MCP actor is unavailable")
            require_bpmn_root_write(root, actor)
        await validate_content_link_targets(session, project_id=project_id, user_id=user_id, links=[canonical])
        current = readable_content_links((node.payload or {}).get(CONTENT_LINKS_KEY))
        existing_index = next((index for index, item in enumerate(current) if item["id"] == canonical["id"]), None)
        if existing_index is None:
            merged = [*current, canonical]
        else:
            merged = list(current)
            merged[existing_index] = canonical
        if len(merged) > MAX_CONTENT_LINKS:
            raise ValueError(f"An element can have at most {MAX_CONTENT_LINKS} links")
        node.payload = {**(node.payload or {}), CONTENT_LINKS_KEY: merged}
        node.revision += 1
        await session.flush()
        return {"boardId": str(board.id), "boardRevision": board.revision, "nodeId": str(node.id), "links": merged}

    request = {"board_id": board_id, "node_id": node_id, "link": canonical, "expected_board_revision": expected_board_revision}
    return await _write(project_id=project_id, user_id=user_id, token_id=token_id, operation="upsert_content_link", idempotency_key=idempotency_key, payload=request, mutation=mutate)


async def delete_content_link(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    node_id: str,
    link_id: str,
    expected_board_revision: int,
    idempotency_key: str,
) -> dict[str, Any]:
    canonical_link_id = str(_uuid(link_id, "link_id"))

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await _board(session, project_id, board_id, lock=True)
        if board.revision != expected_board_revision:
            raise ValueError(f"Board revision conflict: expected {expected_board_revision}, current {board.revision}")
        board = await claim_board_revision(session, board_id=board.id, project_id=project_id, expected_revision=expected_board_revision)
        node = await session.get(CanvasNode, _uuid(node_id, "node_id"), with_for_update=True)
        if node is None or node.deleted_at is not None or node.board_id != board.id:
            raise ValueError("Canvas element not found on this board")
        if node.model_object_id and await effective_permission(session, project_id, user_id, "model_object", node.model_object_id) != "edit":
            raise ValueError("Canvas element is unavailable or read-only")
        root = await _definition_backed_root(session, project_id=project_id, node=node)
        if root is not None:
            actor = await session.get(User, user_id)
            if actor is None:
                raise ValueError("MCP actor is unavailable")
            require_bpmn_root_write(root, actor)
        current = readable_content_links((node.payload or {}).get(CONTENT_LINKS_KEY))
        remaining = [item for item in current if item["id"] != canonical_link_id]
        payload = {**(node.payload or {})}
        if remaining:
            payload[CONTENT_LINKS_KEY] = remaining
        else:
            payload.pop(CONTENT_LINKS_KEY, None)
        node.payload = payload
        node.revision += 1
        await session.flush()
        return {"boardId": str(board.id), "boardRevision": board.revision, "nodeId": str(node.id), "links": remaining}

    request = {"board_id": board_id, "node_id": node_id, "link_id": canonical_link_id, "expected_board_revision": expected_board_revision}
    return await _write(project_id=project_id, user_id=user_id, token_id=token_id, operation="delete_content_link", idempotency_key=idempotency_key, payload=request, mutation=mutate)


async def promote_canvas_node_to_model_object(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    node_id: str,
    name: str | None,
    object_type: str,
    idempotency_key: str,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await _writable_board(session, project_id, board_id)
        node = await session.get(CanvasNode, _uuid(node_id, "node_id"))
        if not node or node.board_id != board.id or node.deleted_at is not None:
            raise ValueError("Canvas node not found on this board")
        if await _belongs_to_bpmn_process(session, node):
            raise ValueError("BPMN canvas elements can only be changed through the BPMN graph API")
        existing_object = await session.get(ModelObject, node.model_object_id) if node.model_object_id else None
        if existing_object and is_managed_model_object_type(existing_object.object_type):
            raise ValueError("Managed model objects can only be changed through their specialist authoring API")
        semantics = canvas_node_semantics(node)
        if semantics == "model_object_placement":
            raise ValueError("Canvas node is already a model-object placement")
        clean_type = assert_generic_model_object_type(object_type)
        if clean_type in AESTHETIC_MODEL_OBJECT_TYPES or is_managed_model_object_type(clean_type):
            raise ValueError("Promotion requires a reusable generic model-object type")
        item = None
        if node.model_object_id is not None:
            candidate = await session.get(ModelObject, node.model_object_id)
            if candidate and candidate.project_id == project_id and candidate.deleted_at is None:
                item = candidate
        if item is None:
            item = await create_model_object(
                session,
                project_id=project_id,
                object_type=clean_type,
                name=name or (node.label or {}).get("text") or node.node_type,
                metadata_values={"glyph": (node.payload or {}).get("icon") or "◆"},
            )
        node.model_object_id = item.id
        node.payload = semantic_payload_for_placement(node.payload, item.object_type)
        node.revision += 1
        await session.flush()
        return {
            "node": node_view(node),
            "modelObject": model_object_view(item),
            "boardRevision": board.revision,
        }

    payload = {
        "board_id": board_id, "node_id": node_id, "name": name,
        "object_type": object_type,
    }
    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id,
        operation="promote_canvas_node_to_model_object",
        idempotency_key=idempotency_key, payload=payload, mutation=mutate,
    )


async def connect_nodes(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    source_node_id: str,
    target_node_id: str,
    label: str,
    directed: bool,
    routing: str,
    style: dict[str, Any] | None,
    idempotency_key: str,
    require_model_object_placements: bool = False,
) -> dict[str, Any]:
    async def mutate(session: AsyncSession) -> dict[str, Any]:
        board = await _writable_board(session, project_id, board_id)
        if routing not in {"straight", "smoothstep", "curved"}:
            raise ValueError("routing must be straight, smoothstep, or curved")
        source = await session.get(CanvasNode, _uuid(source_node_id, "source_node_id"))
        target = await session.get(CanvasNode, _uuid(target_node_id, "target_node_id"))
        if any(not node or node.board_id != board.id or node.deleted_at is not None for node in (source, target)):
            raise ValueError("Both endpoint nodes must be active nodes on the selected board")
        for endpoint in (source, target):
            if await _belongs_to_bpmn_process(session, endpoint):
                raise ValueError("BPMN endpoints can only be connected through the BPMN graph API")
        if require_model_object_placements and any(
            not is_model_object_placement(node) for node in (source, target)
        ):
            raise ValueError("Semantic relationships require two model-object placement endpoints")
        edge_style = _generic_connection_style(style, semantic=require_model_object_placements)
        actor = await session.get(User, user_id)
        if not actor:
            raise ValueError("Token user is no longer active")
        checked_roots: set[UUID] = set()
        for endpoint in (source, target):
            root = await _definition_backed_root(
                session,
                project_id=project_id,
                node=endpoint,
            )
            if root is not None:
                raise ValueError(
                    "Definition-backed BPMN endpoints can only be connected through the BPMN graph API"
                )
            root = await bpmn_process_root(session, endpoint)
            if root and root.id not in checked_roots:
                require_bpmn_root_write(root, actor)
                checked_roots.add(root.id)
        order = await session.scalar(select(func.count()).select_from(CanvasEdge).where(
            CanvasEdge.board_id == board.id, CanvasEdge.deleted_at.is_(None),
        )) or 0
        source_endpoint, target_endpoint = infer_node_border_endpoints(source, target)
        edge = CanvasEdge(
            model_object_id=None, board_id=board.id,
            source_node_id=source.id, target_node_id=target.id,
            source=source_endpoint, target=target_endpoint, waypoints=[], routing=routing,
            style=edge_style,
            label=label[:500], directed=directed, rewirable=True, sort_order=int(order),
        )
        session.add(edge)
        await session.flush()
        return {"edge": edge_view(edge), "boardRevision": board.revision}

    request = {
        "board_id": board_id, "source_node_id": source_node_id, "target_node_id": target_node_id,
        "label": label, "directed": directed, "routing": routing, "style": style or {},
        "semantic_relationship": require_model_object_placements,
    }
    return await _write(
        project_id=project_id, user_id=user_id, token_id=token_id,
        operation="connect_model_objects" if require_model_object_placements else "connect_nodes",
        idempotency_key=idempotency_key, payload=request, mutation=mutate,
    )


async def connect_model_object_placements(*args: Any, **kwargs: Any) -> dict[str, Any]:
    kwargs["require_model_object_placements"] = True
    kwargs["style"] = {**(kwargs.get("style") or {}), "semanticRelationship": True}
    return await connect_nodes(*args, **kwargs)


async def create_bpmn_process(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    board_id: str,
    name: str,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    x: float = 120,
    y: float = 120,
    width: float = 900,
    height: float = 480,
    idempotency_key: str,
) -> dict[str, Any]:
    request = {
        "board_id": board_id,
        "name": name,
        "nodes": nodes,
        "edges": edges,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
    }

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        return await apply_content_mutation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process",
            payload=request,
        )

    return await _write(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="create_bpmn_process",
        idempotency_key=idempotency_key,
        payload=request,
        mutation=mutate,
    )
