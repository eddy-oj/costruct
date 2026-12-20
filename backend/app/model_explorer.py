from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .canvas_relationships import (
    catalogue_containment_relationship_view,
    relationship_view,
)
from .content_access_bulk import (
    effective_board_permissions,
    effective_model_object_permissions,
)
from .dependencies import project_role
from .model_objects import AESTHETIC_MODEL_OBJECT_TYPES
from .models import Board, CanvasEdge, CanvasNode, ModelObject, User

MAX_EXPLORER_OBJECTS = 250
MAX_EXPLORER_RELATIONSHIPS = 500
MAX_FRONTIER_PLACEMENTS = 2_000
MAX_FRONTIER_EDGES = 4_000
MAX_EXPLORER_PLACEMENTS = 5_000
MAX_EXPLORER_QUERY_SECONDS = 8


def _generic_relationship_type(item: dict[str, Any]) -> str:
    semantic_type = str(item.get("semanticType") or "connection")
    if semantic_type in {
        "catalogue-containment",
        "hierarchy",
        "organisation-chart-reporting",
    }:
        return "lineage"
    return semantic_type


def _relationship_key(item: dict[str, Any]) -> tuple[str, str, str, str, str]:
    source_id = str(item["sourceObjectId"])
    target_id = str(item["targetObjectId"])
    direction = str(item["direction"])
    if direction == "undirected" and source_id > target_id:
        source_id, target_id = target_id, source_id
    return (
        source_id,
        target_id,
        str(item["relationshipType"]),
        direction,
        str(item.get("label") or "").strip().casefold(),
    )


def collapse_relationship_occurrences(
    occurrences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Collapse board-local edge occurrences into canonical object relationships."""

    collapsed: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for occurrence in occurrences:
        key = _relationship_key(occurrence)
        relationship = collapsed.get(key)
        provenance = {
            "id": occurrence["id"],
            "boardId": occurrence["boardId"],
            "boardName": occurrence["boardName"],
            "boardRevision": occurrence["boardRevision"],
            "sourceNodeId": occurrence["sourceNodeId"],
            "targetNodeId": occurrence["targetNodeId"],
        }
        if relationship is None:
            relationship = {
                "id": "|".join(key),
                "sourceObjectId": key[0],
                "targetObjectId": key[1],
                "direction": key[3],
                "label": occurrence.get("label") or "Relationship",
                "relationshipType": key[2],
                "occurrences": [],
            }
            collapsed[key] = relationship
        if provenance not in relationship["occurrences"]:
            relationship["occurrences"].append(provenance)
    return sorted(
        collapsed.values(),
        key=lambda item: (
            item["relationshipType"], item["label"].casefold(), item["id"]
        ),
    )


def validate_lineage_relationships(relationships: list[dict[str, Any]]) -> None:
    """Reject a collapsed lineage that cannot be presented as a clear hierarchy."""

    parent_by_child: dict[str, str] = {}
    children_by_parent: defaultdict[str, set[str]] = defaultdict(set)
    for item in relationships:
        source_id = str(item["sourceObjectId"])
        target_id = str(item["targetObjectId"])
        if source_id == target_id:
            raise ValueError("This lineage contains a self-link and cannot be explored as a hierarchy.")
        previous_parent = parent_by_child.get(target_id)
        if previous_parent is not None and previous_parent != source_id:
            raise ValueError("This lineage gives one object more than one parent. Choose or correct a single parent before sharing this view.")
        parent_by_child[target_id] = source_id
        children_by_parent[source_id].add(target_id)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(object_id: str) -> None:
        if object_id in visiting:
            raise ValueError("This lineage contains a cycle and cannot be explored as a hierarchy.")
        if object_id in visited:
            return
        visiting.add(object_id)
        for child_id in children_by_parent.get(object_id, set()):
            visit(child_id)
        visiting.remove(object_id)
        visited.add(object_id)

    for object_id in set(parent_by_child) | set(children_by_parent):
        visit(object_id)


def relationship_hops(
    relationships: list[dict[str, Any]],
    focus_object_id: str,
    depth: int,
    direction: str | None = None,
) -> dict[str, int]:
    """Return bounded graph distance while respecting traversal direction at every hop."""

    def neighbors(item: dict[str, Any], current_id: str) -> list[str]:
        source_id = str(item["sourceObjectId"])
        target_id = str(item["targetObjectId"])
        relation_direction = str(item.get("direction") or "source-to-target")
        if direction == "undirected":
            if relation_direction != "undirected":
                return []
            return [target_id] if source_id == current_id else [source_id] if target_id == current_id else []
        if direction == "incoming":
            if relation_direction in {"undirected", "bidirectional"}:
                return [target_id] if source_id == current_id else [source_id] if target_id == current_id else []
            return [source_id] if target_id == current_id else []
        if direction == "outgoing":
            if relation_direction in {"undirected", "bidirectional"}:
                return [target_id] if source_id == current_id else [source_id] if target_id == current_id else []
            return [target_id] if source_id == current_id else []
        return [target_id] if source_id == current_id else [source_id] if target_id == current_id else []

    relationships_by_object: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in relationships:
        relationships_by_object[str(item["sourceObjectId"])].append(item)
        relationships_by_object[str(item["targetObjectId"])].append(item)

    hops = {focus_object_id: 0}
    pending: deque[str] = deque([focus_object_id])
    while pending:
        current_id = pending.popleft()
        if hops[current_id] >= depth:
            continue
        for item in relationships_by_object.get(current_id, []):
            for connected_id in neighbors(item, current_id):
                if connected_id in hops:
                    continue
                hops[connected_id] = hops[current_id] + 1
                pending.append(connected_id)
    return hops


async def model_object_neighborhood(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    *,
    focus_object_id: UUID,
    board_id: UUID | None = None,
    view: str = "relationships",
    depth: int = 1,
    relationship_type: str | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    try:
        async with asyncio.timeout(MAX_EXPLORER_QUERY_SECONDS):
            return await _model_object_neighborhood(
                session,
                project_id,
                user,
                focus_object_id=focus_object_id,
                board_id=board_id,
                view=view,
                depth=depth,
                relationship_type=relationship_type,
                direction=direction,
            )
    except TimeoutError as error:
        raise ValueError(
            "This neighbourhood took too long to explore. Reduce the levels or choose a relationship type."
        ) from error


async def _model_object_neighborhood(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    *,
    focus_object_id: UUID,
    board_id: UUID | None = None,
    view: str = "relationships",
    depth: int = 1,
    relationship_type: str | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    if view not in {"relationships", "lineage"}:
        raise ValueError("view must be relationships or lineage")
    if depth < 1 or depth > 3:
        raise ValueError("depth must be between 1 and 3")
    if view == "lineage" and board_id is None:
        raise ValueError("A board is required for lineage exploration.")
    if direction not in {None, "incoming", "outgoing", "undirected"}:
        raise ValueError("direction is not supported")

    role = await project_role(session, project_id, user.id)
    boards = list(await session.scalars(select(Board).where(
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
    )))
    board_permissions = await effective_board_permissions(
        session, project_id, user.id, {item.id for item in boards}, role=role
    )
    visible_boards = {
        item.id: item for item in boards
        if board_permissions.get(item.id, "none") != "none"
    }
    if board_id is not None and board_id not in visible_boards:
        raise LookupError("Board not found")
    selected_board_ids = {board_id} if board_id is not None else set(visible_boards)

    focus_object = await session.scalar(select(ModelObject).where(
        ModelObject.project_id == project_id,
        ModelObject.id == focus_object_id,
        ModelObject.deleted_at.is_(None),
        ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
        ModelObject.object_type != "dbmlTableContract",
    ))
    objects = [focus_object] if focus_object is not None else []
    object_permissions = await effective_model_object_permissions(
        session, project_id, user.id, {item.id for item in objects}, role=role
    )
    objects_by_id = {
        item.id: item for item in objects
        if object_permissions.get(item.id, "none") != "none"
    }
    if focus_object_id not in objects_by_id:
        raise LookupError("Model object not found")

    # Expand from the selected object instead of materialising the whole project graph.
    all_nodes_by_id: dict[UUID, CanvasNode] = {}
    explicit_edges_by_id: dict[UUID, CanvasEdge] = {}
    occurrence_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    seen_object_ids: set[UUID] = set()
    frontier_object_ids: set[UUID] = {focus_object_id}

    for _hop in range(depth):
        if not frontier_object_ids or not selected_board_ids:
            break
        frontier_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id.in_(selected_board_ids),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.model_object_id.in_(frontier_object_ids),
        ).order_by(CanvasNode.id).limit(MAX_FRONTIER_PLACEMENTS + 1)))
        if len(frontier_nodes) > MAX_FRONTIER_PLACEMENTS:
            raise ValueError("This level has too many board locations. Choose a relationship type or a more specific object.")
        all_nodes_by_id.update((item.id, item) for item in frontier_nodes)
        frontier_node_ids = {item.id for item in frontier_nodes}
        if not frontier_node_ids:
            break

        incident_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id.in_(selected_board_ids),
            CanvasEdge.deleted_at.is_(None),
            or_(
                CanvasEdge.source_node_id.in_(frontier_node_ids),
                CanvasEdge.target_node_id.in_(frontier_node_ids),
            ),
        ).order_by(CanvasEdge.id).limit(MAX_FRONTIER_EDGES + 1)))
        if len(incident_edges) > MAX_FRONTIER_EDGES:
            raise ValueError("This object has too many relationships for one request. Choose a more specific object.")
        explicit_edges_by_id.update((item.id, item) for item in incident_edges)

        endpoint_ids = {
            node_id
            for item in incident_edges
            for node_id in (item.source_node_id, item.target_node_id)
            if node_id is not None
        }
        parent_ids = {item.parent_node_id for item in frontier_nodes if item.parent_node_id is not None}
        related_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id.in_(selected_board_ids),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.model_object_id.is_not(None),
            or_(
                CanvasNode.id.in_(endpoint_ids | parent_ids),
                CanvasNode.parent_node_id.in_(frontier_node_ids),
            ),
        ).order_by(CanvasNode.id).limit(MAX_FRONTIER_PLACEMENTS + 1)))
        if len(related_nodes) > MAX_FRONTIER_PLACEMENTS:
            raise ValueError("This level has too many connected locations. Reduce the levels.")
        all_nodes_by_id.update((item.id, item) for item in related_nodes)

        candidate_ids = {
            item.model_object_id for item in frontier_nodes + related_nodes
            if item.model_object_id is not None
        }
        missing_ids = candidate_ids - set(objects_by_id)
        if missing_ids:
            if len(missing_ids) > MAX_EXPLORER_OBJECTS:
                raise ValueError("This level connects too many model objects for one request. Choose a more specific object.")
            candidate_objects = list(await session.scalars(select(ModelObject).where(
                ModelObject.project_id == project_id,
                ModelObject.id.in_(missing_ids),
                ModelObject.deleted_at.is_(None),
                ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
                ModelObject.object_type != "dbmlTableContract",
            )))
            candidate_permissions = await effective_model_object_permissions(
                session, project_id, user.id, {item.id for item in candidate_objects}, role=role
            )
            objects_by_id.update({
                item.id: item for item in candidate_objects
                if candidate_permissions.get(item.id, "none") != "none"
            })

        permitted_nodes = {
            node_id: node for node_id, node in all_nodes_by_id.items()
            if node.model_object_id in objects_by_id
        }
        wave_occurrences: list[dict[str, Any]] = []
        explicit_hierarchy_pairs: set[tuple[str, str]] = set()
        for edge in explicit_edges_by_id.values():
            source = permitted_nodes.get(edge.source_node_id) if edge.source_node_id else None
            target = permitted_nodes.get(edge.target_node_id) if edge.target_node_id else None
            if source is None or target is None:
                continue
            projected = relationship_view(edge, permitted_nodes, visible_boards)
            occurrence = {
                "id": projected["id"], "boardId": projected["boardId"],
                "boardName": projected["boardName"], "boardRevision": visible_boards[edge.board_id].revision,
                "sourceNodeId": projected["source"], "targetNodeId": projected["target"],
                "sourceObjectId": str(source.model_object_id), "targetObjectId": str(target.model_object_id),
                "direction": projected["direction"], "label": projected["label"] or "Relationship",
                "relationshipType": _generic_relationship_type(projected),
            }
            wave_occurrences.append(occurrence)
            if projected["hierarchical"]:
                explicit_hierarchy_pairs.add((projected["source"], projected["target"]))
        for child in permitted_nodes.values():
            projected = catalogue_containment_relationship_view(child, permitted_nodes, visible_boards)
            if projected is None or (projected["source"], projected["target"]) in explicit_hierarchy_pairs:
                continue
            source = permitted_nodes.get(UUID(projected["source"]))
            target = permitted_nodes.get(UUID(projected["target"]))
            if source is None or target is None:
                continue
            wave_occurrences.append({
                "id": projected["id"], "boardId": projected["boardId"],
                "boardName": projected["boardName"], "boardRevision": visible_boards[child.board_id].revision,
                "sourceNodeId": projected["source"], "targetNodeId": projected["target"],
                "sourceObjectId": str(source.model_object_id), "targetObjectId": str(target.model_object_id),
                "direction": projected["direction"], "label": "Contains", "relationshipType": "lineage",
            })
        for occurrence in wave_occurrences:
            occurrence_by_key[(occurrence["id"], occurrence["sourceNodeId"], occurrence["targetNodeId"])] = occurrence

        collapsed_wave = collapse_relationship_occurrences(list(occurrence_by_key.values()))
        if view == "lineage":
            collapsed_wave = [item for item in collapsed_wave if item["relationshipType"] == "lineage"]
        elif relationship_type:
            collapsed_wave = [item for item in collapsed_wave if item["relationshipType"] == relationship_type]
        wave_hops = relationship_hops(collapsed_wave, str(focus_object_id), _hop + 1, direction)
        seen_object_ids.update(frontier_object_ids)
        frontier_object_ids = {UUID(item) for item, hop in wave_hops.items() if hop == _hop + 1} - seen_object_ids

    nodes_by_id = {
        node_id: node for node_id, node in all_nodes_by_id.items()
        if node.model_object_id in objects_by_id
    }
    explicit_occurrences: list[dict[str, Any]] = []
    explicit_hierarchy_pairs: set[tuple[str, str]] = set()
    for edge in explicit_edges_by_id.values():
        source = nodes_by_id.get(edge.source_node_id) if edge.source_node_id else None
        target = nodes_by_id.get(edge.target_node_id) if edge.target_node_id else None
        if source is None or target is None:
            continue
        projected = relationship_view(edge, nodes_by_id, visible_boards)
        occurrence = {
            "id": projected["id"],
            "boardId": projected["boardId"],
            "boardName": projected["boardName"],
            "boardRevision": visible_boards[edge.board_id].revision,
            "sourceNodeId": projected["source"],
            "targetNodeId": projected["target"],
            "sourceObjectId": str(source.model_object_id),
            "targetObjectId": str(target.model_object_id),
            "direction": projected["direction"],
            "label": projected["label"] or "Relationship",
            "relationshipType": _generic_relationship_type(projected),
        }
        explicit_occurrences.append(occurrence)
        if projected["hierarchical"]:
            explicit_hierarchy_pairs.add((projected["source"], projected["target"]))

    derived_occurrences: list[dict[str, Any]] = []
    for child in nodes_by_id.values():
        projected = catalogue_containment_relationship_view(
            child, nodes_by_id, visible_boards
        )
        if projected is None or (projected["source"], projected["target"]) in explicit_hierarchy_pairs:
            continue
        source = nodes_by_id.get(UUID(projected["source"]))
        target = nodes_by_id.get(UUID(projected["target"]))
        if source is None or target is None:
            continue
        derived_occurrences.append({
            "id": projected["id"],
            "boardId": projected["boardId"],
            "boardName": projected["boardName"],
            "boardRevision": visible_boards[child.board_id].revision,
            "sourceNodeId": projected["source"],
            "targetNodeId": projected["target"],
            "sourceObjectId": str(source.model_object_id),
            "targetObjectId": str(target.model_object_id),
            "direction": projected["direction"],
            "label": "Contains",
            "relationshipType": "lineage",
        })

    relationships = collapse_relationship_occurrences(
        explicit_occurrences + derived_occurrences
    )
    if view == "lineage":
        relationships = [
            item for item in relationships if item["relationshipType"] == "lineage"
        ]
    elif relationship_type:
        relationships = [
            item for item in relationships
            if item["relationshipType"] == relationship_type
        ]

    focus_id = str(focus_object_id)
    hop_by_object = relationship_hops(relationships, focus_id, depth, direction)

    included_ids = set(hop_by_object)
    included_relationships = [
        item for item in relationships
        if item["sourceObjectId"] in included_ids
        and item["targetObjectId"] in included_ids
        and min(hop_by_object[item["sourceObjectId"]], hop_by_object[item["targetObjectId"]]) < depth
    ]
    if view == "lineage":
        validate_lineage_relationships(included_relationships)

    included_uuid_ids = {UUID(item) for item in included_ids}
    placement_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id.in_(selected_board_ids),
        CanvasNode.deleted_at.is_(None),
        CanvasNode.model_object_id.in_(included_uuid_ids),
    ).order_by(CanvasNode.id).limit(MAX_EXPLORER_PLACEMENTS + 1))) if selected_board_ids else []
    placements_truncated = len(placement_nodes) > MAX_EXPLORER_PLACEMENTS
    placement_nodes = placement_nodes[:MAX_EXPLORER_PLACEMENTS]
    placements_by_object: defaultdict[UUID, list[dict[str, Any]]] = defaultdict(list)
    for node in sorted(placement_nodes, key=lambda item: (
        visible_boards[item.board_id].name.casefold(), item.sort_order, str(item.id)
    )):
        placements_by_object[node.model_object_id].append({
            "boardId": str(node.board_id), "boardName": visible_boards[node.board_id].name, "nodeId": str(node.id),
        })
    object_rows = []
    for object_id in included_ids:
        item = objects_by_id.get(UUID(object_id))
        if item is None:
            continue
        object_rows.append({
            "id": str(item.id),
            "name": item.name,
            "objectType": item.object_type,
            "hop": hop_by_object[object_id],
            "placements": placements_by_object.get(item.id, []),
        })
    object_rows.sort(key=lambda item: (item["hop"], item["name"].casefold(), item["id"]))

    total_objects = len(object_rows)
    total_relationships = len(included_relationships)
    object_rows = object_rows[:MAX_EXPLORER_OBJECTS]
    kept_ids = {item["id"] for item in object_rows}
    included_relationships = [
        item for item in included_relationships
        if item["sourceObjectId"] in kept_ids and item["targetObjectId"] in kept_ids
    ][:MAX_EXPLORER_RELATIONSHIPS]
    return {
        "view": view,
        "boardId": str(board_id) if board_id else None,
        "focusObjectId": focus_id,
        "depth": depth,
        "objects": object_rows,
        "relationships": included_relationships,
        "counts": {
            "totalObjects": total_objects,
            "totalRelationships": total_relationships,
            "returnedObjects": len(object_rows),
            "returnedRelationships": len(included_relationships),
        },
        "truncated": (
            total_objects > len(object_rows)
            or total_relationships > len(included_relationships)
            or placements_truncated
        ),
    }
