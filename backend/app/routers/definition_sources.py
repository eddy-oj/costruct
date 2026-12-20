from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..config import settings
from ..database import get_session
from ..database_connections import encrypt_config
from ..definition_platform import PLATFORM_DEFINITION_KIND
from ..definition_sync import (
    DefinitionSyncError,
    fetch_definition_snapshot,
    promote_definition_snapshot,
    record_failed_sync,
    validate_source_endpoint,
    validate_trusted_public_key,
)
from ..dependencies import get_current_user, require_project_role
from ..events import next_project_sequence
from ..models import (
    Board,
    CanvasNode,
    DefinitionIdentity,
    DefinitionPlacementBinding,
    DefinitionRevision,
    DefinitionSource,
    DefinitionSyncRun,
    Project,
    User,
)
from ..websocket_manager import connections


router = APIRouter(prefix="/projects", tags=["definition sources"])


class DefinitionSourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    endpoint_url: str = Field(min_length=1, max_length=1000)
    bearer_token: str = Field(default="", max_length=8000)
    trusted_key_id: str = Field(min_length=1, max_length=200)
    trusted_public_key: str = Field(min_length=1, max_length=500)
    auto_sync: bool = True
    role_binding_policy: Literal["catalogue_optional", "catalogue_required"] = (
        "catalogue_required"
    )


class DefinitionSourceActivate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint_url: str = Field(min_length=1, max_length=1000)
    bearer_token: str = Field(default="", max_length=8000)
    trusted_key_id: str = Field(min_length=1, max_length=200)
    trusted_public_key: str = Field(min_length=1, max_length=500)
    auto_sync: bool = True
    role_binding_policy: Literal["catalogue_optional", "catalogue_required"] = (
        "catalogue_required"
    )


class DefinitionSourceRoleBindingPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_binding_policy: Literal["catalogue_optional", "catalogue_required"]


def _source_view(source: DefinitionSource) -> dict:
    return {
        "id": str(source.id),
        "project_id": str(source.project_id),
        "name": source.name,
        "endpoint_url": source.endpoint_url,
        "trusted_key_id": source.trusted_key_id,
        "state": source.state,
        "auto_sync": source.auto_sync,
        "role_binding_policy": source.role_binding_policy,
        "source_instance": source.source_instance,
        "last_attempted_at": source.last_attempted_at,
        "last_succeeded_at": source.last_succeeded_at,
        "last_snapshot_digest": source.last_snapshot_digest,
        "last_snapshot_sequence": source.last_snapshot_sequence,
        "verification_state": source.verification_state,
        "last_error": source.last_error,
        "created_at": source.created_at,
        "updated_at": source.updated_at,
    }


def _placement_status(
    source: DefinitionSource,
    binding: DefinitionPlacementBinding,
    identity: DefinitionIdentity,
    revision: DefinitionRevision,
) -> str:
    if source.verification_state != "verified" or identity.verification_state == "cannot_verify":
        return "cannot_verify"
    if identity.verification_state == "source_missing":
        return "source_missing"
    if identity.tombstone or identity.source_lifecycle == "withdrawn":
        return "withdrawn"
    if identity.successor_identity_id is not None or identity.source_lifecycle == "superseded":
        return "superseded"
    if identity.current_revision_id != revision.id:
        return "update_available"
    if binding.canonical_name_at_pin != identity.canonical_name:
        return "renamed"
    return "current"


async def _project_source(
    session: AsyncSession,
    project_id: UUID,
    source_id: UUID,
    *,
    lock: bool = False,
) -> DefinitionSource:
    statement = select(DefinitionSource).where(
        DefinitionSource.id == source_id,
        DefinitionSource.project_id == project_id,
        DefinitionSource.deleted_at.is_(None),
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    source = await session.scalar(statement)
    if source is None:
        raise HTTPException(status_code=404, detail={"code": "definition_source_not_found"})
    return source


@router.post("/{project_id}/definition-sources", status_code=201)
async def create_definition_source(
    project_id: UUID,
    payload: DefinitionSourceCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "administrator")
    project = await session.scalar(select(Project).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    ).with_for_update())
    if project is None:
        raise HTTPException(status_code=404, detail={"code": "project_not_found"})
    name = payload.name.strip()
    duplicate = await session.scalar(select(DefinitionSource.id).where(
        DefinitionSource.project_id == project_id,
        DefinitionSource.deleted_at.is_(None),
        func.lower(DefinitionSource.name) == name.casefold(),
    ))
    if duplicate is not None:
        raise HTTPException(status_code=409, detail={"code": "definition_source_name_exists"})
    try:
        endpoint_url = validate_source_endpoint(
            payload.endpoint_url,
            production=settings.environment == "production",
        )
        if not endpoint_url.rstrip("/").endswith("/api/v1/integrations/costruct/definition-library"):
            raise DefinitionSyncError(
                "invalid_source_url",
                "Choose a Costruct definition-library endpoint.",
            )
        trusted_public_key = validate_trusted_public_key(payload.trusted_public_key)
    except DefinitionSyncError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": str(error)}) from None
    source = DefinitionSource(
        project_id=project_id,
        created_by_id=user.id,
        name=name,
        endpoint_url=endpoint_url,
        encrypted_config=encrypt_config({"bearer_token": payload.bearer_token}),
        trusted_key_id=payload.trusted_key_id.strip(),
        trusted_public_key=trusted_public_key,
        auto_sync=payload.auto_sync,
        role_binding_policy=payload.role_binding_policy,
        verification_state="cannot_verify",
    )
    session.add(source)
    await session.flush()
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="definition_source.created",
        entity_type="definition_source",
        entity_id=source.id,
        request_id=request.headers.get("X-Request-ID"),
        data={"name": source.name, "endpoint_url": source.endpoint_url, "trusted_key_id": source.trusted_key_id},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "model.catalogue.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "definition_source",
        "entityId": str(source.id),
    })
    await session.refresh(source)
    return _source_view(source)


@router.get("/{project_id}/definition-sources")
async def list_definition_sources(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user, "viewer")
    sources = list(await session.scalars(select(DefinitionSource).where(
        DefinitionSource.project_id == project_id,
        DefinitionSource.deleted_at.is_(None),
    ).order_by(DefinitionSource.name)))
    return [_source_view(source) for source in sources]


@router.patch("/{project_id}/definition-sources/{source_id}/role-binding-policy")
async def update_definition_source_role_binding_policy(
    project_id: UUID,
    source_id: UUID,
    payload: DefinitionSourceRoleBindingPolicyUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Set whether role-bearing BPMN lanes must use the external catalogue."""

    await require_project_role(session, project_id, user, "administrator")
    source = await _project_source(session, project_id, source_id, lock=True)
    previous_policy = source.role_binding_policy
    source.role_binding_policy = payload.role_binding_policy
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="definition_source.role_binding_policy_changed",
        entity_type="definition_source",
        entity_id=source.id,
        request_id=request.headers.get("X-Request-ID"),
        data={
            "previous_policy": previous_policy,
            "role_binding_policy": source.role_binding_policy,
        },
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "model.catalogue.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "definition_source",
        "entityId": str(source.id),
    })
    await session.refresh(source)
    return _source_view(source)


@router.get("/{project_id}/definition-sources/{source_id}/status")
async def get_definition_source_status(
    project_id: UUID,
    source_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "viewer")
    source = await _project_source(session, project_id, source_id)
    state_counts = (await session.execute(select(
        DefinitionIdentity.verification_state,
        func.count(DefinitionIdentity.id),
    ).where(
        DefinitionIdentity.project_id == project_id,
        DefinitionIdentity.source_id == source_id,
    ).group_by(DefinitionIdentity.verification_state))).all()
    last_run = await session.scalar(select(DefinitionSyncRun).where(
        DefinitionSyncRun.project_id == project_id,
        DefinitionSyncRun.source_id == source_id,
    ).order_by(DefinitionSyncRun.started_at.desc()).limit(1))
    placement_rows = (await session.execute(
        select(DefinitionPlacementBinding, DefinitionIdentity, DefinitionRevision)
        .join(DefinitionIdentity, DefinitionIdentity.id == DefinitionPlacementBinding.identity_id)
        .join(DefinitionRevision, DefinitionRevision.id == DefinitionPlacementBinding.revision_id)
        .where(
            DefinitionPlacementBinding.project_id == project_id,
            DefinitionIdentity.source_id == source_id,
        )
    )).all()
    placement_counts: dict[str, int] = {}
    for binding, identity, revision in placement_rows:
        placement_status = _placement_status(source, binding, identity, revision)
        placement_counts[placement_status] = placement_counts.get(placement_status, 0) + 1
    return {
        **_source_view(source),
        "counts": {state: count for state, count in state_counts},
        "placement_counts": placement_counts,
        "last_run": None if last_run is None else {
            "id": str(last_run.id),
            "status": last_run.status,
            "snapshot_digest": last_run.snapshot_digest,
            "coverage": last_run.coverage,
            "counts": last_run.counts,
            "error_code": last_run.error_code,
            "error_message": last_run.error_message,
            "started_at": last_run.started_at,
            "completed_at": last_run.completed_at,
        },
    }


@router.get("/{project_id}/definition-sources/{source_id}/placements/status")
async def get_definition_placement_statuses(
    project_id: UUID,
    source_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """Derive current placement warnings without rewriting canvas nodes."""

    await require_project_role(session, project_id, user, "viewer")
    source = await _project_source(session, project_id, source_id)
    rows = (await session.execute(
        select(DefinitionPlacementBinding, DefinitionIdentity, DefinitionRevision)
        .join(DefinitionIdentity, DefinitionIdentity.id == DefinitionPlacementBinding.identity_id)
        .join(DefinitionRevision, DefinitionRevision.id == DefinitionPlacementBinding.revision_id)
        .where(
            DefinitionPlacementBinding.project_id == project_id,
            DefinitionIdentity.source_id == source_id,
        )
    )).all()
    return [{
        "canvas_node_id": str(binding.canvas_node_id),
        "identity_id": str(identity.id),
        "revision_id": str(revision.id),
        "current_revision_id": str(identity.current_revision_id) if identity.current_revision_id else None,
        "status": _placement_status(source, binding, identity, revision),
        "canonical_name": identity.canonical_name,
        "canonical_name_at_pin": binding.canonical_name_at_pin,
        "successor_identity_id": str(identity.successor_identity_id) if identity.successor_identity_id else None,
    } for binding, identity, revision in rows]


@router.get("/{project_id}/definition-placement-statuses")
async def get_project_definition_placement_statuses(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """Return derived warnings for every projected placement in a project."""

    await require_project_role(session, project_id, user, "viewer")
    rows = (await session.execute(
        select(DefinitionPlacementBinding, DefinitionIdentity, DefinitionRevision, DefinitionSource)
        .join(DefinitionIdentity, DefinitionIdentity.id == DefinitionPlacementBinding.identity_id)
        .join(DefinitionRevision, DefinitionRevision.id == DefinitionPlacementBinding.revision_id)
        .join(DefinitionSource, DefinitionSource.id == DefinitionIdentity.source_id)
        .where(DefinitionPlacementBinding.project_id == project_id)
    )).all()
    result = [{
        "canvas_node_id": str(binding.canvas_node_id),
        "source_id": str(source.id),
        "identity_id": str(identity.id),
        "revision_id": str(revision.id),
        "current_revision_id": str(identity.current_revision_id) if identity.current_revision_id else None,
        "status": _placement_status(source, binding, identity, revision),
        "canonical_name": identity.canonical_name,
        "canonical_name_at_pin": binding.canonical_name_at_pin,
        "successor_identity_id": str(identity.successor_identity_id) if identity.successor_identity_id else None,
    } for binding, identity, revision, source in rows]
    bound_node_ids = {item["canvas_node_id"] for item in result}
    lanes = list(await session.scalars(select(CanvasNode).join(
        Board, Board.id == CanvasNode.board_id
    ).where(
        Board.project_id == project_id,
        CanvasNode.node_type == "bpmnLane",
        CanvasNode.deleted_at.is_(None),
    )))
    lane_references: list[tuple[CanvasNode, dict, dict]] = []
    identity_ids: set[UUID] = set()
    revision_ids: set[UUID] = set()
    for lane in lanes:
        actor = (lane.payload or {}).get("bpmn_actor_binding")
        reference = actor.get("source_reference") if isinstance(actor, dict) else None
        if not isinstance(reference, dict) or reference.get("kind") != PLATFORM_DEFINITION_KIND:
            continue
        try:
            identity_id = UUID(str(reference["identity_id"]))
            revision_id = UUID(str(reference["revision_id"]))
        except (KeyError, TypeError, ValueError):
            continue
        identity_ids.add(identity_id)
        revision_ids.add(revision_id)
        lane_references.append((lane, actor, reference))
    identities = {row.id: row for row in await session.scalars(select(DefinitionIdentity).where(
        DefinitionIdentity.project_id == project_id,
        DefinitionIdentity.id.in_(identity_ids),
    ))} if identity_ids else {}
    revisions = {row.id: row for row in await session.scalars(select(DefinitionRevision).where(
        DefinitionRevision.id.in_(revision_ids),
    ))} if revision_ids else {}
    sources = {row.id: row for row in await session.scalars(select(DefinitionSource).where(
        DefinitionSource.project_id == project_id,
        DefinitionSource.id.in_({identity.source_id for identity in identities.values()}),
    ))} if identities else {}
    for lane, actor, reference in lane_references:
        if str(lane.id) in bound_node_ids:
            continue
        identity = identities.get(UUID(str(reference["identity_id"])))
        revision = revisions.get(UUID(str(reference["revision_id"])))
        source = sources.get(identity.source_id) if identity else None
        if identity is None or revision is None or revision.identity_id != identity.id or source is None:
            continue
        pinned_name = str((actor.get("primary_business_role") or {}).get("name") or identity.canonical_name)
        status = _placement_status(
            source,
            type("LaneBinding", (), {"canonical_name_at_pin": pinned_name})(),
            identity,
            revision,
        )
        result.append({
            "canvas_node_id": str(lane.id),
            "source_id": str(source.id),
            "identity_id": str(identity.id),
            "revision_id": str(revision.id),
            "current_revision_id": str(identity.current_revision_id) if identity.current_revision_id else None,
            "status": status,
            "canonical_name": identity.canonical_name,
            "canonical_name_at_pin": pinned_name,
            "successor_identity_id": str(identity.successor_identity_id) if identity.successor_identity_id else None,
        })
    return result


@router.post("/{project_id}/definition-sources/{source_id}/sync")
async def sync_definition_source(
    project_id: UUID,
    source_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    source = await _project_source(session, project_id, source_id)
    if source.state != "active":
        raise HTTPException(status_code=409, detail={"code": "definition_source_retired"})
    try:
        # Older clients could recover the source while leaving its projections
        # unavailable. Inspect both so a 304 cannot conceal that partial state.
        unavailable = await session.scalar(select(DefinitionIdentity.id).where(
            DefinitionIdentity.source_id == source.id,
            DefinitionIdentity.verification_state == "cannot_verify",
        ).limit(1))
        if unavailable is not None or source.verification_state != "verified":
            payload, not_modified = await fetch_definition_snapshot(source, revalidate=True)
            if not_modified:
                raise DefinitionSyncError(
                    "snapshot_revalidation_required",
                    "Recovery requires a complete signed definition snapshot.",
                )
        else:
            payload, not_modified = await fetch_definition_snapshot(source)
    except DefinitionSyncError as error:
        source = await _project_source(session, project_id, source_id, lock=True)
        receipt = await record_failed_sync(session, source=source, user=user, error=error)
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user.id,
            event_type="definition_source.sync_failed",
            entity_type="definition_source",
            entity_id=source.id,
            request_id=request.headers.get("X-Request-ID"),
            data={"error_code": error.code, "retained_snapshot_digest": source.last_snapshot_digest},
        )
        sequence = await next_project_sequence(session, project_id)
        await session.commit()
        await connections.broadcast(project_id, {
            "type": "model.catalogue.changed",
            "projectId": str(project_id),
            "projectSequence": sequence,
            "actorId": str(user.id),
            "entityType": "definition_source",
            "entityId": str(source.id),
        })
        raise HTTPException(status_code=502, detail={"code": error.code, "message": str(error), "sync_run_id": str(receipt.id)}) from None

    source = await _project_source(session, project_id, source_id, lock=True)
    try:
        if not_modified:
            now = datetime.now(timezone.utc)
            source.last_attempted_at = now
            source.last_succeeded_at = now
            source.verification_state = "verified"
            source.last_error = ""
            receipt = DefinitionSyncRun(
                project_id=project_id,
                source_id=source.id,
                requested_by_id=user.id,
                status="not_modified",
                snapshot_digest=source.last_snapshot_digest,
                coverage=source.last_coverage or {},
                counts={"changed": 0},
                completed_at=now,
            )
            session.add(receipt)
        else:
            assert payload is not None
            # A malformed later item must not leave earlier projected rows
            # staged in the outer request transaction.
            async with session.begin_nested():
                receipt = await promote_definition_snapshot(session, source=source, payload=payload, user=user)
    except DefinitionSyncError as error:
        # Validation occurs before promotion writes. The transaction is still
        # usable, so the retained projection can be marked unverifiable.
        receipt = await record_failed_sync(session, source=source, user=user, error=error)
        event_type = "definition_source.sync_failed"
        event_data = {"error_code": error.code, "retained_snapshot_digest": source.last_snapshot_digest}
        response_error = error
    else:
        event_type = "definition_source.synchronised"
        event_data = {"status": receipt.status, "snapshot_digest": receipt.snapshot_digest, "counts": receipt.counts}
        response_error = None
    await session.flush()
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type=event_type,
        entity_type="definition_source",
        entity_id=source.id,
        request_id=request.headers.get("X-Request-ID"),
        data=event_data,
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "model.catalogue.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "definition_source",
        "entityId": str(source.id),
    })
    if response_error is not None:
        raise HTTPException(status_code=422, detail={
            "code": response_error.code,
            "message": str(response_error),
            "sync_run_id": str(receipt.id),
        })
    return {
        "sync_run_id": str(receipt.id),
        "status": receipt.status,
        "snapshot_digest": receipt.snapshot_digest,
        "counts": receipt.counts,
        "verification_state": source.verification_state,
    }


@router.post("/{project_id}/definition-sources/{source_id}/activate")
async def activate_definition_source(
    project_id: UUID,
    source_id: UUID,
    payload: DefinitionSourceActivate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Reconnect a definition library without discarding its retained projection."""

    await require_project_role(session, project_id, user, "administrator")
    source = await _project_source(session, project_id, source_id, lock=True)
    try:
        endpoint_url = validate_source_endpoint(
            payload.endpoint_url,
            production=settings.environment == "production",
        )
        if not endpoint_url.rstrip("/").endswith("/api/v1/integrations/costruct/definition-library"):
            raise DefinitionSyncError(
                "invalid_source_url",
                "Choose a Costruct definition-library endpoint.",
            )
        trusted_public_key = validate_trusted_public_key(payload.trusted_public_key)
    except DefinitionSyncError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": str(error)}) from None
    source.endpoint_url = endpoint_url
    source.encrypted_config = encrypt_config({"bearer_token": payload.bearer_token})
    source.trusted_key_id = payload.trusted_key_id.strip()
    source.trusted_public_key = trusted_public_key
    source.auto_sync = payload.auto_sync
    source.role_binding_policy = payload.role_binding_policy
    source.state = "active"
    source.verification_state = "cannot_verify"
    source.last_error = "Definition library reconnected. Run a sync to verify the source."
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="definition_source.activated",
        entity_type="definition_source",
        entity_id=source.id,
        request_id=request.headers.get("X-Request-ID"),
        data={"endpoint_url": source.endpoint_url, "trusted_key_id": source.trusted_key_id},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "model.catalogue.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "definition_source",
        "entityId": str(source.id),
    })
    await session.refresh(source)
    return _source_view(source)


@router.post("/{project_id}/definition-sources/{source_id}/retire")
async def retire_definition_source(
    project_id: UUID,
    source_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Disconnect a source while retaining its projection and every reference."""

    await require_project_role(session, project_id, user, "administrator")
    source = await _project_source(session, project_id, source_id, lock=True)
    source.state = "retired"
    source.auto_sync = False
    source.verification_state = "cannot_verify"
    source.last_error = "Source connection retired; the last verified projection is retained."
    identities = list(await session.scalars(select(DefinitionIdentity).where(
        DefinitionIdentity.project_id == project_id,
        DefinitionIdentity.source_id == source_id,
    )))
    for identity in identities:
        identity.verification_state = "cannot_verify"
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="definition_source.retired",
        entity_type="definition_source",
        entity_id=source.id,
        request_id=request.headers.get("X-Request-ID"),
        data={"retained_snapshot_digest": source.last_snapshot_digest, "retained_identity_count": len(identities)},
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "model.catalogue.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": "definition_source",
        "entityId": str(source.id),
    })
    return _source_view(source)
