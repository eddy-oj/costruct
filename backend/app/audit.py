from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import ProjectAuditEvent


def record_project_event(
    session: AsyncSession,
    *,
    project_id: UUID,
    actor_id: UUID | None,
    event_type: str,
    entity_type: str = "project",
    entity_id: UUID | None = None,
    source: str = "user",
    request_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> ProjectAuditEvent:
    """Stage an append-only audit event in the caller's transaction."""
    event = ProjectAuditEvent(
        project_id=project_id,
        actor_id=actor_id,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        source=source,
        request_id=request_id,
        data=data or {},
    )
    session.add(event)
    return event
