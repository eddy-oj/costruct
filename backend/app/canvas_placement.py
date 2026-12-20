from __future__ import annotations

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, TYPE_CHECKING
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Board, CanvasNode, Timeline, TimelinePlacement, TimelineTask

if TYPE_CHECKING:
    from .domain_specialists.common import DomainGraphSpec


CANVAS_PLACEMENT_CLEARANCE = 80.0
CANVAS_PLACEMENT_COORDINATE_LIMIT = 1_000_000.0
CANVAS_PLACEMENT_MAX_CANDIDATES = 4_096
_SPATIAL_CELL_SIZE = 512.0
_MAX_BUCKETS_PER_RECT = 256


class CanvasPlacementPolicy(str, Enum):
    EXACT = "exact"
    AVOID_OVERLAP = "avoid_overlap"


class CanvasPlacementError(ValueError):
    code: str

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CanvasRect:
    x: float
    y: float
    width: float
    height: float

    def __post_init__(self) -> None:
        if not all(math.isfinite(value) for value in (self.x, self.y, self.width, self.height)):
            raise CanvasPlacementError("canvas_placement_geometry_invalid", "Canvas placement geometry must be finite")
        if self.width <= 0 or self.height <= 0:
            raise CanvasPlacementError("canvas_placement_geometry_invalid", "Canvas placement dimensions must be positive")

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def translated(self, dx: float, dy: float) -> "CanvasRect":
        return CanvasRect(self.x + dx, self.y + dy, self.width, self.height)

    def expanded(self, amount: float) -> "CanvasRect":
        return CanvasRect(self.x - amount, self.y - amount, self.width + amount * 2, self.height + amount * 2)

    def overlaps(self, other: "CanvasRect") -> bool:
        return self.x < other.right and self.right > other.x and self.y < other.bottom and self.bottom > other.y

    def as_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class CanvasPlacementResolution:
    policy: CanvasPlacementPolicy
    requested_anchor: tuple[float, float]
    original_bounds: CanvasRect
    resolved_bounds: CanvasRect
    clearance: float

    @property
    def dx(self) -> float:
        return self.resolved_bounds.x - self.original_bounds.x

    @property
    def dy(self) -> float:
        return self.resolved_bounds.y - self.original_bounds.y

    @property
    def moved(self) -> bool:
        return abs(self.dx) > 1e-9 or abs(self.dy) > 1e-9

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy": self.policy.value,
            "requestedAnchor": {"x": self.requested_anchor[0], "y": self.requested_anchor[1]},
            "originalBounds": self.original_bounds.as_dict(),
            "resolvedBounds": self.resolved_bounds.as_dict(),
            "displacement": {"x": self.dx, "y": self.dy},
            "clearance": self.clearance,
            "moved": self.moved,
        }


class _RectIndex:
    def __init__(self, rects: Iterable[CanvasRect]) -> None:
        self.rects = tuple(rects)
        self.buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.global_indexes: list[int] = []
        self.left_order = sorted(range(len(self.rects)), key=lambda index: (self.rects[index].x, index))
        self.lefts = [self.rects[index].x for index in self.left_order]
        for index, rect in enumerate(self.rects):
            cells = self._cells(rect)
            if cells is None:
                self.global_indexes.append(index)
                continue
            for cell in cells:
                self.buckets[cell].append(index)

    @staticmethod
    def _cells(rect: CanvasRect) -> list[tuple[int, int]] | None:
        left = math.floor(rect.x / _SPATIAL_CELL_SIZE)
        right = math.floor(rect.right / _SPATIAL_CELL_SIZE)
        top = math.floor(rect.y / _SPATIAL_CELL_SIZE)
        bottom = math.floor(rect.bottom / _SPATIAL_CELL_SIZE)
        count = (right - left + 1) * (bottom - top + 1)
        if count > _MAX_BUCKETS_PER_RECT:
            return None
        return [(x, y) for x in range(left, right + 1) for y in range(top, bottom + 1)]

    def intersections(self, rect: CanvasRect) -> list[CanvasRect]:
        cells = self._cells(rect)
        if cells is None:
            upper = bisect.bisect_left(self.lefts, rect.right)
            candidates = self.left_order[:upper]
        else:
            candidate_indexes = set(self.global_indexes)
            for cell in cells:
                candidate_indexes.update(self.buckets.get(cell, ()))
            candidates = sorted(candidate_indexes)
        return [self.rects[index] for index in candidates if rect.overlaps(self.rects[index])]


def _within_coordinate_limit(rect: CanvasRect, limit: float) -> bool:
    return (
        -limit <= rect.x <= limit
        and -limit <= rect.y <= limit
        and -limit <= rect.right <= limit
        and -limit <= rect.bottom <= limit
    )


def _camera_focus(board: Board) -> tuple[float, float]:
    camera = board.camera if isinstance(board.camera, dict) else {}

    def finite_number(value: Any) -> float:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
            return float(value)
        return 0.0

    return finite_number(camera.get("focusX")), finite_number(camera.get("focusY"))


def resolve_canvas_placement(
    incoming: CanvasRect,
    obstacles: Iterable[CanvasRect],
    *,
    policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
    requested_anchor: tuple[float, float] | None = None,
    camera_focus: tuple[float, float] = (0.0, 0.0),
    clearance: float = CANVAS_PLACEMENT_CLEARANCE,
    coordinate_limit: float = CANVAS_PLACEMENT_COORDINATE_LIMIT,
    max_candidates: int = CANVAS_PLACEMENT_MAX_CANDIDATES,
) -> CanvasPlacementResolution:
    if clearance < 0 or not math.isfinite(clearance):
        raise CanvasPlacementError("canvas_placement_geometry_invalid", "Canvas placement clearance must be finite and non-negative")
    if requested_anchor is None:
        requested_anchor = (
            float(camera_focus[0]) - incoming.width / 2,
            float(camera_focus[1]) - incoming.height / 2,
        )
    if not all(math.isfinite(value) for value in requested_anchor):
        raise CanvasPlacementError("canvas_placement_anchor_invalid", "Canvas placement anchor must be finite")

    original = incoming
    anchored = CanvasRect(float(requested_anchor[0]), float(requested_anchor[1]), incoming.width, incoming.height)
    if policy == CanvasPlacementPolicy.EXACT:
        return CanvasPlacementResolution(policy, requested_anchor, original, anchored, clearance)

    expanded_obstacles = tuple(rect.expanded(clearance) for rect in obstacles)
    index = _RectIndex(expanded_obstacles)
    if _within_coordinate_limit(anchored, coordinate_limit) and not index.intersections(anchored):
        return CanvasPlacementResolution(policy, requested_anchor, original, anchored, clearance)

    # Best-first search through positions immediately outside colliding obstacle
    # edges. Direction rank makes equal-distance placement deterministic and
    # favours right, below, left, then above.
    import heapq

    queue: list[tuple[float, int, float, float]] = [(0.0, -1, anchored.x, anchored.y)]
    visited: set[tuple[float, float]] = set()
    examined = 0
    while queue and examined < max_candidates:
        _score, _direction, x, y = heapq.heappop(queue)
        key = (round(x, 9), round(y, 9))
        if key in visited:
            continue
        visited.add(key)
        examined += 1
        candidate = CanvasRect(x, y, incoming.width, incoming.height)
        if not _within_coordinate_limit(candidate, coordinate_limit):
            continue
        collisions = index.intersections(candidate)
        if not collisions:
            return CanvasPlacementResolution(policy, requested_anchor, original, candidate, clearance)
        positions: list[tuple[int, float, float]] = []
        for obstacle in collisions:
            positions.extend((
                (0, obstacle.right, y),
                (1, x, obstacle.bottom),
                (2, obstacle.x - incoming.width, y),
                (3, x, obstacle.y - incoming.height),
            ))
        for direction, candidate_x, candidate_y in positions:
            candidate_key = (round(candidate_x, 9), round(candidate_y, 9))
            if candidate_key in visited:
                continue
            distance = (candidate_x - anchored.x) ** 2 + (candidate_y - anchored.y) ** 2
            heapq.heappush(queue, (distance, direction, candidate_x, candidate_y))

    if expanded_obstacles:
        fallback_candidates = (
            CanvasRect(max(item.right for item in expanded_obstacles), anchored.y, incoming.width, incoming.height),
            CanvasRect(anchored.x, max(item.bottom for item in expanded_obstacles), incoming.width, incoming.height),
            CanvasRect(min(item.x for item in expanded_obstacles) - incoming.width, anchored.y, incoming.width, incoming.height),
            CanvasRect(anchored.x, min(item.y for item in expanded_obstacles) - incoming.height, incoming.width, incoming.height),
        )
        valid = [
            (
                (candidate.x - anchored.x) ** 2 + (candidate.y - anchored.y) ** 2,
                direction,
                candidate,
            )
            for direction, candidate in enumerate(fallback_candidates)
            if _within_coordinate_limit(candidate, coordinate_limit)
        ]
        if valid:
            _distance, _direction, candidate = min(valid, key=lambda item: (item[0], item[1]))
            return CanvasPlacementResolution(policy, requested_anchor, original, candidate, clearance)

    raise CanvasPlacementError(
        "canvas_no_free_placement",
        "No collision-free canvas placement is available within the supported coordinate range",
    )


def domain_graph_bounds(graph: "DomainGraphSpec") -> CanvasRect:
    left = min(node.x for node in graph.nodes)
    top = min(node.y for node in graph.nodes)
    right = max(node.x + node.width for node in graph.nodes)
    bottom = max(node.y + node.height for node in graph.nodes)
    return CanvasRect(left, top, right - left, bottom - top)


def translate_domain_graph(graph: "DomainGraphSpec", dx: float, dy: float) -> "DomainGraphSpec":
    if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
        return graph

    def translate_point(value: dict[str, Any]) -> dict[str, Any]:
        result = dict(value)
        if isinstance(result.get("x"), (int, float)) and not isinstance(result.get("x"), bool):
            result["x"] = float(result["x"]) + dx
        if isinstance(result.get("y"), (int, float)) and not isinstance(result.get("y"), bool):
            result["y"] = float(result["y"]) + dy
        return result

    return graph.model_copy(update={
        "nodes": [node.model_copy(update={"x": node.x + dx, "y": node.y + dy}) for node in graph.nodes],
        "edges": [edge.model_copy(update={
            "source": translate_point(edge.source),
            "target": translate_point(edge.target),
            "waypoints": [translate_point(point) for point in edge.waypoints],
        }) for edge in graph.edges],
    })


async def board_occupancy_rects(session: AsyncSession, board_id: UUID) -> list[CanvasRect]:
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board_id,
        CanvasNode.deleted_at.is_(None),
    )))
    timeline_nodes = [node for node in nodes if node.node_type == "timeline"]
    timeline_id_by_node: dict[UUID, UUID] = {}
    if timeline_nodes:
        placements = list(await session.scalars(select(TimelinePlacement).where(
            TimelinePlacement.canvas_node_id.in_([node.id for node in timeline_nodes]),
        )))
        timeline_id_by_node = {item.canvas_node_id: item.timeline_id for item in placements}
    timeline_ids = set(timeline_id_by_node.values())
    timelines = list(await session.scalars(select(Timeline).where(Timeline.id.in_(timeline_ids)))) if timeline_ids else []
    timeline_by_id = {item.id: item for item in timelines}
    task_counts = dict((await session.execute(
        select(TimelineTask.timeline_id, func.count(TimelineTask.id))
        .where(TimelineTask.timeline_id.in_(timeline_ids))
        .group_by(TimelineTask.timeline_id)
    )).all()) if timeline_ids else {}

    result: list[CanvasRect] = []
    for node in nodes:
        width = float(node.width)
        height = float(node.height)
        if node.node_type == "timeline":
            timeline_id = timeline_id_by_node.get(node.id)
            timeline = timeline_by_id.get(timeline_id) if timeline_id else None
            config = timeline.display_config if timeline is not None and isinstance(timeline.display_config, dict) else {}
            payload = node.payload if isinstance(node.payload, dict) else {}
            mode = str(payload.get("displayMode") or config.get("mode") or "both")
            chart_height = float(payload.get("chartHeight") or config.get("chartHeight") or node.height)
            if mode != "timeline":
                rows = int(task_counts.get(timeline_id, 0))
                natural_table_height = 118.0 + max(1, rows) * 32.0
                configured_table_height = float(payload.get("tableHeight") or natural_table_height)
                attached_table_height = max(150.0, configured_table_height) if payload.get("tableHeightMode") == "fixed" else natural_table_height
                height = chart_height + attached_table_height + 2.0
            else:
                height = chart_height
        result.append(CanvasRect(float(node.x), float(node.y), width, height))
    return result


async def resolve_board_placement(
    session: AsyncSession,
    board: Board,
    incoming: CanvasRect,
    *,
    policy: CanvasPlacementPolicy,
    requested_anchor: tuple[float, float] | None = None,
) -> CanvasPlacementResolution:
    obstacles = await board_occupancy_rects(session, board.id) if policy == CanvasPlacementPolicy.AVOID_OVERLAP else []
    return resolve_canvas_placement(
        incoming,
        obstacles,
        policy=policy,
        requested_anchor=requested_anchor,
        camera_focus=_camera_focus(board),
    )
