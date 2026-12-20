from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..content_access import require_content_permission
from ..database import get_session
from ..dependencies import get_current_user
from ..events import next_project_sequence
from ..model_objects import create_model_object
from ..models import (
    Board,
    CanvasNode,
    CombinedTimelineActivityLink,
    CombinedTimelineSource,
    CombinedTimelineView,
    ModelObject,
    Task,
    TaskAssignment,
    TaskDeliverable,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelineTask,
    User,
    UserCombinedTimelinePreference,
)
from ..schemas import CombinedTimelineActivityPatch, CombinedTimelinePreferenceUpdate, CombinedTimelineViewCreate, CombinedTimelineViewPatch
from ..serialization import model_dict
from ..websocket_manager import connections
from .boards import accessible_board, node_view


router = APIRouter(tags=["combined timeline views"])


def view_dict(item: CombinedTimelineView) -> dict:
    return model_dict(
        item, "id", "project_id", "board_id", "canvas_node_id", "name", "mode",
        "working_timeline_id", "hierarchy_filter", "grid_frequency", "range_start", "range_end", "revision",
    )


def source_dict(item: CombinedTimelineSource) -> dict:
    return model_dict(item, "id", "view_id", "timeline_id", "timeline_name", "sort_order")


def link_dict(item: CombinedTimelineActivityLink) -> dict:
    return model_dict(
        item, "id", "view_id", "source_timeline_id", "source_timeline_task_id",
        "copy_timeline_task_id", "source_timeline_name", "source_lane_label", "source_task_revision",
    )


async def lock_view(session: AsyncSession, view_id: UUID, user: User) -> CombinedTimelineView:
    item = await session.scalar(
        select(CombinedTimelineView).where(CombinedTimelineView.id == view_id).with_for_update()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Combined timeline view not found")
    await require_content_permission(session, item.project_id, user, "board", item.board_id, "edit")
    return item


async def accessible_view(session: AsyncSession, view_id: UUID, user: User, minimum: str = "view") -> CombinedTimelineView:
    item = await session.scalar(
        select(CombinedTimelineView).where(CombinedTimelineView.id == view_id).with_for_update()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Combined timeline view not found")
    await require_content_permission(session, item.project_id, user, "board", item.board_id, minimum)
    return item


async def user_preference(
    session: AsyncSession, view: CombinedTimelineView, user: User, *, create: bool = False,
) -> UserCombinedTimelinePreference | None:
    preference = await session.scalar(
        select(UserCombinedTimelinePreference).where(
            UserCombinedTimelinePreference.user_id == user.id,
            UserCombinedTimelinePreference.view_id == view.id,
        ).with_for_update()
    )
    if not preference and create:
        preference = UserCombinedTimelinePreference(
            user_id=user.id, project_id=view.project_id, view_id=view.id,
        )
        session.add(preference)
        await session.flush()
    return preference


def preference_dict(view: CombinedTimelineView, preference: UserCombinedTimelinePreference | None) -> dict:
    personal_range = bool(preference and preference.range_start is not None and preference.range_end is not None)
    return {
        "viewId": str(view.id),
        "hierarchyFilter": preference.hierarchy_filter if preference and preference.hierarchy_filter else view.hierarchy_filter,
        "gridFrequency": preference.grid_frequency if preference and preference.grid_frequency else view.grid_frequency,
        "visibleRangeStart": preference.range_start if personal_range else view.range_start,
        "visibleRangeEnd": preference.range_end if personal_range else view.range_end,
        "sharedHierarchyFilter": view.hierarchy_filter,
        "sharedGridFrequency": view.grid_frequency,
        "sharedRangeStart": view.range_start,
        "sharedRangeEnd": view.range_end,
        "personalOverrides": {
            "hierarchy": bool(preference and preference.hierarchy_filter),
            "grid": bool(preference and preference.grid_frequency),
            "dateRange": personal_range,
        },
        "revision": view.revision,
    }


async def source_timelines(
    session: AsyncSession,
    project_id: UUID,
    timeline_ids: Iterable[UUID],
    user: User,
) -> list[Timeline]:
    ordered_ids = list(dict.fromkeys(timeline_ids))
    rows = list(await session.scalars(
        select(Timeline).where(
            Timeline.id.in_(ordered_ids), Timeline.project_id == project_id, Timeline.deleted_at.is_(None),
        )
    ))
    by_id = {item.id: item for item in rows}
    if len(by_id) != len(ordered_ids):
        raise HTTPException(status_code=404, detail="One or more source timelines were not found")
    for timeline in rows:
        await require_content_permission(session, project_id, user, "model_object", timeline.model_object_id, "view")
    return [by_id[item_id] for item_id in ordered_ids]


async def create_working_timeline(
    session: AsyncSession,
    view: CombinedTimelineView,
    sources: list[Timeline],
) -> Timeline:
    if view.working_timeline_id:
        existing = await session.get(Timeline, view.working_timeline_id)
        if existing and not existing.deleted_at:
            return existing
    starts = [item.range_start for item in sources if item.range_start]
    finishes = [item.range_end for item in sources if item.range_end]
    model_object = await create_model_object(
        session,
        project_id=view.project_id,
        object_type="timeline",
        name=f"{view.name} — PMO working copy",
        metadata_values={
            "pmoWorkingCopy": True,
            "combinedViewId": str(view.id),
            # A live view creates this timeline lazily as private storage for
            # local overrides. A full copy remains a normal Explorer resource.
            "internalCombinedView": view.mode == "live",
        },
    )
    working = Timeline(
        model_object_id=model_object.id,
        project_id=view.project_id,
        name=model_object.name,
        range_start=min(starts) if starts else None,
        range_end=max(finishes) if finishes else None,
        display_config={"mode": "both", "combinedViewId": str(view.id), "pmoWorkingCopy": True},
    )
    session.add(working)
    await session.flush()
    view.working_timeline_id = working.id
    return working


async def existing_or_new_working_lane(
    session: AsyncSession,
    working: Timeline,
    source: Timeline,
    source_lane: TimelineLane | None,
) -> TimelineLane:
    label = f"{source.name} · {source_lane.label if source_lane else 'Work'}"
    existing = await session.scalar(select(TimelineLane).where(
        TimelineLane.timeline_id == working.id, TimelineLane.label == label,
    ))
    if existing:
        return existing
    count = int(await session.scalar(select(func.count(TimelineLane.id)).where(
        TimelineLane.timeline_id == working.id,
    )) or 0)
    lane = TimelineLane(
        timeline_id=working.id,
        label=label,
        sort_order=count,
        collapsed=False,
        base_height=source_lane.base_height if source_lane else 56,
    )
    session.add(lane)
    await session.flush()
    return lane


async def copy_task_supporting_data(
    session: AsyncSession,
    source_task: Task,
    copy_task: Task,
    user: User,
) -> None:
    assignments = list(await session.scalars(select(TaskAssignment).where(TaskAssignment.task_id == source_task.id)))
    session.add_all([
        TaskAssignment(
            task_id=copy_task.id,
            user_id=item.user_id,
            subject_key=item.subject_key,
            subject_label=item.subject_label,
            responsibility=item.responsibility,
        ) for item in assignments
    ])
    deliverables = list(await session.scalars(select(TaskDeliverable).where(TaskDeliverable.task_id == source_task.id)))
    for item in deliverables:
        values = {
            key: getattr(item, key)
            for key in (
                "external_key", "kind", "title", "status", "sort_order", "project_document_id", "board_id",
                "bpmn_definition_id", "project_version_id", "repository", "source_revision", "repository_path",
                "sha256", "external_url", "notes",
            )
        }
        session.add(TaskDeliverable(
            project_id=copy_task.project_id,
            task_id=copy_task.id,
            created_by_id=user.id,
            updated_by_id=user.id,
            **values,
        ))


async def copy_source_schedule(
    session: AsyncSession,
    view: CombinedTimelineView,
    working: Timeline,
    source: Timeline,
    schedule: TimelineTask,
    user: User,
    *,
    parent_copy_id: UUID | None = None,
    copy_schedule_id: UUID | None = None,
) -> tuple[TimelineTask, CombinedTimelineActivityLink]:
    existing_link = await session.scalar(select(CombinedTimelineActivityLink).where(
        CombinedTimelineActivityLink.view_id == view.id,
        CombinedTimelineActivityLink.source_timeline_task_id == schedule.id,
    ))
    if existing_link:
        existing_copy = await session.get(TimelineTask, existing_link.copy_timeline_task_id)
        if existing_copy:
            return existing_copy, existing_link
    source_task = await session.get(Task, schedule.task_id)
    if not source_task or source_task.deleted_at:
        raise HTTPException(status_code=409, detail={"code": "source_activity_unavailable"})
    source_lane = await session.get(TimelineLane, schedule.lane_id)
    working_lane = await existing_or_new_working_lane(session, working, source, source_lane)
    model_object = await create_model_object(
        session, project_id=view.project_id, object_type="activity", name=source_task.title,
    )
    copy_task = Task(
        model_object_id=model_object.id,
        project_id=view.project_id,
        # The backing model-object catalogue keeps names unique, but a PMO
        # copy must faithfully preserve the activity text shown in each source.
        title=source_task.title,
        description=source_task.description,
        status=source_task.status,
        progress=source_task.progress,
        is_milestone=source_task.is_milestone,
        metadata_values={
            **deepcopy(source_task.metadata_values or {}),
            "combinedViewId": str(view.id),
            "sourceTaskId": str(source_task.id),
            "sourceTimelineTaskId": str(schedule.id),
        },
    )
    session.add(copy_task)
    await session.flush()
    copy_schedule = TimelineTask(
        id=copy_schedule_id or uuid4(),
        timeline_id=working.id,
        task_id=copy_task.id,
        parent_id=parent_copy_id,
        sibling_order=schedule.sibling_order,
        lane_id=working_lane.id,
        stack_index=schedule.stack_index,
        start_date=schedule.start_date,
        finish_date=schedule.finish_date,
    )
    session.add(copy_schedule)
    await session.flush()
    await copy_task_supporting_data(session, source_task, copy_task, user)
    link = CombinedTimelineActivityLink(
        view_id=view.id,
        source_timeline_id=source.id,
        source_timeline_task_id=schedule.id,
        copy_timeline_task_id=copy_schedule.id,
        source_timeline_name=source.name,
        source_lane_label=source_lane.label if source_lane else "Work",
        source_task_revision=schedule.revision,
    )
    session.add(link)
    await session.flush()
    return copy_schedule, link


async def copy_complete_sources(
    session: AsyncSession,
    view: CombinedTimelineView,
    sources: list[Timeline],
    user: User,
) -> Timeline:
    working = await create_working_timeline(session, view, sources)
    for source in sources:
        schedules = list(await session.scalars(
            select(TimelineTask).where(TimelineTask.timeline_id == source.id).order_by(
                TimelineTask.stack_index, TimelineTask.sibling_order, TimelineTask.id,
            )
        ))
        copy_ids = {item.id: uuid4() for item in schedules}
        by_id = {item.id: item for item in schedules}
        ordered: list[TimelineTask] = []
        remaining = list(schedules)
        copied_source_ids: set[UUID] = set()
        while remaining:
            ready = [
                item for item in remaining
                if item.parent_id is None or item.parent_id not in by_id or item.parent_id in copied_source_ids
            ]
            if not ready:
                raise HTTPException(status_code=409, detail={"code": "source_hierarchy_invalid"})
            for item in ready:
                ordered.append(item)
                copied_source_ids.add(item.id)
                remaining.remove(item)
        for item in ordered:
            await copy_source_schedule(
                session, view, working, source, item, user,
                parent_copy_id=copy_ids.get(item.parent_id), copy_schedule_id=copy_ids[item.id],
            )
        dependencies = list(await session.scalars(select(TimelineDependency).where(
            TimelineDependency.timeline_id == source.id,
        )))
        session.add_all([
            TimelineDependency(
                timeline_id=working.id,
                predecessor_id=copy_ids[item.predecessor_id],
                successor_id=copy_ids[item.successor_id],
                dependency_type=item.dependency_type,
                lag_days=item.lag_days,
            ) for item in dependencies
            if item.predecessor_id in copy_ids and item.successor_id in copy_ids
        ])
    return working


async def broadcast_commit(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    payload: dict,
) -> dict:
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    result = {"projectSequence": sequence, **payload}
    await connections.broadcast(project_id, {
        "type": "combined_timeline_view.committed",
        "projectId": str(project_id),
        "actorId": str(user.id),
        **result,
    })
    return result


@router.post("/boards/{board_id}/combined-timeline-views", status_code=201)
async def create_combined_timeline_view(
    board_id: UUID,
    payload: CombinedTimelineViewCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    board = await accessible_board(session, board_id, user, "editor")
    board = await session.scalar(
        select(Board).where(Board.id == board.id, Board.deleted_at.is_(None)).with_for_update()
    )
    if not board:
        raise HTTPException(status_code=404, detail="Board not found")
    sources = await source_timelines(session, board.project_id, payload.source_timeline_ids, user)
    view_id = uuid4()
    node_id = uuid4()
    source_ids = [str(item.id) for item in sources]
    node = CanvasNode(
        id=node_id,
        board_id=board.id,
        node_type="combinedTimelineView",
        x=payload.x,
        y=payload.y,
        width=payload.width,
        height=payload.height,
        style={"fill": "#0b1220", "fillOpacity": 1, "stroke": "#38bdf8", "textColor": "#e2e8f0"},
        label={"text": payload.name.strip(), "anchor": "header", "fontSize": 14},
        layer_index=payload.layer_index,
        lift=0,
        parent_node_id=None,
        locked=False,
        hidden=False,
        payload={
            "combinedViewId": str(view_id),
            "combinedTimelineIds": source_ids,
            "mode": payload.mode,
            "liveView": payload.mode == "live",
            "viewVersion": 2,
            "grouping": payload.grouping,
            "collapsedTimelineIds": [],
            "chartHeight": payload.height,
            "chartHeightMode": "fixed",
            "widthMode": "fixed",
        },
        sort_order=int(await session.scalar(select(func.count(CanvasNode.id)).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        )) or 0),
    )
    view = CombinedTimelineView(
        id=view_id,
        project_id=board.project_id,
        board_id=board.id,
        canvas_node_id=node_id,
        name=payload.name.strip(),
        mode=payload.mode,
    )
    session.add_all([node, view])
    await session.flush()
    source_rows = [CombinedTimelineSource(
        view_id=view.id, timeline_id=item.id, timeline_name=item.name, sort_order=index,
    ) for index, item in enumerate(sources)]
    session.add_all(source_rows)
    if view.mode == "copy":
        await copy_complete_sources(session, view, sources, user)
    board.revision += 1
    view.revision += 1
    await session.flush()
    return await broadcast_commit(session, board.project_id, user, {
        "view": view_dict(view),
        "sources": [source_dict(item) for item in source_rows],
        "node": node_view(node),
        "revision": board.revision,
    })


@router.patch("/combined-timeline-views/{view_id}")
async def patch_combined_timeline_view(
    view_id: UUID,
    payload: CombinedTimelineViewPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    view = await lock_view(session, view_id, user)
    if view.revision != payload.base_revision:
        raise HTTPException(status_code=409, detail={"code": "combined_view_revision_conflict", "revision": view.revision})
    board = await session.scalar(select(Board).where(Board.id == view.board_id).with_for_update())
    node = await session.scalar(select(CanvasNode).where(CanvasNode.id == view.canvas_node_id).with_for_update())
    if not board or not node or node.deleted_at:
        raise HTTPException(status_code=404, detail="Combined timeline canvas item not found")
    current_sources = list(await session.scalars(select(CombinedTimelineSource).where(
        CombinedTimelineSource.view_id == view.id,
    ).order_by(CombinedTimelineSource.sort_order)))
    current_ids = [item.timeline_id for item in current_sources if item.timeline_id]
    requested_ids = payload.source_timeline_ids if payload.source_timeline_ids is not None else current_ids
    requested_mode = payload.mode or view.mode
    sources = await source_timelines(session, view.project_id, requested_ids, user)
    requested_set = {item.id for item in sources}
    removed = [item for item in current_sources if item.timeline_id not in requested_set]
    added = [item for item in sources if item.id not in set(current_ids)]
    # Move existing rows out of the final range first. SQLite checks the
    # per-view ordering constraint row by row, so direct swaps can otherwise
    # collide even though the final order is unique.
    for index, item in enumerate(current_sources):
        item.sort_order = 10_000 + index
    await session.flush()
    if removed:
        if view.mode == "copy":
            removed_ids = [item.timeline_id for item in removed if item.timeline_id]
            links = list(await session.scalars(select(CombinedTimelineActivityLink).where(
                CombinedTimelineActivityLink.view_id == view.id,
                CombinedTimelineActivityLink.source_timeline_id.in_(removed_ids),
            ))) if removed_ids else []
            for link in links:
                link.source_timeline_id = None
                link.source_timeline_task_id = None
        await session.execute(delete(CombinedTimelineSource).where(
            CombinedTimelineSource.id.in_([item.id for item in removed]),
        ))
    by_timeline = {item.timeline_id: item for item in current_sources if item.timeline_id in requested_set}
    next_rows: list[CombinedTimelineSource] = []
    for index, source in enumerate(sources):
        row = by_timeline.get(source.id)
        if not row:
            row = CombinedTimelineSource(
                view_id=view.id, timeline_id=source.id, timeline_name=source.name, sort_order=index,
            )
            session.add(row)
        row.timeline_name = source.name
        row.sort_order = index
        next_rows.append(row)
    if view.mode == "copy" and requested_mode == "copy" and added:
        working = await create_working_timeline(session, view, sources)
        for source in added:
            await copy_complete_sources(session, view, [source], user)
        working.revision += 1
    if requested_mode != view.mode:
        if requested_mode == "copy":
            view.mode = "copy"
            working = await copy_complete_sources(session, view, sources, user)
            working.revision += 1
        else:
            # Preserve the old working timeline as hidden history, but detach
            # its copies so the presentation immediately returns to live data.
            await session.execute(delete(CombinedTimelineActivityLink).where(
                CombinedTimelineActivityLink.view_id == view.id,
            ))
            view.mode = "live"
        if view.working_timeline_id:
            working = await session.get(Timeline, view.working_timeline_id)
            working_object = await session.get(ModelObject, working.model_object_id) if working else None
            if working_object:
                working_object.metadata_values = {
                    **(working_object.metadata_values or {}),
                    "internalCombinedView": view.mode == "live",
                }
    if payload.name is not None:
        view.name = payload.name.strip()
        node.label = {**(node.label or {}), "text": view.name}
    view.revision += 1
    node.revision += 1
    node.payload = {
        **(node.payload or {}),
        "combinedViewId": str(view.id),
        "combinedTimelineIds": [str(item.id) for item in sources],
        "mode": view.mode,
        "liveView": view.mode == "live",
        "viewVersion": 2,
    }
    board.revision += 1
    await session.flush()
    return await broadcast_commit(session, view.project_id, user, {
        "view": view_dict(view),
        "sources": [source_dict(item) for item in next_rows],
        "node": node_view(node),
        "revision": board.revision,
    })


@router.get("/combined-timeline-views/{view_id}/preferences")
async def get_combined_timeline_preferences(
    view_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    view = await accessible_view(session, view_id, user)
    preference = await user_preference(session, view, user)
    return preference_dict(view, preference)


@router.put("/combined-timeline-views/{view_id}/preferences")
async def update_combined_timeline_preferences(
    view_id: UUID,
    payload: CombinedTimelinePreferenceUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    view = await accessible_view(session, view_id, user, "edit" if payload.scope == "project" else "view")
    preference = await user_preference(session, view, user, create=payload.scope == "personal")
    if payload.scope == "project":
        if view.revision != payload.base_revision:
            raise HTTPException(status_code=409, detail={"code": "combined_view_revision_conflict", "revision": view.revision})
        board = await session.scalar(select(Board).where(Board.id == view.board_id).with_for_update())
        if not board:
            raise HTTPException(status_code=404, detail="Board not found")
        if payload.setting == "hierarchy":
            view.hierarchy_filter = "level:1" if payload.reset else str(payload.value)
            await session.execute(update(UserCombinedTimelinePreference).where(
                UserCombinedTimelinePreference.view_id == view.id,
            ).values(hierarchy_filter=None))
            if preference:
                preference.hierarchy_filter = None
        elif payload.setting == "grid":
            view.grid_frequency = "auto" if payload.reset else str(payload.value)
            await session.execute(update(UserCombinedTimelinePreference).where(
                UserCombinedTimelinePreference.view_id == view.id,
            ).values(grid_frequency=None))
            if preference:
                preference.grid_frequency = None
        else:
            view.range_start = None if payload.reset else payload.start
            view.range_end = None if payload.reset else payload.finish
            await session.execute(update(UserCombinedTimelinePreference).where(
                UserCombinedTimelinePreference.view_id == view.id,
            ).values(range_start=None, range_end=None))
            if preference:
                preference.range_start = None
                preference.range_end = None
        view.revision += 1
        board.revision += 1
        await session.flush()
        effective = preference_dict(view, preference)
        return await broadcast_commit(session, view.project_id, user, {
            "view": view_dict(view), "preference": effective, "revision": board.revision,
        })

    assert preference is not None
    if payload.setting == "hierarchy":
        preference.hierarchy_filter = None if payload.reset else payload.value
    elif payload.setting == "grid":
        preference.grid_frequency = None if payload.reset else payload.value
    else:
        preference.range_start = None if payload.reset else payload.start
        preference.range_end = None if payload.reset else payload.finish
    await session.commit()
    await session.refresh(preference)
    return preference_dict(view, preference)


def apply_task_patch(task: Task, payload: CombinedTimelineActivityPatch) -> None:
    for field in ("title", "description", "status", "progress", "is_milestone"):
        value = getattr(payload, field)
        if value is not None:
            setattr(task, field, value.strip() if field == "title" else value)


def apply_schedule_patch(
    schedule: TimelineTask,
    payload: CombinedTimelineActivityPatch,
    *,
    lane_id: UUID | None = None,
    apply_lane: bool = False,
) -> None:
    start = payload.start_date or schedule.start_date
    finish = payload.finish_date or schedule.finish_date
    if finish < start:
        raise HTTPException(status_code=422, detail={"code": "invalid_date_range"})
    schedule.start_date = start
    schedule.finish_date = finish
    if apply_lane and lane_id is not None:
        schedule.lane_id = lane_id
    schedule.revision += 1


@router.patch("/combined-timeline-views/{view_id}/activities/{activity_id}")
async def patch_combined_timeline_activity(
    view_id: UUID,
    activity_id: UUID,
    payload: CombinedTimelineActivityPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    view = await lock_view(session, view_id, user)
    if view.revision != payload.base_revision:
        raise HTTPException(status_code=409, detail={"code": "combined_view_revision_conflict", "revision": view.revision})
    links = list(await session.scalars(select(CombinedTimelineActivityLink).where(
        CombinedTimelineActivityLink.view_id == view.id,
        or_(
            CombinedTimelineActivityLink.source_timeline_task_id == activity_id,
            CombinedTimelineActivityLink.copy_timeline_task_id == activity_id,
        ),
    ).with_for_update()))
    link = links[0] if links else None
    source_schedule = (
        await session.get(TimelineTask, link.source_timeline_task_id)
        if link and link.source_timeline_task_id
        else None if link
        else await session.get(TimelineTask, activity_id)
    )
    source_ids = set(await session.scalars(select(CombinedTimelineSource.timeline_id).where(
        CombinedTimelineSource.view_id == view.id,
    )))
    if source_schedule and source_schedule.timeline_id not in source_ids and not link:
        source_schedule = None
    if source_schedule and payload.source_revision is not None and source_schedule.revision != payload.source_revision:
        raise HTTPException(status_code=409, detail={"code": "source_activity_revision_conflict", "revision": source_schedule.revision})
    copy_schedule = await session.get(TimelineTask, link.copy_timeline_task_id) if link else None
    if payload.scope == "view_only" and not copy_schedule:
        if not source_schedule:
            raise HTTPException(status_code=409, detail={"code": "source_activity_unavailable"})
        source = await session.get(Timeline, source_schedule.timeline_id)
        if not source or source.deleted_at:
            raise HTTPException(status_code=409, detail={"code": "source_timeline_unavailable"})
        working = await create_working_timeline(session, view, [source])
        copy_schedule, link = await copy_source_schedule(session, view, working, source, source_schedule, user)
    source_lane: TimelineLane | None = None
    copy_lane: TimelineLane | None = None
    if payload.lane_id is not None:
        requested_lane = await session.get(TimelineLane, payload.lane_id)
        if not requested_lane:
            raise HTTPException(status_code=409, detail={"code": "lane_unavailable"})
        if link and link.source_timeline_id:
            if not source_schedule or requested_lane.timeline_id != source_schedule.timeline_id:
                raise HTTPException(status_code=409, detail={"code": "source_lane_mismatch"})
            source_lane = requested_lane
            if copy_schedule:
                source = await session.get(Timeline, source_schedule.timeline_id)
                working = await session.get(Timeline, copy_schedule.timeline_id)
                if not source or source.deleted_at or not working or working.deleted_at:
                    raise HTTPException(status_code=409, detail={"code": "source_timeline_unavailable"})
                copy_lane = await existing_or_new_working_lane(session, working, source, source_lane)
        elif copy_schedule and requested_lane.timeline_id == copy_schedule.timeline_id:
            copy_lane = requested_lane
        elif source_schedule and requested_lane.timeline_id == source_schedule.timeline_id:
            source_lane = requested_lane
        else:
            raise HTTPException(status_code=409, detail={"code": "lane_mismatch"})
    affected_schedules: list[TimelineTask] = []
    if copy_schedule:
        copy_task = await session.get(Task, copy_schedule.task_id)
        if not copy_task:
            raise HTTPException(status_code=409, detail={"code": "view_activity_unavailable"})
        apply_task_patch(copy_task, payload)
        apply_schedule_patch(copy_schedule, payload, lane_id=copy_lane.id if copy_lane else None, apply_lane=payload.lane_id is not None)
        affected_schedules.append(copy_schedule)
    if payload.scope == "view_and_source":
        if not source_schedule:
            raise HTTPException(status_code=409, detail={"code": "source_activity_unavailable"})
        source = await session.get(Timeline, source_schedule.timeline_id)
        if not source or source.deleted_at:
            raise HTTPException(status_code=409, detail={"code": "source_timeline_unavailable"})
        await require_content_permission(session, view.project_id, user, "model_object", source.model_object_id, "edit")
        source_task = await session.get(Task, source_schedule.task_id)
        if not source_task or source_task.deleted_at:
            raise HTTPException(status_code=409, detail={"code": "source_activity_unavailable"})
        apply_task_patch(source_task, payload)
        apply_schedule_patch(source_schedule, payload, lane_id=source_lane.id if source_lane else None, apply_lane=payload.lane_id is not None)
        source.revision += 1
        affected_schedules.append(source_schedule)
        if link:
            link.source_task_revision = source_schedule.revision
    if not affected_schedules:
        raise HTTPException(status_code=404, detail="Combined timeline activity not found")
    if view.working_timeline_id:
        working = await session.get(Timeline, view.working_timeline_id)
        if working and copy_schedule:
            working.revision += 1
    impacted_names: list[str] = []
    if source_schedule:
        shared_timeline_ids = list(await session.scalars(select(TimelineTask.timeline_id).where(
            TimelineTask.task_id == source_schedule.task_id,
        )))
        impacted_names = list(await session.scalars(select(Timeline.name).where(
            Timeline.id.in_(shared_timeline_ids), Timeline.deleted_at.is_(None),
        ))) if shared_timeline_ids else []
    view.revision += 1
    await session.flush()
    return await broadcast_commit(session, view.project_id, user, {
        "view": view_dict(view),
        "link": link_dict(link) if link else None,
        "affectedTimelineNames": impacted_names,
    })


@router.get("/combined-timeline-views/{view_id}")
async def get_combined_timeline_view(
    view_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    view = await session.get(CombinedTimelineView, view_id)
    if not view:
        raise HTTPException(status_code=404, detail="Combined timeline view not found")
    await require_content_permission(session, view.project_id, user, "board", view.board_id, "view")
    sources = list(await session.scalars(select(CombinedTimelineSource).where(
        CombinedTimelineSource.view_id == view.id,
    ).order_by(CombinedTimelineSource.sort_order)))
    links = list(await session.scalars(select(CombinedTimelineActivityLink).where(
        CombinedTimelineActivityLink.view_id == view.id,
    )))
    return {
        "view": view_dict(view),
        "sources": [source_dict(item) for item in sources],
        "activityLinks": [link_dict(item) for item in links],
    }
