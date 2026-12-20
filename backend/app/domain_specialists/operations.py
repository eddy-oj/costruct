from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..canvas_placement import (
    CanvasPlacementPolicy,
    CanvasPlacementResolution,
    domain_graph_bounds,
    resolve_board_placement,
    translate_domain_graph,
)
from ..content_access import effective_permission
from ..model_objects import AESTHETIC_MODEL_OBJECT_TYPES, create_model_object
from ..models import (
    Board,
    BoardFolder,
    CanvasEdge,
    CanvasNode,
    DbmlVersion,
    ModelObject,
    ModelObjectFolder,
    Project,
    ProjectDocument,
    ProjectMembership,
    Task,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelinePlacement,
    TimelineTask,
    User,
)
from .common import DomainGraphSpec, DomainValidationError


class DomainNotFoundError(DomainValidationError):
    pass


class DomainConflictError(DomainValidationError):
    pass


class DomainPermissionError(DomainValidationError):
    pass


async def _require_context(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
) -> tuple[Project, User]:
    project = await session.scalar(select(Project).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    ).with_for_update())
    if project is None:
        raise DomainNotFoundError("project was not found")
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise DomainNotFoundError("authoring user was not found or is inactive")
    if project.owner_id != user.id:
        membership = await session.scalar(select(ProjectMembership).where(
            ProjectMembership.project_id == project.id,
            ProjectMembership.user_id == user.id,
        ))
        if membership is None or membership.role not in {"editor", "administrator"}:
            raise DomainPermissionError("authoring user must be a project editor or administrator")
    return project, user


async def _require_board(
    session: AsyncSession,
    *,
    project_id: UUID,
    board_id: UUID,
    base_revision: int,
) -> Board:
    board = await session.scalar(select(Board).where(
        Board.id == board_id,
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
    ).with_for_update())
    if board is None:
        raise DomainNotFoundError("board was not found in this project")
    if board.revision != base_revision:
        raise DomainConflictError(
            f"stale board revision: expected {base_revision}, current revision is {board.revision}"
        )
    return board


async def _require_model_object(
    session: AsyncSession,
    *,
    project_id: UUID,
    model_object_id: UUID,
    object_type: str | None = None,
    lock: bool = False,
) -> ModelObject:
    statement = select(ModelObject).where(
        ModelObject.id == model_object_id,
        ModelObject.project_id == project_id,
        ModelObject.deleted_at.is_(None),
    )
    if lock:
        statement = statement.with_for_update()
    item = await session.scalar(statement)
    if item is None:
        raise DomainNotFoundError("referenced model object was not found in this project")
    if object_type is not None and item.object_type.casefold() != object_type.casefold():
        raise DomainValidationError(
            f'referenced model object must have object_type "{object_type}"'
        )
    return item


async def _node_and_edge_sort_bases(session: AsyncSession, board_id: UUID) -> tuple[int, int]:
    node_max = await session.scalar(select(func.max(CanvasNode.sort_order)).where(
        CanvasNode.board_id == board_id,
        CanvasNode.deleted_at.is_(None),
    ))
    edge_max = await session.scalar(select(func.max(CanvasEdge.sort_order)).where(
        CanvasEdge.board_id == board_id,
        CanvasEdge.deleted_at.is_(None),
    ))
    return int(node_max if node_max is not None else -1) + 1, int(edge_max if edge_max is not None else -1) + 1


async def _sync_graph(
    session: AsyncSession,
    *,
    project_id: UUID,
    board: Board,
    domain: str,
    graph: DomainGraphSpec,
    model_objects_by_key: dict[str, ModelObject] | None = None,
    existing_nodes_by_key: dict[str, CanvasNode] | None = None,
    existing_edges_by_key: dict[str, CanvasEdge] | None = None,
    managed_existing_nodes: list[CanvasNode] | None = None,
    managed_existing_edges: list[CanvasEdge] | None = None,
    preserve_manual_edge_routes: bool = False,
) -> tuple[dict[str, CanvasNode], dict[str, CanvasEdge]]:
    """Upsert one symbolic graph without committing its surrounding transaction."""

    model_objects_by_key = model_objects_by_key or {}
    existing_nodes_by_key = existing_nodes_by_key or {}
    existing_edges_by_key = existing_edges_by_key or {}
    managed_existing_nodes = managed_existing_nodes or []
    managed_existing_edges = managed_existing_edges or []
    node_sort_base, edge_sort_base = await _node_and_edge_sort_bases(session, board.id)
    node_sort_origin = min(
        (item.sort_order for item in existing_nodes_by_key.values()),
        default=node_sort_base,
    )
    edge_sort_origin = min(
        (item.sort_order for item in existing_edges_by_key.values()),
        default=edge_sort_base,
    )
    # A DBML database is one visual unit. New groups and tables must join its
    # layer, and a later patch repairs children created on layer zero by older
    # specialist releases. Other specialist graphs retain their own layering.
    dbml_layer = (
        next((existing_nodes_by_key[key].layer_index for key in graph.root_keys if key in existing_nodes_by_key), 0)
        if domain == "dbml" else None
    )

    node_ids = {
        spec.key: existing_nodes_by_key[spec.key].id if spec.key in existing_nodes_by_key else uuid4()
        for spec in graph.nodes
    }
    if domain == "dbml":
        from .dbml import (
            DBML_CONCEPTUAL_TABLE_HEIGHT,
            DBML_DATABASE_HEADER_HEIGHT,
            DBML_DATABASE_PADDING,
            DBML_TABLE_GAP,
            DBML_TABLE_GROUP_HEADER_HEIGHT,
            DBML_TABLE_GROUP_PADDING,
        )
    dbml_root = next(
        (existing_nodes_by_key[key] for key in graph.root_keys if key in existing_nodes_by_key),
        None,
    ) if domain == "dbml" else None
    # Conceptual tables are drawn at a fixed height, whatever their stored
    # (logical) height. Frames must fit what is shown, or they overlap.
    dbml_conceptual = dbml_root is not None and (dbml_root.style or {}).get("dbmlViewType") == "conceptual"

    def dbml_shown_height(node: CanvasNode) -> float:
        return DBML_CONCEPTUAL_TABLE_HEIGHT if dbml_conceptual and node.node_type == "dbmlTable" else node.height

    dbml_new_specs = [
        spec for spec in graph.nodes
        if domain == "dbml" and spec.node_type != "dbmlDatabase" and spec.key not in existing_nodes_by_key
    ]
    # Tables joining a group already on the canvas are placed inside that group
    # below. Only new groups and ungrouped tables go under the existing content.
    dbml_joining_keys = {
        spec.key for spec in dbml_new_specs
        if spec.node_type == "dbmlTable" and spec.parent_key in existing_nodes_by_key
        and existing_nodes_by_key[spec.parent_key].node_type == "dbmlTableGroup"
    }
    dbml_free_specs = [spec for spec in dbml_new_specs if spec.key not in dbml_joining_keys]
    dbml_new_shift = 0.0
    if dbml_free_specs and managed_existing_nodes:
        # Measure the existing children, never the database frame: a frame that
        # contains the last arrival would push every later arrival further down.
        occupied_bottom = max(
            (node.y + dbml_shown_height(node) for node in managed_existing_nodes if node.node_type != "dbmlDatabase"),
            default=dbml_root.y + DBML_DATABASE_HEADER_HEIGHT if dbml_root is not None else 0.0,
        )
        dbml_new_shift = max(0.0, occupied_bottom + DBML_TABLE_GAP - min(spec.y for spec in dbml_free_specs))
    nodes: dict[str, CanvasNode] = {}
    for spec in graph.nodes:
        existing = existing_nodes_by_key.get(spec.key)
        linked_object = model_objects_by_key.get(spec.key)
        if linked_object is None and spec.model_object_id is not None:
            linked_object = await _require_model_object(
                session,
                project_id=project_id,
                model_object_id=spec.model_object_id,
            )
        payload = (
            {**dict(existing.payload or {}), **dict(spec.payload)}
            if domain == "dbml" and existing is not None else dict(spec.payload)
        )
        for field_name, target_key in spec.payload_references.items():
            payload[field_name] = str(node_ids[target_key])
        payload["specialistDomain"] = domain
        payload["specialistKey"] = spec.key
        values = {
            "model_object_id": linked_object.id if linked_object is not None else None,
            "node_type": spec.node_type,
            "x": spec.x,
            "y": spec.y,
            "width": spec.width,
            "height": spec.height,
            "style": spec.style,
            "label": spec.label,
            "layer_index": dbml_layer if dbml_layer is not None else (existing.layer_index if existing is not None else 0),
            "lift": spec.lift,
            # Parent links are assigned after all new nodes have been flushed.
            # UUIDs alone do not give SQLAlchemy enough dependency information
            # to order two INSERTs when both parent and child are new.
            "parent_node_id": None if existing is None else existing.parent_node_id,
            "locked": spec.locked,
            "hidden": spec.hidden,
            "payload": payload,
        }
        if domain == "dbml":
            if existing is not None:
                values.update({
                    "x": existing.x,
                    "y": existing.y,
                    # A table's height follows its current columns. Group and
                    # database frames keep their size and grow to fit their
                    # children below, never to the authoring grid's size.
                    "width": max(existing.width, spec.width) if spec.node_type == "dbmlTable" else existing.width,
                    "height": spec.height if spec.node_type == "dbmlTable" else existing.height,
                    "style": {**spec.style, **dict(existing.style or {})},
                    "label": {**spec.label, **dict(existing.label or {}), "text": spec.label.get("text", "")},
                    "locked": existing.locked,
                    "hidden": existing.hidden,
                })
            elif spec.node_type != "dbmlDatabase":
                values["y"] = spec.y + dbml_new_shift
        if existing is None:
            if spec.node_type == "dbmlDatabase":
                values["style"] = {**spec.style, "dbmlViewLayouts": {"version": 1, "views": {}}}
            item = CanvasNode(
                id=node_ids[spec.key],
                board_id=board.id,
                sort_order=node_sort_origin + spec.sort_order,
                revision=0,
                **values,
            )
            session.add(item)
        else:
            item = existing
            for field_name, value in values.items():
                setattr(item, field_name, value)
            item.sort_order = node_sort_origin + spec.sort_order
            item.revision += 1
        nodes[spec.key] = item

    await session.flush()
    for spec in graph.nodes:
        nodes[spec.key].parent_node_id = node_ids[spec.parent_key] if spec.parent_key else None
    if domain == "dbml":
        # Schema patches own membership and content, not the user's canvas
        # arrangement. Re-parent tables without replacing the affected groups
        # with the specialist's simple authoring grid. Existing child
        # coordinates stay put; frames grow only to fit what their children show.
        specs_by_parent: dict[str, list[Any]] = {}
        for spec in graph.nodes:
            if spec.parent_key:
                specs_by_parent.setdefault(spec.parent_key, []).append(spec)
        spec_key_by_node_id = {node.id: key for key, node in nodes.items()}

        # A table joining an existing group takes a new row under that group's
        # tables, wrapped to the group's current width.
        for spec in graph.nodes:
            if spec.node_type != "dbmlTableGroup" or spec.key not in existing_nodes_by_key:
                continue
            children = specs_by_parent.get(spec.key, [])
            arrivals = [nodes[item.key] for item in children if item.key in dbml_joining_keys]
            if not arrivals:
                continue
            group = nodes[spec.key]
            settled = [nodes[item.key] for item in children if item.key not in dbml_joining_keys]
            row_top = (
                max(item.y + dbml_shown_height(item) for item in settled) + DBML_TABLE_GAP
                if settled else group.y + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING
            )
            step = max(item.width for item in arrivals) + DBML_TABLE_GAP
            columns = max(1, int((group.width - DBML_TABLE_GROUP_PADDING * 2 + DBML_TABLE_GAP) // step))
            for start in range(0, len(arrivals), columns):
                row = arrivals[start:start + columns]
                for index, item in enumerate(row):
                    item.x = group.x + DBML_TABLE_GROUP_PADDING + index * step
                    item.y = row_top
                row_top += max(dbml_shown_height(item) for item in row) + DBML_TABLE_GAP

        grown: list[CanvasNode] = []
        for spec in graph.nodes:
            if spec.node_type != "dbmlTableGroup":
                continue
            group = nodes[spec.key]
            members = [nodes[item.key] for item in specs_by_parent.get(spec.key, [])]
            if not members:
                continue
            left = min(item.x for item in members) - DBML_TABLE_GROUP_PADDING
            top = min(item.y for item in members) - DBML_TABLE_GROUP_HEADER_HEIGHT - DBML_TABLE_GROUP_PADDING
            right = max(item.x + item.width for item in members) + DBML_TABLE_GROUP_PADDING
            bottom = max(item.y + dbml_shown_height(item) for item in members) + DBML_TABLE_GROUP_PADDING
            existing_group = spec.key in existing_nodes_by_key
            if existing_group:
                # An existing frame keeps the user's placement and only grows
                # where a child's shown edge crosses it.
                if min(item.x for item in members) >= group.x:
                    left = group.x
                if min(item.y for item in members) >= group.y:
                    top = group.y
                if max(item.x + item.width for item in members) <= group.x + group.width:
                    right = group.x + group.width
                if max(item.y + dbml_shown_height(item) for item in members) <= group.y + group.height:
                    bottom = group.y + group.height
            previous_bottom = group.y + group.height
            group.x, group.y = left, top
            group.width, group.height = right - left, bottom - top
            if existing_group and bottom > previous_bottom:
                grown.append(group)

        # A group that grew pushes whatever it now covers further down, so one
        # arrival never leaves frames stacked on top of each other.
        root_key = next((key for key in graph.root_keys if key in existing_nodes_by_key), None)
        if grown and root_key is not None:
            siblings = [nodes[item.key] for item in specs_by_parent.get(root_key, [])]
            pending = list(grown)
            while pending:
                pusher = pending.pop(0)
                pusher_bottom = pusher.y + dbml_shown_height(pusher)
                for sibling in siblings:
                    if sibling is pusher or sibling.locked or sibling.y <= pusher.y:
                        continue
                    if not (
                        pusher.x < sibling.x + sibling.width and sibling.x < pusher.x + pusher.width
                        and sibling.y < pusher_bottom
                    ):
                        continue
                    shift = pusher_bottom + DBML_TABLE_GAP - sibling.y
                    sibling.y += shift
                    for child in specs_by_parent.get(spec_key_by_node_id[sibling.id], []):
                        nodes[child.key].y += shift
                    pending.append(sibling)

        roots = [spec for spec in graph.nodes if spec.node_type == "dbmlDatabase"]
        if roots:
            root = nodes[roots[0].key]
            contents = [
                nodes[spec.key] for spec in graph.nodes
                if spec.parent_key == roots[0].key
            ]
            if contents:
                content_width = max(item.x + item.width for item in contents) - root.x + DBML_DATABASE_PADDING
                content_height = max(
                    item.y + dbml_shown_height(item) for item in contents
                ) - root.y + DBML_DATABASE_PADDING
                root.width = max(root.width, content_width)
                root.height = max(root.height, content_height, DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING * 2)
    await session.flush()
    edges: dict[str, CanvasEdge] = {}
    for spec in graph.edges:
        existing = existing_edges_by_key.get(spec.key)
        linked_object = model_objects_by_key.get(spec.key)
        if linked_object is None and spec.model_object_id is not None:
            linked_object = await _require_model_object(
                session,
                project_id=project_id,
                model_object_id=spec.model_object_id,
            )
        style = dict(spec.style)
        for field_name, target_key in spec.style_references.items():
            style[field_name] = str(node_ids[target_key])
        style.update({"specialistDomain": domain, "specialistKey": spec.key})
        manual_route = bool(
            preserve_manual_edge_routes
            and existing is not None
            and isinstance(existing.style, dict)
            and existing.style.get("manualRoute") is True
        )
        if manual_route:
            # Specialist reconciliation owns semantic endpoints and generated
            # presentation metadata, while the user's manual route remains
            # authoritative until an explicit auto-layout/reset action clears
            # the marker.  Copy the JSON values so later in-memory mutation
            # cannot alias a persisted SQLAlchemy value.
            style["manualRoute"] = True
        values = {
            "model_object_id": linked_object.id if linked_object is not None else None,
            "source_node_id": node_ids[spec.source_key],
            "target_node_id": node_ids[spec.target_key],
            "source": dict(existing.source or {}) if manual_route else spec.source,
            "target": dict(existing.target or {}) if manual_route else spec.target,
            "waypoints": [dict(point) for point in (existing.waypoints or [])] if manual_route else spec.waypoints,
            "routing": existing.routing if manual_route else spec.routing,
            "style": style,
            "label": spec.label,
            "directed": spec.directed,
            "rewirable": spec.rewirable,
        }
        if existing is None:
            item = CanvasEdge(
                id=uuid4(),
                board_id=board.id,
                sort_order=edge_sort_origin + spec.sort_order,
                revision=0,
                **values,
            )
            session.add(item)
        else:
            item = existing
            for field_name, value in values.items():
                setattr(item, field_name, value)
            item.sort_order = edge_sort_origin + spec.sort_order
            item.revision += 1
        edges[spec.key] = item

    now = datetime.now(timezone.utc)
    kept_node_ids = {item.id for item in nodes.values()}
    kept_edge_ids = {item.id for item in edges.values()}
    for item in managed_existing_edges:
        if item.id not in kept_edge_ids:
            item.deleted_at = now
            item.revision += 1
    for item in managed_existing_nodes:
        if item.id not in kept_node_ids:
            item.deleted_at = now
            item.revision += 1
    await session.flush()
    return nodes, edges


def _evidence(claim: str, reference: str) -> dict[str, str]:
    return {"claim": claim, "project_state_ref": reference}


def _result(
    *,
    domain: str,
    operation: str,
    summary: str,
    project_id: UUID,
    board: Board | None = None,
    entity_type: str,
    entity_id: UUID,
    evidence: list[dict[str, str]] | None = None,
    data: dict[str, Any] | None = None,
    placement: CanvasPlacementResolution | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "domain": domain,
        "operation": operation,
        "summary": summary,
        "project_id": str(project_id),
        "entity": {"type": entity_type, "id": str(entity_id)},
        "evidence": evidence or [_evidence(summary, f"{entity_type}:{entity_id}")],
        "data": data or {},
    }
    if board is not None:
        result.update({
            "board_id": str(board.id),
            "board_revision": board.revision,
        })
    if placement is not None:
        result["placement"] = placement.as_dict()
    return result


def _requested_graph_anchor(
    payload: dict[str, Any],
    graph: DomainGraphSpec,
    policy: CanvasPlacementPolicy,
) -> tuple[float, float] | None:
    if policy == CanvasPlacementPolicy.EXACT:
        bounds = domain_graph_bounds(graph)
        return bounds.x, bounds.y
    x = payload.get("x")
    y = payload.get("y")
    if (
        isinstance(x, (int, float)) and not isinstance(x, bool)
        and isinstance(y, (int, float)) and not isinstance(y, bool)
    ):
        return float(x), float(y)
    return None


def _translate_semantic_state(state: Any, dx: float, dy: float) -> Any:
    if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
        return state
    updates: dict[str, Any] = {"x": state.x + dx, "y": state.y + dy}
    nodes = getattr(state, "nodes", None)
    if isinstance(nodes, list) and nodes and all(hasattr(node, "x") and hasattr(node, "y") for node in nodes):
        updates["nodes"] = [
            node.model_copy(update={
                "x": node.x + dx if node.x is not None else None,
                "y": node.y + dy if node.y is not None else None,
            })
            for node in nodes
        ]
    return state.model_copy(update=updates)


async def _place_new_graph(
    session: AsyncSession,
    *,
    board: Board,
    graph: DomainGraphSpec,
    semantic: Any,
    payload: dict[str, Any],
    policy: CanvasPlacementPolicy,
) -> tuple[DomainGraphSpec, Any, CanvasPlacementResolution]:
    placement = await resolve_board_placement(
        session,
        board,
        domain_graph_bounds(graph),
        policy=policy,
        requested_anchor=_requested_graph_anchor(payload, graph, policy),
    )
    return (
        translate_domain_graph(graph, placement.dx, placement.dy),
        _translate_semantic_state(semantic, placement.dx, placement.dy),
        placement,
    )


async def _org_chart_current(
    session: AsyncSession,
    *,
    project_id: UUID,
    chart_node_id: UUID,
    expected_revision: int,
) -> tuple[Any, Board, CanvasNode, dict[str, CanvasNode], dict[str, CanvasEdge], list[CanvasNode], list[CanvasEdge]]:
    from .org_chart import OrgChartReportingLine, OrgChartRole, OrgChartState

    root = await session.scalar(select(CanvasNode).where(
        CanvasNode.id == chart_node_id,
        CanvasNode.deleted_at.is_(None),
    ).with_for_update())
    if root is None or root.payload.get("orgChart") is not True:
        raise DomainNotFoundError("organisation chart was not found")
    if root.revision != expected_revision:
        raise DomainConflictError(
            f"stale organisation chart revision: expected {expected_revision}, current revision is {root.revision}"
        )
    board = await session.get(Board, root.board_id)
    if board is None or board.deleted_at is not None or board.project_id != project_id:
        raise DomainNotFoundError("organisation chart board was not found in this project")
    all_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board.id,
        CanvasNode.deleted_at.is_(None),
    )))
    role_nodes = [item for item in all_nodes if item.payload.get("orgChartRole") is True and (
        item.parent_node_id == root.id or str(item.payload.get("orgChartId") or "") == str(root.id)
    )]
    object_ids = {item.model_object_id for item in role_nodes if item.model_object_id is not None}
    objects = list(await session.scalars(select(ModelObject).where(ModelObject.id.in_(object_ids)))) if object_ids else []
    object_by_id = {item.id: item for item in objects}
    key_by_node_id: dict[UUID, str] = {}
    roles: list[OrgChartRole] = []
    existing_nodes = {"org-chart": root}
    for index, node in enumerate(sorted(role_nodes, key=lambda item: (item.sort_order, str(item.id)))):
        item = object_by_id.get(node.model_object_id)
        key = str(node.payload.get("roleKey") or (item.id if item is not None else node.id))[:64]
        key_by_node_id[node.id] = key
        existing_nodes[f"role:{key}"] = node
        roles.append(OrgChartRole(
            key=key,
            name=(item.name if item is not None else str(node.label.get("text") or "Role")),
            model_object_id=item.id if item is not None else None,
            description=str(node.payload.get("description") or ""),
            icon=str(node.payload.get("icon") or "◆"),
            order=index,
            metadata=(item.metadata_values if item is not None else node.payload.get("metadata") or {}),
        ))
    role_node_ids = set(key_by_node_id)
    all_edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
    )))
    reporting_edges = [edge for edge in all_edges if (
        edge.style.get("orgChartReporting") is True
        and edge.source_node_id in role_node_ids
        and edge.target_node_id in role_node_ids
    )]
    reporting_lines: list[OrgChartReportingLine] = []
    existing_edges: dict[str, CanvasEdge] = {}
    for edge in reporting_edges:
        manager = key_by_node_id[edge.source_node_id]
        report = key_by_node_id[edge.target_node_id]
        reporting_lines.append(OrgChartReportingLine(manager_key=manager, report_key=report))
        existing_edges[f"reports:{manager}:{report}"] = edge
    if not roles:
        raise DomainValidationError("an organisation chart must contain at least one role")
    state = OrgChartState(
        name=str(root.label.get("text") or "Organisation chart"),
        x=root.x,
        y=root.y,
        roles=roles,
        reporting_lines=reporting_lines,
    )
    return state, board, root, existing_nodes, existing_edges, [root, *role_nodes], reporting_edges


async def apply_org_chart_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    from .org_chart import (
        OrgChartCreate,
        OrgChartPatch,
        apply_org_chart_patch,
        build_org_chart_graph,
        serialize_org_chart,
    )

    await _require_context(session, project_id=project_id, user_id=user_id)
    if operation == "create":
        semantic = OrgChartCreate.model_validate(payload)
        board = await _require_board(
            session,
            project_id=project_id,
            board_id=semantic.board_id,
            base_revision=semantic.base_revision,
        )
        graph = build_org_chart_graph(semantic)
        graph, semantic, placement = await _place_new_graph(
            session,
            board=board,
            graph=graph,
            semantic=semantic,
            payload=payload,
            policy=placement_policy,
        )
        role_by_key = {role.key: role for role in semantic.roles}
        objects: dict[str, ModelObject] = {}
        for spec in graph.nodes:
            if not spec.key.startswith("role:"):
                continue
            role = role_by_key[spec.key.removeprefix("role:")]
            if role.model_object_id is not None:
                item = await _require_model_object(
                    session,
                    project_id=project_id,
                    model_object_id=role.model_object_id,
                    object_type="role",
                )
            else:
                metadata = {**role.metadata, "glyph": role.icon}
                item = await create_model_object(
                    session,
                    project_id=project_id,
                    object_type="role",
                    name=role.name,
                    metadata_values=metadata,
                )
            objects[spec.key] = item
        nodes, edges = await _sync_graph(
            session,
            project_id=project_id,
            board=board,
            domain="org_chart",
            graph=graph,
            model_objects_by_key=objects,
        )
        board.revision += 1
        await session.flush()
        root = nodes["org-chart"]
        return _result(
            domain="org_chart",
            operation=operation,
            summary=f'Created organisation chart "{semantic.name}" with {len(semantic.roles)} roles',
            project_id=project_id,
            board=board,
            entity_type="organisation_chart",
            entity_id=root.id,
            evidence=[
                _evidence(
                    f"Organisation chart contains {len(semantic.roles)} validated roles and {len(edges)} reporting lines",
                    f"board:{board.id}@{board.revision}/node:{root.id}",
                )
            ],
            data={"semantic": serialize_org_chart(semantic), "node_ids": [str(item.id) for item in nodes.values()]},
            placement=placement,
        )
    if operation == "patch":
        patch = OrgChartPatch.model_validate(payload)
        current, unlocked_board, root, existing_nodes, existing_edges, managed_nodes, managed_edges = await _org_chart_current(
            session,
            project_id=project_id,
            chart_node_id=patch.chart_node_id,
            expected_revision=patch.expected_revision,
        )
        board = await _require_board(
            session,
            project_id=project_id,
            board_id=unlocked_board.id,
            base_revision=patch.base_revision,
        )
        semantic = apply_org_chart_patch(current, patch)
        graph = build_org_chart_graph(semantic)
        role_by_key = {role.key: role for role in semantic.roles}
        objects: dict[str, ModelObject] = {}
        for spec in graph.nodes:
            if not spec.key.startswith("role:"):
                continue
            role = role_by_key[spec.key.removeprefix("role:")]
            if role.model_object_id is not None:
                item = await _require_model_object(
                    session,
                    project_id=project_id,
                    model_object_id=role.model_object_id,
                    object_type="role",
                )
            else:
                item = await create_model_object(
                    session,
                    project_id=project_id,
                    object_type="role",
                    name=role.name,
                    metadata_values={**role.metadata, "glyph": role.icon},
                )
            objects[spec.key] = item
        nodes, edges = await _sync_graph(
            session,
            project_id=project_id,
            board=board,
            domain="org_chart",
            graph=graph,
            model_objects_by_key=objects,
            existing_nodes_by_key=existing_nodes,
            existing_edges_by_key=existing_edges,
            managed_existing_nodes=managed_nodes,
            managed_existing_edges=managed_edges,
            preserve_manual_edge_routes=True,
        )
        board.revision += 1
        await session.flush()
        return _result(
            domain="org_chart",
            operation=operation,
            summary=f'Updated organisation chart "{semantic.name}" with {len(semantic.roles)} roles',
            project_id=project_id,
            board=board,
            entity_type="organisation_chart",
            entity_id=root.id,
            evidence=[_evidence(
                f"Organisation chart now has {len(semantic.roles)} roles and {len(edges)} reporting lines",
                f"board:{board.id}@{board.revision}/node:{root.id}@{nodes['org-chart'].revision}",
            )],
            data={"semantic": serialize_org_chart(semantic)},
        )
    raise DomainValidationError(f'unsupported organisation chart operation "{operation}"')


def _dbml_check_from_payload(value: dict[str, Any]) -> Any:
    from .dbml import DbmlCheck
    return DbmlCheck(
        name=str(value.get("name") or ""),
        expression=str(value.get("expression") or "true"),
    )


def _dbml_column_from_payload(value: dict[str, Any]) -> Any:
    from .dbml import DbmlColumn
    return DbmlColumn(
        name=str(value.get("name") or "column"),
        data_type=str(value.get("dataType") or value.get("data_type") or "varchar"),
        primary_key=bool(value.get("primaryKey", value.get("primary_key", False))),
        not_null=bool(value.get("notNull", value.get("not_null", False))),
        unique=bool(value.get("unique", False)),
        increment=bool(value.get("increment", False)),
        default_value=str(value.get("defaultValue") or value.get("default_value") or ""),
        note=str(value.get("note") or ""),
        classification_override=value.get("classificationOverride") or value.get("classification_override"),
        retention_policy_override=value.get("retentionPolicyOverride") or value.get("retention_policy_override"),
        checks=[_dbml_check_from_payload(item) for item in value.get("checks") or []],
    )


def _dbml_index_from_payload(value: dict[str, Any]) -> Any:
    from .dbml import DbmlIndex, DbmlIndexColumn
    return DbmlIndex(
        name=str(value.get("name") or ""),
        type=str(value.get("type") or ""),
        unique=bool(value.get("unique", False)),
        primary_key=bool(value.get("primaryKey", value.get("primary_key", False))),
        note=str(value.get("note") or ""),
        columns=[DbmlIndexColumn(
            value=str(item.get("value") or ""),
            type=str(item.get("type") or "column"),
        ) for item in value.get("columns") or []],
    )


def _dbml_enum_from_payload(value: dict[str, Any]) -> Any:
    from .dbml import DbmlEnum, DbmlEnumValue
    return DbmlEnum(
        schema_name=str(value.get("schemaName") or value.get("schema_name") or "public"),
        name=str(value.get("name") or "enum"),
        note=str(value.get("note") or ""),
        values=[DbmlEnumValue(name=str(item.get("name") or "value"), note=str(item.get("note") or "")) for item in value.get("values") or []],
    )


async def _dbml_current(
    session: AsyncSession,
    *,
    project_id: UUID,
    database_node_id: UUID,
    expected_revision: int,
) -> tuple[Any, Board, CanvasNode, dict[str, CanvasNode], dict[str, CanvasEdge], list[CanvasNode], list[CanvasEdge]]:
    from .dbml import (
        DbmlRelationship,
        DbmlSchemaState,
        DbmlTable,
        DbmlTableGroup,
        _local_key,
    )

    root = await session.scalar(select(CanvasNode).where(
        CanvasNode.id == database_node_id,
        CanvasNode.deleted_at.is_(None),
    ).with_for_update())
    if root is None or root.node_type != "dbmlDatabase":
        raise DomainNotFoundError("DBML database node was not found")
    if root.revision != expected_revision:
        raise DomainConflictError(
            f"stale DBML database revision: expected {expected_revision}, current revision is {root.revision}"
        )
    board = await session.get(Board, root.board_id)
    if board is None or board.deleted_at is not None or board.project_id != project_id:
        raise DomainNotFoundError("DBML database board was not found in this project")
    all_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board.id,
        CanvasNode.deleted_at.is_(None),
    )))
    managed_nodes = [item for item in all_nodes if item.id == root.id or (
        item.node_type in {"dbmlTable", "dbmlTableGroup"}
        and (
            str(item.payload.get("dbmlDatabaseId") or "") == str(root.id)
            or item.parent_node_id == root.id
        )
    )]
    table_nodes = [item for item in managed_nodes if item.node_type == "dbmlTable"]
    group_nodes = sorted(
        (item for item in managed_nodes if item.node_type == "dbmlTableGroup"),
        key=lambda item: (item.sort_order, str(item.id)),
    )
    tables: list[DbmlTable] = []
    existing_nodes: dict[str, CanvasNode] = {"dbml-database": root}
    table_by_node_id: dict[UUID, DbmlTable] = {}
    for node in table_nodes:
        columns = [_dbml_column_from_payload(value) for value in node.payload.get("dbmlColumns") or []]
        if not columns:
            raise DomainValidationError(
                f'DBML table node "{node.id}" has no columns and cannot be safely patched'
            )
        table = DbmlTable(
            schema_name=str(node.payload.get("dbmlSchemaName") or "public"),
            name=str(node.payload.get("dbmlTableName") or node.label.get("text") or "table").split(".")[-1],
            model_object_id=node.model_object_id,
            note=str(node.payload.get("dbmlNote") or ""),
            header_color=str(node.payload.get("dbmlHeaderColor") or ""),
            governance=node.payload.get("dbmlGovernance"),
            columns=columns,
            indexes=[_dbml_index_from_payload(value) for value in node.payload.get("dbmlIndexes") or []],
            checks=[_dbml_check_from_payload(value) for value in node.payload.get("dbmlChecks") or []],
        )
        tables.append(table)
        table_by_node_id[node.id] = table
        existing_nodes[_local_key("dbml-table", table.qualified_name)] = node

    table_groups: list[DbmlTableGroup] = []
    for node in group_nodes:
        group = DbmlTableGroup(
            schema_name=str(node.payload.get("dbmlSchemaName") or "public"),
            name=str(node.payload.get("dbmlGroupName") or node.label.get("text") or "group"),
            model_object_id=node.model_object_id,
            note=str(node.payload.get("dbmlGroupNote") or ""),
            color=str(node.payload.get("dbmlGroupColor") or ""),
            table_names=[str(value) for value in node.payload.get("dbmlTableNames") or []],
        )
        table_groups.append(group)
        existing_nodes[_local_key("dbml-group", group.qualified_name)] = node

    all_edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
    )))
    managed_edges = [edge for edge in all_edges if (
        edge.style.get("dbmlRelationship") is True
        and str(edge.style.get("dbmlDatabaseId") or "") == str(root.id)
    )]
    relationships: list[DbmlRelationship] = []
    existing_edges: dict[str, CanvasEdge] = {}
    for edge in sorted(managed_edges, key=lambda item: str(item.id)):
        source = table_by_node_id.get(edge.source_node_id)
        target = table_by_node_id.get(edge.target_node_id)
        if source is None or target is None:
            raise DomainValidationError("DBML relationship edge references a missing table node")
        from_columns = [str(value) for value in edge.style.get("dbmlFromColumns") or []]
        to_columns = [str(value) for value in edge.style.get("dbmlToColumns") or []]
        if not from_columns or not to_columns:
            raise DomainValidationError("DBML relationship edge is missing column endpoint metadata")
        # Older canvas edges may share a display key or carry a truncated one.
        # Their column endpoints, rather than that legacy label, identify the
        # relationship while the new graph claims the existing edge by endpoints.
        semantic_key = (
            f"{source.qualified_name}.{','.join(from_columns)}:"
            f"{target.qualified_name}.{','.join(to_columns)}"
        )
        relationship_graph_key = _local_key("dbml-ref", semantic_key)
        if relationship_graph_key in existing_edges:
            # Older updates could leave more than one live canvas edge for the
            # same typed DBML endpoints. Reconstruct one canonical relationship
            # so the next revision-checked update can claim one edge and retire
            # the extras instead of exceeding the schema relationship limit.
            continue
        relationship = DbmlRelationship(
            key="",
            name=str(edge.style.get("dbmlRelationshipName") or ""),
            from_table=source.qualified_name,
            from_columns=from_columns,
            to_table=target.qualified_name,
            to_columns=to_columns,
            cardinality=str(edge.style.get("dbmlCardinality") or ("many_to_many" if edge.style.get("lineStyle") == "dashed" else "many_to_one")),
            on_delete=str(edge.style.get("dbmlOnDelete") or ""),
            on_update=str(edge.style.get("dbmlOnUpdate") or ""),
            color=str(edge.style.get("stroke") or "") if str(edge.style.get("stroke") or "").startswith("#") else "",
        )
        relationships.append(relationship)
        existing_edges[relationship_graph_key] = edge
    enums = [_dbml_enum_from_payload(value) for value in root.payload.get("dbmlEnums") or []]
    state = DbmlSchemaState(
        name=str(root.label.get("text") or "Database"),
        dialect=str(root.payload.get("dbmlDialect") or "postgres"),
        description=str(root.payload.get("dbmlDescription") or ""),
        x=root.x,
        y=root.y,
        tables=tables,
        relationships=relationships,
        enums=enums,
        table_groups=table_groups,
    )
    return state, board, root, existing_nodes, existing_edges, managed_nodes, managed_edges


async def _dbml_objects_for_graph(
    session: AsyncSession,
    *,
    project_id: UUID,
    graph: DomainGraphSpec,
    semantic: Any,
    existing_nodes: dict[str, CanvasNode] | None = None,
) -> dict[str, ModelObject]:
    from .dbml import _local_key

    existing_nodes = existing_nodes or {}
    objects: dict[str, ModelObject] = {}

    async def require_unplaced(item: ModelObject, node_type: str) -> None:
        placed = await session.scalar(select(CanvasNode.id).join(
            Board, Board.id == CanvasNode.board_id,
        ).where(
            CanvasNode.model_object_id == item.id,
            CanvasNode.node_type == node_type,
            CanvasNode.deleted_at.is_(None),
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ).limit(1))
        if placed is not None:
            raise DomainValidationError(
                f'{node_type} model object "{item.id}" already belongs to another DBML canvas object'
            )

    root_spec = graph.nodes[0]
    root_existing = existing_nodes.get(root_spec.key)
    if root_existing is not None and root_existing.model_object_id is not None:
        root_object = await _require_model_object(
            session, project_id=project_id, model_object_id=root_existing.model_object_id,
            object_type="dbmlDatabase",
        )
        root_object.name = semantic.name
    else:
        root_object = await create_model_object(
            session, project_id=project_id, object_type="dbmlDatabase", name=semantic.name,
        )
    objects[root_spec.key] = root_object

    for group in semantic.table_groups:
        key = _local_key("dbml-group", group.qualified_name)
        existing = existing_nodes.get(key)
        if existing is None and group.model_object_id is not None:
            existing = next(
                (
                    node for node in existing_nodes.values()
                    if node.node_type == "dbmlTableGroup" and node.model_object_id == group.model_object_id
                ),
                None,
            )
            if existing is not None:
                existing_nodes[key] = existing
        if existing is not None and existing.model_object_id is not None:
            item = await _require_model_object(
                session, project_id=project_id, model_object_id=existing.model_object_id,
                object_type="dbmlTableGroup",
            )
            item.name = group.qualified_name
        elif group.model_object_id is not None:
            item = await _require_model_object(
                session, project_id=project_id, model_object_id=group.model_object_id,
                object_type="dbmlTableGroup",
            )
            await require_unplaced(item, "dbmlTableGroup")
        else:
            item = await create_model_object(
                session, project_id=project_id, object_type="dbmlTableGroup", name=group.qualified_name,
            )
        objects[key] = item
    for table in semantic.tables:
        key = _local_key("dbml-table", table.qualified_name)
        existing = existing_nodes.get(key)
        if existing is None and table.rename_from:
            rename_reference = table.rename_from if "." in table.rename_from else f"{table.schema_name}.{table.rename_from}"
            old_key = _local_key("dbml-table", rename_reference)
            existing = existing_nodes.get(old_key)
            if existing is not None:
                existing_nodes[key] = existing
        if existing is not None and existing.model_object_id is not None:
            item = await _require_model_object(
                session, project_id=project_id, model_object_id=existing.model_object_id,
                object_type="dbmlTable",
            )
            item.name = table.qualified_name
        elif table.model_object_id is not None:
            item = await _require_model_object(
                session, project_id=project_id, model_object_id=table.model_object_id,
                object_type="dbmlTable",
            )
            await require_unplaced(item, "dbmlTable")
        else:
            item = await create_model_object(
                session, project_id=project_id, object_type="dbmlTable", name=table.qualified_name,
            )
        objects[key] = item
    return objects


async def _record_dbml_version(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    database_object: ModelObject,
    semantic: Any,
    content: str,
    operation: str,
    examples: dict[str, list[dict[str, object]]],
    version_metadata: Any | None,
) -> DbmlVersion:
    from .dbml import frontend_dbml_schema

    sequence = int(await session.scalar(select(func.max(DbmlVersion.sequence)).where(
        DbmlVersion.database_model_object_id == database_object.id,
    )) or 0) + 1
    version = DbmlVersion(
        project_id=project_id,
        database_model_object_id=database_object.id,
        sequence=sequence,
        version_label=f"V{sequence:04d}",
        title=(version_metadata.title if version_metadata else f"AI {operation}"),
        description=(
            version_metadata.description
            if version_metadata
            else f"Deterministic {operation} produced by the DBML specialist"
        ),
        change_reason=(
            version_metadata.change_reason if version_metadata else f"AI specialist {operation}"
        ),
        content=content,
        schema_snapshot=frontend_dbml_schema(semantic),
        examples=examples,
        table_count=len(semantic.tables),
        created_by_id=user_id,
    )
    session.add(version)
    await session.flush()
    return version


async def apply_dbml_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
    allow_contract_write: bool = False,
) -> dict[str, Any]:
    from .dbml import (
        DbmlSchemaCreate,
        DbmlSchemaPatch,
        apply_dbml_schema_patch,
        build_dbml_graph,
        carry_dbml_example_rows,
        normalize_dbml_examples,
        serialize_dbml,
        serialize_dbml_semantic_json,
    )

    await _require_context(session, project_id=project_id, user_id=user_id)
    existing_nodes: dict[str, CanvasNode] = {}
    existing_edges: dict[str, CanvasEdge] = {}
    managed_nodes: list[CanvasNode] = []
    managed_edges: list[CanvasEdge] = []
    preserved_examples_by_object_id: dict[UUID, list[dict[str, object]]] = {}
    if operation == "create":
        semantic = DbmlSchemaCreate.model_validate(payload)
        supplied_examples = normalize_dbml_examples(semantic, semantic.examples)
        version_metadata = semantic.version
        board = await _require_board(
            session, project_id=project_id, board_id=semantic.board_id,
            base_revision=semantic.base_revision,
        )
    elif operation == "patch":
        patch = DbmlSchemaPatch.model_validate(payload)
        current, unlocked_board, root, existing_nodes, existing_edges, managed_nodes, managed_edges = await _dbml_current(
            session,
            project_id=project_id,
            database_node_id=patch.database_node_id,
            expected_revision=patch.expected_revision,
        )
        for existing_node in existing_nodes.values():
            if existing_node.node_type != "dbmlTable" or existing_node.model_object_id is None:
                continue
            raw_rows = (existing_node.payload or {}).get("dbmlExampleRows")
            if isinstance(raw_rows, list):
                preserved_examples_by_object_id[existing_node.model_object_id] = [
                    {
                        "id": str(row.get("id") or ""),
                        "values": dict(row.get("values") or {}),
                    }
                    for row in raw_rows
                    if isinstance(row, dict) and row.get("id")
                ]
        board = await _require_board(
            session, project_id=project_id, board_id=unlocked_board.id,
            base_revision=patch.base_revision,
        )
        semantic = apply_dbml_schema_patch(current, patch)
        if not allow_contract_write:
            from ..table_contracts import check_enforced_change, contracts
            current_by_id = {str(table.model_object_id): table for table in current.tables if table.model_object_id}
            next_by_id = {str(table.model_object_id): table for table in semantic.tables if table.model_object_id}
            # Editor patches omit IDs; resolve their stable identity by the
            # current qualified name or explicit rename source.
            for table in semantic.tables:
                if table.model_object_id is None:
                    previous = next((old for old in current.tables if old.qualified_name.casefold() == (table.rename_from or table.qualified_name).casefold()), None)
                    if previous and previous.model_object_id:
                        next_by_id[str(previous.model_object_id)] = table
            check_enforced_change(await contracts(session, project_id), current_by_id, next_by_id)
        if "examples" in patch.model_fields_set and "example_overrides" in patch.model_fields_set:
            raise DomainValidationError("Use either complete examples or example overrides, not both")
        if "examples" in patch.model_fields_set:
            supplied_examples = normalize_dbml_examples(semantic, patch.examples or {})
        else:
            raw_overrides = patch.example_overrides or {}
            existing_tables = {
                str((node.payload or {}).get("dbmlQualifiedName") or (
                    f"{(node.payload or {}).get('dbmlSchemaName') or 'public'}."
                    f"{(node.payload or {}).get('dbmlTableName') or ''}"
                )).casefold(): node
                for node in existing_nodes.values() if node.node_type == "dbmlTable"
            }
            current_tables = {table.qualified_name.casefold(): table for table in current.tables}
            carried_examples = {}
            for table in semantic.tables:
                if table.qualified_name in raw_overrides:
                    continue
                previous_name = table.rename_from or table.qualified_name
                if "." not in previous_name:
                    previous_name = f"{table.schema_name}.{previous_name}"
                previous_node = existing_tables.get(previous_name.casefold())
                rows = (
                    preserved_examples_by_object_id.get(previous_node.model_object_id, [])
                    if previous_node is not None and previous_node.model_object_id is not None else []
                )
                if rows:
                    previous_table = current_tables.get(previous_name.casefold())
                    carried_examples[table.qualified_name] = (
                        carry_dbml_example_rows(previous_table, table, rows)
                        if previous_table is not None else rows
                    )
            # The saved board may contain older incomplete examples on
            # unrelated tables. Preserve them verbatim. Changed field contracts
            # still reject stale examples until the caller supplies revisions.
            overrides = normalize_dbml_examples(
                semantic, raw_overrides, reference_examples=carried_examples,
            )
            supplied_examples = {**carried_examples, **overrides}
        version_metadata = patch.version
    else:
        raise DomainValidationError(f'unsupported DBML operation "{operation}"')

    graph = build_dbml_graph(semantic)
    placement: CanvasPlacementResolution | None = None
    if operation == "create":
        graph, semantic, placement = await _place_new_graph(
            session,
            board=board,
            graph=graph,
            semantic=semantic,
            payload=payload,
            policy=placement_policy,
        )
    objects = await _dbml_objects_for_graph(
        session,
        project_id=project_id,
        graph=graph,
        semantic=semantic,
        existing_nodes=existing_nodes,
    )
    graph_edge_keys = {spec.key for spec in graph.edges}
    existing_edges = {key: edge for key, edge in existing_edges.items() if key in graph_edge_keys}
    claimed_edges = {edge.id for edge in existing_edges.values()}
    for spec in graph.edges:
        if spec.key in existing_edges:
            continue
        source = existing_nodes.get(spec.source_key)
        target = existing_nodes.get(spec.target_key)
        if source is None or target is None:
            continue
        matching = next(
            (
                edge for edge in managed_edges
                if edge.id not in claimed_edges
                and edge.source_node_id == source.id
                and edge.target_node_id == target.id
                and (edge.style or {}).get("dbmlFromColumns") == spec.style.get("dbmlFromColumns")
                and (edge.style or {}).get("dbmlToColumns") == spec.style.get("dbmlToColumns")
            ),
            None,
        )
        if matching is not None:
            existing_edges[spec.key] = matching
            claimed_edges.add(matching.id)
    nodes, edges = await _sync_graph(
        session,
        project_id=project_id,
        board=board,
        domain="dbml",
        graph=graph,
        model_objects_by_key=objects,
        existing_nodes_by_key=existing_nodes,
        existing_edges_by_key=existing_edges,
        managed_existing_nodes=managed_nodes,
        managed_existing_edges=managed_edges,
        preserve_manual_edge_routes=True,
    )
    for removed in managed_nodes:
        if removed.deleted_at is None or removed.model_object_id is None:
            continue
        removed_object = await session.get(ModelObject, removed.model_object_id)
        if removed_object is not None and removed_object.object_type in {"dbmlTable", "dbmlTableGroup"}:
            removed_object.deleted_at = removed.deleted_at
    version_examples: dict[str, list[dict[str, object]]] = {}
    for node in nodes.values():
        if node.node_type != "dbmlTable":
            continue
        qualified_name = str((node.payload or {}).get("dbmlQualifiedName") or "")
        if not qualified_name:
            continue
        if supplied_examples is not None:
            rows = supplied_examples.get(qualified_name, [])
        elif node.model_object_id is not None:
            rows = preserved_examples_by_object_id.get(node.model_object_id, [])
        else:
            rows = []
        native_rows = [
            {"id": str(row["id"]), "values": dict(row.get("values") or {})}
            for row in rows
        ]
        node.payload = {**node.payload, "dbmlExampleRows": native_rows}
        version_examples[qualified_name] = native_rows
    version_examples = dict(sorted(version_examples.items()))
    content = patch.source_content if operation == "patch" and patch.source_content is not None else serialize_dbml(semantic)
    version = await _record_dbml_version(
        session,
        project_id=project_id,
        user_id=user_id,
        database_object=objects["dbml-database"],
        semantic=semantic,
        content=content,
        operation=operation,
        examples=version_examples,
        version_metadata=version_metadata,
    )
    root_node = nodes["dbml-database"]
    root_node.payload = {
        **root_node.payload,
        "dbmlContent": content,
        "dbmlAppliedContent": content,
        "dbmlVersions": [{
            "id": str(version.id),
            "sequence": version.sequence,
            "label": version.version_label,
            "title": version.title,
            "description": version.description,
            "changeReason": version.change_reason,
            "content": version.content,
            "schemaSnapshot": version.schema_snapshot,
            "examples": version.examples,
            "createdBy": str(user_id),
            "createdAt": version.created_at.isoformat(),
            "tableCount": version.table_count,
        }],
    }
    root_node.editor_source = content
    board.revision += 1
    await session.flush()
    return _result(
        domain="dbml",
        operation=operation,
        summary=f'{"Created" if operation == "create" else "Updated"} DBML database "{semantic.name}" with {len(semantic.tables)} tables',
        project_id=project_id,
        board=board,
        entity_type="dbml_database",
        entity_id=root_node.id,
        evidence=[
            _evidence(
                f"DBML version {version.version_label} contains {len(semantic.tables)} tables and {len(edges)} validated relationships",
                f"dbml_database:{objects['dbml-database'].id}/version:{version.id}",
            )
        ],
        data={
            "database_model_object_id": str(objects["dbml-database"].id),
            "version_id": str(version.id),
            "version_label": version.version_label,
            "version_title": version.title,
            "example_count": sum(len(rows) for rows in version_examples.values()),
            "canonical_dbml": content,
            "semantic": serialize_dbml_semantic_json(semantic),
        },
        placement=placement,
    )


async def _timeline_current(
    session: AsyncSession,
    *,
    project_id: UUID,
    timeline_id: UUID,
    board_id: UUID,
    expected_revision: int,
) -> tuple[Any, Timeline, TimelinePlacement, CanvasNode, dict[str, TimelineLane], dict[str, tuple[TimelineTask, Task]]]:
    from .timeline import (
        TimelineActivitySpec,
        TimelineDependencySpec,
        TimelineDisplayConfig,
        TimelineLaneSpec,
        TimelineState,
    )

    timeline = await session.scalar(select(Timeline).where(
        Timeline.id == timeline_id,
        Timeline.project_id == project_id,
        Timeline.deleted_at.is_(None),
    ).with_for_update())
    if timeline is None:
        raise DomainNotFoundError("timeline was not found in this project")
    if timeline.revision != expected_revision:
        raise DomainConflictError(
            f"stale timeline revision: expected {expected_revision}, current revision is {timeline.revision}"
        )
    placement = await session.scalar(select(TimelinePlacement).where(
        TimelinePlacement.timeline_id == timeline.id,
        TimelinePlacement.board_id == board_id,
    ))
    if placement is None:
        raise DomainNotFoundError("timeline is not placed on the requested board")
    node = await session.scalar(select(CanvasNode).where(
        CanvasNode.id == placement.canvas_node_id,
        CanvasNode.deleted_at.is_(None),
    ).with_for_update())
    if node is None:
        raise DomainNotFoundError("timeline canvas placement was not found")

    semantic_keys = timeline.display_config.get("semanticKeys") if isinstance(timeline.display_config, dict) else {}
    semantic_keys = semantic_keys if isinstance(semantic_keys, dict) else {}
    lane_key_ids = semantic_keys.get("lanes") if isinstance(semantic_keys.get("lanes"), dict) else {}
    activity_key_ids = semantic_keys.get("activities") if isinstance(semantic_keys.get("activities"), dict) else {}
    lane_key_by_id = {str(value): str(key) for key, value in lane_key_ids.items()}
    activity_key_by_id = {str(value): str(key) for key, value in activity_key_ids.items()}

    lanes = list(await session.scalars(select(TimelineLane).where(
        TimelineLane.timeline_id == timeline.id,
    ).order_by(TimelineLane.sort_order)))
    lanes_by_key: dict[str, TimelineLane] = {}
    lane_specs: list[TimelineLaneSpec] = []
    lane_key_for_id: dict[UUID, str] = {}
    for lane in lanes:
        key = lane_key_by_id.get(str(lane.id), str(lane.id))
        lane_key_for_id[lane.id] = key
        lanes_by_key[key.casefold()] = lane
        lane_specs.append(TimelineLaneSpec(
            key=key,
            label=lane.label,
            order=lane.sort_order,
            collapsed=lane.collapsed,
            base_height=lane.base_height,
        ))

    schedules = list(await session.scalars(select(TimelineTask).where(
        TimelineTask.timeline_id == timeline.id,
    )))
    task_ids = {schedule.task_id for schedule in schedules}
    tasks = list(await session.scalars(select(Task).where(Task.id.in_(task_ids)))) if task_ids else []
    task_by_id = {task.id: task for task in tasks}
    activity_key_for_id: dict[UUID, str] = {}
    for schedule in schedules:
        activity_key_for_id[schedule.id] = activity_key_by_id.get(str(schedule.id), str(schedule.id))
    activities_by_key: dict[str, tuple[TimelineTask, Task]] = {}
    activity_specs: list[TimelineActivitySpec] = []
    for schedule in schedules:
        task = task_by_id.get(schedule.task_id)
        if task is None or task.deleted_at is not None:
            raise DomainValidationError("timeline schedule references a missing activity")
        key = activity_key_for_id[schedule.id]
        parent_key = activity_key_for_id.get(schedule.parent_id) if schedule.parent_id else None
        lane_key = lane_key_for_id.get(schedule.lane_id)
        if lane_key is None:
            raise DomainValidationError("timeline schedule references a missing lane")
        activities_by_key[key.casefold()] = (schedule, task)
        activity_specs.append(TimelineActivitySpec(
            key=key,
            title=task.title,
            description=task.description,
            status=task.status,
            progress=task.progress,
            is_milestone=task.is_milestone,
            lane_key=lane_key,
            parent_key=parent_key,
            sibling_order=schedule.sibling_order,
            stack_index=schedule.stack_index,
            start_date=schedule.start_date,
            finish_date=schedule.finish_date,
            task_id=task.id,
            model_object_id=task.model_object_id,
            metadata=task.metadata_values,
        ))
    dependencies = list(await session.scalars(select(TimelineDependency).where(
        TimelineDependency.timeline_id == timeline.id,
    )))
    dependency_specs = [TimelineDependencySpec(
        predecessor_key=activity_key_for_id[item.predecessor_id],
        successor_key=activity_key_for_id[item.successor_id],
        dependency_type=item.dependency_type,
        lag_days=item.lag_days,
    ) for item in dependencies]
    raw_config = timeline.display_config or {}
    display = TimelineDisplayConfig(
        mode=str(raw_config.get("mode") or node.payload.get("displayMode") or "both"),
        day_width=int(raw_config.get("dayWidth", raw_config.get("day_width", 32))),
        range_mode=str(raw_config.get("rangeMode", raw_config.get("range_mode", "auto"))),
        grid_frequency=str(raw_config.get("gridFrequency", raw_config.get("grid_frequency", "weekly"))),
    )
    state = TimelineState(
        name=timeline.name,
        x=node.x,
        y=node.y,
        width=node.width,
        height=node.height,
        range_start=timeline.range_start,
        range_end=timeline.range_end,
        display_config=display,
        lanes=lane_specs,
        activities=activity_specs,
        dependencies=dependency_specs,
    )
    return state, timeline, placement, node, lanes_by_key, activities_by_key


async def _resolve_activity_task(
    session: AsyncSession,
    *,
    project_id: UUID,
    activity: Any,
    existing: tuple[TimelineTask, Task] | None,
) -> Task:
    if existing is not None:
        schedule, task = existing
        if activity.task_id is not None and activity.task_id != task.id:
            raise DomainValidationError(
                f'activity key "{activity.key}" cannot be rebound to a different task_id'
            )
    elif activity.task_id is not None:
        task = await session.scalar(select(Task).where(
            Task.id == activity.task_id,
            Task.project_id == project_id,
            Task.deleted_at.is_(None),
        ))
        if task is None:
            raise DomainNotFoundError(f'activity task_id for "{activity.key}" was not found')
    elif activity.model_object_id is not None:
        item = await _require_model_object(
            session,
            project_id=project_id,
            model_object_id=activity.model_object_id,
            object_type="activity",
        )
        task = await session.scalar(select(Task).where(
            Task.project_id == project_id,
            Task.model_object_id == item.id,
            Task.deleted_at.is_(None),
        ))
        if task is None:
            task = Task(
                project_id=project_id,
                model_object_id=item.id,
                title=item.name,
                description="",
                status="not_started",
                progress=0,
                is_milestone=False,
                metadata_values={},
            )
            session.add(task)
            await session.flush()
    else:
        item = await create_model_object(
            session,
            project_id=project_id,
            object_type="activity",
            name=activity.title,
            metadata_values=activity.metadata,
        )
        task = Task(
            project_id=project_id,
            model_object_id=item.id,
            title=item.name,
            description="",
            status="not_started",
            progress=0,
            is_milestone=False,
            metadata_values={},
        )
        session.add(task)
        await session.flush()
    if activity.model_object_id is not None and activity.model_object_id != task.model_object_id:
        raise DomainValidationError(
            f'activity "{activity.key}" task_id and model_object_id refer to different activities'
        )
    model_object = await _require_model_object(
        session,
        project_id=project_id,
        model_object_id=task.model_object_id,
        object_type="activity",
    )
    task.title = activity.title
    task.description = activity.description
    task.status = activity.status
    task.progress = activity.progress
    task.is_milestone = activity.is_milestone
    task.metadata_values = activity.metadata
    model_object.name = activity.title
    return task


async def _sync_timeline_rows(
    session: AsyncSession,
    *,
    project_id: UUID,
    timeline: Timeline,
    semantic: Any,
    existing_lanes: dict[str, TimelineLane],
    existing_activities: dict[str, tuple[TimelineTask, Task]],
) -> tuple[dict[str, TimelineLane], dict[str, TimelineTask]]:
    existing_dependencies = list(await session.scalars(select(TimelineDependency).where(
        TimelineDependency.timeline_id == timeline.id,
    )))
    for dependency in existing_dependencies:
        await session.delete(dependency)
    await session.flush()

    desired_lanes: dict[str, TimelineLane] = {}
    ordered_lanes = sorted(semantic.lanes, key=lambda lane: (lane.order, lane.key.casefold()))
    for offset, lane in enumerate(existing_lanes.values()):
        lane.sort_order = -1 - offset
    await session.flush()
    for order, spec in enumerate(ordered_lanes):
        item = existing_lanes.get(spec.key.casefold())
        if item is None:
            item = TimelineLane(timeline_id=timeline.id, label=spec.label, sort_order=order)
            session.add(item)
        item.label = spec.label
        item.sort_order = order
        item.collapsed = spec.collapsed
        item.base_height = spec.base_height
        desired_lanes[spec.key.casefold()] = item
    await session.flush()

    desired_schedules: dict[str, TimelineTask] = {}
    task_ids: set[UUID] = set()
    ordered_activities = list(semantic.activities)
    for activity in ordered_activities:
        existing = existing_activities.get(activity.key.casefold())
        task = await _resolve_activity_task(
            session,
            project_id=project_id,
            activity=activity,
            existing=existing,
        )
        if task.id in task_ids:
            raise DomainValidationError("the same task_id cannot be scheduled twice in one timeline")
        task_ids.add(task.id)
        if existing is None:
            schedule = TimelineTask(
                id=uuid4(),
                timeline_id=timeline.id,
                task_id=task.id,
                lane_id=desired_lanes[activity.lane_key.casefold()].id,
                start_date=activity.start_date,
                finish_date=activity.finish_date,
                revision=0,
            )
            session.add(schedule)
        else:
            schedule = existing[0]
            schedule.task_id = task.id
            schedule.revision += 1
        schedule.parent_id = None
        schedule.sibling_order = activity.sibling_order
        schedule.lane_id = desired_lanes[activity.lane_key.casefold()].id
        schedule.stack_index = activity.stack_index
        schedule.start_date = activity.start_date
        schedule.finish_date = activity.finish_date
        desired_schedules[activity.key.casefold()] = schedule
    await session.flush()

    for activity in ordered_activities:
        schedule = desired_schedules[activity.key.casefold()]
        schedule.parent_id = (
            desired_schedules[activity.parent_key.casefold()].id
            if activity.parent_key else None
        )
    await session.flush()

    kept_schedule_ids = {item.id for item in desired_schedules.values()}
    for schedule, _task in existing_activities.values():
        if schedule.id not in kept_schedule_ids:
            await session.delete(schedule)
    await session.flush()
    kept_lane_ids = {item.id for item in desired_lanes.values()}
    for lane in existing_lanes.values():
        if lane.id not in kept_lane_ids:
            await session.delete(lane)
    await session.flush()

    for dependency in semantic.dependencies:
        session.add(TimelineDependency(
            timeline_id=timeline.id,
            predecessor_id=desired_schedules[dependency.predecessor_key.casefold()].id,
            successor_id=desired_schedules[dependency.successor_key.casefold()].id,
            dependency_type=dependency.dependency_type,
            lag_days=dependency.lag_days,
        ))
    await session.flush()
    return desired_lanes, desired_schedules


async def _delete_timeline(
    session: AsyncSession,
    *,
    project_id: UUID,
    deletion: Any,
) -> dict[str, Any]:
    board = await _require_board(
        session,
        project_id=project_id,
        board_id=deletion.board_id,
        base_revision=deletion.base_revision,
    )
    timeline = await session.scalar(select(Timeline).where(
        Timeline.id == deletion.timeline_id,
        Timeline.project_id == project_id,
        Timeline.deleted_at.is_(None),
    ).with_for_update())
    if timeline is None:
        raise DomainNotFoundError("timeline was not found in this project")
    if timeline.revision != deletion.expected_revision:
        raise DomainConflictError(
            f"stale timeline revision: expected {deletion.expected_revision}, "
            f"current revision is {timeline.revision}"
        )
    placements = list(await session.scalars(select(TimelinePlacement).where(
        TimelinePlacement.timeline_id == timeline.id,
    ).with_for_update()))
    placement = next(
        (item for item in placements if item.board_id == board.id),
        None,
    )
    if placement is None:
        raise DomainNotFoundError("timeline is not placed on the requested board")
    placement_board_ids = {item.board_id for item in placements}
    affected_boards = list(await session.scalars(select(Board).where(
        Board.id.in_(placement_board_ids),
        Board.project_id == project_id,
    ).with_for_update()))
    board_by_id = {item.id: item for item in affected_boards}
    if len(board_by_id) != len(placement_board_ids):
        raise DomainValidationError("timeline placements cross the operation project boundary")
    placement_node_ids = {item.canvas_node_id for item in placements}
    placement_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.id.in_(placement_node_ids),
    ).with_for_update()))
    node_by_id = {item.id: item for item in placement_nodes}
    if len(node_by_id) != len(placement_node_ids):
        raise DomainValidationError("timeline placement is missing its canonical graph root")
    for item in placements:
        node = node_by_id[item.canvas_node_id]
        if (
            node.board_id != item.board_id
            or node.node_type != "timeline"
            or node.model_object_id != timeline.model_object_id
            or str(node.payload.get("timelineId") or "") != str(timeline.id)
        ):
            raise DomainValidationError(
                "timeline placement does not match its canonical timeline graph root"
            )
    primary_node = node_by_id[placement.canvas_node_id]
    model_object = await _require_model_object(
        session,
        project_id=project_id,
        model_object_id=timeline.model_object_id,
        object_type="timeline",
    )
    dependencies = list(await session.scalars(select(TimelineDependency).where(
        TimelineDependency.timeline_id == timeline.id,
    ).with_for_update()))
    schedules = list(await session.scalars(select(TimelineTask).where(
        TimelineTask.timeline_id == timeline.id,
    ).with_for_update()))
    lanes = list(await session.scalars(select(TimelineLane).where(
        TimelineLane.timeline_id == timeline.id,
    ).with_for_update()))
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id.in_(placement_board_ids),
        CanvasEdge.deleted_at.is_(None),
        (
            CanvasEdge.source_node_id.in_(placement_node_ids)
            | CanvasEdge.target_node_id.in_(placement_node_ids)
        ),
    ).with_for_update()))

    for dependency in dependencies:
        await session.delete(dependency)
    await session.flush()
    # Break self-referential activity hierarchy links before hard-deleting the
    # timeline-owned schedules. Project Tasks remain reusable project content.
    for schedule in schedules:
        schedule.parent_id = None
    await session.flush()
    for schedule in schedules:
        await session.delete(schedule)
    await session.flush()
    for lane in lanes:
        await session.delete(lane)
    for item in placements:
        await session.delete(item)

    now = datetime.now(timezone.utc)
    for edge in edges:
        edge.deleted_at = now
        edge.revision += 1
    for node in placement_nodes:
        node.deleted_at = now
        node.revision += 1
    timeline.deleted_at = now
    timeline.revision += 1
    model_object.deleted_at = now
    for affected_board in affected_boards:
        affected_board.revision += 1
    await session.flush()
    return _result(
        domain="timeline",
        operation="delete",
        summary=f'Deleted timeline "{timeline.name}" and cleaned its board graph',
        project_id=project_id,
        board=board,
        entity_type="timeline",
        entity_id=timeline.id,
        evidence=[_evidence(
            "Timeline root and connected board edges are soft-deleted; owned schedule rows are removed",
            f"timeline:{timeline.id}@{timeline.revision}/board:{board.id}@{board.revision}/deleted",
        )],
        data={
            "deletion_reason": deletion.deletion_reason,
            "canvas_node_id": str(primary_node.id),
            "deleted_placement_count": len(placements),
            "affected_boards": [{
                "id": str(item.id),
                "revision": item.revision,
            } for item in sorted(affected_boards, key=lambda value: str(value.id))],
            "soft_deleted_edge_count": len(edges),
            "deleted_lane_count": len(lanes),
            "deleted_schedule_count": len(schedules),
            "deleted_dependency_count": len(dependencies),
            "preserved_task_count": len({schedule.task_id for schedule in schedules}),
        },
    )


async def apply_timeline_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    from .timeline import (
        TimelineCreate,
        TimelineDelete,
        TimelinePatch,
        TimelineState,
        apply_timeline_patch,
        build_timeline_plan,
        serialize_timeline,
    )

    await _require_context(session, project_id=project_id, user_id=user_id)
    existing_lanes: dict[str, TimelineLane] = {}
    existing_activities: dict[str, tuple[TimelineTask, Task]] = {}
    existing_node: CanvasNode | None = None
    if operation == "delete":
        return await _delete_timeline(
            session,
            project_id=project_id,
            deletion=TimelineDelete.model_validate(payload),
        )
    if operation == "create":
        semantic = TimelineCreate.model_validate(payload)
        board = await _require_board(
            session, project_id=project_id, board_id=semantic.board_id,
            base_revision=semantic.base_revision,
        )
        model_object = await create_model_object(
            session, project_id=project_id, object_type="timeline", name=semantic.name,
        )
        timeline = Timeline(
            model_object_id=model_object.id,
            project_id=project_id,
            name=model_object.name,
            range_start=semantic.range_start,
            range_end=semantic.range_end,
            display_config={},
            revision=0,
        )
        session.add(timeline)
        await session.flush()
    elif operation == "patch":
        patch = TimelinePatch.model_validate(payload)
        current, timeline, _placement, existing_node, existing_lanes, existing_activities = await _timeline_current(
            session,
            project_id=project_id,
            timeline_id=patch.timeline_id,
            board_id=patch.board_id,
            expected_revision=patch.expected_revision,
        )
        board = await _require_board(
            session, project_id=project_id, board_id=patch.board_id,
            base_revision=patch.base_revision,
        )
        semantic = apply_timeline_patch(current, patch)
        model_object = await _require_model_object(
            session,
            project_id=project_id,
            model_object_id=timeline.model_object_id,
            object_type="timeline",
        )
    else:
        raise DomainValidationError(f'unsupported timeline operation "{operation}"')

    state = TimelineState.model_validate(semantic.model_dump(exclude={"board_id", "base_revision"})) if operation == "create" else semantic
    plan = build_timeline_plan(state)
    placement: CanvasPlacementResolution | None = None
    timeline_graph = plan.graph
    if operation == "create":
        timeline_graph, state, placement = await _place_new_graph(
            session,
            board=board,
            graph=timeline_graph,
            semantic=state,
            payload=payload,
            policy=placement_policy,
        )
    lanes, schedules = await _sync_timeline_rows(
        session,
        project_id=project_id,
        timeline=timeline,
        semantic=state,
        existing_lanes=existing_lanes,
        existing_activities=existing_activities,
    )
    timeline.name = state.name
    timeline.range_start = state.range_start
    timeline.range_end = state.range_end
    timeline.display_config = {
        "mode": state.display_config.mode,
        "dayWidth": state.display_config.day_width,
        "chartHeight": state.height,
        "rangeMode": state.display_config.range_mode,
        "gridFrequency": state.display_config.grid_frequency,
        "semanticKeys": {
            "lanes": {lane.key: str(lanes[lane.key.casefold()].id) for lane in state.lanes},
            "activities": {activity.key: str(schedules[activity.key.casefold()].id) for activity in state.activities},
        },
    }
    model_object.name = state.name
    if operation == "patch":
        timeline.revision += 1
    existing_nodes = {"timeline": existing_node} if existing_node is not None else {}
    nodes, _edges = await _sync_graph(
        session,
        project_id=project_id,
        board=board,
        domain="timeline",
        graph=timeline_graph,
        model_objects_by_key={"timeline": model_object},
        existing_nodes_by_key=existing_nodes,
        managed_existing_nodes=[existing_node] if existing_node is not None else [],
    )
    node = nodes["timeline"]
    node.payload = {**node.payload, "timelineId": str(timeline.id), "displayMode": state.display_config.mode}
    if operation == "create":
        session.add(TimelinePlacement(
            board_id=board.id,
            timeline_id=timeline.id,
            canvas_node_id=node.id,
        ))
    board.revision += 1
    await session.flush()
    return _result(
        domain="timeline",
        operation=operation,
        summary=f'{"Created" if operation == "create" else "Updated"} timeline "{state.name}" with {len(state.activities)} activities',
        project_id=project_id,
        board=board,
        entity_type="timeline",
        entity_id=timeline.id,
        evidence=[_evidence(
            f"Timeline contains {len(lanes)} lanes, {len(schedules)} activities, and {len(state.dependencies)} acyclic dependencies",
            f"timeline:{timeline.id}@{timeline.revision}/board:{board.id}@{board.revision}",
        )],
        data={"canvas_node_id": str(node.id), "semantic": serialize_timeline(state)},
        placement=placement,
    )


def _normalized_timestamp(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def apply_documentation_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    from .documentation import (
        DocumentationCreate,
        DocumentationDelete,
        DocumentationPatch,
        DocumentationState,
        apply_documentation_patch,
        serialize_documentation,
    )

    await _require_context(session, project_id=project_id, user_id=user_id)
    if operation == "delete":
        deletion = DocumentationDelete.model_validate(payload)
        document = await session.scalar(select(ProjectDocument).where(
            ProjectDocument.id == deletion.document_id,
            ProjectDocument.project_id == project_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
        ).with_for_update())
        if document is None:
            raise DomainNotFoundError("document was not found in this project")
        if _normalized_timestamp(document.updated_at) != _normalized_timestamp(
            deletion.expected_updated_at
        ):
            raise DomainConflictError(
                "document changed after the supplied expected_updated_at timestamp"
            )
        now = datetime.now(timezone.utc)
        document.deleted_at = now
        document.updated_by_id = user_id
        await session.flush()
        return _result(
            domain="documentation",
            operation="delete",
            summary=f'Deleted document "{document.title}"',
            project_id=project_id,
            entity_type="document",
            entity_id=document.id,
            evidence=[_evidence(
                f'Document "{document.title}" is soft-deleted from active project documentation',
                f"document:{document.id}@{now.isoformat()}/deleted",
            )],
            data={
                "deletion_reason": deletion.deletion_reason,
                "linked_model_object_id": (
                    str(document.model_object_id) if document.model_object_id else None
                ),
            },
        )
    if operation == "create":
        semantic = DocumentationCreate.model_validate(payload)
        if semantic.project_id != project_id:
            raise DomainValidationError("document project_id must match the operation project")
        if semantic.model_object_id is not None:
            await _require_model_object(
                session,
                project_id=project_id,
                model_object_id=semantic.model_object_id,
            )
        document = ProjectDocument(
            project_id=project_id,
            model_object_id=semantic.model_object_id,
            title=semantic.title,
            content=semantic.content,
            created_by_id=user_id,
            updated_by_id=user_id,
        )
        session.add(document)
        await session.flush()
    elif operation == "patch":
        patch = DocumentationPatch.model_validate(payload)
        document = await session.scalar(select(ProjectDocument).where(
            ProjectDocument.id == patch.document_id,
            ProjectDocument.project_id == project_id,
            ProjectDocument.document_kind == "ordinary",
            ProjectDocument.deleted_at.is_(None),
        ).with_for_update())
        if document is None:
            raise DomainNotFoundError("document was not found in this project")
        if patch.expected_updated_at is not None and _normalized_timestamp(document.updated_at) != _normalized_timestamp(patch.expected_updated_at):
            raise DomainConflictError("document changed after the supplied expected_updated_at timestamp")
        current = DocumentationState(
            title=document.title,
            content=document.content,
            model_object_id=document.model_object_id,
        )
        semantic = apply_documentation_patch(current, patch)
        if semantic.model_object_id is not None:
            await _require_model_object(
                session,
                project_id=project_id,
                model_object_id=semantic.model_object_id,
            )
        document.title = semantic.title
        document.content = semantic.content
        document.model_object_id = semantic.model_object_id
        document.updated_by_id = user_id
        await session.flush()
    else:
        raise DomainValidationError(f'unsupported documentation operation "{operation}"')
    await session.flush()
    return _result(
        domain="documentation",
        operation=operation,
        summary=f'{"Created" if operation == "create" else "Updated"} document "{semantic.title}"',
        project_id=project_id,
        entity_type="document",
        entity_id=document.id,
        evidence=[_evidence(
            f'Document "{semantic.title}" contains {len(semantic.content)} characters of validated content',
            f"document:{document.id}@{document.updated_at.isoformat()}",
        )],
        data={"semantic": serialize_documentation(semantic)},
    )


async def apply_board_guide_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    from .board_guides import BoardGuideCreate, BoardGuideRevise
    from ..routers.board_guides import board_semantic_digest, guide_content_digest

    _project, user = await _require_context(session, project_id=project_id, user_id=user_id)
    semantic = (
        BoardGuideCreate.model_validate(payload)
        if operation == "create"
        else BoardGuideRevise.model_validate(payload)
        if operation == "revise"
        else None
    )
    if semantic is None:
        raise DomainValidationError(f'unsupported board guide operation "{operation}"')
    board = await _require_board(
        session, project_id=project_id, board_id=semantic.board_id,
        base_revision=semantic.expected_board_revision,
    )
    if await effective_permission(session, project_id, user.id, "board", board.id) != "edit":
        raise DomainPermissionError("authoring user does not have edit access to this board")
    guide = await session.scalar(select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.board_id == board.id,
        ProjectDocument.document_kind == "board_guide",
        ProjectDocument.deleted_at.is_(None),
    ).with_for_update())
    if operation == "create" and guide is not None:
        raise DomainConflictError("this board already has an active guide")
    if operation == "revise":
        assert isinstance(semantic, BoardGuideRevise)
        if guide is None or guide.id != semantic.guide_id:
            raise DomainNotFoundError("board guide was not found for this board")
        if guide.revision != semantic.expected_guide_revision:
            raise DomainConflictError(
                f"stale guide revision: expected {semantic.expected_guide_revision}, current revision is {guide.revision}"
            )
    digest = await board_semantic_digest(session, board)
    references = [item.model_dump(mode="json", exclude_none=True) for item in semantic.references]
    if guide is None:
        guide = ProjectDocument(
            project_id=project_id, document_kind="board_guide", board_id=board.id,
            model_object_id=None, title=semantic.title, summary=semantic.summary,
            content=semantic.content, references=references, revision=1,
            content_digest=guide_content_digest(semantic.content),
            source_board_revision=board.revision, source_board_digest=digest,
            created_by_id=user_id, updated_by_id=user_id,
        )
        session.add(guide)
    else:
        guide.title = semantic.title
        guide.summary = semantic.summary
        guide.content = semantic.content
        guide.references = references
        guide.revision += 1
        guide.content_digest = guide_content_digest(semantic.content)
        guide.source_board_revision = board.revision
        guide.source_board_digest = digest
        guide.updated_by_id = user_id
    await session.flush()
    return _result(
        domain="board_guides", operation=operation,
        summary=f'{"Created" if operation == "create" else "Revised"} board guide "{guide.title}"',
        project_id=project_id, board=board, entity_type="board_guide", entity_id=guide.id,
        evidence=[_evidence(
            f'Board guide "{guide.title}" is revision {guide.revision} for board revision {board.revision}',
            f"board_guide:{guide.id}@{guide.revision}/{digest}",
        )],
        data={"guide_revision": guide.revision, "content_digest": guide.content_digest},
    )


async def _generic_current(
    session: AsyncSession,
    *,
    project_id: UUID,
    board_id: UUID,
) -> tuple[Any, dict[str, CanvasNode], dict[str, CanvasEdge], list[CanvasNode], list[CanvasEdge]]:
    from .generic_canvas import (
        GenericCanvasEdge,
        GenericCanvasFolder,
        GenericCanvasNode,
        GenericCanvasState,
    )

    all_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board_id,
        CanvasNode.deleted_at.is_(None),
    ).with_for_update()))
    managed_nodes = [node for node in all_nodes if node.payload.get("specialistDomain") == "generic_canvas"]
    if not managed_nodes:
        raise DomainNotFoundError("this board has no generic specialist canvas state to patch")
    key_by_id = {node.id: str(node.payload.get("specialistKey") or node.id) for node in managed_nodes}
    objects_ids = {node.model_object_id for node in managed_nodes if node.model_object_id is not None}
    objects = list(await session.scalars(select(ModelObject).where(
        ModelObject.id.in_(objects_ids),
        ModelObject.deleted_at.is_(None),
    ).with_for_update())) if objects_ids else []
    object_by_id = {item.id: item for item in objects}
    if len(object_by_id) != len(objects_ids) or any(
        item.project_id != project_id for item in objects
    ):
        raise DomainValidationError(
            "generic canvas nodes reference invalid semantic objects for this project"
        )
    folder_ids = {item.folder_id for item in objects if item.folder_id is not None}
    folders = list(await session.scalars(select(ModelObjectFolder).where(
        ModelObjectFolder.id.in_(folder_ids),
    ).with_for_update())) if folder_ids else []
    folder_by_id = {folder.id: folder for folder in folders}
    if any(folder.project_id != project_id for folder in folders) or len(folder_by_id) != len(folder_ids):
        raise DomainValidationError("generic canvas model object references an invalid project folder")
    folder_key_by_id: dict[UUID, str] = {}
    folder_id_by_key: dict[str, UUID] = {}
    for node in managed_nodes:
        item = object_by_id.get(node.model_object_id)
        if item is None or item.folder_id is None:
            continue
        key = str(node.payload.get("modelObjectFolderKey") or f"folder:{item.folder_id}")
        prior_id = folder_id_by_key.get(key.casefold())
        if prior_id is not None and prior_id != item.folder_id:
            raise DomainValidationError("generic canvas folder key resolves to multiple project folders")
        prior_key = folder_key_by_id.get(item.folder_id)
        if prior_key is not None and prior_key.casefold() != key.casefold():
            raise DomainValidationError("one project folder has conflicting generic canvas keys")
        folder_id_by_key[key.casefold()] = item.folder_id
        folder_key_by_id[item.folder_id] = key
    folder_specs = [GenericCanvasFolder(
        key=folder_key_by_id[folder.id],
        name=folder.name,
        existing_folder_id=folder.id,
        sort_order=folder.sort_order,
    ) for folder in sorted(
        folders,
        key=lambda value: (value.sort_order, folder_key_by_id.get(value.id, "").casefold()),
    ) if folder.id in folder_key_by_id]
    specs: list[GenericCanvasNode] = []
    existing_nodes: dict[str, CanvasNode] = {}
    for node in managed_nodes:
        key = key_by_id[node.id]
        item = object_by_id.get(node.model_object_id)
        custom_payload = {
            field: value for field, value in node.payload.items()
            if field not in {
                "specialistDomain", "specialistKey", "modelObjectReference",
                "modelObjectType", "modelObjectName", "modelObjectFolderKey",
                "modelObjectFolderId",
            }
        }
        specs.append(GenericCanvasNode(
            key=key,
            node_type=node.node_type,
            label=str(node.label.get("text") or ""),
            x=node.x,
            y=node.y,
            width=node.width,
            height=node.height,
            parent_key=key_by_id.get(node.parent_node_id) if node.parent_node_id else None,
            order=node.sort_order,
            style=node.style,
            payload=custom_payload,
            model_object_id=item.id if item is not None else None,
            folder_key=(
                folder_key_by_id.get(item.folder_id)
                if item is not None and item.folder_id is not None
                else None
            ),
            locked=node.locked,
            hidden=node.hidden,
        ))
        existing_nodes[key] = node
    all_edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board_id,
        CanvasEdge.deleted_at.is_(None),
    ).with_for_update()))
    managed_edges = [edge for edge in all_edges if edge.style.get("specialistDomain") == "generic_canvas"]
    edge_specs: list[GenericCanvasEdge] = []
    existing_edges: dict[str, CanvasEdge] = {}
    for edge in managed_edges:
        if edge.source_node_id not in key_by_id or edge.target_node_id not in key_by_id:
            raise DomainValidationError("generic specialist edge references an unmanaged node")
        key = str(edge.style.get("specialistKey") or edge.id)
        custom_style = {
            field: value for field, value in edge.style.items()
            if field not in {"specialistDomain", "specialistKey"}
        }
        edge_specs.append(GenericCanvasEdge(
            key=key,
            source_key=key_by_id[edge.source_node_id],
            target_key=key_by_id[edge.target_node_id],
            label=edge.label,
            directed=edge.directed,
            routing=edge.routing,
            source_port=str(edge.source.get("port") or ""),
            target_port=str(edge.target.get("port") or ""),
            order=edge.sort_order,
            style=custom_style,
            model_object_id=edge.model_object_id,
        ))
        existing_edges[key] = edge
    state = GenericCanvasState(
        x=min(node.x for node in managed_nodes),
        y=min(node.y for node in managed_nodes),
        folders=folder_specs,
        nodes=specs,
        edges=edge_specs,
    )
    return state, existing_nodes, existing_edges, managed_nodes, managed_edges


async def _resolve_generic_folders(
    session: AsyncSession,
    *,
    project_id: UUID,
    semantic: Any,
) -> dict[str, ModelObjectFolder]:
    requested_ids = {
        folder.existing_folder_id
        for folder in semantic.folders
        if folder.existing_folder_id is not None
    }
    requested_rows = list(await session.scalars(select(ModelObjectFolder).where(
        ModelObjectFolder.id.in_(requested_ids),
    ).with_for_update())) if requested_ids else []
    requested_by_id = {folder.id: folder for folder in requested_rows}
    if len(requested_by_id) != len(requested_ids):
        raise DomainNotFoundError("an existing generic canvas folder was not found")
    if any(folder.project_id != project_id for folder in requested_rows):
        raise DomainPermissionError("generic canvas folders must belong to the operation project")

    project_folders = list(await session.scalars(select(ModelObjectFolder).where(
        ModelObjectFolder.project_id == project_id,
    ).with_for_update()))
    by_name: dict[str, ModelObjectFolder] = {}
    for folder in project_folders:
        key = folder.name.casefold()
        if key in by_name and by_name[key].id != folder.id:
            raise DomainConflictError("project folder names are ambiguous under case-insensitive matching")
        by_name[key] = folder

    resolved: dict[str, ModelObjectFolder] = {}
    used_ids: set[UUID] = set()
    for spec in sorted(semantic.folders, key=lambda item: (item.sort_order, item.key.casefold())):
        item = (
            requested_by_id.get(spec.existing_folder_id)
            if spec.existing_folder_id is not None
            else by_name.get(spec.name.casefold())
        )
        if item is None:
            item = ModelObjectFolder(
                project_id=project_id,
                name=spec.name,
                sort_order=spec.sort_order,
            )
            session.add(item)
            await session.flush()
            project_folders.append(item)
            by_name[item.name.casefold()] = item
        conflict = by_name.get(spec.name.casefold())
        if conflict is not None and conflict.id != item.id:
            raise DomainConflictError(
                f'project folder name "{spec.name}" already belongs to another folder'
            )
        if item.id in used_ids:
            raise DomainValidationError("one project folder cannot resolve from multiple folder keys")
        used_ids.add(item.id)
        if by_name.get(item.name.casefold()) is item:
            by_name.pop(item.name.casefold(), None)
        item.name = spec.name
        item.sort_order = spec.sort_order
        by_name[item.name.casefold()] = item
        resolved[spec.key.casefold()] = item
    await session.flush()
    return resolved


async def _generic_objects_for_graph(
    session: AsyncSession,
    *,
    project_id: UUID,
    semantic: Any,
    folders: dict[str, ModelObjectFolder],
) -> dict[str, ModelObject]:
    from .registry import is_managed_model_object_type

    objects: dict[str, ModelObject] = {}
    folder_key_by_object: dict[UUID, str | None] = {}
    for node in semantic.nodes:
        if node.model_object_id is not None:
            item = await _require_model_object(
                session,
                project_id=project_id,
                model_object_id=node.model_object_id,
                lock=True,
            )
            if is_managed_model_object_type(item.object_type):
                raise DomainValidationError(
                    f'model object "{item.id}" is managed by a specialised authoring workflow'
                )
            objects[node.key] = item
        elif node.object_type is not None:
            objects[node.key] = await create_model_object(
                session,
                project_id=project_id,
                object_type=node.object_type,
                name=node.object_name,
            )
        item = objects.get(node.key)
        if item is not None:
            requested_folder_key = node.folder_key.casefold() if node.folder_key else None
            if (
                item.id in folder_key_by_object
                and folder_key_by_object[item.id] != requested_folder_key
            ):
                raise DomainValidationError(
                    "one semantic model object cannot be assigned to conflicting folders"
                )
            folder_key_by_object[item.id] = requested_folder_key
            item.folder_id = (
                folders[node.folder_key.casefold()].id
                if node.folder_key is not None
                else None
            )
    await session.flush()
    return objects


async def apply_board_folder_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    from .board_folders import OrganizeBoardFolders

    if operation != "organize":
        raise DomainValidationError(f'unsupported board-folder operation "{operation}"')
    await _require_context(session, project_id=project_id, user_id=user_id)
    semantic = OrganizeBoardFolders.model_validate(payload)
    existing = list(await session.scalars(
        select(BoardFolder).where(BoardFolder.project_id == project_id).with_for_update()
    ))
    existing_by_id = {folder.id: folder for folder in existing}
    existing_by_name = {folder.name.casefold(): folder for folder in existing}
    resolved: dict[str, BoardFolder] = {}
    for spec in semantic.folders:
        folder = existing_by_id.get(spec.existing_folder_id) if spec.existing_folder_id else None
        if spec.existing_folder_id and folder is None:
            raise DomainNotFoundError("an existing board folder was not found in this project")
        folder = folder or existing_by_name.get(spec.name.casefold())
        if folder is None:
            folder = BoardFolder(project_id=project_id, name=spec.name, sort_order=spec.sort_order)
            session.add(folder)
            await session.flush()
        else:
            folder.name = spec.name
            folder.sort_order = spec.sort_order
        resolved[spec.key.casefold()] = folder
    for spec in semantic.folders:
        resolved[spec.key.casefold()].parent_folder_id = (
            resolved[spec.parent_key.casefold()].id if spec.parent_key else None
        )

    board_ids = {assignment.board_id for assignment in semantic.assignments}
    boards = list(await session.scalars(select(Board).where(
        Board.project_id == project_id,
        Board.id.in_(board_ids),
        Board.deleted_at.is_(None),
    ).with_for_update()))
    if {board.id for board in boards} != board_ids:
        raise DomainNotFoundError("a board assignment referenced a board outside this project")
    assignments = {item.board_id: item for item in semantic.assignments}
    for board in boards:
        folder_key = assignments[board.id].folder_key
        board.folder_id = resolved[folder_key.casefold()].id if folder_key else None
    await session.flush()
    return {
        "domain": "board_folders",
        "operation": "organize_board_folders",
        "data": {
            "folders": [{
                "id": str(folder.id), "name": folder.name,
                "parent_folder_id": str(folder.parent_folder_id) if folder.parent_folder_id else None,
                "sort_order": folder.sort_order,
            } for folder in resolved.values()],
            "boards": [{
                "id": str(board.id), "name": board.name,
                "folder_id": str(board.folder_id) if board.folder_id else None,
            } for board in boards],
        },
    }


async def apply_item_folder_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    from .item_folders import OrganizeItemFolders

    if operation != "organize":
        raise DomainValidationError(f'unsupported item-folder operation "{operation}"')
    await _require_context(session, project_id=project_id, user_id=user_id)
    semantic = OrganizeItemFolders.model_validate(payload)
    existing = list(await session.scalars(
        select(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project_id,
        ).with_for_update()
    ))
    existing_by_id = {folder.id: folder for folder in existing}
    existing_by_name = {folder.name.casefold(): folder for folder in existing}
    resolved: dict[str, ModelObjectFolder] = {}
    for spec in semantic.folders:
        folder = existing_by_id.get(spec.existing_folder_id) if spec.existing_folder_id else None
        if spec.existing_folder_id and folder is None:
            raise DomainNotFoundError("an existing item folder was not found in this project")
        folder = folder or existing_by_name.get(spec.name.casefold())
        if folder is None:
            folder = ModelObjectFolder(
                project_id=project_id,
                name=spec.name,
                sort_order=spec.sort_order,
            )
            session.add(folder)
            await session.flush()
            existing.append(folder)
            existing_by_name[folder.name.casefold()] = folder
        else:
            if await effective_permission(
                session, project_id, user_id, "model_object_folder", folder.id,
            ) != "edit":
                raise DomainPermissionError("an item folder is unavailable or read-only")
            folder.name = spec.name
            folder.sort_order = spec.sort_order
        resolved[spec.key.casefold()] = folder
    for spec in semantic.folders:
        folder = resolved[spec.key.casefold()]
        folder.parent_folder_id = (
            resolved[spec.parent_key.casefold()].id if spec.parent_key else None
        )
        if spec.parent_key:
            folder.root_group = None

    item_ids = {assignment.item_id for assignment in semantic.assignments}
    items = list(await session.scalars(select(ModelObject).where(
        ModelObject.project_id == project_id,
        ModelObject.id.in_(item_ids),
        ModelObject.deleted_at.is_(None),
        ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
    ).with_for_update()))
    if {item.id for item in items} != item_ids:
        raise DomainNotFoundError("an item assignment referenced an item outside this project")
    assignments = {assignment.item_id: assignment for assignment in semantic.assignments}
    for item in items:
        if await effective_permission(
            session, project_id, user_id, "model_object", item.id,
        ) != "edit":
            raise DomainPermissionError("an assigned item is unavailable or read-only")
        folder_key = assignments[item.id].folder_key
        item.folder_id = resolved[folder_key.casefold()].id if folder_key else None
    await session.flush()
    return {
        "domain": "item_folders",
        "operation": "organize_item_folders",
        "data": {
            "folders": [{
                "id": str(folder.id),
                "name": folder.name,
                "parent_folder_id": (
                    str(folder.parent_folder_id) if folder.parent_folder_id else None
                ),
                "root_group": folder.root_group,
                "sort_order": folder.sort_order,
            } for folder in resolved.values()],
            "items": [{
                "id": str(item.id),
                "name": item.name,
                "folder_id": str(item.folder_id) if item.folder_id else None,
            } for item in items],
        },
    }


async def apply_generic_canvas_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    from .generic_canvas import (
        GenericCanvasCreate,
        GenericCanvasPatch,
        GenericCanvasState,
        apply_generic_canvas_patch,
        build_generic_canvas_graph,
        serialize_generic_canvas,
    )

    await _require_context(session, project_id=project_id, user_id=user_id)
    existing_nodes: dict[str, CanvasNode] = {}
    existing_edges: dict[str, CanvasEdge] = {}
    managed_nodes: list[CanvasNode] = []
    managed_edges: list[CanvasEdge] = []
    if operation == "create":
        semantic_create = GenericCanvasCreate.model_validate(payload)
        board = await _require_board(
            session, project_id=project_id, board_id=semantic_create.board_id,
            base_revision=semantic_create.base_revision,
        )
        semantic = GenericCanvasState.model_validate(
            semantic_create.model_dump(exclude={"board_id", "base_revision"})
        )
    elif operation == "patch":
        patch = GenericCanvasPatch.model_validate(payload)
        board = await _require_board(
            session, project_id=project_id, board_id=patch.board_id,
            base_revision=patch.expected_revision,
        )
        current, existing_nodes, existing_edges, managed_nodes, managed_edges = await _generic_current(
            session,
            project_id=project_id,
            board_id=board.id,
        )
        semantic = apply_generic_canvas_patch(current, patch)
        preserved_nodes = []
        current_by_key = {node.key.casefold(): node for node in current.nodes}
        for node in semantic.nodes:
            prior = current_by_key.get(node.key.casefold())
            if prior is not None and node.model_object_id is None and node.object_type is None:
                node = node.model_copy(update={"model_object_id": prior.model_object_id})
            preserved_nodes.append(node)
        semantic = semantic.model_copy(update={"nodes": preserved_nodes})
    else:
        raise DomainValidationError(f'unsupported generic canvas operation "{operation}"')

    graph = build_generic_canvas_graph(semantic)
    placement: CanvasPlacementResolution | None = None
    if operation == "create":
        graph, semantic, placement = await _place_new_graph(
            session,
            board=board,
            graph=graph,
            semantic=semantic,
            payload=payload,
            policy=placement_policy,
        )
    folders = await _resolve_generic_folders(
        session,
        project_id=project_id,
        semantic=semantic,
    )
    objects = await _generic_objects_for_graph(
        session,
        project_id=project_id,
        semantic=semantic,
        folders=folders,
    )
    nodes, edges = await _sync_graph(
        session,
        project_id=project_id,
        board=board,
        domain="generic_canvas",
        graph=graph,
        model_objects_by_key=objects,
        existing_nodes_by_key=existing_nodes,
        existing_edges_by_key=existing_edges,
        managed_existing_nodes=managed_nodes,
        managed_existing_edges=managed_edges,
    )
    semantic_by_key = {item.key: item for item in semantic.nodes}
    for key, node in nodes.items():
        spec = semantic_by_key[key]
        payload_value = dict(node.payload)
        if spec.folder_key is None:
            payload_value.pop("modelObjectFolderKey", None)
            payload_value.pop("modelObjectFolderId", None)
        else:
            folder = folders[spec.folder_key.casefold()]
            payload_value.update({
                "modelObjectFolderKey": spec.folder_key,
                "modelObjectFolderId": str(folder.id),
            })
        node.payload = payload_value
    board.revision += 1
    await session.flush()
    return _result(
        domain="generic_canvas",
        operation=operation,
        summary=f'{"Created" if operation == "create" else "Updated"} generic canvas content with {len(nodes)} nodes',
        project_id=project_id,
        board=board,
        entity_type="board",
        entity_id=board.id,
        evidence=[_evidence(
            f"Board contains {len(nodes)} validated generic nodes and {len(edges)} connectors from this specialist operation",
            f"board:{board.id}@{board.revision}",
        )],
        data={
            "semantic": serialize_generic_canvas(semantic),
            "folders": [{
                "key": spec.key,
                "id": str(folders[spec.key.casefold()].id),
                "name": folders[spec.key.casefold()].name,
                "sort_order": folders[spec.key.casefold()].sort_order,
            } for spec in sorted(
                semantic.folders,
                key=lambda item: (item.sort_order, item.key.casefold()),
            )],
            "folder_persistence": "flat",
        },
        placement=placement,
    )
