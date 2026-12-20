from __future__ import annotations

import heapq
from collections import defaultdict, deque
from dataclasses import dataclass, field
from math import isclose

from .schemas import (
    BpmnDiagramEdgeSpec,
    BpmnDiagramShapeSpec,
    BpmnDiagramSpec,
    BpmnFlowSpec,
    BpmnPoint,
    BpmnProcessDocument,
)
from .spacing import content_bounds
from .lane_header import MIN_WIDTH as LANE_HEADER_MIN_WIDTH, lane_header_layout

PROCESS_HEADER_HEIGHT = 48.0
LANE_CONTENT_LEFT_INSET = 224.0
LANE_INSET_X = 16.0
LANE_GAP = 16.0
LANE_MIN_HEIGHT = 150.0
POOL_MIN_HEIGHT = 220.0
CONTENT_TOP = 32.0
CONTENT_LEFT = LANE_CONTENT_LEFT_INSET
COLUMN_GAP = 50.0
ROW_GAP = 28.0
PARTICIPANT_GAP = 24.0
ROUTE_CLEARANCE = 14.0
ROUTE_BEND_PENALTY = 18.0
ROUTE_SHARED_ENDPOINT_STUB = 30.0


def _content_left(document: BpmnProcessDocument) -> float:
    overhang = 0.0
    for node in document.nodes:
        width, height = node_size(node.node_type)
        x, _, _, _ = content_bounds({"node_type": node.node_type, "x": 0, "y": 0, "width": width, "height": height, "label": {"text": node.name}})
        overhang = max(overhang, -x)
    return max(CONTENT_LEFT, LANE_CONTENT_LEFT_INSET + overhang)


@dataclass(frozen=True, slots=True)
class BpmnNodeGeometry:
    key: str
    x: float
    y: float
    width: float
    height: float
    parent_key: str | None
    lane_key: str | None
    pool_key: str | None


@dataclass(frozen=True, slots=True)
class BpmnFlowGeometry:
    key: str
    source_port: str
    target_port: str
    waypoints: tuple[BpmnPoint, ...]
    source_offset: float = 0.5
    target_offset: float = 0.5
    routing: str = "smoothstep"
    source_point: BpmnPoint | None = None
    target_point: BpmnPoint | None = None


@dataclass(frozen=True, slots=True)
class BpmnLayoutResult:
    nodes: dict[str, BpmnNodeGeometry]
    flows: dict[str, BpmnFlowGeometry]
    conversation_links: dict[str, BpmnFlowGeometry]
    # Semantic participant/pool bands are peers inside the non-semantic canvas
    # process container.  The primary participant must not reuse the enclosing
    # process-root geometry or it would overlap every external pool in BPMN DI.
    participants: dict[str, BpmnNodeGeometry] = field(default_factory=dict)


def diagram_from_layout(
    document: BpmnProcessDocument,
    layout: BpmnLayoutResult,
) -> BpmnDiagramSpec:
    shapes = [
        BpmnDiagramShapeSpec(
            key=key,
            shape_kind="canvas_root" if key == document.process.key else "element",
            x=geometry.x,
            y=geometry.y,
            width=geometry.width,
            height=geometry.height,
            parent_key=geometry.parent_key,
            lane_key=geometry.lane_key,
            pool_key=geometry.pool_key,
        )
        for key, geometry in sorted(layout.nodes.items())
    ]
    shapes.extend(
        BpmnDiagramShapeSpec(
            key=key,
            shape_kind="participant",
            x=geometry.x,
            y=geometry.y,
            width=geometry.width,
            height=geometry.height,
            parent_key=geometry.parent_key,
            lane_key=geometry.lane_key,
            pool_key=geometry.pool_key,
        )
        for key, geometry in sorted(layout.participants.items())
    )
    edges = [
        BpmnDiagramEdgeSpec(
            key=key,
            edge_kind="flow",
            source_port=geometry.source_port,
            target_port=geometry.target_port,
            source_offset=geometry.source_offset,
            target_offset=geometry.target_offset,
            source_point=geometry.source_point,
            target_point=geometry.target_point,
            waypoints=list(geometry.waypoints),
            routing=geometry.routing,
        )
        for key, geometry in sorted(layout.flows.items())
    ]
    edges.extend(
        BpmnDiagramEdgeSpec(
            key=key,
            edge_kind="conversation_link",
            source_port=geometry.source_port,
            target_port=geometry.target_port,
            source_offset=geometry.source_offset,
            target_offset=geometry.target_offset,
            source_point=geometry.source_point,
            target_point=geometry.target_point,
            waypoints=list(geometry.waypoints),
            routing=geometry.routing,
        )
        for key, geometry in sorted(layout.conversation_links.items())
    )
    return BpmnDiagramSpec(shapes=shapes, edges=edges)


def layout_from_diagram(
    document: BpmnProcessDocument,
    diagram: BpmnDiagramSpec,
) -> BpmnLayoutResult | None:
    shape_rows = {(item.shape_kind, item.key): item for item in diagram.shapes}
    required_nodes = {
        document.process.key,
        *[item.key for item in document.pools],
        *[item.key for item in document.lanes],
        *[item.key for item in document.nodes],
        *[item.key for item in document.conversations],
    }
    if ("canvas_root", document.process.key) not in shape_rows:
        return None
    if any(
        ("element", key) not in shape_rows
        for key in required_nodes - {document.process.key}
    ):
        return None
    needs_collaboration = bool(
        document.pools
        or document.conversations
        or any(flow.flow_kind == "message" for flow in document.flows)
    )
    participant_keys = {item.key for item in document.pools}
    if document.process.primary_participant_id is not None or not participant_keys or ("participant", document.process.key) in shape_rows:
        participant_keys.add(document.process.key)
    if needs_collaboration and any(("participant", key) not in shape_rows for key in participant_keys):
        return None

    def geometry(item: BpmnDiagramShapeSpec) -> BpmnNodeGeometry:
        return BpmnNodeGeometry(
            key=item.key,
            x=item.x,
            y=item.y,
            width=item.width,
            height=item.height,
            parent_key=item.parent_key,
            lane_key=item.lane_key,
            pool_key=item.pool_key,
        )

    nodes = {
        document.process.key: geometry(shape_rows[("canvas_root", document.process.key)]),
        **{
            key: geometry(shape_rows[("element", key)])
            for key in sorted(required_nodes - {document.process.key})
        },
    }
    participants = {
        key: geometry(shape_rows[("participant", key)])
        for key in sorted(participant_keys)
        if ("participant", key) in shape_rows
    }
    edge_rows = {(item.edge_kind, item.key): item for item in diagram.edges}
    if any(("flow", flow.key) not in edge_rows for flow in document.flows):
        return None
    if any(("conversation_link", link.key) not in edge_rows for link in document.conversation_links):
        return None

    def edge_geometry(item: BpmnDiagramEdgeSpec) -> BpmnFlowGeometry:
        return BpmnFlowGeometry(
            key=item.key,
            source_port=item.source_port,
            target_port=item.target_port,
            source_offset=item.source_offset,
            target_offset=item.target_offset,
            waypoints=tuple(item.waypoints),
            routing=item.routing,
            source_point=item.source_point,
            target_point=item.target_point,
        )

    return BpmnLayoutResult(
        nodes=nodes,
        flows={flow.key: edge_geometry(edge_rows[("flow", flow.key)]) for flow in document.flows},
        conversation_links={
            link.key: edge_geometry(edge_rows[("conversation_link", link.key)])
            for link in document.conversation_links
        },
        participants=participants,
    )


def node_size(node_type: str) -> tuple[float, float]:
    if node_type in {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent", "bpmnEndEvent"}:
        return 64.0, 64.0
    if node_type == "bpmnGateway":
        return 80.0, 80.0
    if node_type == "bpmnSubProcess":
        return 520.0, 300.0
    if node_type == "bpmnCallActivity":
        return 190.0, 100.0
    if node_type in {"bpmnConversation", "bpmnSubConversation", "bpmnCallConversation"}:
        return 150.0, 90.0
    if node_type == "bpmnDataObject":
        return 100.0, 120.0
    if node_type in {"bpmnDataStore", "bpmnDataInput", "bpmnDataOutput"}:
        return 120.0, 90.0
    if node_type == "bpmnGroup":
        return 280.0, 180.0
    if node_type == "bpmnAnnotation":
        return 180.0, 100.0
    return 160.0, 90.0


def _lane_participant(document: BpmnProcessDocument, lane_key: str) -> str:
    lanes = {lane.key: lane for lane in document.lanes}
    lane = lanes[lane_key]
    nodes = {node.key: node for node in document.nodes}
    seen: set[str] = set()
    while True:
        if lane.key in seen:
            return document.process.key
        seen.add(lane.key)
        if lane.pool_key is not None:
            return lane.pool_key
        if lane.owner_subprocess_key:
            owner = nodes.get(lane.owner_subprocess_key)
            if owner:
                if owner.lane_key and owner.lane_key in lanes:
                    lane = lanes[owner.lane_key]
                    continue
                return owner.pool_key or document.process.key
        if not lane.parent_lane_key or lane.parent_lane_key not in lanes:
            return document.process.key
        lane = lanes[lane.parent_lane_key]


def _lane_owner_subprocess(document: BpmnProcessDocument, lane_key: str) -> str | None:
    lanes = {lane.key: lane for lane in document.lanes}
    lane = lanes.get(lane_key)
    seen: set[str] = set()
    while lane and lane.key not in seen:
        seen.add(lane.key)
        if lane.owner_subprocess_key:
            return lane.owner_subprocess_key
        lane = lanes.get(lane.parent_lane_key or "")
    return None


def _ordered_lane_specs(document: BpmnProcessDocument, keys: set[str]) -> list:
    lanes = {lane.key: lane for lane in document.lanes}

    def sort_key(lane) -> tuple[int, int, str]:
        depth = 0
        cursor = lane
        seen: set[str] = set()
        while cursor.parent_lane_key and cursor.parent_lane_key in lanes and cursor.parent_lane_key not in seen:
            seen.add(cursor.key)
            depth += 1
            cursor = lanes[cursor.parent_lane_key]
        return depth, lane.order, lane.key

    return sorted((lanes[key] for key in keys), key=sort_key)


def _participant(document: BpmnProcessDocument, node_key: str) -> str:
    node = next(node for node in document.nodes if node.key == node_key)
    if node.lane_key:
        return _lane_participant(document, node.lane_key)
    return node.pool_key or document.process.key


def _endpoint_participant(document: BpmnProcessDocument, endpoint_key: str) -> str:
    if endpoint_key == document.process.key or any(pool.key == endpoint_key for pool in document.pools):
        return endpoint_key
    if any(conversation.key == endpoint_key for conversation in document.conversations):
        return document.process.key
    return _participant(document, endpoint_key)


def _ranks(
    document: BpmnProcessDocument,
    participant_key: str,
    parent_subprocess_key: str | None = None,
) -> dict[str, int]:
    nodes = [
        node for node in document.nodes
        if _participant(document, node.key) == participant_key
        and node.parent_subprocess_key == parent_subprocess_key
        and node.node_type != "bpmnBoundaryEvent"
    ]
    node_keys = {node.key for node in nodes}
    outgoing: dict[str, list[str]] = defaultdict(list)
    indegree = {key: 0 for key in node_keys}
    for flow in document.flows:
        if flow.flow_kind != "sequence" or flow.source_key not in node_keys or flow.target_key not in node_keys:
            continue
        outgoing[flow.source_key].append(flow.target_key)
        indegree[flow.target_key] += 1
    explicit = {node.key: node.rank for node in nodes if node.rank is not None}
    ranks = {key: explicit.get(key, 0) or 0 for key in node_keys}
    queue: deque[str] = deque(sorted((key for key, degree in indegree.items() if degree == 0), key=lambda key: (ranks[key], key)))
    visited: set[str] = set()
    while queue:
        current = queue.popleft()
        if current in visited:
            continue
        visited.add(current)
        for target in sorted(outgoing[current]):
            ranks[target] = max(ranks[target], ranks[current] + 1, explicit.get(target, 0) or 0)
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    # Cycles are valid BPMN structures. Collapse-free fallback keeps them
    # deterministic without pretending this lightweight layout is graph optimal.
    fallback = max(ranks.values(), default=-1) + 1
    for key in sorted(node_keys - visited, key=lambda value: (explicit.get(value, 10_000) or 10_000, value)):
        ranks[key] = explicit.get(key, fallback) or fallback
        fallback = max(fallback, ranks[key] + 1)
    return ranks


def _lane_metrics(
    document: BpmnProcessDocument,
    participant_key: str,
    ranks: dict[str, int],
    dimensions: dict[str, tuple[float, float]],
    *,
    owner_subprocess_key: str | None = None,
) -> tuple[dict[str, float], float]:
    direct_heights: dict[str, float] = {}
    participant_nodes = [node for node in document.nodes if node.key in ranks]
    _offsets, occupied_width = _rank_offsets(participant_nodes, ranks, dimensions)
    required_width = max(680.0, _content_left(document) + occupied_width + 50.0)
    for lane in sorted(
        (
            lane for lane in document.lanes
            if _lane_participant(document, lane.key) == participant_key
            and _lane_owner_subprocess(document, lane.key) == owner_subprocess_key
        ),
        key=lambda item: (item.order, item.key),
    ):
        per_rank: dict[int, float] = defaultdict(float)
        for node in document.nodes:
            if node.lane_key != lane.key:
                continue
            if node.parent_subprocess_key != owner_subprocess_key or node.node_type == "bpmnBoundaryEvent":
                continue
            _, height = dimensions[node.key]
            rank = ranks.get(node.key, node.rank or 0)
            per_rank[rank] += height + ROW_GAP
        content_height = max(per_rank.values(), default=0.0)
        direct_heights[lane.key] = max(LANE_MIN_HEIGHT, CONTENT_TOP + content_height + 4.0)
    lanes = {lane.key: lane for lane in document.lanes}
    children: dict[str, list[str]] = defaultdict(list)
    for lane in lanes.values():
        if lane.parent_lane_key:
            children[lane.parent_lane_key].append(lane.key)
    lane_heights: dict[str, float] = {}

    def subtree_height(key: str, active: set[str]) -> float:
        if key in lane_heights:
            return lane_heights[key]
        if key in active:
            return direct_heights.get(key, LANE_MIN_HEIGHT)
        child_keys = sorted(children.get(key, []), key=lambda child: (lanes[child].order, child))
        lane_heights[key] = direct_heights.get(key, LANE_MIN_HEIGHT) + sum(
            subtree_height(child, {*active, key}) + LANE_GAP for child in child_keys
        )
        return lane_heights[key]

    for lane in lanes.values():
        if (
            _lane_participant(document, lane.key) == participant_key
            and _lane_owner_subprocess(document, lane.key) == owner_subprocess_key
        ):
            subtree_height(lane.key, set())
    return lane_heights, required_width


def _rank_offsets(
    nodes: list,
    ranks: dict[str, int],
    dimensions: dict[str, tuple[float, float]],
) -> tuple[dict[int, float], float]:
    widths: dict[int, float] = defaultdict(float)
    for node in nodes:
        rank = ranks.get(node.key, node.rank or 0)
        widths[rank] = max(widths[rank], dimensions[node.key][0])
    offsets: dict[int, float] = {}
    cursor = 0.0
    for rank in sorted(widths):
        offsets[rank] = cursor
        cursor += widths[rank] + COLUMN_GAP
    return offsets, max(0.0, cursor - COLUMN_GAP)


def _vertical_rank_offsets(
    nodes: list,
    ranks: dict[str, int],
    dimensions: dict[str, tuple[float, float]],
    *,
    gap: float = ROW_GAP,
) -> tuple[dict[str, float], float]:
    """Stack mixed-height peers using deterministic cumulative offsets."""

    by_rank: dict[int, list] = defaultdict(list)
    for node in nodes:
        by_rank[ranks.get(node.key, node.rank or 0)].append(node)
    offsets: dict[str, float] = {}
    occupied_height = 0.0
    for rank, ranked_nodes in sorted(by_rank.items()):
        cursor = 0.0
        for node in sorted(ranked_nodes, key=lambda item: item.key):
            offsets[node.key] = cursor
            cursor += dimensions[node.key][1] + gap
        occupied_height = max(occupied_height, max(0.0, cursor - gap))
    return offsets, occupied_height


def _document_dimensions(document: BpmnProcessDocument) -> dict[str, tuple[float, float]]:
    nodes = {node.key: node for node in document.nodes}
    memo: dict[str, tuple[float, float]] = {}

    def dimensions(key: str, active: set[str]) -> tuple[float, float]:
        if key in memo:
            return memo[key]
        node = nodes[key]
        if node.node_type != "bpmnSubProcess" or key in active:
            value = node_size(node.node_type)
            memo[key] = value
            return value
        children = [
            child for child in document.nodes
            if child.parent_subprocess_key == key and child.node_type != "bpmnBoundaryEvent"
        ]
        if not children:
            memo[key] = node_size(node.node_type)
            return memo[key]
        ranks = _ranks(document, _participant(document, key), key)
        rank_widths: dict[int, float] = defaultdict(float)
        rank_heights: dict[int, float] = defaultdict(float)
        for child in children:
            width, height = dimensions(child.key, {*active, key})
            rank = ranks.get(child.key, child.rank or 0)
            rank_widths[rank] = max(rank_widths[rank], width)
            rank_heights[rank] += height + 20.0
        width = max(
            520.0,
            _content_left(document) + 60.0 + sum(rank_widths.values()) + COLUMN_GAP * max(0, len(rank_widths) - 1),
        )
        height = max(300.0, 100.0 + max(rank_heights.values(), default=0.0))
        owned_lanes = [
            lane for lane in document.lanes
            if _lane_owner_subprocess(document, lane.key) == key
        ]
        top_owned_lanes = [lane for lane in owned_lanes if lane.parent_lane_key is None]
        if top_owned_lanes:
            # Size the expanded activity from the same recursive lane metrics
            # used by placement.  A count-based estimate can be smaller than a
            # content-heavy lane and let its DI shape protrude below the owner.
            participant_key = _participant(document, key)
            owned_ranks = _ranks(document, participant_key, key)
            lane_heights, lane_width = _lane_metrics(
                document,
                participant_key,
                owned_ranks,
                memo,
                owner_subprocess_key=key,
            )
            height = max(
                height,
                58.0
                + sum(lane_heights.get(lane.key, LANE_MIN_HEIGHT) + LANE_GAP for lane in top_owned_lanes)
                + LANE_INSET_X,
            )
            width = max(width, lane_width + LANE_INSET_X * 2)
        memo[key] = (min(width, 20_000.0), min(height, 20_000.0))
        return memo[key]

    for key in nodes:
        dimensions(key, set())
    return memo


def layout_document(document: BpmnProcessDocument) -> BpmnLayoutResult:
    """Produce deterministic structural geometry and persisted elbow routes."""

    if document.diagram is not None:
        persisted = layout_from_diagram(document, document.diagram)
        if persisted is not None:
            return persisted

    process = document.process
    content_left = _content_left(document)
    dimensions = _document_dimensions(document)
    pool_order = sorted(document.pools, key=lambda item: (item.order, item.key))
    participant_keys = [process.key, *[pool.key for pool in pool_order]]
    ranks_by_participant = {key: _ranks(document, key) for key in participant_keys}
    rank_offsets_by_participant = {
        key: _rank_offsets(
            [node for node in document.nodes if node.key in ranks_by_participant[key]],
            ranks_by_participant[key],
            dimensions,
        )[0]
        for key in participant_keys
    }
    metrics = {
        key: _lane_metrics(document, key, ranks_by_participant[key], dimensions)
        for key in participant_keys
    }
    unlaned_nodes_by_participant = {
        key: [
            node
            for node in document.nodes
            if _participant(document, node.key) == key
            and node.parent_subprocess_key is None
            and node.lane_key is None
            and node.node_type != "bpmnBoundaryEvent"
        ]
        for key in participant_keys
    }
    unlaned_offsets_and_heights = {
        key: _vertical_rank_offsets(
            unlaned_nodes_by_participant[key],
            ranks_by_participant[key],
            dimensions,
        )
        for key in participant_keys
    }
    participant_width = max(
        process.minimum_width - LANE_INSET_X * 2,
        *[width for _, width in metrics.values()],
    )
    process_width = max(process.minimum_width, participant_width + LANE_INSET_X * 2)

    node_geometry: dict[str, BpmnNodeGeometry] = {}
    primary_y = process.y + PROCESS_HEADER_HEIGHT
    cursor_y = primary_y + PROCESS_HEADER_HEIGHT
    root_lanes = sorted(
        (
            lane for lane in document.lanes
            if lane.parent_lane_key is None
            and lane.owner_subprocess_key is None
            and _lane_participant(document, lane.key) == process.key
        ),
        key=lambda item: (item.order, item.key),
    )
    root_lane_heights = metrics[process.key][0]
    lane_positions: dict[str, tuple[float, float, float, float, str]] = {}
    children_by_lane: dict[str, list] = defaultdict(list)
    for lane in document.lanes:
        if lane.parent_lane_key:
            children_by_lane[lane.parent_lane_key].append(lane)

    def place_lane_tree(lane, *, x: float, y: float, width: float, parent_key: str, heights: dict[str, float]) -> None:
        height = heights.get(lane.key, LANE_MIN_HEIGHT)
        lane_positions[lane.key] = (x, y, width, height, parent_key)
        ordered_children = sorted(children_by_lane.get(lane.key, []), key=lambda item: (item.order, item.key))
        child_total = sum(heights.get(child.key, LANE_MIN_HEIGHT) + LANE_GAP for child in ordered_children)
        child_y = y + max(LANE_MIN_HEIGHT, height - child_total)
        for child in ordered_children:
            place_lane_tree(
                child,
                x=x + LANE_INSET_X,
                y=child_y,
                width=max(160.0, width - LANE_INSET_X * 2),
                parent_key=lane.key,
                heights=heights,
            )
            child_y += heights.get(child.key, LANE_MIN_HEIGHT) + LANE_GAP

    for lane in root_lanes:
        place_lane_tree(
            lane,
            x=process.x + LANE_INSET_X,
            y=cursor_y,
            width=process_width - LANE_INSET_X * 2,
            parent_key=process.key,
            heights=root_lane_heights,
        )
        cursor_y += root_lane_heights.get(lane.key, LANE_MIN_HEIGHT) + LANE_GAP

    primary_lane_band_height = (
        cursor_y - (primary_y + PROCESS_HEADER_HEIGHT)
        if root_lanes
        else 0.0
    )
    primary_unlaned_height = unlaned_offsets_and_heights[process.key][1]
    primary_height = max(
        POOL_MIN_HEIGHT,
        PROCESS_HEADER_HEIGHT
        + primary_lane_band_height
        + (primary_unlaned_height + ROW_GAP if primary_unlaned_height else 0.0),
    )
    unlaned_origin_y_by_participant = {
        process.key: primary_y + PROCESS_HEADER_HEIGHT + primary_lane_band_height,
    }
    primary_participant_geometry = BpmnNodeGeometry(
        process.key,
        process.x + LANE_INSET_X,
        primary_y,
        process_width - LANE_INSET_X * 2,
        primary_height,
        process.key,
        None,
        process.key,
    )
    cursor_y = primary_y + primary_height + PARTICIPANT_GAP

    pool_geometry: dict[str, tuple[float, float, float, float]] = {}
    for pool in pool_order:
        pool_y = cursor_y
        pool_lanes = sorted(
            (
                lane for lane in document.lanes
                if lane.parent_lane_key is None
                and lane.owner_subprocess_key is None
                and _lane_participant(document, lane.key) == pool.key
            ),
            key=lambda item: (item.order, item.key),
        )
        lane_heights = metrics[pool.key][0]
        pool_lane_band_height = sum(
            lane_heights.get(lane.key, LANE_MIN_HEIGHT) + LANE_GAP
            for lane in pool_lanes
        )
        pool_unlaned_height = unlaned_offsets_and_heights[pool.key][1]
        pool_height = max(
            POOL_MIN_HEIGHT,
            PROCESS_HEADER_HEIGHT
            + pool_lane_band_height
            + (pool_unlaned_height + ROW_GAP if pool_unlaned_height else 0.0),
        )
        pool_geometry[pool.key] = (
            process.x + LANE_INSET_X,
            pool_y,
            process_width - LANE_INSET_X * 2,
            pool_height,
        )
        lane_y = pool_y + PROCESS_HEADER_HEIGHT
        for lane in pool_lanes:
            place_lane_tree(
                lane,
                x=process.x + LANE_INSET_X * 2,
                y=lane_y,
                width=process_width - LANE_INSET_X * 4,
                parent_key=pool.key,
                heights=lane_heights,
            )
            lane_y += lane_heights.get(lane.key, LANE_MIN_HEIGHT) + LANE_GAP
        unlaned_origin_y_by_participant[pool.key] = (
            pool_y + PROCESS_HEADER_HEIGHT + pool_lane_band_height
        )
        cursor_y = pool_y + pool_height + PARTICIPANT_GAP

    conversation_rows = (len(document.conversations) + 3) // 4
    conversation_height = conversation_rows * 130.0 if conversation_rows else 0.0
    process_height = max(process.minimum_height, cursor_y - process.y + LANE_GAP + conversation_height)
    node_geometry[process.key] = BpmnNodeGeometry(
        key=process.key,
        x=process.x,
        y=process.y,
        width=process_width,
        height=process_height,
        parent_key=None,
        lane_key=None,
        pool_key=None,
    )
    for pool in pool_order:
        x, y, width, height = pool_geometry[pool.key]
        node_geometry[pool.key] = BpmnNodeGeometry(pool.key, x, y, width, height, process.key, None, pool.key)
    participant_geometry = {
        process.key: primary_participant_geometry,
        **{pool.key: node_geometry[pool.key] for pool in document.pools},
    }
    for lane in document.lanes:
        if lane.key not in lane_positions:
            continue
        x, y, width, height, parent = lane_positions[lane.key]
        participant = _lane_participant(document, lane.key)
        node_geometry[lane.key] = BpmnNodeGeometry(
            lane.key, x, y, width, height, parent, lane.key,
            None if participant == process.key else participant,
        )

    nodes_by_lane: dict[str, list] = defaultdict(list)
    for node in document.nodes:
        if node.lane_key and not node.parent_subprocess_key and node.node_type != "bpmnBoundaryEvent":
            nodes_by_lane[node.lane_key].append(node)
    for lane_key, lane_nodes in nodes_by_lane.items():
        lane = node_geometry[lane_key]
        participant_key = _lane_participant(document, lane_key)
        ranks = ranks_by_participant[participant_key]
        rank_offsets = rank_offsets_by_participant[participant_key]
        by_rank: dict[int, list] = defaultdict(list)
        for node in lane_nodes:
            by_rank[ranks.get(node.key, node.rank or 0)].append(node)
        for rank, ranked_nodes in sorted(by_rank.items()):
            y = lane.y + CONTENT_TOP
            for node in sorted(ranked_nodes, key=lambda item: item.key):
                width, height = dimensions[node.key]
                node_geometry[node.key] = BpmnNodeGeometry(
                    node.key,
                    lane.x + content_left + rank_offsets.get(rank, 0.0),
                    y,
                    width,
                    height,
                    lane_key,
                    lane_key,
                    None if participant_key == process.key else participant_key,
                )
                y += height + ROW_GAP

    # Inference-disabled documents without lanes remain representable, but are
    # surfaced by validation. Keep them inside their declared participant.
    for node in document.nodes:
        if node.key in node_geometry or node.parent_subprocess_key or node.node_type == "bpmnBoundaryEvent":
            continue
        parent_key = node.pool_key or process.key
        participant_key = node.pool_key or process.key
        parent = participant_geometry[participant_key] if participant_key == process.key else node_geometry[parent_key]
        rank = ranks_by_participant[participant_key].get(node.key, node.rank or 0)
        width, height = dimensions[node.key]
        node_geometry[node.key] = BpmnNodeGeometry(
            node.key,
            parent.x + content_left + rank_offsets_by_participant[participant_key].get(rank, 0.0),
            unlaned_origin_y_by_participant[participant_key]
            + unlaned_offsets_and_heights[participant_key][0].get(node.key, 0.0),
            width,
            height,
            parent_key,
            None,
            node.pool_key,
        )

    # Expanded subprocesses recursively own their internal flow nodes. Parents
    # are laid out before children and their dimensions are computed bottom-up.
    subprocess_depth: dict[str, int] = {}
    subprocesses = {node.key: node for node in document.nodes if node.node_type == "bpmnSubProcess"}
    for key, subprocess in subprocesses.items():
        depth = 0
        cursor = subprocess
        seen: set[str] = set()
        while cursor.parent_subprocess_key and cursor.parent_subprocess_key in subprocesses and cursor.key not in seen:
            seen.add(cursor.key)
            depth += 1
            cursor = subprocesses[cursor.parent_subprocess_key]
        subprocess_depth[key] = depth
    for subprocess in sorted(
        subprocesses.values(),
        key=lambda item: (subprocess_depth[item.key], item.key),
    ):
        parent = node_geometry.get(subprocess.key)
        if not parent:
            continue
        children = [node for node in document.nodes if node.parent_subprocess_key == subprocess.key and node.node_type != "bpmnBoundaryEvent"]
        ranks = _ranks(document, _participant(document, subprocess.key), subprocess.key)
        rank_offsets, _occupied = _rank_offsets(children, ranks, dimensions)
        owned_top_lanes = sorted(
            (
                lane for lane in document.lanes
                if lane.owner_subprocess_key == subprocess.key and lane.parent_lane_key is None
            ),
            key=lambda item: (item.order, item.key),
        )
        participant_key = _participant(document, subprocess.key)
        lane_heights = _lane_metrics(
            document,
            participant_key,
            ranks,
            dimensions,
            owner_subprocess_key=subprocess.key,
        )[0]
        lane_y = parent.y + 58.0
        for lane in owned_top_lanes:
            place_lane_tree(
                lane,
                x=parent.x + LANE_INSET_X,
                y=lane_y,
                width=max(180.0, parent.width - LANE_INSET_X * 2),
                parent_key=subprocess.key,
                heights=lane_heights,
            )
            lane_y += lane_heights.get(lane.key, LANE_MIN_HEIGHT) + LANE_GAP
        owned_lane_keys = {
            lane.key for lane in document.lanes
            if _lane_owner_subprocess(document, lane.key) == subprocess.key
        }
        for lane in _ordered_lane_specs(document, owned_lane_keys):
            x, y, width, height, lane_parent = lane_positions[lane.key]
            node_geometry[lane.key] = BpmnNodeGeometry(
                lane.key, x, y, width, height, lane_parent, lane.key,
                None if participant_key == process.key else participant_key,
            )

        children_by_lane_key: dict[str, list] = defaultdict(list)
        unlaned_children: list = []
        for child in children:
            if child.lane_key in owned_lane_keys:
                children_by_lane_key[child.lane_key].append(child)
            else:
                unlaned_children.append(child)
        for lane_key, lane_children in sorted(children_by_lane_key.items()):
            lane_geometry = node_geometry[lane_key]
            by_rank: dict[int, list] = defaultdict(list)
            for child in lane_children:
                by_rank[ranks.get(child.key, child.rank or 0)].append(child)
            for rank, ranked_nodes in sorted(by_rank.items()):
                y = lane_geometry.y + CONTENT_TOP
                for child in sorted(ranked_nodes, key=lambda item: item.key):
                    width, height = dimensions[child.key]
                    node_geometry[child.key] = BpmnNodeGeometry(
                        child.key,
                        lane_geometry.x + content_left + rank_offsets.get(rank, 0.0),
                        y,
                        width,
                        height,
                        lane_key,
                        lane_key,
                        child.pool_key,
                    )
                    y += height + 20.0

        by_rank: dict[int, list] = defaultdict(list)
        for child in unlaned_children:
            by_rank[ranks.get(child.key, child.rank or 0)].append(child)
        for rank, ranked_nodes in sorted(by_rank.items()):
            y = parent.y + 70.0
            for child in sorted(ranked_nodes, key=lambda item: item.key):
                width, height = dimensions[child.key]
                node_geometry[child.key] = BpmnNodeGeometry(
                    child.key,
                    parent.x + 30.0 + rank_offsets.get(rank, 0.0),
                    y,
                    width,
                    height,
                    subprocess.key,
                    child.lane_key,
                    child.pool_key,
                )
                y += height + 20.0

    # Boundary events are attached geometrically to the activity border and
    # remain children of that activity in the Costruct canvas hierarchy.
    for boundary in sorted(
        (node for node in document.nodes if node.node_type == "bpmnBoundaryEvent"),
        key=lambda item: item.key,
    ):
        attached = node_geometry.get(boundary.attached_to_key or "")
        if not attached:
            continue
        width, height = node_size(boundary.node_type)
        node_geometry[boundary.key] = BpmnNodeGeometry(
            boundary.key,
            attached.x + attached.width - width / 2,
            attached.y + attached.height - height / 2,
            width,
            height,
            boundary.attached_to_key,
            boundary.lane_key,
            boundary.pool_key,
        )

    conversation_y = cursor_y + LANE_GAP
    for index, conversation in enumerate(sorted(document.conversations, key=lambda item: item.key)):
        width, height = node_size("bpmnConversation")
        column = index % 4
        row = index // 4
        node_geometry[conversation.key] = BpmnNodeGeometry(
            conversation.key,
            process.x + LANE_INSET_X + column * 190.0,
            conversation_y + row * 130.0,
            width,
            height,
            process.key,
            None,
            None,
        )

    route_obstacles = {
        key: geometry
        for key, geometry in node_geometry.items()
        if key in {node.key for node in document.nodes} | {conversation.key for conversation in document.conversations}
    }
    endpoint_geometry = {**node_geometry, **participant_geometry}
    route_obstacles.update(participant_geometry)
    flow_geometry: dict[str, BpmnFlowGeometry] = {}
    prior_routes: list[tuple[BpmnFlowSpec, list[tuple[float, float]]]] = []
    flow_priority = {
        "sequence": 0,
        "message": 1,
        "data_input": 2,
        "data_output": 2,
        "association": 3,
    }

    def route_span(flow: BpmnFlowSpec) -> float:
        source = endpoint_geometry.get(flow.source_key)
        target = endpoint_geometry.get(flow.target_key)
        if source is None or target is None:
            return float("inf")
        return abs(
            (target.x + target.width / 2) - (source.x + source.width / 2)
        ) + abs(
            (target.y + target.height / 2) - (source.y + source.height / 2)
        )

    # Reserve the direct local corridors before routing long fan-in and
    # exception paths.  Alphabetical flow keys are author-controlled and used
    # to let distant branches claim the centre of an otherwise simple graph,
    # leaving the bounded router no crossing-free path for the main spine.
    for flow in sorted(
        document.flows,
        key=lambda item: (flow_priority[item.flow_kind], route_span(item), item.key),
    ):
        if flow.source_key not in endpoint_geometry or flow.target_key not in endpoint_geometry:
            continue
        route = _route_flow(
            flow,
            endpoint_geometry[flow.source_key],
            endpoint_geometry[flow.target_key],
            document,
            route_obstacles,
            prior_routes,
        )
        flow_geometry[flow.key] = route
        prior_routes.append((flow, [
            _port_point(endpoint_geometry[flow.source_key], route.source_port, route.source_offset),
            *((point.x, point.y) for point in route.waypoints),
            _port_point(endpoint_geometry[flow.target_key], route.target_port, route.target_offset),
        ]))
    conversation_link_geometry: dict[str, BpmnFlowGeometry] = {}
    for link in sorted(document.conversation_links, key=lambda item: item.key):
        if link.participant_key not in participant_geometry or link.conversation_key not in node_geometry:
            continue
        routed_spec = BpmnFlowSpec(
            key=link.key,
            source_key=link.participant_key,
            target_key=link.conversation_key,
            flow_kind="association",
        )
        route = _route_flow(
            routed_spec,
            participant_geometry[link.participant_key],
            node_geometry[link.conversation_key],
            document,
            route_obstacles,
            prior_routes,
        )
        conversation_link_geometry[link.key] = route
        prior_routes.append((routed_spec, [
            _port_point(participant_geometry[link.participant_key], route.source_port, route.source_offset),
            *((point.x, point.y) for point in route.waypoints),
            _port_point(node_geometry[link.conversation_key], route.target_port, route.target_offset),
        ]))
    return BpmnLayoutResult(node_geometry, flow_geometry, conversation_link_geometry, participant_geometry)


def _route_flow(
    flow: BpmnFlowSpec,
    source: BpmnNodeGeometry,
    target: BpmnNodeGeometry,
    document: BpmnProcessDocument,
    obstacles: dict[str, BpmnNodeGeometry],
    prior_routes: list[tuple[BpmnFlowSpec, list[tuple[float, float]]]],
) -> BpmnFlowGeometry:
    source_participant = _endpoint_participant(document, flow.source_key)
    target_participant = _endpoint_participant(document, flow.target_key)
    source_centre = (source.x + source.width / 2, source.y + source.height / 2)
    target_centre = (target.x + target.width / 2, target.y + target.height / 2)
    if flow.source_port and flow.target_port and _compatible_ports(flow.source_port, flow.target_port):
        source_port, target_port = flow.source_port, flow.target_port
    elif source_participant != target_participant and abs(target_centre[1] - source_centre[1]) >= abs(target_centre[0] - source_centre[0]):
        source_port, target_port = ("bottom", "top") if target_centre[1] >= source_centre[1] else ("top", "bottom")
    else:
        source_port, target_port = ("right", "left") if target_centre[0] >= source_centre[0] else ("left", "right")
    start = _port_point(source, source_port, flow.source_offset)
    end = _port_point(target, target_port, flow.target_offset)
    if flow.waypoints:
        points = [start, *((point.x, point.y) for point in flow.waypoints), end]
    else:
        route_obstacles = [
            geometry
            for key, geometry in sorted(obstacles.items())
            if key not in {flow.source_key, flow.target_key}
            and not _is_endpoint_ancestor(geometry, source, target, obstacles)
        ]
        points = _obstacle_aware_route(
            start,
            end,
            horizontal_first=source_port in {"left", "right"},
            obstacles=route_obstacles,
            flow=flow,
            prior_routes=prior_routes,
        )
    points = _collapse_route(points)
    if len(points) == 2:
        start_point, end_point = points
        if isclose(start_point[1], end_point[1], abs_tol=0.001):
            doglegs = [
                [start_point, (start_point[0], start_point[1] + offset), (end_point[0], end_point[1] + offset), end_point]
                for offset in (-ROUTE_CLEARANCE, ROUTE_CLEARANCE)
            ]
        else:
            doglegs = [
                [start_point, (start_point[0] + offset, start_point[1]), (end_point[0] + offset, end_point[1]), end_point]
                for offset in (-ROUTE_CLEARANCE, ROUTE_CLEARANCE)
            ]
        clear_doglegs = [
            candidate for candidate in doglegs if _route_is_clear(candidate, route_obstacles)
        ]
        if clear_doglegs:
            points = min(
                clear_doglegs,
                key=lambda candidate: (
                    _route_conflict_count(candidate, flow, prior_routes),
                    _route_score(candidate),
                ),
            )
    waypoints = tuple(BpmnPoint(x=x, y=y) for x, y in points[1:-1])
    return BpmnFlowGeometry(
        flow.key,
        source_port,
        target_port,
        waypoints,
        source_offset=flow.source_offset,
        target_offset=flow.target_offset,
    )


def _route_between(key: str, source: BpmnNodeGeometry, target: BpmnNodeGeometry) -> BpmnFlowGeometry:
    source_centre = (source.x + source.width / 2, source.y + source.height / 2)
    target_centre = (target.x + target.width / 2, target.y + target.height / 2)
    if abs(target_centre[1] - source_centre[1]) >= abs(target_centre[0] - source_centre[0]):
        source_port, target_port = (("bottom", "top") if target_centre[1] >= source_centre[1] else ("top", "bottom"))
    else:
        source_port, target_port = (("right", "left") if target_centre[0] >= source_centre[0] else ("left", "right"))
    start = _port_point(source, source_port)
    end = _port_point(target, target_port)
    if source_port in {"left", "right"}:
        middle = (start[0] + end[0]) / 2
        points = [start, (middle, start[1]), (middle, end[1]), end]
    else:
        middle = (start[1] + end[1]) / 2
        points = [start, (start[0], middle), (end[0], middle), end]
    points = _collapse_route(points)
    waypoints = tuple(BpmnPoint(x=x, y=y) for x, y in points[1:-1])
    return BpmnFlowGeometry(key, source_port, target_port, waypoints)


def _is_endpoint_ancestor(
    candidate: BpmnNodeGeometry,
    source: BpmnNodeGeometry,
    target: BpmnNodeGeometry,
    geometries: dict[str, BpmnNodeGeometry],
) -> bool:
    """Container activities are routing regions, not obstacles for their children."""

    ancestor_keys: set[str] = set()
    for endpoint in (source, target):
        parent_key = endpoint.parent_key
        visited: set[str] = set()
        while parent_key and parent_key not in visited:
            visited.add(parent_key)
            ancestor_keys.add(parent_key)
            parent = geometries.get(parent_key)
            parent_key = parent.parent_key if parent else None
    def contains(container: BpmnNodeGeometry, child: BpmnNodeGeometry) -> bool:
        return (
            child.x >= container.x
            and child.y >= container.y
            and child.x + child.width <= container.x + container.width
            and child.y + child.height <= container.y + container.height
        )

    return candidate.key in ancestor_keys or contains(candidate, source) or contains(candidate, target)


def _expanded_bounds(node: BpmnNodeGeometry) -> tuple[float, float, float, float]:
    return (
        node.x - ROUTE_CLEARANCE,
        node.y - ROUTE_CLEARANCE,
        node.x + node.width + ROUTE_CLEARANCE,
        node.y + node.height + ROUTE_CLEARANCE,
    )


def _segment_hits_bounds(
    first: tuple[float, float],
    second: tuple[float, float],
    bounds: tuple[float, float, float, float],
) -> bool:
    """Return true when an orthogonal segment enters a rectangle's interior.

    Travelling exactly along the clearance boundary is allowed. This makes the
    deterministic detour coordinates usable without introducing tiny epsilon
    offsets that are hard to persist and compare.
    """

    left, top, right, bottom = bounds
    if isclose(first[1], second[1], abs_tol=0.001):
        y = first[1]
        low, high = sorted((first[0], second[0]))
        return top < y < bottom and max(low, left) < min(high, right)
    if isclose(first[0], second[0], abs_tol=0.001):
        x = first[0]
        low, high = sorted((first[1], second[1]))
        return left < x < right and max(low, top) < min(high, bottom)
    return True


def _route_is_clear(
    points: list[tuple[float, float]],
    obstacles: list[BpmnNodeGeometry],
) -> bool:
    return all(
        not _segment_hits_bounds(first, second, _expanded_bounds(obstacle))
        for first, second in zip(points, points[1:], strict=False)
        for obstacle in obstacles
    )


def _collapse_route(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Remove duplicate and collinear points without changing the route."""

    collapsed: list[tuple[float, float]] = []
    for point in points:
        if collapsed and isclose(collapsed[-1][0], point[0], abs_tol=0.001) and isclose(
            collapsed[-1][1], point[1], abs_tol=0.001
        ):
            continue
        collapsed.append(point)
        while len(collapsed) >= 3:
            first, middle, last = collapsed[-3:]
            if (
                isclose(first[0], middle[0], abs_tol=0.001)
                and isclose(middle[0], last[0], abs_tol=0.001)
            ) or (
                isclose(first[1], middle[1], abs_tol=0.001)
                and isclose(middle[1], last[1], abs_tol=0.001)
            ):
                collapsed.pop(-2)
            else:
                break
    return collapsed


def _route_score(points: list[tuple[float, float]]) -> tuple[float, int, tuple[tuple[float, float], ...]]:
    distance = sum(
        abs(second[0] - first[0]) + abs(second[1] - first[1])
        for first, second in zip(points, points[1:], strict=False)
    )
    bends = max(0, len(points) - 2)
    return distance + bends * ROUTE_BEND_PENALTY, bends, tuple(points)


def _segment_conflict(
    first_start: tuple[float, float],
    first_end: tuple[float, float],
    second_start: tuple[float, float],
    second_end: tuple[float, float],
) -> tuple[str, tuple[float, float], float] | None:
    tolerance = 0.001
    first_horizontal = isclose(first_start[1], first_end[1], abs_tol=tolerance)
    second_horizontal = isclose(second_start[1], second_end[1], abs_tol=tolerance)
    if first_horizontal and second_horizontal:
        if not isclose(first_start[1], second_start[1], abs_tol=tolerance):
            return None
        low = max(min(first_start[0], first_end[0]), min(second_start[0], second_end[0]))
        high = min(max(first_start[0], first_end[0]), max(second_start[0], second_end[0]))
        return ("overlap", ((low + high) / 2, first_start[1]), high - low) if high - low > tolerance else None
    if not first_horizontal and not second_horizontal:
        if not isclose(first_start[0], second_start[0], abs_tol=tolerance):
            return None
        low = max(min(first_start[1], first_end[1]), min(second_start[1], second_end[1]))
        high = min(max(first_start[1], first_end[1]), max(second_start[1], second_end[1]))
        return ("overlap", (first_start[0], (low + high) / 2), high - low) if high - low > tolerance else None
    horizontal_start, horizontal_end = (
        (first_start, first_end) if first_horizontal else (second_start, second_end)
    )
    vertical_start, vertical_end = (
        (second_start, second_end) if first_horizontal else (first_start, first_end)
    )
    point = (vertical_start[0], horizontal_start[1])
    if (
        min(horizontal_start[0], horizontal_end[0]) - tolerance <= point[0] <= max(horizontal_start[0], horizontal_end[0]) + tolerance
        and min(vertical_start[1], vertical_end[1]) - tolerance <= point[1] <= max(vertical_start[1], vertical_end[1]) + tolerance
    ):
        return "crossing", point, 0.0
    return None


def _route_conflict_count(
    points: list[tuple[float, float]],
    flow: BpmnFlowSpec,
    prior_routes: list[tuple[BpmnFlowSpec, list[tuple[float, float]]]],
) -> int:
    conflicts = 0
    for previous, previous_points in prior_routes:
        shared_keys = {flow.source_key, flow.target_key} & {previous.source_key, previous.target_key}
        shared_points = {
            points[0] if flow.source_key == key else points[-1]
            for key in shared_keys
        }
        for first_start, first_end in zip(points, points[1:], strict=False):
            for second_start, second_end in zip(previous_points, previous_points[1:], strict=False):
                relation = _segment_conflict(first_start, first_end, second_start, second_end)
                if relation is None:
                    continue
                kind, point, length = relation
                at_shared = any(
                    isclose(point[0], shared[0], abs_tol=0.001)
                    and isclose(point[1], shared[1], abs_tol=0.001)
                    for shared in shared_points
                )
                if kind == "crossing" and at_shared:
                    continue
                if kind == "overlap" and shared_keys and length <= ROUTE_SHARED_ENDPOINT_STUB:
                    continue
                conflicts += 4 if kind == "overlap" else 1
    return conflicts


def _grid_route(
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    x_candidates: set[float],
    y_candidates: set[float],
    obstacles: list[BpmnNodeGeometry],
    flow: BpmnFlowSpec,
    prior_routes: list[tuple[BpmnFlowSpec, list[tuple[float, float]]]],
) -> list[tuple[float, float]] | None:
    """Find a bounded rectilinear path when simple elbow families conflict."""

    xs = sorted({*x_candidates, start[0], end[0]})
    ys = sorted({*y_candidates, start[1], end[1]})
    if not xs or not ys:
        return None
    xs = sorted({*xs, xs[0] - ROUTE_CLEARANCE * 2, xs[-1] + ROUTE_CLEARANCE * 2})
    ys = sorted({*ys, ys[0] - ROUTE_CLEARANCE * 2, ys[-1] + ROUTE_CLEARANCE * 2})

    def point_clear(point: tuple[float, float]) -> bool:
        return all(
            not (
                left < point[0] < right and top < point[1] < bottom
            )
            for left, top, right, bottom in (_expanded_bounds(item) for item in obstacles)
        )

    points = {(x, y) for x in xs for y in ys if point_clear((x, y))}
    points.update((start, end))
    x_index = {value: index for index, value in enumerate(xs)}
    y_index = {value: index for index, value in enumerate(ys)}

    def neighbors(point: tuple[float, float]):
        x, y = point
        candidates: list[tuple[tuple[float, float], str]] = []
        xi = x_index[x]
        yi = y_index[y]
        for next_index in (xi - 1, xi + 1):
            if 0 <= next_index < len(xs):
                candidate = (xs[next_index], y)
                if candidate in points and _route_is_clear([point, candidate], obstacles):
                    candidates.append((candidate, "h"))
        for next_index in (yi - 1, yi + 1):
            if 0 <= next_index < len(ys):
                candidate = (x, ys[next_index])
                if candidate in points and _route_is_clear([point, candidate], obstacles):
                    candidates.append((candidate, "v"))
        return sorted(candidates)

    start_state = (start, "")
    best: dict[tuple[tuple[float, float], str], tuple[int, float, int]] = {
        start_state: (0, 0.0, 0),
    }
    predecessor: dict[
        tuple[tuple[float, float], str], tuple[tuple[float, float], str]
    ] = {}
    queue: list[tuple[int, float, int, float, float, str]] = [(0, 0.0, 0, start[0], start[1], "")]
    final_state: tuple[tuple[float, float], str] | None = None
    while queue:
        conflicts, score, bends, x, y, direction = heapq.heappop(queue)
        state = ((x, y), direction)
        if best.get(state) != (conflicts, score, bends):
            continue
        if state[0] == end:
            final_state = state
            break
        for candidate, next_direction in neighbors(state[0]):
            bend = int(bool(direction) and direction != next_direction)
            segment_conflicts = _route_conflict_count(
                [state[0], candidate], flow, prior_routes,
            )
            distance = abs(candidate[0] - x) + abs(candidate[1] - y)
            cost = (
                conflicts + segment_conflicts,
                score + distance + bend * ROUTE_BEND_PENALTY,
                bends + bend,
            )
            next_state = (candidate, next_direction)
            if cost < best.get(next_state, (10**9, float("inf"), 10**9)):
                best[next_state] = cost
                predecessor[next_state] = state
                heapq.heappush(queue, (*cost, candidate[0], candidate[1], next_direction))
    if final_state is None:
        return None
    route = [final_state[0]]
    cursor = final_state
    while cursor != start_state:
        cursor = predecessor[cursor]
        route.append(cursor[0])
    return _collapse_route(list(reversed(route)))


def _obstacle_aware_route(
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    horizontal_first: bool,
    obstacles: list[BpmnNodeGeometry],
    flow: BpmnFlowSpec,
    prior_routes: list[tuple[BpmnFlowSpec, list[tuple[float, float]]]],
) -> list[tuple[float, float]]:
    """Choose the shortest deterministic clear rectilinear candidate.

    The coordinate candidates are derived from the persisted shape bounds, so
    every detour is stable across workers and remains easy to audit. A second
    five-segment candidate family covers staggered obstacles where one shared
    horizontal or vertical corridor is insufficient.
    """

    x_candidates = {start[0], end[0], (start[0] + end[0]) / 2}
    y_candidates = {start[1], end[1], (start[1] + end[1]) / 2}
    for obstacle in obstacles:
        left, top, right, bottom = _expanded_bounds(obstacle)
        x_candidates.update((left, right))
        y_candidates.update((top, bottom))
    for _previous, route in prior_routes:
        for first, second in zip(route, route[1:], strict=False):
            if isclose(first[0], second[0], abs_tol=0.001):
                x_candidates.update((first[0] - ROUTE_CLEARANCE, first[0] + ROUTE_CLEARANCE))
            if isclose(first[1], second[1], abs_tol=0.001):
                y_candidates.update((first[1] - ROUTE_CLEARANCE, first[1] + ROUTE_CLEARANCE))

    candidates: list[list[tuple[float, float]]] = []
    # Prefer the familiar midpoint elbow when its score ties another route.
    if horizontal_first:
        middle = (start[0] + end[0]) / 2
        candidates.append([start, (middle, start[1]), (middle, end[1]), end])
    else:
        middle = (start[1] + end[1]) / 2
        candidates.append([start, (start[0], middle), (end[0], middle), end])
    candidates.extend([start, (x, start[1]), (x, end[1]), end] for x in sorted(x_candidates))
    candidates.extend([start, (start[0], y), (end[0], y), end] for y in sorted(y_candidates))

    clear = [
        normalized
        for candidate in candidates
        if len(normalized := _collapse_route(candidate)) >= 2
        and _route_is_clear(normalized, obstacles)
    ]
    # Two independent corridors handle an obstacle beside an endpoint plus a
    # second obstacle across the main span. This is intentionally bounded and
    # deterministic rather than an unbounded graph search. Evaluate this family
    # even when a simpler route is shape-clear: it may be the only candidate
    # that avoids an already allocated edge corridor.
    for x in sorted(x_candidates):
        for y in sorted(y_candidates):
            candidates = [
                [start, (x, start[1]), (x, y), (end[0], y), end],
                [start, (start[0], y), (x, y), (x, end[1]), end],
            ]
            for candidate in candidates:
                normalized = _collapse_route(candidate)
                if _route_is_clear(normalized, obstacles):
                    clear.append(normalized)
    if clear:
        best_simple = min(
            clear,
            key=lambda points: (_route_conflict_count(points, flow, prior_routes), _route_score(points)),
        )
        if _route_conflict_count(best_simple, flow, prior_routes):
            grid = _grid_route(
                start,
                end,
                x_candidates=x_candidates,
                y_candidates=y_candidates,
                obstacles=obstacles,
                flow=flow,
                prior_routes=prior_routes,
            )
            if grid is not None:
                clear.append(grid)
        return min(clear, key=lambda points: (_route_conflict_count(points, flow, prior_routes), _route_score(points)))

    # Validation will fail closed if an extreme adversarial arrangement cannot
    # be routed by the bounded candidates; retain a deterministic route so the
    # repair report can identify the intersected shapes.
    middle = (start[0] + end[0]) / 2
    return _collapse_route([start, (middle, start[1]), (middle, end[1]), end])


def _compatible_ports(source: str, target: str) -> bool:
    return (source, target) in {
        ("left", "right"), ("right", "left"), ("top", "bottom"), ("bottom", "top"),
    }


def _port_point(
    node: BpmnNodeGeometry,
    port: str,
    offset: float = 0.5,
) -> tuple[float, float]:
    if port == "left":
        return node.x, node.y + node.height * offset
    if port == "right":
        return node.x + node.width, node.y + node.height * offset
    if port == "top":
        return node.x + node.width * offset, node.y
    return node.x + node.width * offset, node.y + node.height
