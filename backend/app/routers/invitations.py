from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..account_email import send_account_email
from ..audit import record_project_event
from ..config import settings
from ..database import get_session
from ..dependencies import get_current_user, require_project_roster_access
from ..entitlements import enforce_project_member_capacity, lock_project_collaboration_boundary
from ..events import next_project_sequence
from ..models import Board, CanvasNode, Project, ProjectInvitation, ProjectMembership, Task, TaskAssignment, User
from ..project_users import is_pending_project_user
from ..schemas import AccountTokenRequest, PendingProjectUserClaim, ProjectInvitationCreate
from ..security import create_single_use_token, token_digest
from ..websocket_manager import connections

router = APIRouter(tags=["invitations"])
logger = logging.getLogger(__name__)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def invitation_status(invitation: ProjectInvitation) -> str:
    if invitation.accepted_at:
        return "accepted"
    if invitation.revoked_at:
        return "revoked"
    if aware(invitation.expires_at) <= datetime.now(timezone.utc):
        return "expired"
    return "pending"


def invitation_view(invitation: ProjectInvitation, project_name: str) -> dict[str, Any]:
    return {
        "id": str(invitation.id),
        "project_id": str(invitation.project_id),
        "project_name": project_name,
        "email": invitation.email,
        "role": invitation.role,
        "claim_membership_id": str(invitation.claim_membership_id) if invitation.claim_membership_id else None,
        "status": invitation_status(invitation),
        "expires_at": invitation.expires_at.isoformat(),
        "created_at": invitation.created_at.isoformat(),
    }


async def deliver_invitation(invitation: ProjectInvitation, project_name: str, raw_token: str) -> None:
    url = f"{settings.frontend_origin.rstrip('/')}/invitation#token={raw_token}"
    subject = f"You’re invited to {project_name} in Costruct"
    text = (
        f"You have been invited to join {project_name} as {invitation.role}.\n\n"
        f"Review and accept the invitation here:\n\n{url}\n\nThis invitation expires in seven days."
    )
    try:
        await send_account_email(invitation.email, subject, text)
    except Exception:
        logger.exception("Invitation email delivery failed: invitation_id=%s", invitation.id)


async def invitation_from_token(
    session: AsyncSession,
    raw_token: str,
    *,
    lock: bool = False,
) -> tuple[ProjectInvitation, Project]:
    statement = select(ProjectInvitation).where(
        ProjectInvitation.token_hash == token_digest(raw_token),
    )
    invitation = await session.scalar(statement.with_for_update() if lock else statement)
    if not invitation or invitation_status(invitation) != "pending":
        raise HTTPException(status_code=400, detail="This invitation is invalid or has expired")
    project = await session.scalar(select(Project).where(
        Project.id == invitation.project_id,
        Project.deleted_at.is_(None),
    ))
    if not project:
        raise HTTPException(status_code=400, detail="This invitation is invalid or has expired")
    return invitation, project


@router.post("/projects/{project_id}/invitations", status_code=201)
async def create_invitation(
    project_id: UUID,
    payload: ProjectInvitationCreate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_roster_access(session, project_id, user, manage=True)
    project, _organization = await lock_project_collaboration_boundary(session, project_id)
    email = payload.email.lower()
    member = await session.scalar(select(User).where(User.email == email))
    if member and (
        member.id == project.owner_id
        or await session.scalar(select(ProjectMembership.id).where(
            ProjectMembership.project_id == project_id,
            ProjectMembership.user_id == member.id,
        ))
    ):
        raise HTTPException(status_code=409, detail={"code": "membership_exists"})
    await enforce_project_member_capacity(
        session,
        project,
        email,
        payload.role,
        prospective_user_id=member.id if member else None,
    )

    now = datetime.now(timezone.utc)
    await session.execute(
        update(ProjectInvitation)
        .where(
            ProjectInvitation.project_id == project_id,
            ProjectInvitation.email == email,
            ProjectInvitation.accepted_at.is_(None),
            ProjectInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    raw, digest = create_single_use_token("invite")
    invitation = ProjectInvitation(
        project_id=project_id,
        invited_by_id=user.id,
        email=email,
        role=payload.role,
        token_hash=digest,
        expires_at=now + timedelta(days=7),
    )
    session.add(invitation)
    await session.flush()
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="membership.invited", entity_type="project_invitation", entity_id=invitation.id,
        data={"email": email, "role": payload.role},
    )
    await session.commit()
    await session.refresh(invitation)
    background_tasks.add_task(deliver_invitation, invitation, project.name, raw)
    return invitation_view(invitation, project.name)


@router.post("/projects/{project_id}/memberships/{membership_id}/claim-invitation", status_code=201)
async def create_pending_user_claim_invitation(
    project_id: UUID,
    membership_id: UUID,
    payload: PendingProjectUserClaim,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_project_roster_access(session, project_id, user, manage=True)
    project, _organization = await lock_project_collaboration_boundary(session, project_id)
    membership = await session.scalar(select(ProjectMembership).where(
        ProjectMembership.id == membership_id,
        ProjectMembership.project_id == project_id,
    ).with_for_update())
    placeholder = await session.get(User, membership.user_id) if membership else None
    if not membership or not placeholder or not is_pending_project_user(placeholder):
        raise HTTPException(status_code=422, detail={"code": "project_user_not_pending"})

    email = payload.email.lower()
    target = await session.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    if target and await session.scalar(select(ProjectMembership.id).where(
        ProjectMembership.project_id == project_id,
        ProjectMembership.user_id == target.id,
    )):
        raise HTTPException(status_code=409, detail={"code": "membership_exists"})
    if payload.role != membership.role:
        await enforce_project_member_capacity(
            session,
            project,
            email,
            payload.role,
            prospective_user_id=target.id if target else None,
        )

    now = datetime.now(timezone.utc)
    await session.execute(
        update(ProjectInvitation)
        .where(
            ProjectInvitation.project_id == project_id,
            ProjectInvitation.accepted_at.is_(None),
            ProjectInvitation.revoked_at.is_(None),
            (
                (ProjectInvitation.email == email)
                | (ProjectInvitation.claim_membership_id == membership.id)
            ),
        )
        .values(revoked_at=now)
    )
    raw, digest = create_single_use_token("invite")
    invitation = ProjectInvitation(
        project_id=project_id,
        claim_membership_id=membership.id,
        invited_by_id=user.id,
        email=email,
        role=payload.role,
        token_hash=digest,
        expires_at=now + timedelta(days=7),
    )
    session.add(invitation)
    await session.flush()
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="membership.placeholder_claim_invited",
        entity_type="project_invitation",
        entity_id=invitation.id,
        data={"membership_id": str(membership.id), "email": email, "role": payload.role},
    )
    await session.commit()
    await session.refresh(invitation)
    background_tasks.add_task(deliver_invitation, invitation, project.name, raw)
    return invitation_view(invitation, project.name)


@router.get("/projects/{project_id}/invitations")
async def list_invitations(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await require_project_roster_access(session, project_id, user, manage=True)
    project = await session.get(Project, project_id)
    if not project or project.deleted_at:
        raise HTTPException(status_code=404, detail="Project not found")
    invitations = list(await session.scalars(
        select(ProjectInvitation)
        .where(ProjectInvitation.project_id == project_id)
        .order_by(ProjectInvitation.created_at.desc())
        .limit(100)
    ))
    return [invitation_view(invitation, project.name) for invitation in invitations]


@router.delete("/projects/{project_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    project_id: UUID,
    invitation_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    await require_project_roster_access(session, project_id, user, manage=True)
    invitation = await session.scalar(select(ProjectInvitation).where(
        ProjectInvitation.id == invitation_id,
        ProjectInvitation.project_id == project_id,
    ))
    if not invitation or invitation_status(invitation) != "pending":
        raise HTTPException(status_code=404, detail="Pending invitation not found")
    invitation.revoked_at = datetime.now(timezone.utc)
    record_project_event(
        session, project_id=project_id, actor_id=user.id,
        event_type="membership.invitation_revoked", entity_type="project_invitation", entity_id=invitation.id,
        data={"email": invitation.email},
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/preview")
async def preview_invitation(
    payload: AccountTokenRequest,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    invitation, project = await invitation_from_token(session, payload.token)
    return invitation_view(invitation, project.name)


@router.post("/invitations/accept")
async def accept_invitation(
    payload: AccountTokenRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    candidate, candidate_project = await invitation_from_token(session, payload.token)
    if user.email.lower() != candidate.email:
        raise HTTPException(status_code=403, detail="Sign in with the email address that received this invitation")
    project, _organization = await lock_project_collaboration_boundary(session, candidate_project.id)
    invitation, _locked_project = await invitation_from_token(session, payload.token, lock=True)
    # Serialise acceptance attempts for the same account, including different
    # replacement links, before checking the unique project membership.
    await session.execute(select(User.id).where(User.id == user.id).with_for_update())
    if project.owner_id == user.id:
        raise HTTPException(status_code=409, detail="You already own this project")
    existing = await session.scalar(select(ProjectMembership).where(
        ProjectMembership.project_id == project.id,
        ProjectMembership.user_id == user.id,
    ))
    if existing:
        raise HTTPException(status_code=409, detail="You are already a project member")
    if not invitation.claim_membership_id or invitation.role != "viewer":
        await enforce_project_member_capacity(
            session,
            project,
            user.email,
            invitation.role,
            prospective_user_id=user.id,
        )
    if invitation.claim_membership_id:
        membership = await session.scalar(select(ProjectMembership).where(
            ProjectMembership.id == invitation.claim_membership_id,
            ProjectMembership.project_id == project.id,
        ).with_for_update())
        placeholder = await session.get(User, membership.user_id) if membership else None
        if not membership or not placeholder or not is_pending_project_user(placeholder):
            raise HTTPException(status_code=400, detail="This invitation is invalid or has expired")
        placeholder_id = placeholder.id
        task_ids = select(Task.id).where(Task.project_id == project.id)
        assignments = list(await session.scalars(select(TaskAssignment).where(
            TaskAssignment.task_id.in_(task_ids),
            TaskAssignment.user_id == placeholder_id,
        )))
        for assignment in assignments:
            assignment.user_id = user.id
            assignment.subject_key = f"user:{user.id}"
            assignment.subject_label = user.display_name
        nodes = list(await session.scalars(
            select(CanvasNode)
            .join(Board, Board.id == CanvasNode.board_id)
            .where(Board.project_id == project.id, Board.deleted_at.is_(None), CanvasNode.deleted_at.is_(None))
        ))
        reference_nodes = [
            node for node in nodes
            if isinstance(node.payload, dict)
            and str(node.payload.get("projectUserId") or "") == str(placeholder_id)
        ]
        for node in reference_nodes:
            node.payload = {
                **node.payload,
                "projectUserId": str(user.id),
                "projectUserEmail": user.email,
                "projectUserNeedsEmail": False,
                "projectUserRole": invitation.role,
            }
            node.revision += 1
        board_ids = {node.board_id for node in reference_nodes}
        if board_ids:
            await session.execute(update(Board).where(Board.id.in_(board_ids)).values(revision=Board.revision + 1))
        membership.user_id = user.id
        membership.role = invitation.role
        await session.delete(placeholder)
    else:
        membership = ProjectMembership(project_id=project.id, user_id=user.id, role=invitation.role)
        session.add(membership)
    invitation.accepted_at = datetime.now(timezone.utc)
    await session.execute(
        update(ProjectInvitation)
        .where(
            ProjectInvitation.project_id == project.id,
            ProjectInvitation.email == invitation.email,
            ProjectInvitation.id != invitation.id,
            ProjectInvitation.accepted_at.is_(None),
            ProjectInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=invitation.accepted_at)
    )
    await session.flush()
    record_project_event(
        session, project_id=project.id, actor_id=user.id,
        event_type="membership.invitation_accepted", entity_type="project_membership", entity_id=membership.id,
        data={"invitation_id": str(invitation.id), "role": invitation.role},
    )
    sequence = await next_project_sequence(session, project.id)
    await session.commit()
    await connections.broadcast(project.id, {
        "type": "project.membership.changed", "projectId": str(project.id),
        "projectSequence": sequence, "actorId": str(user.id), "entityId": str(membership.id),
    })
    return {
        "project_id": str(project.id), "project_name": project.name,
        "membership_id": str(membership.id), "role": membership.role,
    }
