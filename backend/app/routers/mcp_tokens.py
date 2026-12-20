from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..config import settings
from ..database import get_session
from ..dependencies import ROLE_LEVEL, get_current_user, require_project_role
from ..change_sets import bind_bpmn_validation_to_version, mark_change_set_failed
from ..mcp_proposals import apply_change_proposal_in_session, proposal_view
from ..mcp_policy import validate_capabilities
from ..models import AgentRun, AgentRunEvent, Project, ProjectChangeProposal, ProjectMCPToken, ProjectVersion, User
from ..events import next_project_sequence
from ..project_versions import (
    create_project_version,
    latest_project_version,
    reconstruct_version_state,
    serialize_project_state,
)
from ..schemas import ChangeProposalDecision, MCPTokenCreate, MCPTokenCreated, MCPTokenView
from ..security import token_digest
from ..websocket_manager import connections

router = APIRouter(prefix="/projects", tags=["mcp"])


@router.get("/{project_id}/mcp-tokens", response_model=list[MCPTokenView])
async def list_mcp_tokens(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[ProjectMCPToken]:
    await require_project_role(session, project_id, user)
    return list(await session.scalars(
        select(ProjectMCPToken).where(
            ProjectMCPToken.project_id == project_id,
            ProjectMCPToken.created_by_id == user.id,
        ).order_by(ProjectMCPToken.created_at.desc())
    ))


@router.post("/{project_id}/mcp-tokens", response_model=MCPTokenCreated, status_code=201)
async def create_mcp_token(
    project_id: UUID,
    payload: MCPTokenCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    role = await require_project_role(session, project_id, user)
    if payload.never_expires:
        if settings.environment != "development":
            raise HTTPException(status_code=403, detail="Non-expiring tokens are available only in development")
        if ROLE_LEVEL[role] < ROLE_LEVEL["administrator"]:
            raise HTTPException(status_code=403, detail="Administrator access is required for non-expiring tokens")
    if payload.access_level in {"propose", "write"} and ROLE_LEVEL[role] < ROLE_LEVEL["editor"]:
        raise HTTPException(status_code=403, detail="Editor access is required for a proposal token")
    if payload.access_level == "write" and ROLE_LEVEL[role] < ROLE_LEVEL["administrator"]:
        raise HTTPException(status_code=403, detail="Administrator access is required for direct-write tokens")
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Token name is required")

    try:
        capabilities = validate_capabilities(payload.access_level, payload.capabilities)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    raw_token = f"opmcp_{secrets.token_urlsafe(48)}"
    lifetime = (
        timedelta(hours=payload.expires_in_hours)
        if payload.expires_in_hours is not None
        else timedelta(days=payload.expires_in_days or 90)
    )
    expires_at = None if payload.never_expires else datetime.now(timezone.utc) + lifetime
    token = ProjectMCPToken(
        project_id=project_id,
        created_by_id=user.id,
        name=name,
        token_hash=token_digest(raw_token),
        access_level=payload.access_level,
        capabilities=capabilities,
        expires_at=expires_at,
    )
    session.add(token)
    await session.commit()
    await session.refresh(token)
    return {
        "id": token.id,
        "project_id": token.project_id,
        "created_by_id": token.created_by_id,
        "name": token.name,
        "access_level": token.access_level,
        "capabilities": token.capabilities,
        "is_active": token.is_active,
        "created_at": token.created_at,
        "expires_at": token.expires_at,
        "last_used_at": token.last_used_at,
        "raw_token": raw_token,
    }


@router.delete("/{project_id}/mcp-tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_mcp_token(
    project_id: UUID,
    token_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    await require_project_role(session, project_id, user)
    token = await session.get(ProjectMCPToken, token_id)
    if not token or token.project_id != project_id or token.created_by_id != user.id:
        raise HTTPException(status_code=404, detail="MCP token not found")
    token.is_active = False
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{project_id}/change-proposals")
async def list_project_change_proposals(
    project_id: UUID,
    proposal_status: str | None = None,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user, "editor")
    query = (
        select(ProjectChangeProposal, User)
        .join(User, User.id == ProjectChangeProposal.created_by_id)
        .where(ProjectChangeProposal.project_id == project_id)
        .order_by(ProjectChangeProposal.created_at.desc())
    )
    if proposal_status:
        query = query.where(ProjectChangeProposal.status == proposal_status)
    rows = (await session.execute(query.limit(100))).all()
    return [proposal_view(proposal, creator) for proposal, creator in rows]


@router.patch("/{project_id}/change-proposals/{proposal_id}")
async def decide_project_change_proposal(
    project_id: UUID,
    proposal_id: UUID,
    payload: ChangeProposalDecision,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "administrator")
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    proposal = await session.scalar(select(ProjectChangeProposal).where(
        ProjectChangeProposal.id == proposal_id,
        ProjectChangeProposal.project_id == project_id,
    ).with_for_update())
    if not proposal:
        raise HTTPException(status_code=404, detail="Change proposal not found")
    if proposal.status != "pending":
        raise HTTPException(status_code=409, detail={"code": "proposal_already_decided", "status": proposal.status})

    if proposal.agent_run_id and payload.decision == "approve":
        agent_run = await session.get(AgentRun, proposal.agent_run_id)
        base_version = await session.get(ProjectVersion, agent_run.base_version_id) if agent_run else None
        if not agent_run or not base_version:
            raise HTTPException(status_code=409, detail={"code": "agent_run_baseline_missing"})
        project = await session.get(Project, project_id)
        base_state = await reconstruct_version_state(session, base_version)
        current_state = await serialize_project_state(session, project)
        if current_state != base_state:
            raise HTTPException(status_code=409, detail={
                "code": "agent_run_base_version_conflict",
                "message": "The project changed after this agent run started. Reject and retry the run against a fresh baseline.",
                "base_version_id": str(base_version.id),
            })

    if payload.decision == "reject":
        proposal.status = "rejected"
        proposal.decision_by_id = user.id
        proposal.decision_comment = payload.comment.strip()
        proposal.decided_at = datetime.now(timezone.utc)
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user.id,
            event_type="change_proposal.rejected",
            entity_type="change_proposal",
            entity_id=proposal.id,
            source="mcp",
            data={"operation": proposal.operation, "comment": proposal.decision_comment},
        )
        if proposal.agent_run_id:
            agent_run = await session.get(AgentRun, proposal.agent_run_id)
            if agent_run:
                agent_run.status = "rejected"
                agent_run.finished_at = proposal.decided_at
                session.add(AgentRunEvent(
                    run_id=agent_run.id, project_id=project_id, actor_id=user.id,
                    event_type="agent_run.rejected", message=proposal.decision_comment,
                    data={"proposal_id": str(proposal.id)},
                ))
        await session.commit()
        await session.refresh(proposal)
        return proposal_view(proposal)

    proposal.status = "applying"
    proposal.decision_by_id = user.id
    proposal.decision_comment = payload.comment.strip()
    proposal.decided_at = datetime.now(timezone.utc)
    try:
        # Proposal state, content, idempotency evidence, and immutable version
        # evidence commit together. A version-candidate proposal is the one
        # metadata-only exception to the normal before/after wrapper: the
        # requested candidate is itself the immutable applied evidence, and
        # creating extra identical versions would misrepresent the review unit.
        async with session.begin_nested():
            if proposal.operation in {"create_project_version_candidate", "relocate_canonical_bpmn"}:
                before = await latest_project_version(session, project_id)
                project_sequence = await next_project_sequence(session, project_id)
                result = await apply_change_proposal_in_session(
                    session,
                    proposal,
                    project_sequence=project_sequence,
                )
                version_key = (
                    "versionId"
                    if proposal.operation == "create_project_version_candidate"
                    else "projectVersionId"
                )
                after = await session.get(ProjectVersion, UUID(result[version_key]))
                if after is None or after.project_id != project_id:
                    raise ValueError("Applied immutable project-version evidence is missing")
            else:
                before = await create_project_version(
                    session, project_id, user, f"Before proposal: {proposal.summary}", commit=False,
                )
                project_sequence = await next_project_sequence(session, project_id)
                result = await apply_change_proposal_in_session(
                    session,
                    proposal,
                    project_sequence=project_sequence,
                )
                after = await create_project_version(
                    session, project_id, user, f"Applied proposal: {proposal.summary}", commit=False,
                )
                if proposal.operation in {"create_bpmn_process", "import_canonical_bpmn"}:
                    bpmn_result = result
                    if proposal.operation == "import_canonical_bpmn":
                        bpmn_result = {"definition_id": result.get("definitionId")}
                    await bind_bpmn_validation_to_version(
                        session,
                        {"operations": [{"domain": "bpmn", "result": bpmn_result}]},
                        project_id=project_id,
                        version_id=after.id,
                    )
    except (HTTPException, TypeError, ValueError) as error:
        detail = error.detail if isinstance(error, HTTPException) else str(error)
        message = str(detail)
        proposal.status = "failed"
        proposal.result = {"error": message}
        await mark_change_set_failed(session, proposal, message)
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user.id,
            event_type="change_proposal.failed",
            entity_type="change_proposal",
            entity_id=proposal.id,
            source="mcp",
            data={"operation": proposal.operation, "error": message},
        )
        if proposal.agent_run_id:
            agent_run = await session.get(AgentRun, proposal.agent_run_id)
            if agent_run:
                agent_run.status = "failed"
                agent_run.error = message
                agent_run.finished_at = datetime.now(timezone.utc)
                session.add(AgentRunEvent(
                    run_id=agent_run.id, project_id=project_id, actor_id=user.id,
                    event_type="agent_run.failed", message=message, data={"proposal_id": str(proposal.id)},
                ))
        await session.commit()
        raise HTTPException(status_code=422, detail={"code": "proposal_apply_failed", "message": message}) from error

    proposal.status = "applied"
    before_version_id = str(before.id) if before is not None else None
    proposal.result = {
        "mutation": result,
        "before_version_id": before_version_id,
        "applied_version_id": str(after.id),
    }
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="change_proposal.applied",
        entity_type="change_proposal",
        entity_id=proposal.id,
        source="mcp",
        data={
            "operation": proposal.operation,
            "created_by_id": str(proposal.created_by_id),
            "before_version_id": before_version_id,
            "applied_version_id": str(after.id),
        },
    )
    if proposal.agent_run_id:
        agent_run = await session.get(AgentRun, proposal.agent_run_id)
        if agent_run:
            agent_run.status = "completed"
            agent_run.finished_at = datetime.now(timezone.utc)
            agent_run.result = {
                **(agent_run.result or {}),
                "proposal_id": str(proposal.id),
                "applied_version_id": str(after.id),
            }
            session.add(AgentRunEvent(
                run_id=agent_run.id, project_id=project_id, actor_id=user.id,
                event_type="agent_run.completed", message="Proposal approved and applied",
                data={"proposal_id": str(proposal.id), "applied_version_id": str(after.id)},
            ))
    await session.commit()
    if proposal.operation in {
        "sync_managed_roadmap", "apply_managed_roadmap_patch",
        "sync_managed_architecture_board",
        "upsert_project_document", "import_canonical_bpmn", "relocate_canonical_bpmn",
        "create_project_version_candidate",
    }:
        event = {
            "type": "mcp.content.committed",
            "projectId": str(project_id),
            "projectSequence": result["projectSequence"],
            "actorId": str(proposal.created_by_id),
            "operation": proposal.operation,
        }
        if proposal.operation in {"sync_managed_roadmap", "apply_managed_roadmap_patch"}:
            event.update({
                "roadmapKey": result["roadmapKey"],
                "boardId": result["boardId"],
                "boardRevision": result["boardRevision"],
                "timelineId": result["timelineId"],
                "timelineRevision": result["timelineRevision"],
            })
        elif proposal.operation == "sync_managed_architecture_board":
            event.update({
                "architectureKey": result["architectureKey"],
                "boardId": result["boardId"],
                "boardRevision": result["boardRevision"],
                "ownershipNodeId": result["ownershipNodeId"],
                "documentId": result["documentId"],
                "specSha256": result["specSha256"],
                "projectVersionId": str(after.id),
            })
        elif proposal.operation == "upsert_project_document":
            event.update({
                "documentId": result["documentId"],
                "externalKey": result["externalKey"],
                "contentSha256": result["contentSha256"],
            })
        elif proposal.operation == "create_project_version_candidate":
            event.update({
                "versionId": result["versionId"],
                "versionSequence": result["versionSequence"],
                "checksum": result["checksum"],
                "releaseStatus": result["releaseStatus"],
                "reviewStatus": result["reviewStatus"],
            })
        elif proposal.operation == "relocate_canonical_bpmn":
            event.update({
                "planSha256": result["planSha256"],
                "projectVersionId": result["projectVersionId"],
                "boardRevisions": result["boardRevisions"],
            })
        else:
            event.update({
                "externalKey": result["externalKey"],
                "boardId": result["boardId"],
                "boardRevision": result["boardRevision"],
                "processId": result["processId"],
                "definitionId": result["definitionId"],
                "projectVersionId": str(after.id),
                "semanticSha256": result["semanticSha256"],
                "diagramSha256": result["diagramSha256"],
                "governanceControlCount": result.get("governanceControlCount", 0),
                "governanceParameterReleaseIds": [
                    item["parameterReleaseId"]
                    for item in result.get("governanceControls", [])
                ],
            })
        await connections.broadcast(project_id, event)
    await session.refresh(after)
    await session.refresh(proposal)
    return proposal_view(proposal)
