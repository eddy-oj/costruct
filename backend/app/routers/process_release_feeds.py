"""Machine-readable feed of reviewed Costruct2 BPMN ProjectVersion releases."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..dependencies import bearer
from ..mcp_server import validate_bearer_token
from ..models import ProcessReleaseFeedEvent, ProjectVersion, ProjectVersionReview
from ..process_release_feed import process_release_entries, release_event_payload
from ..project_versions import reconstruct_version_state

router = APIRouter(prefix="/process-release-feeds", tags=["process release feeds"])


@router.get("/{project_id}")
async def read_process_release_feed(
    project_id: UUID,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Return exact BPMN content from reviewed, released ProjectVersions only."""

    context = (
        await validate_bearer_token(credentials.credentials)
        if credentials is not None
        else None
    )
    if context is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="MCP token required")
    if context.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    if not {"bpmn.read", "versions.read"}.issubset(context.capabilities):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="BPMN release-read capability required")

    events = list(await session.scalars(
        select(ProcessReleaseFeedEvent)
        .where(ProcessReleaseFeedEvent.project_id == project_id)
        .order_by(ProcessReleaseFeedEvent.project_sequence, ProcessReleaseFeedEvent.ordinal)
    ))
    all_entries: list[dict] = []
    event_version_ids = {event.version_id for event in events}
    for event in events:
        entry = dict(event.payload)
        entry["source_cursor"] = event.project_sequence * 1_000_000 + event.ordinal
        all_entries.append(entry)

    # Releases made before the append-only event table was introduced remain
    # addressable. A later withdrawal creates a new event and suppresses this
    # compatibility projection for that version.
    versions = list(
        await session.scalars(
            select(ProjectVersion)
            .where(
                ProjectVersion.project_id == project_id,
                ProjectVersion.release_status.in_(["released", "withdrawn"]),
            )
            .order_by(ProjectVersion.sequence, ProjectVersion.id)
        )
    )
    for version in versions:
        if version.id in event_version_ids:
            continue
        state = await reconstruct_version_state(session, version)
        review_ids = [
            str(value)
            for value in await session.scalars(
                select(ProjectVersionReview.id).where(
                    ProjectVersionReview.project_id == project_id,
                    ProjectVersionReview.version_id == version.id,
                    ProjectVersionReview.status == "approved",
                )
            )
        ]
        entries = process_release_entries(version, state, review_ids=review_ids)
        for entry_index, entry in enumerate(entries, start=1):
            # ProjectVersion sequence is immutable, and definition ordering is
            # fixed inside that immutable snapshot. Later withdrawal therefore
            # does not renumber any previously issued cursor.
            event = release_event_payload(entry, getattr(version, "release_status", "released"))
            event["source_cursor"] = version.sequence * 1_000_000 + entry_index
            all_entries.append(event)
    all_entries.sort(key=lambda entry: entry["source_cursor"])
    items = [entry for entry in all_entries if entry["source_cursor"] > after][:limit]
    next_cursor = items[-1]["source_cursor"] if items else after
    return {
        "schema_version": 1,
        "costruct2_project_id": str(project_id),
        "after": after,
        "next_cursor": next_cursor,
        "has_more": any(entry["source_cursor"] > next_cursor for entry in all_entries),
        "items": items,
    }
