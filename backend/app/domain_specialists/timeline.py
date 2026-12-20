from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .common import (
    DomainGraphSpec,
    DomainNodeSpec,
    DomainValidationError,
    MAX_COORDINATE,
    StrictDomainModel,
    canonical_json,
    clean_text,
    normalize_multiline,
    validate_bounded_json,
)


TIMELINE_ROOT_KEY = "timeline"
MAX_TIMELINE_LANES = 100
MAX_TIMELINE_ACTIVITIES = 2_000
MAX_TIMELINE_DEPENDENCIES = 4_000


class TimelineDisplayConfig(StrictDomainModel):
    mode: Literal["timeline", "table", "both"] = "both"
    day_width: int = Field(default=32, ge=4, le=200)
    range_mode: Literal["auto", "fixed"] = "auto"
    grid_frequency: Literal["daily", "weekly", "fortnightly", "monthly"] = "weekly"


class TimelineLaneSpec(StrictDomainModel):
    key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    label: str = Field(min_length=1, max_length=200)
    order: int = Field(default=0, ge=0, le=100_000)
    collapsed: bool = False
    base_height: int = Field(default=56, ge=24, le=500)

    @field_validator("label")
    @classmethod
    def clean_label(cls, value: str) -> str:
        return clean_text(value, label="timeline lane label", max_length=200)


class TimelineActivitySpec(StrictDomainModel):
    key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20_000)
    status: str = Field(default="not_started", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    progress: int = Field(default=0, ge=0, le=100)
    is_milestone: bool = False
    lane_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    parent_key: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    sibling_order: int = Field(default=0, ge=0, le=1_000_000)
    stack_index: int = Field(default=0, ge=0, le=100_000)
    start_date: date
    finish_date: date
    task_id: UUID | None = None
    model_object_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        return clean_text(value, label="activity title", max_length=300)

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        return normalize_multiline(value, label="activity description", max_length=20_000)

    @field_validator("metadata")
    @classmethod
    def bounded_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return validate_bounded_json(value, label="activity metadata", max_bytes=32_000)

    @model_validator(mode="after")
    def valid_schedule(self):
        if self.finish_date < self.start_date:
            raise ValueError("finish_date must be on or after start_date")
        if self.is_milestone and self.finish_date != self.start_date:
            raise ValueError("a milestone must start and finish on the same date")
        return self


class TimelineDependencySpec(StrictDomainModel):
    predecessor_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    successor_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
    dependency_type: Literal["finish_to_start", "start_to_start", "finish_to_finish", "start_to_finish"] = "finish_to_start"
    lag_days: int = Field(default=0, ge=-3650, le=3650)


def _validate_timeline(state: "TimelineState") -> None:
    lane_keys = [lane.key.casefold() for lane in state.lanes]
    if len(lane_keys) != len(set(lane_keys)):
        raise DomainValidationError("timeline lane keys must be unique")
    lane_labels = [lane.label.casefold() for lane in state.lanes]
    if len(lane_labels) != len(set(lane_labels)):
        raise DomainValidationError("timeline lane labels must be unique")
    activity_keys = [activity.key.casefold() for activity in state.activities]
    if len(activity_keys) != len(set(activity_keys)):
        raise DomainValidationError("timeline activity keys must be unique")
    task_ids = [activity.task_id for activity in state.activities if activity.task_id is not None]
    if len(task_ids) != len(set(task_ids)):
        raise DomainValidationError("a task may be scheduled only once in a timeline")
    model_object_ids = [activity.model_object_id for activity in state.activities if activity.model_object_id is not None]
    if len(model_object_ids) != len(set(model_object_ids)):
        raise DomainValidationError("an activity model object may be scheduled only once in a timeline")

    known_lanes = set(lane_keys)
    activities = {activity.key.casefold(): activity for activity in state.activities}
    parent_for: dict[str, str] = {}
    for activity in state.activities:
        key = activity.key.casefold()
        if activity.lane_key.casefold() not in known_lanes:
            raise DomainValidationError(f'activity "{activity.key}" references a missing lane')
        if activity.parent_key:
            parent_key = activity.parent_key.casefold()
            parent = activities.get(parent_key)
            if parent is None:
                raise DomainValidationError(f'activity "{activity.key}" references a missing parent')
            if parent_key == key:
                raise DomainValidationError("an activity cannot parent itself")
            if parent.lane_key.casefold() != activity.lane_key.casefold():
                raise DomainValidationError("child activities must remain in their parent's lane")
            if activity.start_date < parent.start_date or activity.finish_date > parent.finish_date:
                raise DomainValidationError("a child activity must fit within its parent's date range")
            parent_for[key] = parent_key

    for activity_key in activities:
        seen: set[str] = set()
        cursor: str | None = activity_key
        while cursor is not None:
            if cursor in seen:
                raise DomainValidationError("timeline activity hierarchy must be acyclic")
            seen.add(cursor)
            cursor = parent_for.get(cursor)

    if (state.range_start is None) != (state.range_end is None):
        raise DomainValidationError("timeline range_start and range_end must either both be set or both be omitted")
    if state.range_start and state.range_end:
        if state.range_end < state.range_start:
            raise DomainValidationError("timeline range_end must be on or after range_start")
        for activity in state.activities:
            if activity.start_date < state.range_start or activity.finish_date > state.range_end:
                raise DomainValidationError(f'activity "{activity.key}" falls outside the fixed timeline range')

    _validate_dependency_shape(state.dependencies)
    for dependency in state.dependencies:
        predecessor = dependency.predecessor_key.casefold()
        successor = dependency.successor_key.casefold()
        if predecessor not in activities or successor not in activities:
            raise DomainValidationError("timeline dependencies must reference activities in this timeline")
    # The shape validator already proved acyclicity; endpoint membership above
    # makes that proof applicable to this timeline's complete activity set.


def _validate_dependency_shape(dependencies: list[TimelineDependencySpec]) -> None:
    pairs: set[tuple[str, str]] = set()
    keys = {
        value.casefold()
        for dependency in dependencies
        for value in (dependency.predecessor_key, dependency.successor_key)
    }
    outgoing: dict[str, list[str]] = {key: [] for key in keys}
    indegree = {key: 0 for key in keys}
    for dependency in dependencies:
        predecessor = dependency.predecessor_key.casefold()
        successor = dependency.successor_key.casefold()
        if predecessor == successor:
            raise DomainValidationError("an activity cannot depend on itself")
        pair = (predecessor, successor)
        if pair in pairs:
            raise DomainValidationError("duplicate timeline dependency endpoints are not allowed")
        pairs.add(pair)
        outgoing[predecessor].append(successor)
        indegree[successor] += 1
    queue = sorted(key for key, count in indegree.items() if count == 0)
    visited = 0
    while queue:
        key = queue.pop(0)
        visited += 1
        for successor in sorted(outgoing[key]):
            indegree[successor] -= 1
            if indegree[successor] == 0:
                queue.append(successor)
                queue.sort()
    if visited != len(keys):
        raise DomainValidationError("timeline dependency graph must be acyclic")


class TimelineState(StrictDomainModel):
    name: str = Field(min_length=1, max_length=200)
    x: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float = Field(default=80.0, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    width: float = Field(default=1120.0, ge=400, le=10_000)
    height: float = Field(default=320.0, ge=180, le=10_000)
    range_start: date | None = None
    range_end: date | None = None
    display_config: TimelineDisplayConfig = Field(default_factory=TimelineDisplayConfig)
    lanes: list[TimelineLaneSpec] = Field(min_length=1, max_length=MAX_TIMELINE_LANES)
    activities: list[TimelineActivitySpec] = Field(default_factory=list, max_length=MAX_TIMELINE_ACTIVITIES)
    dependencies: list[TimelineDependencySpec] = Field(default_factory=list, max_length=MAX_TIMELINE_DEPENDENCIES)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return clean_text(value, label="timeline name", max_length=200)

    @model_validator(mode="after")
    def valid_timeline(self):
        _validate_timeline(self)
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="timeline semantic payload",
            max_bytes=5_000_000,
        )
        return self


class TimelineCreate(TimelineState):
    board_id: UUID
    base_revision: int = Field(ge=0)


class TimelinePatch(StrictDomainModel):
    timeline_id: UUID
    board_id: UUID
    base_revision: int = Field(ge=0)
    expected_revision: int = Field(ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    x: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    y: float | None = Field(default=None, ge=-MAX_COORDINATE, le=MAX_COORDINATE)
    width: float | None = Field(default=None, ge=400, le=10_000)
    height: float | None = Field(default=None, ge=180, le=10_000)
    range_start: date | None = None
    range_end: date | None = None
    display_config: TimelineDisplayConfig | None = None
    lanes: list[TimelineLaneSpec] | None = Field(default=None, min_length=1, max_length=MAX_TIMELINE_LANES)
    activities: list[TimelineActivitySpec] | None = Field(default=None, max_length=MAX_TIMELINE_ACTIVITIES)
    dependencies: list[TimelineDependencySpec] | None = Field(default=None, max_length=MAX_TIMELINE_DEPENDENCIES)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, label="timeline name", max_length=200)

    @model_validator(mode="after")
    def has_change(self):
        mutable = {
            "name", "x", "y", "width", "height", "range_start", "range_end",
            "display_config", "lanes", "activities", "dependencies",
        }
        if not (mutable & self.model_fields_set):
            raise ValueError("at least one timeline field is required")
        if self.lanes is not None:
            lane_keys = [lane.key.casefold() for lane in self.lanes]
            lane_labels = [lane.label.casefold() for lane in self.lanes]
            if len(lane_keys) != len(set(lane_keys)) or len(lane_labels) != len(set(lane_labels)):
                raise DomainValidationError("timeline patch lanes must have unique keys and labels")
        if self.dependencies is not None:
            _validate_dependency_shape(self.dependencies)
        if self.activities is not None:
            activity_lane_keys = sorted({activity.lane_key for activity in self.activities}, key=str.casefold)
            validation_lanes = self.lanes or [
                TimelineLaneSpec(key=key, label=f"lane-{index}", order=index)
                for index, key in enumerate(activity_lane_keys)
            ]
            TimelineState(
                name="patch-validation",
                lanes=validation_lanes,
                activities=self.activities,
                dependencies=self.dependencies or [],
            )
        validate_bounded_json(
            self.model_dump(mode="json"),
            label="timeline patch payload",
            max_bytes=5_000_000,
        )
        return self


class TimelineDelete(StrictDomainModel):
    timeline_id: UUID
    board_id: UUID
    base_revision: int = Field(ge=0)
    expected_revision: int = Field(ge=0)
    confirmed_user_intent: Literal["delete_timeline"]
    confirm_delete: Literal[True]
    deletion_reason: str = Field(min_length=3, max_length=1000)

    @field_validator("deletion_reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        return clean_text(value, label="timeline deletion reason", max_length=1000)


def apply_timeline_patch(current: TimelineState, patch: TimelinePatch) -> TimelineState:
    values = current.model_dump()
    fields = (
        "name", "x", "y", "width", "height", "range_start", "range_end",
        "display_config", "lanes", "activities", "dependencies",
    )
    for field_name in fields:
        if field_name in patch.model_fields_set:
            values[field_name] = getattr(patch, field_name)
    return TimelineState.model_validate(values)


class TimelineAuthoringPlan(StrictDomainModel):
    graph: DomainGraphSpec
    state: TimelineState


def _ordered_state(state: TimelineState | TimelineCreate) -> TimelineState:
    lanes = sorted(state.lanes, key=lambda lane: (lane.order, lane.key.casefold()))
    lane_order = {lane.key.casefold(): index for index, lane in enumerate(lanes)}
    activities = sorted(
        state.activities,
        key=lambda item: (
            lane_order[item.lane_key.casefold()], item.start_date, item.stack_index,
            item.sibling_order, item.key.casefold(),
        ),
    )
    dependencies = sorted(
        state.dependencies,
        key=lambda item: (item.predecessor_key.casefold(), item.successor_key.casefold(), item.dependency_type),
    )
    return TimelineState(
        name=state.name,
        x=state.x,
        y=state.y,
        width=state.width,
        height=state.height,
        range_start=state.range_start,
        range_end=state.range_end,
        display_config=state.display_config,
        lanes=lanes,
        activities=activities,
        dependencies=dependencies,
    )


def build_timeline_plan(state: TimelineState | TimelineCreate) -> TimelineAuthoringPlan:
    ordered = _ordered_state(state)
    natural_height = 76 + sum(lane.base_height for lane in ordered.lanes)
    resolved_height = min(10_000.0, max(ordered.height, float(natural_height)))
    graph = DomainGraphSpec(nodes=[DomainNodeSpec(
        key=TIMELINE_ROOT_KEY,
        node_type="timeline",
        x=ordered.x,
        y=ordered.y,
        width=ordered.width,
        height=resolved_height,
        label={"text": ordered.name, "anchor": "header"},
        style={"fill": "#ffffff", "stroke": "#94a3b8"},
        payload={
            "timelineIdRef": TIMELINE_ROOT_KEY,
            "displayMode": ordered.display_config.mode,
            "semanticType": "timeline",
        },
        sort_order=0,
    )], root_keys=[TIMELINE_ROOT_KEY])
    return TimelineAuthoringPlan(graph=graph, state=ordered)


def serialize_timeline(state: TimelineState | TimelineCreate) -> str:
    return canonical_json(_ordered_state(state))
