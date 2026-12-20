from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .canvas_semantics import canvas_node_semantics, is_model_object_placement
from .models import Board, CanvasEdge, CanvasNode

HIERARCHY_EDGE_STYLE_KEY = "hierarchyRelationship"
SEMANTIC_RELATIONSHIP_STYLE_KEY = "relationshipType"
CATALOGUE_CONTAINMENT = "catalogue-containment"
MAX_RELATIONSHIP_NODES = 250
MAX_RELATIONSHIPS = 500
VISUAL_ATTACHMENT_PARENT_RELATION = "visual_attachment"
VISUAL_GROUP_CREATION_DISABLED = "visual_group_creation_disabled"
VISUAL_ATTACHMENT_SOURCE_NODE_TYPES = frozenset({"text", "rect", "circle", "code", "icon", "image"})
VISUAL_ATTACHMENT_TARGET_NODE_TYPES = frozenset({"rect", "circle", "code", "icon", "image", "container"})
BADGE_ANCHORS = frozenset({"top-left", "top-right", "bottom-left", "bottom-right", "free"})


def _node_payload(node: Any) -> dict[str, Any]:
    return node.payload if isinstance(getattr(node, "payload", None), dict) else {}


def is_visual_group_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and payload.get("visualGroup") is True


def is_visual_attachment(node: Any) -> bool:
    return _node_payload(node).get("parentRelation") == VISUAL_ATTACHMENT_PARENT_RELATION


def is_badge_attachment_payload(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    badge = payload.get("badge")
    return (
        payload.get("parentRelation") == VISUAL_ATTACHMENT_PARENT_RELATION
        and payload.get("attachmentRole") == "badge"
        and isinstance(badge, dict)
        and badge.get("version") == 1
        and badge.get("source") in {"manual", "managed"}
        and badge.get("anchor") in BADGE_ANCHORS
    )


def is_badge_attachment(node: Any) -> bool:
    return is_badge_attachment_payload(_node_payload(node))


def _is_semantic_canvas_item(node: Any) -> bool:
    return is_model_object_placement(node) or _node_payload(node).get("modelObjectReference") is True


def _is_managed_canvas_node(node: Any) -> bool:
    node_type = str(getattr(node, "node_type", "") or "")
    return (
        node_type.startswith(("bpmn", "dbml"))
        or node_type in {"timeline", "combinedTimelineView"}
    )


def visual_attachment_policy_error(child: Any, parent: Any) -> str | None:
    """Return a stable validation code when a proposed visual attachment is invalid."""

    if child is None or parent is None:
        return "visual_attachment_parent_not_found"
    if getattr(child, "id", None) == getattr(parent, "id", None):
        return "canvas_parent_cycle"
    if getattr(child, "deleted_at", None) is not None or getattr(parent, "deleted_at", None) is not None:
        return "visual_attachment_parent_not_found"
    if getattr(child, "board_id", None) != getattr(parent, "board_id", None):
        return "canvas_parent_board_mismatch"
    child_payload = _node_payload(child)
    parent_payload = _node_payload(parent)
    badge = is_badge_attachment(child)
    if child_payload.get("attachmentRole") == "badge" and not badge:
        return "visual_attachment_invalid_child"
    if _is_managed_canvas_node(child):
        return "visual_attachment_managed_node"
    if _is_semantic_canvas_item(child):
        return "visual_attachment_semantic_child"
    if str(getattr(child, "node_type", "")) not in VISUAL_ATTACHMENT_SOURCE_NODE_TYPES:
        return "visual_attachment_invalid_child"
    if parent_payload.get("visualGroup") is True or parent_payload.get("attachmentRole") == "badge":
        return "visual_attachment_invalid_parent"
    if (
        not badge
        and
        str(getattr(parent, "node_type", "")) not in VISUAL_ATTACHMENT_TARGET_NODE_TYPES
        and not _is_semantic_canvas_item(parent)
        and not _is_managed_canvas_node(parent)
    ):
        return "visual_attachment_invalid_parent"
    if bool(getattr(child, "locked", False)) or bool(getattr(parent, "locked", False)):
        return "visual_attachment_locked_or_hidden"
    if bool(getattr(child, "hidden", False)) or bool(getattr(parent, "hidden", False)):
        return "visual_attachment_locked_or_hidden"
    if getattr(child, "layer_index", None) != getattr(parent, "layer_index", None):
        return "visual_attachment_layer_mismatch"
    return None


def relationship_direction(edge: CanvasEdge) -> str:
    style = edge.style if isinstance(edge.style, dict) else {}
    if style.get("bidirectional") is True:
        return "bidirectional"
    return "source-to-target" if edge.directed else "undirected"


def relationship_kind(edge: CanvasEdge, nodes_by_id: dict[UUID, CanvasNode]) -> str:
    style = edge.style if isinstance(edge.style, dict) else {}
    if style.get(HIERARCHY_EDGE_STYLE_KEY) is True:
        return "hierarchy"
    if style.get("orgChartReporting") is True:
        return "organisation-chart-reporting"
    if style.get("bpmnFlow") is True:
        return "bpmn"
    return "ordinary"


def semantic_relationship_type(edge: CanvasEdge, nodes_by_id: dict[UUID, CanvasNode]) -> str:
    style = edge.style if isinstance(edge.style, dict) else {}
    configured = style.get(SEMANTIC_RELATIONSHIP_STYLE_KEY)
    if configured in {"business-flow", "enablement"}:
        return str(configured)
    kind = relationship_kind(edge, nodes_by_id)
    return {
        "hierarchy": "hierarchy",
        "bpmn": "bpmn-flow",
        "organisation-chart-reporting": "organisation-chart-reporting",
    }.get(kind, "connection")


def filter_relationship_neighborhood(
    result: dict[str, Any],
    *,
    semantic_type: str | None = None,
    direction: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """Filter a complete, permission-safe neighbourhood before response limits apply."""

    allowed_types = {
        CATALOGUE_CONTAINMENT, "hierarchy", "business-flow", "enablement",
        "connection", "bpmn-flow", "organisation-chart-reporting", "attachment",
    }
    if semantic_type is not None and semantic_type not in allowed_types:
        raise ValueError("semantic_type is not supported")
    if direction is not None and direction not in {"incoming", "outgoing", "undirected"}:
        raise ValueError("direction is not supported")
    starting_ids = set(result["startingNodeIds"])
    nodes_by_id = {item["id"]: item for item in result["nodes"]}
    needle = (query or "").strip().casefold()

    def matches(item: dict[str, Any]) -> bool:
        if semantic_type is not None and item.get("semanticType") != semantic_type:
            return False
        source = item.get("source")
        target = item.get("target")
        if direction == "incoming" and target not in starting_ids:
            return False
        if direction == "outgoing" and source not in starting_ids:
            return False
        if direction == "undirected" and item.get("direction") != "undirected":
            return False
        if needle:
            searchable = " ".join((
                str(item.get("label") or ""),
                str(nodes_by_id.get(source, {}).get("label") or ""),
                str(nodes_by_id.get(target, {}).get("label") or ""),
            )).casefold()
            if needle not in searchable:
                return False
        return True

    relationships = [item for item in result["relationships"] if matches(item)]
    included_ids = set(starting_ids)
    for item in relationships:
        included_ids.update(value for value in (item.get("source"), item.get("target")) if value)
    result["relationships"] = relationships
    result["nodes"] = [item for item in result["nodes"] if item["id"] in included_ids]
    return result


def org_chart_reporting_policy_error(
    nodes: Iterable[CanvasNode],
    edges: Iterable[CanvasEdge],
) -> str | None:
    """Validate the final reporting graph for all organisation charts on a board."""

    live_nodes = {node.id: node for node in nodes if getattr(node, "deleted_at", None) is None}
    chart_ids = {
        node.id for node in live_nodes.values()
        if _node_payload(node).get("orgChart") is True
    }

    def chart_for_role(node: CanvasNode | None) -> UUID | None:
        if node is None or _node_payload(node).get("orgChartRole") is not True:
            return None
        configured = _node_payload(node).get("orgChartId")
        try:
            configured_id = UUID(str(configured)) if configured else None
        except (TypeError, ValueError):
            configured_id = None
        if configured_id in chart_ids:
            return configured_id
        parent_id = node.parent_node_id
        seen: set[UUID] = set()
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            if parent_id in chart_ids:
                return parent_id
            parent_id = live_nodes.get(parent_id).parent_node_id if live_nodes.get(parent_id) else None
        return None

    parent_by_chart: dict[UUID, dict[UUID, UUID]] = {}
    pairs_by_chart: dict[UUID, set[tuple[UUID, UUID]]] = {}
    for edge in edges:
        if getattr(edge, "deleted_at", None) is not None:
            continue
        style = edge.style if isinstance(edge.style, dict) else {}
        if style.get("orgChartReporting") is not True:
            continue
        if not edge.directed:
            return "org_chart_reporting_must_be_directed"
        source = live_nodes.get(edge.source_node_id) if edge.source_node_id else None
        target = live_nodes.get(edge.target_node_id) if edge.target_node_id else None
        source_chart = chart_for_role(source)
        target_chart = chart_for_role(target)
        if source_chart is None or target_chart is None:
            return "org_chart_reporting_endpoint_invalid"
        if source_chart != target_chart:
            return "org_chart_reporting_cross_chart"
        if source.id == target.id:
            return "org_chart_reporting_self"
        pair = (source.id, target.id)
        pairs = pairs_by_chart.setdefault(source_chart, set())
        if pair in pairs:
            return "org_chart_reporting_duplicate"
        pairs.add(pair)
        parents = parent_by_chart.setdefault(source_chart, {})
        if target.id in parents:
            return "org_chart_reporting_multiple_managers"
        parents[target.id] = source.id

    for parents in parent_by_chart.values():
        for role_id in set(parents) | set(parents.values()):
            seen: set[UUID] = set()
            cursor: UUID | None = role_id
            while cursor is not None:
                if cursor in seen:
                    return "org_chart_reporting_cycle"
                seen.add(cursor)
                cursor = parents.get(cursor)
    return None


def relationship_view(
    edge: CanvasEdge,
    nodes_by_id: dict[UUID, CanvasNode],
    boards_by_id: dict[UUID, Board] | None = None,
) -> dict[str, Any]:
    style = edge.style if isinstance(edge.style, dict) else {}
    kind = relationship_kind(edge, nodes_by_id)
    source = nodes_by_id.get(edge.source_node_id) if edge.source_node_id else None
    target = nodes_by_id.get(edge.target_node_id) if edge.target_node_id else None
    board = boards_by_id.get(edge.board_id) if boards_by_id else None
    return {
        "id": str(edge.id),
        "boardId": str(edge.board_id),
        "boardName": board.name if board else None,
        "source": str(edge.source_node_id) if edge.source_node_id else None,
        "target": str(edge.target_node_id) if edge.target_node_id else None,
        "sourceModelObjectId": str(source.model_object_id) if is_model_object_placement(source) else None,
        "targetModelObjectId": str(target.model_object_id) if is_model_object_placement(target) else None,
        "direction": relationship_direction(edge),
        "label": edge.label or ("Contains" if kind == "hierarchy" else ""),
        "hierarchical": kind == "hierarchy",
        "kind": kind,
        "semanticType": semantic_relationship_type(edge, nodes_by_id),
        "bpmnType": style.get("bpmnFlowKind") if kind == "bpmn" else None,
    }


def catalogue_containment_relationship_id(child: CanvasNode) -> UUID:
    return uuid5(NAMESPACE_URL, f"costruct:catalogue-containment:{child.id}")


def _catalogue_source(node: CanvasNode | None) -> dict[str, Any] | None:
    if not is_model_object_placement(node):
        return None
    source = _node_payload(node).get("catalogueSource")
    return source if isinstance(source, dict) else None


def catalogue_containment_relationship_view(
    child: CanvasNode,
    nodes_by_id: dict[UUID, CanvasNode],
    boards_by_id: dict[UUID, Board] | None = None,
) -> dict[str, Any] | None:
    """Project exact catalogue parentage without treating layout parenting as meaning."""

    if child.parent_node_id is None:
        return None
    parent = nodes_by_id.get(child.parent_node_id)
    child_source = _catalogue_source(child)
    parent_source = _catalogue_source(parent)
    if parent is None or child_source is None or parent_source is None:
        return None
    if child_source.get("parentStableKey") != parent_source.get("stableKey"):
        return None
    exact_source_fields = ("source", "catalogueKey", "catalogueVersion", "catalogueDigest")
    if any(child_source.get(field) != parent_source.get(field) for field in exact_source_fields):
        return None
    board = boards_by_id.get(child.board_id) if boards_by_id else None
    return {
        "id": str(catalogue_containment_relationship_id(child)),
        "boardId": str(child.board_id),
        "boardName": board.name if board else None,
        "source": str(parent.id),
        "target": str(child.id),
        "sourceModelObjectId": str(parent.model_object_id),
        "targetModelObjectId": str(child.model_object_id),
        "direction": "source-to-target",
        "label": "Contains",
        "hierarchical": True,
        "kind": "hierarchy",
        "semanticType": CATALOGUE_CONTAINMENT,
        "bpmnType": None,
    }


def attachment_relationship_id(child: CanvasNode) -> UUID:
    """Use the child identity because one node can have at most one visual parent."""

    return uuid5(NAMESPACE_URL, f"costruct:canvas-attachment:{child.id}")


def attachment_relationship_view(
    child: CanvasNode,
    nodes_by_id: dict[UUID, CanvasNode],
    boards_by_id: dict[UUID, Board] | None = None,
) -> dict[str, Any] | None:
    if not is_visual_attachment(child) or child.parent_node_id is None:
        return None
    parent = nodes_by_id.get(child.parent_node_id)
    if parent is None:
        return None
    board = boards_by_id.get(child.board_id) if boards_by_id else None
    return {
        "id": str(attachment_relationship_id(child)),
        "boardId": str(child.board_id),
        "boardName": board.name if board else None,
        "source": str(parent.id),
        "target": str(child.id),
        "sourceModelObjectId": str(parent.model_object_id) if is_model_object_placement(parent) else None,
        "targetModelObjectId": str(child.model_object_id) if is_model_object_placement(child) else None,
        "direction": "source-to-target",
        "label": "Attached",
        "hierarchical": False,
        "kind": "attachment",
        "semanticType": "attachment",
        "bpmnType": None,
    }


def attachment_relationship_views(
    nodes_by_id: dict[UUID, CanvasNode],
    boards_by_id: dict[UUID, Board] | None = None,
    *,
    child_ids: Iterable[UUID] | None = None,
) -> list[dict[str, Any]]:
    selected_ids = set(child_ids) if child_ids is not None else None
    children = sorted(
        (
            node for node in nodes_by_id.values()
            if (selected_ids is None or node.id in selected_ids) and is_visual_attachment(node)
        ),
        key=lambda node: (str(node.board_id), node.sort_order, str(node.id)),
    )
    return [
        projected
        for child in children
        if (projected := attachment_relationship_view(child, nodes_by_id, boards_by_id)) is not None
    ]


def relationship_views(
    edges: Iterable[CanvasEdge],
    nodes_by_id: dict[UUID, CanvasNode],
    boards_by_id: dict[UUID, Board] | None = None,
) -> list[dict[str, Any]]:
    return [relationship_view(edge, nodes_by_id, boards_by_id) for edge in edges] + attachment_relationship_views(
        nodes_by_id,
        boards_by_id,
    )


async def relationship_neighborhood(
    session: AsyncSession,
    project_id: UUID,
    *,
    node_id: UUID | None = None,
    model_object_id: UUID | None = None,
    board_id: UUID | None = None,
    scope: str = "project",
    depth: int = 1,
    visible_node_ids: set[UUID] | None = None,
) -> dict[str, Any]:
    if scope not in {"board", "project"}:
        raise ValueError("scope must be board or project")
    if depth < 1 or depth > 3:
        raise ValueError("depth must be between 1 and 3")
    if scope == "board" and not board_id:
        raise ValueError("board_id is required for board scope")
    boards = list(await session.scalars(select(Board).where(
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
    )))
    boards_by_id = {item.id: item for item in boards}
    if board_id and board_id not in boards_by_id:
        raise ValueError("Board not found in this project")
    allowed_board_ids = {board_id} if scope == "board" and board_id else set(boards_by_id)
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id.in_(allowed_board_ids),
        CanvasNode.deleted_at.is_(None),
    ))) if allowed_board_ids else []
    if visible_node_ids is not None:
        nodes = [item for item in nodes if item.id in visible_node_ids]
    nodes_by_id = {item.id: item for item in nodes}
    selected = nodes_by_id.get(node_id) if node_id else None
    if node_id and not selected:
        raise ValueError("Node not found in the selected relationship scope")
    resolved_model_object_id = model_object_id or (selected.model_object_id if selected else None)
    starting_ids = {
        item.id for item in nodes
        if resolved_model_object_id and resolved_model_object_id in {
            item.model_object_id,
            item.source_model_object_id,
        }
        and is_model_object_placement(item)
    } if scope == "project" and resolved_model_object_id else ({selected.id} if selected else set())
    if not starting_ids and resolved_model_object_id:
        starting_ids = {
            item.id for item in nodes
            if resolved_model_object_id in {item.model_object_id, item.source_model_object_id}
            and is_model_object_placement(item)
        }
    if not starting_ids:
        raise ValueError("No matching item placements were found")
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id.in_(allowed_board_ids),
        CanvasEdge.deleted_at.is_(None),
    ))) if allowed_board_ids else []
    included_node_ids = set(starting_ids)
    included_relationship_ids: set[str] = set()
    frontier = set(starting_ids)
    placements_by_model_object: dict[UUID, set[UUID]] = {}
    for node in nodes:
        if is_model_object_placement(node):
            placements_by_model_object.setdefault(node.model_object_id, set()).add(node.id)
    explicit_relationships = [
        relationship_view(edge, nodes_by_id, boards_by_id)
        for edge in edges
        if edge.source_node_id in nodes_by_id
        and edge.target_node_id in nodes_by_id
        and is_model_object_placement(nodes_by_id[edge.source_node_id])
        and is_model_object_placement(nodes_by_id[edge.target_node_id])
    ]
    explicit_hierarchy_pairs = {
        (item["source"], item["target"])
        for item in explicit_relationships
        if item["kind"] == "hierarchy"
    }
    containment_relationships = [
        projected
        for child in nodes
        if (projected := catalogue_containment_relationship_view(child, nodes_by_id, boards_by_id)) is not None
        and (projected["source"], projected["target"]) not in explicit_hierarchy_pairs
    ]
    attachment_relationships = attachment_relationship_views(nodes_by_id, boards_by_id)
    all_relationships = explicit_relationships + containment_relationships + attachment_relationships
    relationships_by_id = {item["id"]: item for item in all_relationships}
    hop_by_node_id = {item: 0 for item in starting_ids}
    for hop in range(1, depth + 1):
        expanded_frontier = set(frontier)
        if scope == "project":
            for current_id in frontier:
                current = nodes_by_id.get(current_id)
                if current and is_model_object_placement(current):
                    expanded_frontier.update(placements_by_model_object.get(current.model_object_id, set()))
        next_frontier: set[UUID] = set()
        for relationship in all_relationships:
            endpoint_ids = {
                UUID(value) for value in (relationship.get("source"), relationship.get("target"))
                if value is not None and UUID(value) in nodes_by_id
            }
            if not endpoint_ids.intersection(expanded_frontier):
                continue
            included_relationship_ids.add(relationship["id"])
            next_frontier.update(endpoint_ids - included_node_ids)
            included_node_ids.update(endpoint_ids)
        for node_id_value in next_frontier:
            hop_by_node_id.setdefault(node_id_value, hop)
        frontier = next_frontier
        if not frontier:
            break
    included_relationships = sorted(
        (relationships_by_id[item] for item in included_relationship_ids),
        key=lambda item: (str(item.get("boardId")), str(item.get("semanticType")), str(item.get("id"))),
    )
    return {
        "scope": scope,
        "depth": depth,
        "startingNodeIds": [str(value) for value in sorted(starting_ids, key=str)],
        "nodes": [{
            "id": str(node.id),
            "boardId": str(node.board_id),
            "boardName": boards_by_id[node.board_id].name,
            "modelObjectId": str(node.model_object_id) if is_model_object_placement(node) else None,
            "sourceModelObjectId": str(node.source_model_object_id) if node.source_model_object_id else None,
            "nodeSemantics": canvas_node_semantics(node),
            "label": (node.label or {}).get("text") or node.node_type,
            "nodeType": node.node_type,
            "parentNodeId": str(node.parent_node_id) if node.parent_node_id else None,
            "hop": hop_by_node_id.get(node.id, depth),
        } for node in sorted(
            (item for item in nodes if item.id in included_node_ids),
            key=lambda item: (hop_by_node_id.get(item.id, depth), str(item.board_id), item.sort_order, str(item.id)),
        )],
        "relationships": included_relationships,
    }


def truncate_relationship_neighborhood(
    result: dict[str, Any],
    *,
    max_nodes: int = MAX_RELATIONSHIP_NODES,
    max_relationships: int = MAX_RELATIONSHIPS,
) -> dict[str, Any]:
    total_nodes = len(result["nodes"])
    total_relationships = len(result["relationships"])
    kept_nodes = result["nodes"][:max_nodes]
    kept_ids = {item["id"] for item in kept_nodes}
    eligible_relationships = [
        item for item in result["relationships"]
        if item.get("source") in kept_ids and item.get("target") in kept_ids
    ]
    kept_relationships = eligible_relationships[:max_relationships]
    result["nodes"] = kept_nodes
    result["relationships"] = kept_relationships
    result["startingNodeIds"] = [item for item in result["startingNodeIds"] if item in kept_ids]
    result["counts"] = {
        "totalNodes": total_nodes,
        "totalRelationships": total_relationships,
        "returnedNodes": len(kept_nodes),
        "returnedRelationships": len(kept_relationships),
    }
    result["truncated"] = total_nodes > len(kept_nodes) or total_relationships > len(kept_relationships)
    return result
