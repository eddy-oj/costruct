from __future__ import annotations

import asyncio
from datetime import date, timedelta

from sqlalchemy import select

from .database import SessionLocal
from .model_objects import create_model_object
from .models import Board, CanvasNode, CreditBalance, Organization, OrganizationMembership, Project, Task, Timeline, TimelineLane, TimelinePlacement, TimelineTask, User
from .security import hash_password
from .billing_catalog_seed import ensure_billing_catalog


async def seed() -> None:
    from .config import settings

    if settings.environment == "production":
        raise RuntimeError("The development demo seed is disabled in production")
    async with SessionLocal() as session:
        await ensure_billing_catalog(session, settings.stripe_mode)
        user = await session.scalar(select(User).where(User.email == "demo@example.com"))
        if user:
            if user.is_platform_admin:
                user.is_platform_admin = False
            # Persist catalogue additions even when the demo user already
            # exists; otherwise a fresh effective-dated AI price is rolled
            # back on this early-return path.
            await session.commit()
            print("Demo data already exists")
            return
        user = User(
            email="demo@example.com",
            display_name="Demo Planner",
            password_hash=hash_password("demo-password"),
            is_platform_admin=False,
            first_run_welcome_status="viewed",
            canvas_tour_status="viewed",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Demo workspace", plan_key="free")
        session.add(organization)
        await session.flush()
        session.add_all([
            OrganizationMembership(organization_id=organization.id, user_id=user.id, role="owner"),
            CreditBalance(organization_id=organization.id),
        ])
        project = Project(name="Website launch", description="A sample delivery plan", owner_id=user.id, organization_id=organization.id)
        session.add(project)
        await session.flush()
        board = Board(project_id=project.id, name="Delivery board", camera={}, layers=[])
        timeline_object = await create_model_object(
            session, project_id=project.id, object_type="timeline", name="Launch timeline",
        )
        timeline = Timeline(
            model_object_id=timeline_object.id,
            project_id=project.id,
            name=timeline_object.name,
            range_start=date.today() - timedelta(days=3),
            range_end=date.today() + timedelta(days=28),
            display_config={"mode": "both", "dayWidth": 32, "chartHeight": 320},
        )
        session.add_all([board, timeline])
        await session.flush()
        node = CanvasNode(
            model_object_id=timeline_object.id,
            board_id=board.id,
            node_type="timeline",
            x=80,
            y=80,
            width=1120,
            height=680,
            style={"fill": "#ffffff", "stroke": "#cbd5e1"},
            label={"text": timeline_object.name, "anchor": "header"},
            payload={"timelineId": str(timeline.id), "displayMode": "both"},
        )
        session.add(node)
        await session.flush()
        session.add(TimelinePlacement(board_id=board.id, timeline_id=timeline.id, canvas_node_id=node.id))
        lanes = [
            TimelineLane(timeline_id=timeline.id, label="Planning", sort_order=0),
            TimelineLane(timeline_id=timeline.id, label="Delivery", sort_order=1),
            TimelineLane(timeline_id=timeline.id, label="Launch", sort_order=2),
        ]
        session.add_all(lanes)
        await session.flush()
        task_specs = [("Confirm scope", "complete", 100, False), ("Build experience", "in_progress", 55, False), ("Launch", "not_started", 0, True)]
        task_objects = [await create_model_object(session, project_id=project.id, object_type="activity", name=title) for title, *_ in task_specs]
        tasks = [
            Task(model_object_id=item_object.id, project_id=project.id, title=item_object.name, status=status, progress=progress, is_milestone=is_milestone)
            for item_object, (title, status, progress, is_milestone) in zip(task_objects, task_specs, strict=True)
        ]
        session.add_all(tasks)
        await session.flush()
        today = date.today()
        session.add_all([
            TimelineTask(timeline_id=timeline.id, task_id=tasks[0].id, lane_id=lanes[0].id, sibling_order=0, start_date=today, finish_date=today + timedelta(days=3)),
            TimelineTask(timeline_id=timeline.id, task_id=tasks[1].id, lane_id=lanes[1].id, sibling_order=1, start_date=today + timedelta(days=4), finish_date=today + timedelta(days=15)),
            TimelineTask(timeline_id=timeline.id, task_id=tasks[2].id, lane_id=lanes[2].id, sibling_order=2, start_date=today + timedelta(days=20), finish_date=today + timedelta(days=20)),
        ])
        await session.commit()
        print(f"Seeded project {project.id} and board {board.id}")


if __name__ == "__main__":
    asyncio.run(seed())
