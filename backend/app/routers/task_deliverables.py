from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..content_access import require_content_permission
from ..events import next_project_sequence
from ..models import IdempotencyRecord, Task, TaskDeliverable, User
from ..schemas import TaskDeliverablesReconcile
from ..task_deliverables import (
    DeliverableValidationError,
    deliverable_view,
    reconcile_task_deliverables,
)
from ..websocket_manager import connections

router = APIRouter(prefix="/tasks", tags=["task deliverables"])


async def _task(session: AsyncSession, task_id: UUID, user: User, minimum: str, *, lock: bool = False) -> Task:
    query = select(Task).where(Task.id == task_id, Task.deleted_at.is_(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    task = await session.scalar(query)
    if task is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    await require_content_permission(
        session, task.project_id, user, "model_object", task.model_object_id,
        "edit" if minimum != "viewer" else "view",
    )
    return task


async def _result(session: AsyncSession, task: Task) -> dict:
    items = list(await session.scalars(
        select(TaskDeliverable).where(TaskDeliverable.task_id == task.id).order_by(TaskDeliverable.sort_order, TaskDeliverable.id)
    ))
    return {"revision": task.deliverables_revision, "deliverables": [deliverable_view(item) for item in items]}


@router.get("/{task_id}/deliverables")
async def get_task_deliverables(
    task_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    task = await _task(session, task_id, user, "viewer")
    return await _result(session, task)


@router.put("/{task_id}/deliverables")
async def put_task_deliverables(
    task_id: UUID,
    payload: TaskDeliverablesReconcile,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    operation_type = f"task-deliverables:{task_id}"
    replay = await session.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user.id,
        IdempotencyRecord.request_id == payload.client_request_id,
        IdempotencyRecord.operation_type == operation_type,
    ))
    if replay:
        return replay.result
    task = await _task(session, task_id, user, "editor", lock=True)
    if task.deliverables_revision != payload.base_revision:
        raise HTTPException(status_code=409, detail={
            "code": "stale_revision", "currentRevision": task.deliverables_revision,
        })
    try:
        await reconcile_task_deliverables(
            session,
            project_id=task.project_id,
            task_id=task.id,
            user_id=user.id,
            items=[item.model_dump() for item in payload.deliverables],
        )
    except DeliverableValidationError as error:
        raise HTTPException(status_code=422, detail=error.detail) from None
    task.deliverables_revision += 1
    await session.flush()
    result = await _result(session, task)
    session.add(IdempotencyRecord(
        user_id=user.id,
        request_id=payload.client_request_id,
        operation_type=operation_type,
        result=result,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    ))
    sequence = await next_project_sequence(session, task.project_id)
    await session.commit()
    await connections.broadcast(task.project_id, {
        "type": "task.deliverables.committed",
        "projectId": str(task.project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "taskId": str(task.id),
        **result,
    })
    return result
