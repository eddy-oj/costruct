"""Read-only classification and governed repair planning for BPMN boundary events."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Board, BpmnDefinition, CanvasNode


GEOMETRY_TOLERANCE = 0.01


@dataclass(frozen=True)
class BoundaryProjection:
    x: float
    y: float
    side: str


@dataclass(frozen=True)
class BoundaryAuditItem:
    node_id: UUID
    board_id: UUID
    project_id: UUID
    status: str
    detail: str
    projected: BoundaryProjection | None = None
    definition_id: UUID | None = None
    process_id: UUID | None = None
    semantic_node_key: str | None = None
    target_lane_key: str | None = None


def project_to_activity_perimeter(
    activity: CanvasNode,
    event: CanvasNode,
) -> BoundaryProjection:
    """Project an event's current centre to the nearest Activity edge."""

    center_x = event.x + event.width / 2
    center_y = event.y + event.height / 2
    right = activity.x + activity.width
    bottom = activity.y + activity.height
    candidates = [
        ("top", min(right, max(activity.x, center_x)), activity.y),
        ("right", right, min(bottom, max(activity.y, center_y))),
        ("bottom", min(right, max(activity.x, center_x)), bottom),
        ("left", activity.x, min(bottom, max(activity.y, center_y))),
    ]
    side, x, y = min(
        candidates,
        key=lambda item: ((item[1] - center_x) ** 2 + (item[2] - center_y) ** 2),
    )
    return BoundaryProjection(x=x - event.width / 2, y=y - event.height / 2, side=side)


def _semantic_key(node: CanvasNode | None) -> str | None:
    if node is None:
        return None
    value = (node.payload or {}).get("bpmn_semantic_key")
    return value if isinstance(value, str) and value else None


def _ancestor(
    node: CanvasNode,
    nodes: Mapping[UUID, CanvasNode],
    *,
    node_type: str,
) -> CanvasNode | None:
    current = node
    seen: set[UUID] = set()
    while current.parent_node_id and current.parent_node_id not in seen:
        seen.add(current.parent_node_id)
        parent = nodes.get(current.parent_node_id)
        if parent is None:
            return None
        if parent.node_type == node_type:
            return parent
        current = parent
    return None


def classify_boundary_events(
    *,
    events: Iterable[CanvasNode],
    nodes: Mapping[UUID, CanvasNode],
    project_by_board: Mapping[UUID, UUID],
    definition_by_process_model: Mapping[UUID, BpmnDefinition],
) -> list[BoundaryAuditItem]:
    """Classify live rows without mutating ORM objects or the database."""

    results: list[BoundaryAuditItem] = []
    for event in events:
        project_id = project_by_board[event.board_id]
        parent = nodes.get(event.parent_node_id) if event.parent_node_id else None
        common = {"node_id": event.id, "board_id": event.board_id, "project_id": project_id}
        if parent is None:
            results.append(BoundaryAuditItem(**common, status="missing_parent", detail="Attached Activity row is missing"))
            continue
        parent_key = _semantic_key(parent)
        attached_key = (event.payload or {}).get("bpmn_attached_to_key")
        if (
            parent.node_type in {"bpmnContainer", "bpmnPool", "bpmnLane"}
            or not isinstance(attached_key, str)
            or not parent_key
            or attached_key != parent_key
        ):
            results.append(BoundaryAuditItem(**common, status="attachment_mismatch", detail="Parent and attachedTo semantic key disagree"))
            continue
        process = _ancestor(event, nodes, node_type="bpmnContainer")
        definition = (
            definition_by_process_model.get(process.model_object_id)
            if process is not None and process.model_object_id is not None
            else None
        )
        event_key = _semantic_key(event)
        normative_document = (definition.semantic_document or {}).get("normative_document") if definition else None
        if process is None or definition is None or not event_key or not isinstance(normative_document, dict):
            results.append(BoundaryAuditItem(**common, status="legacy_unmanaged", detail="No complete governed BPMN authority is available"))
            continue
        lane = _ancestor(event, nodes, node_type="bpmnLane")
        projection = project_to_activity_perimeter(parent, event)
        valid = abs(projection.x - event.x) <= GEOMETRY_TOLERANCE and abs(projection.y - event.y) <= GEOMETRY_TOLERANCE
        results.append(BoundaryAuditItem(
            **common,
            status="valid" if valid else "invalid_geometry",
            detail="Event centre is on the Activity perimeter" if valid else "Event centre is off the Activity perimeter",
            projected=None if valid else projection,
            definition_id=definition.id,
            process_id=process.id,
            semantic_node_key=event_key,
            target_lane_key=_semantic_key(lane),
        ))
    return results


async def audit_boundary_events(
    session: AsyncSession,
    *,
    project_id: UUID | None = None,
) -> tuple[list[BoundaryAuditItem], dict[str, int]]:
    board_query = select(Board).where(Board.deleted_at.is_(None))
    if project_id is not None:
        board_query = board_query.where(Board.project_id == project_id)
    boards = list((await session.scalars(board_query)).all())
    project_by_board = {board.id: board.project_id for board in boards}
    if not project_by_board:
        counts = {key: 0 for key in ("total", "valid", "invalid_geometry", "missing_parent", "attachment_mismatch", "legacy_unmanaged")}
        return [], counts
    nodes = list((await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id.in_(project_by_board), CanvasNode.deleted_at.is_(None),
    ))).all())
    node_by_id = {node.id: node for node in nodes}
    definitions = list((await session.scalars(select(BpmnDefinition).where(
        BpmnDefinition.project_id.in_(set(project_by_board.values())),
    ))).all())
    items = classify_boundary_events(
        events=(node for node in nodes if node.node_type == "bpmnBoundaryEvent"),
        nodes=node_by_id,
        project_by_board=project_by_board,
        definition_by_process_model={item.process_model_object_id: item for item in definitions},
    )
    raw = Counter(item.status for item in items)
    counts = {"total": len(items), **{key: raw[key] for key in ("valid", "invalid_geometry", "missing_parent", "attachment_mismatch", "legacy_unmanaged")}}
    return items, counts


__all__ = [
    "BoundaryAuditItem", "BoundaryProjection", "GEOMETRY_TOLERANCE",
    "audit_boundary_events", "classify_boundary_events", "project_to_activity_perimeter",
]
