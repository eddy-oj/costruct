"""Connector label placement for preview renderers and the layout check.

This is a port of ``frontend/src/canvas/engine/edgeLabelPlacement.ts`` so
server previews and layout findings match what the canvas draws. Keep the
constants and scoring in step with that module.

A label is tried at a fixed set of spots along every straight leg of its
route, on both sides, as one line and (for long text) wrapped. Each spot is
scored for overlap with nearby shapes, earlier labels and other connector
lines, and the cheapest spot wins. When every spot clashes and a chip is
allowed, the label collapses to a short chip on the line.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Literal

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # left, top, right, bottom
Variant = Literal["single", "wrapped", "chip"]

# Shapes that enclose connectors (pools, lanes, frames) rather than block labels.
ENCLOSING_NODE_TYPES = frozenset({
    "container", "ink", "timeline", "combinedTimelineView",
    "bpmnContainer", "bpmnPool", "bpmnLane", "bpmnGroup", "dbmlDatabase", "dbmlTableGroup",
})

def enclosing_parent_ids(nodes: Iterable[Mapping[str, Any]]) -> set[str]:
    """Ids of shapes that hold other shapes.

    A child riding on its parent's edge (a boundary event or a badge) does not
    turn a task into a container.
    """
    parents: set[str] = set()
    for node in nodes:
        payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
        if not node.get("parent_node_id") or node.get("node_type") == "bpmnBoundaryEvent" or payload.get("parentRelation") == "visual_attachment":
            continue
        parents.add(str(node["parent_node_id"]))
    return parents


WRAP_WIDTH = 150.0
CHIP_MAX_WIDTH = 96.0
GAP = 6.0
# Overlapping a shape costs at least 200 and each crossed line 120, so a spot
# that is clear, or crosses one line under an opaque label, scores below this.
CHIP_THRESHOLD = 150.0

_SAMPLE_RATIOS = (0.5, 0.3, 0.7, 0.15, 0.85)
_LEG_ANGLE_TOLERANCE = 0.2
_MIN_LEG_LENGTH = 6.0
_WRAPPED_PENALTY = 25.0
_MAX_OVERHANG_PENALTY = 60.0
_SHAPE_OVERLAP_BASE = 200.0
_SHAPE_OVERLAP_SCALE = 1000.0
_LINE_CROSSING_COST = 120.0


@dataclass(frozen=True)
class LabelSize:
    width: float
    height: float


@dataclass(frozen=True)
class LabelSizes:
    single: LabelSize
    wrapped: LabelSize | None = None
    chip: LabelSize | None = None

    def get(self, variant: Variant) -> LabelSize:
        return getattr(self, variant) or self.single


@dataclass(frozen=True)
class Placement:
    x: float
    y: float
    variant: Variant
    cost: float
    box: Box

    @property
    def clear(self) -> bool:
        return self.cost <= CHIP_THRESHOLD


@dataclass(frozen=True)
class EstimatedLabel:
    sizes: LabelSizes
    lines: Mapping[str, list[str]] = field(default_factory=dict)
    line_height: float = 15.0


@dataclass
class _Leg:
    start: Point
    end: Point
    length: float
    ux: float
    uy: float
    offset: float


def route_legs(route: Sequence[Point]) -> list[_Leg]:
    """Merge near-collinear segments so rounded corner samples do not split a straight run."""
    legs: list[_Leg] = []
    walked = 0.0
    for a, b in pairwise(route):
        length = math.dist(a, b)
        if length < 1e-6:
            continue
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        if legs and abs(math.atan2(legs[-1].ux * uy - legs[-1].uy * ux, legs[-1].ux * ux + legs[-1].uy * uy)) < _LEG_ANGLE_TOLERANCE:
            legs[-1].end = b
            legs[-1].length = math.dist(legs[-1].start, b)
        else:
            legs.append(_Leg(a, b, length, ux, uy, walked))
        walked += length
    return legs


def _segments(route: Sequence[Point], legs: list[_Leg] | None) -> list[tuple[Point, Point, int]]:
    segments: list[tuple[Point, Point, int]] = []
    walked = 0.0
    leg = 0
    for a, b in pairwise(route):
        length = math.dist(a, b)
        if length < 1e-6:
            continue
        middle = walked + length / 2
        if legs:
            while leg < len(legs) - 1 and legs[leg + 1].offset <= middle:
                leg += 1
        segments.append((a, b, leg if legs else -1))
        walked += length
    return segments


def segment_intersects_box(a: Point, b: Point, box: Box) -> bool:
    """Liang-Barsky clip: true when any part of the segment lies inside the box."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    left, top, right, bottom = box
    enter, leave = 0.0, 1.0
    for p, q in ((-dx, a[0] - left), (dx, right - a[0]), (-dy, a[1] - top), (dy, bottom - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        ratio = q / p
        if p < 0:
            if ratio > leave:
                return False
            enter = max(enter, ratio)
        else:
            if ratio < enter:
                return False
            leave = min(leave, ratio)
    return True


def _box_around(x: float, y: float, size: LabelSize) -> Box:
    return x - size.width / 2, y - size.height / 2, x + size.width / 2, y + size.height / 2


def overlap_area(a: Box, b: Box) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return width * height if width > 0 and height > 0 else 0.0


def _contains(box: Box, point: Point) -> bool:
    return box[0] - 1 <= point[0] <= box[2] + 1 and box[1] - 1 <= point[1] <= box[3] + 1


def _intersects(a: Box, b: Box) -> bool:
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def _collision_cost(box: Box, boxes: Sequence[Box], foreign, own, leg: int) -> float:
    cost = 0.0
    area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
    for obstacle in boxes:
        overlap = overlap_area(box, obstacle)
        if overlap > 0:
            cost += _SHAPE_OVERLAP_BASE + _SHAPE_OVERLAP_SCALE * overlap / area
    padded = (box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2)
    for a, b, _ in foreign:
        if segment_intersects_box(a, b, padded):
            cost += _LINE_CROSSING_COST
    for a, b, segment_leg in own:
        if segment_leg != leg and segment_intersects_box(a, b, padded):
            cost += _LINE_CROSSING_COST
    return cost


def place_label(
    route: Sequence[Point],
    sizes: LabelSizes,
    boxes: Sequence[Box],
    routes: Sequence[Sequence[Point]],
    *,
    allow_chip: bool = False,
) -> Placement | None:
    legs = route_legs(route)
    if not legs:
        return None
    total = max(1e-6, legs[-1].offset + legs[-1].length)
    start, end = route[0], route[-1]
    variants: list[tuple[Variant, LabelSize, float]] = [("single", sizes.single, 0.0)]
    if sizes.wrapped:
        variants.append(("wrapped", sizes.wrapped, _WRAPPED_PENALTY))
    reach = max(max(size.width, size.height) for _, size, _ in variants) + GAP * 2
    envelope = (
        min(x for x, _ in route) - reach, min(y for _, y in route) - reach,
        max(x for x, _ in route) + reach, max(y for _, y in route) + reach,
    )
    # A shape that holds both ends of the route encloses the connector.
    nearby = [box for box in boxes if _intersects(box, envelope) and not (_contains(box, start) and _contains(box, end))]
    foreign = [segment for other in routes for segment in _segments(other, None) if segment_intersects_box(segment[0], segment[1], envelope)]
    own = _segments(route, legs)

    best: Placement | None = None
    for leg_index, leg in enumerate(legs):
        if leg.length < _MIN_LEG_LENGTH:
            continue
        nx, ny = -leg.uy, leg.ux
        for variant, size, penalty in variants:
            half_normal = abs(nx) * size.width / 2 + abs(ny) * size.height / 2
            along = abs(leg.ux) * size.width + abs(leg.uy) * size.height
            overhang = min(_MAX_OVERHANG_PENALTY, max(0.0, along + 12 - leg.length) * 1.5)
            for ratio in _SAMPLE_RATIOS:
                px = leg.start[0] + (leg.end[0] - leg.start[0]) * ratio
                py = leg.start[1] + (leg.end[1] - leg.start[1]) * ratio
                route_ratio = (leg.offset + leg.length * ratio) / total
                # Side -1 keeps the previous default (above a left-to-right leg).
                for side in (-1, 1):
                    x = px + nx * side * (half_normal + GAP)
                    y = py + ny * side * (half_normal + GAP)
                    box = _box_around(x, y, size)
                    cost = (
                        penalty + overhang + abs(route_ratio - 0.5) * 30 + abs(ratio - 0.5) * 10 + (2 if side > 0 else 0)
                        + _collision_cost(box, nearby, foreign, own, leg_index)
                    )
                    if best is None or cost < best.cost:
                        best = Placement(x, y, variant, cost, box)
    if best is not None and best.cost <= CHIP_THRESHOLD:
        return best
    if not allow_chip or sizes.chip is None:
        return best

    chip: Placement | None = None
    for leg_index, leg in enumerate(legs):
        for ratio in _SAMPLE_RATIOS:
            x = leg.start[0] + (leg.end[0] - leg.start[0]) * ratio
            y = leg.start[1] + (leg.end[1] - leg.start[1]) * ratio
            route_ratio = (leg.offset + leg.length * ratio) / total
            box = _box_around(x, y, sizes.chip)
            cost = abs(route_ratio - 0.5) * 30 + _collision_cost(box, nearby, foreign, own, leg_index)
            if chip is None or cost < chip.cost:
                chip = Placement(x, y, "chip", cost, box)
    return chip if chip is not None and (best is None or chip.cost < best.cost) else best


def chip_text(label: str, full_width: float, max_width: float = CHIP_MAX_WIDTH) -> str:
    text = label.strip()
    if full_width <= max_width:
        return text
    characters = max(3, math.floor(len(text) * max_width / max(1.0, full_width)) - 1)
    return text[:characters].rstrip() + "…"


def estimate_label(label: str, font_size: float = 11) -> EstimatedLabel:
    """Size a label without a renderer, using the canvas font's average advance."""
    text = label.strip()
    char_width = font_size * 0.62
    line_height = round(font_size * 1.36)

    def measure(value: str) -> float:
        return len(value) * char_width

    def sized(lines: list[str]) -> LabelSize:
        return LabelSize(max(28.0, max(measure(line) for line in lines) + 14), len(lines) * line_height + 8)

    single = [text]
    wrapped: list[str] = []
    if measure(text) > WRAP_WIDTH:
        line = ""
        for word in re.split(r"\s+", text):
            candidate = f"{line} {word}" if line else word
            if line and measure(candidate) > WRAP_WIDTH:
                wrapped.append(line)
                line = word
            else:
                line = candidate
        if line:
            wrapped.append(line)
    chip = [chip_text(text, measure(text))]
    has_wrapped = len(wrapped) > 1
    return EstimatedLabel(
        LabelSizes(
            single=sized(single),
            wrapped=sized(wrapped) if has_wrapped else None,
            chip=sized(chip) if chip[0] != text else None,
        ),
        {"single": single, "wrapped": wrapped if has_wrapped else single, "chip": chip},
        line_height,
    )


def place_labels(
    items: Sequence[tuple[str, Sequence[Point], LabelSizes]],
    shapes: Sequence[Box],
    all_routes: Mapping[str, Sequence[Point]],
    *,
    allow_chip: bool = False,
) -> dict[str, Placement]:
    """Place labels in order; each avoids shapes, every other route and earlier labels."""
    placements: dict[str, Placement] = {}
    placed: list[Box] = []
    for item_id, route, sizes in items:
        routes = [other for other_id, other in all_routes.items() if other_id != item_id and len(other) >= 2]
        placement = place_label(route, sizes, [*shapes, *placed], routes, allow_chip=allow_chip)
        if placement is None:
            continue
        placements[item_id] = placement
        placed.append(placement.box)
    return placements
