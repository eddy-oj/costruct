from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter, time
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ..audit import record_project_event
from ..board_revisions import BoardRevisionConflict, claim_board_revision
from ..bpmn.agent_classification import (
    classification_only_canvas_payload,
    classification_only_semantic_document,
)
from ..bpmn.normative_document import BpmnNormativeDocumentV1
from ..bpmn.normative_operations import normative_authoring_graph_sha256
from ..bpmn.service import (
    BPMN_CANONICAL_EDGE_STYLE_KEYS,
    BPMN_CANONICAL_NODE_PAYLOAD_KEYS,
    bpmn_canvas_validation_evidence,
)
from ..canvas_relationships import (
    VISUAL_GROUP_CREATION_DISABLED,
    is_visual_group_payload,
    is_visual_attachment,
    is_badge_attachment_payload,
    org_chart_reporting_policy_error,
    relationship_views,
    visual_attachment_policy_error,
)
from ..canvas_semantics import canvas_node_semantics
from ..ink_validation import validate_ink_node
from ..config import settings
from ..content_access import effective_permission, require_content_permission
from ..content_access_bulk import (
    effective_board_permissions,
    effective_model_object_permissions,
)
from ..content_links import (
    CONTENT_LINKS_KEY,
    canonicalize_content_links,
    readable_content_links,
    validate_content_link_targets,
    visible_content_links,
)
from ..database import get_session
from ..dependencies import ROLE_LEVEL, get_current_user, require_project_role
from ..dependencies import project_role as get_project_role
from ..domain_specialists.common import DomainValidationError
from ..definition_sync import DefinitionSyncError, pin_definition_placement
from ..events import next_project_sequence
from ..mcp_exports import (
    BoardExportError,
    normalize_settings,
    render_export,
    validate_revision,
)
from ..model_objects import (
    AESTHETIC_MODEL_OBJECT_TYPES,
    create_model_object,
    display_name,
    unique_model_object_name,
)
from ..models import (
    Board,
    BoardFolder,
    BpmnDefinition,
    CanvasEdge,
    CanvasNode,
    CombinedTimelineActivityLink,
    CombinedTimelineSource,
    CombinedTimelineView,
    ContentAccessGrant,
    ContentAccessPolicy,
    DefinitionIdentity,
    IdempotencyRecord,
    ModelObject,
    Project,
    ProjectMembership,
    Task,
    TaskAssignment,
    TaskDeliverable,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelinePlacement,
    TimelineTask,
    User,
)
from ..presence import current_project_sequence
from ..schemas import (
    BoardCreate,
    BoardDuplicate,
    BoardPatch,
    CanvasOperationRequest,
    TimelinePlacementCreate,
    TimelineReferencePlacementCreate,
)
from ..serialization import json_value, model_dict
from ..task_deliverables import deliverable_view
from ..websocket_manager import connections

router = APIRouter(prefix="/boards", tags=["boards"])


class ViewportBounds(BaseModel):
    left: float
    top: float
    right: float
    bottom: float


class ViewportSnapshotRequest(BaseModel):
    board_revision: int = Field(ge=0)
    camera: dict[str, Any] = Field(default_factory=dict)
    viewport: ViewportBounds
    known_chunk_ids: list[str] = Field(default_factory=list, max_length=256)
    overscan: float = Field(default=640, ge=0, le=5000)

NODE_FIELDS = {
    "node_type", "x", "y", "width", "height", "style", "label", "layer_index", "lift",
    "parent_node_id", "source_model_object_id", "locked", "hidden", "payload", "sort_order",
}
NODE_UPDATE_FIELDS = {*NODE_FIELDS, "model_object_id"}
EDGE_FIELDS = {
    "source_node_id", "target_node_id", "source", "target", "waypoints", "routing", "style",
    "label", "directed", "rewirable", "sort_order",
}
UUID_FIELDS = {"model_object_id", "source_model_object_id", "parent_node_id", "source_node_id", "target_node_id"}
BPMN_CONTROLS_ACCESS_ATTR = "bpmn_financial_controls_access"
GEOMETRY_NODE_FIELDS = {"x", "y", "width", "height", "layer_index", "lift", "sort_order"}
PAINT_DBML_COLUMN_FIELDS = {
    "name", "dataType", "data_type", "primaryKey", "primary_key", "unique", "notNull",
    "not_null", "defaultValue", "default_value", "classificationOverride", "retentionPolicyOverride",
}
PAINT_DBML_PAYLOAD_FIELDS = {
    "dbmlDatabase": {"dbmlDatabase", "dbmlDialect", "dbmlLayoutMode", "dbmlTheme", "dbmlTableCount", "dbmlRelationshipCount", "dbmlRelationshipsHidden", "dbmlHeaderColor"},
    "dbmlTableGroup": {"dbmlDatabaseId", "dbmlGroupName", "dbmlGroupColor", "dbmlTableNames"},
    "dbmlTable": {"dbmlDatabaseId", "dbmlSchemaName", "dbmlTableName", "dbmlQualifiedName", "dbmlHeaderColor", "dbmlEffectiveClassification", "dbmlShowMetadataTags"},
}
PAINT_DBML_PAYLOAD_FIELD_ORDER = {
    "dbmlDatabase": ("dbmlDatabase", "dbmlDialect", "dbmlLayoutMode", "dbmlTheme", "dbmlTableCount", "dbmlRelationshipCount", "dbmlRelationshipsHidden", "dbmlHeaderColor"),
    "dbmlTableGroup": ("dbmlDatabaseId", "dbmlGroupName", "dbmlGroupColor", "dbmlTableNames"),
    "dbmlTable": ("dbmlDatabaseId", "dbmlSchemaName", "dbmlTableName", "dbmlQualifiedName", "dbmlHeaderColor", "dbmlEffectiveClassification", "dbmlShowMetadataTags", "dbmlColumnCount"),
}
PAINT_LABEL_FIELD_ORDER = (
    "text", "anchor", "offsetX", "offsetY", "rotation", "fontSize", "fontFamily",
    "wrapText", "textAlign", "verticalAlign", "fontWeight", "subtitle", "subtitleFontSize",
    "titleBadge",
)
PAINT_EDGE_STYLE_FIELDS = {
    "stroke", "strokeWidth", "strokeOpacity", "lineStyle", "animated", "locked", "layerIndex",
    "strokeLightTheme", "strokeDarkTheme", "accessibleLabel",
    "layerOverride", "bidirectional", "bpmnFlow", "bpmnFlowKind", "bpmnAssociationDirection",
    "hierarchyRelationship", "orgChartReporting", "dbmlRelationship",
    "hidden", "manualRoute", "bpmn_semantic_key", "bpmnCondition", "bpmnConditionLanguage",
    "bpmnDefaultFlow", "bpmnActivityItemKey",
    # Tree branches drive folding and the count badges from the first paint.
    "treeBranch",
}
PAINT_GENERIC_NODE_TYPES_EXCLUDED = tuple(PAINT_DBML_PAYLOAD_FIELDS)
# A database root decides how all of its tables are drawn (conceptual tables are much
# shorter than logical ones). Its full style and payload hold the schema and saved view
# layouts, so first paint reads only these small keys from it.
PAINT_DBML_DATABASE_STYLE_FIELDS = ("dbmlViewType", "dbmlLayoutMode", "dbmlLayoutOrder")
PAINT_DEFERRED_PAYLOAD_FIELDS = {
    "dbmlContent", "dbmlAppliedContent", "dbmlVersions", "dbmlExampleRows", "dbmlGovernance",
    "dbmlNote", "bpmn_financial_controls",
}
PAINT_SNAPSHOT_CACHE_MAX_ENTRIES = 64
PAINT_SNAPSHOT_CACHE_TTL_SECONDS = 24 * 60 * 60
PAINT_SNAPSHOT_CACHE_VERSION = "paint-v11-title-badges"


@dataclass(frozen=True)
class CachedPaintSnapshot:
    expires_at: float
    value: dict[str, Any]
    permission_model_object_ids: tuple[UUID, ...]
    permission_board_ids: tuple[UUID, ...]
    permission_signature: str


PaintSnapshotCacheKey = tuple[str, UUID, UUID, int, bool]
_paint_snapshot_cache: OrderedDict[PaintSnapshotCacheKey, CachedPaintSnapshot] = OrderedDict()


def paint_permission_signature(
    role: str | None,
    object_permissions: dict[UUID, str],
    board_permissions: dict[UUID, str],
) -> str:
    """Hash only access state that can change the cached paint response."""
    payload = {
        "role": role,
        "modelObjects": sorted(
            (str(resource_id), permission)
            for resource_id, permission in object_permissions.items()
        ),
        "boards": sorted(
            (str(resource_id), permission)
            for resource_id, permission in board_permissions.items()
        ),
    }
    return hashlib.sha256(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


async def current_paint_permission_signature(
    session: AsyncSession,
    board: Board,
    user: User,
    model_object_ids: tuple[UUID, ...],
    board_ids: tuple[UUID, ...],
) -> str:
    role = await get_project_role(session, board.project_id, user.id)
    object_permissions = await effective_model_object_permissions(
        session,
        board.project_id,
        user.id,
        set(model_object_ids),
        role=role,
    )
    live_board_ids = set(await session.scalars(select(Board.id).where(
        Board.id.in_(board_ids),
        Board.project_id == board.project_id,
        Board.deleted_at.is_(None),
    ))) if board_ids else set()
    board_permissions = {
        resource_id: (
            await effective_permission(
                session, board.project_id, user.id, "board", resource_id
            )
            if resource_id in live_board_ids
            else "none"
        )
        for resource_id in board_ids
    }
    return paint_permission_signature(role, object_permissions, board_permissions)


def _paint_snapshot_cache_path(key: PaintSnapshotCacheKey) -> Path | None:
    if not settings.paint_snapshot_cache_dir:
        return None
    digest = hashlib.sha256("|".join(str(value) for value in key).encode("utf-8")).hexdigest()
    return Path(settings.paint_snapshot_cache_dir) / f"{digest}.json"


def _latest_paint_snapshot_cache_path(key: PaintSnapshotCacheKey) -> Path | None:
    """Return the per-user alias used for revision-stale first paint."""
    if not settings.paint_snapshot_cache_dir:
        return None
    version, board_id, user_id, _revision, compact = key
    digest = hashlib.sha256(
        "|".join(str(value) for value in (version, board_id, user_id, compact)).encode("utf-8")
    ).hexdigest()
    return Path(settings.paint_snapshot_cache_dir) / f"{digest}.latest"


def _read_disk_paint_snapshot(path: Path) -> CachedPaintSnapshot | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        expires_at = float(payload["expiresAt"])
        value = payload["value"]
        model_object_ids = tuple(
            UUID(value) for value in payload["permissionModelObjectIds"]
        )
        board_ids = tuple(UUID(value) for value in payload["permissionBoardIds"])
        permission_signature = str(payload["permissionSignature"])
        if expires_at <= time() or not isinstance(value, dict) or not permission_signature:
            path.unlink(missing_ok=True)
            return None
        return CachedPaintSnapshot(
            expires_at=expires_at,
            value=value,
            permission_model_object_ids=model_object_ids,
            permission_board_ids=board_ids,
            permission_signature=permission_signature,
        )
    except (OSError, TypeError, ValueError, KeyError, json.JSONDecodeError):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _write_disk_paint_snapshot(path: Path, cached: CachedPaintSnapshot) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps({
                "expiresAt": cached.expires_at,
                "value": cached.value,
                "permissionModelObjectIds": [
                    str(value) for value in cached.permission_model_object_ids
                ],
                "permissionBoardIds": [
                    str(value) for value in cached.permission_board_ids
                ],
                "permissionSignature": cached.permission_signature,
            }, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary.chmod(0o600)
        temporary.replace(path)
        try:
            cache_pattern = "*.latest" if path.suffix == ".latest" else "*.json"
            files = sorted(
                path.parent.glob(cache_pattern),
                key=lambda candidate: candidate.stat().st_mtime,
                reverse=True,
            )
            for expired in files[PAINT_SNAPSHOT_CACHE_MAX_ENTRIES:]:
                expired.unlink(missing_ok=True)
        except OSError:
            # Cleanup is best effort; the current revision-keyed entry remains valid.
            pass
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _persist_disk_paint_snapshot(path: Path, cached: CachedPaintSnapshot) -> None:
    """Best-effort cache persistence safe to run after the response is sent."""
    try:
        _write_disk_paint_snapshot(path, cached)
    except (OSError, TypeError, ValueError):
        # A full or temporarily unavailable cache volume must never turn a
        # successful board response into a background-task error.
        pass


async def cached_paint_snapshot(
    key: PaintSnapshotCacheKey,
    *,
    session: AsyncSession,
    board: Board,
    user: User,
    project_sequence: int,
    background_tasks: BackgroundTasks | None = None,
) -> tuple[dict[str, Any] | None, Literal["memory", "disk", "miss"]]:
    now = time()
    cached = _paint_snapshot_cache.get(key)
    if cached is not None and cached.expires_at > now:
        _paint_snapshot_cache.move_to_end(key)
        cache_tier: Literal["memory", "disk"] = "memory"
    else:
        if cached is not None:
            _paint_snapshot_cache.pop(key, None)
        path = _paint_snapshot_cache_path(key)
        if path is None:
            return None, "miss"
        cached = await asyncio.to_thread(_read_disk_paint_snapshot, path)
        if cached is None:
            return None, "miss"
        _paint_snapshot_cache[key] = cached
        _paint_snapshot_cache.move_to_end(key)
        cache_tier = "disk"

    cached_sequence = int(cached.value.get("projectSequence") or 0)
    if cached_sequence != project_sequence:
        signature = await current_paint_permission_signature(
            session,
            board,
            user,
            cached.permission_model_object_ids,
            cached.permission_board_ids,
        )
        if signature != cached.permission_signature:
            _paint_snapshot_cache.pop(key, None)
            path = _paint_snapshot_cache_path(key)
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            return None, "miss"
        cached = CachedPaintSnapshot(
            expires_at=cached.expires_at,
            value={**cached.value, "projectSequence": project_sequence},
            permission_model_object_ids=cached.permission_model_object_ids,
            permission_board_ids=cached.permission_board_ids,
            permission_signature=cached.permission_signature,
        )
        _paint_snapshot_cache[key] = cached
        _paint_snapshot_cache.move_to_end(key)
    latest_path = _latest_paint_snapshot_cache_path(key)
    if latest_path is not None and not latest_path.exists():
        if background_tasks is not None:
            background_tasks.add_task(_persist_disk_paint_snapshot, latest_path, cached)
        else:
            await asyncio.to_thread(_persist_disk_paint_snapshot, latest_path, cached)
    return cached.value, cache_tier


async def cached_stale_paint_snapshot(
    key: PaintSnapshotCacheKey,
    *,
    session: AsyncSession,
    board: Board,
    user: User,
    project_sequence: int,
) -> tuple[dict[str, Any] | None, Literal["memory", "disk", "miss"]]:
    """Return a permission-valid prior revision while the current one rebuilds."""
    version, board_id, user_id, revision, compact = key
    candidates = [
        (cached_key, cached)
        for cached_key, cached in _paint_snapshot_cache.items()
        if cached_key[0] == version
        and cached_key[1] == board_id
        and cached_key[2] == user_id
        and cached_key[3] < revision
        and cached_key[4] == compact
        and cached.expires_at > time()
    ]
    if candidates:
        _cached_key, cached = max(candidates, key=lambda item: item[0][3])
        cache_tier: Literal["memory", "disk"] = "memory"
    else:
        path = _latest_paint_snapshot_cache_path(key)
        if path is None:
            return None, "miss"
        cached = await asyncio.to_thread(_read_disk_paint_snapshot, path)
        if cached is None:
            return None, "miss"
        cache_tier = "disk"

    cached_board = cached.value.get("board")
    cached_revision = int(cached_board.get("revision") or 0) if isinstance(cached_board, dict) else 0
    if (
        not isinstance(cached_board, dict)
        or str(cached_board.get("id")) != str(board.id)
        or cached_revision >= board.revision
    ):
        return None, "miss"
    signature = await current_paint_permission_signature(
        session,
        board,
        user,
        cached.permission_model_object_ids,
        cached.permission_board_ids,
    )
    if signature != cached.permission_signature:
        latest_path = _latest_paint_snapshot_cache_path(key)
        if latest_path is not None:
            try:
                latest_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None, "miss"
    return {
        **cached.value,
        "projectSequence": project_sequence,
        "paintStale": True,
        "currentBoardRevision": board.revision,
    }, cache_tier


async def cache_paint_snapshot(
    key: PaintSnapshotCacheKey,
    value: dict[str, Any],
    *,
    permission_model_object_ids: set[UUID],
    permission_board_ids: set[UUID],
    permission_signature: str,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    now = time()
    expires_at = now + PAINT_SNAPSHOT_CACHE_TTL_SECONDS
    for expired_key in [
        cached_key
        for cached_key, cached in _paint_snapshot_cache.items()
        if cached.expires_at <= now
    ]:
        _paint_snapshot_cache.pop(expired_key, None)
    cached = CachedPaintSnapshot(
        expires_at=expires_at,
        value=value,
        permission_model_object_ids=tuple(sorted(permission_model_object_ids, key=str)),
        permission_board_ids=tuple(sorted(permission_board_ids, key=str)),
        permission_signature=permission_signature,
    )
    _paint_snapshot_cache[key] = cached
    _paint_snapshot_cache.move_to_end(key)
    while len(_paint_snapshot_cache) > PAINT_SNAPSHOT_CACHE_MAX_ENTRIES:
        _paint_snapshot_cache.popitem(last=False)
    path = _paint_snapshot_cache_path(key)
    paths = [path, _latest_paint_snapshot_cache_path(key)] if path is not None else []
    for cache_path in paths:
        if cache_path is None:
            continue
        if background_tasks is not None:
            # The in-memory entry is already usable. Persist the durable copy
            # after the response body has been sent so a slow cache volume or
            # directory cleanup cannot delay first paint.
            background_tasks.add_task(_persist_disk_paint_snapshot, cache_path, cached)
        else:
            await asyncio.to_thread(_persist_disk_paint_snapshot, cache_path, cached)


class BoardSnapshotDetailsRequest(BaseModel):
    board_revision: int = Field(ge=0)
    node_ids: list[UUID] = Field(min_length=1, max_length=100)
    include_ancestors: bool = True
    detail_level: Literal["essential", "complete"] = "complete"


@dataclass(frozen=True)
class PaintEdgeRecord:
    id: UUID
    model_object_id: UUID | None
    source_node_id: UUID | None
    target_node_id: UUID | None
    source: dict[str, Any]
    target: dict[str, Any]
    waypoints: list[dict[str, Any]]
    routing: str
    style: dict[str, Any]
    label: str
    directed: bool
    rewirable: bool
    sort_order: int
    revision: int


def clean_values(data: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    values = {key: value for key, value in data.items() if key in allowed}
    for key in UUID_FIELDS & values.keys():
        values[key] = UUID(values[key]) if values[key] else None
    return values


async def canvas_operations_change_board(
    session: AsyncSession,
    board: Board,
    operations: list[Any],
    *,
    nodes_by_id: dict[UUID, CanvasNode] | None = None,
    edges_by_id: dict[UUID, CanvasEdge] | None = None,
) -> bool:
    """Return false only when every operation is an exact no-op update."""

    if nodes_by_id is None or edges_by_id is None:
        nodes_by_id, edges_by_id = await _load_operation_items(session, operations)
    for operation in operations:
        if operation.action != "update" or operation.id is None:
            return True
        item = (
            nodes_by_id.get(operation.id)
            if operation.entity == "node"
            else edges_by_id.get(operation.id)
        )
        if item is None or item.board_id != board.id or item.deleted_at is not None:
            return True
        fields = NODE_UPDATE_FIELDS if operation.entity == "node" else EDGE_FIELDS
        operation_data = dict(operation.data)
        for object_field in ("payload", "style"):
            patch_field = f"{object_field}_patch"
            if patch_field not in operation_data:
                continue
            if object_field in operation_data:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "conflicting_canvas_object_patch", "field": object_field},
                )
            operation_data[object_field] = apply_canvas_object_patch(
                getattr(item, object_field, {}),
                operation_data.pop(patch_field),
                patch_field,
            )
        values = clean_values(operation_data, fields)
        if any(getattr(item, key) != value for key, value in values.items()):
            return True
    return False


async def _load_operation_items(
    session: AsyncSession,
    operations: list[Any],
) -> tuple[dict[UUID, CanvasNode], dict[UUID, CanvasEdge]]:
    node_ids = {
        operation.id for operation in operations
        if operation.entity == "node" and operation.id is not None
    }
    edge_ids = {
        operation.id for operation in operations
        if operation.entity == "edge" and operation.id is not None
    }
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.id.in_(node_ids),
    ))) if node_ids else []
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.id.in_(edge_ids),
    ))) if edge_ids else []
    return (
        {node.id: node for node in nodes},
        {edge.id: edge for edge in edges},
    )


@dataclass
class _CanvasParentState:
    id: UUID
    board_id: UUID
    node_type: str
    parent_node_id: UUID | None
    payload: dict[str, Any]
    layer_index: int
    locked: bool
    hidden: bool
    model_object_id: UUID | None = None
    deleted_at: datetime | None = None


@dataclass
class _NormativeProcessDeletePlan:
    root_id: UUID
    definition: BpmnDefinition
    model_object_ids: set[UUID]


@dataclass
class _BoardOperationBatch:
    live_nodes: list[CanvasNode]
    live_edges: list[CanvasEdge]
    nodes_by_id: dict[UUID, CanvasNode]
    edges_by_id: dict[UUID, CanvasEdge]
    model_objects_by_id: dict[UUID, ModelObject]
    definitions_by_model_object_id: dict[UUID, BpmnDefinition]
    source_managed_model_object_ids: set[UUID]
    content_link_board_ids: set[UUID]
    content_link_node_ids: set[UUID]
    content_link_boards_by_id: dict[UUID, Board]
    content_link_nodes_by_id: dict[UUID, CanvasNode]


def _content_link_target_ids(values: list[Any]) -> tuple[set[UUID], set[UUID]]:
    board_ids: set[UUID] = set()
    node_ids: set[UUID] = set()
    for value in values:
        if not isinstance(value, list):
            continue
        for link in value:
            if not isinstance(link, dict) or link.get("kind") == "url":
                continue
            board_id = _optional_uuid(link.get("boardId"))
            node_id = _optional_uuid(link.get("nodeId"))
            if board_id is not None:
                board_ids.add(board_id)
            if node_id is not None:
                node_ids.add(node_id)
    return board_ids, node_ids


async def _visible_content_links_by_node(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    role: str | None,
    values_by_node_id: dict[UUID, Any],
) -> tuple[dict[UUID, list[dict[str, Any]]], dict[UUID, str]]:
    """Resolve lightweight navigation links together for the initial response."""
    links_by_node_id: dict[UUID, list[dict[str, Any]]] = {}
    target_board_ids: set[UUID] = set()
    target_node_ids: set[UUID] = set()
    for node_id, value in values_by_node_id.items():
        links = readable_content_links(value)
        if not links:
            continue
        links_by_node_id[node_id] = links
        for link in links:
            if link["kind"] == "url":
                continue
            target_board_ids.add(UUID(link["boardId"]))
            if link.get("nodeId"):
                target_node_ids.add(UUID(link["nodeId"]))

    target_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.id.in_(target_node_ids),
        CanvasNode.deleted_at.is_(None),
    ))) if target_node_ids else []
    target_nodes_by_id = {node.id: node for node in target_nodes}
    target_board_ids.update(node.board_id for node in target_nodes)
    target_boards = list(await session.scalars(select(Board).where(
        Board.id.in_(target_board_ids),
        Board.project_id == project_id,
        Board.deleted_at.is_(None),
    ))) if target_board_ids else []
    target_boards_by_id = {board.id: board for board in target_boards}
    permissions = await effective_board_permissions(
        session,
        project_id,
        user_id,
        target_board_ids,
        role=role,
    )

    visible_links: dict[UUID, list[dict[str, Any]]] = {}
    for source_node_id, links in links_by_node_id.items():
        visible_links[source_node_id] = []
        for link in links:
            if link["kind"] == "url":
                visible_links[source_node_id].append(link)
                continue
            requested_board_id = UUID(link["boardId"])
            target_node = target_nodes_by_id.get(UUID(link["nodeId"])) if link.get("nodeId") else None
            resolved_board_id = (
                target_node.board_id
                if link["kind"] == "process" and target_node is not None
                else requested_board_id
            )
            target_board = target_boards_by_id.get(resolved_board_id)
            if target_board is None or permissions.get(resolved_board_id, "none") == "none":
                continue
            if link.get("nodeId"):
                if target_node is None or target_node.board_id != resolved_board_id:
                    continue
                if link["kind"] == "process" and (
                    target_node.node_type != "bpmnContainer"
                    or not isinstance(target_node.payload, dict)
                    or target_node.payload.get("bpmn_kind") != "container"
                ):
                    continue
            visible_links[source_node_id].append({**link, "boardId": str(resolved_board_id)})
    return visible_links, permissions


async def _load_board_operation_batch(
    session: AsyncSession,
    board: Board,
    operations: list[Any],
    operation_nodes: dict[UUID, CanvasNode],
    operation_edges: dict[UUID, CanvasEdge],
) -> _BoardOperationBatch:
    """Load the graph and authority records used by an operation batch once."""

    live_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board.id,
        CanvasNode.deleted_at.is_(None),
    )))
    live_edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
    )))
    nodes_by_id = {node.id: node for node in live_nodes}
    edges_by_id = {edge.id: edge for edge in live_edges}
    nodes_by_id.update(operation_nodes)
    edges_by_id.update(operation_edges)

    model_object_ids = {
        value
        for item in [*live_nodes, *live_edges]
        for value in (
            item.model_object_id,
            getattr(item, "source_model_object_id", None),
        )
        if value is not None
    }
    for operation in operations:
        data = operation.data if isinstance(operation.data, dict) else {}
        for field in ("model_object_id", "source_model_object_id"):
            value = _optional_uuid(data.get(field))
            if value is not None:
                model_object_ids.add(value)
    model_objects = list(await session.scalars(select(ModelObject).where(
        ModelObject.id.in_(model_object_ids),
    ))) if model_object_ids else []
    needs_bpmn_authority = any(
        node.node_type.startswith("bpmn") for node in live_nodes
    ) or any(
        operation.entity == "node"
        and str((operation.data or {}).get("node_type") or "").startswith("bpmn")
        for operation in operations
    )
    # Only definitions represented on this board can govern this batch.
    # Loading unrelated process documents makes even a colour edit project-sized.
    definitions = list(await session.scalars(select(BpmnDefinition).where(
        BpmnDefinition.project_id == board.project_id,
        BpmnDefinition.process_model_object_id.in_(model_object_ids),
    ))) if needs_bpmn_authority and model_object_ids else []
    source_managed_ids = set(await session.scalars(select(
        DefinitionIdentity.model_object_id,
    ).where(
        DefinitionIdentity.project_id == board.project_id,
        DefinitionIdentity.model_object_id.in_(model_object_ids),
    ))) if model_object_ids else set()
    link_values = [
        (node.payload or {}).get(CONTENT_LINKS_KEY)
        for node in live_nodes
        if isinstance(node.payload, dict)
    ]
    for operation in operations:
        data = operation.data if isinstance(operation.data, dict) else {}
        payload = data.get("payload")
        if isinstance(payload, dict):
            link_values.append(payload.get(CONTENT_LINKS_KEY))
        payload_patch = data.get("payload_patch")
        if isinstance(payload_patch, dict) and isinstance(payload_patch.get("set"), dict):
            link_values.append(payload_patch["set"].get(CONTENT_LINKS_KEY))
    content_link_board_ids, content_link_node_ids = _content_link_target_ids(link_values)
    content_link_boards_by_id = {board.id: board} if board.id in content_link_board_ids else {}
    missing_board_ids = content_link_board_ids - content_link_boards_by_id.keys()
    if missing_board_ids:
        linked_boards = list(await session.scalars(select(Board).where(
            Board.id.in_(missing_board_ids),
        )))
        content_link_boards_by_id.update({item.id: item for item in linked_boards})
    content_link_nodes_by_id = {
        node_id: node for node_id, node in nodes_by_id.items()
        if node_id in content_link_node_ids
    }
    missing_link_node_ids = content_link_node_ids - content_link_nodes_by_id.keys()
    if missing_link_node_ids:
        linked_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.id.in_(missing_link_node_ids),
        )))
        content_link_nodes_by_id.update({item.id: item for item in linked_nodes})
    return _BoardOperationBatch(
        live_nodes=live_nodes,
        live_edges=live_edges,
        nodes_by_id=nodes_by_id,
        edges_by_id=edges_by_id,
        model_objects_by_id={item.id: item for item in model_objects},
        definitions_by_model_object_id={
            item.process_model_object_id: item for item in definitions
        },
        source_managed_model_object_ids=source_managed_ids,
        content_link_board_ids=content_link_board_ids,
        content_link_node_ids=content_link_node_ids,
        content_link_boards_by_id=content_link_boards_by_id,
        content_link_nodes_by_id=content_link_nodes_by_id,
    )


def _parent_uuid(value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail={"code": "invalid_canvas_parent"}) from None


def _optional_uuid(value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def apply_canvas_object_patch(current: Any, patch: Any, field: str) -> dict[str, Any]:
    """Apply a shallow set/unset patch used for large canvas JSON objects."""
    if not isinstance(patch, dict) or set(patch) - {"set", "unset"}:
        raise HTTPException(status_code=422, detail={"code": "invalid_canvas_object_patch", "field": field})
    set_values = patch.get("set", {})
    unset_values = patch.get("unset", [])
    if not isinstance(set_values, dict) or not isinstance(unset_values, list) or not all(isinstance(key, str) for key in unset_values):
        raise HTTPException(status_code=422, detail={"code": "invalid_canvas_object_patch", "field": field})
    value = dict(current) if isinstance(current, dict) else {}
    value.update(set_values)
    for key in unset_values:
        value.pop(key, None)
    return value


async def validate_canvas_parent_operations(
    session: AsyncSession,
    board: Board,
    operations: list[Any],
    *,
    current_nodes: list[CanvasNode] | None = None,
) -> None:
    """Validate the final parent graph produced by one board-operation batch."""

    if current_nodes is None:
        current_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
        )))
    original_parent_ids = {node.id: node.parent_node_id for node in current_nodes}
    original_visual_group_ids = {
        node.id for node in current_nodes if is_visual_group_payload(node.payload)
    }
    states: dict[UUID, _CanvasParentState] = {
        node.id: _CanvasParentState(
            id=node.id,
            board_id=node.board_id,
            node_type=node.node_type,
            parent_node_id=node.parent_node_id,
            payload=dict(node.payload) if isinstance(node.payload, dict) else {},
            layer_index=node.layer_index,
            locked=node.locked,
            hidden=node.hidden,
            model_object_id=node.model_object_id,
        )
        for node in current_nodes
    }
    validation_targets: set[UUID] = set()
    deleted_node_ids: set[UUID] = set()

    for operation in operations:
        if operation.entity != "node":
            continue
        data = operation.data if isinstance(operation.data, dict) else {}
        state_id = operation.id or uuid4()
        if operation.action == "delete":
            states.pop(state_id, None)
            deleted_node_ids.add(state_id)
            continue
        if operation.action == "create":
            payload_value = data.get("payload")
            state = _CanvasParentState(
                id=state_id,
                board_id=board.id,
                node_type=str(data.get("node_type") or ""),
                parent_node_id=_parent_uuid(data.get("parent_node_id")),
                payload=dict(payload_value) if isinstance(payload_value, dict) else {},
                layer_index=int(data.get("layer_index") or 0),
                locked=bool(data.get("locked", False)),
                hidden=bool(data.get("hidden", False)),
                model_object_id=_optional_uuid(data.get("model_object_id")),
            )
            states[state_id] = state
        else:
            state = states.get(state_id)
            if state is None:
                continue
            if "node_type" in data:
                state.node_type = str(data.get("node_type") or "")
            if "parent_node_id" in data:
                state.parent_node_id = _parent_uuid(data.get("parent_node_id"))
            if "payload_patch" in data:
                state.payload = apply_canvas_object_patch(state.payload, data.get("payload_patch"), "payload_patch")
            elif "payload" in data:
                payload_value = data.get("payload")
                state.payload = dict(payload_value) if isinstance(payload_value, dict) else {}
            if "layer_index" in data:
                state.layer_index = int(data.get("layer_index") or 0)
            if "locked" in data:
                state.locked = bool(data.get("locked"))
            if "hidden" in data:
                state.hidden = bool(data.get("hidden"))
        submitted_payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        if "parent_node_id" in data or submitted_payload.get("parentRelation") == "visual_attachment":
            validation_targets.add(state_id)

    for state in states.values():
        if is_visual_group_payload(state.payload) and state.id not in original_visual_group_ids:
            raise HTTPException(
                status_code=422,
                detail={"code": VISUAL_GROUP_CREATION_DISABLED, "nodeId": str(state.id)},
            )
        parent = states.get(state.parent_node_id) if state.parent_node_id else None
        if (
            parent is not None
            and is_visual_group_payload(parent.payload)
            and original_parent_ids.get(state.id) != parent.id
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": VISUAL_GROUP_CREATION_DISABLED,
                    "nodeId": str(state.id),
                    "parentNodeId": str(parent.id),
                },
            )

    for child in states.values():
        if child.parent_node_id in deleted_node_ids:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "canvas_parent_delete_requires_descendants",
                    "nodeId": str(child.id),
                    "parentNodeId": str(child.parent_node_id),
                },
            )

    for child_id in validation_targets:
        child = states.get(child_id)
        if child is None:
            continue
        parent_id = child.parent_node_id
        if parent_id is None:
            if is_visual_attachment(child):
                raise HTTPException(
                    status_code=422,
                    detail={"code": "visual_attachment_parent_required", "nodeId": str(child.id)},
                )
            continue
        parent = states.get(parent_id)
        if parent is None:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_canvas_parent", "nodeId": str(child.id), "parentNodeId": str(parent_id)},
            )

        visited: set[UUID] = set()
        current_id: UUID | None = child.id
        while current_id is not None:
            if current_id in visited:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "canvas_parent_cycle", "nodeId": str(child.id), "parentNodeId": str(parent_id)},
                )
            visited.add(current_id)
            current = states.get(current_id)
            current_id = current.parent_node_id if current is not None else None

        if is_visual_attachment(child):
            error = visual_attachment_policy_error(child, parent)
            if error:
                raise HTTPException(
                    status_code=422,
                    detail={"code": error, "nodeId": str(child.id), "parentNodeId": str(parent.id)},
                )


def compact_bpmn_semantic_document(definition: BpmnDefinition) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Return the native projection without embedding the expanded authority graph."""

    semantic = dict(
        classification_only_semantic_document(definition.semantic_document or {})
    )
    normative = semantic.pop("normative_document", None)
    if not isinstance(normative, dict):
        return semantic, None
    report = definition.validation_report or {}
    di_validation = report.get("di_validation") if isinstance(report, dict) else None
    persisted_graph_sha256 = report.get("normative_authoring_graph_sha256") if isinstance(report, dict) else None
    if isinstance(persisted_graph_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", persisted_graph_sha256):
        graph_sha256 = persisted_graph_sha256
    else:
        try:
            graph_sha256 = normative_authoring_graph_sha256(
                BpmnNormativeDocumentV1.model_validate(normative)
            )
        except (TypeError, ValueError):
            graph_sha256 = None
    return semantic, {
        "format": normative.get("format"),
        "occurrenceCount": len(normative.get("occurrences") or []),
        "semanticSha256": report.get("semantic_sha256") if isinstance(report, dict) else None,
        "diagramSha256": (
            di_validation.get("sha256") if isinstance(di_validation, dict) else None
        ),
        "graphSha256": graph_sha256,
    }


def bpmn_access(node: CanvasNode | None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    source = payload if payload is not None else (node.payload if node else {})
    raw = source.get(BPMN_CONTROLS_ACCESS_ATTR) if isinstance(source, dict) else None
    if not isinstance(raw, dict):
        raw = {}
    return {
        "enabled": bool(raw.get("enabled", False)),
        "authorized_user_ids": [str(value) for value in raw.get("authorized_user_ids", []) if value],
    }


async def bpmn_process_root(
    session: AsyncSession,
    node: CanvasNode | None,
    *,
    nodes_by_id: dict[UUID, CanvasNode] | None = None,
) -> CanvasNode | None:
    if not node or not str(node.node_type or "").startswith("bpmn"):
        return None
    if node.node_type == "bpmnContainer":
        return node
    payload = node.payload if isinstance(node.payload, dict) else {}
    explicit_id = payload.get("bpmn_process_container_id")
    if explicit_id:
        try:
            root_id = UUID(str(explicit_id))
            root = (
                nodes_by_id.get(root_id)
                if nodes_by_id is not None
                else await session.get(CanvasNode, root_id)
            )
        except ValueError:
            root = None
        if root and root.node_type == "bpmnContainer" and root.deleted_at is None:
            return root
    parent_id = node.parent_node_id
    seen: set[UUID] = set()
    while parent_id and parent_id not in seen:
        seen.add(parent_id)
        parent = (
            nodes_by_id.get(parent_id)
            if nodes_by_id is not None
            else await session.get(CanvasNode, parent_id)
        )
        if not parent or parent.deleted_at is not None:
            return None
        if parent.node_type == "bpmnContainer":
            return parent
        parent_id = parent.parent_node_id
    return None


async def normative_definition_for_root(
    session: AsyncSession,
    root: CanvasNode,
    *,
    definitions_by_model_object_id: dict[UUID, BpmnDefinition] | None = None,
) -> BpmnDefinition | None:
    if root.model_object_id is None:
        return None
    definition = (
        definitions_by_model_object_id.get(root.model_object_id)
        if definitions_by_model_object_id is not None
        else await session.scalar(
            select(BpmnDefinition).where(
                BpmnDefinition.process_model_object_id == root.model_object_id,
                BpmnDefinition.project_id
                == select(Board.project_id).where(Board.id == root.board_id).scalar_subquery(),
            )
        )
    )
    semantic = definition.semantic_document if definition is not None else None
    if not isinstance(semantic, dict) or not isinstance(
        semantic.get("normative_document"),
        dict,
    ):
        return None
    return definition


def bpmn_process_members(
    root: CanvasNode,
    live_nodes: list[CanvasNode],
    live_edges: list[CanvasEdge],
    *,
    nodes_by_id: dict[UUID, CanvasNode] | None = None,
) -> tuple[dict[UUID, CanvasNode], dict[UUID, CanvasEdge]]:
    """BPMN nodes and flows that belong to one process root on its board."""
    nodes_by_id = nodes_by_id if nodes_by_id is not None else {node.id: node for node in live_nodes}

    def belongs_to_root(node: CanvasNode) -> bool:
        if node.id == root.id:
            return True
        payload = node.payload if isinstance(node.payload, dict) else {}
        if str(payload.get("bpmn_process_container_id") or "") == str(root.id):
            return True
        parent_id = node.parent_node_id
        seen: set[UUID] = set()
        while parent_id and parent_id not in seen:
            if parent_id == root.id:
                return True
            seen.add(parent_id)
            parent = nodes_by_id.get(parent_id)
            parent_id = parent.parent_node_id if parent is not None else None
        return False

    governed_nodes = {
        node.id: node
        for node in live_nodes
        if node.node_type.startswith("bpmn") and belongs_to_root(node)
    }
    governed_edges = {
        edge.id: edge
        for edge in live_edges
        if isinstance(edge.style, dict)
        and edge.style.get("bpmnFlow") is True
        and (
            edge.source_node_id in governed_nodes
            or edge.target_node_id in governed_nodes
        )
    }
    return governed_nodes, governed_edges


async def normative_process_delete_plans(
    session: AsyncSession,
    board: Board,
    operations: list[Any] | None,
    *,
    live_nodes: list[CanvasNode] | None = None,
    live_edges: list[CanvasEdge] | None = None,
    definitions_by_model_object_id: dict[UUID, BpmnDefinition] | None = None,
) -> dict[UUID, _NormativeProcessDeletePlan]:
    """Plan governed BPMN retirement for an operation batch or whole board."""
    if operations is not None:
        deleted_node_ids = {
            operation.id
            for operation in operations
            if operation.entity == "node"
            and operation.action == "delete"
            and operation.id is not None
        }
        if not deleted_node_ids:
            return {}

    if live_nodes is None:
        live_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
        )))
    if live_edges is None:
        live_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        )))
    if operations is None:
        deleted_node_ids = {node.id for node in live_nodes}
        deleted_edge_ids = {edge.id for edge in live_edges}
    else:
        deleted_edge_ids = {
            operation.id
            for operation in operations
            if operation.entity == "edge"
            and operation.action == "delete"
            and operation.id is not None
        }

    nodes_by_id = {node.id: node for node in live_nodes}
    roots = [
        node for node in live_nodes
        if node.id in deleted_node_ids and node.node_type == "bpmnContainer"
    ]
    if not roots:
        return {}

    plans: dict[UUID, _NormativeProcessDeletePlan] = {}
    for root in roots:
        definition = await normative_definition_for_root(
            session,
            root,
            definitions_by_model_object_id=definitions_by_model_object_id,
        )
        if definition is None:
            continue
        governed_nodes, governed_edges = bpmn_process_members(
            root, live_nodes, live_edges, nodes_by_id=nodes_by_id,
        )
        if not set(governed_nodes).issubset(deleted_node_ids) or not set(governed_edges).issubset(deleted_edge_ids):
            continue
        model_object_ids = {
            item.model_object_id
            for item in [*governed_nodes.values(), *governed_edges.values()]
            if item.model_object_id is not None
        }
        plans[root.id] = _NormativeProcessDeletePlan(
            root_id=root.id,
            definition=definition,
            model_object_ids=model_object_ids,
        )
    return plans


async def retire_normative_processes(
    session: AsyncSession,
    board: Board,
    plans: dict[UUID, _NormativeProcessDeletePlan],
    *,
    deleted_at: datetime | None = None,
) -> None:
    """Retire authoritative BPMN definitions and their owned catalogue objects."""

    if not plans:
        return
    retired_at = deleted_at or datetime.now(timezone.utc)
    model_object_ids = {
        model_object_id
        for plan in plans.values()
        for model_object_id in plan.model_object_ids
    }
    for plan in plans.values():
        await session.delete(plan.definition)
    if model_object_ids:
        model_objects = list(await session.scalars(select(ModelObject).where(
            ModelObject.id.in_(model_object_ids),
            ModelObject.project_id == board.project_id,
            ModelObject.deleted_at.is_(None),
        )))
        for model_object in model_objects:
            model_object.deleted_at = retired_at


def _canonical_subset(values: dict[str, Any] | None, keys: set[str] | frozenset[str]) -> dict[str, Any]:
    return {
        key: value
        for key, value in (values or {}).items()
        if key in keys
    }


def normative_canvas_operation_is_noncanonical_only(
    operation,
    item: CanvasNode | CanvasEdge | None,
    values: dict[str, Any],
) -> bool:
    if getattr(operation, "entity", None) == "node":
        before_payload = item.payload if isinstance(item, CanvasNode) else {}
        after_payload = values.get("payload") if isinstance(values.get("payload"), dict) else before_payload
        # Badges are ordinary visual annotations. Their parent link can point
        # at a governed BPMN node without changing the normative BPMN graph.
        if is_badge_attachment_payload(before_payload) or is_badge_attachment_payload(after_payload):
            return operation.action in {"create", "update", "delete"}
    if getattr(operation, "entity", None) == "edge":
        before_style = item.style if isinstance(item, CanvasEdge) else {}
        after_style = (
            values.get("style")
            if isinstance(values.get("style"), dict)
            else before_style
        )
        # Ordinary project relationships may connect BPMN catalogue items;
        # they are not BPMN DI flows and remain outside normative authority.
        if (
            (before_style or {}).get("bpmnFlow") is not True
            and (after_style or {}).get("bpmnFlow") is not True
        ):
            return operation.action in {"create", "update", "delete"}
    if operation.action != "update" or item is None:
        return False
    if isinstance(item, CanvasNode):
        for key, value in values.items():
            if key in {"style", "layer_index", "locked", "hidden", "source_model_object_id"}:
                continue
            if key == "payload" and _canonical_subset(
                item.payload,
                BPMN_CANONICAL_NODE_PAYLOAD_KEYS,
            ) == _canonical_subset(value, BPMN_CANONICAL_NODE_PAYLOAD_KEYS):
                continue
            if key == "label":
                before_text = (item.label or {}).get("text")
                after_text = (value or {}).get("text") if isinstance(value, dict) else None
                if before_text == after_text:
                    continue
            if getattr(item, key) != value:
                return False
        return True
    for key, value in values.items():
        if key == "style" and _canonical_subset(
            item.style,
            BPMN_CANONICAL_EDGE_STYLE_KEYS,
        ) == _canonical_subset(value, BPMN_CANONICAL_EDGE_STYLE_KEYS):
            continue
        if getattr(item, key) != value:
            return False
    return True


def require_bpmn_root_write(root: CanvasNode | None, user: User) -> None:
    access = bpmn_access(root)
    if access["enabled"] and str(user.id) not in set(access["authorized_user_ids"]):
        raise HTTPException(status_code=403, detail={
            "code": "bpmn_control_access_denied",
            "message": "Controls are enabled for this BPMN process map and you are not an authorized editor.",
        })


async def validate_bpmn_access(
    session: AsyncSession,
    board: Board,
    access: dict[str, Any],
) -> None:
    try:
        requested_ids = {UUID(value) for value in access["authorized_user_ids"]}
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail={"code": "invalid_bpmn_authorized_editor"}) from None
    project = await session.get(Project, board.project_id)
    eligible_ids = {project.owner_id} if project else set()
    editor_ids = list(await session.scalars(select(ProjectMembership.user_id).where(
        ProjectMembership.project_id == board.project_id,
        ProjectMembership.role.in_(["editor", "administrator"]),
    )))
    eligible_ids.update(editor_ids)
    if not requested_ids.issubset(eligible_ids):
        raise HTTPException(status_code=422, detail={"code": "invalid_bpmn_authorized_editor"})
    if access["enabled"] and not requested_ids:
        raise HTTPException(status_code=422, detail={"code": "bpmn_authorized_editor_required"})


def board_view(board: Board) -> dict[str, Any]:
    return model_dict(board, "id", "project_id", "folder_id", "name", "camera", "layers", "revision", "created_at", "updated_at")


def node_view(node: CanvasNode) -> dict[str, Any]:
    value = {
        **model_dict(node, "id", "model_object_id", "board_id", *sorted(NODE_FIELDS), "revision"),
        "node_semantics": canvas_node_semantics(node),
    }
    value["payload"] = classification_only_canvas_payload(value.get("payload"))
    return value


async def pin_definition_placements(session: AsyncSession, project_id: UUID, nodes: list[CanvasNode]) -> None:
    """Pin source-backed placements without modifying ordinary canvas payloads."""
    for node in nodes:
        try:
            await pin_definition_placement(
                session,
                project_id=project_id,
                node=node,
                reject_unavailable=True,
            )
        except DefinitionSyncError as error:
            raise HTTPException(status_code=409, detail={"code": error.code, "message": str(error)}) from error


def dbml_editor_source(node_type: str, payload: dict[str, Any] | None) -> str | None:
    """Return the authoritative DBML editor source for a root node."""
    if node_type != "dbmlDatabase" or not isinstance(payload, dict):
        return None
    for key in ("dbmlAppliedContent", "dbmlContent"):
        value = payload.get(key)
        if isinstance(value, str):
            return value
    return None


def detail_node_view(
    node: CanvasNode,
    *,
    essential: bool,
    style_override: dict[str, Any] | None = None,
    payload_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return node details without copying redundant legacy database history."""
    # SQLAlchemy JSON columns have already converted their nested values to
    # JSON-safe primitives.  Re-running json_value over large DBML source and
    # layout trees added hundreds of milliseconds to selected-object loading
    # without changing the response.  Keep the containers read-only here and
    # let FastAPI serialize them once at the response boundary.
    base = {
        **model_dict(
            node,
            "id",
            "model_object_id",
            "board_id",
            *(sorted(NODE_FIELDS - {"payload", "style", "label"})),
            "revision",
        ),
        "style": node.style if style_override is None else style_override,
        "label": node.label,
    }
    source_payload = classification_only_canvas_payload(
        node.payload if payload_override is None else payload_override
    )
    semantics_source = (
        node
        if payload_override is None
        else {"model_object_id": node.model_object_id, "payload": source_payload}
    )
    if not node.node_type.startswith("dbml") or not isinstance(source_payload, dict):
        return {
            **base,
            "payload": source_payload,
            "node_semantics": canvas_node_semantics(semantics_source),
        }
    excluded_fields = {"dbmlVersions"}
    if essential:
        excluded_fields.update({"dbmlExampleRows", CONTENT_LINKS_KEY})
    payload = {
        key: value
        for key, value in source_payload.items()
        if key not in excluded_fields
    }
    # Applied content is authoritative. Keeping the legacy duplicate out of the
    # selection response avoids serializing and transferring the same schema
    # twice; older records without applied content retain dbmlContent instead.
    if node.node_type == "dbmlDatabase" and payload.get("dbmlAppliedContent") is not None:
        payload.pop("dbmlContent", None)
    value = {
        **base,
        "payload": payload,
        "node_semantics": canvas_node_semantics(semantics_source),
    }
    return value


def paint_node_view(
    node: CanvasNode,
    projected_payload: dict[str, Any] | None = None,
    projected_style: dict[str, Any] | None = None,
    visible_links: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Return the fields needed to paint and hit-test a node without editor data."""
    if projected_payload is None:
        value = node_view(node)
    else:
        value = {
            **model_dict(node, "id", "model_object_id", "board_id", *(sorted(NODE_FIELDS - {"payload", "style"})), "revision"),
            "payload": classification_only_canvas_payload(projected_payload),
            "style": projected_style or {},
            "node_semantics": canvas_node_semantics({
                "model_object_id": node.model_object_id,
                "payload": projected_payload,
            }),
        }
    deferred = False
    style = value.get("style")
    if isinstance(style, dict) and "dbmlViewLayouts" in style:
        value["style"] = {key: style_value for key, style_value in style.items() if key != "dbmlViewLayouts"}
        deferred = True
    payload = value.get("payload")
    if not isinstance(payload, dict):
        return value, deferred
    compact_payload = dict(payload)
    image_source = compact_payload.get("src")
    if (
        node.node_type == "image"
        and isinstance(image_source, str)
        and (image_source.startswith("data:") or len(image_source) > 4_096)
    ):
        # Uploaded images are persisted as data URLs. Geometry, style, and the
        # label are enough for the first interactive paint; transferring the
        # original pixels here lets a handful of images dominate the entire
        # paint snapshot. The revision-keyed detail hydrator restores the
        # source immediately after interaction without changing canonical data.
        compact_payload.pop("src", None)
        deferred = True
    allowed_fields = PAINT_DBML_PAYLOAD_FIELDS.get(node.node_type)
    if allowed_fields is not None:
        compact_payload = {key: payload[key] for key in allowed_fields if key in payload}
        if node.node_type == "dbmlTable" and isinstance(payload.get("dbmlColumns"), list):
            compact_payload["dbmlColumnCount"] = len(payload["dbmlColumns"])
        deferred = compact_payload != payload
    for key in PAINT_DEFERRED_PAYLOAD_FIELDS:
        if key in compact_payload:
            compact_payload.pop(key, None)
            deferred = True
    if CONTENT_LINKS_KEY in compact_payload:
        if visible_links is None:
            compact_payload.pop(CONTENT_LINKS_KEY, None)
            deferred = True
        else:
            compact_payload[CONTENT_LINKS_KEY] = visible_links
    columns = compact_payload.get("dbmlColumns")
    if isinstance(columns, list):
        compact_columns = [
            {key: column[key] for key in PAINT_DBML_COLUMN_FIELDS if key in column}
            for column in columns
            if isinstance(column, dict)
        ]
        if compact_columns != columns:
            compact_payload["dbmlColumns"] = compact_columns
            deferred = True
    value["payload"] = compact_payload
    return value, deferred


def edge_view(edge: CanvasEdge) -> dict[str, Any]:
    return model_dict(edge, "id", "model_object_id", "board_id", *sorted(EDGE_FIELDS), "revision")


def paint_edge_view(edge: CanvasEdge | PaintEdgeRecord) -> dict[str, Any]:
    style = edge.style if isinstance(edge.style, dict) else {}
    return {
        "id": str(edge.id),
        "model_object_id": str(edge.model_object_id) if edge.model_object_id else None,
        "source_node_id": str(edge.source_node_id) if edge.source_node_id else None,
        "target_node_id": str(edge.target_node_id) if edge.target_node_id else None,
        "source": edge.source if isinstance(edge.source, dict) else {},
        "target": edge.target if isinstance(edge.target, dict) else {},
        "waypoints": edge.waypoints if isinstance(edge.waypoints, list) else [],
        "routing": edge.routing,
        "style": {key: style[key] for key in PAINT_EDGE_STYLE_FIELDS if key in style},
        "label": edge.label,
        "directed": edge.directed,
        "rewirable": edge.rewirable,
        "sort_order": edge.sort_order,
        "revision": edge.revision,
    }


async def load_paint_edges(session: AsyncSession, board_id: UUID) -> list[PaintEdgeRecord]:
    rows = (await session.execute(select(
        CanvasEdge.id,
        CanvasEdge.model_object_id,
        CanvasEdge.source_node_id,
        CanvasEdge.target_node_id,
        CanvasEdge.source,
        CanvasEdge.target,
        CanvasEdge.waypoints,
        CanvasEdge.routing,
        CanvasEdge.style,
        CanvasEdge.label,
        CanvasEdge.directed,
        CanvasEdge.rewirable,
        CanvasEdge.sort_order,
        CanvasEdge.revision,
    ).where(
        CanvasEdge.board_id == board_id,
        CanvasEdge.deleted_at.is_(None),
    ).order_by(CanvasEdge.sort_order))).all()
    return [PaintEdgeRecord(**row._mapping) for row in rows]


def _trim_paint_tuple(values: list[Any]) -> list[Any]:
    while values and values[-1] is None:
        values.pop()
    return values


def _paint_dictionary_index(value: Any, values: list[Any], indexes: dict[str, int]) -> int:
    key = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    if key not in indexes:
        indexes[key] = len(values)
        values.append(value)
    return indexes[key]


def pack_paint_snapshot(result: dict[str, Any]) -> dict[str, Any]:
    """Remove repeated JSON keys and IDs from the paint-only wire response."""
    node_values = result["nodes"]
    node_indexes = {value["id"]: index for index, value in enumerate(node_values)}
    node_types: list[str] = []
    node_type_indexes: dict[str, int] = {}
    node_styles: list[dict[str, Any]] = []
    node_style_indexes: dict[str, int] = {}
    edge_styles: list[dict[str, Any]] = []
    edge_style_indexes: dict[str, int] = {}

    packed_nodes = []
    semantics_codes = {"canvas_annotation": 0, "model_object_placement": 1, "invalid_hybrid": 2}
    for node in node_values:
        label = node.get("label") if isinstance(node.get("label"), dict) else {}
        packed_label = _trim_paint_tuple([label.get(field) for field in PAINT_LABEL_FIELD_ORDER])
        payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
        payload_fields = PAINT_DBML_PAYLOAD_FIELD_ORDER.get(node["node_type"])
        packed_payload = (
            _trim_paint_tuple([payload.get(field) for field in payload_fields])
            if payload_fields is not None else payload
        )
        extras = None
        if (
            node.get("layer_index", 0) != 0
            or node.get("locked") is True
            or node.get("hidden") is True
            or node.get("source_model_object_id") is not None
        ):
            extras = _trim_paint_tuple([
                node.get("layer_index") or None,
                True if node.get("locked") is True else None,
                True if node.get("hidden") is True else None,
                node.get("source_model_object_id"),
            ])
        packed_nodes.append(_trim_paint_tuple([
            node["id"],
            node.get("model_object_id"),
            _paint_dictionary_index(node["node_type"], node_types, node_type_indexes),
            node["x"], node["y"], node["width"], node["height"],
            _paint_dictionary_index(node.get("style") or {}, node_styles, node_style_indexes),
            packed_label,
            node.get("lift", 0),
            node_indexes.get(node.get("parent_node_id")),
            packed_payload,
            node["sort_order"],
            node["revision"],
            semantics_codes.get(node.get("node_semantics"), 0),
            extras,
        ]))

    packed_edges = []
    for edge in result["edges"]:
        if isinstance(edge, PaintEdgeRecord):
            edge_id = str(edge.id)
            model_object_id = str(edge.model_object_id) if edge.model_object_id else None
            source_node_id = str(edge.source_node_id) if edge.source_node_id else None
            target_node_id = str(edge.target_node_id) if edge.target_node_id else None
            source_value, target_value = edge.source, edge.target
            waypoints, routing, directed, rewirable = edge.waypoints, edge.routing, edge.directed, edge.rewirable
            label, style, sort_order, revision = edge.label, edge.style, edge.sort_order, edge.revision
        else:
            edge_id = edge["id"]
            model_object_id = edge.get("model_object_id")
            source_node_id = edge.get("source_node_id")
            target_node_id = edge.get("target_node_id")
            source_value, target_value = edge.get("source"), edge.get("target")
            waypoints, routing = edge.get("waypoints"), edge.get("routing")
            directed, rewirable = edge.get("directed"), edge.get("rewirable")
            label, style = edge.get("label", ""), edge.get("style") or {}
            sort_order, revision = edge["sort_order"], edge["revision"]
        source = None if source_value == {"port": "right"} else source_value
        target = None if target_value == {"port": "left"} else target_value
        extras = _trim_paint_tuple([
            source,
            target,
            waypoints or None,
            None if routing == "smoothstep" else routing,
            False if directed is False else None,
            False if rewirable is False else None,
        ])
        packed_edges.append(_trim_paint_tuple([
            edge_id,
            model_object_id,
            node_indexes.get(source_node_id),
            node_indexes.get(target_node_id),
            label,
            _paint_dictionary_index(
                {key: style[key] for key in PAINT_EDGE_STYLE_FIELDS if key in style},
                edge_styles,
                edge_style_indexes,
            ),
            sort_order,
            revision,
            extras or None,
        ]))

    access = result.get("access") or {}
    permission_codes = {"none": 0, "view": 1, "edit": 2}
    result.update({
        "paintFormat": "tuple-v1",
        "nodeTypes": node_types,
        "nodeStyles": node_styles,
        "edgeStyles": edge_styles,
        "nodes": packed_nodes,
        "edges": packed_edges,
        "detailsDeferred": [
            node_indexes[node_id] for node_id in result.get("detailsDeferred", []) if node_id in node_indexes
        ],
        "contentLinksDeferred": [
            node_indexes[node_id] for node_id in result.get("contentLinksDeferred", []) if node_id in node_indexes
        ],
        "access": {
            "board": access.get("board", "none"),
            "modelObjects": [
                [model_object_id, permission_codes.get(permission, 0)]
                for model_object_id, permission in (access.get("modelObjects") or {}).items()
            ],
        },
    })
    return result


async def load_paint_nodes(
    session: AsyncSession,
    board_id: UUID,
) -> tuple[list[CanvasNode], dict[UUID, dict[str, Any]], dict[UUID, dict[str, Any]]]:
    """Load paint geometry without opening deferred DBML JSON documents.

    DBML nodes can contain multi-megabyte editor state in their payload and style
    columns. PostgreSQL must de-TOAST the complete JSON value even when only one
    key is projected, so touching those columns made first paint scale with the
    editor document instead of the visible canvas. Labels and geometry are stored
    separately and are sufficient for the initial, interactive representation;
    the existing details endpoint hydrates DBML payloads and styles immediately
    after first paint.
    """
    statement = select(CanvasNode).options(load_only(
        CanvasNode.id,
        CanvasNode.model_object_id,
        CanvasNode.board_id,
        CanvasNode.source_model_object_id,
        CanvasNode.node_type,
        CanvasNode.x,
        CanvasNode.y,
        CanvasNode.width,
        CanvasNode.height,
        CanvasNode.label,
        CanvasNode.layer_index,
        CanvasNode.lift,
        CanvasNode.parent_node_id,
        CanvasNode.locked,
        CanvasNode.hidden,
        CanvasNode.sort_order,
        CanvasNode.revision,
    )).where(
        CanvasNode.board_id == board_id,
        CanvasNode.deleted_at.is_(None),
    ).order_by(CanvasNode.sort_order)
    nodes = list(await session.scalars(statement))
    payloads: dict[UUID, dict[str, Any]] = {node.id: {} for node in nodes}
    styles: dict[UUID, dict[str, Any]] = {node.id: {} for node in nodes}

    generic_rows = (await session.execute(select(CanvasNode.id, CanvasNode.payload, CanvasNode.style).where(
        CanvasNode.board_id == board_id,
        CanvasNode.deleted_at.is_(None),
        CanvasNode.node_type.not_in(PAINT_GENERIC_NODE_TYPES_EXCLUDED),
    ))).all()
    for row in generic_rows:
        payloads[row.id] = row.payload if isinstance(row.payload, dict) else {}
        styles[row.id] = row.style if isinstance(row.style, dict) else {}

    database_ids = [node.id for node in nodes if node.node_type == "dbmlDatabase"]
    if database_ids:
        payload_keys = PAINT_DBML_PAYLOAD_FIELD_ORDER["dbmlDatabase"]
        database_rows = (await session.execute(select(
            CanvasNode.id,
            *(CanvasNode.style[key].label(f"style_{index}") for index, key in enumerate(PAINT_DBML_DATABASE_STYLE_FIELDS)),
            *(CanvasNode.payload[key].label(f"payload_{index}") for index, key in enumerate(payload_keys)),
        ).where(CanvasNode.id.in_(database_ids)))).all()
        for row in database_rows:
            values = row._mapping
            styles[row.id] = {
                key: values[f"style_{index}"]
                for index, key in enumerate(PAINT_DBML_DATABASE_STYLE_FIELDS)
                if values[f"style_{index}"] is not None
            }
            payloads[row.id] = {
                key: values[f"payload_{index}"]
                for index, key in enumerate(payload_keys)
                if values[f"payload_{index}"] is not None
            }
    return nodes, payloads, styles


def canvas_item_ack(item: CanvasNode | CanvasEdge) -> dict[str, Any]:
    return model_dict(item, "id", "model_object_id", "revision")


def geometry_only_node_operations(operations: list[Any]) -> bool:
    return all(
        operation.entity == "node"
        and operation.action == "update"
        and operation.id is not None
        and bool(operation.data)
        and set(operation.data).issubset(GEOMETRY_NODE_FIELDS)
        for operation in operations
    )


_BOARD_COPY_SUFFIX = re.compile(r"^(?P<base>.*) \((?P<number>[1-9][0-9]*)\)$")


def _duplicate_board_name(source_name: str, existing_names: list[str]) -> str:
    """Return the next human-readable copy name, bounded by Board.name."""

    match = _BOARD_COPY_SUFFIX.fullmatch(source_name)
    base = (match.group("base") if match else source_name).rstrip()
    existing = {name.casefold() for name in existing_names}
    number = int(match.group("number")) if match else 0
    while True:
        number += 1
        suffix = f" ({number})"
        candidate = f"{base[: 200 - len(suffix)].rstrip()}{suffix}"
        if candidate.casefold() not in existing:
            return candidate


def _remap_canvas_node_ids(value: Any, node_ids: dict[str, str]) -> Any:
    """Deep-copy JSON data while replacing references to copied canvas nodes."""

    if isinstance(value, str):
        return node_ids.get(value, value)
    if isinstance(value, list):
        return [_remap_canvas_node_ids(item, node_ids) for item in value]
    if isinstance(value, dict):
        return {
            node_ids.get(key, key): _remap_canvas_node_ids(item, node_ids)
            for key, item in value.items()
        }
    return deepcopy(value)


def _bpmn_process_memberships(nodes: list[CanvasNode]) -> dict[UUID, set[UUID]]:
    """Return every BPMN process root and its complete attached subtree."""

    roots = [node for node in nodes if node.node_type == "bpmnContainer"]
    memberships: dict[UUID, set[UUID]] = {root.id: {root.id} for root in roots}
    for root in roots:
        changed = True
        while changed:
            changed = False
            for node in nodes:
                if node.id in memberships[root.id]:
                    continue
                payload = node.payload if isinstance(node.payload, dict) else {}
                if (
                    node.parent_node_id in memberships[root.id]
                    or str(payload.get("bpmn_process_container_id") or "") == str(root.id)
                ):
                    memberships[root.id].add(node.id)
                    changed = True
    return memberships


async def _copy_direct_access_policy(
    session: AsyncSession,
    *,
    project_id: UUID,
    resource_type: str,
    source_id: UUID,
    target_id: UUID,
    actor_id: UUID,
) -> None:
    """Copy only an explicit policy; inherited access remains inherited."""

    source_policy = await session.scalar(select(ContentAccessPolicy).where(
        ContentAccessPolicy.project_id == project_id,
        ContentAccessPolicy.resource_type == resource_type,
        ContentAccessPolicy.resource_id == source_id,
    ))
    if source_policy is None:
        return
    target_policy = ContentAccessPolicy(
        project_id=project_id,
        resource_type=resource_type,
        resource_id=target_id,
        created_by_id=actor_id,
        updated_by_id=actor_id,
    )
    session.add(target_policy)
    await session.flush()
    grants = list(await session.scalars(select(ContentAccessGrant).where(
        ContentAccessGrant.policy_id == source_policy.id,
    )))
    session.add_all([
        ContentAccessGrant(
            policy_id=target_policy.id,
            user_id=grant.user_id,
            permission=grant.permission,
        )
        for grant in grants
    ])


def _bpmn_semantic_key(node: CanvasNode) -> str:
    payload = node.payload if isinstance(node.payload, dict) else {}
    return str(payload.get("bpmn_semantic_key") or node.id)


async def accessible_board(session: AsyncSession, board_id: UUID, user: User, minimum: str = "viewer") -> Board:
    board = await session.get(Board, board_id)
    if not board or board.deleted_at:
        raise HTTPException(status_code=404, detail="Board not found")
    await require_content_permission(
        session,
        board.project_id,
        user,
        "board",
        board.id,
        "edit" if minimum != "viewer" else "view",
    )
    return board


@router.post("", status_code=201)
async def create_board(
    payload: BoardCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, payload.project_id, user, "administrator")
    project = await session.scalar(
        select(Project)
        .where(Project.id == payload.project_id, Project.deleted_at.is_(None))
        .with_for_update()
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    board = Board(project_id=payload.project_id, name=payload.name, camera={}, layers=[])
    session.add(board)
    await session.flush()
    sequence = await next_project_sequence(session, board.project_id)
    result = board_view(board)
    await session.commit()
    await connections.broadcast(board.project_id, {"type": "board.operations.committed", "projectId": str(board.project_id), "projectSequence": sequence, "actorId": str(user.id), "board": result})
    await session.refresh(board)
    return result


@router.get("/{board_id}/duplicate-options")
async def board_duplicate_options(
    board_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    source = await accessible_board(session, board_id, user, "editor")
    roots = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == source.id,
        CanvasNode.node_type == "bpmnContainer",
        CanvasNode.deleted_at.is_(None),
    ).order_by(CanvasNode.sort_order)))
    process_object_ids = {
        root.model_object_id for root in roots if root.model_object_id is not None
    }
    governed_ids = set(await session.scalars(select(BpmnDefinition.process_model_object_id).where(
        BpmnDefinition.project_id == source.project_id,
        BpmnDefinition.process_model_object_id.in_(process_object_ids),
    ))) if process_object_ids else set()
    return {
        "has_bpmn": bool(roots),
        "processes": [
            {
                "id": str(root.id),
                "name": str((root.label or {}).get("text") or "BPMN process"),
                "governed": root.model_object_id in governed_ids,
            }
            for root in roots
        ],
        "modes": ["independent", "linked", "exclude"] if roots else ["independent"],
    }


@router.post("/{board_id}/duplicate", status_code=201)
async def duplicate_board(
    board_id: UUID,
    payload: BoardDuplicate | None = None,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    source = await accessible_board(session, board_id, user, "editor")
    bpmn_mode = payload.bpmn_mode if payload is not None else "independent"
    await session.execute(
        select(Project.id).where(Project.id == source.project_id).with_for_update()
    )
    source = await session.scalar(
        select(Board)
        .where(Board.id == board_id, Board.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Board not found")

    source_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == source.id,
        CanvasNode.deleted_at.is_(None),
    ).order_by(CanvasNode.sort_order)))
    source_edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == source.id,
        CanvasEdge.deleted_at.is_(None),
    ).order_by(CanvasEdge.sort_order)))
    process_memberships = _bpmn_process_memberships(source_nodes)
    process_node_ids = {
        node_id for member_ids in process_memberships.values() for node_id in member_ids
    }
    process_root_by_node_id = {
        node_id: root_id
        for root_id, member_ids in process_memberships.items()
        for node_id in member_ids
    }
    process_roots = {
        node.id: node for node in source_nodes if node.id in process_memberships
    }
    process_object_ids = {
        root.model_object_id
        for root in process_roots.values()
        if root.model_object_id is not None
    }
    source_definitions = list(await session.scalars(select(BpmnDefinition).where(
        BpmnDefinition.project_id == source.project_id,
        BpmnDefinition.process_model_object_id.in_(process_object_ids),
    ))) if process_object_ids else []
    definition_by_model_object_id = {
        definition.process_model_object_id: definition
        for definition in source_definitions
    }

    existing_names = list(await session.scalars(select(Board.name).where(
        Board.project_id == source.project_id,
        Board.deleted_at.is_(None),
    )))
    node_ids = {str(node.id): str(uuid4()) for node in source_nodes}
    duplicate = Board(
        project_id=source.project_id,
        folder_id=source.folder_id,
        name=_duplicate_board_name(source.name, existing_names),
        camera=_remap_canvas_node_ids(source.camera, node_ids),
        layers=_remap_canvas_node_ids(source.layers, node_ids),
        revision=0,
    )
    session.add(duplicate)
    await session.flush()
    await _copy_direct_access_policy(
        session,
        project_id=source.project_id,
        resource_type="board",
        source_id=source.id,
        target_id=duplicate.id,
        actor_id=user.id,
    )

    model_object_ids_to_clone: set[UUID] = set()
    if bpmn_mode == "independent":
        model_object_ids_to_clone.update(
            node.model_object_id
            for node in source_nodes
            if node.id in process_node_ids and node.model_object_id is not None
        )
        model_object_ids_to_clone.update(
            edge.model_object_id
            for edge in source_edges
            if edge.model_object_id is not None
            and edge.source_node_id in process_node_ids
            and edge.target_node_id in process_node_ids
            and isinstance(edge.style, dict)
            and edge.style.get("bpmnFlow") is True
        )
    source_model_objects = list(await session.scalars(select(ModelObject).where(
        ModelObject.id.in_(model_object_ids_to_clone),
        ModelObject.deleted_at.is_(None),
    ).order_by(ModelObject.id))) if model_object_ids_to_clone else []
    model_object_ids = {
        str(model_object.id): str(uuid4()) for model_object in source_model_objects
    }
    reference_ids = {**node_ids, **model_object_ids}
    copied_model_objects: dict[UUID, ModelObject] = {}
    for model_object in source_model_objects:
        copied_model_object = ModelObject(
            id=UUID(model_object_ids[str(model_object.id)]),
            project_id=model_object.project_id,
            folder_id=model_object.folder_id,
            object_type=model_object.object_type,
            name=await unique_model_object_name(
                session,
                project_id=model_object.project_id,
                object_type=model_object.object_type,
                name=model_object.name,
            ),
            metadata_values=_remap_canvas_node_ids(
                model_object.metadata_values, reference_ids,
            ),
        )
        session.add(copied_model_object)
        await session.flush()
        copied_model_objects[copied_model_object.id] = copied_model_object
        await _copy_direct_access_policy(
            session,
            project_id=source.project_id,
            resource_type="model_object",
            source_id=model_object.id,
            target_id=copied_model_object.id,
            actor_id=user.id,
        )

    copied_nodes: list[CanvasNode] = []
    copied_node_by_source_id: dict[UUID, CanvasNode] = {}
    for node in source_nodes:
        if bpmn_mode != "independent" and node.id in process_node_ids:
            continue
        copied_node = CanvasNode(
            id=UUID(node_ids[str(node.id)]),
            model_object_id=(
                UUID(model_object_ids[str(node.model_object_id)])
                if node.model_object_id is not None
                and str(node.model_object_id) in model_object_ids
                else node.model_object_id
            ),
            source_model_object_id=(
                UUID(model_object_ids[str(node.source_model_object_id)])
                if node.source_model_object_id is not None
                and str(node.source_model_object_id) in model_object_ids
                else node.source_model_object_id
            ),
            board_id=duplicate.id,
            node_type=node.node_type,
            x=node.x,
            y=node.y,
            width=node.width,
            height=node.height,
            style=_remap_canvas_node_ids(node.style, reference_ids),
            label=_remap_canvas_node_ids(node.label, reference_ids),
            layer_index=node.layer_index,
            lift=node.lift,
            parent_node_id=None,
            locked=node.locked,
            hidden=node.hidden,
            payload=_remap_canvas_node_ids(node.payload, reference_ids),
            editor_source=dbml_editor_source(node.node_type, node.payload),
            sort_order=node.sort_order,
            revision=0,
        )
        copied_nodes.append(copied_node)
        copied_node_by_source_id[node.id] = copied_node

    if bpmn_mode == "linked":
        for root_id, root in process_roots.items():
            link_id = uuid4()
            process_name = str((root.label or {}).get("text") or "BPMN process")
            linked_node = CanvasNode(
                id=UUID(node_ids[str(root_id)]),
                board_id=duplicate.id,
                node_type="icon",
                x=root.x,
                y=root.y,
                width=190,
                height=108,
                style={"fill": "#0c1929", "stroke": "#4f8cff", "textColor": "#e2e8f0"},
                label={"text": process_name, "anchor": "center", "fontSize": 14, "rotation": 0},
                layer_index=root.layer_index,
                lift=0,
                parent_node_id=None,
                locked=False,
                hidden=root.hidden,
                payload={
                    "icon": "◇",
                    "nodeShape": "rounded_rectangle",
                    "boardReference": True,
                    "targetBoardId": str(source.id),
                    "targetBoardName": source.name,
                    CONTENT_LINKS_KEY: [{
                        "id": str(link_id),
                        "label": process_name,
                        "kind": "process",
                        "boardId": str(source.id),
                        "nodeId": str(root.id),
                    }],
                },
                editor_source=None,
                sort_order=root.sort_order,
                revision=0,
            )
            copied_nodes.append(linked_node)
            copied_node_by_source_id[root.id] = linked_node
    session.add_all(copied_nodes)
    await session.flush()

    # Parent links are restored only after every copied node exists. A board's
    # visual sort order is independent of its parent hierarchy, so children can
    # legitimately appear before their parents in source_nodes.
    for source_node in source_nodes:
        copied_node = copied_node_by_source_id.get(source_node.id)
        if copied_node is None or source_node.parent_node_id is None:
            continue
        if source_node.parent_node_id in copied_node_by_source_id:
            copied_node.parent_node_id = UUID(node_ids[str(source_node.parent_node_id)])
    await session.flush()

    copied_edges: list[CanvasEdge] = []
    copied_edge_by_source_id: dict[UUID, CanvasEdge] = {}
    for edge in source_edges:
        source_node_id = edge.source_node_id
        target_node_id = edge.target_node_id
        source_excluded = source_node_id in process_node_ids
        target_excluded = target_node_id in process_node_ids
        if bpmn_mode == "exclude" and (source_excluded or target_excluded):
            continue
        if bpmn_mode == "linked":
            if source_excluded and target_excluded:
                continue
            if source_excluded and source_node_id is not None:
                source_node_id = process_root_by_node_id[source_node_id]
            if target_excluded and target_node_id is not None:
                target_node_id = process_root_by_node_id[target_node_id]
        if (
            source_node_id is not None and str(source_node_id) not in node_ids
        ) or (
            target_node_id is not None and str(target_node_id) not in node_ids
        ):
            continue
        copied_edge = CanvasEdge(
            id=uuid4(),
            model_object_id=(
                UUID(model_object_ids[str(edge.model_object_id)])
                if edge.model_object_id is not None
                and str(edge.model_object_id) in model_object_ids
                else edge.model_object_id
            ),
            board_id=duplicate.id,
            source_node_id=UUID(node_ids[str(source_node_id)]) if source_node_id else None,
            target_node_id=UUID(node_ids[str(target_node_id)]) if target_node_id else None,
            source=_remap_canvas_node_ids(edge.source, reference_ids),
            target=_remap_canvas_node_ids(edge.target, reference_ids),
            waypoints=_remap_canvas_node_ids(edge.waypoints, reference_ids),
            routing=edge.routing,
            style=_remap_canvas_node_ids(edge.style, reference_ids),
            label=edge.label,
            directed=edge.directed,
            rewirable=edge.rewirable,
            sort_order=edge.sort_order,
            revision=0,
        )
        copied_edges.append(copied_edge)
        copied_edge_by_source_id[edge.id] = copied_edge
    session.add_all(copied_edges)
    await session.flush()

    source_placements = list(await session.scalars(select(TimelinePlacement).where(
        TimelinePlacement.board_id == source.id,
    )))
    session.add_all([
        TimelinePlacement(
            board_id=duplicate.id,
            timeline_id=placement.timeline_id,
            canvas_node_id=UUID(node_ids[str(placement.canvas_node_id)]),
        )
        for placement in source_placements
        if placement.canvas_node_id in copied_node_by_source_id
    ])

    if bpmn_mode == "independent":
        for root_id, member_ids in process_memberships.items():
            source_root = process_roots[root_id]
            if source_root.model_object_id is None:
                continue
            source_definition = definition_by_model_object_id.get(source_root.model_object_id)
            copied_process_object_id = model_object_ids.get(str(source_root.model_object_id))
            if source_definition is None or copied_process_object_id is None:
                continue
            copied_process = copied_node_by_source_id[root_id]
            nodes_by_key = {
                _bpmn_semantic_key(source_node): copied_node_by_source_id[source_node.id]
                for source_node in source_nodes
                if source_node.id in member_ids
                and source_node.node_type.startswith("bpmn")
            }
            edges_by_key = {
                str((source_edge.style or {}).get("bpmn_semantic_key") or source_edge.id): copied_edge_by_source_id[source_edge.id]
                for source_edge in source_edges
                if source_edge.id in copied_edge_by_source_id
                and source_edge.source_node_id in member_ids
                and source_edge.target_node_id in member_ids
                and isinstance(source_edge.style, dict)
                and source_edge.style.get("bpmnFlow") is True
            }
            referenced_model_ids = {
                item.model_object_id
                for item in [*nodes_by_key.values(), *edges_by_key.values()]
                if item.model_object_id is not None
            }
            validation_report = deepcopy(source_definition.validation_report)
            validation_report["canvas_state"] = bpmn_canvas_validation_evidence(
                board=duplicate,
                process=copied_process,
                nodes_by_key=nodes_by_key,
                edges_by_key=edges_by_key,
                model_objects_by_id={
                    model_id: copied_model_objects[model_id]
                    for model_id in referenced_model_ids
                },
            )
            session.add(BpmnDefinition(
                project_id=source.project_id,
                process_model_object_id=UUID(copied_process_object_id),
                standard_version=source_definition.standard_version,
                conformance_class=source_definition.conformance_class,
                revision=1,
                semantic_document=deepcopy(source_definition.semantic_document),
                canonical_xml=source_definition.canonical_xml,
                validation_report=validation_report,
                validated_version_id=None,
                updated_by_id=user.id,
            ))

    sequence = await next_project_sequence(session, duplicate.project_id)
    result = board_view(duplicate)
    result.update({
        "bpmn_mode": bpmn_mode,
        "bpmn_process_count": len(process_memberships),
    })
    await session.commit()
    await connections.broadcast(duplicate.project_id, {
        "type": "board.operations.committed",
        "projectId": str(duplicate.project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "board": result,
    })
    return result


@router.patch("/{board_id}")
async def patch_board(
    board_id: UUID,
    payload: BoardPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    board = await accessible_board(session, board_id, user, "editor")
    await session.execute(
        select(Project.id).where(Project.id == board.project_id).with_for_update()
    )
    board = await session.scalar(
        select(Board)
        .where(Board.id == board_id, Board.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise HTTPException(status_code=404, detail="Board not found")
    updates = payload.model_dump(exclude_unset=True)
    if "folder_id" in updates and updates["folder_id"] is not None:
        folder = await session.scalar(select(BoardFolder).where(
            BoardFolder.id == updates["folder_id"],
            BoardFolder.project_id == board.project_id,
        ))
        if folder is None:
            raise HTTPException(status_code=404, detail="Board folder not found")
    for field, value in updates.items():
        if value is None and field != "folder_id":
            continue
        setattr(board, field, value)
    board.revision += 1
    sequence = await next_project_sequence(session, board.project_id)
    result = board_view(board)
    # Return the same project sequence carried by the realtime event. The
    # originating client can then advance its acknowledgement watermark before
    # a delayed WebSocket echo is dispatched on the browser event loop.
    result["projectSequence"] = sequence
    await session.commit()
    await connections.broadcast(board.project_id, {"type": "board.operations.committed", "projectId": str(board.project_id), "projectSequence": sequence, "actorId": str(user.id), "board": result})
    return result


@router.get("/{board_id}/details")
async def get_board_details(
    board_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    board = await accessible_board(session, board_id, user)
    node_count = await session.scalar(select(func.count(CanvasNode.id)).where(
        CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
    )) or 0
    edge_count = await session.scalar(select(func.count(CanvasEdge.id)).where(
        CanvasEdge.board_id == board.id, CanvasEdge.deleted_at.is_(None),
    )) or 0
    return {
        "id": str(board.id),
        "name": board.name,
        "resource_type": "board",
        "usage_count": node_count + edge_count,
    }


@router.delete("/{board_id}", status_code=204)
async def delete_board(
    board_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    board = await accessible_board(session, board_id, user, "administrator")
    await session.execute(
        select(Project.id).where(Project.id == board.project_id).with_for_update()
    )
    board = await session.scalar(
        select(Board)
        .where(Board.id == board_id, Board.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise HTTPException(status_code=404, detail="Board not found")
    from ..table_contracts import contracts
    linked_ids = {
        identifier for contract in await contracts(session, board.project_id)
        for identifier in [
            (contract.metadata_values or {}).get("sourceTableId"),
            *((contract.metadata_values or {}).get("members") or {}).keys(),
        ] if identifier
    }
    if linked_ids:
        placed = await session.scalar(select(CanvasNode.id).where(
            CanvasNode.board_id == board.id,
            CanvasNode.node_type == "dbmlTable", CanvasNode.deleted_at.is_(None),
            CanvasNode.model_object_id.in_([UUID(value) for value in linked_ids]),
        ).limit(1))
        if placed is not None:
            raise HTTPException(status_code=409, detail="Detach shared structure contracts before deleting this board")
    normative_delete_plans = await normative_process_delete_plans(
        session,
        board,
        None,
    )
    deleted_at = datetime.now(timezone.utc)
    await retire_normative_processes(
        session,
        board,
        normative_delete_plans,
        deleted_at=deleted_at,
    )
    board.revision += 1
    board.deleted_at = deleted_at
    sequence = await next_project_sequence(session, board.project_id)
    await session.commit()
    await connections.broadcast(board.project_id, {"type": "entity.deleted", "projectId": str(board.project_id), "projectSequence": sequence, "actorId": str(user.id), "entityType": "board", "entityId": str(board.id)})


@router.post("/{board_id}/snapshot/viewport")
async def get_viewport_snapshot(
    board_id: UUID,
    payload: ViewportSnapshotRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Load a revision-keyed paint chunk without transferring the whole board."""
    board = await accessible_board(session, board_id, user)
    if payload.board_revision != board.revision:
        raise HTTPException(status_code=409, detail={
            "code": "board_revision_conflict",
            "current_revision": board.revision,
        })
    bounds = payload.viewport
    if bounds.right < bounds.left or bounds.bottom < bounds.top:
        raise HTTPException(status_code=422, detail={"code": "invalid_viewport"})
    left, top = bounds.left - payload.overscan, bounds.top - payload.overscan
    right, bottom = bounds.right + payload.overscan, bounds.bottom + payload.overscan
    chunk_key = f"{board.revision}:{left:.2f}:{top:.2f}:{right:.2f}:{bottom:.2f}"
    chunk_id = hashlib.sha256(chunk_key.encode()).hexdigest()[:24]
    if chunk_id in payload.known_chunk_ids:
        return {"revision": board.revision, "chunks": [], "next_cursor": None}

    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id == board.id,
        CanvasNode.deleted_at.is_(None),
        CanvasNode.x <= right,
        CanvasNode.y <= bottom,
        CanvasNode.x + CanvasNode.width >= left,
        CanvasNode.y + CanvasNode.height >= top,
    ).order_by(CanvasNode.sort_order)))
    object_ids = {
        object_id for node in nodes
        for object_id in (node.model_object_id, node.source_model_object_id)
        if object_id is not None
    }
    role = await get_project_role(session, board.project_id, user.id)
    permissions = await effective_model_object_permissions(
        session, board.project_id, user.id, object_ids, role=role,
    ) if object_ids else {}
    visible_nodes = [node for node in nodes if (
        (node.model_object_id is None or permissions.get(node.model_object_id, "none") != "none")
        and (node.source_model_object_id is None or permissions.get(node.source_model_object_id, "none") != "none")
    )]
    visible_ids = {node.id for node in visible_nodes}
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.board_id == board.id,
        CanvasEdge.deleted_at.is_(None),
        or_(CanvasEdge.source_node_id.in_(visible_ids), CanvasEdge.target_node_id.in_(visible_ids)),
    ).order_by(CanvasEdge.sort_order))) if visible_ids else []
    edge_object_ids = {edge.model_object_id for edge in edges if edge.model_object_id is not None}
    edge_permissions = await effective_model_object_permissions(
        session, board.project_id, user.id, edge_object_ids, role=role,
    ) if edge_object_ids else {}
    visible_edges = [edge for edge in edges if edge.model_object_id is None or edge_permissions.get(edge.model_object_id, "none") != "none"]
    return {
        "revision": board.revision,
        "chunks": [{
            "id": chunk_id,
            "bounds": {"left": left, "top": top, "right": right, "bottom": bottom},
            "nodes": [paint_node_view(node, node.payload or {}, node.style or {})[0] for node in visible_nodes],
            "edges": [paint_edge_view(edge) for edge in visible_edges],
        }],
        "next_cursor": None,
    }


@router.get("/{board_id}/snapshot")
async def get_snapshot(
    board_id: UUID,
    response: Response,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
    compact: bool = False,
    projection: Literal["full", "paint"] = "full",
    allow_stale: bool = True,
) -> dict:
    snapshot_started = perf_counter()
    board = await accessible_board(session, board_id, user)
    project_sequence: int | None = None
    paint_cache_key: PaintSnapshotCacheKey | None = None
    if projection == "paint":
        project_sequence = await current_project_sequence(session, board.project_id)
        paint_cache_key = (
            PAINT_SNAPSHOT_CACHE_VERSION,
            board.id,
            user.id,
            board.revision,
            compact,
        )
        cached_snapshot, cache_tier = await cached_paint_snapshot(
            paint_cache_key,
            session=session,
            board=board,
            user=user,
            project_sequence=project_sequence,
            background_tasks=background_tasks,
        )
        if cached_snapshot is not None:
            cache_hit_at = perf_counter()
            response.headers["Server-Timing"] = ", ".join([
                "snapshot_cache;desc=hit;dur=0",
                f"snapshot_cache_tier;desc={cache_tier};dur=0",
                f"snapshot_total;dur={(cache_hit_at - snapshot_started) * 1000:.2f}",
            ])
            return cached_snapshot
        if allow_stale:
            stale_snapshot, stale_cache_tier = await cached_stale_paint_snapshot(
                paint_cache_key,
                session=session,
                board=board,
                user=user,
                project_sequence=project_sequence,
            )
            if stale_snapshot is not None:
                cache_hit_at = perf_counter()
                response.headers["Server-Timing"] = ", ".join([
                    "snapshot_cache;desc=stale;dur=0",
                    f"snapshot_cache_tier;desc={stale_cache_tier};dur=0",
                    f"snapshot_total;dur={(cache_hit_at - snapshot_started) * 1000:.2f}",
                ])
                return stale_snapshot
        nodes, paint_payloads, paint_styles = await load_paint_nodes(session, board.id)
        edges: list[CanvasEdge | PaintEdgeRecord] = await load_paint_edges(session, board.id)
    else:
        nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None)).order_by(CanvasNode.sort_order)))
        paint_payloads = {}
        paint_styles = {}
        edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == board.id, CanvasEdge.deleted_at.is_(None)).order_by(CanvasEdge.sort_order)))
    placements = list(await session.scalars(select(TimelinePlacement).where(TimelinePlacement.board_id == board.id)))
    combined_views = list(await session.scalars(select(CombinedTimelineView).where(CombinedTimelineView.board_id == board.id)))
    combined_view_ids = [item.id for item in combined_views]
    combined_sources = list(await session.scalars(select(CombinedTimelineSource).where(
        CombinedTimelineSource.view_id.in_(combined_view_ids),
    ).order_by(CombinedTimelineSource.view_id, CombinedTimelineSource.sort_order))) if combined_view_ids else []
    combined_links = list(await session.scalars(select(CombinedTimelineActivityLink).where(
        CombinedTimelineActivityLink.view_id.in_(combined_view_ids),
    ))) if combined_view_ids else []
    timeline_ids = list(dict.fromkeys([
        *(placement.timeline_id for placement in placements),
        *(item.timeline_id for item in combined_sources if item.timeline_id),
        *(item.working_timeline_id for item in combined_views if item.working_timeline_id),
    ]))
    timeline_records = list(await session.scalars(select(Timeline).where(Timeline.id.in_(timeline_ids)))) if timeline_ids else []
    loaded_timeline_ids = {timeline.id for timeline in timeline_records}
    missing_timeline_ids = {
        timeline_id for timeline_id in timeline_ids
        if timeline_id not in loaded_timeline_ids
    } | {
        timeline.id for timeline in timeline_records if timeline.deleted_at is not None
    }
    timelines = [timeline for timeline in timeline_records if timeline.deleted_at is None]
    lanes = list(await session.scalars(select(TimelineLane).where(TimelineLane.timeline_id.in_(timeline_ids)).order_by(TimelineLane.sort_order))) if timeline_ids else []
    timeline_tasks = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id.in_(timeline_ids)))) if timeline_ids else []
    timeline_dependencies = list(await session.scalars(select(TimelineDependency).where(TimelineDependency.timeline_id.in_(timeline_ids)))) if timeline_ids else []
    task_ids = [item.task_id for item in timeline_tasks]
    tasks = list(await session.scalars(select(Task).where(Task.id.in_(task_ids), Task.deleted_at.is_(None)))) if task_ids else []
    data_loaded_at = perf_counter()

    # Apply item-folder access inside an otherwise visible board.  This is
    # deliberately performed before serialisation so names, payloads and graph
    # topology belonging to denied items never reach the client.
    snapshot_role = await get_project_role(session, board.project_id, user.id)
    permission_object_ids = {
        object_id
        for object_id in [
            *(node.model_object_id for node in nodes),
            *(node.source_model_object_id for node in nodes),
            *(edge.model_object_id for edge in edges),
            *(timeline.model_object_id for timeline in timelines),
            *(task.model_object_id for task in tasks),
        ]
        if object_id is not None
    }
    object_permissions: dict[UUID, str] = await effective_model_object_permissions(
        session,
        board.project_id,
        user.id,
        permission_object_ids,
        role=snapshot_role,
    )

    async def object_permission(model_object_id: UUID | None) -> str:
        if model_object_id is None:
            return "edit"
        return object_permissions.get(model_object_id, "none")

    target_board_permissions: dict[UUID, str] = {}
    visible_nodes: list[CanvasNode] = []
    for node in nodes:
        if await object_permission(node.model_object_id) == "none":
            continue
        if await object_permission(node.source_model_object_id) == "none":
            continue
        payload = paint_payloads.get(node.id, {}) if projection == "paint" else (node.payload if isinstance(node.payload, dict) else {})
        target_board_id = payload.get("targetBoardId") if payload.get("boardReference") is True else None
        if target_board_id:
            try:
                target_id = UUID(str(target_board_id))
                target_board = await session.get(Board, target_id)
            except (TypeError, ValueError):
                target_board = None
                target_id = None
            target_permission = "none"
            if (
                target_id is not None
                and target_board is not None
                and not target_board.deleted_at
                and target_board.project_id == board.project_id
            ):
                target_permission = await effective_permission(
                    session, board.project_id, user.id, "board", target_board.id
                )
            if target_id is not None:
                target_board_permissions[target_id] = target_permission
            if (
                target_board is None
                or target_board.deleted_at
                or target_board.project_id != board.project_id
                or target_permission == "none"
            ):
                continue
        visible_nodes.append(node)
    visible_ids = {node.id for node in visible_nodes}
    changed = True
    while changed:
        changed = False
        next_nodes = []
        for node in visible_nodes:
            if node.parent_node_id and node.parent_node_id not in visible_ids:
                visible_ids.discard(node.id)
                changed = True
            else:
                next_nodes.append(node)
        visible_nodes = next_nodes
    nodes = visible_nodes
    visible_ids = {node.id for node in nodes}
    content_link_payloads = paint_payloads if projection == "paint" else {
        node.id: node.payload for node in nodes if isinstance(node.payload, dict)
    }
    visible_links_by_node, content_link_board_permissions = await _visible_content_links_by_node(
        session,
        project_id=board.project_id,
        user_id=user.id,
        role=snapshot_role,
        values_by_node_id={
            node.id: content_link_payloads.get(node.id, {}).get(CONTENT_LINKS_KEY)
            for node in nodes
            if CONTENT_LINKS_KEY in content_link_payloads.get(node.id, {})
        },
    )
    target_board_permissions.update(content_link_board_permissions)
    edges = [
        edge for edge in edges
        if (edge.source_node_id is None or edge.source_node_id in visible_ids)
        and (edge.target_node_id is None or edge.target_node_id in visible_ids)
        and await object_permission(edge.model_object_id) != "none"
    ]

    visible_timeline_ids = {
        timeline.id for timeline in timelines
        if await object_permission(timeline.model_object_id) != "none"
    }
    visible_combined_view_ids = {item.id for item in combined_views if item.canvas_node_id in visible_ids}
    combined_views = [item for item in combined_views if item.id in visible_combined_view_ids]
    combined_sources = [
        item for item in combined_sources
        if item.view_id in visible_combined_view_ids
        and (item.timeline_id is None or item.timeline_id in visible_timeline_ids or item.timeline_id in missing_timeline_ids)
    ]
    timelines = [timeline for timeline in timelines if timeline.id in visible_timeline_ids]
    placements = [placement for placement in placements if placement.timeline_id in visible_timeline_ids]
    lanes = [lane for lane in lanes if lane.timeline_id in visible_timeline_ids]
    timeline_tasks = [item for item in timeline_tasks if item.timeline_id in visible_timeline_ids]
    visible_tasks = {
        task.id for task in tasks
        if await object_permission(task.model_object_id) != "none"
    }
    tasks = [task for task in tasks if task.id in visible_tasks]
    timeline_tasks = [item for item in timeline_tasks if item.task_id in visible_tasks]
    visible_schedule_ids = {item.id for item in timeline_tasks}
    combined_links = [
        item for item in combined_links
        if item.view_id in visible_combined_view_ids
        and item.copy_timeline_task_id in visible_schedule_ids
        and (
            item.source_timeline_task_id is None
            or item.source_timeline_task_id in visible_schedule_ids
            or item.source_timeline_id in missing_timeline_ids
        )
    ]
    timeline_dependencies = [item for item in timeline_dependencies if item.predecessor_id in visible_schedule_ids and item.successor_id in visible_schedule_ids]
    task_ids = list(visible_tasks)
    assignments = list(await session.scalars(select(TaskAssignment).where(TaskAssignment.task_id.in_(task_ids)))) if task_ids else []
    deliverables = list(await session.scalars(
        select(TaskDeliverable).where(TaskDeliverable.task_id.in_(task_ids)).order_by(TaskDeliverable.task_id, TaskDeliverable.sort_order, TaskDeliverable.id)
    )) if task_ids else []
    process_object_ids = {node.model_object_id for node in nodes if node.model_object_id}
    bpmn_definitions = list(await session.scalars(select(BpmnDefinition).where(
        BpmnDefinition.project_id == board.project_id,
        BpmnDefinition.process_model_object_id.in_(process_object_ids),
    ).order_by(BpmnDefinition.created_at))) if process_object_ids else []
    permissions_loaded_at = perf_counter()
    nodes_by_id = {node.id: node for node in nodes}
    bpmn_definition_views: list[dict[str, Any]] = []
    bpmn_participant_names: dict[UUID, str] = {}
    for item in bpmn_definitions:
        semantic_document, normative_authority = compact_bpmn_semantic_document(item)
        process_document = (item.semantic_document or {}).get("process") or {}
        participant_name = str(
            process_document.get("primary_participant_name")
            or ""
        ).strip()
        if participant_name:
            bpmn_participant_names[item.process_model_object_id] = participant_name
        bpmn_definition_views.append({
            "id": str(item.id),
            "processModelObjectId": str(item.process_model_object_id),
            "standardVersion": item.standard_version,
            "conformanceClass": item.conformance_class,
            "revision": item.revision,
            "semanticDocument": {} if compact or projection == "paint" else semantic_document,
            "normativeAuthority": normative_authority,
            "canonicalXml": "" if compact or projection == "paint" else item.canonical_xml,
            "validationReport": {} if projection == "paint" else item.validation_report,
            "validatedVersionId": str(item.validated_version_id) if item.validated_version_id else None,
            "updatedAt": item.updated_at.isoformat(),
        })
    node_values = []
    deferred_node_ids: list[str] = []
    for item in nodes:
        if projection == "paint":
            value, deferred = paint_node_view(
                item,
                paint_payloads.get(item.id, {}),
                paint_styles.get(item.id, {}),
                visible_links=visible_links_by_node.get(item.id, []),
            )
            if deferred or item.model_object_id is not None or item.node_type in PAINT_DBML_PAYLOAD_FIELDS:
                deferred_node_ids.append(str(item.id))
        else:
            value = node_view(item)
        if item.node_type == "bpmnContainer" and item.model_object_id in bpmn_participant_names:
            value["payload"] = {
                **(value.get("payload") or {}),
                "bpmn_participant_name": bpmn_participant_names[item.model_object_id],
            }
        if compact and projection != "paint" and item.node_type == "dbmlDatabase" and isinstance(value.get("payload"), dict):
            compact_payload = dict(value["payload"])
            compact_payload.pop("dbmlVersions", None)
            if compact_payload.get("dbmlContent") == compact_payload.get("dbmlAppliedContent"):
                compact_payload.pop("dbmlContent", None)
            value["payload"] = compact_payload
        if isinstance(value.get("payload"), dict) and CONTENT_LINKS_KEY in value["payload"]:
            value["payload"] = {
                **value["payload"],
                CONTENT_LINKS_KEY: visible_links_by_node.get(item.id, []),
            }
        node_values.append(value)
    model_object_placements = [item for item in node_values if item["node_semantics"] == "model_object_placement"]
    canvas_annotations = [item for item in node_values if item["node_semantics"] == "canvas_annotation"]
    invalid_hybrid_nodes = [item for item in node_values if item["node_semantics"] == "invalid_hybrid"]
    board_permission = await effective_permission(
        session, board.project_id, user.id, "board", board.id
    )
    result = {
        "projectSequence": project_sequence if project_sequence is not None else await current_project_sequence(session, board.project_id),
        "board": board_view(board),
        "nodes": node_values,
        "edges": edges if projection == "paint" else [edge_view(item) for item in edges],
        "timelinePlacements": [model_dict(item, "id", "board_id", "timeline_id", "canvas_node_id") for item in placements],
        "timelines": [model_dict(item, "id", "model_object_id", "project_id", "name", "range_start", "range_end", "display_config", "revision") for item in timelines],
        "lanes": [model_dict(item, "id", "timeline_id", "parent_id", "label", "sort_order", "sibling_order", "collapsed", "base_height") for item in lanes],
        "timelineTasks": [model_dict(item, "id", "timeline_id", "task_id", "parent_id", "sibling_order", "lane_id", "stack_index", "start_date", "finish_date", "revision") for item in timeline_tasks],
        "timelineDependencies": [model_dict(item, "id", "timeline_id", "predecessor_id", "successor_id", "dependency_type", "lag_days") for item in timeline_dependencies],
        "combinedTimelineViews": [model_dict(item, "id", "project_id", "board_id", "canvas_node_id", "name", "mode", "working_timeline_id", "hierarchy_filter", "grid_frequency", "range_start", "range_end", "revision") for item in combined_views],
        "combinedTimelineSources": [model_dict(item, "id", "view_id", "timeline_id", "timeline_name", "sort_order") for item in combined_sources],
        "combinedTimelineActivityLinks": [model_dict(item, "id", "view_id", "source_timeline_id", "source_timeline_task_id", "copy_timeline_task_id", "source_timeline_name", "source_lane_label", "source_task_revision") for item in combined_links],
        "tasks": [
            model_dict(item, "id", "model_object_id", "project_id", "title", "description", "status", "progress", "is_milestone", "metadata_values", "deliverables_revision")
            if projection != "paint"
            else {
                **model_dict(item, "id", "model_object_id", "project_id", "title", "status", "progress", "is_milestone", "deliverables_revision"),
                "description": "",
                "metadata_values": {},
            }
            for item in tasks
        ],
        "assignments": [model_dict(item, "id", "task_id", "user_id", "subject_key", "subject_label", "responsibility") for item in assignments],
        "taskDeliverables": [] if projection == "paint" else [deliverable_view(item) for item in deliverables],
        "bpmnDefinitions": bpmn_definition_views,
        "access": {
            "board": board_permission,
            "modelObjects": {str(key): value for key, value in object_permissions.items()},
        },
    }
    if projection == "paint":
        result.update({
            "projection": "paint",
            "detailsDeferred": deferred_node_ids,
            "contentLinksDeferred": [],
        })
    elif compact and bpmn_definitions:
        deferred_process_ids = {definition.process_model_object_id for definition in bpmn_definitions}
        result["detailsDeferred"] = [
            str(node.id) for node in nodes if node.model_object_id in deferred_process_ids
        ]
    if not compact and projection != "paint":
        result.update({
            "modelObjectPlacements": model_object_placements,
            "canvasAnnotations": canvas_annotations,
            "stockCanvasItems": [
                item for item in canvas_annotations
                if isinstance(item.get("payload"), dict) and item["payload"].get("canvasStockItem") is True
            ],
            "invalidHybridNodes": invalid_hybrid_nodes,
            "relationships": relationship_views(edges, nodes_by_id, {board.id: board}),
        })
    if projection == "paint":
        result = pack_paint_snapshot(result)
        if paint_cache_key is not None:
            permission_board_ids = {board.id, *target_board_permissions}
            await cache_paint_snapshot(
                paint_cache_key,
                result,
                permission_model_object_ids=permission_object_ids,
                permission_board_ids=permission_board_ids,
                permission_signature=paint_permission_signature(
                    snapshot_role,
                    object_permissions,
                    {board.id: board_permission, **target_board_permissions},
                ),
                background_tasks=background_tasks,
            )
    serialized_at = perf_counter()
    response.headers["Server-Timing"] = ", ".join([
        f"snapshot_db;dur={(data_loaded_at - snapshot_started) * 1000:.2f}",
        f"snapshot_permissions;dur={(permissions_loaded_at - data_loaded_at) * 1000:.2f}",
        f"snapshot_serialize;dur={(serialized_at - permissions_loaded_at) * 1000:.2f}",
        f"snapshot_total;dur={(serialized_at - snapshot_started) * 1000:.2f}",
    ])
    return result


@router.get("/{board_id}/snapshot/background-full", include_in_schema=False)
async def get_background_snapshot(
    board_id: UUID,
    response: Response,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Run the guarded compatibility snapshot outside the interactive API process."""
    return await get_snapshot(
        board_id,
        response,
        background_tasks,
        session,
        user,
        compact=True,
        projection="full",
    )


@router.get("/{board_id}/snapshot/background-paint", include_in_schema=False)
async def get_background_paint_snapshot(
    board_id: UUID,
    response: Response,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Rebuild the current paint revision on the isolated hydration service."""
    return await get_snapshot(
        board_id,
        response,
        background_tasks,
        session,
        user,
        projection="paint",
        allow_stale=False,
    )


@router.post("/{board_id}/snapshot/background-details", include_in_schema=False)
@router.post("/{board_id}/snapshot/details")
async def get_snapshot_details(
    board_id: UUID,
    payload: BoardSnapshotDetailsRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    """Hydrate editor-only node data without rebuilding the complete board snapshot."""
    details_started = perf_counter()
    board = await accessible_board(session, board_id, user)
    if board.revision != payload.board_revision:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "board_revision_conflict",
                "current_revision": board.revision,
            },
        )

    requested_ids = set(payload.node_ids)
    nodes_by_id: dict[UUID, CanvasNode] = {}
    pending_ids = set(requested_ids)
    for _depth in range(12 if payload.include_ancestors else 1):
        if not pending_ids:
            break
        statement = select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.id.in_(pending_ids),
            CanvasNode.deleted_at.is_(None),
        )
        if payload.detail_level == "essential":
            # Selected DBML editors need their source immediately, but their
            # saved multi-view canvas layouts can be hundreds of kilobytes and
            # are not used by the editor. Avoid opening that separate TOASTed
            # style value on the latency-critical request; the immediate
            # complete follow-up restores it before background buffering.
            statement = statement.options(load_only(*(
                getattr(CanvasNode, field)
                for field in {
                    "id", "model_object_id", "board_id", "revision", "editor_source",
                    *(NODE_FIELDS - {"payload", "style"}),
                }
            )))
        loaded = list(await session.scalars(statement))
        pending_ids = set()
        for node in loaded:
            nodes_by_id[node.id] = node
            if payload.include_ancestors and node.parent_node_id and node.parent_node_id not in nodes_by_id:
                pending_ids.add(node.parent_node_id)
    nodes = list(nodes_by_id.values())
    essential_styles: dict[UUID, dict[str, Any]] = {}
    essential_payloads: dict[UUID, dict[str, Any]] = {}
    if payload.detail_level == "essential":
        non_database_nodes = [node for node in nodes if node.node_type != "dbmlDatabase"]
        non_database_node_types = {node.id: node.node_type for node in non_database_nodes}
        if non_database_nodes:
            for row in (await session.execute(select(
                CanvasNode.id,
                CanvasNode.payload,
                CanvasNode.style,
            ).where(
                    CanvasNode.board_id == board.id,
                    CanvasNode.id.in_([node.id for node in non_database_nodes]),
                    CanvasNode.deleted_at.is_(None),
                ))).all():
                essential_payloads[row.id] = row.payload if isinstance(row.payload, dict) else {}
                if not non_database_node_types[row.id].startswith("dbml"):
                    essential_styles[row.id] = row.style if isinstance(row.style, dict) else {}

        # The authoritative editor source is mirrored into its own deferred
        # TEXT column. Reading that value avoids opening and decoding the root
        # node's multi-megabyte JSON history on the latency-critical request.
        # The paint payload already contains display metadata; the client
        # merges this source-only essential projection.
        database_nodes = [node for node in nodes if node.node_type == "dbmlDatabase"]
        fallback_database_ids: list[UUID] = []
        for node in database_nodes:
            if node.editor_source is None:
                fallback_database_ids.append(node.id)
            else:
                essential_payloads[node.id] = {"dbmlAppliedContent": node.editor_source}
        if fallback_database_ids:
            for row in (await session.execute(select(
                CanvasNode.id,
                CanvasNode.payload,
            ).where(
                CanvasNode.board_id == board.id,
                CanvasNode.id.in_(fallback_database_ids),
                CanvasNode.deleted_at.is_(None),
            ))).all():
                essential_payloads[row.id] = row.payload if isinstance(row.payload, dict) else {}
    nodes_loaded_at = perf_counter()
    role = await get_project_role(session, board.project_id, user.id)
    permission_ids = {
        object_id
        for node in nodes
        for object_id in (node.model_object_id, node.source_model_object_id)
        if object_id is not None
    }
    permissions = await effective_model_object_permissions(
        session,
        board.project_id,
        user.id,
        permission_ids,
        role=role,
    )
    visible_nodes = [
        node for node in nodes
        if (node.model_object_id is None or permissions.get(node.model_object_id) != "none")
        and (node.source_model_object_id is None or permissions.get(node.source_model_object_id) != "none")
    ]
    permissions_loaded_at = perf_counter()

    node_values: list[dict[str, Any]] = []
    for node in sorted(visible_nodes, key=lambda item: item.sort_order):
        essential = payload.detail_level == "essential"
        value = detail_node_view(
            node,
            essential=essential,
            style_override=(essential_styles.get(node.id, {}) if essential else None),
            payload_override=(essential_payloads.get(node.id, {}) if essential else None),
        )
        if isinstance(value.get("payload"), dict) and CONTENT_LINKS_KEY in value["payload"]:
            value["payload"] = {
                **value["payload"],
                CONTENT_LINKS_KEY: await visible_content_links(
                    session,
                    project_id=board.project_id,
                    user_id=user.id,
                    value=value["payload"].get(CONTENT_LINKS_KEY),
                ),
            }
        node_values.append(value)

    process_object_ids = {node.model_object_id for node in visible_nodes if node.model_object_id}
    definitions = list(await session.scalars(select(BpmnDefinition).where(
        BpmnDefinition.project_id == board.project_id,
        BpmnDefinition.process_model_object_id.in_(process_object_ids),
    ).order_by(BpmnDefinition.created_at))) if process_object_ids else []
    definition_values = []
    for definition in definitions:
        semantic_document, normative_authority = compact_bpmn_semantic_document(definition)
        definition_values.append({
            "id": str(definition.id),
            "processModelObjectId": str(definition.process_model_object_id),
            "standardVersion": definition.standard_version,
            "conformanceClass": definition.conformance_class,
            "revision": definition.revision,
            "semanticDocument": semantic_document,
            "normativeAuthority": normative_authority,
            "canonicalXml": definition.canonical_xml,
            "validationReport": definition.validation_report,
            "validatedVersionId": str(definition.validated_version_id) if definition.validated_version_id else None,
            "updatedAt": definition.updated_at.isoformat(),
        })

    result = {
        "boardRevision": board.revision,
        "hydration": payload.detail_level,
        "nodes": node_values,
        "bpmnDefinitions": definition_values,
    }
    # This response can contain megabytes of editor-only DBML data. Returning
    # encoded JSON directly avoids FastAPI's second recursive walk over the
    # already JSON-safe ORM projection before Starlette compresses it.
    content = json.dumps(
        result,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    serialized_at = perf_counter()
    server_timing = ", ".join([
        f"details_db;dur={(nodes_loaded_at - details_started) * 1000:.2f}",
        f"details_permissions;dur={(permissions_loaded_at - nodes_loaded_at) * 1000:.2f}",
        f"details_serialize;dur={(serialized_at - permissions_loaded_at) * 1000:.2f}",
        f"details_total;dur={(serialized_at - details_started) * 1000:.2f}",
    ])
    return Response(
        content=content,
        media_type="application/json",
        headers={"Server-Timing": server_timing},
    )


@router.post("/{board_id}/export")
async def export_board_document(
    board_id: UUID,
    payload: dict[str, Any],
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    """Use the same deterministic server renderer as MCP without saving export preferences."""
    board = await accessible_board(session, board_id, user)
    snapshot = await get_snapshot(
        board_id=board_id,
        response=Response(),
        background_tasks=BackgroundTasks(),
        session=session,
        user=user,
    )
    try:
        revision = validate_revision(snapshot, int(payload.get("expected_board_revision", -1)))
        settings = normalize_settings(
            format=str(payload.get("format") or "png"),
            scope=str(payload.get("scope") or "full_canvas"),
            selection_node_ids=payload.get("selection_node_ids"),
            theme=str(payload.get("theme") or "light"),
            max_dimension_px=int(payload.get("max_dimension_px") or 4096),
            include_hidden_layers=bool(payload.get("include_hidden_layers", False)),
            background_color=payload.get("background_color"),
            resolution=int(payload.get("resolution") or 2),
            transparent_background=bool(payload.get("transparent_background", False)),
            page_size=str(payload.get("page_size") or "a4"),
            orientation=str(payload.get("orientation") or "landscape"),
            pdf_layout=str(payload.get("pdf_layout") or "fit"),
            document_title=payload.get("document_title"),
            author=payload.get("author"),
            header_left=payload.get("header_left"),
            header_centre=payload.get("header_centre"),
            header_right=payload.get("header_right"),
            footer_left=payload.get("footer_left"),
            footer_centre=payload.get("footer_centre"),
            footer_right=payload.get("footer_right"),
            filename=payload.get("filename"),
            include_date=bool(payload.get("include_date", False)),
            include_time=bool(payload.get("include_time", False)),
            include_version=bool(payload.get("include_version", False)),
            date_format=str(payload.get("date_format") or "DD-MMM-YYYY"),
            document_version=payload.get("document_version"),
        )
        artifact = await asyncio.to_thread(render_export, snapshot, settings)
    except BoardExportError as error:
        status = 409 if error.code == "board_revision_conflict" else 413 if error.code in {"artifact_too_large", "board_too_large"} else 422
        raise HTTPException(status_code=status, detail=error.payload()) from None
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_export_settings", "message": "Export settings contain an invalid value"},
        ) from None
    record_project_event(
        session,
        project_id=board.project_id,
        actor_id=user.id,
        event_type="board.export",
        entity_type="board",
        entity_id=board.id,
        source="user",
        data={
            "revision": revision, "format": settings["format"],
            "size": len(artifact.data), "sha256": artifact.sha256,
        },
    )
    await session.commit()
    return Response(
        content=artifact.data,
        media_type=artifact.mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="{artifact.filename}"',
            "X-Costruct-Board-Revision": str(revision),
            "X-Costruct-Renderer-Version": "costruct-canvas-server/1.0.0",
            "X-Content-SHA256": artifact.sha256,
        },
    )


@router.post("/{board_id}/operations")
async def apply_operations(
    board_id: UUID,
    payload: CanvasOperationRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    board = await accessible_board(session, board_id, user, "editor")
    await session.execute(
        select(Project.id).where(Project.id == board.project_id).with_for_update()
    )
    board = await session.scalar(
        select(Board)
        .where(Board.id == board_id, Board.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise HTTPException(status_code=404, detail="Board not found")
    project_role = await require_project_role(session, board.project_id, user, "editor")
    project = await session.scalar(
        select(Project)
        .where(Project.id == board.project_id, Project.deleted_at.is_(None))
        .with_for_update()
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    existing = await session.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user.id,
        IdempotencyRecord.request_id == payload.client_request_id,
        IdempotencyRecord.operation_type == f"board:{board_id}",
    ))
    if existing:
        return existing.result
    operation_nodes, operation_edges = await _load_operation_items(
        session, payload.operations,
    )
    if (
        board.revision == payload.base_revision
        and not await canvas_operations_change_board(
            session,
            board,
            payload.operations,
            nodes_by_id=operation_nodes,
            edges_by_id=operation_edges,
        )
    ):
        result = {
            "clientRequestId": payload.client_request_id,
            "revision": board.revision,
            "projectSequence": await current_project_sequence(session, board.project_id),
            "nodes": [],
            "edges": [],
            "deletedIds": [],
        }
        session.add(IdempotencyRecord(
            user_id=user.id,
            request_id=payload.client_request_id,
            operation_type=f"board:{board_id}",
            result=result,
            expires_at=datetime.now(timezone.utc) + timedelta(days=2),
        ))
        await session.commit()
        return result
    try:
        board = await claim_board_revision(
            session,
            board_id=board_id,
            project_id=board.project_id,
            expected_revision=payload.base_revision,
        )
    except BoardRevisionConflict as conflict:
        # A concurrent exact retry may have committed while this request
        # waited for the conditional revision claim.
        existing = await session.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.user_id == user.id,
                IdempotencyRecord.request_id == payload.client_request_id,
                IdempotencyRecord.operation_type == f"board:{board_id}",
            )
            .execution_options(populate_existing=True)
        )
        if existing:
            return existing.result
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stale_revision",
                "currentRevision": conflict.current_revision,
            },
        ) from None

    if geometry_only_node_operations(payload.operations):
        operation_node_ids = {
            operation.id for operation in payload.operations if operation.id is not None
        }
        geometry_nodes = [
            operation_nodes[node_id]
            for node_id in operation_node_ids
            if node_id in operation_nodes
        ]
        geometry_nodes_by_id = {node.id: node for node in geometry_nodes}
        missing_node_id = next((
            node_id for node_id in operation_node_ids
            if node_id not in geometry_nodes_by_id
            or geometry_nodes_by_id[node_id].board_id != board.id
            or geometry_nodes_by_id[node_id].deleted_at is not None
        ), None)
        if missing_node_id is not None:
            raise HTTPException(
                status_code=422,
                detail={"code": "missing_entity", "id": str(missing_node_id)},
            )

        # Governed BPMN shapes retain the complete root-level authorization and
        # normative checks below. Ordinary canvas and DBML layout changes can be
        # safely applied without loading the rest of the graph.
        geometry_is_ungoverned = all(
            not node.node_type.startswith("bpmn")
            and not (
                isinstance(node.payload, dict)
                and node.payload.get("bpmn_process_container_id")
            )
            for node in geometry_nodes
        )
        if geometry_is_ungoverned:
            protected_object_ids = {
                object_id
                for node in geometry_nodes
                for object_id in (node.model_object_id, node.source_model_object_id)
                if object_id is not None
            }
            if ROLE_LEVEL.get(project_role, -1) < ROLE_LEVEL["administrator"]:
                permissions = await effective_model_object_permissions(
                    session,
                    board.project_id,
                    user.id,
                    protected_object_ids,
                    role=project_role,
                )
                for protected_object_id in protected_object_ids:
                    permission = permissions.get(protected_object_id, "none")
                    if permission == "none":
                        raise HTTPException(status_code=404, detail="Content resource not found")
                    if permission != "edit":
                        raise HTTPException(
                            status_code=403,
                            detail={"code": "content_access_read_only"},
                        )

            changed_nodes: list[CanvasNode] = []
            for operation in payload.operations:
                node = geometry_nodes_by_id[operation.id]
                for key, value in clean_values(operation.data, GEOMETRY_NODE_FIELDS).items():
                    setattr(node, key, value)
                node.revision += 1
                changed_nodes.append(node)
            await session.flush()
            sequence = await next_project_sequence(session, board.project_id)
            result = {
                "clientRequestId": payload.client_request_id,
                "revision": board.revision,
                "projectSequence": sequence,
                "nodes": [canvas_item_ack(item) for item in changed_nodes],
                "edges": [],
                "deletedIds": [],
            }
            session.add(IdempotencyRecord(
                user_id=user.id,
                request_id=payload.client_request_id,
                operation_type=f"board:{board_id}",
                result=result,
                expires_at=datetime.now(timezone.utc) + timedelta(days=2),
            ))
            await session.commit()
            await connections.broadcast(board.project_id, {
                "type": "board.operations.committed",
                "projectId": str(board.project_id),
                "actorId": str(user.id),
                **result,
            })
            return result

    batch = await _load_board_operation_batch(
        session,
        board,
        payload.operations,
        operation_nodes,
        operation_edges,
    )
    normative_delete_plans = await normative_process_delete_plans(
        session,
        board,
        payload.operations,
        live_nodes=batch.live_nodes,
        live_edges=batch.live_edges,
        definitions_by_model_object_id=batch.definitions_by_model_object_id,
    )
    await validate_canvas_parent_operations(
        session,
        board,
        payload.operations,
        current_nodes=batch.live_nodes,
    )

    from ..table_contracts import check_enforced_change, contracts, table_from_node
    needs_table_contracts = any(
        node.node_type.startswith("dbml") for node in batch.live_nodes
    ) or any(
        operation.entity == "node"
        and str((operation.data or {}).get("node_type") or "").startswith("dbml")
        for operation in payload.operations
    )
    table_contracts = (
        await contracts(session, board.project_id) if needs_table_contracts else []
    )
    protected_ids = {
        table_id for contract in table_contracts
        for table_id in [
            (contract.metadata_values or {}).get("sourceTableId"),
            *((contract.metadata_values or {}).get("members") or {}).keys(),
        ] if table_id
    }
    before_tables = {}
    if protected_ids:
        for node in batch.live_nodes:
            if node.node_type != "dbmlTable":
                continue
            if node.model_object_id and str(node.model_object_id) in protected_ids:
                before_tables[str(node.model_object_id)] = table_from_node(node)

    changed_nodes: list[CanvasNode] = []
    changed_edges: list[CanvasEdge] = []
    deleted_ids: list[str] = []
    requires_org_chart_validation = False
    protected_operation_object_ids = {
        object_id
        for operation in payload.operations
        for object_id in (
            getattr(
                batch.nodes_by_id.get(operation.id)
                if operation.entity == "node"
                else batch.edges_by_id.get(operation.id),
                "model_object_id",
                None,
            ),
            getattr(batch.nodes_by_id.get(operation.id), "source_model_object_id", None),
            _optional_uuid(operation.data.get("model_object_id")),
            _optional_uuid(operation.data.get("source_model_object_id")),
        )
        if object_id is not None
    }
    operation_permissions: dict[UUID, str] = (
        await effective_model_object_permissions(
            session,
            board.project_id,
            user.id,
            protected_operation_object_ids,
            role=project_role,
        )
        if ROLE_LEVEL.get(project_role, -1) < ROLE_LEVEL["administrator"]
        else {}
    )
    content_link_permissions = await effective_board_permissions(
        session,
        board.project_id,
        user.id,
        batch.content_link_board_ids,
        role=project_role,
    )
    for operation in payload.operations:
        model = CanvasNode if operation.entity == "node" else CanvasEdge
        fields = (
            NODE_UPDATE_FIELDS
            if operation.entity == "node" and operation.action == "update"
            else NODE_FIELDS if operation.entity == "node" else EDGE_FIELDS
        )
        item = (
            batch.nodes_by_id.get(operation.id)
            if operation.entity == "node"
            else batch.edges_by_id.get(operation.id)
        ) if operation.id else None
        if (
            operation.entity == "node" and operation.action == "delete"
            and isinstance(item, CanvasNode) and item.node_type == "dbmlDatabase"
            and protected_ids
        ):
            linked_child = next((node for node in batch.live_nodes
                if node.node_type == "dbmlTable"
                and node.model_object_id and str(node.model_object_id) in protected_ids
                and str((node.payload or {}).get("dbmlDatabaseId")) == str(item.id)), None)
            if linked_child is not None:
                raise HTTPException(status_code=409, detail="Detach shared structure contracts before deleting this database")
        if operation.entity == "node" and operation.action == "update":
            operation_data = dict(operation.data)
            for object_field in ("payload", "style"):
                patch_field = f"{object_field}_patch"
                if patch_field not in operation_data:
                    continue
                if object_field in operation_data:
                    raise HTTPException(status_code=422, detail={"code": "conflicting_canvas_object_patch", "field": object_field})
                current_value = getattr(item, object_field, {}) if item is not None else {}
                operation_data[object_field] = apply_canvas_object_patch(current_value, operation_data.pop(patch_field), patch_field)
            operation.data = operation_data
        values = clean_values(operation.data, fields)
        protected_object_ids = {
            candidate for candidate in (
                getattr(item, "model_object_id", None),
                getattr(item, "source_model_object_id", None),
                values.get("model_object_id"),
                values.get("source_model_object_id"),
            ) if candidate is not None
        }
        if ROLE_LEVEL.get(project_role, -1) < ROLE_LEVEL["administrator"]:
            for protected_object_id in protected_object_ids:
                try:
                    protected_uuid = UUID(str(protected_object_id))
                except (TypeError, ValueError):
                    raise HTTPException(status_code=422, detail={"code": "invalid_model_object"}) from None
                permission = operation_permissions.get(protected_uuid, "none")
                if permission == "none":
                    raise HTTPException(status_code=404, detail="Content resource not found")
                if permission != "edit":
                    raise HTTPException(status_code=403, detail={"code": "content_access_read_only"})
        roots: dict[str, CanvasNode] = {}
        access_only_root_id: str | None = None

        if operation.entity == "node":
            current_node = item if isinstance(item, CanvasNode) else None
            current_root = await bpmn_process_root(
                session, current_node, nodes_by_id=batch.nodes_by_id,
            )
            if current_root:
                roots[str(current_root.id)] = current_root
            proposed_type = str(values.get("node_type") or (current_node.node_type if current_node else ""))
            proposed_payload = values.get("payload") if isinstance(values.get("payload"), dict) else (current_node.payload if current_node else {})
            proposed_source_id = values.get(
                "source_model_object_id",
                current_node.source_model_object_id if current_node is not None else None,
            )
            validate_ink_node(
                node_type=proposed_type,
                payload=proposed_payload,
                style=values.get("style", current_node.style if current_node else {}),
                width=values.get("width", current_node.width if current_node else None),
                height=values.get("height", current_node.height if current_node else None),
                model_object_id=values.get("model_object_id", current_node.model_object_id if current_node else None),
                source_model_object_id=proposed_source_id,
            )
            if proposed_source_id is not None:
                source_model_object = batch.model_objects_by_id.get(proposed_source_id)
                if (
                    not proposed_type.startswith("bpmn")
                    or proposed_type == "bpmnContainer"
                    or source_model_object is None
                    or source_model_object.deleted_at is not None
                    or source_model_object.project_id != board.project_id
                    or source_model_object.object_type in AESTHETIC_MODEL_OBJECT_TYPES
                    or source_model_object.object_type == "bpmnContainer"
                ):
                    raise HTTPException(status_code=422, detail={"code": "invalid_bpmn_source_reference"})
            stored_links = (
                current_node.payload.get(CONTENT_LINKS_KEY)
                if current_node is not None and isinstance(current_node.payload, dict)
                else None
            )
            # Check links only when this operation adds or changes them. A move, resize or
            # style edit must not fail because links saved under older rules are still on
            # the node; those are corrected when someone edits the links themselves.
            links_changed = (
                isinstance(proposed_payload, dict)
                and CONTENT_LINKS_KEY in proposed_payload
                and (current_node is None or proposed_payload.get(CONTENT_LINKS_KEY) != stored_links)
            )
            if links_changed:
                try:
                    links = canonicalize_content_links(proposed_payload.get(CONTENT_LINKS_KEY))
                    await validate_content_link_targets(
                        session,
                        project_id=board.project_id,
                        user_id=user.id,
                        links=links,
                        boards_by_id=batch.content_link_boards_by_id,
                        nodes_by_id=batch.content_link_nodes_by_id,
                        board_permissions=content_link_permissions,
                    )
                except ValueError as error:
                    raise HTTPException(status_code=422, detail={"code": "invalid_content_links", "message": str(error)}) from None
                proposed_payload = {**proposed_payload, CONTENT_LINKS_KEY: links}
                values["payload"] = proposed_payload
            current_payload = current_node.payload if current_node and isinstance(current_node.payload, dict) else {}
            if (
                current_payload.get("orgChart") is True
                or current_payload.get("orgChartRole") is True
                or proposed_payload.get("orgChart") is True
                or proposed_payload.get("orgChartRole") is True
            ) and (operation.action != "update" or bool({"payload", "parent_node_id"} & set(operation.data))):
                requires_org_chart_validation = True
            proposed_model_object_id = values.get(
                "model_object_id",
                current_node.model_object_id if current_node is not None else operation.data.get("model_object_id"),
            )
            if (
                operation.action == "update"
                and current_node is not None
                and "model_object_id" in values
                and proposed_model_object_id != current_node.model_object_id
            ):
                current_model_object = (
                    batch.model_objects_by_id.get(current_node.model_object_id)
                    if current_node.model_object_id is not None
                    else None
                )
                replacement_model_object = (
                    batch.model_objects_by_id.get(proposed_model_object_id)
                    if proposed_model_object_id is not None
                    else None
                )
                current_is_reference = current_payload.get("modelObjectReference") is True
                proposed_is_reference = proposed_payload.get("modelObjectReference") is True
                replacement_is_valid = bool(
                    replacement_model_object is not None
                    and replacement_model_object.deleted_at is None
                    and replacement_model_object.project_id == board.project_id
                    and replacement_model_object.object_type not in AESTHETIC_MODEL_OBJECT_TYPES
                )
                current_type = current_model_object.object_type if current_model_object else None
                replacement_type = replacement_model_object.object_type if replacement_model_object else None
                compatible_types = (
                    current_type in {"item", "role"} and replacement_type in {"item", "role"}
                ) or (current_type == "linkedRecord" and replacement_type == "linkedRecord")
                clearing_to_annotation = (
                    proposed_model_object_id is None
                    and not proposed_is_reference
                )
                if not clearing_to_annotation and (
                    not current_is_reference or not proposed_is_reference or not replacement_is_valid
                ):
                    raise HTTPException(status_code=422, detail={"code": "invalid_model_object_reference_replacement"})
                if not clearing_to_annotation and not compatible_types:
                    raise HTTPException(status_code=422, detail={"code": "incompatible_model_object_reference_replacement"})
            if (
                operation.action != "delete"
                and proposed_type == "bpmnContainer"
                and proposed_model_object_id is not None
            ):
                try:
                    proposed_model_object_uuid = UUID(str(proposed_model_object_id))
                except (TypeError, ValueError):
                    proposed_model_object_uuid = None
                definition = (
                    batch.definitions_by_model_object_id.get(proposed_model_object_uuid)
                    if proposed_model_object_uuid is not None
                    else None
                )
                is_existing_governed_root = bool(
                    definition is not None
                    and current_node is not None
                    and current_node.node_type == "bpmnContainer"
                    and current_node.model_object_id == proposed_model_object_uuid
                )
                if definition is not None and not is_existing_governed_root:
                    raise HTTPException(
                        status_code=422,
                        detail={"code": "bpmn_definition_projection_ambiguous"},
                    )
            parent_id = values.get("parent_node_id", current_node.parent_node_id if current_node else None)
            if parent_id:
                parent = batch.nodes_by_id.get(parent_id)
                parent_root = await bpmn_process_root(
                    session, parent, nodes_by_id=batch.nodes_by_id,
                )
                if parent_root:
                    roots[str(parent_root.id)] = parent_root
            explicit_root_id = proposed_payload.get("bpmn_process_container_id") if isinstance(proposed_payload, dict) else None
            if explicit_root_id:
                try:
                    explicit_root = batch.nodes_by_id.get(UUID(str(explicit_root_id)))
                except ValueError:
                    explicit_root = None
                if explicit_root and explicit_root.node_type == "bpmnContainer":
                    roots[str(explicit_root.id)] = explicit_root

            if proposed_type == "bpmnContainer" and operation.action != "delete":
                old_access = bpmn_access(current_node)
                new_access = bpmn_access(current_node, proposed_payload)
                access_changed = old_access != new_access
                if access_changed or (operation.action == "create" and new_access["enabled"]):
                    if ROLE_LEVEL.get(project_role, -1) < ROLE_LEVEL["administrator"]:
                        raise HTTPException(status_code=403, detail={"code": "bpmn_control_access_manage_denied"})
                    await validate_bpmn_access(session, board, new_access)
                    non_access_payload_before = dict(current_node.payload or {}) if current_node else {}
                    non_access_payload_after = dict(proposed_payload or {})
                    non_access_payload_before.pop(BPMN_CONTROLS_ACCESS_ATTR, None)
                    non_access_payload_after.pop(BPMN_CONTROLS_ACCESS_ATTR, None)
                    other_changes = operation.action == "create" or non_access_payload_before != non_access_payload_after
                    if current_node:
                        other_changes = other_changes or any(
                            key != "payload" and getattr(current_node, key) != value
                            for key, value in values.items()
                        )
                    if not other_changes and current_node:
                        access_only_root_id = str(current_node.id)
        else:
            current_edge = item if isinstance(item, CanvasEdge) else None
            current_style = current_edge.style if current_edge and isinstance(current_edge.style, dict) else {}
            proposed_style = values.get("style") if isinstance(values.get("style"), dict) else current_style
            if (
                operation.action == "update"
                and current_style.get("orgChartReporting") is True
                and "style" in values
                and proposed_style.get("orgChartReporting") is not True
            ):
                raise HTTPException(status_code=422, detail={"code": "org_chart_reporting_marker_required"})
            if (
                current_style.get("orgChartReporting") is True
                or proposed_style.get("orgChartReporting") is True
            ) and (operation.action != "update" or bool({"source_node_id", "target_node_id", "directed", "style"} & set(operation.data))):
                requires_org_chart_validation = True
            endpoint_ids = {
                current_edge.source_node_id if current_edge else None,
                current_edge.target_node_id if current_edge else None,
                values.get("source_node_id"),
                values.get("target_node_id"),
            }
            for endpoint_id in filter(None, endpoint_ids):
                endpoint = batch.nodes_by_id.get(endpoint_id)
                endpoint_root = await bpmn_process_root(
                    session, endpoint, nodes_by_id=batch.nodes_by_id,
                )
                if endpoint_root:
                    roots[str(endpoint_root.id)] = endpoint_root

        preserve_bpmn_catalogue = False
        governed_bpmn = False
        for root_id, root in roots.items():
            if root_id != access_only_root_id:
                require_bpmn_root_write(root, user)
            canonical_definition = await normative_definition_for_root(
                session, root, definitions_by_model_object_id=batch.definitions_by_model_object_id,
            )
            governed_bpmn = governed_bpmn or canonical_definition is not None
            noncanonical_only = normative_canvas_operation_is_noncanonical_only(operation, item, values)
            if canonical_definition is not None and noncanonical_only and operation.action == "update":
                preserve_bpmn_catalogue = preserve_bpmn_catalogue or (
                    isinstance(item, CanvasNode) and item.node_type.startswith("bpmn")
                    or isinstance(item, CanvasEdge) and (item.style or {}).get("bpmnFlow") is True
                )
            if (
                canonical_definition is not None
                and not (
                    operation.action == "delete"
                    and root.id in normative_delete_plans
                )
                and not noncanonical_only
            ):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "normative_graph_patch_required",
                        "message": (
                            "Canonical BPMN semantic and diagram fields must be "
                            "changed through the normative graph API"
                        ),
                    },
                )

        if operation.action == "create":
            if item is not None and item.board_id == board.id and item.deleted_at is not None:
                # Undo restores this board's original row and identity. A soft
                # deleted ordinary canvas item is not a duplicate creation.
                # Database content and governed BPMN processes keep their
                # specialist paths; canvas-only BPMN shapes restore here.
                original_type = str(getattr(item, "node_type", ""))
                restorable_type = not original_type.startswith("dbml") and (
                    not original_type.startswith("bpmn") or not governed_bpmn
                )
                same_identity = _optional_uuid(operation.data.get("model_object_id")) == item.model_object_id
                linked_object = await session.get(ModelObject, item.model_object_id) if item.model_object_id else None
                linked_available = item.model_object_id is None or (linked_object is not None and linked_object.deleted_at is None and linked_object.project_id == board.project_id)
                if (same_identity and linked_available and restorable_type
                    and (operation.entity != "node" or values.get("node_type") == original_type)):
                    for field, value in values.items():
                        setattr(item, field, value)
                    item.deleted_at = None
                    item.revision += 1
                    (changed_nodes if operation.entity == "node" else changed_edges).append(item)
                    continue
            if item is not None:
                raise HTTPException(status_code=422, detail={"code": "duplicate_entity", "id": str(operation.id)})
            node_payload = values.get("payload") if operation.entity == "node" else None
            stock_item = node_payload if isinstance(node_payload, dict) and node_payload.get("canvasStockItem") is True else None
            annotation_marker = bool(isinstance(node_payload, dict) and (
                node_payload.get("canvasStockItem") is True
                or node_payload.get("canvasAnnotation") is True
                or node_payload.get("projectUserReference") is True
                or node_payload.get("boardReference") is True
            ))
            reference_id = operation.data.get("model_object_id") if operation.entity == "node" else None
            if reference_id:
                try:
                    model_object = batch.model_objects_by_id.get(UUID(str(reference_id)))
                except (TypeError, ValueError):
                    model_object = None
                if (
                    not model_object
                    or model_object.deleted_at is not None
                    or model_object.project_id != board.project_id
                    or model_object.object_type in AESTHETIC_MODEL_OBJECT_TYPES
                ):
                    raise HTTPException(status_code=422, detail={"code": "invalid_model_object_reference"})
                if annotation_marker or not isinstance(node_payload, dict) or node_payload.get("modelObjectReference") is not True:
                    raise HTTPException(status_code=422, detail={"code": "invalid_node_semantics"})
                if proposed_type == "bpmnContainer":
                    definition = batch.definitions_by_model_object_id.get(model_object.id)
                    if definition is not None:
                        raise HTTPException(
                            status_code=422,
                            detail={"code": "bpmn_definition_projection_ambiguous"},
                        )
            else:
                model_object = None
                if operation.entity == "node":
                    if isinstance(node_payload, dict) and node_payload.get("modelObjectReference") is True:
                        raise HTTPException(status_code=422, detail={"code": "model_object_id_required"})
                    object_type = str(values.get("node_type") or "")
                    if not stock_item and object_type not in AESTHETIC_MODEL_OBJECT_TYPES:
                        raw_name = (values.get("label") or {}).get("text")
                        model_object = await create_model_object(
                            session,
                            project_id=board.project_id,
                            object_type=object_type,
                            name=raw_name,
                        )
                        batch.model_objects_by_id[model_object.id] = model_object
                        operation_permissions[model_object.id] = "edit"
                        if values.get("source_model_object_id") is None:
                            values["label"] = {**(values.get("label") or {}), "text": model_object.name}
            if operation.entity == "node" and values.get("node_type") == "dbmlDatabase":
                style = dict(values.get("style") or {})
                style.setdefault("dbmlViewLayouts", {"version": 1, "views": {}})
                values["style"] = style
            item = model(
                id=operation.id or uuid4(),
                model_object_id=model_object.id if model_object else None,
                board_id=board.id,
                **values,
            )
            if isinstance(item, CanvasNode):
                item.editor_source = dbml_editor_source(item.node_type, item.payload)
            session.add(item)
            if isinstance(item, CanvasNode):
                batch.nodes_by_id[item.id] = item
                if item.id in batch.content_link_node_ids:
                    batch.content_link_nodes_by_id[item.id] = item
            else:
                batch.edges_by_id[item.id] = item
        else:
            if item is None or item.board_id != board.id or item.deleted_at is not None:
                raise HTTPException(status_code=422, detail={"code": "missing_entity", "id": str(operation.id)})
            if operation.action == "delete":
                item.deleted_at = datetime.now(timezone.utc)
                model_object = (
                    batch.model_objects_by_id.get(item.model_object_id)
                    if item.model_object_id else None
                )
                if model_object and (
                    model_object.object_type in AESTHETIC_MODEL_OBJECT_TYPES
                    or getattr(item, "node_type", None) in {"dbmlDatabase", "dbmlTableGroup", "dbmlTable"}
                ):
                    model_object.deleted_at = item.deleted_at
                deleted_ids.append(str(item.id))
            else:
                for key, value in clean_values(operation.data, fields).items():
                    setattr(item, key, value)
                if isinstance(item, CanvasNode) and {"node_type", "payload"} & set(values):
                    item.editor_source = dbml_editor_source(item.node_type, item.payload)
                item.revision += 1
                model_object = (
                    batch.model_objects_by_id.get(item.model_object_id)
                    if item.model_object_id else None
                )
                if operation.entity == "node" and {"model_object_id", "payload"} & set(operation.data):
                    proposed_semantics = canvas_node_semantics(item)
                    if proposed_semantics == "invalid_hybrid":
                        raise HTTPException(status_code=422, detail={"code": "invalid_node_semantics"})
                    if proposed_semantics == "canvas_annotation" and item.model_object_id is not None:
                        raise HTTPException(status_code=422, detail={"code": "model_object_id_on_canvas_annotation"})
                item_is_reference = (
                    operation.entity == "node"
                    and isinstance(item.payload, dict)
                    and item.payload.get("modelObjectReference") is True
                )
                source_managed = bool(
                    model_object
                    and model_object.id in batch.source_managed_model_object_ids
                )
                # A visual-only BPMN change cannot rename or retype its
                # catalogue item. Its unique catalogue name can intentionally
                # differ from the canvas label after import or an alias edit.
                if model_object and not source_managed and not item_is_reference and not preserve_bpmn_catalogue and canvas_node_semantics(item) == "model_object_placement":
                    if operation.entity == "node":
                        stock_item = item.payload if isinstance(item.payload, dict) and item.payload.get("canvasStockItem") is True else None
                        model_object.object_type = "item" if stock_item else item.node_type
                        model_object.name = display_name(item.node_type, (item.label or {}).get("text"))
                        if stock_item:
                            model_object.metadata_values = {
                                **(model_object.metadata_values or {}),
                                "stock_item_key": stock_item.get("stockItemKey"),
                                "stock_item_category": stock_item.get("stockItemCategory"),
                                "glyph": stock_item.get("icon"),
                            }
                    else:
                        model_object.object_type = "arrow" if item.directed else "line"
                        model_object.name = display_name(model_object.object_type, item.label)
        if operation.action != "delete":
            (changed_nodes if operation.entity == "node" else changed_edges).append(item)

    await retire_normative_processes(session, board, normative_delete_plans)

    # Definition pinning performs reads that trigger autoflush. Persist new and
    # updated nodes first so edges created in the same batch never reach the
    # database before their endpoint rows.
    await session.flush(changed_nodes)
    await pin_definition_placements(session, board.project_id, changed_nodes)
    await session.flush()
    if before_tables:
        after_tables = {}
        for node in await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.node_type == "dbmlTable",
            CanvasNode.deleted_at.is_(None),
        )):
            if node.model_object_id and str(node.model_object_id) in protected_ids:
                after_tables[str(node.model_object_id)] = table_from_node(node)
        try:
            check_enforced_change(table_contracts, before_tables, after_tables)
        except DomainValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if requires_org_chart_validation:
        live_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.deleted_at.is_(None),
        )))
        live_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        )))
        if policy_error := org_chart_reporting_policy_error(live_nodes, live_edges):
            raise HTTPException(status_code=422, detail={"code": policy_error})
    sequence = await next_project_sequence(session, board.project_id)
    result = {
        "clientRequestId": payload.client_request_id,
        "revision": board.revision,
        "projectSequence": sequence,
        "nodes": [node_view(item) for item in changed_nodes],
        "edges": [edge_view(item) for item in changed_edges],
        "deletedIds": deleted_ids,
    }
    session.add(IdempotencyRecord(
        user_id=user.id,
        request_id=payload.client_request_id,
        operation_type=f"board:{board_id}",
        result=result,
        expires_at=datetime.now(timezone.utc) + timedelta(days=2),
    ))
    await session.commit()
    await connections.broadcast(board.project_id, {
        "type": "board.operations.committed",
        "projectId": str(board.project_id),
        "actorId": str(user.id),
        **result,
    })
    return result


@router.post("/{board_id}/timeline-placements", status_code=201)
async def create_timeline_placement(
    board_id: UUID,
    payload: TimelinePlacementCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    board = await accessible_board(session, board_id, user, "editor")
    await session.execute(
        select(Project.id).where(Project.id == board.project_id).with_for_update()
    )
    board = await session.scalar(
        select(Board)
        .where(Board.id == board_id, Board.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise HTTPException(status_code=404, detail="Board not found")
    if payload.range_start and payload.range_end and payload.range_end < payload.range_start:
        raise HTTPException(status_code=422, detail={"code": "invalid_date_range"})
    model_object = await create_model_object(
        session, project_id=board.project_id,
        object_type="timeline", name=payload.name,
    )
    resolved_name = model_object.name
    timeline = Timeline(
        model_object_id=model_object.id,
        project_id=board.project_id, name=resolved_name, range_start=payload.range_start, range_end=payload.range_end,
        display_config={"mode": "both", "dayWidth": 32, "chartHeight": payload.height},
    )
    session.add(timeline)
    await session.flush()
    count = len(list(await session.scalars(select(CanvasNode.id).where(CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None)))))
    node = CanvasNode(
        model_object_id=model_object.id, board_id=board.id, node_type="timeline", x=payload.x, y=payload.y, width=payload.width, height=payload.height,
        style={"fill": "#ffffff", "stroke": "#94a3b8"}, label={"text": resolved_name, "anchor": "header"},
        payload={"timelineId": str(timeline.id), "displayMode": "both"}, layer_index=payload.layer_index, sort_order=count,
    )
    session.add(node)
    await session.flush()
    placement = TimelinePlacement(board_id=board.id, timeline_id=timeline.id, canvas_node_id=node.id)
    lanes = [
        TimelineLane(timeline_id=timeline.id, label="Planning", sort_order=0),
        TimelineLane(timeline_id=timeline.id, label="Delivery", sort_order=1),
    ]
    session.add_all([placement, *lanes])
    await session.flush()

    task_specs = [
        ("Plan the project", "Example parent activity", "in_progress", 25, False),
        ("Define requirements", "Example child activity", "in_progress", 60, False),
        ("Agree success measures", "Example nested activity", "complete", 100, False),
        ("Deliver the work", "Example parent activity", "not_started", 0, False),
        ("Build first version", "Example child activity", "not_started", 0, False),
        ("Share the outcome", "Example milestone", "not_started", 0, True),
    ]
    task_specs = task_specs if payload.include_demo_items else []
    task_objects = [await create_model_object(session, project_id=board.project_id, object_type="activity", name=title) for title, *_ in task_specs]
    tasks = [
        Task(model_object_id=item_object.id, project_id=board.project_id, title=item_object.name, description=description, status=status, progress=progress, is_milestone=is_milestone)
        for item_object, (title, description, status, progress, is_milestone) in zip(task_objects, task_specs, strict=True)
    ]
    session.add_all(tasks)
    await session.flush()

    sample_start = payload.range_start or ((payload.range_end - timedelta(days=22)) if payload.range_end else datetime.now(timezone.utc).date())
    maximum_offset = max(0, (payload.range_end - sample_start).days) if payload.range_end else 22

    def sample_date(offset: int):
        return sample_start + timedelta(days=min(offset, maximum_offset))

    plan_id = uuid4()
    requirements_id = uuid4()
    delivery_id = uuid4()
    timeline_tasks = [
        TimelineTask(id=plan_id, timeline_id=timeline.id, task_id=tasks[0].id, lane_id=lanes[0].id, parent_id=None, sibling_order=0, stack_index=0, start_date=sample_date(0), finish_date=sample_date(9)),
        TimelineTask(id=requirements_id, timeline_id=timeline.id, task_id=tasks[1].id, lane_id=lanes[0].id, parent_id=plan_id, sibling_order=0, stack_index=1, start_date=sample_date(1), finish_date=sample_date(6)),
        TimelineTask(timeline_id=timeline.id, task_id=tasks[2].id, lane_id=lanes[0].id, parent_id=requirements_id, sibling_order=0, stack_index=2, start_date=sample_date(3), finish_date=sample_date(4)),
        TimelineTask(id=delivery_id, timeline_id=timeline.id, task_id=tasks[3].id, lane_id=lanes[1].id, parent_id=None, sibling_order=1, stack_index=0, start_date=sample_date(8), finish_date=sample_date(22)),
        TimelineTask(timeline_id=timeline.id, task_id=tasks[4].id, lane_id=lanes[1].id, parent_id=delivery_id, sibling_order=0, stack_index=1, start_date=sample_date(10), finish_date=sample_date(18)),
        TimelineTask(timeline_id=timeline.id, task_id=tasks[5].id, lane_id=lanes[1].id, parent_id=delivery_id, sibling_order=1, stack_index=2, start_date=sample_date(21), finish_date=sample_date(21)),
    ] if payload.include_demo_items else []
    session.add_all(timeline_tasks)
    board.revision += 1
    sequence = await next_project_sequence(session, board.project_id)
    await session.commit()
    result = {
        "timeline": model_dict(timeline, "id", "model_object_id", "project_id", "name", "range_start", "range_end", "display_config", "revision"),
        "node": node_view(node), "placement": model_dict(placement, "id", "board_id", "timeline_id", "canvas_node_id"),
        "lane": model_dict(lanes[0], "id", "timeline_id", "parent_id", "label", "sort_order", "sibling_order", "collapsed", "base_height"),
        "lanes": [model_dict(item, "id", "timeline_id", "parent_id", "label", "sort_order", "sibling_order", "collapsed", "base_height") for item in lanes],
        "tasks": [model_dict(item, "id", "model_object_id", "project_id", "title", "description", "status", "progress", "is_milestone", "metadata_values") for item in tasks],
        "timelineTasks": [model_dict(item, "id", "timeline_id", "task_id", "parent_id", "sibling_order", "lane_id", "stack_index", "start_date", "finish_date", "revision") for item in timeline_tasks],
        "revision": board.revision,
    }
    await connections.broadcast(board.project_id, {"type": "timeline.structure.committed", "projectId": str(board.project_id), "projectSequence": sequence, "actorId": str(user.id), **result})
    return result


@router.post("/{board_id}/timeline-placements/{timeline_id}", status_code=201)
async def place_existing_timeline(
    board_id: UUID,
    timeline_id: UUID,
    payload: TimelineReferencePlacementCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Place an existing project timeline on a board after an Explorer drag/drop."""
    board = await accessible_board(session, board_id, user, "editor")
    await session.execute(
        select(Project.id).where(Project.id == board.project_id).with_for_update()
    )
    board = await session.scalar(
        select(Board)
        .where(Board.id == board_id, Board.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise HTTPException(status_code=404, detail="Board not found")
    timeline = await session.scalar(
        select(Timeline)
        .where(Timeline.id == timeline_id, Timeline.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not timeline or timeline.deleted_at or timeline.project_id != board.project_id:
        raise HTTPException(status_code=404, detail="Timeline not found")
    existing = await session.scalar(select(TimelinePlacement).where(
        TimelinePlacement.board_id == board.id,
        TimelinePlacement.timeline_id == timeline.id,
    ))
    if existing:
        raise HTTPException(status_code=409, detail={"code": "timeline_already_placed"})

    count = int(await session.scalar(select(func.count(CanvasNode.id)).where(
        CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
    )) or 0)
    node = CanvasNode(
        model_object_id=timeline.model_object_id,
        board_id=board.id,
        node_type="timeline",
        x=payload.x,
        y=payload.y,
        width=payload.width,
        height=payload.height,
        style={"fill": "#ffffff", "stroke": "#94a3b8"},
        label={"text": timeline.name, "anchor": "header"},
        payload={"timelineId": str(timeline.id), "displayMode": "both"},
        layer_index=payload.layer_index,
        sort_order=count,
    )
    session.add(node)
    await session.flush()
    placement = TimelinePlacement(board_id=board.id, timeline_id=timeline.id, canvas_node_id=node.id)
    session.add(placement)
    board.revision += 1
    sequence = await next_project_sequence(session, board.project_id)
    await session.commit()
    result = {
        "timeline": model_dict(timeline, "id", "model_object_id", "project_id", "name", "range_start", "range_end", "display_config", "revision"),
        "node": node_view(node),
        "placement": model_dict(placement, "id", "board_id", "timeline_id", "canvas_node_id"),
        "revision": board.revision,
    }
    await connections.broadcast(board.project_id, {
        "type": "timeline.structure.committed", "projectId": str(board.project_id),
        "projectSequence": sequence, "actorId": str(user.id), **result,
    })
    return result
