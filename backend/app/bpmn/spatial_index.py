from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Generic, TypeVar

SpatialValue = TypeVar("SpatialValue")
SpatialBounds = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class _SpatialEntry(Generic[SpatialValue]):
    bounds: SpatialBounds
    value: SpatialValue


@dataclass(slots=True)
class _SpatialNode(Generic[SpatialValue]):
    bounds: SpatialBounds
    entries: tuple[_SpatialEntry[SpatialValue], ...] = ()
    left: _SpatialNode[SpatialValue] | None = None
    right: _SpatialNode[SpatialValue] | None = None


def spatial_bounds_intersect(first: SpatialBounds, second: SpatialBounds) -> bool:
    """Return closed AABB intersection for conservative candidate lookup."""

    return not (
        first[2] < second[0]
        or second[2] < first[0]
        or first[3] < second[1]
        or second[3] < first[1]
    )


class StaticSpatialIndex(Generic[SpatialValue]):
    """Immutable balanced bounding-volume index with exact leaf filtering."""

    _LEAF_SIZE = 12

    def __init__(self, entries: Iterable[tuple[SpatialBounds, SpatialValue]]) -> None:
        spatial_entries = tuple(_SpatialEntry(bounds, value) for bounds, value in entries)
        self._root = self._build(spatial_entries)

    @classmethod
    def _build(
        cls,
        entries: tuple[_SpatialEntry[SpatialValue], ...],
    ) -> _SpatialNode[SpatialValue] | None:
        if not entries:
            return None
        bounds = (
            min(entry.bounds[0] for entry in entries),
            min(entry.bounds[1] for entry in entries),
            max(entry.bounds[2] for entry in entries),
            max(entry.bounds[3] for entry in entries),
        )
        if len(entries) <= cls._LEAF_SIZE:
            return _SpatialNode(bounds=bounds, entries=entries)
        x_spread = max(
            (entry.bounds[0] + entry.bounds[2]) / 2.0 for entry in entries
        ) - min((entry.bounds[0] + entry.bounds[2]) / 2.0 for entry in entries)
        y_spread = max(
            (entry.bounds[1] + entry.bounds[3]) / 2.0 for entry in entries
        ) - min((entry.bounds[1] + entry.bounds[3]) / 2.0 for entry in entries)
        axis = 0 if x_spread >= y_spread else 1
        ordered = tuple(sorted(
            entries,
            key=lambda entry: (
                (entry.bounds[axis] + entry.bounds[axis + 2]) / 2.0,
                entry.bounds,
            ),
        ))
        midpoint = len(ordered) // 2
        return _SpatialNode(
            bounds=bounds,
            left=cls._build(ordered[:midpoint]),
            right=cls._build(ordered[midpoint:]),
        )

    def query(self, bounds: SpatialBounds) -> list[SpatialValue]:
        root = self._root
        if root is None:
            return []
        result: list[SpatialValue] = []
        pending = [root]
        while pending:
            node = pending.pop()
            if not spatial_bounds_intersect(node.bounds, bounds):
                continue
            if node.entries:
                result.extend(
                    entry.value
                    for entry in node.entries
                    if spatial_bounds_intersect(entry.bounds, bounds)
                )
                continue
            if node.right is not None:
                pending.append(node.right)
            if node.left is not None:
                pending.append(node.left)
        return result


def rectangle_spatial_bounds(
    bounds: tuple[float, float, float, float],
) -> SpatialBounds:
    x, y, width, height = bounds
    return x, y, x + width, y + height


def segment_spatial_bounds(
    first: tuple[float, float],
    second: tuple[float, float],
    *,
    padding: float = 0.0,
) -> SpatialBounds:
    return (
        min(first[0], second[0]) - padding,
        min(first[1], second[1]) - padding,
        max(first[0], second[0]) + padding,
        max(first[1], second[1]) + padding,
    )
