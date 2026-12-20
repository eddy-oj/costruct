"""Fast recoverable canvas saves and explicit validation of those drafts."""
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..bpmn.draft_journal import canonical_draft_json, base_claims, _valid_signature, draft_storage_available, verify_draft_edit, verify_draft_base
from ..bpmn.draft_service import prepare_draft_base, save_draft_operations, materialize_draft_base, RECOVERABLE_DRAFT_VALIDATION_CODES
from ..bpmn.normative_authoring_contract import (
    BpmnNormativeMutationRequestV1, MAX_NORMATIVE_PUBLIC_BATCH_BYTES,
)
from ..bpmn.public_errors import bounded_public_report, truncate_utf8
from ..bpmn.schemas import BpmnDomainError
from ..bpmn.draft_write_retry import run_draft_before_commit, draft_writer_queue
from ..bpmn.draft_restore_bundle import BpmnDraftOperationPayloadV1
from ..content_access import require_content_permission
from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..models import Board, BpmnDefinition, BpmnDraftBase, BpmnDraftEdit, CanvasNode, User
from .bpmn_io import _bounded_post_commit_broadcast, _detail, _domain_status, _require_canonical_bpmn_enabled

router = APIRouter(prefix="/projects", tags=["BPMN canvas drafts"])
_PREFIX = "/{project_id}/bpmn/definitions/{definition_id}/drafts"
_MAX_OPERATIONS = next(rule.max_length for rule in BpmnNormativeMutationRequestV1.model_fields["operations"].metadata
                       if getattr(rule, "max_length", None) is not None)


class DraftScope(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    board_id: UUID
    process_id: UUID


class DraftWrite(DraftScope):
    base_id: UUID
    client_request_id: str = Field(min_length=1, max_length=100)
    expected_board_revision: int = Field(ge=0)
    operations: list[BpmnDraftOperationPayloadV1] = Field(min_length=1, max_length=_MAX_OPERATIONS)


class DraftValidate(DraftScope):
    base_id: UUID
    expected_board_revision: int = Field(ge=0)


async def _body(request, model):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk) > MAX_NORMATIVE_PUBLIC_BATCH_BYTES:
            raise HTTPException(413, detail={"code": "bpmn_draft_request_too_large", "message": "Save this edit in smaller parts"})
        raw.extend(chunk)
    try:
        return model.model_validate_json(bytes(raw))
    except (ValidationError, ValueError, RecursionError) as error:
        # Do not reflect request contents or private data in validation errors.
        errors = [{"loc": [truncate_utf8(part, 64) if isinstance(part, str) else part for part in item["loc"][:8]], "type": item["type"],
                   "message": truncate_utf8(item["msg"], 256)}
                  for item in error.errors(include_url=False, include_context=False)[:16]] if isinstance(error, ValidationError) else []
        raise HTTPException(422, detail={"code": "bpmn_draft_request_invalid", "message": "The edit request has invalid fields", "errors": errors}) from None


def _failure(error):
    status = (503 if error.code in {"bpmn_draft_storage_unavailable", "bpmn_draft_write_busy"} else
              409 if error.code in {"bpmn_draft_authority_drift", "bpmn_draft_operation_unsupported", "bpmn_draft_not_pending",
                                     "bpmn_process_locked", "bpmn_element_locked", "bpmn_element_protected"} else _domain_status(error))
    return HTTPException(status, detail=_detail(error))


async def _get_base(session, project_id, definition_id, payload, user):
    await require_project_role(session, project_id, user, "editor")
    if not await draft_storage_available(session):
        raise BpmnDomainError("bpmn_draft_storage_unavailable", "Update draft recovery storage before using canvas drafts")
    base = await session.scalar(select(BpmnDraftBase).where(BpmnDraftBase.id == payload.base_id,
        BpmnDraftBase.project_id == project_id, BpmnDraftBase.definition_id == definition_id,
        BpmnDraftBase.board_id == payload.board_id, BpmnDraftBase.process_id == payload.process_id))
    if base is None:
        raise HTTPException(404, detail="Draft baseline not found for this process")
    return base


async def _status(session, *, project_id, definition_id, board_id, process_id, user):
    await require_project_role(session, project_id, user, "viewer")
    header = (await session.execute(select(BpmnDefinition.revision, BpmnDefinition.process_model_object_id, Board.revision.label("board_revision"))
        .join(CanvasNode, CanvasNode.model_object_id == BpmnDefinition.process_model_object_id)
        .join(Board, Board.id == CanvasNode.board_id).where(BpmnDefinition.id == definition_id,
            BpmnDefinition.project_id == project_id, Board.project_id == project_id, Board.id == board_id,
            Board.deleted_at.is_(None), CanvasNode.id == process_id, CanvasNode.node_type == "bpmnContainer",
            CanvasNode.deleted_at.is_(None)))).one_or_none()
    if header is None:
        raise HTTPException(404, detail="BPMN process not found in this board")
    await require_content_permission(session, project_id, user, "board", board_id, "view")
    await require_content_permission(session, project_id, user, "model_object", header.process_model_object_id, "view")
    available = await draft_storage_available(session)
    latest = await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.project_id == project_id,
        BpmnDraftEdit.definition_id == definition_id).order_by(BpmnDraftEdit.board_revision.desc()).limit(1)
        .execution_options(populate_existing=True)) if available else None
    if latest is not None:
        verify_draft_edit(latest)
        if latest.board_id != board_id or latest.process_id != process_id:
            raise BpmnDomainError("bpmn_definition_projection_ambiguous", "This definition has a different saved process projection")
    pending = bool(latest is not None and latest.pending)
    base = await session.scalar(select(BpmnDraftBase).where(BpmnDraftBase.project_id == project_id,
        BpmnDraftBase.definition_id == definition_id, BpmnDraftBase.board_id == board_id,
        BpmnDraftBase.process_id == process_id,
        *([BpmnDraftBase.id == latest.base_id] if pending else []))
        .order_by(BpmnDraftBase.created_at.desc(), BpmnDraftBase.id).limit(1)) if available else None
    if pending and base is None:
        raise BpmnDomainError("bpmn_draft_authority_drift", "The saved draft has lost its recovery baseline")
    if base is not None and not _valid_signature("base", base_claims(base), base.signature):
        raise BpmnDomainError("bpmn_draft_authority_drift", "The draft baseline has invalid recovery evidence")
    prepared = base is not None and base.definition_revision == header.revision
    if prepared:
        await verify_draft_base(session, base, project_id=project_id, definition_id=definition_id, board_id=board_id, process_id=process_id)
    receipt = latest.receipt if pending else {}
    count = receipt.get("pending_edit_count")
    if pending and count is None:
        count = await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.base_id == base.id, BpmnDraftEdit.pending.is_(True)))
    current_revision = await session.scalar(select(Board.revision).where(Board.id == board_id, Board.project_id == project_id))
    if current_revision != header.board_revision:
        raise BpmnDomainError("stale_board_revision", "This board changed while its draft status was being read")
    return {"storage_available": available, "prepared": prepared, "base_id": str(base.id) if prepared else None,
        "project_id": str(project_id), "definition_id": str(definition_id), "board_id": str(board_id), "process_id": str(process_id),
        "definition_revision": header.revision, "board_revision": header.board_revision,
        "graph_sha256": base.graph_sha256 if prepared else None, "requires_validation": pending,
        "pending_edit_count": count or 0, "pending_node_ids": receipt.get("pending_node_ids", receipt.get("changed_node_ids", [])),
        "pending_edge_ids": receipt.get("pending_edge_ids", receipt.get("changed_edge_ids", []))}


@router.get(_PREFIX)
async def draft_status(project_id: UUID, definition_id: UUID, board_id: UUID = Query(...), process_id: UUID = Query(...),
                       session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    _require_canonical_bpmn_enabled()
    try:
        return await _status(session, project_id=project_id, definition_id=definition_id, board_id=board_id, process_id=process_id, user=user)
    except BpmnDomainError as error:
        raise _failure(error) from None


@router.post(_PREFIX+"/prepare", openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": DraftScope.model_json_schema()}}}})
async def prepare_draft(project_id: UUID, definition_id: UUID, request: Request,
                        session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    _require_canonical_bpmn_enabled()
    payload = await _body(request, DraftScope)
    actor_id=user.id
    async def write(actor):
        return await prepare_draft_base(session, project_id=project_id, definition_id=definition_id,
            board_id=payload.board_id, process_id=payload.process_id, user_id=actor.id)
    try:
        async with draft_writer_queue(session):
            await run_draft_before_commit(session,actor_id=actor_id,write=write)
            await session.commit()
        return await _status(session, project_id=project_id, definition_id=definition_id, board_id=payload.board_id, process_id=payload.process_id, user=user)
    except BpmnDomainError as error:
        await session.rollback()
        raise _failure(error) from None


@router.post(_PREFIX+"/operations", openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": DraftWrite.model_json_schema()}}}})
async def save_draft(project_id: UUID, definition_id: UUID, request: Request, background_tasks: BackgroundTasks,
                     session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    _require_canonical_bpmn_enabled()
    payload = await _body(request, DraftWrite)
    actor_id=user.id
    async def write(actor):
        base = await _get_base(session, project_id, definition_id, payload, actor)
        return await save_draft_operations(session, base=base, user_id=actor.id, client_request_id=payload.client_request_id,
            expected_board_revision=payload.expected_board_revision, operations=payload.operations)
    try:
        replay_id = await session.scalar(select(BpmnDraftEdit.id).where(
            BpmnDraftEdit.definition_id == definition_id,
            BpmnDraftEdit.actor_key == str(actor_id),
            BpmnDraftEdit.client_request_id == payload.client_request_id))
        encoded = None
        if replay_id is not None:
            # End any old read snapshot before checking current access. An
            # acknowledgement never edits rows or reserves the SQLite writer.
            await session.rollback()
            actor = await session.get(User, actor_id, populate_existing=True)
            if actor is None or not actor.is_active:
                raise HTTPException(401, detail="Inactive user")
            base = await _get_base(session, project_id, definition_id, payload, actor)
            result = await save_draft_operations(session, base=base, user_id=actor_id,
                client_request_id=payload.client_request_id,
                expected_board_revision=payload.expected_board_revision,
                operations=payload.operations, _replay_only=True)
            if result is not None:
                encoded = canonical_draft_json(result)
            await session.rollback()
        if encoded is None:
            async with draft_writer_queue(session):
                result = await run_draft_before_commit(session,actor_id=actor_id,write=write)
                # Encode before commit, including the existing failure rollback.
                encoded = canonical_draft_json(result)
                await session.commit()
    except BpmnDomainError as error:
        await session.rollback()
        raise _failure(error) from None
    background_tasks.add_task(_bounded_post_commit_broadcast, project_id, {"type": "bpmn.draft.saved", "projectId": str(project_id),
        "projectSequence": result["project_sequence"], "actorId": str(actor_id), "boardId": str(payload.board_id),
        "processId": str(payload.process_id), "definitionId": str(definition_id)})
    return Response(content=encoded, media_type="application/json")


@router.post(_PREFIX+"/validate", openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": DraftValidate.model_json_schema()}}}})
async def validate_draft(project_id: UUID, definition_id: UUID, request: Request, background_tasks: BackgroundTasks,
                         session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)):
    _require_canonical_bpmn_enabled()
    payload = await _body(request, DraftValidate)
    actor_id = user.id
    prepared_build = None
    async def write(actor):
        base = await _get_base(session, project_id, definition_id, payload, actor)
        return await materialize_draft_base(session, base=base, user_id=actor.id, expected_board_revision=payload.expected_board_revision, _prepared_build=prepared_build)
    try:
        from ..bpmn.draft_preparation import prepare_draft_build
        base = await _get_base(session, project_id, definition_id, payload, user)
        prepared_build = await prepare_draft_build(session, base=base, user_id=actor_id,
            expected_board_revision=payload.expected_board_revision)
        async with draft_writer_queue(session):
            result = await run_draft_before_commit(session,actor_id=actor_id,write=write)
            await session.commit()
    except BpmnDomainError as error:
        await session.rollback()
        recoverable = error.code in RECOVERABLE_DRAFT_VALIDATION_CODES or (
            error.report is not None and error.code in {"bpmn_normative_projection_failed", "bpmn_normative_validation_failed", "bpmn_pre_validation_failed", "bpmn_post_validation_failed"})
        if not recoverable:
            raise _failure(error) from None
        assessment = bounded_public_report(error.report) if error.report is not None else {
            "valid": False, "findings": [{"code": error.code, "severity": "warning", "message": str(error),
                "element_refs": [], "suggested_fix": "Edit the highlighted element and validate again"}]}
        # The outer rollback expires ORM users too. Reload through async SQL
        # rather than accidentally attempting lazy I/O while building warnings.
        actor = await session.get(User, actor_id, populate_existing=True)
        if actor is None or not actor.is_active:
            raise HTTPException(403, detail="This account cannot read the process")
        try:
            current = await _status(session, project_id=project_id, definition_id=definition_id, board_id=payload.board_id,
                process_id=payload.process_id, user=actor)
        except BpmnDomainError as status_error:
            raise _failure(status_error) from None
        if error.report is None:
            assessment["findings"][0]["data"] = {"node_ids": current["pending_node_ids"]}
        else:
            # XML diagnostics use xml:<semantic-id>. Resolve these only inside
            # this verified process, including an unchanged overlapping sibling.
            # A warning must never point at a same-named node in another process.
            from ..bpmn.draft_journal import load_draft_projection
            from ..content_access_bulk import effective_model_object_permissions
            base = await session.get(BpmnDraftBase, UUID(current["base_id"]))
            projection = await load_draft_projection(session, base)
            def refs_for(finding):
                refs = set(finding.get("element_refs", []))
                return refs | {ref.removeprefix("xml:") for ref in refs}
            all_refs = set().union(*(refs_for(finding) for finding in assessment["findings"]))
            referenced_edges = {key: edge for key, edge in projection.edges_by_key.items()
                if key in all_refs or str(edge.id) in all_refs}
            endpoint_ids = {str(value) for edge in referenced_edges.values() for value in (edge.source_node_id, edge.target_node_id)}
            nodes = [node for key, node in projection.nodes_by_key.items()
                if key in all_refs or str(node.id) in all_refs or str(node.id) in endpoint_ids]
            permissions = await effective_model_object_permissions(session, project_id, actor.id,
                {node.model_object_id for node in nodes if node.model_object_id}, refresh=True)
            for finding in assessment["findings"]:
                refs = refs_for(finding)
                edge_nodes = {str(value) for key, edge in referenced_edges.items() if key in refs or str(edge.id) in refs
                    for value in (edge.source_node_id, edge.target_node_id)}
                ids = [str(node.id) for node in nodes if permissions.get(node.model_object_id) in {"view", "edit"}
                    and (str(node.id) in refs or (node.payload or {}).get("bpmn_semantic_key") in refs or str(node.id) in edge_nodes)]
                if ids:finding["data"] = {"node_ids": sorted(ids)}
                finding["suggested_fix"] = ("Open this lane's actor assignment and choose an available role"
                    if finding.get("code") == "bpmn_lane_actor_source_unresolved"
                    else "Move or resize the highlighted elements, then validate again"
                    if finding.get("code", "").startswith("di_")
                    else "Review the highlighted element, correct it, then validate again")
        return {**current, "validated": False, "validation": assessment}
    background_tasks.add_task(_bounded_post_commit_broadcast, project_id, {"type": "bpmn.draft.validated", "projectId": str(project_id),
        "projectSequence": result["project_sequence"], "actorId": str(actor_id), "boardId": str(payload.board_id),
        "processId": str(payload.process_id), "definitionId": str(definition_id)})
    return result
