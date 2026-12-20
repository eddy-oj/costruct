"""Signed baselines and recovery records for deferred BPMN canvas editing.

Only a fully verified canonical state can create a baseline. Later native
canvas edits can check its persisted fingerprints without reparsing the whole
normative document. This module never weakens the canonical validator.
"""
from __future__ import annotations

from datetime import date, datetime
import hashlib
import hmac
import json
import zlib
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

from sqlalchemy import LargeBinary, Text, cast, inspect, select
from sqlalchemy.orm import undefer

from ..config import settings
from ..models import BpmnDefinition, BpmnDraftBase, BpmnDraftEdit, ProjectVersion, ProjectVersionArtifact
from ..serialization import model_dict
from .schemas import BpmnDomainError
from .service import bpmn_canvas_projection_digest
from .draft_row_image import _DraftRowImage

_TABLES = WeakKeyDictionary()
MAX_DRAFT_SNAPSHOT_BYTES = 32_000_000
NODE_FIELDS = ("id", "model_object_id", "source_model_object_id", "board_id", "node_type",
    "x", "y", "width", "height", "style", "label", "layer_index", "lift", "parent_node_id",
    "locked", "hidden", "payload", "sort_order", "revision")
EDGE_FIELDS = ("id", "model_object_id", "board_id", "source_node_id", "target_node_id",
    "source", "target", "waypoints", "routing", "style", "label", "directed", "rewirable", "sort_order", "revision")


def _scalar(value):
    if type(value) is _DraftRowImage:
        return value._data
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError("The draft contains a value that cannot be recovered as JSON")


def canonical_draft_json(value):
    if type(value) is _DraftRowImage:
        return value._encoded
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False, default=_scalar).encode("utf-8")


def canonical_draft_row(row, fields):
    """Encode row fields without first recursively copying their JSON tree.

    The canonical encoder already converts UUIDs and dates, including nested
    values. Returning its independent bytes keeps the exact signed format.
    """
    return canonical_draft_json({field: getattr(row, field) for field in fields})


def _seal_canonical(purpose, encoded):
    """Sign bytes already produced by canonical_draft_json in this process."""
    key = hmac.new(settings.jwt_secret.encode(), b"costruct-bpmn-durable-draft-journal-v1", hashlib.sha256).digest()
    return hmac.new(key, purpose.encode()+b"\0"+encoded, hashlib.sha256).hexdigest()


def _seal(purpose, value):
    return _seal_canonical(purpose, canonical_draft_json(value))


def _drift(message):
    return BpmnDomainError("bpmn_draft_authority_drift", message)


async def draft_storage_available(session):
    engine = session.get_bind().engine
    known = _TABLES.get(engine)
    if known is not None:
        return known
    connection = await session.connection()
    available = await connection.run_sync(lambda sync: inspect(sync).has_table("bpmn_draft_bases")
                                         and inspect(sync).has_table("bpmn_draft_edits"))
    _TABLES[engine] = available
    return available


async def definition_storage_fingerprint(session, *, project_id, definition_id):
    """Hash exact stored authority bytes without decoding its large JSON."""
    columns = BpmnDefinition.__table__.c
    binary = session.get_bind().dialect.name == "sqlite"
    body_fields = ("semantic_document", "canonical_xml", "validation_report")
    header_fields = ("id", "project_id", "process_model_object_id", "standard_version",
                     "conformance_class", "revision", "validated_version_id", "updated_by_id")
    row = (await session.execute(select(
        *(columns[name] for name in header_fields),
        *(cast(columns[name], LargeBinary if binary else Text).label(name) for name in body_fields),
    ).where(columns.id == definition_id, columns.project_id == project_id))).mappings().one_or_none()
    if row is None:
        raise _drift("The draft's canonical definition is missing")
    digest = hashlib.sha256(canonical_draft_json({key: row[key] for key in header_fields}))
    for field in body_fields:
        value = row[field]
        raw = value if isinstance(value, bytes) else str(value).encode("utf-8")
        digest.update(field.encode())
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    return digest.hexdigest()


async def version_storage_fingerprint(session, *, project_id, version_id):
    if version_id is None:
        return "legacy-no-version"
    row = (await session.execute(select(
        ProjectVersion.id, ProjectVersion.project_id, ProjectVersion.parent_version_id,
        ProjectVersion.base_version_id, ProjectVersion.sequence, ProjectVersion.artifact_kind,
        ProjectVersion.chain_length, ProjectVersionArtifact.id.label("artifact_id"),
        ProjectVersionArtifact.payload_type, ProjectVersionArtifact.checksum,
        ProjectVersionArtifact.raw_byte_count, ProjectVersionArtifact.compressed_byte_count,
        ProjectVersionArtifact.payload,
    ).join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
      .where(ProjectVersion.id == version_id, ProjectVersion.project_id == project_id))).mappings().one_or_none()
    if row is None:
        raise _drift("The draft's validated version is missing")
    values = {key: value for key, value in row.items() if key != "payload"}
    values["stored_sha256"] = hashlib.sha256(bytes(row["payload"])).hexdigest()
    return hashlib.sha256(canonical_draft_json(values)).hexdigest()


def base_claims(base):
    return {key: getattr(base, key) for key in (
        "id", "definition_id", "project_id", "board_id", "process_id", "definition_revision",
        "validated_version_id", "definition_fingerprint", "version_fingerprint",
        "graph_sha256", "semantic_sha256", "diagram_sha256", "projection_sha256", "snapshot_sha256")}


def _valid_signature(purpose, claims, signature):
    try:
        return isinstance(signature, str) and hmac.compare_digest(_seal(purpose, claims), signature)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return False


def native_snapshot(state):
    def fields(row, names):
        return {name: row.get(name) for name in names} if isinstance(row, dict) else model_dict(row, *names)
    nodes = {str(node.id): fields(node, NODE_FIELDS) for node in state.nodes_by_key.values()}
    nodes[str(state.process.id)] = fields(state.process, NODE_FIELDS)
    return {
        "schema_version": 1,
        "nodes": nodes,
        "edges": {str(edge.id): fields(edge, EDGE_FIELDS) for edge in state.edges_by_key.values()},
        "model_objects": {str(key): dict(value) if isinstance(value, dict) else model_dict(
            value, "id", "project_id", "object_type", "name", "metadata_values")
            for key, value in state.model_objects_by_id.items()},
        "node_keys": {key: str(node.id) for key, node in state.nodes_by_key.items()},
        "edge_keys": {key: str(edge.id) for key, edge in state.edges_by_key.items()},
    }


async def record_verified_draft_base(session, state):
    """Internal hook after canonical validation; callers own the transaction."""
    if not await draft_storage_available(session):
        return None
    await session.flush()
    definition = state.definition
    try:
        from .draft_flow_creation import flow_recovery_snapshot
        encoded = canonical_draft_json({**native_snapshot(state), "flow_recovery": flow_recovery_snapshot(state)})
    except (ValueError, TypeError, OverflowError, RecursionError) as error:
        raise BpmnDomainError("bpmn_draft_snapshot_invalid", "Existing canvas metadata cannot be saved as a recoverable draft snapshot") from error
    if len(encoded) > MAX_DRAFT_SNAPSHOT_BYTES:
        raise BpmnDomainError("bpmn_draft_snapshot_too_large", "The recoverable canvas baseline exceeds its size limit")
    stored = b"BDJ1" + len(encoded).to_bytes(8, "big") + zlib.compress(encoded, level=3)
    base = BpmnDraftBase(
        id=uuid4(), definition_id=definition.id, project_id=definition.project_id,
        board_id=state.board.id, process_id=state.process.id,
        definition_revision=definition.revision, validated_version_id=definition.validated_version_id,
        definition_fingerprint=await definition_storage_fingerprint(session, project_id=definition.project_id, definition_id=definition.id),
        version_fingerprint=await version_storage_fingerprint(session, project_id=definition.project_id, version_id=definition.validated_version_id),
        graph_sha256=state.graph_sha256, semantic_sha256=state.semantic_sha256,
        diagram_sha256=state.diagram_sha256,
        projection_sha256=bpmn_canvas_projection_digest(state.process, state.nodes_by_key, state.edges_by_key,
                                                       state.model_objects_by_id, encoding="orjson"),
        snapshot_sha256=hashlib.sha256(stored).hexdigest(), snapshot=stored,
    )
    base.signature = _seal("base", base_claims(base))
    existing = await session.scalar(select(BpmnDraftBase).where(
        BpmnDraftBase.definition_id == base.definition_id,
        BpmnDraftBase.board_id == base.board_id, BpmnDraftBase.process_id == base.process_id,
        BpmnDraftBase.definition_fingerprint == base.definition_fingerprint,
        BpmnDraftBase.version_fingerprint == base.version_fingerprint,
        BpmnDraftBase.projection_sha256 == base.projection_sha256,
        BpmnDraftBase.snapshot_sha256 == base.snapshot_sha256,
        BpmnDraftBase.graph_sha256 == base.graph_sha256,
        BpmnDraftBase.semantic_sha256 == base.semantic_sha256,
        BpmnDraftBase.diagram_sha256 == base.diagram_sha256,
    ).order_by(BpmnDraftBase.created_at.desc()).limit(1))
    if existing is not None:
        await verify_saved_draft_base(session, existing)
        return existing
    session.add(base)
    await session.flush()
    return base


async def verify_saved_draft_base(session, base):
    if not _valid_signature("base", base_claims(base), base.signature):
        raise _drift("The saved draft baseline has an invalid integrity signature")
    raw = await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id == base.id))
    if raw is None or hashlib.sha256(bytes(raw)).hexdigest() != base.snapshot_sha256:
        raise _drift("The saved draft recovery snapshot is damaged")
    return base


async def read_draft_snapshot(session, base):
    await verify_saved_draft_base(session, base)
    stored = bytes(await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id == base.id)))
    return decode_draft_snapshot(base, stored)


def decode_draft_snapshot(base, stored):
    """Verify a self-contained recovery snapshot, including history copies."""
    if not _valid_signature("base", base_claims(base), base.signature):
        raise _drift("The saved draft baseline has an invalid integrity signature")
    if hashlib.sha256(stored).hexdigest() != base.snapshot_sha256:
        raise _drift("The saved draft recovery snapshot is damaged")
    if len(stored) < 12 or stored[:4] != b"BDJ1":
        raise _drift("The saved draft recovery snapshot has an unsupported format")
    expected = int.from_bytes(stored[4:12], "big")
    if expected > MAX_DRAFT_SNAPSHOT_BYTES:
        raise _drift("The saved draft recovery snapshot exceeds its size limit")
    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(stored[12:], MAX_DRAFT_SNAPSHOT_BYTES + 1)
        if len(raw) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("Incomplete or oversized recovery snapshot")
        value = json.loads(raw)
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError, zlib.error) as error:
        raise _drift("The saved draft recovery snapshot cannot be decoded") from error
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise _drift("The saved draft recovery snapshot has an unsupported schema")
    return value


async def verify_draft_base(session, base, *, project_id, definition_id, board_id, process_id):
    if (base.project_id, base.definition_id, base.board_id, base.process_id) != (project_id, definition_id, board_id, process_id):
        raise _drift("The draft baseline belongs to a different process")
    await verify_saved_draft_base(session, base)
    if await definition_storage_fingerprint(session, project_id=project_id, definition_id=definition_id) != base.definition_fingerprint:
        raise _drift("The canonical definition changed after this draft baseline was checked")
    if await version_storage_fingerprint(session, project_id=project_id, version_id=base.validated_version_id) != base.version_fingerprint:
        raise _drift("The draft's validated version changed after its baseline was checked")
    return base



COMPACT_RECOVERY_FORMAT = "changed-fields-v1"


def _compact_recovery_rows(before, after):
    """Store owned fields after full row/scope/persistence checks succeeded.

    The signed projection still covers the entire live process. The writer
    uses full images; only its durable recovery copy omits untouched fields.
    Keep identity and revisions to make each recovery target self-describing.
    """
    compact_before, compact_after = {}, {}
    for section, rows in after.items():
        compact_before[section], compact_after[section] = {}, {}
        for key, replacement in rows.items():
            original = before[section][key]
            if original is None or replacement is None:
                raise _drift("Compact recovery requires identity-preserving edits")
            fields = {field for field in replacement
                      if field in {"id", "revision"} or original[field] != replacement[field]}
            compact_before[section][key] = {field: original[field] for field in fields}
            compact_after[section][key] = {field: replacement[field] for field in fields}
    return compact_before, compact_after


def _verify_recovery_row_format(edit):
    row_format = edit.receipt.get("recovery_row_format")
    if row_format is None:
        return  # Existing full-image journals remain valid and replayable.
    if row_format != COMPACT_RECOVERY_FORMAT:
        raise _drift("This saved edit uses an unsupported recovery format")
    contracts = {"nodes": NODE_FIELDS, "edges": EDGE_FIELDS,
                 "model_objects": ("id", "project_id", "object_type", "name", "metadata_values")}
    before, after = edit.before_rows, edit.after_rows
    if not isinstance(before, dict) or not isinstance(after, dict) or set(before) != set(after) or set(after) - set(contracts):
        raise _drift("The saved recovery sections are inconsistent")
    for section, rows in after.items():
        if not isinstance(rows, dict) or not isinstance(before[section], dict) or set(rows) != set(before[section]):
            raise _drift("The saved recovery targets are inconsistent")
        for key, replacement in rows.items():
            original = before[section][key]
            if not isinstance(original, dict) or not isinstance(replacement, dict) or set(original) != set(replacement):
                raise _drift("The saved recovery fields are inconsistent")
            fields = set(replacement)
            required = {"id", "revision"} if "revision" in contracts[section] else {"id"}
            if not required <= fields or fields - set(contracts[section]) or original["id"] != key or replacement["id"] != key:
                raise _drift("The saved recovery target has lost its field contract")
            if "revision" in fields and (type(original["revision"]) is not int or type(replacement["revision"]) is not int
                    or replacement["revision"] != original["revision"] + 1):
                raise _drift("The saved recovery target has inconsistent revisions")


def edit_claims(edit):
    return {key: getattr(edit, key) for key in (
        "id", "base_id", "project_id", "definition_id", "board_id", "process_id", "actor_key", "actor_name",
        "client_request_id", "request_sha256", "board_revision", "previous_signature",
        "operations", "before_rows", "after_rows", "projection_sha256", "receipt")}


def sign_draft_edit(edit):
    edit.signature = _seal("edit", edit_claims(edit))
    sign_draft_resolution(edit)


def sign_draft_resolution(edit):
    edit.resolution_signature = _seal("resolution", {
        "id": edit.id, "signature": edit.signature, "pending": edit.pending,
        "materialized_version_id": edit.materialized_version_id,
    })


def verify_draft_edit(edit):
    if edit.actor_id is not None and str(edit.actor_id) != edit.actor_key:
        raise _drift("A saved draft edit has an inconsistent author")
    if not _valid_signature("edit", edit_claims(edit), edit.signature):
        raise _drift("A saved draft edit has an invalid integrity signature")
    if not _valid_signature("resolution", {
        "id": edit.id, "signature": edit.signature, "pending": edit.pending,
        "materialized_version_id": edit.materialized_version_id,
    }, edit.resolution_signature):
        raise _drift("A saved draft edit has an invalid completion marker")
    _verify_recovery_row_format(edit)
    from .draft_translation_scopes import verify_translation_scopes
    verify_translation_scopes(edit)
    return edit


async def read_draft_chain(session, *, base):
    await verify_saved_draft_base(session, base)
    rows = list(await session.scalars(select(BpmnDraftEdit).where(
        BpmnDraftEdit.base_id == base.id).order_by(BpmnDraftEdit.board_revision)
        .execution_options(populate_existing=True)))
    previous = ""
    revision = -1
    for edit in rows:
        verify_draft_edit(edit)
        if (edit.project_id, edit.definition_id, edit.board_id, edit.process_id) != (
                base.project_id, base.definition_id, base.board_id, base.process_id):
            raise _drift("A saved draft edit belongs to a different process")
        if edit.previous_signature != previous or edit.board_revision <= revision:
            raise _drift("The saved draft edit sequence is incomplete")
        previous, revision = edit.signature, edit.board_revision
    return rows


async def load_draft_projection(session, base):
    """Read only live canvas rows and catalogue fields; no normative DTO parse."""
    from types import SimpleNamespace
    from ..models import Board, CanvasNode, ModelObject
    from .canvas_query import read_process_nodes, read_process_edges, read_catalogue_rows
    from .service import BPMN_STRUCTURAL_TYPES, BPMN_CONTENT_TYPES
    from .normative_authoring_service import _definition_projections, _require_exact_projection
    header = (await session.execute(select(BpmnDefinition.id, BpmnDefinition.project_id,
        BpmnDefinition.process_model_object_id, BpmnDefinition.revision).where(
        BpmnDefinition.id == base.definition_id, BpmnDefinition.project_id == base.project_id))).one_or_none()
    if header is None or header.revision != base.definition_revision:
        raise _drift("The draft's canonical definition revision changed")
    definition = SimpleNamespace(**header._mapping)
    projections = await _definition_projections(session, project_id=base.project_id, definition=definition, lock=True)
    _require_exact_projection(projections, board_id=base.board_id, process_id=base.process_id)
    nodes = await read_process_nodes(session, process_id=base.process_id, board_id=base.board_id,
        node_types=BPMN_STRUCTURAL_TYPES | BPMN_CONTENT_TYPES, lock=True)
    by_key = {}
    for node in nodes:
        if node.node_type not in BPMN_STRUCTURAL_TYPES | BPMN_CONTENT_TYPES:
            raise _drift("A non-BPMN row claims ownership of this process")
        key = str((node.payload or {}).get("bpmn_semantic_key") or node.id)
        if key in by_key:
            raise _drift("The draft process repeats a semantic node key")
        by_key[key] = node
    by_id = {node.id: node for node in nodes}
    process = by_id.get(base.process_id)
    if process is None or process.node_type != "bpmnContainer":
        raise _drift("The draft process is missing")
    edges = await read_process_edges(session, board_id=base.board_id, node_ids=set(by_id), lock=True)
    edge_keys = {}
    for edge in edges:
        if (edge.style or {}).get("bpmnFlow") is not True:
            continue
        if edge.source_node_id not in by_id or edge.target_node_id not in by_id:
            raise _drift("A draft connector crosses the governed process boundary")
        key = str((edge.style or {}).get("bpmn_semantic_key") or edge.id)
        if key in edge_keys:
            raise _drift("The draft process repeats a semantic connector key")
        edge_keys[key] = edge
    model_ids = {row.model_object_id for row in [*nodes, *edge_keys.values()] if row.model_object_id}
    models = await read_catalogue_rows(session, model_ids=model_ids, lock=True)
    if set(models) != model_ids or any(row["project_id"] != base.project_id for row in models.values()):
        raise _drift("The draft process references a missing or foreign catalogue item")
    return SimpleNamespace(process=process, nodes_by_key=by_key, edges_by_key=edge_keys,
        model_objects_by_id=models, definition=definition, board=SimpleNamespace(id=base.board_id))


def draft_projection_sha256(state):
    return bpmn_canvas_projection_digest(state.process, state.nodes_by_key, state.edges_by_key,
                                        state.model_objects_by_id, encoding="orjson")


async def _draft_writer_access(session, base, user_id, *, lock=True):
    from ..models import User
    from ..content_access import require_content_permission
    from ..dependencies import require_project_role
    from fastapi import HTTPException
    from ..entitlements import lock_project_collaboration_boundary
    if lock:
        project, organization = await lock_project_collaboration_boundary(session, base.project_id)
        await session.refresh(project)
        await session.refresh(organization)
    actor_query = select(User).where(User.id == user_id)
    if lock:
        actor_query = actor_query.with_for_update()
    actor = await session.scalar(actor_query.execution_options(populate_existing=True))
    if actor is None or not actor.is_active:
        raise HTTPException(status_code=403, detail="This account cannot edit the process")
    await require_project_role(session, base.project_id, actor, "editor")
    definition_model = await session.scalar(select(BpmnDefinition.process_model_object_id).where(
        BpmnDefinition.id == base.definition_id, BpmnDefinition.project_id == base.project_id))
    if definition_model is None:
        raise _drift("The draft process no longer has a canonical definition")
    await require_content_permission(session, base.project_id, actor, "model_object", definition_model, "edit")
    await require_content_permission(session, base.project_id, actor, "board", base.board_id, "edit")
    return actor


def _check_parent_cycles(nodes):
    finished = set()
    for node_id in nodes:
        path, visiting = [], set()
        cursor = node_id
        while cursor in nodes and cursor not in finished:
            if cursor in visiting:
                raise _drift("The draft would create a circular canvas hierarchy")
            visiting.add(cursor)
            path.append(cursor)
            parent = nodes[cursor].get("parent_node_id")
            cursor = str(parent) if parent else None
        finished.update(path)


def _stable_projection_membership(before, after):
    """Allow sparse verification only when identity and containment stay fixed."""
    permitted = {"nodes": {"label", "x", "y", "width", "height", "revision"},
        "edges": {"label", "source", "target", "waypoints", "routing", "style", "revision"},
        "model_objects": {"name"}}
    if set(before) != set(after):
        return False
    for section, rows in after.items():
        if section not in permitted or set(rows) != set(before[section]):
            return False
        for key, replacement in rows.items():
            original = before[section][key]
            if original is None or replacement is None or set(original) != set(replacement):
                return False
            changed = {field for field in original if original[field] != replacement[field]}
            if changed - permitted[section]:
                return False
            if section == "edges" and "style" in changed:
                old, new = original["style"] or {}, replacement["style"] or {}
                if any(old.get(field) != new.get(field) for field in old.keys() | new.keys() if field != "manualRoute"):
                    return False
    return True


async def _read_stable_draft_changes(session, base, state, before, after):
    """Check actual stored replacements, reusing unchanged locked native rows.

    The complete pre-edit scope and signed projection were verified after the
    board claim. A typed scalar/geometry compiler cannot alter membership, so
    avoid decoding that same complete canvas again after a small write.
    """
    from types import SimpleNamespace
    from ..models import CanvasNode, CanvasEdge, ModelObject
    from .canvas_query import read_canvas_rows
    replacements = {}
    contracts = {"nodes": (CanvasNode, NODE_FIELDS), "edges": (CanvasEdge, EDGE_FIELDS),
        "model_objects": (ModelObject, ("id", "project_id", "object_type", "name", "metadata_values"))}
    for section, images in after.items():
        if not images:
            continue
        model, fields = contracts[section]
        scope = model.project_id == base.project_id if section == "model_objects" else model.board_id == base.board_id
        rows = await read_canvas_rows(session, select(model).where(scope, model.deleted_at.is_(None),
            model.id.in_([UUID(key) for key in images])), model, read_only=True)
        actual = {str(row.id): row for row in rows}
        if set(actual) != set(images):
            raise _drift("A stored draft row is missing from its process")
        for key, row in actual.items():
            if canonical_draft_json({field: row[field] for field in fields}) != canonical_draft_json(images[key]):
                raise _drift("The stored canvas change does not match its recoverable draft record")
        replacements[section] = actual
    nodes, edges, models = dict(state.nodes_by_key), dict(state.edges_by_key), dict(state.model_objects_by_id)
    node_keys = {str(row.id): key for key, row in nodes.items()}
    edge_keys = {str(row.id): key for key, row in edges.items()}
    process = state.process
    for key, row in replacements.get("nodes", {}).items():
        nodes[node_keys[key]] = row
        if row.id == base.process_id:
            process = row
    for key, row in replacements.get("edges", {}).items():
        edges[edge_keys[key]] = row
    for row in replacements.get("model_objects", {}).values():
        models[row.id] = row
    return SimpleNamespace(process=process, nodes_by_key=nodes, edges_by_key=edges,
        model_objects_by_id=models, definition=state.definition, board=state.board)


async def append_verified_draft_rows(session, *, base, user_id, client_request_id,
                                     expected_board_revision, operations, before_rows, after_rows,
                                     _compiled_operations=None, _history_replay=None, _replay_only=False):
    """Atomically persist a compiled native edit and its signed recovery record.

    A native operation compiler must first check type conversions, references
    and supported fields. This internal writer rechecks access, ownership,
    locks, before-images and the current signed projection. It never commits
    the caller's transaction or materializes a canonical BPMN document.
    """
    from copy import deepcopy
    from sqlalchemy.types import Uuid
    from ..models import Board, CanvasNode, CanvasEdge, ModelObject, utc_now
    from ..board_revisions import claim_board_revision, BoardRevisionConflict
    from ..content_access import require_content_permission
    from ..events import next_project_sequence

    actor = await _draft_writer_access(session, base, user_id, lock=not _replay_only)
    before_rows = json.loads(canonical_draft_json(before_rows))
    after_rows = json.loads(canonical_draft_json(after_rows))
    if len(canonical_draft_json({"before": before_rows, "after": after_rows, "operations": operations})) > MAX_DRAFT_SNAPSHOT_BYTES:
        raise BpmnDomainError("bpmn_draft_edit_too_large", "This draft edit exceeds its recoverable size limit")
    request_hash = hashlib.sha256(canonical_draft_json({
        "project_id": base.project_id, "definition_id": base.definition_id,
        "board_id": base.board_id, "process_id": base.process_id, "operations": operations,
    })).hexdigest()
    if not client_request_id or len(client_request_id) > 100:
        raise BpmnDomainError("bpmn_draft_request_invalid", "The draft request needs a bounded request identifier")
    replay = await session.scalar(select(BpmnDraftEdit).where(
        BpmnDraftEdit.definition_id == base.definition_id, BpmnDraftEdit.actor_key == str(user_id),
        BpmnDraftEdit.client_request_id == client_request_id))
    if replay is not None:
        verify_draft_edit(replay)
        if replay.request_sha256 != request_hash:
            raise BpmnDomainError("bpmn_idempotency_key_reused", "This draft request identifier was already used for a different edit")
        replay_objects = {row.get("model_object_id") for row in (
            replay.receipt.get("changed_nodes", []) + replay.receipt.get("changed_edges", []))
            if row.get("model_object_id")}
        if replay_objects:
            from ..content_access_bulk import require_model_object_edit_permissions
            # An acknowledgement retry does not edit or resurrect its items.
            # Archived rows still obey their current folder/policy access.
            await require_model_object_edit_permissions(session, base.project_id, actor.id,
                {UUID(str(object_id)) for object_id in replay_objects}, include_deleted=True)
        return deepcopy(replay.receipt)
    if _replay_only:
        return None
    await verify_draft_base(session, base, project_id=base.project_id, definition_id=base.definition_id,
                            board_id=base.board_id, process_id=base.process_id)
    try:
        board = await claim_board_revision(session, board_id=base.board_id, project_id=base.project_id,
                                           expected_revision=expected_board_revision)
    except BoardRevisionConflict as error:
        raise BpmnDomainError("stale_board_revision", str(error)) from None
    # SQLite grants its writer boundary at the compare-and-swap. Recheck any
    # access revoked while we waited, rather than using pre-claim ORM values.
    actor = await _draft_writer_access(session, base, user_id)
    state = await load_draft_projection(session, base)
    latest = await session.scalar(select(BpmnDraftEdit).where(
        BpmnDraftEdit.definition_id == base.definition_id).order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
    if latest is not None:
        verify_draft_edit(latest)
        if latest.pending and latest.base_id != base.id:
            raise _drift("Another canonical baseline already owns the pending drafts")
    expected_projection = latest.projection_sha256 if latest is not None and latest.pending else base.projection_sha256
    if draft_projection_sha256(state) != expected_projection:
        raise _drift("The saved canvas changed outside its recoverable draft sequence")
    if state.process.locked:
        raise BpmnDomainError("bpmn_process_locked", "Unlock this process before editing its contents")
    compiled_before_images = None
    translation_scopes = {}
    if _compiled_operations is not None:
        from .draft_operations import compile_draft_operations
        from .draft_restore_bundle import expand_restore_operations
        _compiled_operations, restore_only = expand_restore_operations(_compiled_operations)
        before_rows, after_rows = await compile_draft_operations(session, base=base,
            operations=_compiled_operations, _verified_native_state=state,_actor_id=actor.id, _restore_only=restore_only, _translation_scopes=translation_scopes)
        compiled_before_images = before_rows
        # One normalization owns both compiler images and checks their exact
        # combined encoded size, without encoding each large image twice.
        encoded_images = canonical_draft_json({"before": before_rows, "after": after_rows, "operations": operations})
        if len(encoded_images) > MAX_DRAFT_SNAPSHOT_BYTES:
            raise BpmnDomainError("bpmn_draft_edit_too_large", "This draft edit exceeds its recoverable size limit")
        images = json.loads(encoded_images)
        before_rows, after_rows = images["before"], images["after"]
    allowed = {
        "nodes": ({str(row.id): row for row in state.nodes_by_key.values()}, CanvasNode, NODE_FIELDS),
        "edges": ({str(row.id): row for row in state.edges_by_key.values()}, CanvasEdge, EDGE_FIELDS),
        "model_objects": ({str(key): value for key, value in state.model_objects_by_id.items()},
                          ModelObject, ("id", "project_id", "object_type", "name", "metadata_values")),
    }
    if set(before_rows) - set(allowed) or set(after_rows) - set(allowed):
        raise _drift("The draft contains an unsupported canvas section")
    wanted_nodes = {key: dict(row) for key, row in allowed["nodes"][0].items()}
    for key, row in after_rows.get("nodes", {}).items():
        if row is None:
            wanted_nodes.pop(key, None)
        else:
            wanted_nodes[key] = row
    _check_parent_cycles(wanted_nodes)
    for key, row in wanted_nodes.items():
        parent = row.get("parent_node_id")
        if key != str(base.process_id) and parent is not None and str(parent) not in wanted_nodes:
            raise _drift("A draft element cannot reference a parent outside this process")
    # Validate the complete target set before choosing a bounded access path.
    # All resource IDs come from the verified native scope, never client rows.
    object_ids = set()
    created_edge_ids = {str(operation.client_edge_id) for operation in (_compiled_operations or ())
                        if operation.kind == "create_flow"}
    from .draft_node_creation import catalogue_id
    created_node_ids = {str(operation.client_node_id) for operation in (_compiled_operations or ())
                        if operation.kind == "create_node"}
    created_model_ids = {str(catalogue_id(UUID(key))) for key in created_node_ids}
    restored_node_ids = {str(operation.client_node_id) for operation in (_compiled_operations or ()) if operation.kind=="restore_node"}
    created_node_ids.update(restored_node_ids)
    for key in restored_node_ids:
        row=after_rows.get("nodes",{}).get(key)
        model_id=row.get("model_object_id") if row else None
        if model_id and before_rows.get("model_objects",{}).get(model_id,"existing") is None:
            created_model_ids.add(model_id)
    created_ids = {"nodes": created_node_ids, "model_objects": created_model_ids}
    if _history_replay is not None:
        from .draft_membership_history import verify_replay_rows
        proved = verify_replay_rows(_history_replay,base,user_id,client_request_id,
            expected_board_revision,before_rows,after_rows)
        created_edge_ids.update(proved.get("edges",set()))
        created_node_ids.update(proved.get("nodes",set()))
        created_model_ids.update(proved.get("model_objects",set()))
    if created_model_ids:
        # Some restored catalogue items are already live because other boards
        # reference them. They retain their current inherited access controls.
        object_ids.update(await session.scalars(select(ModelObject.id).where(
            ModelObject.id.in_([UUID(key) for key in created_model_ids]),
            ModelObject.project_id == base.project_id)))
    existing_model_ids={row["model_object_id"] for key,row in after_rows.get("nodes",{}).items()
        if key in created_node_ids and row is not None and row.get("model_object_id") and row["model_object_id"] not in created_model_ids}
    if existing_model_ids:
        found=set(await session.scalars(select(ModelObject.id).where(ModelObject.project_id==base.project_id,
            ModelObject.id.in_([UUID(key) for key in existing_model_ids]),ModelObject.deleted_at.is_(None))))
        if {str(key) for key in found}!=existing_model_ids:raise _drift("A restored node references an unavailable catalogue item")
        object_ids.update(found)
    for key in created_node_ids:
        if key not in wanted_nodes:continue # Created and removed in this batch.
        parent = wanted_nodes[key].get("parent_node_id")
        seen = set()
        while parent is not None and str(parent) in wanted_nodes and str(parent) not in seen:
            seen.add(str(parent));row=wanted_nodes[str(parent)]
            if row.get("locked") or row.get("hidden"):
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the destination containers before adding an element")
            if row.get("model_object_id") and str(row["model_object_id"]) not in created_model_ids:
                object_ids.add(UUID(str(row["model_object_id"])))
            parent=row.get("parent_node_id")
    target_count = 0
    for section,(scoped,model,fields) in allowed.items():
        before,after = before_rows.get(section,{}),after_rows.get(section,{})
        new_keys = set(after) - set(scoped)
        allowed_new = created_edge_ids if section == "edges" else created_ids.get(section,set())
        if (set(before) != set(after) or new_keys - allowed_new
            or any(before[key] is not None or after[key] is None for key in new_keys)):
            raise _drift("Every draft replacement requires a scoped target and its exact before-image")
        target_count += len(after)
        for key in after:
            current = scoped.get(key) or after[key]
            object_id = UUID(key) if section == "model_objects" else current.get("model_object_id")
            if object_id and str(object_id) not in created_model_ids:
                object_ids.add(UUID(str(object_id)))
    bulk_access = len(object_ids)>1 or bool(created_node_ids and object_ids)
    if bulk_access:
        from ..content_access_bulk import require_model_object_edit_permissions
        await require_model_object_edit_permissions(session,base.project_id,actor.id,object_ids,
            include_deleted=bool(restored_node_ids or _history_replay is not None))
    checked_objects = set()
    loaded_targets = {}
    if bulk_access or target_count>4:
        # Fetch once before changing anything. With access already resolved,
        # this avoids auto-flushing every preceding row before the next SELECT.
        for section,(scoped,model,fields) in allowed.items():
            ids = {UUID(key) for key in after_rows.get(section,{})}
            if ids:
                loaded_targets[section] = {str(row.id):row for row in await session.scalars(
                    select(model).where(model.id.in_(ids)).order_by(model.id)
                    .with_for_update().execution_options(populate_existing=True))}
    # A large creation/restoration needs independent journal and ORM values.
    # Clone the normalized JSON once, then transfer those independent values
    # into new/restored rows rather than deep-copying every field in Python.
    # Scalar edits keep their existing sparse changed-field copy path.
    write_images=None
    if _compiled_operations is not None and len(created_node_ids)+len(created_edge_ids)>1:
        from .draft_recovery_batch import _own_verified_rows
        write_images=_own_verified_rows(after_rows)
    changed = {"nodes": [], "edges": [], "model_objects": []}
    # Parent checks share the verified scope; do not scan every node for each ancestor.
    scoped_nodes_by_id = {row.id: row for row in state.nodes_by_key.values()}
    scoped_nodes_by_id[state.process.id] = state.process
    write_sections = list(allowed.items())
    if created_node_ids:
        # Catalogue rows must exist before an autoflush can insert their shapes.
        write_sections.sort(key=lambda item: item[0] != "model_objects")
    for section, (scoped, model, fields) in write_sections:
        before = before_rows.get(section, {})
        after = after_rows.get(section, {})
        if set(before) != set(after):
            raise _drift("Every draft row replacement requires its exact before-image")
        items=list(after.items());flush_before=set()
        if section == "nodes" and created_node_ids:
            from .draft_node_creation import ordered_node_write_items
            items,flush_before=ordered_node_write_items(after,created_node_ids,loaded_targets)
        for key, replacement in items:
            if key in flush_before:await session.flush()
            current = scoped.get(key)
            if current is None and section != "edges":
                from .draft_node_creation import write_created_row
                await write_created_row(session,section=section,key=key,replacement=(write_images[section][key] if write_images is not None else replacement),fields=fields,
                    base=base,created_ids=created_ids,wanted_nodes=wanted_nodes,loaded_targets=loaded_targets,history_replay=_history_replay is not None,existing_model_ids=existing_model_ids,_transfer_owned_values=write_images is not None)
                changed[section].append(key)
                continue
            if current is None:
                if (section != "edges" or key not in created_edge_ids or before[key] is not None
                    or replacement is None or set(replacement) != set(fields)
                    or replacement["id"] != key or replacement["board_id"] != str(base.board_id)
                    or any(str(replacement[field]) not in wanted_nodes for field in ("source_node_id", "target_node_id"))):
                    raise _drift("The draft creation changed its scoped identity or field contract")
                # Only the typed compiler can reach this path. It has locked
                # and verified any signed deleted row before planning reuse;
                # raw row-image callers cannot create or resurrect items.
                target = (loaded_targets[section].get(key) if section in loaded_targets
                          else await session.get(model, UUID(key)))
                if target is not None and (target.deleted_at is None or target.board_id != base.board_id
                    or (target.style or {}).get("bpmn_semantic_key") != replacement["style"].get("bpmn_semantic_key")):
                    raise _drift("The new connector identity is already in use or belongs to another scope")
                if target is None:
                    target = model(id=UUID(key));session.add(target)
                if replacement.get("model_object_id") and not bulk_access:
                    await require_content_permission(session, base.project_id, actor, "model_object", UUID(replacement["model_object_id"]), "edit")
                write_values=write_images[section][key] if write_images is not None else replacement
                for field in fields:
                    value = write_values[field]
                    if value is not None and isinstance(model.__table__.c[field].type, Uuid):value = UUID(str(value))
                    setattr(target,field,value if write_images is not None else deepcopy(value))
                target.deleted_at = None
                changed[section].append(key)
                continue
            old = {field: current.get(field) for field in fields} if isinstance(current, dict) else model_dict(current, *fields)
            old_encoded = canonical_draft_json(old)
            old = json.loads(old_encoded)
            expected_before = (compiled_before_images[section][key]
                               if compiled_before_images is not None else before[key])
            if old_encoded != canonical_draft_json(expected_before):
                raise BpmnDomainError("bpmn_normative_authority_snapshot_conflict", "The edited canvas item changed before it could be saved")
            if section == "nodes":
                cursor, visited = current, set()
                while cursor is not None and cursor.id not in visited:
                    visited.add(cursor.id)
                    if cursor.locked:
                        raise BpmnDomainError("bpmn_element_locked", "Unlock this element and its containing lane before editing it")
                    cursor = scoped_nodes_by_id.get(cursor.parent_node_id)
                if current.id == base.process_id and replacement is None:
                    raise _drift("The process root cannot be removed through an ordinary draft edit")
            if section == "edges" and (current.style or {}).get("locked"):
                raise BpmnDomainError("bpmn_element_locked", "Unlock this connector before editing it")
            object_id = current.get("model_object_id") if isinstance(current, dict) else current.model_object_id
            if section == "model_objects":
                object_id = UUID(key)
            if object_id and str(object_id) not in created_model_ids and not bulk_access and object_id not in checked_objects:
                await require_content_permission(session, base.project_id, actor, "model_object", object_id, "edit")
                checked_objects.add(object_id)
            target = (loaded_targets[section].get(key) if section in loaded_targets
                      else await session.get(model, UUID(key)))
            if target is None or target.deleted_at is not None:
                raise _drift("The edited canvas item was removed")
            if section in loaded_targets and canonical_draft_row(target,fields) != old_encoded:
                raise BpmnDomainError("bpmn_normative_authority_snapshot_conflict", "The edited item changed before the bulk write acquired it")
            if replacement is None:
                target.deleted_at = utc_now()
                if hasattr(target, "revision"):
                    target.revision += 1
            else:
                if set(replacement) != set(fields) or str(replacement.get("id")) != key:
                    raise _drift("A draft row replacement changed its identity or field contract")
                fixed = {"id", "board_id", "project_id", "model_object_id", "source_model_object_id"}
                if any(replacement.get(field) != old.get(field) for field in fixed & set(fields)):
                    raise _drift("The draft attempted to change an item's owning scope")
                if section == "nodes" and any(replacement[field] != old[field] for field in ("locked", "hidden")):
                    raise _drift("Draft element edits cannot change access or visibility controls")
                if "revision" in fields and replacement["revision"] != old["revision"] + 1:
                    raise _drift("A draft edit must advance the item's current revision")
                for field in fields:
                    # Bulk targets were freshly locked and their exact complete
                    # before-image checked above. Do not parse/copy unchanged
                    # UUIDs and fields only to compare them with the same value.
                    if field == "id" or (section in loaded_targets and replacement[field] == old[field]):
                        continue
                    value = replacement[field]
                    if value is not None and isinstance(model.__table__.c[field].type, Uuid):
                        value = UUID(str(value))
                    if value != getattr(target, field):
                        setattr(target, field, deepcopy(value))
            changed[section].append(key)
        if (section == "model_objects" and created_model_ids) or (section == "nodes" and created_node_ids):
            # ORM mappers do not declare object relationships. Flush catalogue
            # then shapes before inserting their dependent shapes/connectors.
            await session.flush()
    # Reading the complete native projection checks dangling/foreign endpoints
    # after a deletion or rewire, in the same rollback-safe transaction.
    await session.flush()
    final = (await _read_stable_draft_changes(session, base, state, before_rows, after_rows)
             if _compiled_operations is not None and _stable_projection_membership(before_rows, after_rows)
             else await load_draft_projection(session, base))
    final_hash = draft_projection_sha256(final)
    sequence = await next_project_sequence(session, base.project_id)
    edit_id = uuid4()
    continuing = latest is not None and latest.pending and latest.base_id == base.id
    pending_count = latest.receipt.get("pending_edit_count") if continuing else 0
    if pending_count is None:
        from sqlalchemy import func
        pending_count = await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(
            BpmnDraftEdit.base_id == base.id, BpmnDraftEdit.pending.is_(True)))
    receipt = {
        "format": "costruct.bpmn.draft-edit-result.v1",
        "draft_id": str(edit_id), "base_id": str(base.id), "project_id": str(base.project_id),
        "definition_id": str(base.definition_id), "definition_revision": base.definition_revision,
        "board_id": str(base.board_id), "board_revision": board.revision, "process_id": str(base.process_id),
        "project_sequence": sequence, "requires_validation": True, "operation": "draft_canvas_patch",
        "pending_edit_count": pending_count + 1,
        "pending_node_ids": sorted(set(latest.receipt.get("pending_node_ids", latest.receipt.get("changed_node_ids", [])) if continuing else []) | set(changed["nodes"])),
        "pending_edge_ids": sorted(set(latest.receipt.get("pending_edge_ids", latest.receipt.get("changed_edge_ids", [])) if continuing else []) | set(changed["edges"])),
        "changed_node_ids": changed["nodes"], "changed_edge_ids": changed["edges"],
        "base_graph_sha256": base.graph_sha256, "result_graph_sha256": base.graph_sha256,
        "semantic_sha256": base.semantic_sha256, "diagram_sha256": base.diagram_sha256,
        "current_version_id": str(base.validated_version_id) if base.validated_version_id else None,
        "canvas_changed": final_hash != expected_projection,
    }
    if translation_scopes:
        from .draft_translation_scopes import FORMAT
        # A final deletion discards intermediate geometry in this atomic
        # request. Only surviving connectors retain its implicit label shift;
        # a later restore must match the signed tombstone's actual positions.
        effective={index:{'root_key':scope['root_key'],
            'edge_keys':[key for key in scope['edge_keys'] if key in final.edges_by_key]}
            for index,scope in translation_scopes.items()}
        receipt['translation_scopes']={'format':FORMAT,'operations':effective}
    from .normative_authoring_service import _changed_node_view, _changed_edge_view
    final_nodes = {str(row.id): row for row in final.nodes_by_key.values()}
    final_edges = {str(row.id): row for row in final.edges_by_key.values()}
    receipt["changed_nodes"] = [_changed_node_view(final_nodes[key]) for key in changed["nodes"] if key in final_nodes]
    receipt["changed_edges"] = [_changed_edge_view(final_edges[key]) for key in changed["edges"] if key in final_edges]
    receipt["deleted_node_ids"] = [key for key in changed["nodes"] if key not in final_nodes]
    receipt["deleted_edge_ids"] = [key for key in changed["edges"] if key not in final_edges]
    if (_compiled_operations is not None
        and any(operation.kind == "translate_di_aggregate" for operation in _compiled_operations)
        and all(row is not None for sections in (before_rows, after_rows) for rows in sections.values() for row in rows.values())):
        before_rows, after_rows = _compact_recovery_rows(before_rows, after_rows)
        receipt["recovery_row_format"] = COMPACT_RECOVERY_FORMAT
    edit = BpmnDraftEdit(
        id=edit_id, base_id=base.id, project_id=base.project_id, definition_id=base.definition_id,
        board_id=base.board_id, process_id=base.process_id, actor_id=user_id, actor_key=str(user_id),
        actor_name=actor.display_name, client_request_id=client_request_id, request_sha256=request_hash,
        board_revision=board.revision, previous_signature=latest.signature if latest and latest.base_id == base.id else "",
        # The writer already owns these normalized images. No caller or ORM
        # target retains an editable alias; keep them for the signed record.
        operations=deepcopy(operations), before_rows=before_rows,
        after_rows=after_rows, projection_sha256=final_hash,
        receipt=receipt, pending=True, materialized_version_id=None,
    )
    sign_draft_edit(edit)
    session.add(edit)
    from ..audit import record_project_event
    record_project_event(session, project_id=base.project_id, actor_id=user_id,
        event_type="bpmn.draft.saved", entity_type="bpmn_definition", entity_id=base.definition_id,
        request_id=client_request_id, data={"draft_id": str(edit_id), "board_id": str(base.board_id),
            "process_id": str(base.process_id), "node_count": len(changed["nodes"]),
            "edge_count": len(changed["edges"]), "requires_validation": True})
    await session.flush()
    return receipt


async def ensure_no_pending_draft_edits(session, *, project_id, definition_id):
    """Canonical readers/writers must never silently bypass saved drafts."""
    if not await draft_storage_available(session):
        return
    latest = await session.scalar(select(BpmnDraftEdit).where(
        BpmnDraftEdit.project_id == project_id, BpmnDraftEdit.definition_id == definition_id)
        .order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
    if latest is not None:
        verify_draft_edit(latest)
        if latest.pending:
            raise BpmnDomainError("bpmn_draft_changes_pending",
                "Saved canvas edits are awaiting validation. Validate or resolve those drafts before using the canonical process.")



