from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .database import SessionLocal
from .mcp_architecture import apply_managed_architecture_board_in_session
from .mcp_bpmn import (
    apply_canonical_bpmn_import_in_session,
    apply_canonical_bpmn_relocation_in_session,
    bpmn_import_proposal_payload_view,
)
from .domain_specialists import apply_specialist_operation
from .mcp_content import (
    apply_content_mutation,
    connect_model_object_placements,
    connect_nodes,
    create_board,
    create_canvas_node,
    create_semantic_object,
    place_semantic_object,
    promote_canvas_node_to_model_object,
    update_semantic_object,
)
from .mcp_documents import apply_project_document_in_session
from .mcp_folders import (
    apply_board_folder_change_in_session,
    apply_item_folder_change_in_session,
)
from .mcp_roadmap_patches import apply_managed_roadmap_patch_in_session
from .mcp_roadmaps import apply_managed_roadmap_in_session
from .mcp_versions import apply_project_version_candidate_in_session
from .models import (
    IdempotencyRecord,
    Project,
    ProjectChangeOperation,
    ProjectChangeProposal,
    User,
)

PROPOSABLE_OPERATIONS = {
    "create_board",
    "create_model_object",
    "update_model_object",
    "place_model_object",
    "create_canvas_annotation",
    "create_canvas_node",
    "connect_nodes",
    "connect_model_objects",
    "promote_canvas_node_to_model_object",
    "create_bpmn_process",
    "import_canonical_bpmn",
    "relocate_canonical_bpmn",
    "sync_managed_roadmap",
    "apply_managed_roadmap_patch",
    "sync_managed_architecture_board",
    "upsert_project_document",
    "create_project_version_candidate",
    "create_dbml_database",
    "apply_dbml_schema_patch",
    "organize_board_folders",
    "organize_item_folders",
}


def proposal_view(proposal: ProjectChangeProposal, creator: User | None = None) -> dict[str, Any]:
    if proposal.operation == "change_set" and isinstance(proposal.payload, dict):
        raw_operations = proposal.payload.get("operations")
        operations = [{
            "sequence": index,
            "domain": str(item.get("domain") or ""),
            "operation": str(item.get("operation") or ""),
            "summary": str(item.get("summary") or ""),
            "status": proposal.status,
        } for index, item in enumerate(raw_operations or []) if isinstance(item, dict)]
    else:
        operations = [{
            "sequence": 0,
            "domain": (proposal.domains or [""])[0],
            "operation": proposal.operation,
            "summary": proposal.summary,
            "status": proposal.status,
        }]
    payload = (
        bpmn_import_proposal_payload_view(proposal.payload)
        if proposal.operation == "import_canonical_bpmn" and isinstance(proposal.payload, dict)
        else proposal.payload
    )
    return {
        "id": str(proposal.id),
        "project_id": str(proposal.project_id),
        "created_by": ({
            "id": str(creator.id),
            "display_name": creator.display_name,
            "email": creator.email,
        } if creator else {"id": str(proposal.created_by_id)}),
        "mcp_token_id": str(proposal.mcp_token_id) if proposal.mcp_token_id else None,
        "agent_run_id": str(proposal.agent_run_id) if proposal.agent_run_id else None,
        "goal_id": str(proposal.goal_id) if proposal.goal_id else None,
        "goal_step": proposal.goal_step,
        "operation": proposal.operation,
        "summary": proposal.summary,
        "payload": payload,
        "status": proposal.status,
        "decision_by_id": str(proposal.decision_by_id) if proposal.decision_by_id else None,
        "decision_comment": proposal.decision_comment,
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "result": proposal.result,
        "domains": proposal.domains or [],
        "validation_reports": proposal.validation_reports or [],
        "operations": operations,
        "created_at": proposal.created_at.isoformat(),
        "updated_at": proposal.updated_at.isoformat(),
    }


async def create_change_proposal(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    operation: str,
    summary: str,
    payload: dict[str, Any],
    idempotency_key: str,
    validation_reports: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if operation not in PROPOSABLE_OPERATIONS:
        raise ValueError("Unsupported proposal operation")
    key = idempotency_key.strip()
    if not key or len(key) > 100:
        raise ValueError("idempotency_key is required and must be at most 100 characters")
    clean_summary = summary.strip()
    if not clean_summary:
        raise ValueError("Proposal summary is required")
    digest = hashlib.sha256(json.dumps({"operation": operation, "payload": payload}, sort_keys=True, default=str).encode()).hexdigest()
    async with SessionLocal() as session:
        project_exists = await session.scalar(
            select(Project.id)
            .where(Project.id == project_id, Project.deleted_at.is_(None))
            .with_for_update()
        )
        if project_exists is None:
            raise ValueError("Project not found")
        existing = await session.scalar(select(ProjectChangeProposal).where(
            ProjectChangeProposal.mcp_token_id == token_id,
            ProjectChangeProposal.idempotency_key == key,
        ))
        if existing:
            if existing.request_digest != digest:
                raise ValueError("idempotency_key was already used with different input")
            return {"proposal": proposal_view(existing), "requiresApproval": True}
        proposal = ProjectChangeProposal(
            project_id=project_id,
            created_by_id=user_id,
            mcp_token_id=token_id,
            operation=operation,
            summary=clean_summary[:300],
            payload=payload,
            idempotency_key=key,
            request_digest=digest,
            status="pending",
            validation_reports=validation_reports or [],
        )
        session.add(proposal)
        await session.flush()
        domain = (
            "bpmn" if operation in {"create_bpmn_process", "import_canonical_bpmn", "relocate_canonical_bpmn"}
            else "roadmaps" if operation in {"sync_managed_roadmap", "apply_managed_roadmap_patch"}
            else "architecture" if operation == "sync_managed_architecture_board"
            else "documentation" if operation == "upsert_project_document"
            else "governance" if operation == "create_project_version_candidate"
            else "dbml" if operation in {"create_dbml_database", "apply_dbml_schema_patch"}
            else "folders" if operation in {"organize_board_folders", "organize_item_folders"}
            else "generic_canvas"
        )
        session.add(ProjectChangeOperation(
            proposal_id=proposal.id,
            sequence=0,
            domain=domain,
            operation=operation,
            summary=clean_summary[:300],
            payload=payload,
            status="pending",
        ))
        proposal.domains = [domain]
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user_id,
            event_type="change_proposal.created",
            entity_type="change_proposal",
            entity_id=proposal.id,
            source="mcp",
            request_id=key,
            data={"operation": operation, "summary": proposal.summary, "mcp_token_id": str(token_id)},
        )
        await session.commit()
        await session.refresh(proposal)
        return {"proposal": proposal_view(proposal), "requiresApproval": True}


async def list_change_proposals(project_id: UUID, *, status: str | None = None) -> list[dict[str, Any]]:
    async with SessionLocal() as session:
        query = (
            select(ProjectChangeProposal, User)
            .join(User, User.id == ProjectChangeProposal.created_by_id)
            .where(ProjectChangeProposal.project_id == project_id)
            .order_by(ProjectChangeProposal.created_at.desc())
        )
        if status:
            query = query.where(ProjectChangeProposal.status == status)
        rows = (await session.execute(query.limit(100))).all()
        return [proposal_view(proposal, creator) for proposal, creator in rows]


async def apply_change_proposal(proposal: ProjectChangeProposal) -> dict[str, Any]:
    common = (proposal.project_id, proposal.created_by_id, proposal.mcp_token_id or UUID(int=0))
    key = f"approved-{proposal.id}"
    payload = dict(proposal.payload)
    if proposal.operation == "create_board":
        return await create_board(*common, **payload, idempotency_key=key)
    if proposal.operation == "create_model_object":
        return await create_semantic_object(*common, **payload, idempotency_key=key)
    if proposal.operation == "update_model_object":
        return await update_semantic_object(*common, **payload, idempotency_key=key)
    if proposal.operation == "place_model_object":
        return await place_semantic_object(*common, **payload, idempotency_key=key)
    if proposal.operation in {"create_canvas_node", "create_canvas_annotation"}:
        return await create_canvas_node(*common, **payload, idempotency_key=key)
    if proposal.operation == "connect_nodes":
        return await connect_nodes(*common, **payload, idempotency_key=key)
    if proposal.operation == "connect_model_objects":
        return await connect_model_object_placements(*common, **payload, idempotency_key=key)
    if proposal.operation == "promote_canvas_node_to_model_object":
        return await promote_canvas_node_to_model_object(*common, **payload, idempotency_key=key)
    if proposal.operation == "create_bpmn_process":
        from .bpmn import apply_legacy_create_bpmn_process_adapter

        async with SessionLocal() as session:
            result = await apply_legacy_create_bpmn_process_adapter(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
            )
            await session.commit()
            return result
    if proposal.operation == "import_canonical_bpmn":
        async with SessionLocal() as session:
            result = await apply_canonical_bpmn_import_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
                create_managed_version=True,
            )
            await session.commit()
            return result
    if proposal.operation == "relocate_canonical_bpmn":
        async with SessionLocal() as session:
            result = await apply_canonical_bpmn_relocation_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
            )
            await session.commit()
            return result
    if proposal.operation == "sync_managed_roadmap":
        async with SessionLocal() as session:
            result = await apply_managed_roadmap_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
            )
            await session.commit()
            return result
    if proposal.operation == "apply_managed_roadmap_patch":
        async with SessionLocal() as session:
            result = await apply_managed_roadmap_patch_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
            )
            await session.commit()
            return result
    if proposal.operation == "sync_managed_architecture_board":
        async with SessionLocal() as session:
            result = await apply_managed_architecture_board_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
            )
            await session.commit()
            return result
    if proposal.operation == "upsert_project_document":
        async with SessionLocal() as session:
            result = await apply_project_document_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
            )
            await session.commit()
            return result
    if proposal.operation == "create_project_version_candidate":
        async with SessionLocal() as session:
            result = await apply_project_version_candidate_in_session(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
                request_id=key,
            )
            await session.commit()
            return result
    if proposal.operation in {"create_dbml_database", "apply_dbml_schema_patch"}:
        async with SessionLocal() as session:
            result = await apply_specialist_operation(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                operation=proposal.operation,
                payload=payload,
            )
            await session.commit()
            return result
    if proposal.operation in {"organize_board_folders", "organize_item_folders"}:
        apply_folder_change = (
            apply_board_folder_change_in_session
            if proposal.operation == "organize_board_folders"
            else apply_item_folder_change_in_session
        )
        async with SessionLocal() as session:
            result = await apply_folder_change(
                session,
                project_id=proposal.project_id,
                user_id=proposal.created_by_id,
                payload=payload,
            )
            await session.commit()
            return result
    raise ValueError("Unsupported proposal operation")


async def apply_change_proposal_in_session(
    session: AsyncSession,
    proposal: ProjectChangeProposal,
    *,
    project_sequence: int,
) -> dict[str, Any]:
    """Apply a proposal and its idempotency evidence in the caller's transaction."""
    token_id = proposal.mcp_token_id or UUID(int=0)
    key = f"approved-{proposal.id}"
    digest = hashlib.sha256(json.dumps(proposal.payload, sort_keys=True, default=str).encode()).hexdigest()
    operation_type = f"mcp:{token_id}:{proposal.operation}"
    existing = await session.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == proposal.created_by_id,
        IdempotencyRecord.request_id == key,
        IdempotencyRecord.operation_type == operation_type,
    ))
    if existing:
        if existing.result.get("requestDigest") != digest:
            raise ValueError("Goal proposal idempotency evidence does not match its payload")
        return dict(existing.result["response"])
    if proposal.operation == "create_bpmn_process":
        from .bpmn import apply_legacy_create_bpmn_process_adapter

        result = await apply_legacy_create_bpmn_process_adapter(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
        )
    elif proposal.operation == "import_canonical_bpmn":
        result = await apply_canonical_bpmn_import_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
            create_managed_version=False,
        )
    elif proposal.operation == "relocate_canonical_bpmn":
        result = await apply_canonical_bpmn_relocation_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
        )
    elif proposal.operation == "sync_managed_roadmap":
        result = await apply_managed_roadmap_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
        )
    elif proposal.operation == "apply_managed_roadmap_patch":
        result = await apply_managed_roadmap_patch_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
        )
    elif proposal.operation == "sync_managed_architecture_board":
        result = await apply_managed_architecture_board_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
        )
    elif proposal.operation == "upsert_project_document":
        result = await apply_project_document_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
        )
    elif proposal.operation == "create_project_version_candidate":
        result = await apply_project_version_candidate_in_session(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
            request_id=key,
        )
    elif proposal.operation in {"create_dbml_database", "apply_dbml_schema_patch"}:
        result = await apply_specialist_operation(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            operation=proposal.operation,
            payload=dict(proposal.payload),
        )
    elif proposal.operation in {"organize_board_folders", "organize_item_folders"}:
        apply_folder_change = (
            apply_board_folder_change_in_session
            if proposal.operation == "organize_board_folders"
            else apply_item_folder_change_in_session
        )
        result = await apply_folder_change(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            payload=dict(proposal.payload),
        )
    else:
        result = await apply_content_mutation(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            operation=proposal.operation,
            payload=dict(proposal.payload),
        )
    result["projectSequence"] = project_sequence
    child = await session.scalar(select(ProjectChangeOperation).where(
        ProjectChangeOperation.proposal_id == proposal.id,
        ProjectChangeOperation.sequence == 0,
    ))
    if child:
        child.status = "applied"
        child.result = result
    session.add(IdempotencyRecord(
        user_id=proposal.created_by_id,
        request_id=key,
        operation_type=operation_type,
        result={"requestDigest": digest, "response": result},
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    ))
    await session.flush()
    return result
