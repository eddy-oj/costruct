from itertools import pairwise

from app.edge_label_placement import (
    CHIP_THRESHOLD,
    LabelSize,
    LabelSizes,
    enclosing_parent_ids,
    estimate_label,
    overlap_area,
    place_label,
    place_labels,
    route_legs,
    segment_intersects_box,
)


def _box(left, top, width, height):
    return (left, top, left + width, top + height)


def _crosses(route, box):
    return any(segment_intersects_box(a, b, box) for a, b in pairwise(route))


# The L2 "Coordinate release and installation" clash: a flow leaves a boundary
# event under one task and turns up into the next task, beside a second flow
# that joins the same two tasks directly.
PREPARE_TASK = _box(30, 40, 200, 116)
CHECK_TASK = _box(520, 42, 200, 116)
BOUNDARY_EVENT = _box(189, 145, 22, 22)
BOUNDARY_EVENT_NAME = _box(150, 178, 100, 16)
DIRECT_FLOW = [(230, 100), (520, 100)]
RECOVERY_FLOW = [(211, 156), (460, 156), (460, 120), (520, 120)]
LONG_LABEL = LabelSizes(LabelSize(272, 23), LabelSize(160, 37), LabelSize(100, 23))


def test_recovery_flow_label_moves_clear_of_the_next_task_and_the_direct_flow():
    shapes = [PREPARE_TASK, CHECK_TASK, BOUNDARY_EVENT, BOUNDARY_EVENT_NAME]
    placement = place_label(RECOVERY_FLOW, LONG_LABEL, shapes, [DIRECT_FLOW], allow_chip=True)

    assert placement is not None
    assert placement.variant != "chip"
    assert placement.cost <= CHIP_THRESHOLD
    assert all(overlap_area(placement.box, shape) == 0 for shape in shapes)
    assert not _crosses(DIRECT_FLOW, placement.box)


def test_short_label_sits_above_the_middle_of_a_straight_connector():
    placement = place_label([(0, 0), (300, 0)], LabelSizes(LabelSize(60, 23)), [], [])
    assert placement.variant == "single"
    assert abs(placement.x - 150) < 1e-6
    assert placement.y < 0


def test_container_enclosing_the_connector_is_not_an_obstacle():
    pool = _box(-100, -200, 600, 400)
    placement = place_label([(0, 0), (300, 0)], LabelSizes(LabelSize(60, 23)), [pool], [])
    assert placement.cost < CHIP_THRESHOLD


def test_crowded_label_collapses_to_a_chip_only_when_allowed():
    route = [(0, 0), (200, 0)]
    blocked = [_box(-50, -120, 300, 116), _box(-50, 4, 300, 116)]
    sizes = LabelSizes(LabelSize(120, 23), chip=LabelSize(60, 6))

    chip = place_label(route, sizes, blocked, [], allow_chip=True)
    full = place_label(route, sizes, blocked, [], allow_chip=False)

    assert chip.variant == "chip"
    assert abs(chip.y) < 1e-6
    assert full.variant == "single"


def test_rounded_corner_samples_join_one_straight_leg():
    legs = route_legs([(0, 0), (100, 0), (110, 0.5), (118, 3), (118, 100)])
    assert legs[0].length >= 109
    assert len(legs) < 4


def test_later_labels_avoid_earlier_ones():
    route = [(0, 0), (200, 0)]
    sizes = LabelSizes(LabelSize(80, 23))
    placements = place_labels([("first", route, sizes), ("second", list(route), sizes)], [], {"first": route, "second": list(route)})
    assert overlap_area(placements["first"].box, placements["second"].box) == 0


def test_estimate_wraps_long_text_and_shortens_the_chip():
    estimate = estimate_label("Retain correlation and completed receipts")
    assert len(estimate.lines["wrapped"]) > 1
    assert estimate.sizes.wrapped.width < estimate.sizes.single.width
    assert estimate.lines["chip"][0].endswith("…")
    assert estimate_label("Yes").sizes.wrapped is None


def test_task_with_boundary_event_or_badge_stays_an_obstacle():
    parents = enclosing_parent_ids([
        {"parent_node_id": "task", "node_type": "bpmnBoundaryEvent"},
        {"parent_node_id": "task", "node_type": "icon", "payload": {"parentRelation": "visual_attachment"}},
        {"parent_node_id": "subprocess", "node_type": "bpmnTask"},
    ])
    assert parents == {"subprocess"}
