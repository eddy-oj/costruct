from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..dependencies import get_current_user, project_role, require_project_role
from ..content_access import require_content_permission
from ..events import next_project_sequence
from ..model_objects import AESTHETIC_MODEL_OBJECT_TYPES, create_model_object
from ..project_users import ensure_named_project_user
from ..models import (
    Board,
    CanvasEdge,
    CanvasNode,
    CombinedTimelineActivityLink,
    CombinedTimelineSource,
    CombinedTimelineView,
    IdempotencyRecord,
    ModelObject,
    Project,
    ProjectMembership,
    Task,
    TaskAssignment,
    TaskDeliverable,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelinePlacement,
    TimelineTask,
    User,
    UserTimelinePreference,
)
from ..schemas import (
    AdjustParentRequest,
    AssignmentCreate,
    BulkScheduleRequest,
    DeleteTimelineTaskRequest,
    DeleteTimelineTasksRequest,
    DependencyCreateRequest,
    DependencyDeleteRequest,
    LaneCreate,
    LanePatch,
    LaneReorderRequest,
    LaneRemovalRequest,
    MoveSubtreeRequest,
    PreferenceUpdate,
    TaskCreate,
    TaskPatch,
    TimelineCreate,
    TimelineHistoryRestoreRequest,
    TimelineImportRequest,
    TimelinePatch,
    TimelineDisplayPreferenceUpdate,
    TimelineVisibleRangeUpdate,
    TimelineTaskCreate,
    WbsMoveRequest,
    WbsBulkMoveRequest,
)
from ..serialization import model_dict
from ..websocket_manager import connections
from ..task_deliverables import DeliverableValidationError, MUTABLE_DELIVERABLE_FIELDS, validate_deliverable_batches

router = APIRouter(tags=["timelines"])

ORDER_GAP = 1024


async def commit_structure(session: AsyncSession, project_id: UUID, user: User, payload: dict, event_type: str = "timeline.structure.committed") -> None:
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {"type": event_type, "projectId": str(project_id), "projectSequence": sequence, "actorId": str(user.id), **payload})


def timeline_view(item: Timeline) -> dict:
    return model_dict(item, "id", "model_object_id", "project_id", "name", "range_start", "range_end", "display_config", "revision")


def shared_hierarchy_filter(timeline: Timeline) -> str:
    value = (timeline.display_config or {}).get("hierarchyFilter")
    if value == "all" or (
        isinstance(value, str)
        and value.startswith("level:")
        and value[6:].lstrip("-").isdigit()
        and int(value[6:]) != 0
    ):
        return value
    return "all"


def shared_lane_hierarchy_filter(timeline: Timeline) -> str:
    value = (timeline.display_config or {}).get("laneHierarchyFilter")
    if value == "all" or (isinstance(value, str) and value.startswith("level:") and value[6:].isdigit() and int(value[6:]) > 0):
        return value
    return "all"


def shared_grid_frequency(timeline: Timeline) -> str:
    valid = {"auto", "daily", "weekly", "fortnightly", "monthly"}
    value = (timeline.display_config or {}).get("gridFrequency")
    return value if value in valid else "auto"


def resolved_grid_frequency(timeline: Timeline, preference: UserTimelinePreference | None) -> str:
    valid = {"auto", "daily", "weekly", "fortnightly", "monthly"}
    if preference and preference.grid_frequency in valid:
        return preference.grid_frequency
    return shared_grid_frequency(timeline)


def preference_view(timeline: Timeline, preference: UserTimelinePreference | None) -> dict:
    shared_hierarchy = shared_hierarchy_filter(timeline)
    shared_lane_hierarchy = shared_lane_hierarchy_filter(timeline)
    shared_grid = shared_grid_frequency(timeline)
    if not preference:
        return {
            "hierarchy_filter": shared_hierarchy,
            "lane_hierarchy_filter": shared_lane_hierarchy,
            "expanded_branches": [],
            "table_preferences": {},
            "user_filter_ids": [],
            "sort_mode": "outline",
            "grid_frequency": resolved_grid_frequency(timeline, None),
            "visible_range_start": None,
            "visible_range_end": None,
            "shared_hierarchy_filter": shared_hierarchy,
            "shared_lane_hierarchy_filter": shared_lane_hierarchy,
            "shared_grid_frequency": shared_grid,
            "personal_overrides": {"hierarchy": False, "lane_hierarchy": False, "grid": False, "date_range": False},
            "revision": timeline.revision,
        }
    return {
        **model_dict(
            preference,
            "id",
            "user_id",
            "project_id",
            "timeline_id",
            "expanded_branches",
            "table_preferences",
            "user_filter_ids",
            "sort_mode",
            "visible_range_start",
            "visible_range_end",
        ),
        "hierarchy_filter": preference.hierarchy_filter or shared_hierarchy,
        "lane_hierarchy_filter": preference.lane_hierarchy_filter or shared_lane_hierarchy,
        "grid_frequency": resolved_grid_frequency(timeline, preference),
        "shared_hierarchy_filter": shared_hierarchy,
        "shared_lane_hierarchy_filter": shared_lane_hierarchy,
        "shared_grid_frequency": shared_grid,
        "personal_overrides": {
            "hierarchy": preference.hierarchy_filter is not None,
            "lane_hierarchy": preference.lane_hierarchy_filter is not None,
            "grid": preference.grid_frequency is not None,
            "date_range": preference.visible_range_start is not None,
        },
        "revision": timeline.revision,
    }


def lane_view(item: TimelineLane) -> dict:
    return model_dict(item, "id", "timeline_id", "parent_id", "label", "sort_order", "sibling_order", "collapsed", "base_height")


def flattened_lane_tree(lanes: list[TimelineLane]) -> list[TimelineLane]:
    by_parent: dict[UUID | None, list[TimelineLane]] = {}
    for lane in lanes:
        by_parent.setdefault(lane.parent_id, []).append(lane)
    for siblings in by_parent.values():
        siblings.sort(key=lambda item: (item.sibling_order, item.sort_order, str(item.id)))
    flattened: list[TimelineLane] = []
    visited: set[UUID] = set()

    def visit(parent_id: UUID | None) -> None:
        for lane in by_parent.get(parent_id, []):
            if lane.id in visited:
                continue
            visited.add(lane.id)
            flattened.append(lane)
            visit(lane.id)

    visit(None)
    for lane in sorted(lanes, key=lambda item: (item.sort_order, str(item.id))):
        if lane.id not in visited:
            lane.parent_id = None
            visited.add(lane.id)
            flattened.append(lane)
            visit(lane.id)
    return flattened


async def normalize_lane_tree_order(session: AsyncSession, lanes: list[TimelineLane]) -> list[TimelineLane]:
    flattened = flattened_lane_tree(lanes)
    temporary_start = min((item.sort_order for item in lanes), default=0) - len(lanes) - 1
    for index, lane in enumerate(flattened):
        lane.sort_order = temporary_start - index
    await session.flush()
    for index, lane in enumerate(flattened):
        lane.sort_order = index * ORDER_GAP
    return flattened


def task_view(item: Task) -> dict:
    return model_dict(item, "id", "model_object_id", "project_id", "title", "description", "status", "progress", "is_milestone", "metadata_values", "deliverables_revision")


def schedule_view(item: TimelineTask) -> dict:
    return model_dict(item, "id", "timeline_id", "task_id", "parent_id", "sibling_order", "lane_id", "stack_index", "start_date", "finish_date", "revision")


def dependency_view(item: TimelineDependency) -> dict:
    return model_dict(item, "id", "timeline_id", "predecessor_id", "successor_id", "dependency_type", "lag_days")


async def accessible_timeline(session: AsyncSession, timeline_id: UUID, user: User, minimum: str = "viewer") -> Timeline:
    timeline = await session.get(Timeline, timeline_id)
    if not timeline or timeline.deleted_at:
        raise HTTPException(status_code=404, detail="Timeline not found")
    await require_content_permission(
        session, timeline.project_id, user, "model_object", timeline.model_object_id,
        "edit" if minimum != "viewer" else "view",
    )
    return timeline


async def require_locked_project(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    minimum: str = "editor",
) -> Project:
    """Authorize, then serialize a project-scoped snapshot mutation."""
    await require_project_role(session, project_id, user, minimum)
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


async def locked_timeline(
    session: AsyncSession,
    timeline_id: UUID,
    user: User,
    minimum: str = "editor",
    *,
    placement_boards: bool = False,
) -> tuple[Timeline, list[Board]]:
    """Lock Project, optional placement Boards in UUID order, then Timeline."""
    preview = await session.get(Timeline, timeline_id)
    if preview is None or preview.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Timeline not found")
    project_id = preview.project_id
    await require_content_permission(
        session, project_id, user, "model_object", preview.model_object_id,
        "edit" if minimum != "viewer" else "view",
    )
    await require_locked_project(session, project_id, user, minimum)

    boards: list[Board] = []
    if placement_boards:
        board_ids = list(await session.scalars(
            select(TimelinePlacement.board_id)
            .where(TimelinePlacement.timeline_id == timeline_id)
            .order_by(TimelinePlacement.board_id)
        ))
        if board_ids:
            boards = list(await session.scalars(
                select(Board)
                .where(
                    Board.id.in_(board_ids),
                    Board.project_id == project_id,
                )
                .order_by(Board.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ))
            if len(boards) != len(set(board_ids)):
                raise HTTPException(status_code=409, detail={"code": "invalid_timeline_placement"})

    timeline = await session.scalar(
        select(Timeline)
        .where(
            Timeline.id == timeline_id,
            Timeline.project_id == project_id,
            Timeline.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if timeline is None:
        raise HTTPException(status_code=404, detail="Timeline not found")
    return timeline, boards


async def locked_task(
    session: AsyncSession,
    task_id: UUID,
    user: User,
    minimum: str = "editor",
) -> Task:
    """Lock Project before reloading a mutable Task row."""
    preview = await session.get(Task, task_id)
    if preview is None or preview.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Task not found")
    project_id = preview.project_id
    await require_locked_project(session, project_id, user, minimum)
    task = await session.scalar(
        select(Task)
        .where(Task.id == task_id, Task.project_id == project_id, Task.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


async def stored_result(session: AsyncSession, user: User, request_id: str, operation_type: str) -> dict | None:
    record = await session.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user.id,
        IdempotencyRecord.request_id == request_id,
        IdempotencyRecord.operation_type == operation_type,
    ))
    return record.result if record else None


def ensure_revision(timeline: Timeline, base_revision: int) -> None:
    if timeline.revision != base_revision:
        raise HTTPException(status_code=409, detail={"code": "stale_revision", "currentRevision": timeline.revision})


def validate_tree(items: list[TimelineTask]) -> None:
    by_id = {item.id: item for item in items}
    for item in items:
        seen = {item.id}
        cursor = item
        while cursor.parent_id:
            parent = by_id.get(cursor.parent_id)
            if parent is None:
                raise HTTPException(status_code=422, detail={"code": "missing_parent", "taskId": str(item.id)})
            if parent.id in seen:
                raise HTTPException(status_code=422, detail={"code": "hierarchy_cycle", "taskId": str(item.id)})
            seen.add(parent.id)
            cursor = parent


def validate_child_ranges(items: list[TimelineTask]) -> None:
    by_id = {item.id: item for item in items}
    for item in items:
        if not item.parent_id:
            continue
        parent = by_id.get(item.parent_id)
        if parent and (item.start_date < parent.start_date or item.finish_date > parent.finish_date):
            raise HTTPException(status_code=422, detail={
                "code": "outside_parent_range",
                "taskId": str(item.id),
                "parentId": str(parent.id),
                "parentStart": parent.start_date.isoformat(),
                "parentFinish": parent.finish_date.isoformat(),
            })


def validate_child_lanes(items: list[TimelineTask]) -> None:
    by_id = {item.id: item for item in items}
    for item in items:
        parent = by_id.get(item.parent_id) if item.parent_id else None
        if parent and item.lane_id != parent.lane_id:
            raise HTTPException(status_code=422, detail={
                "code": "child_lane_mismatch",
                "taskId": str(item.id),
                "parentId": str(parent.id),
                "requiredLaneId": str(parent.lane_id),
            })


def expand_ancestors_to_contain(
    item: TimelineTask,
    by_id: dict[UUID, TimelineTask],
    mark_changed,
) -> None:
    cursor = item
    while cursor.parent_id:
        parent = by_id[cursor.parent_id]
        new_start = min(parent.start_date, cursor.start_date)
        new_finish = max(parent.finish_date, cursor.finish_date)
        if new_start != parent.start_date or new_finish != parent.finish_date:
            parent.start_date = new_start
            parent.finish_date = new_finish
            mark_changed(parent)
        cursor = parent


async def commit_timeline_event(
    session: AsyncSession,
    timeline: Timeline,
    user: User,
    request_id: str,
    operation_type: str,
    event_type: str,
    changed: list[TimelineTask],
    deleted_timeline_task_ids: list[str] | None = None,
) -> dict:
    timeline.revision += 1
    for item in changed:
        item.revision += 1
    await session.flush()
    sequence = await next_project_sequence(session, timeline.project_id)
    result = {
        "clientRequestId": request_id,
        "revision": timeline.revision,
        "projectSequence": sequence,
        "timelineTasks": [schedule_view(item) for item in changed],
    }
    if deleted_timeline_task_ids:
        result["deletedTimelineTaskIds"] = deleted_timeline_task_ids
    session.add(IdempotencyRecord(
        user_id=user.id,
        request_id=request_id,
        operation_type=operation_type,
        result=result,
        expires_at=datetime.now(timezone.utc) + timedelta(days=2),
    ))
    await session.commit()
    await connections.broadcast(timeline.project_id, {
        "type": event_type,
        "projectId": str(timeline.project_id),
        "actorId": str(user.id),
        **result,
    })
    return result


async def commit_dependency_event(
    session: AsyncSession,
    timeline: Timeline,
    user: User,
    request_id: str,
    operation_type: str,
    dependencies: list[TimelineDependency],
    deleted_dependency_ids: list[str] | None = None,
) -> dict:
    timeline.revision += 1
    await session.flush()
    sequence = await next_project_sequence(session, timeline.project_id)
    result = {
        "clientRequestId": request_id,
        "revision": timeline.revision,
        "projectSequence": sequence,
        "timelineDependencies": [dependency_view(item) for item in dependencies],
    }
    if deleted_dependency_ids:
        result["deletedDependencyIds"] = deleted_dependency_ids
    session.add(IdempotencyRecord(
        user_id=user.id,
        request_id=request_id,
        operation_type=operation_type,
        result=result,
        expires_at=datetime.now(timezone.utc) + timedelta(days=2),
    ))
    await session.commit()
    await connections.broadcast(timeline.project_id, {
        "type": "timeline.dependencies.committed",
        "projectId": str(timeline.project_id),
        "actorId": str(user.id),
        **result,
    })
    return result


@router.post("/timelines", status_code=201)
async def create_timeline(
    payload: TimelineCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_locked_project(session, payload.project_id, user)
    model_object = await create_model_object(
        session, project_id=payload.project_id, object_type="timeline", name=payload.name,
    )
    timeline = Timeline(model_object_id=model_object.id, **{**payload.model_dump(), "name": model_object.name})
    session.add(timeline)
    await session.flush()
    result = timeline_view(timeline)
    await commit_structure(session, timeline.project_id, user, {"timeline": result})
    await session.refresh(timeline)
    return result


@router.get("/timelines/{timeline_id}")
async def get_timeline(
    timeline_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline = await accessible_timeline(session, timeline_id, user)
    lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id == timeline_id).order_by(TimelineLane.sort_order)))
    return {**timeline_view(timeline), "lanes": [lane_view(item) for item in lanes]}


@router.patch("/timelines/{timeline_id}")
async def patch_timeline(
    timeline_id: UUID,
    payload: TimelinePatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    values = payload.model_dump(exclude_none=True)
    timeline, placement_boards = await locked_timeline(
        session,
        timeline_id,
        user,
        placement_boards="name" in values,
    )
    range_start = values.get("range_start", timeline.range_start)
    range_end = values.get("range_end", timeline.range_end)
    if range_start and range_end and range_end < range_start:
        raise HTTPException(status_code=422, detail={"code": "invalid_date_range"})
    for field, value in values.items():
        setattr(timeline, field, value)
    if "name" in values:
        model_object = await session.scalar(
            select(ModelObject)
            .where(ModelObject.id == timeline.model_object_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if model_object:
            model_object.name = timeline.name
        placements = list(await session.scalars(
            select(TimelinePlacement)
            .where(TimelinePlacement.timeline_id == timeline.id)
            .order_by(TimelinePlacement.board_id, TimelinePlacement.id)
            .with_for_update()
        ))
        node_ids = [placement.canvas_node_id for placement in placements]
        nodes = list(await session.scalars(
            select(CanvasNode)
            .where(CanvasNode.id.in_(node_ids), CanvasNode.deleted_at.is_(None))
            .order_by(CanvasNode.board_id, CanvasNode.id)
            .with_for_update()
        )) if node_ids else []
        for node in nodes:
            node.label = {**(node.label or {}), "text": timeline.name}
            node.revision += 1
        combined_sources = list(await session.scalars(
            select(CombinedTimelineSource)
            .where(CombinedTimelineSource.timeline_id == timeline.id)
            .order_by(CombinedTimelineSource.view_id, CombinedTimelineSource.id)
            .with_for_update()
        ))
        for source in combined_sources:
            source.timeline_name = timeline.name
        if combined_sources:
            view_ids = sorted({source.view_id for source in combined_sources}, key=str)
            combined_views = list(await session.scalars(
                select(CombinedTimelineView)
                .where(CombinedTimelineView.id.in_(view_ids))
                .order_by(CombinedTimelineView.board_id, CombinedTimelineView.id)
                .with_for_update()
            ))
            for combined_view in combined_views:
                combined_view.revision += 1
            await session.execute(
                update(CombinedTimelineActivityLink)
                .where(CombinedTimelineActivityLink.source_timeline_id == timeline.id)
                .values(source_timeline_name=timeline.name)
            )
            known_board_ids = {board.id for board in placement_boards}
            additional_board_ids = sorted(
                {combined_view.board_id for combined_view in combined_views} - known_board_ids, key=str,
            )
            if additional_board_ids:
                placement_boards.extend(list(await session.scalars(
                    select(Board).where(Board.id.in_(additional_board_ids)).order_by(Board.id).with_for_update()
                )))
        for board in placement_boards:
            board.revision += 1
    timeline.revision += 1
    result = timeline_view(timeline)
    await commit_structure(session, timeline.project_id, user, {"timeline": result})
    return result


@router.delete("/timelines/{timeline_id}", status_code=204)
async def delete_timeline(
    timeline_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    timeline, placement_boards = await locked_timeline(
        session,
        timeline_id,
        user,
        "administrator",
        placement_boards=True,
    )
    timeline.deleted_at = datetime.now(timezone.utc)
    timeline.revision += 1
    placements = list(await session.scalars(
        select(TimelinePlacement)
        .where(TimelinePlacement.timeline_id == timeline.id)
        .order_by(TimelinePlacement.board_id, TimelinePlacement.id)
        .with_for_update()
    ))
    node_ids = [placement.canvas_node_id for placement in placements]
    nodes = list(await session.scalars(
        select(CanvasNode)
        .where(CanvasNode.id.in_(node_ids), CanvasNode.deleted_at.is_(None))
        .order_by(CanvasNode.board_id, CanvasNode.id)
        .with_for_update()
    )) if node_ids else []
    edges = list(await session.scalars(
        select(CanvasEdge)
        .where(
            CanvasEdge.board_id.in_([board.id for board in placement_boards]),
            CanvasEdge.deleted_at.is_(None),
            (
                CanvasEdge.source_node_id.in_(node_ids)
                | CanvasEdge.target_node_id.in_(node_ids)
            ),
        )
        .order_by(CanvasEdge.board_id, CanvasEdge.id)
        .with_for_update()
    )) if node_ids else []
    for edge in edges:
        edge.deleted_at = timeline.deleted_at
        edge.revision += 1
    for node in nodes:
        node.deleted_at = timeline.deleted_at
        node.revision += 1
    for placement in placements:
        await session.delete(placement)
    for board in placement_boards:
        board.revision += 1
    model_object = await session.scalar(
        select(ModelObject)
        .where(ModelObject.id == timeline.model_object_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if model_object:
        model_object.deleted_at = timeline.deleted_at
    await commit_structure(session, timeline.project_id, user, {"entityType": "timeline", "entityId": str(timeline.id)}, "entity.deleted")


@router.get("/timelines/{timeline_id}/tasks")
async def get_timeline_tasks(
    timeline_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline = await accessible_timeline(session, timeline_id, user)
    schedules = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id).order_by(TimelineTask.sibling_order)))
    tasks = list(await session.scalars(select(Task).where(Task.id.in_([item.task_id for item in schedules]), Task.deleted_at.is_(None)))) if schedules else []
    return {"revision": timeline.revision, "tasks": [task_view(item) for item in tasks], "timelineTasks": [schedule_view(item) for item in schedules]}


@router.post("/timelines/{timeline_id}/history/restore")
async def restore_timeline_history(
    timeline_id: UUID,
    payload: TimelineHistoryRestoreRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Atomically restore one timeline to a client history checkpoint."""
    timeline, placement_boards = await locked_timeline(
        session,
        timeline_id,
        user,
        placement_boards=True,
    )
    previous_name = timeline.name
    operation_type = f"timeline-history-restore:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    state = payload.state
    if state.timeline.range_start and state.timeline.range_end and state.timeline.range_end < state.timeline.range_start:
        raise HTTPException(status_code=422, detail={"code": "invalid_date_range"})

    desired_lanes = {item.id: item for item in state.lanes}
    desired_schedules = {item.id: item for item in state.timeline_tasks}
    desired_tasks = {item.id: item for item in state.tasks}
    desired_dependencies = {item.id: item for item in state.dependencies}
    desired_assignments = {item.id: item for item in state.assignments}
    if len(desired_lanes) != len(state.lanes) or len({item.sort_order for item in state.lanes}) != len(state.lanes):
        raise HTTPException(status_code=422, detail={"code": "invalid_lane_state"})
    if any(item.parent_id is not None and item.parent_id not in desired_lanes for item in state.lanes):
        raise HTTPException(status_code=422, detail={"code": "invalid_lane_parent"})
    for lane_id in desired_lanes:
        visited: set[UUID] = set()
        cursor: UUID | None = lane_id
        while cursor is not None:
            if cursor in visited:
                raise HTTPException(status_code=422, detail={"code": "lane_cycle"})
            visited.add(cursor)
            cursor = desired_lanes[cursor].parent_id
    if len(desired_schedules) != len(state.timeline_tasks):
        raise HTTPException(status_code=422, detail={"code": "invalid_schedule_state"})
    schedule_ids = set(desired_schedules)
    task_ids = {item.task_id for item in state.timeline_tasks}
    if task_ids != set(desired_tasks):
        raise HTTPException(status_code=422, detail={"code": "invalid_task_state"})
    if any(item.lane_id not in desired_lanes or (item.parent_id and item.parent_id not in schedule_ids) for item in state.timeline_tasks):
        raise HTTPException(status_code=422, detail={"code": "invalid_schedule_reference"})
    if any(item.predecessor_id not in schedule_ids or item.successor_id not in schedule_ids for item in state.dependencies):
        raise HTTPException(status_code=422, detail={"code": "invalid_dependency_endpoint"})
    if any(item.task_id not in task_ids for item in state.assignments):
        raise HTTPException(status_code=422, detail={"code": "invalid_assignment_task"})

    current_lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id == timeline_id)))
    current_schedules = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    current_dependencies = list(await session.scalars(select(TimelineDependency).where(TimelineDependency.timeline_id == timeline_id)))
    existing_tasks = list(await session.scalars(select(Task).where(Task.id.in_(task_ids), Task.deleted_at.is_(None)))) if task_ids else []
    if len(existing_tasks) != len(task_ids) or any(item.project_id != timeline.project_id for item in existing_tasks):
        raise HTTPException(status_code=422, detail={"code": "invalid_task"})

    current_lane_by_id = {item.id: item for item in current_lanes}
    for lane_id in desired_lanes:
        existing = await session.get(TimelineLane, lane_id)
        if existing and existing.timeline_id != timeline_id:
            raise HTTPException(status_code=422, detail={"code": "invalid_lane_state"})
    for index, lane in enumerate(current_lanes):
        lane.parent_id = None
        lane.sort_order = 1_000_000 + index
    await session.flush()
    for lane_id, desired in desired_lanes.items():
        lane = current_lane_by_id.get(lane_id)
        if not lane:
            lane = TimelineLane(id=lane_id, timeline_id=timeline_id)
            session.add(lane)
            current_lane_by_id[lane_id] = lane
        lane.label = desired.label
        lane.sort_order = desired.sort_order
        lane.sibling_order = desired.sibling_order
        lane.collapsed = desired.collapsed
        lane.base_height = desired.base_height
    await session.flush()
    for lane_id, desired in desired_lanes.items():
        current_lane_by_id[lane_id].parent_id = desired.parent_id
    await session.flush()

    current_schedule_by_id = {item.id: item for item in current_schedules}
    for schedule_id in desired_schedules:
        existing = await session.get(TimelineTask, schedule_id)
        if existing and existing.timeline_id != timeline_id:
            raise HTTPException(status_code=422, detail={"code": "invalid_schedule_state"})
    for schedule in current_schedules:
        schedule.parent_id = None
    await session.flush()
    for schedule_id, desired in desired_schedules.items():
        schedule = current_schedule_by_id.get(schedule_id)
        if not schedule:
            schedule = TimelineTask(id=schedule_id, timeline_id=timeline_id, task_id=desired.task_id)
            session.add(schedule)
            current_schedule_by_id[schedule_id] = schedule
        elif schedule.task_id != desired.task_id:
            raise HTTPException(status_code=422, detail={"code": "invalid_schedule_state"})
        schedule.parent_id = None
        schedule.sibling_order = desired.sibling_order
        schedule.lane_id = desired.lane_id
        schedule.stack_index = desired.stack_index
        schedule.start_date = desired.start_date
        schedule.finish_date = desired.finish_date
        schedule.revision = (schedule.revision or 0) + 1
    await session.flush()
    for schedule_id, desired in desired_schedules.items():
        current_schedule_by_id[schedule_id].parent_id = desired.parent_id

    current_dependency_by_id = {item.id: item for item in current_dependencies}
    for dependency in current_dependencies:
        if dependency.id not in desired_dependencies:
            await session.delete(dependency)
    for dependency_id, desired in desired_dependencies.items():
        dependency = current_dependency_by_id.get(dependency_id)
        if not dependency:
            existing = await session.get(TimelineDependency, dependency_id)
            if existing:
                raise HTTPException(status_code=422, detail={"code": "invalid_dependency_state"})
            dependency = TimelineDependency(id=dependency_id, timeline_id=timeline_id)
            session.add(dependency)
        dependency.predecessor_id = desired.predecessor_id
        dependency.successor_id = desired.successor_id
        dependency.dependency_type = desired.dependency_type
        dependency.lag_days = desired.lag_days

    for schedule in current_schedules:
        if schedule.id not in desired_schedules:
            await session.delete(schedule)
    await session.flush()
    for lane in current_lanes:
        if lane.id not in desired_lanes:
            await session.delete(lane)

    for task in existing_tasks:
        desired = desired_tasks[task.id]
        task.title = desired.title
        task.description = desired.description
        task.status = desired.status
        task.progress = desired.progress
        task.is_milestone = desired.is_milestone
        task.metadata_values = desired.metadata_values
        model_object = await session.get(ModelObject, task.model_object_id)
        if model_object:
            model_object.name = desired.title

    # A schedule history entry does not own the underlying project task. When a
    # schedule is removed, keep that task's assignments unless the task remains
    # in the restored timeline state and its assignment set is explicitly part
    # of the checkpoint.
    current_assignments = list(await session.scalars(select(TaskAssignment).where(TaskAssignment.task_id.in_(task_ids)))) if task_ids else []
    current_assignment_by_id = {item.id: item for item in current_assignments}
    for assignment in current_assignments:
        if assignment.id not in desired_assignments:
            await session.delete(assignment)
    for assignment_id, desired in desired_assignments.items():
        assignment = current_assignment_by_id.get(assignment_id)
        if not assignment:
            existing = await session.get(TaskAssignment, assignment_id)
            if existing:
                raise HTTPException(status_code=422, detail={"code": "invalid_assignment_state"})
            assignment = TaskAssignment(id=assignment_id, task_id=desired.task_id)
            session.add(assignment)
        assignment.task_id = desired.task_id
        assignment.user_id = desired.user_id
        assignment.subject_key = desired.subject_key
        assignment.subject_label = desired.subject_label
        assignment.responsibility = desired.responsibility

    timeline.name = state.timeline.name
    timeline.range_start = state.timeline.range_start
    timeline.range_end = state.timeline.range_end
    timeline.display_config = state.timeline.display_config
    timeline.revision += 1
    model_object = await session.get(ModelObject, timeline.model_object_id)
    if model_object:
        model_object.name = timeline.name
    if timeline.name != previous_name:
        placements = list(await session.scalars(
            select(TimelinePlacement)
            .where(TimelinePlacement.timeline_id == timeline.id)
            .order_by(TimelinePlacement.board_id, TimelinePlacement.id)
            .with_for_update()
        ))
        node_ids = [placement.canvas_node_id for placement in placements]
        nodes = list(await session.scalars(
            select(CanvasNode)
            .where(CanvasNode.id.in_(node_ids), CanvasNode.deleted_at.is_(None))
            .order_by(CanvasNode.board_id, CanvasNode.id)
            .with_for_update()
        )) if node_ids else []
        for node in nodes:
            node.label = {**(node.label or {}), "text": timeline.name}
            node.revision += 1
        for board in placement_boards:
            board.revision += 1
    await session.flush()
    validate_tree(list(current_schedule_by_id[item_id] for item_id in desired_schedules))
    validate_child_ranges(list(current_schedule_by_id[item_id] for item_id in desired_schedules))
    validate_child_lanes(list(current_schedule_by_id[item_id] for item_id in desired_schedules))

    sequence = await next_project_sequence(session, timeline.project_id)
    result = {"revision": timeline.revision, "projectSequence": sequence}
    session.add(IdempotencyRecord(
        user_id=user.id, request_id=payload.client_request_id, operation_type=operation_type,
        result=result, expires_at=datetime.now(timezone.utc) + timedelta(days=2),
    ))
    await session.commit()
    await connections.broadcast(timeline.project_id, {
        "type": "timeline.history.restored", "projectId": str(timeline.project_id),
        "projectSequence": sequence, "actorId": str(user.id), "timelineId": str(timeline.id),
        "revision": timeline.revision,
    })
    return result


def import_outline_map(items: list[TimelineTask], lanes: list[TimelineLane]) -> dict[str, TimelineTask]:
    """Mirror the client WBS ordering so exported outline codes round-trip reliably."""
    by_id = {item.id: item for item in items}
    lane_position = {lane.id: index for index, lane in enumerate(sorted(lanes, key=lambda lane: lane.sort_order))}
    fallback = {
        item.id: index for index, item in enumerate(sorted(items, key=lambda item: (
            lane_position.get(item.lane_id, 10**9), item.stack_index, item.start_date, str(item.id),
        )))
    }
    children: dict[UUID | None, list[TimelineTask]] = {}
    for item in items:
        parent_id = item.parent_id if item.parent_id in by_id and item.parent_id != item.id else None
        children.setdefault(parent_id, []).append(item)
    for siblings in children.values():
        siblings.sort(key=lambda item: (item.sibling_order, fallback[item.id]))
    result: dict[str, TimelineTask] = {}
    visited: set[UUID] = set()

    def visit(parent_id: UUID | None, prefix: list[int]) -> None:
        for index, item in enumerate(children.get(parent_id, []), start=1):
            if item.id in visited:
                continue
            visited.add(item.id)
            path = [*prefix, index]
            result[".".join(map(str, path))] = item
            visit(item.id, path)

    visit(None, [])
    return result


def import_date(value: str) -> date | None:
    text = value.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        for pattern in ("%d-%b-%y", "%d-%b-%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(text, pattern).date()
            except ValueError:
                continue
        return None


@router.post("/timelines/{timeline_id}/import")
async def import_timeline(
    timeline_id: UUID,
    payload: TimelineImportRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Preview or atomically apply rows parsed from the timeline XLSX contract."""
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"timeline-import:{timeline_id}"
    if not payload.dry_run and (stored := await stored_result(session, user, payload.client_request_id, operation_type)):
        return stored
    ensure_revision(timeline, payload.base_revision)

    lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id == timeline_id).order_by(TimelineLane.sort_order)))
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    task_ids = [item.task_id for item in items]
    tasks = list(await session.scalars(select(Task).where(Task.id.in_(task_ids), Task.deleted_at.is_(None)))) if task_ids else []
    dependencies = list(await session.scalars(select(TimelineDependency).where(TimelineDependency.timeline_id == timeline_id)))
    assignments = list(await session.scalars(select(TaskAssignment).where(TaskAssignment.task_id.in_(task_ids)))) if task_ids else []
    task_deliverables = list(await session.scalars(
        select(TaskDeliverable).where(TaskDeliverable.task_id.in_(task_ids)).order_by(TaskDeliverable.task_id, TaskDeliverable.sort_order, TaskDeliverable.id)
    )) if task_ids else []
    project = await session.get(Project, timeline.project_id)
    member_ids = list(await session.scalars(select(ProjectMembership.user_id).where(ProjectMembership.project_id == timeline.project_id)))
    if project and project.owner_id not in member_ids:
        member_ids.append(project.owner_id)
    project_users = list(await session.scalars(select(User).where(User.id.in_(member_ids), User.is_active.is_(True)))) if member_ids else []

    issues: list[dict[str, Any]] = []
    summary = {
        "totalRows": len(payload.rows), "acceptedRows": 0, "skippedRows": 0,
        "createdActivities": 0, "updatedActivities": 0, "createdLanes": 0,
        "createdAssignments": 0, "createdDependencies": 0, "createdProjectUsers": 0,
        "createdDeliverables": 0, "updatedDeliverables": 0, "removedDeliverables": 0, "unchangedDeliverables": 0,
    }

    def issue(severity: str, category: str, row_number: int | None, message: str) -> None:
        issues.append({"severity": severity, "category": category, "rowNumber": row_number, "message": message})

    outline_items = import_outline_map(items, lanes)
    item_by_id = {item.id: item for item in items}
    task_by_id = {task.id: task for task in tasks}
    normalized_titles: dict[str, list[TimelineTask]] = {}
    for item in items:
        task = task_by_id.get(item.task_id)
        if task:
            normalized_titles.setdefault(task.title.strip().casefold(), []).append(item)
    lane_by_name = {lane.label.strip().casefold(): lane for lane in lanes}
    user_by_name = {member.display_name.strip().casefold(): member for member in project_users}
    row_items: dict[str, TimelineTask] = dict(outline_items)
    processed: list[tuple[Any, TimelineTask, Task]] = []
    seen_outlines: set[str] = set()
    status_aliases = {
        "not started": "not_started", "not_started": "not_started", "todo": "not_started",
        "in progress": "in_progress", "in_progress": "in_progress", "active": "in_progress",
        "blocked": "blocked", "complete": "complete", "completed": "complete", "done": "complete",
    }
    explicit_dates = [parsed for row in payload.rows for value in (row.start, row.finish) if (parsed := import_date(value))]
    fallback_date = timeline.range_start or (min(explicit_dates) if explicit_dates else datetime.now(timezone.utc).date())

    def parse_progress(value: str, row_number: int, fallback: int) -> int:
        text = value.strip().removesuffix("%").strip()
        if not text:
            return fallback
        try:
            parsed = round(float(text))
        except ValueError:
            issue("warning", "Value amendments", row_number, f"Progress '{value}' was not understood and was left unchanged.")
            return fallback
        clamped = max(0, min(100, parsed))
        if clamped != parsed:
            issue("warning", "Value amendments", row_number, f"Progress {parsed} was clamped to {clamped}.")
        return clamped

    ordered_rows = sorted(payload.rows, key=lambda row: (row.outline.strip().count("."), row.row_number))
    for row in ordered_rows:
        outline = row.outline.strip()
        title = row.activity.strip()
        if not title:
            issue("error", "Unresolved rows", row.row_number, "Activity is blank, so this row cannot be imported.")
            summary["skippedRows"] += 1
            continue
        if outline and outline in seen_outlines:
            issue("error", "Unresolved rows", row.row_number, f"Outline {outline} is duplicated in the workbook.")
            summary["skippedRows"] += 1
            continue
        if outline:
            seen_outlines.add(outline)

        item = outline_items.get(outline) if outline else None
        if not item:
            title_matches = normalized_titles.get(title.casefold(), [])
            if len(title_matches) == 1:
                item = title_matches[0]
                issue("warning", "Match guesses", row.row_number, f"Matched '{title}' by its unique activity name because outline {outline or 'was blank'} did not match.")
            elif len(title_matches) > 1:
                issue("error", "Unresolved rows", row.row_number, f"'{title}' matches more than one existing activity and could not be resolved safely.")
                summary["skippedRows"] += 1
                continue

        existing_task = task_by_id.get(item.task_id) if item else None
        parent_item = item_by_id.get(item.parent_id) if item and item.parent_id else None
        if not item and outline and "." in outline:
            parent_outline = outline.rsplit(".", 1)[0]
            parent_item = row_items.get(parent_outline)
            if not parent_item:
                issue("error", "Unresolved hierarchy", row.row_number, f"Parent outline {parent_outline} was not found, so this row cannot be imported.")
                summary["skippedRows"] += 1
                continue

        start = import_date(row.start)
        finish = import_date(row.finish)
        missing_start = start is None
        missing_finish = finish is None
        if payload.missing_date_strategy == "skip_row" and (missing_start or missing_finish):
            missing_fields = " and ".join(field for field, missing in (("Start", missing_start), ("Finish", missing_finish)) if missing)
            issue("error", "Missing dates", row.row_number, f"{missing_fields} was missing or invalid, so this row was skipped by the selected import rule.")
            summary["skippedRows"] += 1
            continue
        date_warnings: dict[str, bool] = {}
        inherit_parent_dates = payload.missing_date_strategy == "closest_parent"
        inherited_start = parent_item.start_date if parent_item and inherit_parent_dates else None
        inherited_finish = parent_item.finish_date if parent_item and inherit_parent_dates else None
        parent_task = task_by_id.get(parent_item.task_id) if parent_item else None
        parent_date_warnings = (parent_task.metadata_values or {}).get("_costruct_date_warnings", {}) if parent_task else {}
        ancestry_has_source_start = bool(inherited_start and not parent_date_warnings.get("start"))
        ancestry_has_source_finish = bool(inherited_finish and not parent_date_warnings.get("finish"))
        if not start:
            start = inherited_start or fallback_date
            if ancestry_has_source_start:
                issue("warning", "Missing dates", row.row_number, "Start was inherited from the nearest parent activity.")
            else:
                date_warnings["start"] = True
                issue("warning", "Missing dates", row.row_number, "Start used the timeline fallback because no eligible parent date was available. The value is highlighted for completion.")
        if not finish:
            finish = inherited_finish or fallback_date
            if ancestry_has_source_finish:
                issue("warning", "Missing dates", row.row_number, "Finish was inherited from the nearest parent activity.")
            else:
                date_warnings["finish"] = True
                issue("warning", "Missing dates", row.row_number, "Finish used the timeline fallback because no eligible parent date was available. The value is highlighted for completion.")
        if finish < start:
            finish = start
            issue("warning", "Value amendments", row.row_number, "Finish was before Start after date inheritance and was set equal to Start.")

        requested_lane = row.lane.strip()
        lane = lane_by_name.get(requested_lane.casefold()) if requested_lane else None
        if parent_item:
            parent_lane = next(candidate for candidate in lanes if candidate.id == parent_item.lane_id)
            if not lane or lane.id != parent_lane.id:
                issue("warning", "Hierarchy amendments", row.row_number, f"Inherited lane '{parent_lane.label}' from parent outline {outline.rsplit('.', 1)[0]}.")
            lane = parent_lane
        elif requested_lane and not lane:
            lane = TimelineLane(timeline_id=timeline_id, label=requested_lane[:200], sort_order=len(lanes), collapsed=False, base_height=56)
            session.add(lane)
            await session.flush()
            lanes.append(lane)
            lane_by_name[requested_lane.casefold()] = lane
            summary["createdLanes"] += 1
            issue("warning", "Created references", row.row_number, f"Created the missing lane '{requested_lane}'.")
        if not lane:
            lane = (next((candidate for candidate in lanes if item and candidate.id == item.lane_id), None) or (lanes[0] if lanes else None))
        if not lane:
            lane = TimelineLane(timeline_id=timeline_id, label="Work", sort_order=0, collapsed=False, base_height=56)
            session.add(lane)
            await session.flush()
            lanes.append(lane)
            lane_by_name["work"] = lane
            summary["createdLanes"] += 1
            issue("warning", "Created references", row.row_number, "Created a default 'Work' lane because the row did not specify one.")

        status_text = row.status.strip().casefold()
        status = status_aliases.get(status_text) if status_text else (existing_task.status if existing_task else "not_started")
        if status_text and not status:
            status = existing_task.status if existing_task else "not_started"
            issue("warning", "Value amendments", row.row_number, f"Status '{row.status}' was not recognised and was set to {status.replace('_', ' ')}.")
        progress = parse_progress(row.progress, row.row_number, existing_task.progress if existing_task else 0)
        description = row.notes if row.notes is not None else (existing_task.description if existing_task else "")
        if status == "blocked" and not description.strip():
            issue("warning", "Missing notes", row.row_number, "The activity is blocked without an explanation. Add Notes so the blocker is visible in the timeline.")

        if item and existing_task:
            changed = False
            for field, value in (("title", title), ("description", description), ("status", status), ("progress", progress)):
                if getattr(existing_task, field) != value:
                    setattr(existing_task, field, value)
                    changed = True
            if existing_task.title == title:
                model_object = await session.get(ModelObject, existing_task.model_object_id)
                if model_object and model_object.name != title:
                    model_object.name = title
            next_metadata = {**(existing_task.metadata_values or {}), **row.metadata}
            if date_warnings:
                next_metadata["_costruct_date_warnings"] = date_warnings
            else:
                next_metadata.pop("_costruct_date_warnings", None)
            if next_metadata != existing_task.metadata_values:
                existing_task.metadata_values = next_metadata
                changed = True
            if item.start_date != start or item.finish_date != finish or item.lane_id != lane.id:
                item.start_date, item.finish_date, item.lane_id = start, finish, lane.id
                item.revision += 1
                changed = True
            if changed:
                summary["updatedActivities"] += 1
            task = existing_task
        else:
            model_object = await create_model_object(session, project_id=timeline.project_id, object_type="activity", name=title)
            task = Task(
                model_object_id=model_object.id, project_id=timeline.project_id, title=model_object.name,
                description=description, status=status, progress=progress, is_milestone=start == finish,
                metadata_values={**row.metadata, **({"_costruct_date_warnings": date_warnings} if date_warnings else {})},
            )
            session.add(task)
            await session.flush()
            sibling_order = max(0, int(outline.rsplit(".", 1)[-1]) - 1) if outline and outline.rsplit(".", 1)[-1].isdigit() else len(items)
            item = TimelineTask(
                timeline_id=timeline_id, task_id=task.id, parent_id=parent_item.id if parent_item else None,
                sibling_order=sibling_order, lane_id=lane.id, stack_index=0, start_date=start, finish_date=finish,
            )
            session.add(item)
            await session.flush()
            items.append(item)
            item_by_id[item.id] = item
            task_by_id[task.id] = task
            summary["createdActivities"] += 1
        if outline:
            row_items[outline] = item
        processed.append((row, item, task))
        summary["acceptedRows"] += 1

    # Hierarchy ranges and lanes are amended conservatively instead of rejecting otherwise usable rows.
    by_item_id = {item.id: item for item in items}
    lane_amended = False
    for _ in range(len(items)):
        changed_lane = False
        for candidate in items:
            parent = by_item_id.get(candidate.parent_id) if candidate.parent_id else None
            if parent and candidate.lane_id != parent.lane_id:
                candidate.lane_id = parent.lane_id
                candidate.revision += 1
                changed_lane = True
                lane_amended = True
        if not changed_lane:
            break
    if lane_amended:
        issue("warning", "Hierarchy amendments", None, "Nested activities inherited their parent lane.")
    for _, item, _ in processed:
        cursor = item
        while cursor.parent_id and cursor.parent_id in by_item_id:
            parent = by_item_id[cursor.parent_id]
            new_start, new_finish = min(parent.start_date, cursor.start_date), max(parent.finish_date, cursor.finish_date)
            if (new_start, new_finish) != (parent.start_date, parent.finish_date):
                parent.start_date, parent.finish_date = new_start, new_finish
                parent.revision += 1
                issue("warning", "Hierarchy amendments", None, "Expanded a parent date range to contain imported child activities.")
            cursor = parent

    responsibility_names = {"responsible", "accountable", "consulted", "informed"}
    assignment_keys = {(item.task_id, item.subject_key, item.responsibility) for item in assignments}
    for row, item, task in processed:
        for token in filter(None, (part.strip() for part in re.split(r"[,;/]", row.assignments))):
            match = re.fullmatch(r"(.+?)\s*\((responsible|accountable|consulted|informed)\)", token, re.IGNORECASE)
            label = (match.group(1) if match else token).strip()
            responsibility = match.group(2).casefold() if match else "responsible"
            if responsibility not in responsibility_names:
                responsibility = "responsible"
            member = user_by_name.get(label.casefold())
            if not member:
                member, _, created = await ensure_named_project_user(
                    session, project_id=timeline.project_id, display_name=label,
                )
                user_by_name[member.display_name.strip().casefold()] = member
                if created:
                    summary["createdProjectUsers"] += 1
                    issue("warning", "Created references", row.row_number, f"Created project user '{member.display_name}' without an email address.")
            key = (task.id, f"user:{member.id}", responsibility)
            if key not in assignment_keys:
                session.add(TaskAssignment(task_id=task.id, user_id=member.id, subject_key=key[1], subject_label=member.display_name, responsibility=responsibility))
                assignment_keys.add(key)
                summary["createdAssignments"] += 1

    dependency_keys = {(item.predecessor_id, item.successor_id) for item in dependencies}
    graph: dict[UUID, set[UUID]] = {}
    for dependency in dependencies:
        graph.setdefault(dependency.predecessor_id, set()).add(dependency.successor_id)

    def would_cycle(predecessor_id: UUID, successor_id: UUID) -> bool:
        pending, visited = [successor_id], set()
        while pending:
            current = pending.pop()
            if current == predecessor_id:
                return True
            if current not in visited:
                visited.add(current)
                pending.extend(graph.get(current, set()))
        return False

    dependency_types = {"FS": "finish_to_start", "SS": "start_to_start", "FF": "finish_to_finish", "SF": "start_to_finish"}
    for row, successor, _ in processed:
        for token in filter(None, (part.strip() for part in re.split(r"[,;]", row.dependencies))):
            match = re.fullmatch(r"(.+?)(?:\s+(FS|SS|FF|SF)([+-]\d+)d?)?", token, re.IGNORECASE)
            reference = match.group(1).strip() if match else token
            predecessor = row_items.get(reference)
            if not predecessor:
                issue("warning", "Unresolved dependencies", row.row_number, f"Dependency '{token}' was not added because its predecessor outline was not found.")
                continue
            dep_type = dependency_types.get((match.group(2) or "FS").upper(), "finish_to_start") if match else "finish_to_start"
            lag = int(match.group(3) or 0) if match else 0
            dependency_key = (predecessor.id, successor.id)
            if predecessor.id == successor.id or would_cycle(*dependency_key):
                issue("error", "Unresolved dependencies", row.row_number, f"Dependency '{token}' was skipped because it would create a cycle or self-reference.")
                continue
            if dependency_key not in dependency_keys:
                session.add(TimelineDependency(timeline_id=timeline_id, predecessor_id=predecessor.id, successor_id=successor.id, dependency_type=dep_type, lag_days=max(-3650, min(3650, lag))))
                dependency_keys.add(dependency_key)
                graph.setdefault(predecessor.id, set()).add(successor.id)
                summary["createdDependencies"] += 1

    if payload.deliverables is not None:
        if payload.workbook_project_id and payload.workbook_project_id != timeline.project_id:
            issue("error", "Deliverables", None, "The workbook belongs to a different Costruct project.")
        if payload.workbook_timeline_id and payload.workbook_timeline_id != timeline.id:
            issue("error", "Deliverables", None, "The workbook belongs to a different Costruct timeline.")

        current_task_ids = {item.task_id for item in items}
        current_tasks = {task.id: task for task in task_by_id.values() if task.id in current_task_ids}
        deliverable_title_matches: dict[str, list[Task]] = {}
        for task in current_tasks.values():
            deliverable_title_matches.setdefault(task.title.strip().casefold(), []).append(task)
        existing_by_task: dict[UUID, list[TaskDeliverable]] = {task_id: [] for task_id in current_task_ids}
        for deliverable in task_deliverables:
            existing_by_task.setdefault(deliverable.task_id, []).append(deliverable)
        raw_batches: dict[UUID, list[dict[str, Any]]] = {
            task_id: ([] if payload.deliverables_mode == "replace" else [
                {field: getattr(deliverable, field) for field in MUTABLE_DELIVERABLE_FIELDS}
                for deliverable in existing_by_task.get(task_id, [])
            ])
            for task_id in current_task_ids
        }
        seen_keys: set[tuple[UUID, str]] = set()
        deliverables_valid = not any(item["severity"] == "error" and item["category"] == "Deliverables" for item in issues)
        native_field = {
            "project_document": "project_document_id", "board": "board_id",
            "bpmn_definition": "bpmn_definition_id", "project_version": "project_version_id",
        }
        for imported in payload.deliverables:
            deliverable_task: Task | None = None
            if imported.activity_id:
                try:
                    activity_id = UUID(imported.activity_id)
                except ValueError:
                    activity_id = None
                deliverable_task = current_tasks.get(activity_id) if activity_id else None
                if deliverable_task is None:
                    issue("error", "Deliverables", imported.row_number, "Activity ID does not identify an activity in this timeline.")
                    deliverables_valid = False
                    continue
            elif imported.outline:
                schedule = row_items.get(imported.outline.strip())
                deliverable_task = current_tasks.get(schedule.task_id) if schedule else None
                if deliverable_task is None:
                    issue("error", "Deliverables", imported.row_number, f"Outline {imported.outline} did not identify an activity in this timeline.")
                    deliverables_valid = False
                    continue
            else:
                matches = deliverable_title_matches.get(imported.activity.strip().casefold(), [])
                if len(matches) != 1:
                    issue("error", "Deliverables", imported.row_number, "Activity fallback is missing or ambiguous; supply Activity ID or a unique Outline.")
                    deliverables_valid = False
                    continue
                deliverable_task = matches[0]
            deliverable_key = (deliverable_task.id, imported.external_key)
            if deliverable_key in seen_keys:
                issue("error", "Deliverables", imported.row_number, f"Deliverable key {imported.external_key} is duplicated for this activity.")
                deliverables_valid = False
                continue
            seen_keys.add(deliverable_key)
            try:
                sort_order = int(imported.sort_order) if imported.sort_order.strip() else len(raw_batches[deliverable_task.id])
                if sort_order < 0:
                    raise ValueError
            except ValueError:
                issue("error", "Deliverables", imported.row_number, "Sort Order must be a non-negative integer.")
                deliverables_valid = False
                continue
            values: dict[str, Any] = {
                "external_key": imported.external_key, "kind": imported.kind, "title": imported.title,
                "status": imported.status.casefold(), "sort_order": sort_order,
                "repository": imported.repository or None, "source_revision": imported.source_revision or None,
                "repository_path": imported.repository_path or None, "sha256": imported.sha256 or None,
                "external_url": imported.url or None, "notes": imported.notes or None,
                "project_document_id": None, "board_id": None, "bpmn_definition_id": None, "project_version_id": None,
            }
            ref_field = native_field.get(imported.kind)
            if imported.resource_id:
                if not ref_field:
                    issue("error", "Deliverables", imported.row_number, "Costruct Resource ID is only valid for native deliverable kinds.")
                    deliverables_valid = False
                    continue
                values[ref_field] = imported.resource_id
            current_batch = raw_batches[deliverable_task.id]
            existing_index = next((index for index, item in enumerate(current_batch) if item["external_key"] == imported.external_key), None)
            if existing_index is None:
                current_batch.append(values)
            else:
                current_batch[existing_index] = values

        canonical_batches: dict[UUID, list[dict[str, Any]]] = {}
        if deliverables_valid:
            try:
                canonical_batches = await validate_deliverable_batches(session, timeline.project_id, raw_batches)
            except DeliverableValidationError as error:
                issue("error", "Deliverables", error.detail.get("index"), error.detail["message"])
                deliverables_valid = False
        if deliverables_valid:
            for task_id, desired in canonical_batches.items():
                existing = existing_by_task.get(task_id, [])
                existing_by_key = {item.external_key: item for item in existing}
                desired_by_key = {item["external_key"]: item for item in desired}
                task_changed = False
                for obsolete in existing:
                    if obsolete.external_key not in desired_by_key:
                        await session.delete(obsolete)
                        summary["removedDeliverables"] += 1
                        task_changed = True
                for values in desired:
                    current = existing_by_key.get(values["external_key"])
                    if current is None:
                        session.add(TaskDeliverable(
                            project_id=timeline.project_id, task_id=task_id,
                            created_by_id=user.id, updated_by_id=user.id, **values,
                        ))
                        summary["createdDeliverables"] += 1
                        task_changed = True
                    elif any(getattr(current, field) != values[field] for field in MUTABLE_DELIVERABLE_FIELDS):
                        for field, value in values.items():
                            setattr(current, field, value)
                        current.updated_by_id = user.id
                        summary["updatedDeliverables"] += 1
                        task_changed = True
                    else:
                        summary["unchangedDeliverables"] += 1
                if task_changed and task_id in current_tasks:
                    current_tasks[task_id].deliverables_revision += 1

    changed = any(value for key, value in summary.items() if key not in {
        "totalRows", "acceptedRows", "skippedRows", "unchangedDeliverables",
    })
    has_errors = any(item["severity"] == "error" for item in issues)
    report = {
        "dryRun": payload.dry_run, "canImport": summary["acceptedRows"] > 0 and not has_errors,
        "summary": summary, "issues": issues,
    }
    if payload.dry_run:
        await session.rollback()
        return report

    if has_errors:
        await session.rollback()
        raise HTTPException(status_code=422, detail={"code": "timeline_import_validation_failed", "report": report})
    if changed:
        timeline.revision += 1
    await session.flush()
    sequence = await next_project_sequence(session, timeline.project_id)
    report.update({"dryRun": False, "revision": timeline.revision, "projectSequence": sequence})
    session.add(IdempotencyRecord(
        user_id=user.id, request_id=payload.client_request_id, operation_type=operation_type,
        result=report, expires_at=datetime.now(timezone.utc) + timedelta(days=2),
    ))
    await session.commit()
    await connections.broadcast(timeline.project_id, {
        "type": "timeline.import.committed", "projectId": str(timeline.project_id),
        "projectSequence": sequence, "actorId": str(user.id), "timelineId": str(timeline.id),
        "revision": timeline.revision,
    })
    return report


@router.post("/timelines/{timeline_id}/lanes", status_code=201)
async def create_lane(
    timeline_id: UUID,
    payload: LaneCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    if payload.parent_id is not None:
        parent = await session.scalar(select(TimelineLane).where(TimelineLane.id == payload.parent_id, TimelineLane.timeline_id == timeline_id))
        if parent is None:
            raise HTTPException(status_code=422, detail={"code": "invalid_lane_parent"})
    order = payload.sort_order
    if order is None:
        maximum = await session.scalar(select(func.max(TimelineLane.sort_order)).where(TimelineLane.timeline_id == timeline_id))
        order = 0 if maximum is None else int(maximum) + ORDER_GAP
    if await session.scalar(select(TimelineLane.id).where(TimelineLane.timeline_id == timeline_id, TimelineLane.sort_order == order)):
        raise HTTPException(status_code=409, detail={"code": "lane_order_in_use"})
    sibling_maximum = await session.scalar(select(func.max(TimelineLane.sibling_order)).where(
        TimelineLane.timeline_id == timeline_id,
        TimelineLane.parent_id == payload.parent_id,
    ))
    lane = TimelineLane(
        timeline_id=timeline_id,
        **payload.model_dump(exclude={"sort_order"}),
        sort_order=order,
        sibling_order=0 if sibling_maximum is None else int(sibling_maximum) + ORDER_GAP,
    )
    session.add(lane)
    timeline.revision += 1
    await session.flush()
    result = lane_view(lane)
    result["timelineRevision"] = timeline.revision
    await commit_structure(session, timeline.project_id, user, {"lane": result, "timelineId": str(timeline.id)})
    await session.refresh(lane)
    return result


@router.patch("/lanes/{lane_id}")
async def patch_lane(
    lane_id: UUID,
    payload: LanePatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    preview = await session.get(TimelineLane, lane_id)
    if not preview:
        raise HTTPException(status_code=404, detail="Lane not found")
    timeline, _boards = await locked_timeline(session, preview.timeline_id, user)
    lane = await session.scalar(
        select(TimelineLane)
        .where(TimelineLane.id == lane_id, TimelineLane.timeline_id == timeline.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if lane is None:
        raise HTTPException(status_code=404, detail="Lane not found")
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(lane, field, value)
    timeline.revision += 1
    result = lane_view(lane)
    await commit_structure(session, timeline.project_id, user, {"lane": result, "timelineId": str(timeline.id)})
    return result


@router.post("/timelines/{timeline_id}/lanes/reorder")
async def reorder_lane(
    timeline_id: UUID,
    payload: LaneReorderRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"reorder-lane:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    lanes = list(await session.scalars(
        select(TimelineLane)
        .where(TimelineLane.timeline_id == timeline_id)
        .order_by(TimelineLane.sort_order, TimelineLane.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ))
    source = next((item for item in lanes if item.id == payload.lane_id), None)
    target = next((item for item in lanes if item.id == payload.target_lane_id), None)
    if not source or not target or source.id == target.id:
        raise HTTPException(status_code=422, detail={"code": "invalid_lane_reorder_target"})

    by_id = {item.id: item for item in lanes}
    cursor: TimelineLane | None = target
    while cursor is not None:
        if cursor.id == source.id:
            raise HTTPException(status_code=422, detail={"code": "lane_cycle"})
        cursor = by_id.get(cursor.parent_id) if cursor.parent_id else None

    new_parent_id = target.id if payload.position == "inside" else target.parent_id
    siblings = sorted(
        [item for item in lanes if item.id != source.id and item.parent_id == new_parent_id],
        key=lambda item: (item.sibling_order, item.sort_order, str(item.id)),
    )
    if payload.position == "inside":
        siblings.append(source)
    else:
        target_index = next(index for index, item in enumerate(siblings) if item.id == target.id)
        siblings.insert(target_index + (1 if payload.position == "after" else 0), source)
    source.parent_id = new_parent_id
    source_index = siblings.index(source)
    previous_order = siblings[source_index - 1].sibling_order if source_index > 0 else None
    next_order = siblings[source_index + 1].sibling_order if source_index + 1 < len(siblings) else None
    if previous_order is None and next_order is None:
        source.sibling_order = 0
    elif previous_order is None and next_order is not None and next_order > 0:
        source.sibling_order = next_order // 2
    elif previous_order is not None and next_order is None:
        source.sibling_order = previous_order + ORDER_GAP
    elif previous_order is not None and next_order is not None and next_order - previous_order > 1:
        source.sibling_order = (previous_order + next_order) // 2
    else:
        for index, lane in enumerate(siblings):
            lane.sibling_order = index * ORDER_GAP
    ordered = await normalize_lane_tree_order(session, lanes)

    timeline.revision += 1
    await session.flush()
    sequence = await next_project_sequence(session, timeline.project_id)
    result = {
        "clientRequestId": payload.client_request_id,
        "timelineId": str(timeline.id),
        "revision": timeline.revision,
        "projectSequence": sequence,
        "lanes": [lane_view(item) for item in ordered],
    }
    session.add(IdempotencyRecord(
        user_id=user.id,
        request_id=payload.client_request_id,
        operation_type=operation_type,
        result=result,
        expires_at=datetime.now(timezone.utc) + timedelta(days=2),
    ))
    await session.commit()
    await connections.broadcast(timeline.project_id, {
        "type": "timeline.lanes.reordered",
        "projectId": str(timeline.project_id),
        "actorId": str(user.id),
        **result,
    })
    return result


async def lane_removal_impact(session: AsyncSession, timeline: Timeline, lane_id: UUID, user: User) -> tuple[dict, list[TimelineTask], list[Task], dict[UUID, Timeline]]:
    lane = await session.scalar(select(TimelineLane).where(TimelineLane.id == lane_id, TimelineLane.timeline_id == timeline.id))
    if lane is None:
        raise HTTPException(status_code=404, detail="Lane not found")
    if await session.scalar(select(TimelineLane.id).where(TimelineLane.parent_id == lane_id).limit(1)):
        raise HTTPException(status_code=409, detail={"code": "lane_has_children"})
    lane_count = int(await session.scalar(select(func.count()).select_from(TimelineLane).where(TimelineLane.timeline_id == timeline.id)) or 0)
    if lane_count <= 1:
        raise HTTPException(status_code=409, detail={"code": "last_lane"})
    source_items = list(await session.scalars(select(TimelineTask).where(TimelineTask.lane_id == lane_id).order_by(TimelineTask.id)))
    task_ids = sorted({item.task_id for item in source_items})
    tasks = list(await session.scalars(select(Task).where(Task.id.in_(task_ids), Task.project_id == timeline.project_id, Task.deleted_at.is_(None)))) if task_ids else []
    if len(tasks) != len(task_ids):
        raise HTTPException(status_code=409, detail={"code": "lane_impact_changed"})
    for task in tasks:
        await require_content_permission(session, timeline.project_id, user, "model_object", task.model_object_id, "edit")
    entries = list(await session.scalars(select(TimelineTask).where(TimelineTask.task_id.in_(task_ids)).order_by(TimelineTask.id))) if task_ids else []
    affected_ids = {timeline.id, *(item.timeline_id for item in entries)}
    other_timelines = list(await session.scalars(select(Timeline).where(Timeline.id.in_(affected_ids - {timeline.id}), Timeline.project_id == timeline.project_id)))
    if len(other_timelines) != len(affected_ids) - 1:
        raise HTTPException(status_code=409, detail={"code": "lane_impact_changed"})
    for other in other_timelines:
        if other.deleted_at is None:
            await require_content_permission(session, timeline.project_id, user, "model_object", other.model_object_id, "edit")
    timelines = {timeline.id: timeline, **{other.id: other for other in other_timelines}}
    fingerprint = {
        "lane": [str(lane.id), lane.label, lane.sort_order],
        "timelines": sorted((str(item.id), item.revision) for item in timelines.values()),
        "entries": sorted((str(item.id), str(item.timeline_id), str(item.task_id), str(item.parent_id), str(item.lane_id), item.sibling_order) for item in entries),
    }
    token = sha256(json.dumps(fingerprint, separators=(",", ":")).encode()).hexdigest()
    others = [
        {"id": str(other.id), "name": other.name, "entryCount": sum(item.timeline_id == other.id for item in entries)}
        for other in sorted((item for item in other_timelines if item.deleted_at is None), key=lambda item: (item.name.casefold(), str(item.id)))
    ]
    return {
        "laneId": str(lane.id), "laneLabel": lane.label, "timelineEntryCount": len(source_items),
        "projectTaskCount": len(tasks), "otherTimelines": others,
        "impactToken": token, "baseRevision": timeline.revision,
    }, entries, tasks, timelines


@router.get("/timelines/{timeline_id}/lanes/{lane_id}/removal-impact")
async def preview_lane_removal(
    timeline_id: UUID,
    lane_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    impact, _entries, _tasks, _timelines = await lane_removal_impact(session, timeline, lane_id, user)
    return impact


@router.post("/timelines/{timeline_id}/lanes/{lane_id}/remove")
async def remove_lane_with_contents(
    timeline_id: UUID,
    lane_id: UUID,
    payload: LaneRemovalRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"remove-lane:{timeline_id}:{lane_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    impact, entries, tasks, timelines = await lane_removal_impact(session, timeline, lane_id, user)
    if impact["impactToken"] != payload.impact_token:
        raise HTTPException(status_code=409, detail={"code": "lane_impact_changed"})
    lane = await session.scalar(select(TimelineLane).where(TimelineLane.id == lane_id, TimelineLane.timeline_id == timeline_id).with_for_update().execution_options(populate_existing=True))
    if lane is None:
        raise HTTPException(status_code=404, detail="Lane not found")
    now = datetime.now(timezone.utc)
    removed_ids = {item.id for item in entries}
    if removed_ids:
        await session.execute(delete(TimelineDependency).where((TimelineDependency.predecessor_id.in_(removed_ids)) | (TimelineDependency.successor_id.in_(removed_ids))))
    for affected_id, affected_timeline in timelines.items():
        deleted = {item.id for item in entries if item.timeline_id == affected_id}
        if not deleted and affected_id != timeline_id:
            continue
        all_items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == affected_id).with_for_update().execution_options(populate_existing=True)))
        by_id = {item.id: item for item in all_items}
        remaining = [item for item in all_items if item.id not in deleted]
        for item in remaining:
            if item.parent_id not in deleted:
                continue
            parent_id = item.parent_id
            while parent_id in deleted:
                parent_id = by_id[parent_id].parent_id
            item.parent_id = parent_id
            item.revision += 1
        siblings: dict[UUID | None, list[TimelineTask]] = {}
        for item in remaining:
            siblings.setdefault(item.parent_id, []).append(item)
        for group in siblings.values():
            for index, item in enumerate(sorted(group, key=lambda candidate: (candidate.sibling_order, str(candidate.id)))):
                if item.sibling_order != index:
                    item.sibling_order = index
                    item.revision += 1
        validate_tree(remaining)
        validate_child_ranges(remaining)
        validate_child_lanes(remaining)
        for item in all_items:
            if item.id in deleted:
                item.parent_id = None
        await session.flush()
        for item in all_items:
            if item.id in deleted:
                await session.delete(item)
        affected_timeline.revision += 1
    await session.flush()
    for task in tasks:
        task.deleted_at = now
        model_object = await session.get(ModelObject, task.model_object_id)
        if model_object:
            model_object.deleted_at = now
    await session.delete(lane)
    await session.flush()
    remaining_lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id == timeline_id).order_by(TimelineLane.sort_order)))
    for index, remaining_lane in enumerate(remaining_lanes):
        if remaining_lane.sort_order != index:
            remaining_lane.sort_order = index
            await session.flush()
    sequence = await next_project_sequence(session, timeline.project_id)
    result = {"clientRequestId": payload.client_request_id, "affectedTimelineIds": [str(item) for item in sorted(timelines)], "projectSequence": sequence}
    session.add(IdempotencyRecord(user_id=user.id, request_id=payload.client_request_id, operation_type=operation_type, result=result, expires_at=now + timedelta(days=2)))
    await session.commit()
    await connections.broadcast(timeline.project_id, {"type": "timeline.lane.removed", "projectId": str(timeline.project_id), "actorId": str(user.id), **result})
    return result


@router.delete("/lanes/{lane_id}", status_code=204)
async def delete_lane(
    lane_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    preview = await session.get(TimelineLane, lane_id)
    if not preview:
        raise HTTPException(status_code=404, detail="Lane not found")
    timeline, _boards = await locked_timeline(session, preview.timeline_id, user)
    lane = await session.scalar(
        select(TimelineLane)
        .where(TimelineLane.id == lane_id, TimelineLane.timeline_id == timeline.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if lane is None:
        raise HTTPException(status_code=404, detail="Lane not found")
    if (await session.scalar(select(func.count()).select_from(TimelineLane).where(TimelineLane.timeline_id == timeline.id)) or 0) <= 1:
        raise HTTPException(status_code=409, detail={"code": "last_lane"})
    if await session.scalar(select(TimelineTask.id).where(TimelineTask.lane_id == lane_id).limit(1)):
        raise HTTPException(status_code=409, detail={"code": "lane_not_empty"})
    await session.delete(lane)
    await session.flush()
    remaining_lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id == timeline.id).order_by(TimelineLane.sort_order)))
    for index, remaining_lane in enumerate(remaining_lanes):
        if remaining_lane.sort_order != index:
            remaining_lane.sort_order = index
            await session.flush()
    timeline.revision += 1
    await commit_structure(session, timeline.project_id, user, {"entityType": "lane", "entityId": str(lane_id), "timelineId": str(timeline.id)}, "entity.deleted")


@router.post("/tasks", status_code=201)
async def create_task(
    payload: TaskCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_locked_project(session, payload.project_id, user)
    values = payload.model_dump(exclude={"model_object_id"})
    if payload.model_object_id:
        model_object = await session.get(ModelObject, payload.model_object_id)
        if (
            not model_object
            or model_object.deleted_at is not None
            or model_object.project_id != payload.project_id
            or model_object.object_type in AESTHETIC_MODEL_OBJECT_TYPES
            or model_object.object_type == "timeline"
            or model_object.object_type.startswith("bpmn")
        ):
            raise HTTPException(status_code=422, detail={"code": "invalid_timeline_model_object"})
        existing = await session.scalar(select(Task).where(
            Task.model_object_id == model_object.id,
            Task.deleted_at.is_(None),
        ))
        if existing:
            return task_view(existing)
    else:
        model_object = await create_model_object(
            session, project_id=payload.project_id, object_type="activity", name=payload.title,
        )
    task = Task(model_object_id=model_object.id, **{**values, "title": model_object.name})
    session.add(task)
    await session.flush()
    result = task_view(task)
    await commit_structure(session, task.project_id, user, {"task": result})
    await session.refresh(task)
    return result


@router.get("/projects/{project_id}/tasks")
async def list_project_tasks(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    tasks = list(await session.scalars(select(Task).where(Task.project_id == project_id, Task.deleted_at.is_(None)).order_by(Task.updated_at.desc())))
    return [task_view(item) for item in tasks]


@router.patch("/tasks/{task_id}")
async def patch_task(
    task_id: UUID,
    payload: TaskPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    task = await locked_task(session, task_id, user)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(task, field, value)
    if payload.title is not None:
        model_object = await session.scalar(
            select(ModelObject)
            .where(ModelObject.id == task.model_object_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if model_object:
            model_object.name = task.title
    await session.flush()
    sequence = await next_project_sequence(session, task.project_id)
    result = task_view(task)
    await session.commit()
    await connections.broadcast(task.project_id, {
        "type": "timeline.structure.committed", "projectId": str(task.project_id), "projectSequence": sequence,
        "actorId": str(user.id), "task": result,
    })
    return result


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(
    task_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    task = await locked_task(session, task_id, user)
    task.deleted_at = datetime.now(timezone.utc)
    model_object = await session.scalar(
        select(ModelObject)
        .where(ModelObject.id == task.model_object_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if model_object:
        model_object.deleted_at = task.deleted_at
    await commit_structure(session, task.project_id, user, {"entityType": "task", "entityId": str(task.id)}, "entity.deleted")


@router.post("/timelines/{timeline_id}/tasks", status_code=201)
async def add_timeline_task(
    timeline_id: UUID,
    payload: TimelineTaskCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    task = await session.get(Task, payload.task_id)
    if not task or task.deleted_at or task.project_id != timeline.project_id:
        raise HTTPException(status_code=422, detail={"code": "invalid_task"})
    if await session.scalar(select(TimelineTask.id).where(TimelineTask.timeline_id == timeline_id, TimelineTask.task_id == payload.task_id)):
        raise HTTPException(status_code=409, detail={"code": "task_already_scheduled"})

    all_items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    parent_id = payload.parent_id
    lane_id = payload.lane_id
    sibling_order = payload.sibling_order
    if payload.relative_to_timeline_task_id is not None:
        anchor = next((candidate for candidate in all_items if candidate.id == payload.relative_to_timeline_task_id), None)
        if not anchor:
            raise HTTPException(status_code=422, detail={"code": "invalid_wbs_target"})
        parent_id = anchor.parent_id
        lane_id = anchor.lane_id
        siblings = sorted(
            [candidate for candidate in all_items if candidate.parent_id == parent_id],
            key=lambda candidate: (candidate.sibling_order, str(candidate.id)),
        )
        anchor_index = next(index for index, candidate in enumerate(siblings) if candidate.id == anchor.id)
        sibling_order = anchor_index + (1 if payload.relative_position == "after" else 0)
        for index, sibling in enumerate(siblings):
            sibling.sibling_order = index if index < sibling_order else index + 1

    lane = await session.get(TimelineLane, lane_id)
    if not lane or lane.timeline_id != timeline_id:
        raise HTTPException(status_code=422, detail={"code": "invalid_lane"})
    item = TimelineTask(
        timeline_id=timeline_id,
        task_id=payload.task_id,
        parent_id=parent_id,
        sibling_order=sibling_order,
        lane_id=lane_id,
        stack_index=payload.stack_index,
        start_date=payload.start_date,
        finish_date=payload.finish_date,
    )
    session.add(item)
    await session.flush()
    all_items.append(item)
    validate_tree(all_items)
    validate_child_ranges(all_items)
    validate_child_lanes(all_items)
    timeline.revision += 1
    result = schedule_view(item)
    await commit_structure(session, timeline.project_id, user, {"timelineTask": result, "timelineId": str(timeline.id)})
    await session.refresh(item)
    return result


@router.post("/timelines/{timeline_id}/tasks/{timeline_task_id}/delete")
async def delete_timeline_task(
    timeline_id: UUID,
    timeline_task_id: UUID,
    payload: DeleteTimelineTaskRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"delete-timeline-task:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    target = next((item for item in items if item.id == timeline_task_id), None)
    if not target:
        raise HTTPException(status_code=404, detail={"code": "missing_timeline_task"})

    changed: list[TimelineTask] = []
    promoted = sorted(
        [item for item in items if item.parent_id == target.id],
        key=lambda item: (item.sibling_order, str(item.id)),
    )
    siblings = sorted(
        [item for item in items if item.parent_id == target.parent_id],
        key=lambda item: (item.sibling_order, str(item.id)),
    )
    target_index = next(index for index, item in enumerate(siblings) if item.id == target.id)
    siblings = [item for item in siblings if item.id != target.id]
    for child in promoted:
        child.parent_id = target.parent_id
    siblings[target_index:target_index] = promoted
    for index, item in enumerate(siblings):
        if item.sibling_order != index or item in promoted:
            item.sibling_order = index
            if item not in changed:
                changed.append(item)

    await session.delete(target)
    remaining = [item for item in items if item.id != target.id]
    validate_tree(remaining)
    validate_child_ranges(remaining)
    validate_child_lanes(remaining)
    return await commit_timeline_event(
        session, timeline, user, payload.client_request_id, operation_type,
        "timeline.structure.committed", changed, [str(target.id)],
    )


@router.post("/timelines/{timeline_id}/tasks/delete-bulk")
async def delete_timeline_tasks(
    timeline_id: UUID,
    payload: DeleteTimelineTasksRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"delete-timeline-tasks:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    requested_ids = list(dict.fromkeys(payload.timeline_task_ids))
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    by_id = {item.id: item for item in items}
    if any(item_id not in by_id for item_id in requested_ids):
        raise HTTPException(status_code=404, detail={"code": "missing_timeline_task"})

    deleted_ids = set(requested_ids)
    original_parent = {item.id: item.parent_id for item in items}
    ordered = sorted(items, key=lambda item: (item.sibling_order, str(item.id)))
    children: dict[UUID | None, list[TimelineTask]] = {}
    for item in ordered:
        children.setdefault(item.parent_id, []).append(item)
    preorder: list[TimelineTask] = []

    def visit(parent_id: UUID | None) -> None:
        for child in children.get(parent_id, []):
            preorder.append(child)
            visit(child.id)

    visit(None)
    visited_ids = {item.id for item in preorder}
    preorder.extend(item for item in ordered if item.id not in visited_ids)

    remaining = [item for item in preorder if item.id not in deleted_ids]
    for item in remaining:
        parent_id = original_parent[item.id]
        seen: set[UUID] = set()
        while parent_id in deleted_ids and parent_id not in seen:
            seen.add(parent_id)
            parent_id = original_parent.get(parent_id)
        item.parent_id = parent_id if parent_id in by_id and parent_id not in deleted_ids else None

    changed: list[TimelineTask] = []
    remaining_children: dict[UUID | None, list[TimelineTask]] = {}
    for item in remaining:
        remaining_children.setdefault(item.parent_id, []).append(item)
    for siblings in remaining_children.values():
        for index, item in enumerate(siblings):
            if item.sibling_order != index or item.parent_id != original_parent[item.id]:
                item.sibling_order = index
                changed.append(item)

    # Detach selected descendants before deleting them so databases with
    # immediate self-referential FK checks do not depend on ORM delete order.
    for item_id in requested_ids:
        by_id[item_id].parent_id = None
    await session.flush()
    for item_id in requested_ids:
        await session.delete(by_id[item_id])
    validate_tree(remaining)
    validate_child_ranges(remaining)
    validate_child_lanes(remaining)
    return await commit_timeline_event(
        session, timeline, user, payload.client_request_id, operation_type,
        "timeline.structure.committed", changed, [str(item_id) for item_id in requested_ids],
    )


@router.post("/timelines/{timeline_id}/dependencies", status_code=201)
async def create_timeline_dependency(
    timeline_id: UUID,
    payload: DependencyCreateRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"create-dependency:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    if payload.predecessor_id == payload.successor_id:
        raise HTTPException(status_code=422, detail={"code": "dependency_self_reference"})
    endpoints = list(await session.scalars(select(TimelineTask).where(
        TimelineTask.id.in_([payload.predecessor_id, payload.successor_id]),
        TimelineTask.timeline_id == timeline_id,
    )))
    if len(endpoints) != 2:
        raise HTTPException(status_code=422, detail={"code": "invalid_dependency_endpoint"})
    dependencies = list(await session.scalars(select(TimelineDependency).where(TimelineDependency.timeline_id == timeline_id)))
    if any(item.predecessor_id == payload.predecessor_id and item.successor_id == payload.successor_id for item in dependencies):
        raise HTTPException(status_code=409, detail={"code": "dependency_exists"})

    graph: dict[UUID, set[UUID]] = {}
    for item in dependencies:
        graph.setdefault(item.predecessor_id, set()).add(item.successor_id)
    pending = [payload.successor_id]
    visited: set[UUID] = set()
    while pending:
        current = pending.pop()
        if current == payload.predecessor_id:
            raise HTTPException(status_code=422, detail={"code": "dependency_cycle"})
        if current in visited:
            continue
        visited.add(current)
        pending.extend(graph.get(current, set()))

    dependency = TimelineDependency(
        timeline_id=timeline_id,
        predecessor_id=payload.predecessor_id,
        successor_id=payload.successor_id,
        dependency_type=payload.dependency_type,
        lag_days=payload.lag_days,
    )
    session.add(dependency)
    return await commit_dependency_event(
        session, timeline, user, payload.client_request_id, operation_type, [dependency],
    )


@router.post("/timelines/{timeline_id}/dependencies/{dependency_id}/delete")
async def delete_timeline_dependency(
    timeline_id: UUID,
    dependency_id: UUID,
    payload: DependencyDeleteRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"delete-dependency:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    dependency = await session.get(TimelineDependency, dependency_id)
    if not dependency or dependency.timeline_id != timeline_id:
        raise HTTPException(status_code=404, detail={"code": "missing_dependency"})
    await session.delete(dependency)
    return await commit_dependency_event(
        session, timeline, user, payload.client_request_id, operation_type, [], [str(dependency.id)],
    )


@router.post("/timelines/{timeline_id}/schedule/bulk")
async def bulk_schedule(
    timeline_id: UUID,
    payload: BulkScheduleRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"schedule:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    by_id = {item.id: item for item in items}
    lanes = set(await session.scalars(select(TimelineLane.id).where(TimelineLane.timeline_id == timeline_id)))
    changed: list[TimelineTask] = []

    def mark_changed(item: TimelineTask) -> None:
        if item not in changed:
            changed.append(item)

    for change in payload.changes:
        item = by_id.get(change.timeline_task_id)
        if not item:
            raise HTTPException(status_code=422, detail={"code": "missing_timeline_task", "taskId": str(change.timeline_task_id)})
        if change.lane_id is not None and change.lane_id not in lanes:
            raise HTTPException(status_code=422, detail={"code": "invalid_lane", "laneId": str(change.lane_id)})
        item.start_date = change.start_date
        item.finish_date = change.finish_date
        if change.lane_id is not None:
            parent = by_id.get(item.parent_id) if item.parent_id else None
            if parent and change.lane_id != parent.lane_id:
                raise HTTPException(status_code=422, detail={
                    "code": "child_lane_locked", "taskId": str(item.id),
                    "parentId": str(parent.id), "requiredLaneId": str(parent.lane_id),
                })
            item.lane_id = change.lane_id
            if not parent:
                for child in descendants(item, items):
                    child.lane_id = change.lane_id
                    mark_changed(child)
        if change.stack_index is not None:
            item.stack_index = change.stack_index
        mark_changed(item)
        if payload.range_resolution == "expand_ancestors":
            expand_ancestors_to_contain(item, by_id, mark_changed)
    validate_child_ranges(items)
    validate_child_lanes(items)
    return await commit_timeline_event(session, timeline, user, payload.client_request_id, operation_type, "timeline.schedule.committed", changed)


def descendants(root: TimelineTask, items: list[TimelineTask]) -> list[TimelineTask]:
    children: dict[UUID, list[TimelineTask]] = {}
    for item in items:
        if item.parent_id:
            children.setdefault(item.parent_id, []).append(item)
    result: list[TimelineTask] = []
    queue = list(children.get(root.id, []))
    while queue:
        item = queue.pop(0)
        result.append(item)
        queue.extend(children.get(item.id, []))
    return result


def move_rows_to_root(
    items: list[TimelineTask], roots: list[TimelineTask], target: TimelineTask, position: str,
) -> list[TimelineTask]:
    """Promote complete branches and reorder them in one timeline transaction."""
    validate_tree(items)
    moving_ids = {item.id for item in roots}
    if target.parent_id is not None or target.id in moving_ids:
        raise HTTPException(status_code=422, detail={"code": "invalid_wbs_target"})
    by_id = {item.id: item for item in items}

    def outline_key(item: TimelineTask) -> tuple:
        path = [(item.sibling_order, str(item.id))]
        while item.parent_id:
            item = by_id[item.parent_id]
            path.append((item.sibling_order, str(item.id)))
        return tuple(reversed(path))

    roots = sorted(roots, key=outline_key)
    old_parents = {item.parent_id for item in roots}
    siblings = sorted(
        [item for item in items if item.parent_id is None and item.id not in moving_ids],
        key=lambda item: (item.sibling_order, str(item.id)),
    )
    insertion = siblings.index(target) + (1 if position == "root_after" else 0)
    siblings[insertion:insertion] = roots
    changed: dict[UUID, TimelineTask] = {}
    for item in roots:
        if item.parent_id is not None:
            item.parent_id = None
            changed[item.id] = item
    groups = [siblings, *[
        sorted([item for item in items if item.parent_id == parent_id], key=lambda item: (item.sibling_order, str(item.id)))
        for parent_id in old_parents if parent_id is not None
    ]]
    for group in groups:
        for index, item in enumerate(group):
            if item.sibling_order != index:
                item.sibling_order = index
                changed[item.id] = item
    return list(changed.values())


@router.post("/timelines/{timeline_id}/wbs/move")
async def move_wbs(
    timeline_id: UUID,
    payload: WbsMoveRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"wbs:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    by_id = {item.id: item for item in items}
    source = by_id.get(payload.timeline_task_id)
    target = by_id.get(payload.target_timeline_task_id)
    if not source or not target or source.id == target.id:
        raise HTTPException(status_code=422, detail={"code": "invalid_wbs_target"})
    changed: list[TimelineTask] = []

    def mark_changed(item: TimelineTask) -> None:
        if item not in changed:
            changed.append(item)

    def reorder(siblings: list[TimelineTask]) -> None:
        for index, item in enumerate(siblings):
            if item.sibling_order != index:
                item.sibling_order = index
                mark_changed(item)

    if payload.position in {"root_before", "root_after"}:
        changed.extend(move_rows_to_root(items, [source], target, payload.position))
    elif payload.position == "reparent":
        subtree = [source, *descendants(source, items)]
        subtree_ids = {item.id for item in subtree}
        if target.id in subtree_ids:
            raise HTTPException(status_code=422, detail={"code": "hierarchy_cycle"})
        range_conflict = source.start_date < target.start_date or source.finish_date > target.finish_date
        if range_conflict and payload.range_resolution == "reject":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "reparent_range_conflict",
                    "childStart": source.start_date.isoformat(),
                    "childFinish": source.finish_date.isoformat(),
                    "parentStart": target.start_date.isoformat(),
                    "parentFinish": target.finish_date.isoformat(),
                },
            )

        old_parent_id = source.parent_id
        old_siblings = sorted(
            [item for item in items if item.parent_id == old_parent_id and item.id != source.id],
            key=lambda item: (item.sibling_order, str(item.id)),
        )
        reorder(old_siblings)
        source.parent_id = target.id
        source.sibling_order = len(
            [item for item in items if item.parent_id == target.id and item.id != source.id]
        )

        if range_conflict and payload.range_resolution == "clip_child":
            original_start = source.start_date
            fit_inside(source, target.start_date, target.finish_date)
            day_delta = source.start_date - original_start
            for item in subtree:
                if item is not source and day_delta:
                    item.start_date += day_delta
                    item.finish_date += day_delta
            children: dict[UUID, list[TimelineTask]] = {}
            for item in items:
                if item.parent_id:
                    children.setdefault(item.parent_id, []).append(item)
            queue = list(children.get(source.id, []))
            while queue:
                item = queue.pop(0)
                parent = by_id[item.parent_id]
                fit_inside(item, parent.start_date, parent.finish_date)
                queue.extend(children.get(item.id, []))
        elif range_conflict and payload.range_resolution == "expand_parent":
            target.start_date = min(target.start_date, source.start_date)
            target.finish_date = max(target.finish_date, source.finish_date)
            mark_changed(target)
            cursor = target
            while cursor.parent_id:
                parent = by_id[cursor.parent_id]
                new_start = min(parent.start_date, cursor.start_date)
                new_finish = max(parent.finish_date, cursor.finish_date)
                if new_start != parent.start_date or new_finish != parent.finish_date:
                    parent.start_date = new_start
                    parent.finish_date = new_finish
                    mark_changed(parent)
                cursor = parent

        for item in subtree:
            item.lane_id = target.lane_id
            mark_changed(item)
    elif payload.position == "indent":
        if source.parent_id != target.parent_id:
            raise HTTPException(status_code=422, detail={"code": "different_wbs_parent"})
        old_parent_id = source.parent_id
        old_siblings = sorted(
            [item for item in items if item.parent_id == old_parent_id and item.id != source.id],
            key=lambda item: (item.sibling_order, str(item.id)),
        )
        reorder(old_siblings)
        subtree = [source, *descendants(source, items)]
        original_start = source.start_date
        source.parent_id = target.id
        source.sibling_order = len([item for item in items if item.parent_id == target.id and item.id != source.id])
        fit_inside(source, target.start_date, target.finish_date)
        day_delta = source.start_date - original_start
        for item in subtree:
            if item is not source and day_delta:
                item.start_date += day_delta
                item.finish_date += day_delta
            item.lane_id = target.lane_id
            mark_changed(item)
        children: dict[UUID, list[TimelineTask]] = {}
        for item in items:
            if item.parent_id:
                children.setdefault(item.parent_id, []).append(item)
        queue = list(children.get(source.id, []))
        while queue:
            item = queue.pop(0)
            parent = by_id[item.parent_id]
            fit_inside(item, parent.start_date, parent.finish_date)
            mark_changed(item)
            queue.extend(children.get(item.id, []))
    elif payload.position == "outdent":
        parent = by_id.get(source.parent_id) if source.parent_id else None
        if not parent or target.id != parent.id:
            raise HTTPException(status_code=422, detail={"code": "invalid_outdent_target"})
        old_parent_id = source.parent_id
        old_siblings = sorted(
            [item for item in items if item.parent_id == old_parent_id and item.id != source.id],
            key=lambda item: (item.sibling_order, str(item.id)),
        )
        reorder(old_siblings)
        new_parent_id = parent.parent_id
        new_siblings = sorted(
            [item for item in items if item.parent_id == new_parent_id and item.id != source.id],
            key=lambda item: (item.sibling_order, str(item.id)),
        )
        parent_index = next((index for index, item in enumerate(new_siblings) if item.id == parent.id), None)
        if parent_index is None:
            raise HTTPException(status_code=422, detail={"code": "invalid_outdent_target"})
        source.parent_id = new_parent_id
        new_siblings.insert(parent_index + 1, source)
        reorder(new_siblings)
        subtree = [source, *descendants(source, items)]
        if new_parent_id:
            required_lane = by_id[new_parent_id].lane_id
            for item in subtree:
                item.lane_id = required_lane
                mark_changed(item)
        else:
            mark_changed(source)
    else:
        if source.parent_id != target.parent_id:
            raise HTTPException(status_code=422, detail={"code": "different_wbs_parent"})
        siblings = sorted([item for item in items if item.parent_id == source.parent_id and item.id != source.id], key=lambda item: (item.sibling_order, str(item.id)))
        target_index = next((index for index, item in enumerate(siblings) if item.id == target.id), None)
        if target_index is None:
            raise HTTPException(status_code=422, detail={"code": "invalid_wbs_target"})
        siblings.insert(target_index + (1 if payload.position == "after" else 0), source)
        reorder(siblings)
    if payload.sync_stack_order:
        affected_lane_ids = {source.lane_id, target.lane_id}
        children: dict[UUID | None, list[TimelineTask]] = {}
        for item in items:
            children.setdefault(item.parent_id, []).append(item)
        for siblings in children.values():
            siblings.sort(key=lambda item: (item.sibling_order, str(item.id)))
        for lane_id in affected_lane_ids:
            visual_order: list[TimelineTask] = []

            def visit(parent_id: UUID | None) -> None:
                for item in children.get(parent_id, []):
                    if item.lane_id != lane_id:
                        continue
                    visual_order.append(item)
                    visit(item.id)

            visit(None)
            # Defensive fallback for malformed legacy roots; tree validation below
            # remains the authority and will reject cycles.
            visited = {item.id for item in visual_order}
            visual_order.extend(
                sorted(
                    (item for item in items if item.lane_id == lane_id and item.id not in visited),
                    key=lambda item: (item.sibling_order, str(item.id)),
                )
            )
            for stack_index, item in enumerate(visual_order):
                if item.stack_index != stack_index:
                    item.stack_index = stack_index
                    mark_changed(item)
    validate_tree(items)
    validate_child_ranges(items)
    validate_child_lanes(items)
    return await commit_timeline_event(session, timeline, user, payload.client_request_id, operation_type, "timeline.structure.committed", list(dict.fromkeys(changed)))


@router.post("/timelines/{timeline_id}/wbs/move-bulk")
async def move_wbs_bulk(
    timeline_id: UUID,
    payload: WbsBulkMoveRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"wbs-bulk:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    by_id = {item.id: item for item in items}
    requested_ids = list(dict.fromkeys(payload.timeline_task_ids))
    target = by_id.get(payload.target_timeline_task_id)
    if not target or target.id in requested_ids or any(item_id not in by_id for item_id in requested_ids):
        raise HTTPException(status_code=422, detail={"code": "invalid_wbs_target"})

    selected_ids = set(requested_ids)
    roots: list[TimelineTask] = []
    for item_id in requested_ids:
        item = by_id[item_id]
        cursor = item.parent_id
        nested = False
        seen: set[UUID] = set()
        while cursor and cursor not in seen:
            if cursor in selected_ids:
                nested = True
                break
            seen.add(cursor)
            cursor = by_id.get(cursor).parent_id if by_id.get(cursor) else None
        if not nested:
            roots.append(item)
    changed: list[TimelineTask] = []
    if payload.position in {"root_before", "root_after"}:
        changed = move_rows_to_root(items, roots, target, payload.position)
    else:
        if not roots or any(item.parent_id != target.parent_id for item in roots):
            raise HTTPException(status_code=422, detail={"code": "different_wbs_parent"})

        sibling_ids = {item.id for item in roots}
        siblings = sorted(
            [item for item in items if item.parent_id == target.parent_id and item.id not in sibling_ids],
            key=lambda item: (item.sibling_order, str(item.id)),
        )
        target_index = next((index for index, item in enumerate(siblings) if item.id == target.id), None)
        if target_index is None:
            raise HTTPException(status_code=422, detail={"code": "invalid_wbs_target"})
        roots.sort(key=lambda item: (item.sibling_order, str(item.id)))
        insertion_index = target_index + (1 if payload.position == "after" else 0)
        siblings[insertion_index:insertion_index] = roots
        for index, item in enumerate(siblings):
            if item.sibling_order != index:
                item.sibling_order = index
                changed.append(item)
    validate_tree(items)
    validate_child_ranges(items)
    validate_child_lanes(items)
    return await commit_timeline_event(
        session, timeline, user, payload.client_request_id, operation_type,
        "timeline.structure.committed", changed,
    )


@router.post("/timelines/{timeline_id}/move-subtree")
async def move_subtree(
    timeline_id: UUID,
    payload: MoveSubtreeRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"subtree:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    by_id = {item.id: item for item in items}
    root = by_id.get(payload.timeline_task_id)
    if not root:
        raise HTTPException(status_code=422, detail={"code": "missing_timeline_task"})
    if payload.lane_id and not await session.scalar(select(TimelineLane.id).where(TimelineLane.id == payload.lane_id, TimelineLane.timeline_id == timeline_id)):
        raise HTTPException(status_code=422, detail={"code": "invalid_lane"})
    changed = [root, *descendants(root, items)]
    parent = by_id.get(root.parent_id) if root.parent_id else None
    if parent and payload.lane_id and payload.lane_id != parent.lane_id:
        raise HTTPException(status_code=422, detail={
            "code": "child_lane_locked", "taskId": str(root.id),
            "parentId": str(parent.id), "requiredLaneId": str(parent.lane_id),
        })
    resolved_lane_id = parent.lane_id if parent else payload.lane_id
    for item in changed:
        item.start_date += timedelta(days=payload.day_delta)
        item.finish_date += timedelta(days=payload.day_delta)
        item.stack_index = max(0, item.stack_index + payload.stack_delta)
        if resolved_lane_id:
            item.lane_id = resolved_lane_id
    if payload.range_resolution == "expand_ancestors":
        expand_ancestors_to_contain(root, by_id, lambda item: changed.append(item) if item not in changed else None)
    validate_child_ranges(items)
    validate_child_lanes(items)
    return await commit_timeline_event(session, timeline, user, payload.client_request_id, operation_type, "timeline.structure.committed", changed)


def fit_inside(item: TimelineTask, start: date, finish: date) -> None:
    parent_days = (finish - start).days
    item_days = (item.finish_date - item.start_date).days
    if item_days > parent_days:
        item.start_date, item.finish_date = start, finish
    elif item.start_date < start:
        shift = start - item.start_date
        item.start_date += shift
        item.finish_date += shift
    if item.finish_date > finish:
        shift = item.finish_date - finish
        item.start_date -= shift
        item.finish_date -= shift


@router.post("/timelines/{timeline_id}/adjust-parent")
async def adjust_parent(
    timeline_id: UUID,
    payload: AdjustParentRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    if payload.finish_date < payload.start_date:
        raise HTTPException(status_code=422, detail={"code": "invalid_date_range"})
    timeline, _boards = await locked_timeline(session, timeline_id, user)
    operation_type = f"adjust-parent:{timeline_id}"
    if result := await stored_result(session, user, payload.client_request_id, operation_type):
        return result
    ensure_revision(timeline, payload.base_revision)
    items = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline_id)))
    by_id = {item.id: item for item in items}
    root = by_id.get(payload.timeline_task_id)
    if not root:
        raise HTTPException(status_code=422, detail={"code": "missing_timeline_task"})
    root.start_date, root.finish_date = payload.start_date, payload.finish_date
    changed = [root]
    children: dict[UUID, list[TimelineTask]] = {}
    for item in items:
        if item.parent_id:
            children.setdefault(item.parent_id, []).append(item)
    queue = list(children.get(root.id, []))
    while queue:
        item = queue.pop(0)
        parent = by_id[item.parent_id]
        fit_inside(item, parent.start_date, parent.finish_date)
        changed.append(item)
        queue.extend(children.get(item.id, []))
    if payload.range_resolution == "expand_ancestors":
        expand_ancestors_to_contain(root, by_id, lambda item: changed.append(item) if item not in changed else None)
    validate_child_ranges(items)
    validate_child_lanes(items)
    return await commit_timeline_event(session, timeline, user, payload.client_request_id, operation_type, "timeline.schedule.committed", changed)


@router.post("/tasks/{task_id}/assignments", status_code=201)
async def create_assignment(
    task_id: UUID,
    payload: AssignmentCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    task = await locked_task(session, task_id, user)
    assignment_values = payload.model_dump()
    if payload.user_id:
        member = await session.get(User, payload.user_id)
        if not member or not member.is_active or not await project_role(session, task.project_id, member.id):
            raise HTTPException(status_code=422, detail={"code": "assignee_not_project_user"})
        assignment_values.update(
            subject_key=f"user:{member.id}",
            subject_label=member.display_name,
        )
    if await session.scalar(select(TaskAssignment.id).where(
        TaskAssignment.task_id == task_id,
        TaskAssignment.subject_key == assignment_values["subject_key"],
        TaskAssignment.responsibility == payload.responsibility,
    )):
        raise HTTPException(status_code=409, detail={"code": "assignment_exists"})
    assignment = TaskAssignment(task_id=task_id, **assignment_values)
    session.add(assignment)
    await session.flush()
    result = model_dict(assignment, "id", "task_id", "user_id", "subject_key", "subject_label", "responsibility")
    sequence = await next_project_sequence(session, task.project_id)
    await session.commit()
    await connections.broadcast(task.project_id, {
        "type": "assignment.committed", "projectId": str(task.project_id), "projectSequence": sequence,
        "actorId": str(user.id), "assignment": result,
    })
    return result


@router.delete("/assignments/{assignment_id}", status_code=204)
async def delete_assignment(
    assignment_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    preview = await session.get(TaskAssignment, assignment_id)
    if preview is None:
        raise HTTPException(status_code=404, detail="Assignment not found")
    task = await locked_task(session, preview.task_id, user)
    assignment = await session.scalar(
        select(TaskAssignment)
        .where(TaskAssignment.id == assignment_id, TaskAssignment.task_id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        raise HTTPException(status_code=404, detail="Assignment not found")
    await session.delete(assignment)
    sequence = await next_project_sequence(session, task.project_id)
    await session.commit()
    await connections.broadcast(task.project_id, {"type": "entity.deleted", "projectId": str(task.project_id), "projectSequence": sequence, "actorId": str(user.id), "entityType": "assignment", "entityId": str(assignment_id)})


@router.put("/timelines/{timeline_id}/preferences")
async def update_preferences(
    timeline_id: UUID,
    payload: PreferenceUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline, _boards = await locked_timeline(session, timeline_id, user, "viewer")
    preference = await session.scalar(
        select(UserTimelinePreference)
        .where(
            UserTimelinePreference.user_id == user.id,
            UserTimelinePreference.timeline_id == timeline_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not preference:
        preference = UserTimelinePreference(user_id=user.id, project_id=timeline.project_id, timeline_id=timeline_id)
        session.add(preference)
    for key in ("expanded_branches", "table_preferences", "sort_mode"):
        setattr(preference, key, getattr(payload, key))
    if "hierarchy_filter" in payload.model_fields_set:
        preference.hierarchy_filter = payload.hierarchy_filter
    if "lane_hierarchy_filter" in payload.model_fields_set:
        preference.lane_hierarchy_filter = payload.lane_hierarchy_filter
    preference.user_filter_ids = list(dict.fromkeys(str(user_id) for user_id in payload.user_filter_ids))
    for key in ("grid_frequency", "visible_range_start", "visible_range_end"):
        if key in payload.model_fields_set:
            setattr(preference, key, getattr(payload, key))
    if (preference.visible_range_start is None) != (preference.visible_range_end is None):
        raise HTTPException(status_code=422, detail={"code": "invalid_date_range"})
    await session.commit()
    await session.refresh(preference)
    return preference_view(timeline, preference)


@router.put("/timelines/{timeline_id}/display-preferences")
async def update_display_preference(
    timeline_id: UUID,
    payload: TimelineDisplayPreferenceUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    minimum = "editor" if payload.scope == "project" else "viewer"
    timeline, _boards = await locked_timeline(session, timeline_id, user, minimum)
    preference = await session.scalar(
        select(UserTimelinePreference)
        .where(UserTimelinePreference.user_id == user.id, UserTimelinePreference.timeline_id == timeline_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if payload.scope == "personal":
        if not preference:
            preference = UserTimelinePreference(user_id=user.id, project_id=timeline.project_id, timeline_id=timeline_id)
            session.add(preference)
        if payload.setting == "hierarchy":
            preference.hierarchy_filter = None if payload.reset else payload.value
        elif payload.setting == "lane_hierarchy":
            preference.lane_hierarchy_filter = None if payload.reset else payload.value
        else:
            preference.grid_frequency = None if payload.reset else payload.value
        await session.commit()
        await session.refresh(preference)
        return {"preference": preference_view(timeline, preference)}

    if timeline.revision != payload.base_revision:
        raise HTTPException(status_code=409, detail={"code": "timeline_revision_conflict", "revision": timeline.revision})
    config = dict(timeline.display_config or {})
    if payload.setting == "hierarchy":
        config["hierarchyFilter"] = "all" if payload.reset else payload.value
        await session.execute(
            update(UserTimelinePreference)
            .where(UserTimelinePreference.timeline_id == timeline_id)
            .values(hierarchy_filter=None)
        )
        if preference:
            preference.hierarchy_filter = None
    elif payload.setting == "lane_hierarchy":
        config["laneHierarchyFilter"] = "all" if payload.reset else payload.value
        await session.execute(
            update(UserTimelinePreference)
            .where(UserTimelinePreference.timeline_id == timeline_id)
            .values(lane_hierarchy_filter=None)
        )
        if preference:
            preference.lane_hierarchy_filter = None
    else:
        config["gridFrequency"] = "auto" if payload.reset else payload.value
        await session.execute(
            update(UserTimelinePreference)
            .where(UserTimelinePreference.timeline_id == timeline_id)
            .values(grid_frequency=None)
        )
        if preference:
            preference.grid_frequency = None
    timeline.display_config = config
    timeline.revision += 1
    result = timeline_view(timeline)
    effective = preference_view(timeline, preference)
    await commit_structure(
        session,
        timeline.project_id,
        user,
        {"timeline": result, "timelineId": str(timeline.id), "preference": effective},
        "timeline.display_preference.committed",
    )
    return {"preference": effective, "timeline": result}


@router.get("/timelines/{timeline_id}/preferences")
async def get_preferences(
    timeline_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    timeline = await accessible_timeline(session, timeline_id, user)
    preference = await session.scalar(select(UserTimelinePreference).where(UserTimelinePreference.user_id == user.id, UserTimelinePreference.timeline_id == timeline_id))
    return preference_view(timeline, preference)


@router.put("/timelines/{timeline_id}/visible-range")
async def update_visible_range(
    timeline_id: UUID,
    payload: TimelineVisibleRangeUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    minimum = "viewer" if payload.scope == "personal" else "editor"
    timeline, _boards = await locked_timeline(session, timeline_id, user, minimum)
    if payload.scope == "personal":
        preference = await session.scalar(
            select(UserTimelinePreference)
            .where(
                UserTimelinePreference.user_id == user.id,
                UserTimelinePreference.timeline_id == timeline_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if not preference:
            preference = UserTimelinePreference(
                user_id=user.id,
                project_id=timeline.project_id,
                timeline_id=timeline_id,
            )
            session.add(preference)
        preference.visible_range_start = payload.start
        preference.visible_range_end = payload.finish
        await session.commit()
        await session.refresh(preference)
        return {"scope": "personal", "preference": preference_view(timeline, preference)}

    timeline.range_start = payload.start
    timeline.range_end = payload.finish
    timeline.display_config = {**(timeline.display_config or {}), "rangeMode": "fixed"}
    timeline.revision += 1
    await session.execute(
        update(UserTimelinePreference)
        .where(UserTimelinePreference.timeline_id == timeline_id)
        .values(visible_range_start=None, visible_range_end=None)
    )
    result = timeline_view(timeline)
    await commit_structure(
        session,
        timeline.project_id,
        user,
        {"timeline": result, "timelineId": str(timeline.id)},
        "timeline.visible_range.reset",
    )
    return {"scope": "project", "timeline": result}
