from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from httpx import AsyncClient

from app.database import SessionLocal
from app.models import (
    ModelObject,
    Organization,
    Project,
    ProjectChangeProposal,
    Task,
    Timeline,
    TimelineLane,
    TimelineTask,
)


async def _allow_multiple_projects(project_id: str) -> None:
    async with SessionLocal() as session:
        project = await session.get(Project, UUID(project_id))
        assert project is not None
        organization = await session.get(Organization, project.organization_id)
        assert organization is not None
        organization.plan_key = "pro"
        organization.plan_source = "manual"
        await session.commit()


async def _create_project(
    client: AsyncClient,
    auth: dict[str, str],
    name: str,
    description: str = "",
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": name, "description": description},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _seed_timeline(
    project_id: str,
    task_specs: list[dict[str, Any]],
    *,
    proposal_creator_id: str | None = None,
) -> dict[str, UUID]:
    async with SessionLocal() as session:
        timeline_object = ModelObject(
            project_id=UUID(project_id),
            object_type="timeline",
            name="Portfolio timeline",
        )
        session.add(timeline_object)
        await session.flush()
        starts = [spec["start_date"] for spec in task_specs]
        finishes = [spec["finish_date"] for spec in task_specs]
        timeline = Timeline(
            model_object_id=timeline_object.id,
            project_id=UUID(project_id),
            name="Portfolio timeline",
            range_start=min(starts),
            range_end=max(finishes),
            display_config={},
        )
        session.add(timeline)
        await session.flush()
        lane = TimelineLane(timeline_id=timeline.id, label="Delivery", sort_order=0)
        session.add(lane)
        await session.flush()

        task_ids: dict[str, UUID] = {}
        for index, spec in enumerate(task_specs):
            task_object = ModelObject(
                project_id=UUID(project_id),
                object_type="activity",
                name=spec["title"],
            )
            session.add(task_object)
            await session.flush()
            task = Task(
                model_object_id=task_object.id,
                project_id=UUID(project_id),
                title=spec["title"],
                description=spec.get("description", ""),
                status=spec["status"],
                progress=spec["progress"],
                is_milestone=spec.get("is_milestone", False),
                metadata_values={},
                deleted_at=spec.get("deleted_at"),
            )
            session.add(task)
            await session.flush()
            task_ids[spec["title"]] = task.id
            session.add(TimelineTask(
                timeline_id=timeline.id,
                task_id=task.id,
                lane_id=lane.id,
                sibling_order=index,
                start_date=spec["start_date"],
                finish_date=spec["finish_date"],
            ))

        if proposal_creator_id:
            session.add(ProjectChangeProposal(
                project_id=UUID(project_id),
                created_by_id=UUID(proposal_creator_id),
                mcp_token_id=None,
                operation="create_board",
                summary="Add the governed delivery board",
                payload={"name": "Delivery"},
                idempotency_key=f"portfolio-{uuid4()}",
                request_digest="a" * 64,
                status="pending",
            ))
        await session.commit()
        return task_ids


async def _schedule_existing_task(
    project_id: str,
    task_id: UUID,
    *,
    start_date: date,
    finish_date: date,
) -> None:
    async with SessionLocal() as session:
        timeline_object = ModelObject(
            project_id=UUID(project_id),
            object_type="timeline",
            name="Alternate portfolio timeline",
        )
        session.add(timeline_object)
        await session.flush()
        timeline = Timeline(
            model_object_id=timeline_object.id,
            project_id=UUID(project_id),
            name="Alternate portfolio timeline",
            range_start=start_date,
            range_end=finish_date,
            display_config={},
        )
        session.add(timeline)
        await session.flush()
        lane = TimelineLane(timeline_id=timeline.id, label="Alternate", sort_order=0)
        session.add(lane)
        await session.flush()
        session.add(TimelineTask(
            timeline_id=timeline.id,
            task_id=task_id,
            lane_id=lane.id,
            sibling_order=0,
            start_date=start_date,
            finish_date=finish_date,
        ))
        await session.commit()


async def test_portfolio_aggregates_real_schedule_risks_milestones_and_approvals(
    client: AsyncClient,
    auth: dict[str, str],
):
    today = date.today()
    active = await _create_project(client, auth, "Launch programme", "Customer launch plan")
    await _allow_multiple_projects(active["id"])
    empty = await _create_project(client, auth, "Unscheduled discovery", "No timeline yet")
    current_user = (await client.get("/api/v1/auth/me", headers=auth)).json()
    await _seed_timeline(active["id"], [
        {
            "title": "Scope confirmed",
            "status": "complete",
            "progress": 100,
            "start_date": today - timedelta(days=12),
            "finish_date": today - timedelta(days=10),
        },
        {
            "title": "Supplier dependency",
            "status": "blocked",
            "progress": 25,
            "start_date": today - timedelta(days=2),
            "finish_date": today + timedelta(days=2),
        },
        {
            "title": "Overdue build",
            "status": "in_progress",
            "progress": 50,
            "start_date": today - timedelta(days=8),
            "finish_date": today - timedelta(days=1),
        },
        {
            "title": "Go live",
            "status": "not_started",
            "progress": 0,
            "is_milestone": True,
            "start_date": today + timedelta(days=8),
            "finish_date": today + timedelta(days=8),
        },
    ], proposal_creator_id=current_user["id"])

    response = await client.get("/api/v1/projects/portfolio", headers=auth)
    assert response.status_code == 200, response.text
    body = response.json()

    assert datetime.fromisoformat(body["generated_at"]).tzinfo is not None
    assert body["totals"] == {
        "projects": 2,
        "delivery_items": 4,
        "average_progress": 44,
        "milestones": 1,
        "blocked": 1,
        "overdue": 1,
        "pending_approvals": 1,
    }
    projects = {item["id"]: item for item in body["projects"]}
    assert set(projects) == {active["id"], empty["id"]}
    assert projects[active["id"]] == {
        "id": active["id"],
        "name": "Launch programme",
        "description": "Customer launch plan",
        "organization_id": active["organization_id"],
        "progress_percent": 44,
        "health": "blocked",
        "range_start": (today - timedelta(days=12)).isoformat(),
        "range_end": (today + timedelta(days=8)).isoformat(),
    }
    assert projects[empty["id"]]["progress_percent"] is None
    assert projects[empty["id"]]["health"] == "unscheduled"
    assert projects[empty["id"]]["range_start"] is None
    assert projects[empty["id"]]["range_end"] is None

    delivery_items = {item["title"]: item for item in body["delivery_items"]}
    assert set(delivery_items) == {
        "Scope confirmed",
        "Supplier dependency",
        "Overdue build",
        "Go live",
    }
    assert delivery_items["Scope confirmed"] == {
        "id": delivery_items["Scope confirmed"]["task_id"],
        "task_id": delivery_items["Scope confirmed"]["task_id"],
        "project_id": active["id"],
        "project_name": "Launch programme",
        "title": "Scope confirmed",
        "description": "",
        "item_type": "task",
        "status": "complete",
        "progress_percent": 100,
        "start_date": (today - timedelta(days=12)).isoformat(),
        "finish_date": (today - timedelta(days=10)).isoformat(),
    }
    assert delivery_items["Go live"]["item_type"] == "milestone"
    assert body["delivery_filters"] == {
        "types": ["task", "milestone"],
        "statuses": ["blocked", "complete", "in_progress", "not_started"],
    }

    assert len(body["milestones"]) == 1
    milestone = body["milestones"][0]
    assert milestone["title"] == "Go live"
    assert milestone["project_id"] == active["id"]
    assert milestone["project_name"] == "Launch programme"
    assert milestone["effective_date"] == (today + timedelta(days=8)).isoformat()

    risks = {item["risk_kind"]: item for item in body["risks"]}
    assert set(risks) == {"blocked", "overdue"}
    assert risks["blocked"]["title"] == "Supplier dependency"
    assert risks["overdue"]["title"] == "Overdue build"
    assert all(item["project_id"] == active["id"] for item in body["risks"])
    assert all(item["project_name"] == "Launch programme" for item in body["risks"])

    assert len(body["pending_approvals"]) == 1
    approval = body["pending_approvals"][0]
    assert approval["project_id"] == active["id"]
    assert approval["project_name"] == "Launch programme"
    assert approval["requested_by"] == "Test Planner"
    assert approval["summary"] == "Add the governed delivery board"


async def test_portfolio_includes_memberships_but_isolates_inaccessible_project_data(
    client: AsyncClient,
    auth: dict[str, str],
):
    today = date.today()
    shared = await _create_project(client, auth, "Shared programme")
    await _allow_multiple_projects(shared["id"])
    private = await _create_project(client, auth, "Owner private programme")
    owner = (await client.get("/api/v1/auth/me", headers=auth)).json()
    member_registration = await client.post("/api/v1/auth/register", json={
        "email": "portfolio-member@example.com",
        "password": "strong-test-password",
        "display_name": "Portfolio Member",
    })
    assert member_registration.status_code == 201, member_registration.text
    member_auth = {"Authorization": f"Bearer {member_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{shared['id']}/memberships",
        headers=auth,
        json={"email": "portfolio-member@example.com", "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text

    await _seed_timeline(shared["id"], [{
        "title": "Visible delivery",
        "status": "in_progress",
        "progress": 20,
        "start_date": today,
        "finish_date": today + timedelta(days=5),
    }])
    await _seed_timeline(private["id"], [{
        "title": "Confidential blocker",
        "status": "blocked",
        "progress": 80,
        "is_milestone": True,
        "start_date": today,
        "finish_date": today + timedelta(days=3),
    }], proposal_creator_id=owner["id"])

    response = await client.get("/api/v1/projects/portfolio", headers=member_auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totals"] == {
        "projects": 1,
        "delivery_items": 1,
        "average_progress": 20,
        "milestones": 0,
        "blocked": 0,
        "overdue": 0,
        "pending_approvals": 0,
    }
    assert [project["id"] for project in body["projects"]] == [shared["id"]]
    assert body["milestones"] == []
    assert body["risks"] == []
    assert body["pending_approvals"] == []
    assert [item["title"] for item in body["delivery_items"]] == ["Visible delivery"]
    assert body["delivery_filters"] == {
        "types": ["task"],
        "statuses": ["in_progress"],
    }
    assert private["id"] not in response.text
    assert "Confidential blocker" not in response.text

    unauthenticated = await client.get("/api/v1/projects/portfolio")
    assert unauthenticated.status_code == 401


async def test_portfolio_delivery_items_dedupe_schedules_and_exclude_cancelled_or_deleted_tasks(
    client: AsyncClient,
    auth: dict[str, str],
):
    today = date.today()
    project = await _create_project(client, auth, "Delivery truth")
    task_ids = await _seed_timeline(project["id"], [
        {
            "title": "Canonical delivery",
            "description": "A real scheduled task",
            "status": "in_progress",
            "progress": 35,
            "start_date": today + timedelta(days=5),
            "finish_date": today + timedelta(days=9),
        },
        {
            "title": "Cancelled delivery",
            "status": "cancelled",
            "progress": 10,
            "start_date": today,
            "finish_date": today + timedelta(days=2),
        },
        {
            "title": "Deleted delivery",
            "status": "not_started",
            "progress": 0,
            "deleted_at": datetime.now().astimezone(),
            "start_date": today,
            "finish_date": today + timedelta(days=3),
        },
    ])
    await _schedule_existing_task(
        project["id"],
        task_ids["Canonical delivery"],
        start_date=today + timedelta(days=1),
        finish_date=today + timedelta(days=4),
    )

    response = await client.get("/api/v1/projects/portfolio", headers=auth)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["totals"]["delivery_items"] == 1
    assert len(body["delivery_items"]) == 1
    item = body["delivery_items"][0]
    assert item == {
        "id": str(task_ids["Canonical delivery"]),
        "task_id": str(task_ids["Canonical delivery"]),
        "project_id": project["id"],
        "project_name": "Delivery truth",
        "title": "Canonical delivery",
        "description": "A real scheduled task",
        "item_type": "task",
        "status": "in_progress",
        "progress_percent": 35,
        "start_date": (today + timedelta(days=1)).isoformat(),
        "finish_date": (today + timedelta(days=4)).isoformat(),
    }
    assert body["delivery_filters"] == {
        "types": ["task"],
        "statuses": ["in_progress"],
    }
    assert "Cancelled delivery" not in response.text
    assert "Deleted delivery" not in response.text
