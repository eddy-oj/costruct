from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..account_email import send_account_email
from ..database import get_session
from ..auth_rate_limit import enforce_auth_rate_limit
from ..ai_provider_factory import ProviderResolutionError, resolve_database_provider_model
from ..config import settings
from ..dependencies import get_current_user, require_platform_admin
from ..models import OrganizationMembership, SupportTicket, SupportTicketEvent, User
from ..schemas import SupportAssistantRequest, SupportTicketComment, SupportTicketCreate, SupportTicketPatch, SupportTicketRefinementRequest
from ..support_assistant import answer_support_question, refine_support_ticket
from .ai_admin import platform_config

router = APIRouter(tags=["support"])
logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def add_ticket_event(
    session: AsyncSession,
    ticket: SupportTicket,
    actor: User,
    event_type: str,
    *,
    message: str = "",
    data: dict[str, Any] | None = None,
) -> None:
    session.add(SupportTicketEvent(
        ticket_id=ticket.id,
        actor_id=actor.id,
        event_type=event_type,
        message=message,
        data=data or {},
    ))


async def deliver_support_reply(
    ticket_id: UUID,
    recipient: str,
    ticket_subject: str,
    message: str,
    actor_name: str,
) -> None:
    case_reference = str(ticket_id)[:8].upper()
    safe_subject = " ".join(ticket_subject.splitlines()).strip()
    subject = f"[Costruct support #{case_reference}] {safe_subject}"
    cases_url = f"{settings.frontend_origin.rstrip('/')}/projects"
    text = (
        f"{actor_name} replied to your Costruct support case \"{ticket_subject}\":\n\n"
        f"{message}\n\n"
        "To review the case history and respond, sign in to Costruct and open "
        f"Help & support, then My cases:\n{cases_url}\n\n"
        f"Case reference: #{case_reference}"
    )
    try:
        await send_account_email(recipient, subject, text)
    except Exception:
        logger.exception("Support reply email delivery failed: ticket_id=%s", ticket_id)


async def ticket_views(session: AsyncSession, tickets: list[SupportTicket]) -> list[dict[str, Any]]:
    events_by_ticket: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
    if tickets:
        ranked_events = select(
            SupportTicketEvent.id,
            SupportTicketEvent.ticket_id,
            SupportTicketEvent.actor_id,
            SupportTicketEvent.event_type,
            SupportTicketEvent.message,
            SupportTicketEvent.data,
            SupportTicketEvent.created_at,
            func.row_number().over(
                partition_by=SupportTicketEvent.ticket_id,
                order_by=(SupportTicketEvent.created_at.desc(), SupportTicketEvent.id.desc()),
            ).label("event_rank"),
        ).where(
            SupportTicketEvent.ticket_id.in_([ticket.id for ticket in tickets])
        ).subquery()
        rows = (await session.execute(
            select(ranked_events, User.display_name)
            .outerjoin(User, User.id == ranked_events.c.actor_id)
            .where(ranked_events.c.event_rank <= 50)
            .order_by(ranked_events.c.ticket_id, ranked_events.c.created_at, ranked_events.c.id)
        )).all()
        for row in rows:
            values = row._mapping
            actor_id = values["actor_id"]
            events_by_ticket[values["ticket_id"]].append({
                "id": str(values["id"]),
                "event_type": values["event_type"],
                "actor_id": str(actor_id) if actor_id else None,
                "actor_name": values["display_name"] or "Former user",
                "message": values["message"],
                "data": values["data"],
                "created_at": values["created_at"].isoformat(),
            })
    return [{
        "id": str(ticket.id),
        "organization_id": str(ticket.organization_id) if ticket.organization_id else None,
        "created_by_id": str(ticket.created_by_id) if ticket.created_by_id else None,
        "assigned_to_id": str(ticket.assigned_to_id) if ticket.assigned_to_id else None,
        "requester_email": ticket.requester_email,
        "subject": ticket.subject,
        "description": ticket.description,
        "status": ticket.status,
        "priority": ticket.priority,
        "resolved_at": ticket.resolved_at.isoformat() if ticket.resolved_at else None,
        "created_at": ticket.created_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
        "events": events_by_ticket[ticket.id],
    } for ticket in tickets]


@router.post("/support/assistant")
async def support_assistant(
    payload: SupportAssistantRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    await enforce_auth_rate_limit(request, "support")
    config = await platform_config(session)
    try:
        resolved = await resolve_database_provider_model(session, model_purpose="support")
    except ProviderResolutionError:
        resolved = None
    await session.commit()
    return await answer_support_question(
        payload,
        model_name=resolved.model_name if resolved else config.support_model_name,
        provider_enabled=config.is_enabled and resolved is not None,
        provider=resolved.provider if resolved else "openai",
        api_key=resolved.api_key if resolved else "",
        reasoning_effort=resolved.reasoning_effort if resolved else None,
    )


@router.get("/support/tickets")
async def list_my_tickets(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    tickets = list(await session.scalars(
        select(SupportTicket)
        .where(or_(
            SupportTicket.created_by_id == user.id,
            SupportTicket.assigned_to_id == user.id,
        ))
        .order_by(SupportTicket.updated_at.desc())
        .limit(100)
    ))
    return await ticket_views(session, tickets)


@router.post("/support/assistant/ticket-draft")
async def support_ticket_draft(
    payload: SupportTicketRefinementRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    await enforce_auth_rate_limit(request, "support")
    config = await platform_config(session)
    try:
        resolved = await resolve_database_provider_model(session, model_purpose="support")
    except ProviderResolutionError:
        resolved = None
    await session.commit()
    return await refine_support_ticket(
        payload,
        model_name=resolved.model_name if resolved else config.support_model_name,
        provider_enabled=config.is_enabled and resolved is not None,
        provider=resolved.provider if resolved else "openai",
        api_key=resolved.api_key if resolved else "",
        reasoning_effort=resolved.reasoning_effort if resolved else None,
    )


@router.post("/support/tickets", status_code=201)
async def create_ticket(
    payload: SupportTicketCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    if payload.organization_id is not None:
        membership = await session.scalar(select(OrganizationMembership.id).where(
            OrganizationMembership.organization_id == payload.organization_id,
            OrganizationMembership.user_id == user.id,
        ))
        if not membership:
            raise HTTPException(status_code=404, detail="Organisation not found")
    ticket = SupportTicket(
        organization_id=payload.organization_id,
        created_by_id=user.id,
        requester_email=user.email,
        subject=payload.subject.strip(),
        description=payload.description.strip(),
        status="open",
        priority=payload.priority,
    )
    session.add(ticket)
    await session.flush()
    add_ticket_event(
        session, ticket, user, "created", message="Support request created"
    )
    await session.commit()
    await session.refresh(ticket)
    return (await ticket_views(session, [ticket]))[0]


@router.post("/support/tickets/{ticket_id}/comments")
async def comment_on_ticket(
    ticket_id: UUID,
    payload: SupportTicketComment,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    ticket = await session.scalar(
        select(SupportTicket).where(SupportTicket.id == ticket_id).with_for_update()
    )
    if not ticket or (
        ticket.created_by_id != user.id
        and ticket.assigned_to_id != user.id
        and not user.is_platform_admin
    ):
        raise HTTPException(status_code=404, detail="Support ticket not found")
    if ticket.status == "closed":
        raise HTTPException(status_code=409, detail="Closed support tickets cannot receive comments")
    add_ticket_event(
        session, ticket, user, "comment", message=payload.message.strip()
    )
    ticket.updated_at = utc_now()
    if ticket.status == "waiting_on_requester" and ticket.created_by_id == user.id:
        before = ticket.status
        ticket.status = "open"
        add_ticket_event(
            session,
            ticket,
            user,
            "status_changed",
            message="Requester replied",
            data={"before": before, "after": ticket.status},
        )
    await session.commit()
    await session.refresh(ticket)
    if payload.email_requester:
        background_tasks.add_task(
            deliver_support_reply,
            ticket.id,
            ticket.requester_email,
            ticket.subject,
            payload.message.strip(),
            user.display_name,
        )
    return (await ticket_views(session, [ticket]))[0]


@router.get("/admin/support/tickets")
async def list_platform_tickets(
    status: str = Query(default="", max_length=32),
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict[str, Any]]:
    statement = select(SupportTicket).order_by(SupportTicket.updated_at.desc()).limit(limit)
    if status:
        if status not in {"active", "open", "in_progress", "waiting_on_requester", "resolved", "closed"}:
            raise HTTPException(status_code=422, detail="Unsupported support ticket status")
        statement = statement.where(
            SupportTicket.status.not_in(("resolved", "closed"))
            if status == "active"
            else SupportTicket.status == status
        )
    return await ticket_views(session, list(await session.scalars(statement)))


@router.patch("/admin/support/tickets/{ticket_id}")
async def patch_platform_ticket(
    ticket_id: UUID,
    payload: SupportTicketPatch,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict[str, Any]:
    ticket = await session.scalar(
        select(SupportTicket).where(SupportTicket.id == ticket_id).with_for_update()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="Support ticket not found")
    fields = payload.model_fields_set
    if "status" in fields and payload.status != ticket.status:
        before = ticket.status
        ticket.status = payload.status or ticket.status
        ticket.resolved_at = utc_now() if ticket.status in {"resolved", "closed"} else None
        add_ticket_event(
            session,
            ticket,
            admin,
            "status_changed",
            message=f"Status changed to {ticket.status.replace('_', ' ')}",
            data={"before": before, "after": ticket.status},
        )
    if "priority" in fields and payload.priority != ticket.priority:
        before = ticket.priority
        ticket.priority = payload.priority or ticket.priority
        add_ticket_event(
            session,
            ticket,
            admin,
            "priority_changed",
            message=f"Priority changed to {ticket.priority}",
            data={"before": before, "after": ticket.priority},
        )
    if "assigned_to_id" in fields and payload.assigned_to_id != ticket.assigned_to_id:
        if payload.assigned_to_id is not None:
            assignee = await session.scalar(select(User).where(
                User.id == payload.assigned_to_id,
                User.is_active.is_(True),
            ))
            if not assignee:
                raise HTTPException(status_code=422, detail="Assignee must be an active user")
        before = ticket.assigned_to_id
        ticket.assigned_to_id = payload.assigned_to_id
        add_ticket_event(
            session,
            ticket,
            admin,
            "assignment_changed",
            message="Support owner updated",
            data={
                "before": str(before) if before else None,
                "after": str(ticket.assigned_to_id) if ticket.assigned_to_id else None,
            },
        )
    await session.commit()
    await session.refresh(ticket)
    return (await ticket_views(session, [ticket]))[0]
