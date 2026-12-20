from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..dependencies import get_current_user, require_platform_admin
from ..models import (
    DataRightsRequest,
    Organization,
    OrganizationMembership,
    PlatformAuditEvent,
    Project,
    ProjectInvitation,
    ProjectMembership,
    SupportTicket,
    User,
)
from ..schemas import DataRightsRequestCreate, DataRightsRequestPatch
from ..serialization import model_dict
from .support import ticket_views

router = APIRouter(tags=["privacy and data rights"])
OPEN_STATUSES = {"submitted", "in_review", "waiting_on_requester"}
TERMINAL_STATUSES = {"fulfilled", "rejected", "cancelled"}


def request_view(item: DataRightsRequest) -> dict:
    return model_dict(
        item,
        "id",
        "user_id",
        "requester_email",
        "request_type",
        "status",
        "assigned_to_id",
        "due_at",
        "resolved_at",
        "resolution_summary",
        "created_at",
        "updated_at",
    )


@router.get("/privacy/requests")
async def list_my_data_rights_requests(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    items = list(await session.scalars(
        select(DataRightsRequest)
        .where(DataRightsRequest.user_id == user.id)
        .order_by(DataRightsRequest.created_at.desc())
        .limit(100)
    ))
    return [request_view(item) for item in items]


@router.post("/privacy/requests", status_code=201)
async def create_data_rights_request(
    payload: DataRightsRequestCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    duplicate = await session.scalar(select(DataRightsRequest.id).where(
        DataRightsRequest.user_id == user.id,
        DataRightsRequest.request_type == payload.request_type,
        DataRightsRequest.status.in_(OPEN_STATUSES),
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail={"code": "data_rights_request_open"})
    item = DataRightsRequest(
        user_id=user.id,
        requester_email=user.email,
        request_type=payload.request_type,
        status="submitted",
        due_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    session.add(item)
    await session.flush()
    session.add(PlatformAuditEvent(
        actor_id=user.id,
        event_type="privacy.request_submitted",
        entity_type="data_rights_request",
        entity_id=item.id,
        data={"request_type": item.request_type},
    ))
    await session.commit()
    await session.refresh(item)
    return request_view(item)


@router.get("/privacy/export")
async def export_my_personal_data(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization_rows = (await session.execute(
        select(Organization.id, Organization.name, OrganizationMembership.role)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(OrganizationMembership.user_id == user.id)
        .order_by(Organization.name)
    )).all()
    project_rows = (await session.execute(
        select(Project.id, Project.name, ProjectMembership.role)
        .join(ProjectMembership, ProjectMembership.project_id == Project.id)
        .where(ProjectMembership.user_id == user.id, Project.deleted_at.is_(None))
        .order_by(Project.name)
    )).all()
    invitations = list(await session.scalars(
        select(ProjectInvitation)
        .where(func.lower(ProjectInvitation.email) == user.email.lower())
        .order_by(ProjectInvitation.created_at.desc())
        .limit(1000)
    ))
    tickets = list(await session.scalars(
        select(SupportTicket)
        .where(SupportTicket.created_by_id == user.id)
        .order_by(SupportTicket.created_at)
        .limit(1000)
    ))
    requests = list(await session.scalars(
        select(DataRightsRequest)
        .where(DataRightsRequest.user_id == user.id)
        .order_by(DataRightsRequest.created_at)
    ))
    audits = list(await session.scalars(
        select(PlatformAuditEvent)
        .where(PlatformAuditEvent.actor_id == user.id)
        .order_by(PlatformAuditEvent.created_at)
        .limit(5000)
    ))
    return {
        "generated_at": datetime.now(timezone.utc),
        "account": model_dict(
            user, "id", "email", "display_name", "is_active", "email_verified_at", "created_at", "updated_at"
        ),
        "organization_memberships": [
            {"organization_id": row[0], "organization_name": row[1], "role": row[2]}
            for row in organization_rows
        ],
        "project_memberships": [
            {"project_id": row[0], "project_name": row[1], "role": row[2]}
            for row in project_rows
        ],
        "project_invitations": [model_dict(
            item, "id", "project_id", "email", "role", "expires_at", "accepted_at", "revoked_at", "created_at"
        ) for item in invitations],
        "support_requests": await ticket_views(session, tickets),
        "data_rights_requests": [request_view(item) for item in requests],
        "platform_audit_events": [model_dict(
            item, "id", "event_type", "entity_type", "entity_id", "data", "created_at"
        ) for item in audits],
        "limits": {"invitations": 1000, "support_requests": 1000, "platform_audit_events": 5000},
    }


@router.get("/admin/privacy/requests")
async def list_platform_data_rights_requests(
    status: str = Query(default="", max_length=32),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict]:
    statement = select(DataRightsRequest).order_by(
        DataRightsRequest.due_at, DataRightsRequest.created_at
    ).limit(200)
    if status:
        supported = OPEN_STATUSES | TERMINAL_STATUSES
        if status not in supported:
            raise HTTPException(status_code=422, detail="Unsupported data-rights status")
        statement = statement.where(DataRightsRequest.status == status)
    return [request_view(item) for item in await session.scalars(statement)]


@router.patch("/admin/privacy/requests/{request_id}")
async def patch_platform_data_rights_request(
    request_id: UUID,
    payload: DataRightsRequestPatch,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    item = await session.scalar(
        select(DataRightsRequest).where(DataRightsRequest.id == request_id).with_for_update()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Data-rights request not found")
    before = {
        "status": item.status,
        "assigned_to_id": str(item.assigned_to_id) if item.assigned_to_id else None,
    }
    fields = payload.model_fields_set
    if "assigned_to_id" in fields:
        if payload.assigned_to_id is not None:
            assignee = await session.scalar(select(User).where(
                User.id == payload.assigned_to_id,
                User.is_active.is_(True),
                User.is_platform_admin.is_(True),
            ))
            if not assignee:
                raise HTTPException(status_code=422, detail="Assignee must be an active platform administrator")
        item.assigned_to_id = payload.assigned_to_id
    if "status" in fields and payload.status:
        item.status = payload.status
        item.resolved_at = datetime.now(timezone.utc) if item.status in TERMINAL_STATUSES else None
    if "resolution_summary" in fields:
        item.resolution_summary = (payload.resolution_summary or "").strip()
    if item.status in {"fulfilled", "rejected"} and not item.resolution_summary:
        raise HTTPException(status_code=422, detail="A resolution summary is required")
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="privacy.request_updated",
        entity_type="data_rights_request",
        entity_id=item.id,
        data={
            "before": before,
            "after": {
                "status": item.status,
                "assigned_to_id": str(item.assigned_to_id) if item.assigned_to_id else None,
            },
        },
    ))
    await session.commit()
    await session.refresh(item)
    return request_view(item)
