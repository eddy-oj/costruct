from __future__ import annotations

"""Governed canonical BPMN XML preview, import, and export endpoints."""

import asyncio
import hashlib
import json
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..bpmn.io_service import (
    commit_bpmn_xml_import,
    export_bpmn_definition_xml,
    preview_bpmn_xml_import,
)
from ..bpmn.normative_authoring_contract import (
    BpmnNormativeAuthorityPageV1,
    BpmnNormativeMutationRequestV1,
    BpmnNormativeMutationResultV1,
    BpmnNormativeOccurrenceDetailV1,
    BpmnNormativePlacementResolveRequestV1,
    BpmnNormativePlacementTemplateV1,
    MAX_NORMATIVE_AUTHORITY_PAGE_SIZE,
    MAX_NORMATIVE_PUBLIC_BATCH_BYTES,
)
from ..bpmn.normative_authoring_service import (
    commit_normative_operations,
    read_normative_authority_page,
    read_normative_occurrence_detail,
    resolve_normative_placement_template,
)
from ..bpmn.public_errors import (
    MAX_PUBLIC_ERROR_BYTES,
    bounded_public_diagnostics,
    bounded_public_report,
    truncate_utf8,
)
from ..bpmn.schemas import BpmnDomainError
from ..config import settings
from ..content_access import effective_permission, require_content_permission
from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..events import next_project_sequence
from ..models import (
    BpmnDefinition,
    DefinitionIdentity,
    DefinitionRevision,
    DefinitionSource,
    ModelObject,
    User,
)
from ..websocket_manager import connections


router = APIRouter(prefix="/projects", tags=["BPMN canonical IO"])


async def _materialize_catalogue_actor_bindings(session, project_id, payload, *, user_id=None):
    from ..bpmn.actor_catalogue import resolve_actor_catalogue_operations
    return payload.model_copy(update={"operations":await resolve_actor_catalogue_operations(session,project_id,payload.operations,user_id=user_id)})

async def require_definition_access(session: AsyncSession, project_id: UUID, definition_id: UUID, user: User, minimum: Literal["view", "edit"] = "view") -> BpmnDefinition:
    definition = await session.get(BpmnDefinition, definition_id)
    if definition is None or definition.project_id != project_id:
        raise HTTPException(status_code=404, detail="BPMN definition not found")
    await require_content_permission(session, project_id, user, "model_object", definition.process_model_object_id, minimum)
    return definition


@router.get("/{project_id}/bpmn/definitions")
async def list_bpmn_definitions(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """List bounded, non-content BPMN references for project resource pickers."""

    await require_project_role(session, project_id, user)
    rows = (
        await session.execute(
            select(BpmnDefinition, ModelObject.name)
            .join(ModelObject, ModelObject.id == BpmnDefinition.process_model_object_id)
            .where(
                BpmnDefinition.project_id == project_id,
                ModelObject.project_id == project_id,
                ModelObject.deleted_at.is_(None),
            )
            .order_by(ModelObject.name, BpmnDefinition.id)
            .limit(500)
        )
    ).all()
    return [
        {
            "id": str(definition.id),
            "project_id": str(definition.project_id),
            "process_model_object_id": str(definition.process_model_object_id),
            "name": name,
            "standard_version": definition.standard_version,
            "revision": definition.revision,
            "validated_version_id": (
                str(definition.validated_version_id)
                if definition.validated_version_id
                else None
            ),
            "updated_at": definition.updated_at.isoformat(),
        }
        for definition, name in rows
        if await effective_permission(session, project_id, user.id, "model_object", definition.process_model_object_id) != "none"
    ]


class _RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class BpmnOfflineImportRequest(_RequestModel):
    namespace: str = Field(min_length=1, max_length=1_024)
    location: str = Field(min_length=1, max_length=4_096)
    xml: str = Field(min_length=1, max_length=2_000_000)


class BpmnImportViewSelectionRequest(_RequestModel):
    process_xml_id: str | None = Field(default=None, min_length=1)
    diagram_xml_id: str | None = Field(default=None, min_length=1)
    view_token: str | None = Field(default=None, min_length=1, max_length=256)


class BpmnImportPreviewRequest(_RequestModel):
    xml: str = Field(min_length=1, max_length=2_000_000)
    imports: list[BpmnOfflineImportRequest] = Field(default_factory=list, max_length=16)
    selection: BpmnImportViewSelectionRequest | None = None
    error_policy: Literal["strict", "repair_layout", "allow_errors"] = "allow_errors"


class BpmnImportAnchorRequest(_RequestModel):
    x: float
    y: float
    layer_index: int = Field(default=0, ge=-1_000, le=1_000)


class BpmnImportDestinationRequest(_RequestModel):
    kind: Literal["current_board", "existing_board", "new_board"]
    board_id: UUID | None = None
    expected_board_revision: int | None = Field(default=None, ge=0)
    name: str | None = Field(default=None, max_length=200)
    anchor: BpmnImportAnchorRequest | None = None


class BpmnImportTargetRequest(_RequestModel):
    kind: Literal["new_process", "replace_process"]
    process_id: UUID | None = None


class BpmnImportCommitRequest(BpmnImportPreviewRequest):
    destination: BpmnImportDestinationRequest
    target: BpmnImportTargetRequest


def _domain_status(error: BpmnDomainError) -> int:
    code = error.code
    if code in {"board_not_found", "bpmn_definition_not_found", "bpmn_export_version_not_found"} or code.endswith(
        "_not_found"
    ):
        return status.HTTP_404_NOT_FOUND
    if "access_denied" in code or code.endswith("_forbidden"):
        return status.HTTP_403_FORBIDDEN
    if code == "actor_inactive":
        return status.HTTP_403_FORBIDDEN
    if code in {
        "stale_board_revision",
        "stale_revision",
        "bpmn_definition_revision_conflict",
        "bpmn_normative_graph_conflict",
        "bpmn_authority_cursor_stale",
        "bpmn_normative_authority_snapshot_conflict",
        "bpmn_placement_token_stale",
        "bpmn_definition_projection_ambiguous",
        "bpmn_node_client_identity_conflict",
        "bpmn_flow_client_identity_conflict",
        "bpmn_idempotency_key_reused",
        "bpmn_idempotency_request_in_progress",
        "bpmn_draft_changes_pending",
    } or "revision_conflict" in code:
        return status.HTTP_409_CONFLICT
    if (
        code.endswith("_too_large")
        or code.endswith("_limit_exceeded")
        or code.endswith("_bytes_exceeded")
        or code.endswith("_budget_exceeded")
        or "resource_limit" in code
    ):
        return status.HTTP_413_CONTENT_TOO_LARGE
    return status.HTTP_422_UNPROCESSABLE_CONTENT


def _detail(error: BpmnDomainError, *, preview: dict[str, Any] | None = None) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "code": truncate_utf8(error.code, 120),
        "message": truncate_utf8(str(error), 1_000),
    }
    if error.report is not None:
        detail["report"] = bounded_public_report(error.report)
    extra = getattr(error, "details", None)
    if isinstance(extra, dict):
        if (
            isinstance(extra.get("diagnostics"), list)
            and isinstance(extra.get("diagnostic_count"), int)
            and isinstance(extra.get("diagnostic_sequence_sha256"), str)
        ):
            # Already bounded at the service boundary. Preserve the exact full
            # count/digest instead of incorrectly recounting only the samples.
            detail.update(extra)
        elif isinstance(extra.get("diagnostics"), list):
            detail.update(bounded_public_diagnostics(extra["diagnostics"]))
            detail.update({
                key: value
                for key, value in extra.items()
                if key not in {
                    "diagnostics",
                    "diagnostic_count",
                    "diagnostic_sequence_sha256",
                    "diagnostics_truncated",
                }
            })
        else:
            detail.update(extra)
    if preview is not None:
        detail["preview"] = preview
    encoded = json.dumps(
        detail,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode()
    if len(encoded) > MAX_PUBLIC_ERROR_BYTES:
        return {
            "code": detail["code"],
            "message": detail["message"],
            "detail_truncated": True,
            "detail_byte_count": len(encoded),
            "detail_sha256": hashlib.sha256(encoded).hexdigest(),
        }
    return detail


async def _bounded_post_commit_broadcast(
    project_id: UUID,
    message: dict[str, Any],
) -> None:
    """Never let a stalled websocket hide a durable HTTP commit result."""

    try:
        await asyncio.wait_for(connections.broadcast(project_id, message), timeout=1.0)
    except Exception:
        # Persistence and the audit/event sequence are authoritative; websocket
        # delivery is best-effort and clients can refresh/replay the result.
        return


def _require_canonical_bpmn_enabled() -> None:
    if not settings.ai_canonical_bpmn_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "canonical_bpmn_disabled",
                "message": "Canonical BPMN import and export are disabled for this deployment.",
            },
        )


@router.post("/{project_id}/bpmn/import/preview")
async def preview_bpmn_import(
    project_id: UUID,
    payload: BpmnImportPreviewRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "viewer")
    return preview_bpmn_xml_import(
        payload.xml,
        import_catalog=[item.model_dump(mode="json") for item in payload.imports],
        selected_process_xml_id=(
            payload.selection.process_xml_id if payload.selection else None
        ),
        selected_diagram_xml_id=(
            payload.selection.diagram_xml_id if payload.selection else None
        ),
        selected_view_token=(
            payload.selection.view_token if payload.selection else None
        ),
        error_policy=payload.error_policy,
    )


@router.post("/{project_id}/bpmn/import/commit", status_code=status.HTTP_201_CREATED)
async def commit_bpmn_import(
    project_id: UUID,
    payload: BpmnImportCommitRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "editor")
    if payload.destination.board_id is not None:
        await require_content_permission(
            session, project_id, user, "board", payload.destination.board_id, "edit",
        )
    if payload.target.process_id is not None:
        await require_content_permission(
            session, project_id, user, "model_object", payload.target.process_id, "edit",
        )
    command = payload.model_dump(mode="json", exclude_none=True)
    try:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user.id,
            command=command,
        )
    except BpmnDomainError as error:
        await session.rollback()
        preview = None
        if error.code == "bpmn_import_validation_failed":
            preview = preview_bpmn_xml_import(
                payload.xml,
                import_catalog=[item.model_dump(mode="json") for item in payload.imports],
                selected_process_xml_id=(
                    payload.selection.process_xml_id if payload.selection else None
                ),
                selected_diagram_xml_id=(
                    payload.selection.diagram_xml_id if payload.selection else None
                ),
                selected_view_token=(
                    payload.selection.view_token if payload.selection else None
                ),
                error_policy=payload.error_policy,
            )
        raise HTTPException(
            status_code=_domain_status(error),
            detail=_detail(error, preview=preview),
        ) from None

    definition_id = UUID(result["definition_id"])
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="bpmn.import.committed",
        entity_type="bpmn_definition",
        entity_id=definition_id,
        data={
            "board_id": result["board_id"],
            "process_id": result["process_id"],
            "version_id": result["current_version_id"],
            "semantic_sha256": result["semantic_sha256"],
            "diagram_sha256": result["diagram_sha256"],
        },
    )
    project_sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "bpmn.import.committed",
        "projectId": str(project_id),
        "projectSequence": project_sequence,
        "actorId": str(user.id),
        "boardId": result["board_id"],
        "processId": result["process_id"],
        "definitionId": result["definition_id"],
        "versionId": result["current_version_id"],
    })
    return result


@router.get("/{project_id}/bpmn/definitions/{definition_id}/export")
async def export_bpmn_definition(
    project_id: UUID,
    definition_id: UUID,
    version_id: UUID | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "viewer")
    await require_definition_access(session, project_id, definition_id, user, "view")
    try:
        exported = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
            version_id=version_id,
        )
    except BpmnDomainError as error:
        raise HTTPException(status_code=_domain_status(error), detail=_detail(error)) from None
    return Response(
        content=exported["xml"],
        media_type="application/xml",
        headers={
            "Content-Type": exported["content_type"],
            "Content-Disposition": exported["content_disposition"],
            "ETag": exported["etag"],
            "X-BPMN-Definition-Revision": str(exported["definition_revision"]),
            "X-BPMN-Validated-Version": exported["validated_version_id"] or "",
            "X-BPMN-Semantic-SHA256": exported["semantic_sha256"],
            "X-BPMN-Diagram-SHA256": exported["diagram_sha256"],
        },
    )


@router.get(
    "/{project_id}/bpmn/definitions/{definition_id}/normative/authority",
    response_model=BpmnNormativeAuthorityPageV1,
)
async def get_bpmn_normative_authority(
    project_id: UUID,
    definition_id: UUID,
    board_id: UUID = Query(...),
    process_id: UUID = Query(...),
    cursor: str | None = Query(default=None, max_length=2_048),
    limit: int = Query(
        default=MAX_NORMATIVE_AUTHORITY_PAGE_SIZE,
        ge=1,
        le=MAX_NORMATIVE_AUTHORITY_PAGE_SIZE,
    ),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> BpmnNormativeAuthorityPageV1:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "viewer")
    await require_definition_access(session, project_id, definition_id, user, "view")
    await require_content_permission(session, project_id, user, "board", board_id, "view")
    try:
        return await read_normative_authority_page(
            session,
            project_id=project_id,
            definition_id=definition_id,
            board_id=board_id,
            process_id=process_id,
            cursor=cursor,
            limit=limit,
        )
    except BpmnDomainError as error:
        await session.rollback()
        raise HTTPException(
            status_code=_domain_status(error),
            detail=_detail(error),
        ) from None


@router.get(
    "/{project_id}/bpmn/definitions/{definition_id}/normative/occurrences/{occurrence_key}",
    response_model=BpmnNormativeOccurrenceDetailV1,
)
async def get_bpmn_normative_occurrence(
    project_id: UUID,
    definition_id: UUID,
    occurrence_key: str,
    board_id: UUID = Query(...),
    process_id: UUID = Query(...),
    expected_graph_sha256: str = Query(pattern=r"^[0-9a-f]{64}$"),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> BpmnNormativeOccurrenceDetailV1:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "viewer")
    await require_definition_access(session, project_id, definition_id, user, "view")
    await require_content_permission(session, project_id, user, "board", board_id, "view")
    try:
        return await read_normative_occurrence_detail(
            session,
            project_id=project_id,
            definition_id=definition_id,
            board_id=board_id,
            process_id=process_id,
            expected_graph_sha256=expected_graph_sha256,
            occurrence_key=occurrence_key,
        )
    except BpmnDomainError as error:
        await session.rollback()
        raise HTTPException(
            status_code=_domain_status(error),
            detail=_detail(error),
        ) from None


@router.post(
    "/{project_id}/bpmn/definitions/{definition_id}/normative/placements:resolve",
    response_model=BpmnNormativePlacementTemplateV1,
)
async def resolve_bpmn_normative_placement(
    project_id: UUID,
    definition_id: UUID,
    payload: BpmnNormativePlacementResolveRequestV1,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> BpmnNormativePlacementTemplateV1:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "viewer")
    await require_definition_access(session, project_id, definition_id, user, "view")
    await require_content_permission(session, project_id, user, "board", payload.board_id, "view")
    try:
        return await resolve_normative_placement_template(
            session,
            project_id=project_id,
            definition_id=definition_id,
            request=payload,
        )
    except BpmnDomainError as error:
        await session.rollback()
        raise HTTPException(
            status_code=_domain_status(error),
            detail=_detail(error),
        ) from None


@router.post(
    "/{project_id}/bpmn/definitions/{definition_id}/normative/operations",
    response_model=BpmnNormativeMutationResultV1,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": BpmnNormativeMutationRequestV1.model_json_schema()
                }
            },
        }
    },
)
async def apply_bpmn_normative_operations(
    project_id: UUID,
    definition_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> BpmnNormativeMutationResultV1:
    _require_canonical_bpmn_enabled()
    await require_project_role(session, project_id, user, "editor")
    await require_definition_access(session, project_id, definition_id, user, "edit")
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            parsed_content_length = int(content_length)
            if parsed_content_length < 0:
                raise ValueError
            if parsed_content_length > MAX_NORMATIVE_PUBLIC_BATCH_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail={"code": "bpmn_normative_request_too_large"},
                )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_content_length"},
            ) from None
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_NORMATIVE_PUBLIC_BATCH_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"code": "bpmn_normative_request_too_large"},
            )
        raw.extend(chunk)
    try:
        decoded = json.loads(bytes(raw))
        payload = BpmnNormativeMutationRequestV1.model_validate(decoded)
    except (
        json.JSONDecodeError,
        UnicodeDecodeError,
        ValidationError,
        TypeError,
        ValueError,
        RecursionError,
    ) as error:
        if isinstance(error, ValidationError):
            raw_errors = error.errors(include_url=False, include_context=False)
            details = [
                {
                    "loc": [
                        truncate_utf8(part, 64)
                        for part in item.get("loc", ())[:8]
                    ],
                    "type": truncate_utf8(
                        item.get("type") or "validation_error", 64
                    ),
                    "msg": truncate_utf8(
                        item.get("msg") or "Invalid value", 256
                    ),
                }
                for item in raw_errors[:16]
            ]
            error_count = error.error_count()
        else:
            details = [{"msg": "The normative mutation body is not valid JSON"}]
            error_count = 1
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "bpmn_normative_request_invalid",
                "error_count": error_count,
                "errors": details,
            },
        ) from None
    await require_content_permission(session, project_id, user, "board", payload.board_id, "edit")
    payload = await _materialize_catalogue_actor_bindings(session, project_id, payload,user_id=user.id)
    try:
        committed = await commit_normative_operations(
            session,
            project_id=project_id,
            definition_id=definition_id,
            user_id=user.id,
            request=payload,
        )
    except BpmnDomainError as error:
        await session.rollback()
        raise HTTPException(
            status_code=_domain_status(error),
            detail=_detail(error),
        ) from None
    if committed.idempotent_replay:
        await session.rollback()
        return committed.result
    await session.commit()
    result = committed.result
    background_tasks.add_task(_bounded_post_commit_broadcast, project_id, {
        "type": "bpmn.normative.committed",
        "projectId": str(project_id),
        "projectSequence": result.project_sequence,
        "actorId": str(user.id),
        "boardId": str(result.board_id),
        "processId": str(result.process_id),
        "definitionId": str(result.definition_id),
        "versionId": str(result.current_version_id),
        "canvasChanged": result.canvas_changed,
    })
    return result
