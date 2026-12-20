from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select

from .database import SessionLocal
from .model_objects import AESTHETIC_MODEL_OBJECT_TYPES
from .models import ModelObject, Project

logger = logging.getLogger("costruct.model_object_counts")
REFRESH_INTERVAL_SECONDS = 300


async def refresh_stale_model_object_counts(*, stale_after: timedelta = timedelta(minutes=5)) -> int:
    now = datetime.now(timezone.utc)
    stale_before = now - stale_after
    async with SessionLocal() as session:
        projects = list(await session.scalars(
            select(Project).where(
                Project.deleted_at.is_(None),
                or_(Project.model_object_counted_at.is_(None), Project.model_object_counted_at < stale_before),
            )
        ))
        if not projects:
            return 0
        project_ids = [project.id for project in projects]
        rows = (await session.execute(
            select(ModelObject.project_id, func.count(ModelObject.id))
            .where(
                ModelObject.project_id.in_(project_ids),
                ModelObject.deleted_at.is_(None),
                ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
                ModelObject.object_type != "dbmlTableContract",
            )
            .group_by(ModelObject.project_id)
        )).all()
        counts = {project_id: int(count) for project_id, count in rows}
        for project in projects:
            project.model_object_count = counts.get(project.id, 0)
            project.model_object_counted_at = now
        await session.commit()
        return len(projects)


async def run_model_object_count_refresh(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=REFRESH_INTERVAL_SECONDS)
            continue
        except TimeoutError:
            pass
        try:
            await refresh_stale_model_object_counts()
        except Exception:
            logger.exception("Could not refresh project model-object counts")
