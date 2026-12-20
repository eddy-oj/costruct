from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .canvas_placement import CanvasPlacementPolicy
from .mcp_content import apply_content_mutation
from .models import (
    AgentRun,
    Board,
    BpmnDefinition,
    CanvasNode,
    IdempotencyRecord,
    ProjectChangeOperation,
    ProjectChangeProposal,
)


LEGACY_DOMAIN_BY_OPERATION = {
    "create_bpmn_process": "bpmn",
    "create_board": "generic_canvas",
    "create_model_object": "generic_canvas",
    "place_model_object": "generic_canvas",
    "create_canvas_node": "generic_canvas",
    "connect_nodes": "generic_canvas",
}


@dataclass(frozen=True)
class NormalizedChangeOperation:
    domain: str
    operation: str
    summary: str
    payload: dict[str, Any]

    def digest_value(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "operation": self.operation,
            "summary": self.summary,
            "payload": self.payload,
        }


@dataclass(frozen=True)
class NormalizedChangeSet:
    summary: str
    idempotency_key: str
    operations: tuple[NormalizedChangeOperation, ...]
    validation_reports: tuple[dict[str, Any], ...]
    review_sections: tuple[dict[str, Any], ...]
    diagnostics: dict[str, Any]
    legacy: bool = False

    @property
    def domains(self) -> list[str]:
        return list(dict.fromkeys(operation.domain for operation in self.operations))

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(
            {
                "summary": self.summary,
                "operations": [item.digest_value() for item in self.operations],
            },
            sort_keys=True,
            default=str,
        ).encode()).hexdigest()


def normalize_worker_change_set(payload: Any) -> NormalizedChangeSet | None:
    if payload.change_set is not None:
        value = payload.change_set
        return NormalizedChangeSet(
            summary=value.summary.strip(),
            idempotency_key=value.idempotency_key.strip(),
            operations=tuple(NormalizedChangeOperation(
                domain=item.domain,
                operation=item.operation,
                summary=item.summary.strip(),
                payload=dict(item.payload),
            ) for item in value.operations),
            validation_reports=tuple(dict(item) for item in value.validation_reports),
            review_sections=tuple(dict(item) for item in value.review_sections),
            diagnostics=dict(value.diagnostics),
        )
    if payload.proposal is None:
        return None
    value = payload.proposal
    domain = LEGACY_DOMAIN_BY_OPERATION.get(value.operation)
    if domain is None:
        raise ValueError("Unsupported legacy proposal operation")
    return NormalizedChangeSet(
        summary=value.summary.strip(),
        idempotency_key=value.idempotency_key.strip(),
        operations=(NormalizedChangeOperation(
            domain=domain,
            operation=value.operation,
            summary=value.summary.strip(),
            payload=dict(value.payload),
        ),),
        validation_reports=(),
        review_sections=(),
        diagnostics={},
        legacy=True,
    )


async def create_worker_change_proposal(
    session: AsyncSession,
    run: AgentRun,
    change_set: NormalizedChangeSet,
    *,
    decision_by_id: UUID,
    decision_comment: str,
    goal_id: UUID | None = None,
    goal_step: int | None = None,
    decided_at: datetime | None = None,
) -> ProjectChangeProposal:
    primary_operation = (
        change_set.operations[0].operation
        if change_set.legacy and len(change_set.operations) == 1
        else "change_set"
    )
    proposal_payload = (
        dict(change_set.operations[0].payload)
        if change_set.legacy and len(change_set.operations) == 1
        else {
            "operations": [item.digest_value() for item in change_set.operations],
            "review_sections": list(change_set.review_sections),
            "diagnostics": change_set.diagnostics,
        }
    )
    proposal = ProjectChangeProposal(
        project_id=run.project_id,
        created_by_id=run.created_by_id,
        agent_run_id=run.id,
        goal_id=goal_id,
        goal_step=goal_step,
        operation=primary_operation,
        summary=change_set.summary[:300],
        payload=proposal_payload,
        idempotency_key=change_set.idempotency_key,
        request_digest=change_set.digest(),
        status="applying",
        decision_by_id=decision_by_id,
        decision_comment=decision_comment,
        decided_at=decided_at or datetime.now(timezone.utc),
        domains=change_set.domains,
        validation_reports=list(change_set.validation_reports),
    )
    session.add(proposal)
    await session.flush()
    session.add_all([
        ProjectChangeOperation(
            proposal_id=proposal.id,
            sequence=index,
            domain=item.domain,
            operation=item.operation,
            summary=item.summary[:300],
            payload=item.payload,
            status="pending",
        )
        for index, item in enumerate(change_set.operations)
    ])
    await session.flush()
    return proposal


async def _apply_domain_operation(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    domain: str,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    if operation == "create_bpmn_process":
        if domain != "bpmn":
            raise ValueError("create_bpmn_process is not allowed outside the BPMN domain")
        from .bpmn import apply_legacy_create_bpmn_process_adapter

        return await apply_legacy_create_bpmn_process_adapter(
            session,
            project_id=project_id,
            user_id=user_id,
            payload=payload,
            placement_policy=placement_policy,
        )
    if operation in LEGACY_DOMAIN_BY_OPERATION:
        expected_domain = LEGACY_DOMAIN_BY_OPERATION[operation]
        if domain != expected_domain:
            raise ValueError(f"{operation} is not allowed for {domain}")
        return await apply_content_mutation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation=operation,
            payload=payload,
            placement_policy=placement_policy,
        )
    if domain == "bpmn":
        from .bpmn import apply_bpmn_operation

        return await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation=operation,
            payload=payload,
            placement_policy=placement_policy,
        )
    from .domain_specialists.registry import apply_specialist_operation

    return await apply_specialist_operation(
        session,
        project_id=project_id,
        user_id=user_id,
        operation=operation,
        payload=payload,
        placement_policy=placement_policy,
    )


async def apply_project_change_set_in_session(
    session: AsyncSession,
    proposal: ProjectChangeProposal,
    *,
    project_sequence: int,
) -> dict[str, Any]:
    """Apply every child operation under the caller's single transaction/savepoint."""
    operations = list(await session.scalars(
        select(ProjectChangeOperation)
        .where(ProjectChangeOperation.proposal_id == proposal.id)
        .order_by(ProjectChangeOperation.sequence)
        .with_for_update()
    ))
    if not operations:
        raise ValueError("The project change set has no operations")
    run = await session.get(AgentRun, proposal.agent_run_id) if proposal.agent_run_id else None
    checkpoint = run.checkpoint if run and isinstance(run.checkpoint, dict) else {}
    raw_target = checkpoint.get("board_target")
    board_target = raw_target if isinstance(raw_target, dict) else {}
    target_kind = str(board_target.get("kind") or "")
    target_board_id = str(board_target.get("board_id") or checkpoint.get("target_board_id") or "").strip()
    if target_kind in {"current_board", "existing_board"} and target_board_id:
        for item in operations:
            operation_board_id = str((item.payload or {}).get("board_id") or "").strip()
            if operation_board_id and operation_board_id != target_board_id:
                raise ValueError(
                    f"{item.operation} targets board {operation_board_id}, but the run resolved {target_board_id}"
                )
            if not operation_board_id:
                node_value = (item.payload or {}).get("chart_node_id") or (item.payload or {}).get("database_node_id")
                if node_value:
                    try:
                        node_id = UUID(str(node_value))
                    except ValueError:
                        raise ValueError(f"{item.operation} contains an invalid board-scoped node ID") from None
                    node_board_id = await session.scalar(select(CanvasNode.board_id).where(
                        CanvasNode.id == node_id,
                        CanvasNode.deleted_at.is_(None),
                    ))
                    if str(node_board_id or "") != target_board_id:
                        raise ValueError(
                            f"{item.operation} targets content outside the resolved board {target_board_id}"
                        )
    if target_kind == "new_board":
        creates_target = any(
            item.operation == "create_board" and (item.payload or {}).get("_result_ref") == "new_board"
            for item in operations
        )
        if not creates_target:
            raise ValueError("A new-board change set must create its symbolic destination atomically")
    key = f"approved-{proposal.id}"
    digest_value = [
        {
            "domain": item.domain,
            "operation": item.operation,
            "summary": item.summary,
            "payload": item.payload,
        }
        for item in operations
    ]
    digest = hashlib.sha256(json.dumps(digest_value, sort_keys=True, default=str).encode()).hexdigest()
    operation_type = f"agent-change-set:{proposal.id}"
    existing = await session.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == proposal.created_by_id,
        IdempotencyRecord.request_id == key,
        IdempotencyRecord.operation_type == operation_type,
    ))
    if existing:
        if existing.result.get("requestDigest") != digest:
            raise ValueError("Change-set idempotency evidence does not match its operations")
        return dict(existing.result["response"])

    applied: list[dict[str, Any]] = []
    resolved_references: dict[str, str] = {}
    placement_policy = (
        CanvasPlacementPolicy.AVOID_OVERLAP
        if proposal.agent_run_id is not None
        else CanvasPlacementPolicy.EXACT
    )
    for item in operations:
        payload = dict(item.payload)
        result_ref = str(payload.pop("_result_ref", "") or "").strip()
        for key, value in list(payload.items()):
            if isinstance(value, str) and value.startswith("$board:"):
                reference = value.removeprefix("$board:")
                resolved = resolved_references.get(reference)
                if not resolved:
                    raise ValueError(f'Board reference "{reference}" was used before it was created')
                payload[key] = resolved
        result = await _apply_domain_operation(
            session,
            project_id=proposal.project_id,
            user_id=proposal.created_by_id,
            domain=item.domain,
            operation=item.operation,
            payload=payload,
            placement_policy=placement_policy,
        )
        if result_ref:
            board_result = result.get("board") if isinstance(result, dict) else None
            resolved_board_id = str(board_result.get("id") or "") if isinstance(board_result, dict) else ""
            if not resolved_board_id:
                raise ValueError(f'Operation {item.operation} did not produce board reference "{result_ref}"')
            resolved_references[result_ref] = resolved_board_id
        item.status = "applied"
        item.result = result
        applied.append({
            "sequence": item.sequence,
            "domain": item.domain,
            "operation": item.operation,
            "summary": item.summary,
            "result": result,
        })
    response = {
        "operations": applied,
        "projectSequence": project_sequence,
        "resolvedReferences": resolved_references,
    }
    session.add(IdempotencyRecord(
        user_id=proposal.created_by_id,
        request_id=key,
        operation_type=operation_type,
        result={"requestDigest": digest, "response": response},
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    ))
    await session.flush()
    return response


async def bind_bpmn_validation_to_version(
    session: AsyncSession,
    mutation: dict[str, Any],
    *,
    project_id: UUID,
    version_id: UUID,
) -> None:
    """Bind successful BPMN validation evidence to the atomic change-set version."""
    definitions = {}
    for item in mutation.get("operations") or []:
        if not isinstance(item, dict) or item.get("domain") != "bpmn":
            continue
        result = item.get("result")
        if not isinstance(result, dict) or not result.get("definition_id"):
            continue
        try:
            definition_id = UUID(str(result["definition_id"]))
        except (TypeError, ValueError):
            raise ValueError("The BPMN mutation returned an invalid canonical definition ID") from None
        definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.id == definition_id,
            BpmnDefinition.project_id == project_id,
        ).with_for_update())
        if definition is None:
            raise ValueError("The BPMN mutation did not persist its canonical definition")
        definition.validated_version_id = version_id
        definitions[definition.id] = definition
    await session.flush()
    from .bpmn.draft_service import seed_verified_draft_base
    for definition in definitions.values():
        await seed_verified_draft_base(session, definition=definition)


async def bind_restored_bpmn_definitions_to_version(
    session: AsyncSession,
    *,
    project_id: UUID,
    version_id: UUID,
) -> None:
    """Rebind only exact, uniquely projected restored BPMN authorities.

    The caller holds the Project serialization lock and has already created
    ``version_id`` in the same transaction. Boards are locked before
    Definitions/projection rows so restore follows the same deterministic
    Project -> Board -> Definition -> canvas order as normative authoring.
    """

    definition_previews = list(await session.scalars(
        select(BpmnDefinition)
        .where(BpmnDefinition.project_id == project_id)
        .order_by(BpmnDefinition.id)
    ))
    if not definition_previews:
        return
    model_object_ids = {
        definition.process_model_object_id for definition in definition_previews
    }
    projection_rows = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type == "bpmnContainer",
            CanvasNode.model_object_id.in_(model_object_ids),
        )
        .order_by(CanvasNode.board_id, CanvasNode.id)
    ))
    projection_by_model_object: dict[UUID, list[CanvasNode]] = {}
    for projection in projection_rows:
        if projection.model_object_id is not None:
            projection_by_model_object.setdefault(
                projection.model_object_id, []
            ).append(projection)
    board_ids = sorted(
        {projection.board_id for projection in projection_rows},
        key=str,
    )
    boards = list(await session.scalars(
        select(Board)
        .where(
            Board.id.in_(board_ids),
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        )
        .order_by(Board.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )) if board_ids else []
    board_by_id = {board.id: board for board in boards}
    definitions = list(await session.scalars(
        select(BpmnDefinition)
        .where(BpmnDefinition.project_id == project_id)
        .order_by(BpmnDefinition.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ))
    verified: list[tuple[BpmnDefinition, Board, object]] = []
    for definition in definitions:
        report = definition.validation_report if isinstance(definition.validation_report, dict) else {}
        post = report.get("post_validation") if isinstance(report.get("post_validation"), dict) else {}
        xml = report.get("xml_validation") if isinstance(report.get("xml_validation"), dict) else {}
        is_normative = isinstance(definition.semantic_document, dict) and isinstance(
            definition.semantic_document.get("normative_document"), dict
        )
        validation_ready = post.get("valid") is True and xml.get("valid") is True
        if is_normative and not validation_ready:
            raise ValueError(
                "A restored normative BPMN definition has no valid post/XML evidence"
            )
        if not validation_ready:
            definition.validated_version_id = None
            continue
        projections = projection_by_model_object.get(
            definition.process_model_object_id, []
        )
        if len(projections) != 1:
            raise ValueError(
                "A restored BPMN definition must have exactly one live process projection"
            )
        projection = projections[0]
        board = board_by_id.get(projection.board_id)
        if board is None:
            raise ValueError("A restored BPMN process projection has no live board")
        definition.validated_version_id = version_id
        verified.append((definition, board, projection))
    await session.flush()

    # Import locally to keep the generic change-set module independent during
    # application startup while sharing the exact normative verifier at runtime.
    from .bpmn.normative_authoring_service import (
        _verify_persisted_authority,
        _verify_validated_version_binding,
    )
    from .bpmn.service import _load_canvas_state

    for definition, board, projection in verified:
        if not (
            isinstance(definition.semantic_document, dict)
            and isinstance(
                definition.semantic_document.get("normative_document"), dict
            )
        ):
            continue
        canvas_state = await _load_canvas_state(
            session,
            board=board,
            process_id=projection.id,
            lock=True,
        )
        _verify_persisted_authority(board=board, state=canvas_state)
        await _verify_validated_version_binding(
            session,
            project_id=project_id,
            state=canvas_state,
        )


async def mark_change_set_failed(
    session: AsyncSession,
    proposal: ProjectChangeProposal,
    message: str,
) -> None:
    operations = list(await session.scalars(select(ProjectChangeOperation).where(
        ProjectChangeOperation.proposal_id == proposal.id,
    )))
    for item in operations:
        item.status = "failed"
        item.result = {"error": message}


async def proposal_operations_view(
    session: AsyncSession,
    proposal_id: UUID,
) -> list[dict[str, Any]]:
    operations = list(await session.scalars(
        select(ProjectChangeOperation)
        .where(ProjectChangeOperation.proposal_id == proposal_id)
        .order_by(ProjectChangeOperation.sequence)
    ))
    return [{
        "id": str(item.id),
        "sequence": item.sequence,
        "domain": item.domain,
        "operation": item.operation,
        "summary": item.summary,
        "status": item.status,
        "result": item.result,
    } for item in operations]
