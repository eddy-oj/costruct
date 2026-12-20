from __future__ import annotations

from typing import Protocol, TypeAlias


class NodeBounds(Protocol):
    x: float
    y: float
    width: float
    height: float


CanvasEdgeEndpoint: TypeAlias = dict[str, str | float]

_SNAP_OFFSETS = (0.5, 0.25, 0.75)


def _nearest_snap_offset(coordinate: float, origin: float, extent: float) -> float:
    if extent <= 0:
        return 0.5
    projected = (coordinate - origin) / extent
    # Candidate order is the deterministic tie-breaker: prefer the midpoint,
    # then the leading quarter, then the trailing quarter.
    return min(_SNAP_OFFSETS, key=lambda candidate: abs(candidate - projected))


def infer_node_border_endpoints(
    source: NodeBounds,
    target: NodeBounds,
) -> tuple[CanvasEdgeEndpoint, CanvasEdgeEndpoint]:
    """Resolve linked canvas nodes to facing border snap positions.

    Canvas endpoints persist a cardinal port plus one of the three offsets the
    editor exposes interactively. Horizontal wins an axis tie so identical or
    perfectly diagonal centres produce stable results.
    """

    source_centre_x = source.x + source.width / 2
    source_centre_y = source.y + source.height / 2
    target_centre_x = target.x + target.width / 2
    target_centre_y = target.y + target.height / 2
    delta_x = target_centre_x - source_centre_x
    delta_y = target_centre_y - source_centre_y

    if abs(delta_x) >= abs(delta_y):
        source_port, target_port = (
            ("right", "left") if delta_x >= 0 else ("left", "right")
        )
        source_offset = _nearest_snap_offset(target_centre_y, source.y, source.height)
        target_offset = _nearest_snap_offset(source_centre_y, target.y, target.height)
    else:
        source_port, target_port = (
            ("bottom", "top") if delta_y >= 0 else ("top", "bottom")
        )
        source_offset = _nearest_snap_offset(target_centre_x, source.x, source.width)
        target_offset = _nearest_snap_offset(source_centre_x, target.x, target.width)

    return (
        {"port": source_port, "offset": source_offset},
        {"port": target_port, "offset": target_offset},
    )
