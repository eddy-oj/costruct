from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
import zlib
from copy import deepcopy
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

import orjson
from sqlalchemy import LargeBinary, cast, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .immutable_json import json_fragment
from .models import (
    BpmnDefinition,
    Board,
    BoardFolder,
    CanvasEdge,
    CanvasNode,
    DefinitionPlacementBinding,
    ModelObject,
    ModelObjectFolder,
    Project,
    ProjectDocument,
    ProjectVersion,
    ProjectVersionArtifact,
    ProjectVersionBlob,
    ProjectVersionReview,
    ProjectVersionSubject,
    Task,
    TaskAssignment,
    TaskDeliverable,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelinePlacement,
    TimelineTask,
    User,
    VersionSubjectSignoff,
)
from .content_access import nearest_policy
from .content_access_bulk import effective_board_permissions, effective_model_object_permissions
from .dependencies import ROLE_LEVEL, project_role

logger = logging.getLogger(__name__)

STATE_VERSION = 1
BPMN_AUTHORITY_BLOB_SCHEMA_VERSION = 1
BPMN_AUTHORITY_BLOB_REF = "authority_blob_sha256"
PROJECT_FIELD_BLOB_SCHEMA_VERSION = 1
PROJECT_FIELD_BLOB_REFS = "content_blob_sha256"
PROJECT_FIELD_BLOB_KIND = "project_version_field"
PROJECT_FIELD_BLOB_THRESHOLD = 4_096
BPMN_AUTHORITY_FIELDS = (
    "semantic_document", "canonical_xml", "validation_report",
)
SNAPSHOT_CHAIN_CAP = 500
SNAPSHOT_DIFF_RATIO = 0.8
SNAPSHOT_ACCUMULATED_RATIO = 1.25

SECTION_LABELS = {
    "bpmn_draft_recovery": "Unvalidated canvas edits",
    "project": "Project",
    "model_object_folders": "Folders",
    "board_folders": "Board folders",
    "model_objects": "Items",
    "project_documents": "Documents",
    "bpmn_definitions": "BPMN definitions",
    "boards": "Boards",
    "canvas_nodes": "Canvas elements",
    "definition_placement_bindings": "Definition pins",
    "canvas_edges": "Canvas connections",
    "timelines": "Timelines",
    "timeline_placements": "Timeline placements",
    "timeline_lanes": "Timeline lanes",
    "tasks": "Activities",
    "timeline_tasks": "Scheduled activities",
    "timeline_dependencies": "Timeline dependencies",
    "task_assignments": "Assignments",
    "task_deliverables": "Deliverables",
}

SECTION_FIELDS: dict[str, tuple[type, tuple[str, ...]]] = {
    "model_object_folders": (ModelObjectFolder, ("id", "project_id", "parent_folder_id", "root_group", "name", "sort_order")),
    "board_folders": (BoardFolder, ("id", "project_id", "parent_folder_id", "name", "sort_order")),
    "model_objects": (ModelObject, ("id", "project_id", "folder_id", "object_type", "name", "metadata_values")),
    "project_documents": (ProjectDocument, (
        "id", "project_id", "document_kind", "model_object_id", "board_id", "title", "summary",
        "content", "references", "revision", "content_digest", "source_board_revision", "source_board_digest",
        "created_by_id", "updated_by_id",
    )),
    "bpmn_definitions": (BpmnDefinition, (
        "id", "project_id", "process_model_object_id", "standard_version", "conformance_class",
        "revision", "semantic_document", "canonical_xml", "validation_report",
        "updated_by_id",
    )),
    "boards": (Board, ("id", "project_id", "folder_id", "name", "camera", "layers", "revision")),
    "canvas_nodes": (CanvasNode, (
        "id", "model_object_id", "source_model_object_id", "board_id", "node_type", "x", "y", "width", "height", "style", "label",
        "layer_index", "lift", "parent_node_id", "locked", "hidden", "payload", "sort_order", "revision",
    )),
    "definition_placement_bindings": (DefinitionPlacementBinding, (
        "id", "project_id", "canvas_node_id", "identity_id", "revision_id",
        "semantic_digest", "digest_contract_version", "canonical_name_at_pin",
        "local_caption",
    )),
    "canvas_edges": (CanvasEdge, (
        "id", "model_object_id", "board_id", "source_node_id", "target_node_id", "source", "target", "waypoints",
        "routing", "style", "label", "directed", "rewirable", "sort_order", "revision",
    )),
    "timelines": (Timeline, ("id", "model_object_id", "project_id", "name", "range_start", "range_end", "display_config", "revision")),
    "timeline_placements": (TimelinePlacement, ("id", "board_id", "timeline_id", "canvas_node_id")),
    "timeline_lanes": (TimelineLane, ("id", "timeline_id", "parent_id", "label", "sort_order", "sibling_order", "collapsed", "base_height")),
    "tasks": (Task, (
        "id", "model_object_id", "project_id", "title", "description", "status", "progress", "is_milestone", "metadata_values",
        "deliverables_revision",
    )),
    "timeline_tasks": (TimelineTask, (
        "id", "timeline_id", "task_id", "parent_id", "sibling_order", "lane_id", "stack_index", "start_date", "finish_date", "revision",
    )),
    "timeline_dependencies": (TimelineDependency, (
        "id", "timeline_id", "predecessor_id", "successor_id", "dependency_type", "lag_days",
    )),
    "task_assignments": (TaskAssignment, (
        "id", "task_id", "user_id", "subject_key", "subject_label", "responsibility",
    )),
    "task_deliverables": (TaskDeliverable, (
        "id", "project_id", "task_id", "external_key", "kind", "title", "status", "sort_order",
        "project_document_id", "board_id", "bpmn_definition_id", "project_version_id",
        "repository", "source_revision", "repository_path", "sha256", "external_url", "notes",
        "created_by_id", "updated_by_id", "created_at", "updated_at",
    )),
}


def _json_bytes(payload: Any) -> bytes:
    if isinstance(payload, dict) and "semantic_document" in payload:
        payload = {**payload, "semantic_document": json_fragment(payload["semantic_document"])}
    return orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)


def _utc_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


_VERSION_EVIDENCE_CACHE: OrderedDict[tuple[str, str], dict[str, Any] | None] = OrderedDict()


def _remember_version_evidence(compressed: bytes, checksum: str, evidence: Any) -> None:
    if evidence is not None and (not isinstance(evidence, dict) or len(orjson.dumps(evidence)) > 8_192):
        return
    key = (checksum, hashlib.sha256(compressed).hexdigest())
    _VERSION_EVIDENCE_CACHE[key] = deepcopy(evidence)
    _VERSION_EVIDENCE_CACHE.move_to_end(key)
    while len(_VERSION_EVIDENCE_CACHE) > 128:
        _VERSION_EVIDENCE_CACHE.popitem(last=False)


def artifact_integrity_evidence(artifact: ProjectVersionArtifact) -> dict[str, Any] | None:
    """Read checked version evidence without repeatedly decoding its full body.

    Both the declared checksum and exact stored bytes identify the cache entry.
    New entries are seeded only by our encoder or a successful checked decode.
    """
    stored = bytes(artifact.payload)
    key = (artifact.checksum, hashlib.sha256(stored).hexdigest())
    if key in _VERSION_EVIDENCE_CACHE:
        _VERSION_EVIDENCE_CACHE.move_to_end(key)
        return deepcopy(_VERSION_EVIDENCE_CACHE[key])
    decoded = decode_artifact(artifact)
    evidence = decoded.get("integrity_evidence")
    _remember_version_evidence(stored, artifact.checksum, evidence)
    return evidence if isinstance(evidence, dict) else None


def encode_payload(payload: Any) -> dict[str, Any]:
    raw = _json_bytes(payload)
    # Large BPMN authority is highly repetitive. Level 3 halves compression
    # time; historical blobs remain readable by the same checksum decoder.
    evidence = payload.get("integrity_evidence") if isinstance(payload, dict) else None
    bpmn_edit = isinstance(evidence, dict) and str(evidence.get("kind", "")).startswith("bpmn_normative_binding.")
    level = 3 if bpmn_edit or isinstance(payload, dict) and "semantic_document" in payload and "canonical_xml" in payload else 6
    compressed = zlib.compress(raw, level=level)
    checksum = hashlib.sha256(raw).hexdigest()
    _remember_version_evidence(compressed, checksum, evidence)
    return {
        "payload": compressed,
        "checksum": checksum,
        "raw_byte_count": len(raw),
        "compressed_byte_count": len(compressed),
    }


def decode_artifact(artifact: ProjectVersionArtifact) -> dict[str, Any]:
    raw = zlib.decompress(bytes(artifact.payload))
    if hashlib.sha256(raw).hexdigest() != artifact.checksum:
        raise ValueError("Project version artifact checksum mismatch")
    value = orjson.loads(raw)
    if not isinstance(value, dict):
        raise TypeError("Project version artifact is not an object")
    return value


def _version_value(value: Any) -> Any:
    """Make scalar ORM values JSON-safe without copying JSON columns."""

    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _version_model_dict(model: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: _version_value(getattr(model, field)) for field in fields}


async def _rows_by_id(
    session: AsyncSession,
    model: type,
    fields: tuple[str, ...],
    *conditions: Any,
    history_json: bool = False,
) -> dict[str, dict[str, Any]]:
    # Snapshot only the declared version fields. Avoid tracked ORM instances
    # and recursive copies of large JSON columns during a history checkpoint.
    encoded_semantic = (
        history_json and model is BpmnDefinition
        and session.get_bind().dialect.name == "sqlite"
    )
    query = select(*(
        cast(getattr(model, field), LargeBinary).label(field)
        if encoded_semantic and field == "semantic_document"
        else getattr(model, field)
        for field in fields
    ))
    if conditions:
        query = query.where(*conditions)
    rows = await session.execute(query.order_by(model.id))
    from .bpmn_json import history_json_fragment
    return {
        str(row.id): {
            field: history_json_fragment(value)
            if encoded_semantic and field == "semantic_document"
            else _version_value(value)
            for field, value in zip(fields, row)
        }
        for row in rows
    }


async def serialize_project_state(
    session: AsyncSession, project: Project, *, for_history: bool = False, draft_context=None,
) -> dict[str, Any]:
    """Capture live rows, preserving ordinary readers' expanded JSON values.

    The history writer may use internal encoded BPMN values that it consumes
    immediately during version encoding. Comparison and API callers keep the
    normal decoded representation.
    """
    boards = await _rows_by_id(
        session, Board, SECTION_FIELDS["boards"][1], Board.project_id == project.id, Board.deleted_at.is_(None)
    )
    timelines = await _rows_by_id(
        session, Timeline, SECTION_FIELDS["timelines"][1], Timeline.project_id == project.id, Timeline.deleted_at.is_(None)
    )
    tasks = await _rows_by_id(
        session, Task, SECTION_FIELDS["tasks"][1], Task.project_id == project.id, Task.deleted_at.is_(None)
    )
    board_ids = [UUID(value) for value in boards]
    timeline_ids = [UUID(value) for value in timelines]
    task_ids = [UUID(value) for value in tasks]

    sections: dict[str, dict[str, dict[str, Any]]] = {
        "project": {
            str(project.id): _version_model_dict(
                project, ("id", "name", "description"),
            ),
        },
        "model_object_folders": await _rows_by_id(
            session, ModelObjectFolder, SECTION_FIELDS["model_object_folders"][1], ModelObjectFolder.project_id == project.id
        ),
        "board_folders": await _rows_by_id(
            session, BoardFolder, SECTION_FIELDS["board_folders"][1], BoardFolder.project_id == project.id
        ),
        "model_objects": await _rows_by_id(
            session, ModelObject, SECTION_FIELDS["model_objects"][1], ModelObject.project_id == project.id, ModelObject.deleted_at.is_(None)
        ),
        "project_documents": await _rows_by_id(
            session, ProjectDocument, SECTION_FIELDS["project_documents"][1],
            ProjectDocument.project_id == project.id, ProjectDocument.deleted_at.is_(None),
        ),
        "bpmn_definitions": await _rows_by_id(
            session, BpmnDefinition, SECTION_FIELDS["bpmn_definitions"][1],
            BpmnDefinition.project_id == project.id,
            history_json=for_history,
        ),
        "boards": boards,
        "canvas_nodes": await _rows_by_id(
            session, CanvasNode, SECTION_FIELDS["canvas_nodes"][1], CanvasNode.board_id.in_(board_ids), CanvasNode.deleted_at.is_(None)
        ),
        "definition_placement_bindings": await _rows_by_id(
            session,
            DefinitionPlacementBinding,
            SECTION_FIELDS["definition_placement_bindings"][1],
            DefinitionPlacementBinding.project_id == project.id,
            DefinitionPlacementBinding.canvas_node_id.in_(select(CanvasNode.id).where(
                CanvasNode.board_id.in_(board_ids),
                CanvasNode.deleted_at.is_(None),
            )),
        ),
        "canvas_edges": await _rows_by_id(
            session, CanvasEdge, SECTION_FIELDS["canvas_edges"][1], CanvasEdge.board_id.in_(board_ids), CanvasEdge.deleted_at.is_(None)
        ),
        "timelines": timelines,
        "timeline_placements": await _rows_by_id(
            session, TimelinePlacement, SECTION_FIELDS["timeline_placements"][1],
            TimelinePlacement.board_id.in_(board_ids), TimelinePlacement.timeline_id.in_(timeline_ids),
        ),
        "timeline_lanes": await _rows_by_id(
            session, TimelineLane, SECTION_FIELDS["timeline_lanes"][1], TimelineLane.timeline_id.in_(timeline_ids)
        ),
        "tasks": tasks,
        "timeline_tasks": await _rows_by_id(
            session, TimelineTask, SECTION_FIELDS["timeline_tasks"][1],
            TimelineTask.timeline_id.in_(timeline_ids), TimelineTask.task_id.in_(task_ids),
        ),
        "timeline_dependencies": await _rows_by_id(
            session, TimelineDependency, SECTION_FIELDS["timeline_dependencies"][1], TimelineDependency.timeline_id.in_(timeline_ids)
        ),
        "task_assignments": await _rows_by_id(
            session, TaskAssignment, SECTION_FIELDS["task_assignments"][1], TaskAssignment.task_id.in_(task_ids)
        ),
        "task_deliverables": await _rows_by_id(
            session, TaskDeliverable, SECTION_FIELDS["task_deliverables"][1], TaskDeliverable.task_id.in_(task_ids)
        ),
    }
    sections.setdefault("bpmn_draft_recovery", {})
    if draft_context is not None:
        from .bpmn.draft_history import canonical_history_sections
        sections = canonical_history_sections(sections, draft_context, project_id=project.id)
    state = {"schema_version": STATE_VERSION, "sections": sections}
    await _externalize_bpmn_authority(session, project.id, state)
    await _externalize_large_fields(session, project.id, state)
    return state


def _apply_state_overrides(
    state: dict[str, Any],
    overrides: dict[str, dict[str, dict[str, Any] | None]],
) -> dict[str, Any]:
    current = deepcopy(state)
    sections = current.setdefault("sections", {})
    for section_name, rows in overrides.items():
        section = sections.setdefault(section_name, {})
        for row_id, row in rows.items():
            if row is None:
                section.pop(row_id, None)
            else:
                section[row_id] = deepcopy(row)
    return current


def _diff_from_state_overrides(
    overrides: dict[str, dict[str, dict[str, Any] | None]],
) -> dict[str, Any]:
    """Encode exact row replacements without materialising the whole project.

    Project-version diffs are replacement based: both ``added`` and ``updated``
    rows are applied with ``dict.update``.  Governed BPMN mutations already
    provide the complete persisted value for every changed row, so they can be
    recorded directly as updates.  This keeps a one-element edit independent
    of the total project size.
    """

    sections: dict[str, Any] = {}
    for section_name, rows in overrides.items():
        updated = {
            row_id: dict(row)
            for row_id, row in rows.items()
            if row is not None
        }
        removed = sorted(row_id for row_id, row in rows.items() if row is None)
        if updated or removed:
            sections[section_name] = {
                "added": {},
                "updated": updated,
                "removed": removed,
            }
    return {"schema_version": STATE_VERSION, "sections": sections}


def _index_states_from_overrides(
    overrides: dict[str, dict[str, dict[str, Any] | None]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build tiny before/after states for version-subject indexing."""

    before_sections: dict[str, dict[str, dict[str, Any]]] = {}
    after_sections: dict[str, dict[str, dict[str, Any]]] = {}
    for section_name, rows in overrides.items():
        before_sections[section_name] = {
            row_id: {"id": row_id}
            for row_id in rows
        }
        after_sections[section_name] = {
            row_id: dict(row)
            for row_id, row in rows.items()
            if row is not None
        }
    return (
        {"schema_version": STATE_VERSION, "sections": before_sections},
        {"schema_version": STATE_VERSION, "sections": after_sections},
    )


async def bpmn_mutation_version_overrides(
    session: AsyncSession,
    *,
    board: Board,
    definition: BpmnDefinition,
    node_ids: list[UUID],
    edge_ids: list[UUID],
) -> dict[str, dict[str, dict[str, Any] | None]]:
    """Build the exact version rows changed by one governed BPMN mutation."""

    nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.id.in_(node_ids)))) if node_ids else []
    edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.id.in_(edge_ids)))) if edge_ids else []
    model_object_ids = {
        item.model_object_id
        for item in [*nodes, *edges]
        if item.model_object_id is not None
    }
    model_objects = list(await session.scalars(
        select(ModelObject).where(ModelObject.id.in_(model_object_ids))
    )) if model_object_ids else []

    def rows(section_name: str, values: list[Any]) -> dict[str, dict[str, Any] | None]:
        fields = SECTION_FIELDS[section_name][1]
        return {
            str(item.id): (
                None
                if getattr(item, "deleted_at", None) is not None
                else _version_model_dict(item, fields)
            )
            for item in values
        }

    return {
        "boards": rows("boards", [board]),
        "bpmn_definitions": rows("bpmn_definitions", [definition]),
        "canvas_nodes": rows("canvas_nodes", nodes),
        "canvas_edges": rows("canvas_edges", edges),
        "model_objects": rows("model_objects", model_objects),
    }


def _version_rows(state: dict[str, Any], section_name: str | None = None):
    """Yield persisted row dictionaries from either a state or a section diff."""

    sections = state.get("sections", {})
    for name, section in sections.items():
        if section_name is not None and name != section_name:
            continue
        if not isinstance(section, dict):
            continue
        if any(key in section for key in ("added", "updated", "removed")):
            collections = (section.get("added", {}), section.get("updated", {}))
        else:
            collections = (section,)
        for collection in collections:
            if not isinstance(collection, dict):
                continue
            for row in collection.values():
                if isinstance(row, dict):
                    yield row


async def _externalize_bpmn_authority(
    session: AsyncSession,
    project_id: UUID,
    state: dict[str, Any],
) -> None:
    """Replace expanded BPMN authority with immutable checksum references."""

    pending: dict[str, dict[str, Any]] = {}
    for row in _version_rows(state, "bpmn_definitions"):
        if BPMN_AUTHORITY_BLOB_REF in row:
            continue
        authority = {
            "schema_version": BPMN_AUTHORITY_BLOB_SCHEMA_VERSION,
            **{field: row.get(field) for field in BPMN_AUTHORITY_FIELDS},
        }
        raw = _json_bytes(authority)
        checksum = hashlib.sha256(raw).hexdigest()
        pending.setdefault(checksum, authority)
        del raw
        for field in BPMN_AUTHORITY_FIELDS:
            row.pop(field, None)
        row[BPMN_AUTHORITY_BLOB_REF] = checksum

    if not pending:
        return
    pending_in_session = {
        item.checksum
        for item in session.new
        if isinstance(item, ProjectVersionBlob) and item.project_id == project_id
    }
    with session.no_autoflush:
        existing = set(await session.scalars(select(ProjectVersionBlob.checksum).where(
            ProjectVersionBlob.project_id == project_id,
            ProjectVersionBlob.checksum.in_(pending),
        )))
    existing.update(pending_in_session)
    for checksum, authority in pending.items():
        if checksum in existing:
            continue
        # Keep references to the original values, not an extra uncompressed
        # byte buffer for every definition in a large checkpoint.
        encoded = encode_payload(authority)
        if encoded["checksum"] != checksum:
            raise ValueError("Project version content changed while preparing immutable history")
        session.add(ProjectVersionBlob(
            project_id=project_id, checksum=checksum,
            schema_version=BPMN_AUTHORITY_BLOB_SCHEMA_VERSION,
            raw_byte_count=encoded["raw_byte_count"],
            compressed_byte_count=encoded["compressed_byte_count"], payload=encoded["payload"],
        ))


async def _externalize_large_fields(
    session: AsyncSession,
    project_id: UUID,
    state: dict[str, Any],
) -> None:
    """Share large unchanged row fields across immutable project versions."""

    pending: dict[str, dict[str, Any]] = {}
    for row in _version_rows(state):
        refs = dict(row.get(PROJECT_FIELD_BLOB_REFS) or {})
        for field, value in list(row.items()):
            if field in {PROJECT_FIELD_BLOB_REFS, BPMN_AUTHORITY_BLOB_REF}:
                continue
            encoded_value = _json_bytes(value)
            if len(encoded_value) < PROJECT_FIELD_BLOB_THRESHOLD:
                continue
            wrapper = {
                "schema_version": PROJECT_FIELD_BLOB_SCHEMA_VERSION,
                "blob_kind": PROJECT_FIELD_BLOB_KIND,
                "value": value,
            }
            raw = _json_bytes(wrapper)
            checksum = hashlib.sha256(raw).hexdigest()
            pending.setdefault(checksum, wrapper)
            del raw, encoded_value
            refs[field] = checksum
            row.pop(field)
        if refs:
            row[PROJECT_FIELD_BLOB_REFS] = refs

    if not pending:
        return
    existing = set(await session.scalars(select(ProjectVersionBlob.checksum).where(
        ProjectVersionBlob.project_id == project_id,
        ProjectVersionBlob.checksum.in_(pending),
    )))
    for checksum, wrapper in pending.items():
        if checksum in existing:
            continue
        encoded = encode_payload(wrapper)
        if encoded["checksum"] != checksum:
            raise ValueError("Project version content changed while preparing immutable history")
        session.add(ProjectVersionBlob(
            project_id=project_id, checksum=checksum,
            schema_version=PROJECT_FIELD_BLOB_SCHEMA_VERSION,
            raw_byte_count=encoded["raw_byte_count"],
            compressed_byte_count=encoded["compressed_byte_count"], payload=encoded["payload"],
        ))


async def _hydrate_large_fields(
    session: AsyncSession,
    project_id: UUID,
    state: dict[str, Any],
) -> None:
    refs = {
        checksum
        for row in _version_rows(state)
        for checksum in (row.get(PROJECT_FIELD_BLOB_REFS) or {}).values()
    }
    if not refs:
        return
    blobs = list(await session.scalars(select(ProjectVersionBlob).where(
        ProjectVersionBlob.project_id == project_id,
        ProjectVersionBlob.checksum.in_(refs),
    )))
    by_checksum = {blob.checksum: blob for blob in blobs}
    missing = refs - by_checksum.keys()
    if missing:
        raise ValueError("Project version content blob is missing")
    decoded: dict[str, Any] = {}
    for checksum, blob in by_checksum.items():
        raw = zlib.decompress(bytes(blob.payload))
        if len(raw) != blob.raw_byte_count or hashlib.sha256(raw).hexdigest() != checksum:
            raise ValueError("Project version content blob checksum mismatch")
        wrapper = orjson.loads(raw)
        if (
            not isinstance(wrapper, dict)
            or wrapper.get("schema_version") != PROJECT_FIELD_BLOB_SCHEMA_VERSION
            or wrapper.get("blob_kind") != PROJECT_FIELD_BLOB_KIND
        ):
            raise ValueError("Unsupported project version content blob")
        decoded[checksum] = wrapper.get("value")
    for row in _version_rows(state):
        row_refs = row.pop(PROJECT_FIELD_BLOB_REFS, None)
        if not isinstance(row_refs, dict):
            continue
        for field, checksum in row_refs.items():
            row[field] = decoded[checksum]


async def _hydrate_bpmn_authority(
    session: AsyncSession,
    project_id: UUID,
    state: dict[str, Any],
) -> None:
    """Resolve checksum references for existing version and restore consumers."""

    checksums = {
        row.get(BPMN_AUTHORITY_BLOB_REF)
        for row in _version_rows(state, "bpmn_definitions")
        if row.get(BPMN_AUTHORITY_BLOB_REF)
    }
    if not checksums:
        return
    blobs = list(await session.scalars(select(ProjectVersionBlob).where(
        ProjectVersionBlob.project_id == project_id,
        ProjectVersionBlob.checksum.in_(checksums),
    )))
    by_checksum = {blob.checksum: blob for blob in blobs}
    missing = checksums - by_checksum.keys()
    if missing:
        raise ValueError("Project version BPMN authority blob is missing")
    decoded: dict[str, dict[str, Any]] = {}
    for checksum, blob in by_checksum.items():
        raw = zlib.decompress(bytes(blob.payload))
        if len(raw) != blob.raw_byte_count or hashlib.sha256(raw).hexdigest() != checksum:
            raise ValueError("Project version BPMN authority blob checksum mismatch")
        authority = orjson.loads(raw)
        if (
            not isinstance(authority, dict)
            or authority.get("schema_version") != BPMN_AUTHORITY_BLOB_SCHEMA_VERSION
        ):
            raise ValueError("Unsupported project version BPMN authority blob")
        decoded[checksum] = authority
    for row in _version_rows(state, "bpmn_definitions"):
        checksum = row.pop(BPMN_AUTHORITY_BLOB_REF, None)
        if checksum is None:
            continue
        authority = decoded[checksum]
        for field in BPMN_AUTHORITY_FIELDS:
            row[field] = authority.get(field)


def empty_project_state() -> dict[str, Any]:
    return {"schema_version": STATE_VERSION, "sections": {name: {} for name in SECTION_LABELS}}


def diff_states(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    section_diff: dict[str, Any] = {}
    before_sections = before.get("sections", {})
    after_sections = after.get("sections", {})
    for name in SECTION_LABELS:
        before_rows = before_sections.get(name, {})
        after_rows = after_sections.get(name, {})
        added = {key: after_rows[key] for key in after_rows.keys() - before_rows.keys()}
        removed = sorted(before_rows.keys() - after_rows.keys())
        updated = {
            key: after_rows[key]
            for key in before_rows.keys() & after_rows.keys()
            if before_rows[key] != after_rows[key]
        }
        # A newly introduced versioned section must survive reconstruction even
        # when it is empty. Otherwise schema evolution turns {} into a missing
        # key and every Agent baseline appears stale until the section has rows.
        if name not in before_sections and name in after_sections:
            section_diff[name] = {"added": added, "updated": updated, "removed": removed}
        elif added or removed or updated:
            section_diff[name] = {"added": added, "updated": updated, "removed": removed}
    return {"schema_version": STATE_VERSION, "sections": section_diff}


def apply_diff_in_place(state: dict[str, Any], diff: dict[str, Any]) -> dict[str, Any]:
    """Apply a decoded diff to a private reconstructed state without copying it."""
    state["schema_version"] = diff.get("schema_version", state.get("schema_version", STATE_VERSION))
    sections = state.setdefault("sections", {})
    for name, changes in diff.get("sections", {}).items():
        rows = sections.setdefault(name, {})
        for key in changes.get("removed", []):
            rows.pop(key, None)
        rows.update(changes.get("added", {}))
        rows.update(changes.get("updated", {}))
    return state


def apply_diff(state: dict[str, Any], diff: dict[str, Any]) -> dict[str, Any]:
    """Return a reconstructed copy while preserving both caller-owned inputs."""
    return apply_diff_in_place(deepcopy(state), deepcopy(diff))


class ProjectVersionChainError(ValueError):
    """A saved version cannot be rebuilt because its history chain is damaged."""


async def reconstruct_version_state(
    session: AsyncSession,
    version: ProjectVersion,
    *,
    hydrate_bpmn_authority: bool = True,
) -> dict[str, Any]:
    base_version_id = version.base_version_id or version.id
    base_sequence = select(ProjectVersion.sequence).where(
        ProjectVersion.id == base_version_id,
        ProjectVersion.project_id == version.project_id,
    ).scalar_subquery()
    chain = list((await session.execute(
        select(ProjectVersion, ProjectVersionArtifact)
        .join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
        .where(
            ProjectVersion.project_id == version.project_id,
            ProjectVersion.sequence >= base_sequence,
            ProjectVersion.sequence <= version.sequence,
        )
        .order_by(ProjectVersion.sequence)
    )).all())
    if not chain or chain[0][0].id != base_version_id or chain[-1][0].id != version.id:
        raise ProjectVersionChainError("Project version diff chain has no snapshot base")
    if len(chain) > SNAPSHOT_CHAIN_CAP + 1:
        raise ProjectVersionChainError("Project version diff chain is too long")
    if chain[0][0].artifact_kind != "snapshot":
        raise ProjectVersionChainError("Project version diff chain has no snapshot base")
    for (parent, _parent_artifact), (child, _child_artifact) in zip(chain, chain[1:]):
        if child.parent_version_id != parent.id:
            raise ProjectVersionChainError("Project version diff chain is not contiguous")

    base_artifact = chain[0][1]
    if base_artifact.payload_type != "state":
        raise ProjectVersionChainError("Project version base artifact is not a state snapshot")
    state = decode_artifact(base_artifact)
    for _item, artifact in chain[1:]:
        if artifact.payload_type != "diff":
            raise ProjectVersionChainError("Project version chain contains a non-diff artifact")
        apply_diff_in_place(state, decode_artifact(artifact))
    if hydrate_bpmn_authority:
        await _hydrate_large_fields(session, version.project_id, state)
        await _hydrate_bpmn_authority(session, version.project_id, state)
    return state


async def _nearest_readable_state(
    session: AsyncSession,
    project_id: UUID,
    version: ProjectVersion,
) -> dict[str, Any] | None:
    """Rebuild the snapshot a damaged diff was based on, if that still works."""
    if version.base_version_id is None:
        return None
    base = await session.get(ProjectVersion, version.base_version_id)
    if base is None:
        return None
    try:
        state = await reconstruct_version_state(session, base, hydrate_bpmn_authority=False)
    except ProjectVersionChainError:
        return None
    await _externalize_bpmn_authority(session, project_id, state)
    await _externalize_large_fields(session, project_id, state)
    return state


async def latest_project_version(session: AsyncSession, project_id: UUID) -> ProjectVersion | None:
    return await session.scalar(
        select(ProjectVersion).where(ProjectVersion.project_id == project_id).order_by(ProjectVersion.sequence.desc()).limit(1)
    )


async def create_project_version(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    label: str | None = None,
    *,
    commit: bool = False,
    batch_key: str | None = None,
    state_overrides: dict[str, dict[str, dict[str, Any] | None]] | None = None,
    integrity_evidence: dict[str, Any] | None = None,
) -> ProjectVersion:
    """Create one version inside the caller's project transaction.

    Version creation must remain atomic with the content mutation, validated
    BPMN binding, audit event, and project sequence that caused it.  Callers
    therefore opt in explicitly if they truly own a standalone transaction;
    production callers all use the non-committing boundary. An explicit batch
    key lets several mutations in one logical operation update one still-open
    checkpoint. Released or reviewed checkpoints are never coalesced.
    """
    project = await session.scalar(select(Project).where(Project.id == project_id).with_for_update())
    if not project or project.deleted_at:
        raise ValueError("Project not found")

    from .bpmn.draft_history import capture_project_drafts, canonical_history_sections
    draft_context = await capture_project_drafts(session, project_id)
    if state_overrides is not None:
        state_overrides = canonical_history_sections(state_overrides, draft_context, project_id=project_id, sparse=True)
    latest = await latest_project_version(session, project_id)
    clean_batch_key = (batch_key or "").strip()[:100]
    coalesced: ProjectVersion | None = None
    if (
        latest is not None
        and clean_batch_key
        and str(latest.id) not in {
            capsule["base"]["validated_version_id"] for capsule, _snapshot in draft_context.values()
        }
        and latest.release_status == "unreleased"
        and latest.created_by_id == user.id
        and (latest.ai_provenance or {}).get("storage_batch_key") == clean_batch_key
        and not await session.scalar(select(ProjectVersionReview.id).where(
            ProjectVersionReview.version_id == latest.id,
        ).limit(1))
        and not await session.scalar(
            select(VersionSubjectSignoff.id)
            .join(
                ProjectVersionSubject,
                ProjectVersionSubject.id == VersionSubjectSignoff.version_subject_id,
            )
            .where(
                ProjectVersionSubject.version_id == latest.id,
                VersionSubjectSignoff.status != "pending",
            )
            .limit(1)
        )
    ):
        coalesced = latest
    previous = (
        await session.get(ProjectVersion, coalesced.parent_version_id)
        if coalesced is not None and coalesced.parent_version_id is not None
        else None if coalesced is not None
        else latest
    )
    sequence = coalesced.sequence if coalesced is not None else (latest.sequence if latest else 0) + 1
    if (
        previous is not None
        and state_overrides is not None
        and coalesced is None
    ):
        # Governed mutations already know their exact changed rows. Persist that
        # sparse replacement directly instead of rebuilding and diffing every
        # board, node, edge and model object in the project.
        index_before, index_after = _index_states_from_overrides(state_overrides)
        checkpoint = previous.chain_length + 1 >= SNAPSHOT_CHAIN_CAP
        # Overrides describe rows already written in this locked transaction.
        # At a mandatory checkpoint, capture that exact live state once. Do
        # not decode hundreds of old full BPMN documents just to re-create the
        # same current project before writing a self-contained snapshot.
        artifact_payload = (
            await serialize_project_state(session, project, for_history=True, draft_context=draft_context)
            if checkpoint else _diff_from_state_overrides(state_overrides)
        )
        if integrity_evidence is not None:
            artifact_payload["integrity_evidence"] = deepcopy(integrity_evidence)
        await _externalize_bpmn_authority(session, project_id, artifact_payload)
        await _externalize_large_fields(session, project_id, artifact_payload)
        encoded = encode_payload(artifact_payload)
        version = ProjectVersion(
            project_id=project_id,
            parent_version_id=previous.id,
            base_version_id=None if checkpoint else previous.base_version_id or previous.id,
            sequence=sequence,
            label=(label or "").strip() or f"Version {sequence}",
            artifact_kind="snapshot" if checkpoint else "diff",
            trigger_reason="chain_cap" if checkpoint else "sparse_override",
            chain_length=0 if checkpoint else previous.chain_length + 1,
            accumulated_diff_bytes=0 if checkpoint else previous.accumulated_diff_bytes + encoded["compressed_byte_count"],
            full_state_bytes=encoded["compressed_byte_count"] if checkpoint else previous.full_state_bytes,
            diff_bytes=0 if checkpoint else encoded["compressed_byte_count"],
            created_by_id=user.id,
            ai_provenance={},
        )
        session.add(version)
        await session.flush()
        session.add(ProjectVersionArtifact(
            version_id=version.id,
            payload_type="state" if checkpoint else "diff",
            checksum=encoded["checksum"],
            raw_byte_count=encoded["raw_byte_count"],
            compressed_byte_count=encoded["compressed_byte_count"],
            payload=encoded["payload"],
        ))
        from .version_governance import index_project_version
        await index_project_version(session, version, index_before, index_after)
        if commit:
            await session.commit()
            await session.refresh(version)
        else:
            await session.flush()
        return version
    previous_state: dict[str, Any] | None = None
    if previous is not None and state_overrides is not None and coalesced is None:
        previous_state = await reconstruct_version_state(
            session, previous, hydrate_bpmn_authority=False,
        )
        await _externalize_bpmn_authority(session, project_id, previous_state)
        await _externalize_large_fields(session, project_id, previous_state)
        current_state = _apply_state_overrides(previous_state, state_overrides)
        await _externalize_bpmn_authority(session, project_id, current_state)
        await _externalize_large_fields(session, project_id, current_state)
    else:
        current_state = await serialize_project_state(session, project, for_history=True, draft_context=draft_context)

    artifact_kind = "snapshot"
    payload_type = "state"
    trigger_reason = "first_version"
    chain_length = 0
    accumulated_diff_bytes = 0
    diff_bytes = 0
    base_version_id = None
    encoded: dict[str, Any]
    full_state_bytes: int

    chain_damaged = False
    if previous is not None and previous_state is None:
        try:
            previous_state = await reconstruct_version_state(
                session, previous, hydrate_bpmn_authority=False,
            )
        except ProjectVersionChainError as error:
            # Earlier history cannot be rebuilt, so start a fresh snapshot.
            # Indexing against the nearest readable snapshot keeps unchanged
            # items from being reported as added and re-requesting sign-off.
            logger.warning(
                "Version %s of project %s cannot be rebuilt (%s); saving a fresh snapshot",
                previous.id, project_id, error,
            )
            chain_damaged = True
            previous_state = await _nearest_readable_state(session, project_id, previous) or current_state
            trigger_reason = "chain_repair"
        else:
            # Legacy artifacts stored these fields inline. Externalising that
            # reconstructed state avoids recording a false semantic change on the
            # first version written after this storage migration.
            await _externalize_bpmn_authority(session, project_id, previous_state)
            await _externalize_large_fields(session, project_id, previous_state)

    if previous is None:
        previous_state = empty_project_state()
        encoded = encode_payload(current_state)
        full_state_bytes = encoded["compressed_byte_count"]
    elif chain_damaged:
        encoded = encode_payload(current_state)
        full_state_bytes = encoded["compressed_byte_count"]
    else:
        candidate_diff = diff_states(previous_state, current_state)
        diff_encoded = encode_payload(candidate_diff)
        diff_bytes = diff_encoded["compressed_byte_count"]
        next_chain_length = previous.chain_length + 1
        next_accumulated = previous.accumulated_diff_bytes + diff_bytes
        # Retain the previous exact materialized-state size as the bounded-chain
        # reference. Normal diffs no longer serialize and compress the complete
        # current state merely to decide that the diff should be retained.
        reference_full_state_bytes = max(1, previous.full_state_bytes)
        snapshot_threshold = max(1, int(reference_full_state_bytes * SNAPSHOT_DIFF_RATIO))
        accumulated_threshold = max(1, int(reference_full_state_bytes * SNAPSHOT_ACCUMULATED_RATIO))

        artifact_kind = "diff"
        payload_type = "diff"
        trigger_reason = "diff"
        chain_length = next_chain_length
        accumulated_diff_bytes = next_accumulated
        base_version_id = previous.base_version_id or previous.id

        if diff_bytes >= snapshot_threshold:
            artifact_kind, payload_type, trigger_reason = "snapshot", "state", "diff_size"
        elif next_chain_length >= SNAPSHOT_CHAIN_CAP:
            artifact_kind, payload_type, trigger_reason = "snapshot", "state", "chain_cap"
        elif next_accumulated >= accumulated_threshold:
            artifact_kind, payload_type, trigger_reason = (
                "snapshot", "state", "accumulated_diff_size",
            )

        if artifact_kind == "snapshot":
            chain_length = 0
            accumulated_diff_bytes = 0
            base_version_id = None
            encoded = encode_payload(current_state)
            full_state_bytes = encoded["compressed_byte_count"]
        else:
            encoded = diff_encoded
            full_state_bytes = previous.full_state_bytes

    clean_label = (label or "").strip() or f"Version {sequence}"
    if coalesced is None:
        version = ProjectVersion(
            project_id=project_id,
            parent_version_id=previous.id if previous else None,
            base_version_id=base_version_id,
            sequence=sequence,
            label=clean_label,
            artifact_kind=artifact_kind,
            trigger_reason=trigger_reason,
            chain_length=chain_length,
            accumulated_diff_bytes=accumulated_diff_bytes,
            full_state_bytes=full_state_bytes,
            diff_bytes=diff_bytes,
            created_by_id=user.id,
            ai_provenance={"storage_batch_key": clean_batch_key} if clean_batch_key else {},
        )
        session.add(version)
        await session.flush()
        artifact = ProjectVersionArtifact(version_id=version.id)
        session.add(artifact)
    else:
        version = coalesced
        version.parent_version_id = previous.id if previous else None
        version.base_version_id = base_version_id
        version.label = clean_label
        version.artifact_kind = artifact_kind
        version.trigger_reason = trigger_reason
        version.chain_length = chain_length
        version.accumulated_diff_bytes = accumulated_diff_bytes
        version.full_state_bytes = full_state_bytes
        version.diff_bytes = diff_bytes
        artifact = await session.scalar(select(ProjectVersionArtifact).where(
            ProjectVersionArtifact.version_id == version.id,
        ))
        if artifact is None:
            raise ValueError("Batched project version artifact is missing")
    artifact.payload_type = payload_type
    artifact.checksum = encoded["checksum"]
    artifact.raw_byte_count = encoded["raw_byte_count"]
    artifact.compressed_byte_count = encoded["compressed_byte_count"]
    artifact.payload = encoded["payload"]
    from .version_governance import index_project_version
    if coalesced is not None:
        # The open checkpoint now represents the whole batch, so rebuild its
        # searchable subjects and any still-pending policy sign-offs.
        await session.execute(delete(ProjectVersionSubject).where(
            ProjectVersionSubject.version_id == version.id,
        ))
        await session.flush()
    await index_project_version(session, version, previous_state, current_state)
    if commit:
        await session.commit()
        await session.refresh(version)
    else:
        await session.flush()
    return version


async def compact_project_version_artifacts(
    session: AsyncSession,
    project_id: UUID,
) -> dict[str, int]:
    """Losslessly rewrite legacy artifacts to shared content blobs.

    Version sequence, labels, governance metadata and reconstructed state stay
    unchanged. Only the physical representation and its integrity checksum are
    replaced.
    """

    chain = list((await session.execute(
        select(ProjectVersion, ProjectVersionArtifact)
        .join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
        .where(ProjectVersion.project_id == project_id)
        .order_by(ProjectVersion.sequence)
    )).all())
    rewritten = 0
    before_bytes = 0
    after_bytes = 0
    current_snapshot_bytes = 0
    accumulated_diff_bytes = 0
    for version, artifact in chain:
        before_bytes += len(artifact.payload)
        value = decode_artifact(artifact)
        await _externalize_bpmn_authority(session, project_id, value)
        await _externalize_large_fields(session, project_id, value)
        encoded = encode_payload(value)
        after_bytes += encoded["compressed_byte_count"]
        if encoded["checksum"] != artifact.checksum:
            artifact.payload = encoded["payload"]
            artifact.checksum = encoded["checksum"]
            artifact.raw_byte_count = encoded["raw_byte_count"]
            artifact.compressed_byte_count = encoded["compressed_byte_count"]
            rewritten += 1
        if artifact.payload_type == "state":
            current_snapshot_bytes = encoded["compressed_byte_count"]
            accumulated_diff_bytes = 0
            version.chain_length = 0
            version.accumulated_diff_bytes = 0
            version.full_state_bytes = current_snapshot_bytes
        else:
            accumulated_diff_bytes += encoded["compressed_byte_count"]
            version.diff_bytes = encoded["compressed_byte_count"]
            version.accumulated_diff_bytes = accumulated_diff_bytes
            version.full_state_bytes = current_snapshot_bytes
    await session.flush()
    return {
        "versions": len(chain),
        "rewritten": rewritten,
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "saved_bytes": max(0, before_bytes - after_bytes),
    }


def _restore_value(model: type, field: str, value: Any) -> Any:
    """Convert JSON-safe version values back to their SQLAlchemy field types."""
    if value is None:
        return None
    try:
        python_type = model.__table__.columns[field].type.python_type
    except NotImplementedError:
        # Third-party and application-defined SQLAlchemy types do not always
        # expose python_type. Their bind processors still accept the decoded
        # JSON-safe value, so restoring it unchanged is the safe fallback.
        return deepcopy(value)
    if python_type is UUID and not isinstance(value, UUID):
        return UUID(str(value))
    if python_type is date and not isinstance(value, date):
        return date.fromisoformat(str(value))
    if python_type is datetime and not isinstance(value, datetime):
        return datetime.fromisoformat(str(value))
    return deepcopy(value)


async def _restore_rows(
    session: AsyncSession,
    model: type,
    rows: dict[str, dict[str, Any]],
    fields: tuple[str, ...],
    *,
    soft_delete_scope: Any | None = None,
    deferred_fields: tuple[str, ...] = (),
) -> None:
    target_ids = {UUID(value) for value in rows}
    if soft_delete_scope is not None:
        existing = list(await session.scalars(select(model).where(soft_delete_scope)))
        now = datetime.now(timezone.utc)
        if model is ProjectDocument:
            # Retire a replacement guide before resurrecting the historical
            # guide for the same board, preserving the partial unique index.
            for item in existing:
                if item.id not in target_ids:
                    item.deleted_at = now
            await session.flush()
            for item in existing:
                if item.id in target_ids:
                    item.deleted_at = None
        else:
            for item in existing:
                item.deleted_at = None if item.id in target_ids else now

    for key, row in rows.items():
        item_id = UUID(key)
        item = await session.get(model, item_id)
        compatibility_defaults = {
            "document_kind": "ordinary",
            "summary": "",
            "references": [],
            "revision": 1,
            "content_digest": "",
        } if model is ProjectDocument else {}
        values = {
            field: _restore_value(model, field, row.get(field, compatibility_defaults.get(field)))
            for field in fields
            if field != "id" and field not in deferred_fields
        }
        if model is ProjectDocument and not values.get("content_digest"):
            values["content_digest"] = hashlib.sha256(str(values.get("content") or "").encode("utf-8")).hexdigest()
        if item:
            for field, value in values.items():
                setattr(item, field, value)
            if hasattr(item, "deleted_at"):
                item.deleted_at = None
        else:
            session.add(model(id=item_id, **values))
    await session.flush()

    if deferred_fields:
        for key, row in rows.items():
            item = await session.get(model, UUID(key))
            for field in deferred_fields:
                setattr(item, field, _restore_value(model, field, row.get(field)))
        await session.flush()


async def restore_project_state(
    session: AsyncSession,
    project_id: UUID,
    state: dict[str, Any],
    *, user_id: UUID | None = None,
) -> None:
    """Replace versioned project content while preserving unversioned secrets and history."""
    if state.get("schema_version") != STATE_VERSION:
        raise ValueError("Unsupported project version schema")
    sections = state.get("sections")
    if not isinstance(sections, dict):
        raise ValueError("Project version has no state sections")

    project = await session.scalar(select(Project).where(Project.id == project_id).with_for_update())
    project_row = sections.get("project", {}).get(str(project_id))
    if not project or project.deleted_at or not project_row:
        raise ValueError("Project version does not match this project")
    from .bpmn.draft_history import stage_project_restore
    await stage_project_restore(session, project_id=project_id, state=state, user_id=user_id)
    project.name = str(project_row.get("name") or project.name)
    project.description = str(project_row.get("description") or "")

    await session.execute(
        ModelObject.__table__.update().where(ModelObject.project_id == project_id).values(folder_id=None)
    )
    await session.execute(
        Board.__table__.update().where(Board.project_id == project_id).values(folder_id=None)
    )
    target_folders = sections.get("model_object_folders", {})
    target_folder_ids = {UUID(value) for value in target_folders}
    if target_folder_ids:
        await session.execute(delete(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project_id,
            ModelObjectFolder.id.not_in(target_folder_ids),
        ))
    else:
        await session.execute(delete(ModelObjectFolder).where(ModelObjectFolder.project_id == project_id))
    await _restore_rows(
        session,
        ModelObjectFolder,
        target_folders,
        SECTION_FIELDS["model_object_folders"][1],
        deferred_fields=("parent_folder_id",),
    )
    target_board_folders = sections.get("board_folders", {})
    target_board_folder_ids = {UUID(value) for value in target_board_folders}
    delete_board_folders = delete(BoardFolder).where(BoardFolder.project_id == project_id)
    if target_board_folder_ids:
        delete_board_folders = delete_board_folders.where(BoardFolder.id.not_in(target_board_folder_ids))
    await session.execute(delete_board_folders)
    await _restore_rows(
        session,
        BoardFolder,
        target_board_folders,
        SECTION_FIELDS["board_folders"][1],
        deferred_fields=("parent_folder_id",),
    )
    await _restore_rows(
        session,
        ModelObject,
        sections.get("model_objects", {}),
        SECTION_FIELDS["model_objects"][1],
        soft_delete_scope=ModelObject.project_id == project_id,
    )
    target_bpmn_definitions = sections.get("bpmn_definitions", {})
    target_bpmn_definition_ids = {UUID(value) for value in target_bpmn_definitions}
    delete_definitions = delete(BpmnDefinition).where(BpmnDefinition.project_id == project_id)
    if target_bpmn_definition_ids:
        delete_definitions = delete_definitions.where(BpmnDefinition.id.not_in(target_bpmn_definition_ids))
    await session.execute(delete_definitions)
    await _restore_rows(
        session,
        BpmnDefinition,
        target_bpmn_definitions,
        SECTION_FIELDS["bpmn_definitions"][1],
    )

    current_board_ids = select(Board.id).where(Board.project_id == project_id)
    current_timeline_ids = select(Timeline.id).where(Timeline.project_id == project_id)
    current_task_ids = select(Task.id).where(Task.project_id == project_id)
    await session.execute(delete(TimelineDependency).where(TimelineDependency.timeline_id.in_(current_timeline_ids)))
    await session.execute(delete(TaskAssignment).where(TaskAssignment.task_id.in_(current_task_ids)))
    await session.execute(delete(TaskDeliverable).where(TaskDeliverable.task_id.in_(current_task_ids)))
    await session.execute(delete(TimelineTask).where(TimelineTask.timeline_id.in_(current_timeline_ids)))
    await session.execute(
        TimelineLane.__table__.update().where(TimelineLane.timeline_id.in_(current_timeline_ids)).values(parent_id=None)
    )
    await session.execute(delete(TimelineLane).where(TimelineLane.timeline_id.in_(current_timeline_ids)))
    await session.execute(delete(TimelinePlacement).where(
        TimelinePlacement.board_id.in_(current_board_ids) | TimelinePlacement.timeline_id.in_(current_timeline_ids)
    ))

    await _restore_rows(
        session,
        Board,
        sections.get("boards", {}),
        SECTION_FIELDS["boards"][1],
        soft_delete_scope=Board.project_id == project_id,
    )
    # Guides refer to boards, so boards must exist before guide rows are restored.
    # Older snapshots omit guide fields and are restored as ordinary documents.
    await _restore_rows(
        session,
        ProjectDocument,
        sections.get("project_documents", {}),
        SECTION_FIELDS["project_documents"][1],
        soft_delete_scope=ProjectDocument.project_id == project_id,
    )
    await _restore_rows(
        session,
        Timeline,
        sections.get("timelines", {}),
        SECTION_FIELDS["timelines"][1],
        soft_delete_scope=Timeline.project_id == project_id,
    )
    await _restore_rows(
        session,
        Task,
        sections.get("tasks", {}),
        SECTION_FIELDS["tasks"][1],
        soft_delete_scope=Task.project_id == project_id,
    )
    await _restore_rows(
        session,
        CanvasNode,
        sections.get("canvas_nodes", {}),
        SECTION_FIELDS["canvas_nodes"][1],
        soft_delete_scope=CanvasNode.board_id.in_(current_board_ids),
        deferred_fields=("parent_node_id",),
    )
    await _restore_rows(
        session,
        CanvasEdge,
        sections.get("canvas_edges", {}),
        SECTION_FIELDS["canvas_edges"][1],
        soft_delete_scope=CanvasEdge.board_id.in_(current_board_ids),
    )

    for section_name in (
        "timeline_placements",
        "timeline_lanes",
        "timeline_tasks",
        "timeline_dependencies",
        "task_assignments",
        "task_deliverables",
    ):
        model, fields = SECTION_FIELDS[section_name]
        await _restore_rows(
            session,
            model,
            sections.get(section_name, {}),
            fields,
            deferred_fields=("parent_id",)
            if section_name in {"timeline_lanes", "timeline_tasks"}
            else (),
        )

    from .bpmn.draft_history import advance_restored_board_clocks
    await advance_restored_board_clocks(session, project_id)
    # DatabaseInstance credentials, memberships, invitations, versions,
    # reviews, audit events, MCP tokens, agent runs, and idempotency records are
    # deliberately outside the versioned state and therefore survive a restore.
    await session.flush()


def _version_payload(
    version: ProjectVersion,
    *,
    compressed_byte_count: int,
    creator_name: str,
    creator_email: str,
    is_latest: bool,
) -> dict[str, Any]:
    return {
        "id": str(version.id),
        "project_id": str(version.project_id),
        "sequence": version.sequence,
        "label": version.label,
        "artifact_kind": version.artifact_kind,
        "created_at": version.created_at.isoformat(),
        "created_by": {
            "id": str(version.created_by_id),
            "display_name": creator_name,
            "email": creator_email,
        },
        "is_latest": is_latest,
        "storage_bytes": compressed_byte_count,
        "release_status": version.release_status,
        "release_notes": version.release_notes,
        "released_at": _utc_iso(version.released_at),
        "released_by_id": str(version.released_by_id) if version.released_by_id else None,
        "goal_id": str(version.goal_id) if version.goal_id else None,
        "provenance": dict(version.ai_provenance or {}),
    }


async def list_project_versions(session: AsyncSession, project_id: UUID, limit: int = 50) -> list[dict[str, Any]]:
    rows = list((await session.execute(
        select(ProjectVersion, ProjectVersionArtifact.compressed_byte_count, User.display_name, User.email)
        .join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
        .join(User, User.id == ProjectVersion.created_by_id)
        .where(ProjectVersion.project_id == project_id)
        .order_by(ProjectVersion.sequence.desc())
        .limit(max(1, min(limit, 200)))
    )).all())
    latest_id = rows[0][0].id if rows else None
    return [
        _version_payload(
            version,
            compressed_byte_count=compressed_bytes,
            creator_name=creator_name,
            creator_email=creator_email,
            is_latest=version.id == latest_id,
        )
        for version, compressed_bytes, creator_name, creator_email in rows
    ]


async def rename_project_version(
    session: AsyncSession,
    project_id: UUID,
    version_id: UUID,
    label: str,
) -> bool:
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        return False
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ).with_for_update().execution_options(populate_existing=True))
    if not version:
        return False
    if version.release_status == "released":
        raise ValueError("Withdraw the release before renaming this version")
    clean_label = label.strip()
    if not clean_label:
        raise ValueError("Version name cannot be empty")
    version.label = clean_label
    await session.flush()
    return True


async def filter_version_state_for_user(
    session: AsyncSession,
    project_id: UUID,
    user_id: UUID,
    state: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Redact protected version content without revealing resource names or IDs."""
    role = await project_role(session, project_id, user_id)
    if role is not None and ROLE_LEVEL.get(role, -1) >= ROLE_LEVEL["administrator"]:
        return deepcopy(state), {"boards": 0, "items": 0}
    sections = deepcopy(state.get("sections", {}))
    current_board_ids = set(await session.scalars(select(Board.id).where(
        Board.project_id == project_id, Board.deleted_at.is_(None)
    )))
    current_object_ids = set(await session.scalars(select(ModelObject.id).where(
        ModelObject.project_id == project_id, ModelObject.deleted_at.is_(None)
    )))
    version_board_ids = {UUID(key) for key in sections.get("boards", {})}
    version_object_ids = {UUID(key) for key in sections.get("model_objects", {})}
    board_permissions = await effective_board_permissions(
        session, project_id, user_id, version_board_ids & current_board_ids, role=role,
    )
    object_permissions = await effective_model_object_permissions(
        session, project_id, user_id, version_object_ids & current_object_ids, role=role,
    )
    allowed_boards = {item for item, permission in board_permissions.items() if permission != "none"}
    allowed_objects = {item for item, permission in object_permissions.items() if permission != "none"}
    allowed_board_keys = {str(item) for item in allowed_boards}
    allowed_object_keys = {str(item) for item in allowed_objects}
    sections["boards"] = {key: row for key, row in sections.get("boards", {}).items() if UUID(key) in allowed_boards}
    sections["model_objects"] = {key: row for key, row in sections.get("model_objects", {}).items() if UUID(key) in allowed_objects}

    visible_nodes: dict[str, dict[str, Any]] = {}
    for key, row in sections.get("canvas_nodes", {}).items():
        try:
            board_allowed = UUID(str(row.get("board_id"))) in allowed_boards
            model_id = UUID(str(row["model_object_id"])) if row.get("model_object_id") else None
            source_id = UUID(str(row["source_model_object_id"])) if row.get("source_model_object_id") else None
        except (TypeError, ValueError):
            continue
        if not board_allowed or (model_id and model_id not in allowed_objects) or (source_id and source_id not in allowed_objects):
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if payload.get("boardReference") is True:
            try:
                if UUID(str(payload.get("targetBoardId"))) not in allowed_boards:
                    continue
            except (TypeError, ValueError):
                continue
        visible_nodes[key] = row
    stable = False
    while not stable:
        ids = set(visible_nodes)
        next_nodes = {
            key: row for key, row in visible_nodes.items()
            if not row.get("parent_node_id") or str(row.get("parent_node_id")) in ids
        }
        stable = next_nodes.keys() == visible_nodes.keys()
        visible_nodes = next_nodes
    sections["canvas_nodes"] = visible_nodes
    node_ids = set(visible_nodes)
    sections["canvas_edges"] = {
        key: row for key, row in sections.get("canvas_edges", {}).items()
        if str(row.get("board_id")) in allowed_board_keys
        and (not row.get("source_node_id") or str(row.get("source_node_id")) in node_ids)
        and (not row.get("target_node_id") or str(row.get("target_node_id")) in node_ids)
        and (not row.get("model_object_id") or str(row.get("model_object_id")) in allowed_object_keys)
    }
    timeline_ids = {
        key for key, row in sections.get("timelines", {}).items()
        if not row.get("model_object_id") or str(row.get("model_object_id")) in allowed_object_keys
    }
    task_ids = {
        key for key, row in sections.get("tasks", {}).items()
        if not row.get("model_object_id") or str(row.get("model_object_id")) in allowed_object_keys
    }
    sections["timelines"] = {key: row for key, row in sections.get("timelines", {}).items() if key in timeline_ids}
    sections["tasks"] = {key: row for key, row in sections.get("tasks", {}).items() if key in task_ids}
    sections["timeline_placements"] = {key: row for key, row in sections.get("timeline_placements", {}).items() if str(row.get("board_id")) in allowed_board_keys and str(row.get("timeline_id")) in timeline_ids}
    sections["timeline_lanes"] = {key: row for key, row in sections.get("timeline_lanes", {}).items() if str(row.get("timeline_id")) in timeline_ids}
    sections["timeline_tasks"] = {key: row for key, row in sections.get("timeline_tasks", {}).items() if str(row.get("timeline_id")) in timeline_ids and str(row.get("task_id")) in task_ids}
    schedule_ids = set(sections["timeline_tasks"])
    sections["timeline_dependencies"] = {key: row for key, row in sections.get("timeline_dependencies", {}).items() if str(row.get("timeline_id")) in timeline_ids and str(row.get("predecessor_id")) in schedule_ids and str(row.get("successor_id")) in schedule_ids}
    sections["task_assignments"] = {key: row for key, row in sections.get("task_assignments", {}).items() if str(row.get("task_id")) in task_ids}
    sections["task_deliverables"] = {key: row for key, row in sections.get("task_deliverables", {}).items() if str(row.get("task_id")) in task_ids}
    sections["project_documents"] = {
        key: row for key, row in sections.get("project_documents", {}).items()
        if (
            (row.get("board_id") and str(row.get("board_id")) in allowed_board_keys)
            or (not row.get("board_id") and (not row.get("model_object_id") or str(row.get("model_object_id")) in allowed_object_keys))
        )
    }
    sections["bpmn_definitions"] = {key: row for key, row in sections.get("bpmn_definitions", {}).items() if str(row.get("process_model_object_id")) in allowed_object_keys}
    sections.pop("bpmn_draft_recovery", None)
    return {"schema_version": state.get("schema_version", STATE_VERSION), "sections": sections}, {
        "boards": len(version_board_ids - allowed_boards),
        "items": len(version_object_ids - allowed_objects),
    }


def board_snapshot_from_version_state(state: dict[str, Any], board_id: UUID) -> dict[str, Any] | None:
    """Materialize one board snapshot from a reconstructed project version."""
    sections = state.get("sections", {})
    board_key = str(board_id)
    board = sections.get("boards", {}).get(board_key)
    if not board:
        return None

    def matching(section: str, field: str, values: set[str]) -> list[dict[str, Any]]:
        rows = sections.get(section, {}).values()
        return [deepcopy(row) for row in rows if str(row.get(field)) in values]

    nodes = matching("canvas_nodes", "board_id", {board_key})
    edges = matching("canvas_edges", "board_id", {board_key})
    placements = matching("timeline_placements", "board_id", {board_key})
    timeline_ids = {str(item.get("timeline_id")) for item in placements}
    timelines = [
        deepcopy(row) for key, row in sections.get("timelines", {}).items()
        if key in timeline_ids
    ]
    lanes = matching("timeline_lanes", "timeline_id", timeline_ids)
    timeline_tasks = matching("timeline_tasks", "timeline_id", timeline_ids)
    dependencies = matching("timeline_dependencies", "timeline_id", timeline_ids)
    task_ids = {str(item.get("task_id")) for item in timeline_tasks}
    tasks = [
        deepcopy(row) for key, row in sections.get("tasks", {}).items()
        if key in task_ids
    ]
    assignments = matching("task_assignments", "task_id", task_ids)

    nodes.sort(key=lambda item: (item.get("sort_order", 0), str(item.get("id", ""))))
    edges.sort(key=lambda item: (item.get("sort_order", 0), str(item.get("id", ""))))
    lanes.sort(key=lambda item: (item.get("sort_order", 0), str(item.get("id", ""))))
    return {
        "board": deepcopy(board),
        "nodes": nodes,
        "edges": edges,
        "timelinePlacements": placements,
        "timelines": timelines,
        "lanes": lanes,
        "timelineTasks": timeline_tasks,
        "timelineDependencies": dependencies,
        "tasks": tasks,
        "assignments": assignments,
    }


async def project_version_board_snapshot(
    session: AsyncSession,
    project_id: UUID,
    version_id: UUID,
    board_id: UUID,
    user_id: UUID | None = None,
) -> dict[str, Any] | None:
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ))
    if not version:
        return None
    # Canvas previews need presentation fields and signed draft recovery, not
    # full BPMN schema/authority documents. Restores still hydrate and verify
    # those documents through the default reconstruction path.
    state = await reconstruct_version_state(session, version, hydrate_bpmn_authority=False)
    state["sections"].pop("bpmn_definitions", None)
    await _hydrate_large_fields(session, project_id, state)
    from .bpmn.draft_history import draft_view_state
    state = draft_view_state(state, project_id=project_id, copy_state=False)
    # Recovery has already been verified and overlaid. It is private and is
    # not part of a board snapshot, so do not copy it again during redaction.
    state["sections"].pop("bpmn_draft_recovery", None)
    if user_id is not None:
        state, _protected = await filter_version_state_for_user(session, project_id, user_id, state)
    return board_snapshot_from_version_state(state, board_id)


def _scheduled_task_label(state: dict[str, Any], schedule_id: str | None) -> str:
    sections = state.get("sections", {})
    schedule = sections.get("timeline_tasks", {}).get(str(schedule_id), {})
    task = sections.get("tasks", {}).get(str(schedule.get("task_id")), {})
    return str(task.get("title") or schedule_id or "Scheduled activity")


def _row_label(section_name: str, row: dict[str, Any], state: dict[str, Any]) -> str:
    if section_name == "project":
        return str(row.get("name") or "Project")
    if section_name == "canvas_nodes":
        label = row.get("label") if isinstance(row.get("label"), dict) else {}
        return str(label.get("text") or row.get("node_type") or "Canvas element")
    if section_name == "canvas_edges":
        return str(row.get("label") or "Canvas connection")
    if section_name == "timeline_placements":
        sections = state.get("sections", {})
        timeline = sections.get("timelines", {}).get(str(row.get("timeline_id")), {})
        board = sections.get("boards", {}).get(str(row.get("board_id")), {})
        return f"{timeline.get('name') or 'Timeline'} on {board.get('name') or 'board'}"
    if section_name == "timeline_tasks":
        task = state.get("sections", {}).get("tasks", {}).get(str(row.get("task_id")), {})
        return str(task.get("title") or "Scheduled activity")
    if section_name == "timeline_dependencies":
        predecessor = _scheduled_task_label(state, row.get("predecessor_id"))
        successor = _scheduled_task_label(state, row.get("successor_id"))
        return f"{predecessor} → {successor}"
    for key in ("name", "title", "label", "subject_label", "object_type", "dependency_type"):
        if row.get(key):
            return str(row[key])
    return str(row.get("id") or "Item")


def describe_diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    diff = diff_states(before, after)
    counts = {"added": 0, "updated": 0, "removed": 0, "total": 0}
    details: list[dict[str, Any]] = []
    before_sections = before.get("sections", {})
    after_sections = after.get("sections", {})
    ignored_fields = {"id", "project_id", "board_id", "timeline_id", "task_id", "model_object_id", "revision"}

    for name, changes in diff["sections"].items():
        if name == "bpmn_draft_recovery":
            continue
        added = [
            {"id": key, "label": _row_label(name, row, after)}
            for key, row in sorted(changes.get("added", {}).items())
        ]
        removed = [
            {"id": key, "label": _row_label(name, before_sections.get(name, {}).get(key, {}), before)}
            for key in changes.get("removed", [])
        ]
        updated = []
        for key, after_row in sorted(changes.get("updated", {}).items()):
            before_row = before_sections.get(name, {}).get(key, {})
            fields = sorted(
                field for field in before_row.keys() | after_row.keys()
                if field not in ignored_fields and before_row.get(field) != after_row.get(field)
            )
            updated.append({"id": key, "label": _row_label(name, after_row, after), "fields": fields})
        counts["added"] += len(added)
        counts["updated"] += len(updated)
        counts["removed"] += len(removed)
        details.append({
            "section": name,
            "label": SECTION_LABELS[name],
            "added": added,
            "updated": updated,
            "removed": removed,
        })
    counts["total"] = counts["added"] + counts["updated"] + counts["removed"]
    return counts, details


async def project_version_detail(
    session: AsyncSession,
    project_id: UUID,
    version_id: UUID,
    user_id: UUID | None = None,
) -> dict[str, Any] | None:
    row = (await session.execute(
        select(ProjectVersion, ProjectVersionArtifact.compressed_byte_count, User.display_name, User.email)
        .join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
        .join(User, User.id == ProjectVersion.created_by_id)
        .where(ProjectVersion.id == version_id, ProjectVersion.project_id == project_id)
    )).one_or_none()
    if not row:
        return None
    version, compressed_bytes, creator_name, creator_email = row
    after = await reconstruct_version_state(session, version)
    if version.parent_version_id:
        parent = await session.get(ProjectVersion, version.parent_version_id)
        before = await reconstruct_version_state(session, parent) if parent else empty_project_state()
    else:
        before = empty_project_state()
    from .bpmn.draft_history import draft_view_state
    before = draft_view_state(before, project_id=project_id)
    after = draft_view_state(after, project_id=project_id)
    protected = {"boards": 0, "items": 0}
    if user_id is not None:
        before, before_protected = await filter_version_state_for_user(session, project_id, user_id, before)
        after, protected = await filter_version_state_for_user(session, project_id, user_id, after)
        protected = {
            "boards": max(protected["boards"], before_protected["boards"]),
            "items": max(protected["items"], before_protected["items"]),
        }
    summary, details = describe_diff(before, after)
    payload = _version_payload(
        version,
        compressed_byte_count=compressed_bytes,
        creator_name=creator_name,
        creator_email=creator_email,
        is_latest=(await latest_project_version(session, project_id)).id == version.id,
    )
    return {**payload, "summary": summary, "sections": details, "protected_content": protected}


async def compare_project_versions(
    session: AsyncSession,
    project_id: UUID,
    from_version_id: UUID,
    to_version_id: UUID,
    user_id: UUID | None = None,
) -> dict[str, Any] | None:
    versions = list((await session.scalars(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.id.in_([from_version_id, to_version_id]),
        )
    )).all())
    by_id = {version.id: version for version in versions}
    before_version = by_id.get(from_version_id)
    after_version = by_id.get(to_version_id)
    if not before_version or not after_version:
        return None
    before, after = await reconstruct_version_state(session, before_version), await reconstruct_version_state(session, after_version)
    from .bpmn.draft_history import draft_view_state
    before = draft_view_state(before, project_id=project_id)
    after = draft_view_state(after, project_id=project_id)
    protected = {"boards": 0, "items": 0}
    if user_id is not None:
        before, before_protected = await filter_version_state_for_user(session, project_id, user_id, before)
        after, after_protected = await filter_version_state_for_user(session, project_id, user_id, after)
        protected = {
            "boards": max(before_protected["boards"], after_protected["boards"]),
            "items": max(before_protected["items"], after_protected["items"]),
        }
    summary, sections = describe_diff(before, after)
    return {
        "from_version": {
            "id": str(before_version.id),
            "sequence": before_version.sequence,
            "label": before_version.label,
        },
        "to_version": {
            "id": str(after_version.id),
            "sequence": after_version.sequence,
            "label": after_version.label,
        },
        "summary": summary,
        "sections": sections,
        "protected_content": protected,
    }
