from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from statistics import mean
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    Project,
    ProjectChangeProposal,
    ProjectMembership,
    Task,
    Timeline,
    TimelineTask,
    User,
)
from .version_governance import signoff_matrix_summary


def _scheduled_item_view(
    schedule: TimelineTask,
    task: Task,
    project: Project,
    *,
    risk_kind: str | None = None,
) -> dict[str, Any]:
    item = {
        "id": str(schedule.id),
        "task_id": str(task.id),
        "title": task.title,
        "project_id": str(project.id),
        "project_name": project.name,
        "start_date": schedule.start_date.isoformat(),
        "finish_date": schedule.finish_date.isoformat(),
        "effective_date": schedule.finish_date.isoformat(),
        "status": task.status,
        "progress_percent": task.progress,
        "is_milestone": task.is_milestone,
    }
    if risk_kind:
        item["risk_kind"] = risk_kind
    return item


def _delivery_item_view(
    schedule: TimelineTask,
    task: Task,
    project: Project,
) -> dict[str, Any]:
    """Return the truthful, user-visible delivery fields for one scheduled task."""
    return {
        # The task is the delivery item's stable identity. A TimelineTask is only
        # one placement and the same task may legitimately appear on many timelines.
        "id": str(task.id),
        "task_id": str(task.id),
        "project_id": str(project.id),
        "project_name": project.name,
        "title": task.title,
        "description": task.description,
        "item_type": "milestone" if task.is_milestone else "task",
        "status": task.status,
        "progress_percent": task.progress,
        "start_date": schedule.start_date.isoformat(),
        "finish_date": schedule.finish_date.isoformat(),
    }


def _canonical_schedule_key(schedule: TimelineTask) -> tuple[Any, ...]:
    """Choose the same placement whenever a task appears on several timelines."""
    return (
        schedule.start_date,
        schedule.finish_date,
        str(schedule.timeline_id),
        str(schedule.id),
    )


async def build_portfolio_summary(
    session: AsyncSession,
    user: User,
    *,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the authenticated, read-only Mission Control aggregate."""
    now = generated_at or datetime.now(timezone.utc)
    today = now.date()
    membership_ids = select(ProjectMembership.project_id).where(ProjectMembership.user_id == user.id)
    projects = list(await session.scalars(
        select(Project).where(
            Project.deleted_at.is_(None),
            or_(Project.owner_id == user.id, Project.id.in_(membership_ids)),
        ).order_by(Project.updated_at.desc())
    ))
    project_by_id = {project.id: project for project in projects}
    project_ids = list(project_by_id)

    schedules_by_project: dict[UUID, list[tuple[TimelineTask, Task]]] = defaultdict(list)
    if project_ids:
        schedule_rows = (await session.execute(
            select(TimelineTask, Task)
            .join(Task, Task.id == TimelineTask.task_id)
            .join(Timeline, Timeline.id == TimelineTask.timeline_id)
            .where(
                Task.project_id.in_(project_ids),
                Timeline.project_id == Task.project_id,
                Timeline.deleted_at.is_(None),
                Task.deleted_at.is_(None),
                Task.status != "cancelled",
            )
            .order_by(TimelineTask.finish_date, TimelineTask.start_date, Task.title)
        )).all()
        canonical_by_task: dict[UUID, tuple[TimelineTask, Task]] = {}
        for schedule, task in schedule_rows:
            existing = canonical_by_task.get(task.id)
            if existing is None or _canonical_schedule_key(schedule) < _canonical_schedule_key(existing[0]):
                canonical_by_task[task.id] = (schedule, task)
        for schedule, task in canonical_by_task.values():
            schedules_by_project[task.project_id].append((schedule, task))

        for project_schedules in schedules_by_project.values():
            project_schedules.sort(key=lambda row: (
                row[0].finish_date,
                row[0].start_date,
                row[1].title,
                str(row[1].id),
            ))

    milestones: list[dict[str, Any]] = []
    blocked_risks: list[dict[str, Any]] = []
    overdue_risks: list[dict[str, Any]] = []
    signoff_risks: list[dict[str, Any]] = []
    delivery_items: list[dict[str, Any]] = []
    project_rows: list[dict[str, Any]] = []

    for project in projects:
        rows = schedules_by_project.get(project.id, [])
        starts = [schedule.start_date for schedule, _task in rows]
        finishes = [schedule.finish_date for schedule, _task in rows]
        blocked = [(schedule, task) for schedule, task in rows if task.status == "blocked"]
        overdue = [
            (schedule, task)
            for schedule, task in rows
            if schedule.finish_date < today and task.status not in {"complete", "blocked"}
        ]
        progress_percent = round(mean(task.progress for _schedule, task in rows)) if rows else None
        signoff_summary = await signoff_matrix_summary(session, project.id, user=user)
        for governed_item in signoff_summary["items"]:
            if governed_item["status"] != "drift":
                continue
            signoff_risks.append({
                "id": f"signoff:{governed_item['type']}:{governed_item['subject_id']}",
                "task_id": governed_item["subject_id"], "title": governed_item["name"],
                "project_id": str(project.id), "project_name": project.name,
                "start_date": today.isoformat(), "finish_date": today.isoformat(),
                "effective_date": today.isoformat(), "status": "drift", "progress_percent": 0,
                "is_milestone": False, "risk_kind": "signoff_drift",
                "subject_type": governed_item["type"], "subject_id": governed_item["subject_id"],
            })

        if not rows:
            health = "unscheduled"
        elif blocked:
            health = "blocked"
        elif overdue:
            health = "overdue"
        elif all(task.status == "complete" for _schedule, task in rows):
            health = "complete"
        else:
            health = "on_track"

        for schedule, task in rows:
            delivery_items.append(_delivery_item_view(schedule, task, project))
            if task.is_milestone:
                milestones.append(_scheduled_item_view(schedule, task, project))
            if task.status == "blocked":
                blocked_risks.append(_scheduled_item_view(schedule, task, project, risk_kind="blocked"))
            elif schedule.finish_date < today and task.status != "complete":
                overdue_risks.append(_scheduled_item_view(schedule, task, project, risk_kind="overdue"))

        project_rows.append({
            "id": str(project.id),
            "name": project.name,
            "description": project.description,
            "organization_id": str(project.organization_id),
            "progress_percent": progress_percent,
            "health": health,
            "range_start": min(starts).isoformat() if starts else None,
            "range_end": max(finishes).isoformat() if finishes else None,
        })

    pending_approvals: list[dict[str, Any]] = []
    if project_ids:
        approval_rows = (await session.execute(
            select(ProjectChangeProposal, Project, User)
            .join(Project, Project.id == ProjectChangeProposal.project_id)
            .join(User, User.id == ProjectChangeProposal.created_by_id)
            .where(
                ProjectChangeProposal.project_id.in_(project_ids),
                ProjectChangeProposal.status == "pending",
            )
            .order_by(ProjectChangeProposal.created_at.desc())
        )).all()
        pending_approvals = [
            {
                "id": str(proposal.id),
                "project_id": str(project.id),
                "project_name": project.name,
                "created_by_id": str(creator.id),
                "requested_by": creator.display_name or creator.email,
                "agent_run_id": str(proposal.agent_run_id) if proposal.agent_run_id else None,
                "operation": proposal.operation,
                "summary": proposal.summary,
                "status": proposal.status,
                "created_at": proposal.created_at.isoformat(),
            }
            for proposal, project, creator in approval_rows
        ]

    milestones.sort(key=lambda item: (item["effective_date"], item["project_name"], item["title"]))
    blocked_risks.sort(key=lambda item: (item["effective_date"], item["project_name"], item["title"]))
    overdue_risks.sort(key=lambda item: (item["effective_date"], item["project_name"], item["title"]))
    delivery_items.sort(key=lambda item: (
        item["start_date"],
        item["finish_date"],
        item["project_name"],
        item["title"],
        item["task_id"],
    ))
    project_progress = [
        row["progress_percent"] for row in project_rows if row["progress_percent"] is not None
    ]
    delivery_types = [
        item_type
        for item_type in ("task", "milestone")
        if any(item["item_type"] == item_type for item in delivery_items)
    ]
    delivery_statuses = sorted({item["status"] for item in delivery_items})

    return {
        "generated_at": now.isoformat(),
        "totals": {
            "projects": len(project_rows),
            "delivery_items": len(delivery_items),
            "average_progress": round(mean(project_progress)) if project_progress else 0,
            "milestones": len(milestones),
            "blocked": len(blocked_risks),
            "overdue": len(overdue_risks),
            "pending_approvals": len(pending_approvals),
            **({"signoff_drift": len(signoff_risks)} if signoff_risks else {}),
        },
        "projects": project_rows,
        "delivery_items": delivery_items,
        "delivery_filters": {
            "types": delivery_types,
            "statuses": delivery_statuses,
        },
        "milestones": milestones,
        "risks": signoff_risks + blocked_risks + overdue_risks,
        "pending_approvals": pending_approvals,
    }
