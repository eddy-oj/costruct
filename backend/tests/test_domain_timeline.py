from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domain_specialists.timeline import (
    TimelineActivitySpec,
    TimelineDependencySpec,
    TimelineDelete,
    TimelineLaneSpec,
    TimelinePatch,
    TimelineState,
    apply_timeline_patch,
    build_timeline_plan,
    serialize_timeline,
)


def timeline_state() -> TimelineState:
    return TimelineState(
        name="Delivery",
        range_start=date(2026, 1, 1),
        range_end=date(2026, 1, 31),
        lanes=[TimelineLaneSpec(key="delivery", label="Delivery")],
        activities=[
            TimelineActivitySpec(
                key="build", title="Build", lane_key="delivery",
                start_date=date(2026, 1, 2), finish_date=date(2026, 1, 20),
            ),
            TimelineActivitySpec(
                key="ship", title="Ship", lane_key="delivery", is_milestone=True,
                start_date=date(2026, 1, 22), finish_date=date(2026, 1, 22),
            ),
        ],
        dependencies=[TimelineDependencySpec(predecessor_key="build", successor_key="ship")],
    )


def test_timeline_plan_is_stable_and_uses_managed_root() -> None:
    state = timeline_state()
    plan = build_timeline_plan(state)
    assert plan.graph.nodes[0].node_type == "timeline"
    assert plan.graph.nodes[0].payload["timelineIdRef"] == "timeline"
    assert serialize_timeline(state) == serialize_timeline(state.model_copy(deep=True))


def test_timeline_rejects_hierarchy_and_dependency_cycles() -> None:
    with pytest.raises(ValidationError, match="hierarchy must be acyclic"):
        TimelineState(
            name="Cycle",
            lanes=[TimelineLaneSpec(key="lane", label="Lane")],
            activities=[
                TimelineActivitySpec(
                    key="a", title="A", lane_key="lane", parent_key="b",
                    start_date=date(2026, 1, 1), finish_date=date(2026, 1, 5),
                ),
                TimelineActivitySpec(
                    key="b", title="B", lane_key="lane", parent_key="a",
                    start_date=date(2026, 1, 1), finish_date=date(2026, 1, 5),
                ),
            ],
        )
    with pytest.raises(ValidationError, match="dependency graph must be acyclic"):
        TimelineState(
            **timeline_state().model_dump(exclude={"dependencies"}),
            dependencies=[
                TimelineDependencySpec(predecessor_key="build", successor_key="ship"),
                TimelineDependencySpec(predecessor_key="ship", successor_key="build"),
            ],
        )


def test_timeline_rejects_child_outside_parent_and_nonzero_milestone() -> None:
    with pytest.raises(ValidationError, match="same date"):
        TimelineActivitySpec(
            key="m", title="Milestone", lane_key="lane", is_milestone=True,
            start_date=date(2026, 1, 1), finish_date=date(2026, 1, 2),
        )
    with pytest.raises(ValidationError, match="within its parent's"):
        TimelineState(
            name="Ranges",
            lanes=[TimelineLaneSpec(key="lane", label="Lane")],
            activities=[
                TimelineActivitySpec(
                    key="parent", title="Parent", lane_key="lane",
                    start_date=date(2026, 1, 2), finish_date=date(2026, 1, 4),
                ),
                TimelineActivitySpec(
                    key="child", title="Child", lane_key="lane", parent_key="parent",
                    start_date=date(2026, 1, 1), finish_date=date(2026, 1, 3),
                ),
            ],
        )


def test_timeline_patch_revalidates_combined_state() -> None:
    current = timeline_state()
    patch = TimelinePatch(
        timeline_id=uuid4(), board_id=uuid4(), base_revision=2,
        expected_revision=1, dependencies=[],
    )
    updated = apply_timeline_patch(current, patch)
    assert updated.dependencies == []
    assert updated.activities == current.activities


def test_timeline_delete_requires_exact_explicit_user_intent_proof() -> None:
    value = {
        "timeline_id": uuid4(),
        "board_id": uuid4(),
        "base_revision": 4,
        "expected_revision": 2,
        "confirmed_user_intent": "delete_timeline",
        "confirm_delete": True,
        "deletion_reason": "The user explicitly requested removal of the obsolete plan.",
    }
    assert TimelineDelete.model_validate(value).confirm_delete is True
    with pytest.raises(ValidationError, match="Input should be True"):
        TimelineDelete.model_validate({**value, "confirm_delete": False})
    with pytest.raises(ValidationError, match="delete_timeline"):
        TimelineDelete.model_validate({**value, "confirmed_user_intent": "cleanup"})
