from dataclasses import dataclass

import pytest

from app.canvas_edge_geometry import infer_node_border_endpoints


@dataclass(frozen=True)
class Bounds:
    x: float
    y: float
    width: float = 100
    height: float = 100


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        (
            Bounds(0, 0),
            Bounds(300, 0),
            ({"port": "right", "offset": 0.5}, {"port": "left", "offset": 0.5}),
        ),
        (
            Bounds(300, 0),
            Bounds(0, 0),
            ({"port": "left", "offset": 0.5}, {"port": "right", "offset": 0.5}),
        ),
        (
            Bounds(0, 0),
            Bounds(0, 300),
            ({"port": "bottom", "offset": 0.5}, {"port": "top", "offset": 0.5}),
        ),
        (
            Bounds(0, 300),
            Bounds(0, 0),
            ({"port": "top", "offset": 0.5}, {"port": "bottom", "offset": 0.5}),
        ),
    ],
)
def test_infers_facing_midpoint_ports(source: Bounds, target: Bounds, expected: tuple[dict, dict]):
    assert infer_node_border_endpoints(source, target) == expected


def test_horizontal_branch_uses_quarter_snap_offsets():
    upper = infer_node_border_endpoints(Bounds(0, 100), Bounds(300, 0))
    lower = infer_node_border_endpoints(Bounds(0, 100), Bounds(300, 200))

    assert upper == (
        {"port": "right", "offset": 0.25},
        {"port": "left", "offset": 0.75},
    )
    assert lower == (
        {"port": "right", "offset": 0.75},
        {"port": "left", "offset": 0.25},
    )


def test_vertical_branch_uses_quarter_snap_offsets():
    assert infer_node_border_endpoints(Bounds(100, 0), Bounds(0, 300)) == (
        {"port": "bottom", "offset": 0.25},
        {"port": "top", "offset": 0.75},
    )


def test_diagonal_axis_tie_is_horizontal():
    source, target = infer_node_border_endpoints(Bounds(0, 0), Bounds(300, 300))

    assert source["port"] == "right"
    assert target["port"] == "left"


def test_offset_tie_prefers_midpoint():
    assert infer_node_border_endpoints(Bounds(0, 0), Bounds(300, -12.5)) == (
        {"port": "right", "offset": 0.5},
        {"port": "left", "offset": 0.5},
    )
