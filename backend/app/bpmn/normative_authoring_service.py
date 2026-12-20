from __future__ import annotations

"""Authorized, state-bound public authoring over normative BPMN occurrences."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from collections import OrderedDict
import asyncio
import hashlib
import json
import orjson
import logging
import time
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from .draft_materialization import DraftMaterialization
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .cpu_work import run_bpmn_cpu

from ..audit import record_project_event
from ..board_revisions import BoardRevisionConflict, claim_board_revision
from ..canvas_semantics import canvas_node_semantics
from ..config import settings
from ..entitlements import EDITOR_ROLES, organization_allows_nonowner_editors
from ..events import next_project_sequence
from ..immutable_json import document_json_sha256, json_fragment
from ..models import (
    BpmnDefinition,
    Board,
    CanvasNode,
    IdempotencyRecord,
    Organization,
    Project,
    ProjectMembership,
    ProjectVersion,
    ProjectVersionArtifact,
    User,
)
from ..project_versions import (
    bpmn_mutation_version_overrides,
    create_project_version,
    artifact_integrity_evidence,
    reconstruct_version_state,
)
from ..serialization import model_dict
from .layout import layout_document
from .element_edit import (
    delete_normative_lanes,
    edit_normative_element,
    edit_normative_flow_label,
    update_normative_lane_actor_bindings,
)
from .normative_authoring_contract import (
    BpmnAuthorityCursorClaimsV1,
    BpmnNormativeAuthorityPageV1,
    BpmnNormativeMutationRequestV1,
    BpmnNormativeMutationResultV1,
    BpmnNormativeOccurrenceDetailV1,
    BpmnNormativeOccurrenceSummaryV1,
    BpmnNormativePlacementResolveRequestV1,
    BpmnNormativePlacementTemplateV1,
    BpmnPublicSetDiEdgeRouteV1,
    BpmnPublicCreateFlowV1,
    BpmnPublicRewireFlowV1,
    BpmnPublicRemoveElementV1,
    BpmnPublicDetachBoundaryEventV1,
    BpmnPublicMoveDiShapeV1,
    BpmnPublicTranslateDiAggregateV1,
    BpmnPublicEditElementV1,
    BpmnPublicEditFlowLabelV1,
    BpmnPublicDeleteLanesV1,
    BpmnPublicDeletePoolV1,
    BpmnPublicCreatePoolFromLanesV1,
    BpmnPublicRestoreDefinitionVersionV1,
    MAX_NORMATIVE_AUTHORITY_PAGE_BYTES,
    MAX_NORMATIVE_OCCURRENCE_DETAIL_BYTES,
    MAX_NORMATIVE_PUBLIC_BATCH_BYTES,
    derive_normative_signing_secret,
    issue_authority_cursor,
    verify_authority_cursor,
)
from .agent_classification import (
    classification_only_canvas_payload,
    classification_only_semantic_document,
)
from .normative_codec import (
    BpmnNormativeDocumentError,
    normative_di_graph_sha256,
    normative_import_catalog,
    normative_semantic_graph_sha256,
    serialize_bpmn_normative_document,
    _only_existing_names_changed,
)
from .normative_document import (
    BpmnNormativeDocumentV1,
    BpmnNormativeOccurrenceV1,
)
from .normative_operations import (
    BpmnGraphOperationResultV1,
    apply_bpmn_normative_operations,
    normative_authoring_graph_sha256,
)
from .normative_public_operations import (
    BpmnNormativePublicOperationError,
    compile_public_di_edge_route_operations,
    compile_public_flow_reconnection_operation,
    compile_public_element_removal_operations,
    compile_public_di_aggregate_translation,
    compile_public_di_shape_operations,
    compile_public_normative_operations,
    resolve_public_normative_placement,
)
from .public_errors import bounded_public_diagnostics, truncate_utf8
from .schemas import (
    BpmnDomainError,
    BpmnProcessDocument,
    BpmnProcessPatch,
    BpmnValidationReport,
    BpmnXmlValidationResult,
)
from .service import (
    ValidationFindingIdentity,
    _accepted_findings_as_warnings,
    _canonical_validation_evidence,
    _load_canvas_state,
    _cached_persisted_document,
    legacy_straight_route_keys,
    _post_report,
    _raise_if_invalid,
    _require_process_access,
    bpmn_canvas_state_digest,
    bpmn_canvas_projection_digest,
    bpmn_canvas_validation_evidence,
    bpmn_canonical_persisted_projection,
    bpmn_canonical_version_projection,
    _validation_finding_identity,
)
from .standard_import import (
    BpmnXmlCodecError,
    normative_native_projection_equivalent,
    normative_native_projection_payload,
    project_bpmn_normative_document,
)
from .validator import LAYOUT_ADVISORY_CODES, validate_document
from .xml_codec import BpmnCanonicalXml, serialize_bpmn_document
from .xml_validation import validate_bpmn_xml


performance_logger = logging.getLogger("costruct.request")


def _changed_node_view(node: CanvasNode) -> dict[str, Any]:
    value = {
        **model_dict(
            node,
            "id", "model_object_id", "board_id", "node_type", "x", "y",
            "width", "height", "style", "label", "layer_index", "lift",
            "parent_node_id", "source_model_object_id", "locked", "hidden",
            "payload", "sort_order", "revision",
        ),
        "node_semantics": canvas_node_semantics(node),
    }
    value["payload"] = classification_only_canvas_payload(value.get("payload"))
    return value


def _changed_edge_view(edge) -> dict[str, Any]:
    return model_dict(edge, "id", "model_object_id", "board_id", "source_node_id", "target_node_id",
        "source", "target", "waypoints", "routing", "style", "label", "directed", "rewirable", "sort_order", "revision")


_IDEMPOTENCY_OPERATION = "bpmn_normative_operations_v1"
_IDEMPOTENCY_TTL = timedelta(days=7)
_AUTHORITY_VERIFICATION_CACHE_MAX = 64
_AUTHORITY_VERIFICATION_CACHE_TTL_SECONDS = 900.0
_AUTHORITY_VERIFICATION_CACHE: OrderedDict[
    str,
    tuple[float, str, str, str],
] = OrderedDict()
_AUTHORITY_VERIFICATION_LOCKS = tuple(asyncio.Lock() for _ in range(16))


@dataclass(slots=True)
class _AuthorityState:
    project: Project
    board: Board
    process: CanvasNode
    definition: BpmnDefinition
    document: BpmnProcessDocument
    normative: BpmnNormativeDocumentV1
    graph_sha256: str
    semantic_sha256: str
    diagram_sha256: str
    nodes_by_key: dict[str, Any]
    edges_by_key: dict[str, Any]
    model_objects_by_id: dict[UUID, Any]
    canvas_sha256: str = ""


@dataclass(frozen=True, slots=True)
class BpmnNormativeMutationCommit:
    result: BpmnNormativeMutationResultV1
    idempotent_replay: bool = False


def _drift(message: str) -> BpmnDomainError:
    return BpmnDomainError("bpmn_normative_authority_drift", message)


def _canonical_json_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode()).hexdigest()


def _binding_json_sha256(value: Any) -> str:
    """Version 2 binding evidence uses fast sorted UTF-8 JSON; v1 stays readable."""
    if isinstance(value, dict):
        value = {key: json_fragment(item) for key, item in value.items()}
    return hashlib.sha256(orjson.dumps(value, option=orjson.OPT_SORT_KEYS, default=str)).hexdigest()


def _definition_binding_row(definition: BpmnDefinition, fields: tuple[str, ...]) -> dict[str, Any]:
    # JSON columns are already JSON-safe. Convert scalar IDs without traversing
    # and copying every occurrence in the unchanged authority graph.
    return {field: str(value) if isinstance(value := getattr(definition, field), UUID) else value for field in fields}


def _projection_sha256(document: BpmnProcessDocument) -> str:
    return hashlib.sha256(json.dumps(
        normative_native_projection_payload(document),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()).hexdigest()


async def _validated_version_chain_fingerprint(
    session: AsyncSession,
    *,
    project_id: UUID,
    validated_version_id: UUID | None,
) -> str:
    if validated_version_id is None:
        return "missing"
    row = (
        await session.execute(
            select(ProjectVersion, ProjectVersionArtifact)
            .join(
                ProjectVersionArtifact,
                ProjectVersionArtifact.version_id == ProjectVersion.id,
            )
            .where(
            ProjectVersion.id == validated_version_id,
            ProjectVersion.project_id == project_id,
        )
        )
    ).one_or_none()
    if row is None:
        return "missing"
    version, validated_artifact = row
    try:
        evidence = artifact_integrity_evidence(validated_artifact)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        evidence = None
    if isinstance(evidence, dict) and evidence.get("kind") in {"bpmn_normative_binding.v1", "bpmn_normative_binding.v2"}:
        # The sparse artifact contains an independently checked digest of the
        # complete authoritative definition and live canvas projection. Its own
        # immutable checksum is therefore sufficient to invalidate this cache;
        # walking and hashing every historical artifact would make a one-node
        # edit grow linearly with project history.
        return _canonical_json_sha256({
            "version_id": str(version.id),
            "parent_version_id": str(version.parent_version_id) if version.parent_version_id else None,
            "sequence": version.sequence,
            "artifact_id": str(validated_artifact.id),
            "checksum": validated_artifact.checksum,
            "compressed_sha256": hashlib.sha256(bytes(validated_artifact.payload)).hexdigest(),
        })
    base_id = version.base_version_id or version.id
    base_sequence = await session.scalar(
        select(ProjectVersion.sequence).where(
            ProjectVersion.id == base_id,
            ProjectVersion.project_id == project_id,
        )
    )
    if base_sequence is None:
        return "invalid-base"
    rows = (
        await session.execute(
            select(ProjectVersion, ProjectVersionArtifact)
            .join(
                ProjectVersionArtifact,
                ProjectVersionArtifact.version_id == ProjectVersion.id,
            )
            .where(
                ProjectVersion.project_id == project_id,
                ProjectVersion.sequence >= base_sequence,
                ProjectVersion.sequence <= version.sequence,
            )
            .order_by(ProjectVersion.sequence)
        )
    ).all()
    payload = [
        {
            "version_id": str(item.id),
            "parent_version_id": (
                str(item.parent_version_id) if item.parent_version_id else None
            ),
            "base_version_id": (
                str(item.base_version_id) if item.base_version_id else None
            ),
            "sequence": item.sequence,
            "artifact_kind": item.artifact_kind,
            "chain_length": item.chain_length,
            "artifact_id": str(artifact.id),
            "payload_type": artifact.payload_type,
            "checksum": artifact.checksum,
            "raw_byte_count": artifact.raw_byte_count,
            "compressed_byte_count": artifact.compressed_byte_count,
            "compressed_sha256": hashlib.sha256(bytes(artifact.payload)).hexdigest(),
        }
        for item, artifact in rows
    ]
    return hashlib.sha256(json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()).hexdigest()


async def _authority_verification_cache_key(
    session: AsyncSession,
    *,
    project_id: UUID,
    board: Board,
    state,
    canvas_sha256: str | None = None,
) -> str:
    definition = state.definition
    if definition is None:
        return "missing-definition"
    version_fingerprint = await _validated_version_chain_fingerprint(
        session,
        project_id=project_id,
        validated_version_id=definition.validated_version_id,
    )
    canvas_sha256 = canvas_sha256 or bpmn_canvas_state_digest(
        state.process,
        state.nodes_by_key,
        state.edges_by_key,
        state.model_objects_by_id,
    )
    return hashlib.sha256(orjson.dumps(
        {
            "definition_id": str(definition.id),
            "definition_revision": definition.revision,
            "process_model_object_id": str(definition.process_model_object_id),
            "standard_version": definition.standard_version,
            "conformance_class": definition.conformance_class,
            "semantic_document": document_json_sha256(definition.semantic_document),
            "canonical_xml": definition.canonical_xml,
            "validation_report": definition.validation_report,
            "validated_version_id": (
                str(definition.validated_version_id)
                if definition.validated_version_id
                else None
            ),
            "updated_by_id": (
                str(definition.updated_by_id) if definition.updated_by_id else None
            ),
            "board_id": str(board.id),
            "process_id": str(state.process.id),
            "canvas_sha256": canvas_sha256,
            "version_chain_sha256": version_fingerprint,
        },
        option=orjson.OPT_SORT_KEYS,
        default=str,
    )).hexdigest()


def _canvas_projection_payload(document: BpmnProcessDocument) -> dict[str, Any]:
    """Fields whose projection is materialized as mutable canvas rows."""

    diagram = document.diagram
    return {
        "process": document.process.model_dump(mode="json"),
        "pools": [item.model_dump(mode="json") for item in document.pools],
        "lanes": [item.model_dump(mode="json") for item in document.lanes],
        "nodes": [item.model_dump(mode="json") for item in document.nodes],
        "flows": [item.model_dump(mode="json") for item in document.flows],
        "conversations": [
            item.model_dump(mode="json") for item in document.conversations
        ],
        "conversation_links": [
            item.model_dump(mode="json")
            for item in document.conversation_links
        ],
        "diagram": (
            {
                "shapes": [
                    item.model_dump(mode="json") for item in diagram.shapes
                ],
                "edges": [
                    item.model_dump(mode="json") for item in diagram.edges
                ],
            }
            if diagram is not None
            else None
        ),
    }


async def _definition_projections(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition: BpmnDefinition,
    lock: bool,
    include_deleted_board: bool = False,
) -> list[CanvasNode]:
    predicates = [
        Board.project_id == project_id,
        CanvasNode.deleted_at.is_(None),
        CanvasNode.node_type == "bpmnContainer",
        CanvasNode.model_object_id == definition.process_model_object_id,
    ]
    if not include_deleted_board:
        predicates.append(Board.deleted_at.is_(None))
    query = (
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(*predicates)
        .order_by(CanvasNode.id)
    )
    if lock:
        query = query.with_for_update()
    query = query.execution_options(populate_existing=True)
    return list(await session.scalars(query))


def _definition_authority_fence_sha256(
    *,
    revision: Any,
    process_model_object_id: Any,
    standard_version: Any,
    conformance_class: Any,
    semantic_document: Any,
    canonical_xml: Any,
    validation_report: Any,
    validated_version_id: Any,
    updated_by_id: Any,
) -> str:
    """Type-exact digest for optimistic Definition authority fencing."""

    return hashlib.sha256(json.dumps(
        {
            "revision": revision,
            "process_model_object_id": (
                str(process_model_object_id)
                if process_model_object_id is not None
                else None
            ),
            "standard_version": standard_version,
            "conformance_class": conformance_class,
            "semantic_document": document_json_sha256(semantic_document),
            "canonical_xml": canonical_xml,
            "validation_report": validation_report,
            "validated_version_id": (
                str(validated_version_id) if validated_version_id is not None else None
            ),
            "updated_by_id": str(updated_by_id) if updated_by_id is not None else None,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode()).hexdigest()


def _require_exact_projection(
    projections: list[CanvasNode],
    *,
    board_id: UUID,
    process_id: UUID,
) -> CanvasNode:
    if len(projections) != 1:
        raise BpmnDomainError(
            "bpmn_definition_projection_ambiguous",
            "A normative mutation requires exactly one live canvas projection for the BPMN definition",
        )
    process = projections[0]
    if process.id != process_id or process.board_id != board_id:
        raise BpmnDomainError(
            "bpmn_definition_projection_mismatch",
            "The requested board and process do not identify the definition's live canvas projection",
        )
    return process


_RESTORABLE_LAYOUT_FINDINGS = LAYOUT_ADVISORY_CODES | frozenset({
    "di_route_not_orthogonal", "di_edge_intersects_label", "di_edge_intersects_shape",
    "di_edge_route_overlap", "di_edge_route_crossing", "di_shape_intersects_label",
    "di_label_overlap", "di_edge_target_not_anchored",
    "normative_projection_route_mismatch", "flow_waypoints_missing",
    "flow_waypoints_not_orthogonal", "flow_route_overlap", "flow_route_crossing",
    "flow_route_intersects_element",
})


def _check_authority_validation(
    report: BpmnValidationReport,
    message: str,
    restore_findings: list[BpmnValidationFinding] | None,
    accepted_findings: frozenset[ValidationFindingIdentity] = frozenset(),
) -> None:
    if report.valid:
        return
    errors = [finding for finding in report.findings if finding.severity == "error"]
    unaccepted = [
        finding
        for finding in errors
        if _validation_finding_identity(finding) not in accepted_findings
    ]
    if not unaccepted:
        return
    if restore_findings is None or any(
        finding.code not in _RESTORABLE_LAYOUT_FINDINGS
        for finding in unaccepted
    ):
        raise _drift(message)
    restore_findings.extend(unaccepted)


def _load_persisted_validation_report(evidence: Any) -> BpmnValidationReport:
    """Retain each finding once when reading older duplicate-heavy reports."""
    if not isinstance(evidence, dict) or not isinstance(evidence.get("findings"), list):
        return BpmnValidationReport.model_validate(evidence)
    seen = set()
    findings = []
    for finding in evidence["findings"]:
        if not isinstance(finding, dict):
            return BpmnValidationReport.model_validate(evidence)
        identity = orjson.dumps(finding, option=orjson.OPT_SORT_KEYS)
        if identity not in seen:
            seen.add(identity)
            findings.append(finding)
    if len(findings) == len(evidence["findings"]):
        return BpmnValidationReport.model_validate(evidence)
    return BpmnValidationReport.model_validate({
        **evidence,
        "findings": findings,
        "error_count": sum(f.get("severity") == "error" for f in findings),
        "warning_count": sum(f.get("severity") == "warning" for f in findings),
    })


def _accepted_import_finding_identities_from_report(
    report: dict[str, Any] | None,
) -> frozenset[ValidationFindingIdentity]:
    report = report or {}
    source_import = report.get("source_import")
    allow_errors_import = (
        isinstance(source_import, dict)
        and source_import.get("error_policy") == "allow_errors"
    )
    accepted_codes = {
        code
        for code in (
            source_import.get("accepted_error_codes", [])
            if allow_errors_import
            else []
        )
        if isinstance(code, str)
    }
    identities: set[ValidationFindingIdentity] = set()
    for phase in ("pre_validation", "post_validation", "xml_validation"):
        evidence = report.get(phase)
        if not isinstance(evidence, dict):
            continue
        try:
            persisted = _load_persisted_validation_report(evidence)
        except ValidationError:
            continue
        identities.update(
            _validation_finding_identity(finding)
            for finding in persisted.findings
            # Persisted warnings are part of the definition's validated
            # baseline. A stricter authority-time pass may promote them to
            # errors, but that must not make an otherwise unchanged diagram
            # permanently uneditable. Exact identities are grandfathered;
            # new or changed findings remain blocking.
            if finding.severity == "warning"
            and (
                not allow_errors_import
                or not accepted_codes
                or finding.code in accepted_codes
            )
        )
    return frozenset(identities)


def _accepted_import_finding_identities(
    definition: BpmnDefinition,
) -> frozenset[ValidationFindingIdentity]:
    return _accepted_import_finding_identities_from_report(
        definition.validation_report,
    )


def _verify_persisted_authority(
    *,
    board: Board,
    state,
    restore_findings: list[BpmnValidationFinding] | None = None,
    skip_post_report: bool = False,
    allow_stale_validation_evidence: bool = False,
) -> tuple[BpmnProcessDocument, BpmnNormativeDocumentV1, str, str, str]:
    definition = state.definition
    if definition is None:
        raise BpmnDomainError(
            "bpmn_definition_not_found",
            "The governed BPMN definition was not found",
        )
    try:
        document = _cached_persisted_document(definition)
    except ValidationError as error:
        raise _drift(f"The persisted BPMN projection is invalid: {error}") from error
    normative = document.normative_document
    selection = document.normative_projection_selection
    if normative is None or selection is None:
        raise BpmnDomainError(
            "bpmn_normative_authority_missing",
            "The BPMN definition has no normative occurrence authority and projection selection",
        )
    if restore_findings is not None:
        serialized = serialize_bpmn_normative_document(normative)
        from .verified_xml import matches_legacy_declarationless_xml
        if serialized != definition.canonical_xml and not matches_legacy_declarationless_xml(normative,serialized,definition.canonical_xml):
            raise _drift("The stored canonical XML and normative graph disagree")
        catalog = normative_import_catalog(normative)
        xml_result = validate_bpmn_xml(definition.canonical_xml, import_catalog=catalog, normative_authority=True)
        _check_authority_validation(xml_result.report, "The stored canonical XML is invalid", restore_findings, _accepted_import_finding_identities(definition))
        try:
            projected = project_bpmn_normative_document(normative,
                selected_process_occurrence_key=selection.process_occurrence_key,
                selected_diagram_occurrence_key=selection.diagram_occurrence_key).document
        except (BpmnXmlCodecError, ValueError) as error:
            raise _drift("The persisted normative graph cannot be projected") from error
        if not normative_native_projection_equivalent(document, projected):
            raise _drift("The persisted BPMN projection differs from graph authority")
    accepted_import_findings = _accepted_import_finding_identities(definition)
    graph_sha256 = normative_authoring_graph_sha256(normative)
    semantic_sha256 = normative_semantic_graph_sha256(normative)
    diagram_sha256 = normative_di_graph_sha256(normative)
    report = definition.validation_report or {}
    stale_evidence: list[str] = []
    if report.get("semantic_sha256") != semantic_sha256:
        stale_evidence.append("Persisted semantic validation evidence is stale")
    if (report.get("di_validation") or {}).get("sha256") != diagram_sha256:
        stale_evidence.append("Persisted diagram validation evidence is stale")
    reported_graph = report.get("normative_authoring_graph_sha256")
    if reported_graph is not None and reported_graph != graph_sha256:
        stale_evidence.append("Persisted normative authoring graph evidence is stale")
    projection_receipt = (report.get("semantic_round_trip") or {}).get(
        "native_projection_sha256"
    )
    if projection_receipt != _projection_sha256(document):
        stale_evidence.append("Persisted native projection evidence is stale")
    canvas_receipt = report.get("canvas_state") or {}
    canvas_sha256 = bpmn_canvas_state_digest(
        state.process,
        state.nodes_by_key,
        state.edges_by_key,
        state.model_objects_by_id,
    )
    if (
        canvas_receipt.get("board_id") != str(board.id)
        or canvas_receipt.get("process_id") != str(state.process.id)
        or canvas_receipt.get("sha256") != canvas_sha256
    ):
        stale_evidence.append("Persisted canvas validation evidence is stale")
    if stale_evidence:
        if not allow_stale_validation_evidence:
            raise _drift(stale_evidence[0])
        # The immutable version binds these exact rows. Validate the live
        # canvas against the current projector before accepting an older
        # receipt; the successful mutation persists fresh evidence.
        skip_post_report = False
    if not skip_post_report:
        post_report = _post_report(
            document,
            state.process,
            state.nodes_by_key,
            state.edges_by_key,
            allow_legacy_routing=True,
        )
        _check_authority_validation(post_report, "The live BPMN canvas differs from the authoritative projection", restore_findings, accepted_import_findings)
    return document, normative, graph_sha256, semantic_sha256, diagram_sha256


async def _verify_validated_version_binding(
    session: AsyncSession,
    *,
    project_id: UUID,
    state,
) -> bool:
    """Require immutable-version evidence for the exact canonical authority."""

    definition = state.definition
    if definition is None:  # pragma: no cover - caller invariant
        raise _drift("The governed BPMN definition is missing")
    if definition.validated_version_id is None:
        raise _drift("The BPMN authority has no immutable validated version")
    version = await session.scalar(
        select(ProjectVersion).where(
            ProjectVersion.id == definition.validated_version_id,
            ProjectVersion.project_id == project_id,
        )
    )
    if version is None:
        raise _drift("The BPMN authority's validated version does not exist")
    artifact = await session.scalar(select(ProjectVersionArtifact).where(
        ProjectVersionArtifact.version_id == version.id,
    ))
    if artifact is not None:
        try:
            evidence = artifact_integrity_evidence(artifact)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            evidence = None
        if isinstance(evidence, dict) and evidence.get("kind") in {"bpmn_normative_binding.v1", "bpmn_normative_binding.v2"}:
            binding_digest = _binding_json_sha256 if evidence["kind"] == "bpmn_normative_binding.v2" else _canonical_json_sha256
            definition_fields = (
                "id", "project_id", "process_model_object_id", "standard_version",
                "conformance_class", "revision", "semantic_document", "canonical_xml",
                "validation_report", "updated_by_id",
            )
            projection_digest = bpmn_canvas_projection_digest(
                state.process, state.nodes_by_key, state.edges_by_key, state.model_objects_by_id,
                encoding="orjson" if evidence["kind"] == "bpmn_normative_binding.v2" else "utf8",
            )
            if (
                evidence.get("definition_id") == str(definition.id)
                and evidence.get("definition_sha256") == binding_digest(
                    _definition_binding_row(definition, definition_fields)
                )
                and evidence.get("projection_sha256") == projection_digest
            ):
                return True
    try:
        version_state = await reconstruct_version_state(session, version)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        raise _drift(
            f"The BPMN authority's validated version cannot be reconstructed: {error}"
        ) from error
    sections = version_state.get("sections")
    if not isinstance(sections, dict):
        raise _drift("The BPMN validated version has no canonical state sections")
    definition_fields = (
        "id",
        "project_id",
        "process_model_object_id",
        "standard_version",
        "conformance_class",
        "revision",
        "semantic_document",
        "canonical_xml",
        "validation_report",
        "updated_by_id",
    )
    definition_rows = sections.get("bpmn_definitions")
    if not isinstance(definition_rows, dict):
        raise _drift("The validated version BPMN-definition section is malformed")
    version_definition = definition_rows.get(str(definition.id))
    if not isinstance(version_definition, dict) or _canonical_json_sha256(
        version_definition
    ) != _canonical_json_sha256(_definition_binding_row(definition, definition_fields)):
        raise _drift(
            "The immutable validated version does not contain the exact BPMN definition authority"
        )

    live_projection = bpmn_canonical_persisted_projection(
        state.process,
        state.nodes_by_key,
        state.edges_by_key,
        state.model_objects_by_id,
    )
    try:
        version_projection = bpmn_canonical_version_projection(
            sections,
            live_projection,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise _drift(
            "The immutable validated version is missing canonical BPMN projection rows"
        ) from error
    if _canonical_json_sha256(version_projection) != _canonical_json_sha256(
        live_projection
    ):
        raise _drift(
            "The live canonical BPMN rows differ from the immutable validated version"
        )
    return False


async def _verify_authority_cached(
    session: AsyncSession,
    *,
    project_id: UUID,
    board: Board,
    state,
    canvas_sha256: str | None = None,
) -> tuple[BpmnProcessDocument, BpmnNormativeDocumentV1, str, str, str]:
    verification_key = await _authority_verification_cache_key(
        session,
        project_id=project_id,
        board=board,
        state=state,
        canvas_sha256=canvas_sha256,
    )
    stripe = _AUTHORITY_VERIFICATION_LOCKS[
        int(verification_key[:8], 16) % len(_AUTHORITY_VERIFICATION_LOCKS)
    ]
    async with stripe:
        cached = _AUTHORITY_VERIFICATION_CACHE.get(verification_key)
        now_monotonic = time.monotonic()
        if cached is not None and now_monotonic - cached[0] <= (
            _AUTHORITY_VERIFICATION_CACHE_TTL_SECONDS
        ):
            _AUTHORITY_VERIFICATION_CACHE.move_to_end(verification_key)
            normative = state.document.normative_document
            if normative is None:  # pragma: no cover - verified cache invariant
                raise _drift("The cached BPMN normative authority is missing")
            return state.document, normative, cached[1], cached[2], cached[3]
        if cached is not None:
            _AUTHORITY_VERIFICATION_CACHE.pop(verification_key, None)
        if state.definition.validated_version_id is None:
            verified = _verify_persisted_authority(
                board=board, state=state, restore_findings=[], allow_stale_validation_evidence=True,
            )
        else:
            evidence_verified = await _verify_validated_version_binding(
                session,
                project_id=project_id,
                state=state,
            )
            verified = _verify_persisted_authority(
                board=board,
                state=state,
                skip_post_report=evidence_verified,
                allow_stale_validation_evidence=True,
            )
        _AUTHORITY_VERIFICATION_CACHE[verification_key] = (
            now_monotonic,
            verified[2],
            verified[3],
            verified[4],
        )
        _AUTHORITY_VERIFICATION_CACHE.move_to_end(verification_key)
        while len(_AUTHORITY_VERIFICATION_CACHE) > _AUTHORITY_VERIFICATION_CACHE_MAX:
            _AUTHORITY_VERIFICATION_CACHE.popitem(last=False)
        return verified


async def _cache_verified_authority(
    session: AsyncSession,
    *,
    project_id: UUID,
    board: Board,
    state,
    canvas_sha256: str | None = None,
    graph_sha256: str,
    semantic_sha256: str,
    diagram_sha256: str,
    metadata_already_shared: bool = False,
) -> None:
    """Seed the next edit from the authority just validated and persisted."""

    # Every revision has a new document-cache key. Seed the typed document we
    # just validated instead of making the next edit parse the whole graph.
    _cached_persisted_document(
        state.definition, verified_document=state.document,
        metadata_already_shared=metadata_already_shared,
    )

    verification_key = await _authority_verification_cache_key(
        session,
        project_id=project_id,
        board=board,
        state=state,
        canvas_sha256=canvas_sha256,
    )
    _AUTHORITY_VERIFICATION_CACHE[verification_key] = (
        time.monotonic(), graph_sha256, semantic_sha256, diagram_sha256,
    )
    _AUTHORITY_VERIFICATION_CACHE.move_to_end(verification_key)
    while len(_AUTHORITY_VERIFICATION_CACHE) > _AUTHORITY_VERIFICATION_CACHE_MAX:
        _AUTHORITY_VERIFICATION_CACHE.popitem(last=False)


async def _load_authority_state(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition_id: UUID,
    board_id: UUID,
    process_id: UUID,
    lock: bool,
    read_only_canvas: bool = False,
    include_deleted_board: bool = False,
) -> _AuthorityState:
    project_query = select(Project).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    )
    if lock:
        project_query = project_query.with_for_update()
    project = await session.scalar(project_query)
    if project is None:
        raise BpmnDomainError("project_not_found", "The project was not found")
    board_predicates = [Board.id == board_id, Board.project_id == project_id]
    if not include_deleted_board:
        board_predicates.append(Board.deleted_at.is_(None))
    board_query = select(Board).where(*board_predicates)
    if lock:
        board_query = board_query.with_for_update()
    board = await session.scalar(board_query)
    if board is None:
        raise BpmnDomainError(
            "board_not_found",
            "The BPMN board was not found in this project",
        )
    definition_query = select(BpmnDefinition).where(
        BpmnDefinition.id == definition_id,
        BpmnDefinition.project_id == project_id,
    )
    if lock:
        definition_query = definition_query.with_for_update()
    definition = await session.scalar(definition_query)
    if definition is None:
        raise BpmnDomainError(
            "bpmn_definition_not_found",
            "The BPMN definition was not found",
        )
    projections = await _definition_projections(
        session,
        project_id=project_id,
        definition=definition,
        lock=lock,
        include_deleted_board=include_deleted_board,
    )
    _require_exact_projection(
        projections,
        board_id=board_id,
        process_id=process_id,
    )
    state = await _load_canvas_state(
        session,
        board=board,
        process_id=process_id,
        lock=lock,
        read_only_rows=read_only_canvas or not lock,
        known_definition=definition,
        include_deleted_model_objects=include_deleted_board,
    )
    if state.definition is None or state.definition.id != definition.id:
        raise BpmnDomainError(
            "bpmn_definition_projection_mismatch",
            "The requested canvas projection belongs to another BPMN definition",
        )
    canvas_sha256 = bpmn_canvas_state_digest(state.process, state.nodes_by_key, state.edges_by_key, state.model_objects_by_id)
    document, normative, graph, semantic, diagram = await _verify_authority_cached(
        session,
        project_id=project_id,
        board=board,
        state=state,
        canvas_sha256=canvas_sha256,
    )
    if not lock:
        expected_definition_fence_sha256 = _definition_authority_fence_sha256(
            revision=definition.revision,
            process_model_object_id=definition.process_model_object_id,
            standard_version=definition.standard_version,
            conformance_class=definition.conformance_class,
            semantic_document=definition.semantic_document,
            canonical_xml=definition.canonical_xml,
            validation_report=definition.validation_report,
            validated_version_id=definition.validated_version_id,
            updated_by_id=definition.updated_by_id,
        )
        current = (
            await session.execute(
                select(
                    Board.revision,
                    BpmnDefinition.revision,
                    BpmnDefinition.process_model_object_id,
                    BpmnDefinition.standard_version,
                    BpmnDefinition.conformance_class,
                    BpmnDefinition.semantic_document,
                    BpmnDefinition.canonical_xml,
                    BpmnDefinition.validation_report,
                    BpmnDefinition.validated_version_id,
                    BpmnDefinition.updated_by_id,
                )
                .select_from(Board)
                .join(
                    BpmnDefinition,
                    BpmnDefinition.id == definition.id,
                )
                .where(
                    Board.id == board.id,
                    Board.deleted_at.is_(None),
                    BpmnDefinition.project_id == project_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        current_definition_fence_sha256 = (
            _definition_authority_fence_sha256(
                revision=current[1],
                process_model_object_id=current[2],
                standard_version=current[3],
                conformance_class=current[4],
                semantic_document=current[5],
                canonical_xml=current[6],
                validation_report=current[7],
                validated_version_id=current[8],
                updated_by_id=current[9],
            )
            if current is not None
            else None
        )
        projections_now = list(await session.execute(
            select(
                CanvasNode.id,
                CanvasNode.board_id,
                CanvasNode.model_object_id,
                CanvasNode.node_type,
                CanvasNode.deleted_at,
            )
            .join(Board, Board.id == CanvasNode.board_id)
            .where(
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
                CanvasNode.deleted_at.is_(None),
                CanvasNode.node_type == "bpmnContainer",
                CanvasNode.model_object_id == definition.process_model_object_id,
            )
            .order_by(CanvasNode.id)
        ))
        if (
            current is None
            or current[0] != board.revision
            or current_definition_fence_sha256 != expected_definition_fence_sha256
            or len(projections_now) != 1
            or projections_now[0][0] != process_id
            or projections_now[0][1] != board_id
            or projections_now[0][2] != definition.process_model_object_id
            or projections_now[0][3] != "bpmnContainer"
            or projections_now[0][4] is not None
        ):
            raise BpmnDomainError(
                "bpmn_normative_authority_snapshot_conflict",
                "The BPMN authority changed while its read snapshot was being verified",
            )
    return _AuthorityState(
        project=project,
        board=board,
        process=state.process,
        definition=state.definition,
        document=document,
        normative=normative,
        graph_sha256=graph,
        semantic_sha256=semantic,
        diagram_sha256=diagram,
        nodes_by_key=state.nodes_by_key,
        edges_by_key=state.edges_by_key,
        model_objects_by_id=state.model_objects_by_id,
        canvas_sha256=canvas_sha256,
    )


def _diagram_container_identity(document):
    """Identify unchanged diagram/plane containers without requiring optional IDs.

    Native draft edits and uniform translations preserve this ordered container
    set. Geometry children may change; diagram and plane attributes may not.
    """
    by_key = {item.key: item for item in document.occurrences}
    def identity(item):
        return (item.name.clark_name, item.xml_id,
            tuple((attribute.name.clark_name, attribute.value.lexical) for attribute in item.attributes))
    result = []
    for key in document.di_root_keys:
        diagram = by_key[key]
        planes = tuple(identity(by_key[child]) for child in diagram.child_keys
            if by_key[child].name.clark_name == "{http://www.omg.org/spec/BPMN/20100524/DI}BPMNPlane")
        result.append((identity(diagram), planes))
    return tuple(result)


def _summary(occurrence: BpmnNormativeOccurrenceV1) -> BpmnNormativeOccurrenceSummaryV1:
    return BpmnNormativeOccurrenceSummaryV1(
        key=occurrence.key,
        parent_key=occurrence.parent_key,
        sibling_index=occurrence.sibling_index,
        depth=occurrence.depth,
        name=occurrence.name,
        declared_type=occurrence.declared_type,
        effective_type=occurrence.effective_type,
        xml_id=occurrence.xml_id,
        preferred_prefix=occurrence.preferred_prefix,
        domain=occurrence.domain,
        child_count=len(occurrence.child_keys),
        attribute_count=len(occurrence.attributes),
        text_kind=occurrence.text.kind if occurrence.text is not None else None,
    )


async def read_normative_authority_page(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition_id: UUID,
    board_id: UUID,
    process_id: UUID,
    limit: int,
    cursor: str | None,
) -> BpmnNormativeAuthorityPageV1:
    state = await _load_authority_state(
        session,
        project_id=project_id,
        definition_id=definition_id,
        board_id=board_id,
        process_id=process_id,
        lock=False,
    )
    offset = 0
    cursor_secret = derive_normative_signing_secret(
        settings.jwt_secret,
        purpose="authority-cursor",
    )
    if cursor is not None:
        try:
            claims = verify_authority_cursor(cursor, secret=cursor_secret)
        except ValueError as error:
            raise BpmnDomainError(
                "bpmn_authority_cursor_invalid",
                str(error),
            ) from error
        scope = (
            claims.definition_id,
            claims.board_id,
            claims.process_id,
            claims.limit,
        )
        expected_scope = (definition_id, board_id, process_id, limit)
        if scope != expected_scope:
            raise BpmnDomainError(
                "bpmn_authority_cursor_mismatch",
                "The authority cursor belongs to another definition, projection, or page size",
            )
        if (
            claims.definition_revision != state.definition.revision
            or claims.board_revision != state.board.revision
            or claims.graph_sha256 != state.graph_sha256
        ):
            raise BpmnDomainError(
                "bpmn_authority_cursor_stale",
                "The authority cursor is stale because its BPMN authority changed",
            )
        offset = claims.offset
    total = len(state.normative.occurrences)
    if offset >= total:
        raise BpmnDomainError(
            "bpmn_authority_cursor_invalid",
            "The authority cursor offset lies outside the occurrence graph",
        )
    values = [
        _summary(item)
        for item in state.normative.occurrences[offset : offset + limit]
    ]

    def build(items: list[BpmnNormativeOccurrenceSummaryV1]):
        next_offset = offset + len(items)
        next_cursor = None
        if next_offset < total:
            next_cursor = issue_authority_cursor(
                BpmnAuthorityCursorClaimsV1(
                    definition_id=definition_id,
                    definition_revision=state.definition.revision,
                    board_id=board_id,
                    board_revision=state.board.revision,
                    process_id=process_id,
                    graph_sha256=state.graph_sha256,
                    offset=next_offset,
                    limit=limit,
                ),
                secret=cursor_secret,
            )
        return BpmnNormativeAuthorityPageV1(
            project_id=project_id,
            definition_id=definition_id,
            definition_revision=state.definition.revision,
            board_id=board_id,
            board_revision=state.board.revision,
            process_id=process_id,
            graph_sha256=state.graph_sha256,
            semantic_sha256=state.semantic_sha256,
            diagram_sha256=state.diagram_sha256,
            selection=state.document.normative_projection_selection,
            total_occurrences=total,
            cursor=cursor,
            next_cursor=next_cursor,
            occurrences=items,
        )

    page = build(values)
    while (
        len(page.model_dump_json().encode()) > MAX_NORMATIVE_AUTHORITY_PAGE_BYTES
        and len(values) > 1
    ):
        values.pop()
        page = build(values)
    if len(page.model_dump_json().encode()) > MAX_NORMATIVE_AUTHORITY_PAGE_BYTES:
        raise BpmnDomainError(
            "bpmn_normative_authority_page_too_large",
            "One exact occurrence summary exceeds the bounded authority-page response",
        )
    return page


async def read_normative_occurrence_detail(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition_id: UUID,
    board_id: UUID,
    process_id: UUID,
    expected_graph_sha256: str,
    occurrence_key: str,
) -> BpmnNormativeOccurrenceDetailV1:
    state = await _load_authority_state(
        session,
        project_id=project_id,
        definition_id=definition_id,
        board_id=board_id,
        process_id=process_id,
        lock=False,
    )
    if state.graph_sha256 != expected_graph_sha256:
        raise BpmnDomainError(
            "bpmn_normative_graph_conflict",
            "The authoritative BPMN occurrence graph changed before the detail read",
        )
    occurrence = next(
        (item for item in state.normative.occurrences if item.key == occurrence_key),
        None,
    )
    if occurrence is None:
        raise BpmnDomainError(
            "bpmn_normative_occurrence_not_found",
            "The normative BPMN occurrence was not found",
        )
    detail = BpmnNormativeOccurrenceDetailV1(
        project_id=project_id,
        definition_id=definition_id,
        definition_revision=state.definition.revision,
        board_id=board_id,
        board_revision=state.board.revision,
        process_id=process_id,
        graph_sha256=state.graph_sha256,
        occurrence=occurrence,
    )
    if len(detail.model_dump_json().encode()) > MAX_NORMATIVE_OCCURRENCE_DETAIL_BYTES:
        raise BpmnDomainError(
            "bpmn_normative_occurrence_detail_too_large",
            "The exact occurrence exceeds the bounded detail response",
        )
    return detail


async def resolve_normative_placement_template(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition_id: UUID,
    request: BpmnNormativePlacementResolveRequestV1,
) -> BpmnNormativePlacementTemplateV1:
    state = await _load_authority_state(
        session,
        project_id=project_id,
        definition_id=definition_id,
        board_id=request.board_id,
        process_id=request.process_id,
        lock=False,
    )
    try:
        return resolve_public_normative_placement(
            state.normative,
            request,
            definition_id=definition_id,
            definition_revision=state.definition.revision,
            board_id=state.board.id,
            board_revision=state.board.revision,
            process_id=state.process.id,
            secret=derive_normative_signing_secret(
                settings.jwt_secret,
                purpose="placement",
            ),
        )
    except BpmnNormativePublicOperationError as error:
        raise BpmnDomainError(error.code, str(error)) from error


def _request_sha256(
    *,
    project_id: UUID,
    definition_id: UUID,
    request: BpmnNormativeMutationRequestV1,
) -> str:
    payload = request.model_dump(mode="json")
    payload.pop("client_request_id", None)
    return hashlib.sha256(json.dumps(
        {
            "project_id": str(project_id),
            "definition_id": str(definition_id),
            "request": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()).hexdigest()


async def _claim_idempotency(
    session: AsyncSession,
    *,
    user_id: UUID,
    request_id: str,
    request_sha256: str,
) -> tuple[IdempotencyRecord, BpmnNormativeMutationResultV1 | None]:
    """Atomically claim a globally scoped user request key."""

    now = datetime.now(timezone.utc)
    while True:
        dialect = session.get_bind().dialect.name
        insert = (
            postgresql_insert
            if dialect == "postgresql"
            else sqlite_insert
            if dialect == "sqlite"
            else None
        )
        inserted_id = None
        if insert is not None:
            inserted_id = await session.scalar(
                insert(IdempotencyRecord)
                .values(
                    id=uuid4(),
                    user_id=user_id,
                    request_id=request_id,
                    operation_type=_IDEMPOTENCY_OPERATION,
                    result={
                        "request_sha256": request_sha256,
                        "result": None,
                    },
                    expires_at=now + _IDEMPOTENCY_TTL,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        IdempotencyRecord.user_id,
                        IdempotencyRecord.request_id,
                        IdempotencyRecord.operation_type,
                    ]
                )
                .returning(IdempotencyRecord.id)
            )
            if inserted_id is not None:
                record = await session.get(IdempotencyRecord, inserted_id)
                if record is None:  # pragma: no cover - insert invariant
                    raise RuntimeError("The idempotency claim was not persisted")
                return record, None
        else:  # pragma: no cover - supported deployments use PostgreSQL/SQLite
            existing = await session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.user_id == user_id,
                    IdempotencyRecord.request_id == request_id,
                    IdempotencyRecord.operation_type == _IDEMPOTENCY_OPERATION,
                ).with_for_update()
            )
            if existing is None:
                record = IdempotencyRecord(
                    user_id=user_id,
                    request_id=request_id,
                    operation_type=_IDEMPOTENCY_OPERATION,
                    result={
                        "request_sha256": request_sha256,
                        "result": None,
                    },
                    expires_at=now + _IDEMPOTENCY_TTL,
                )
                session.add(record)
                await session.flush()
                return record, None
        existing = await session.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.request_id == request_id,
                IdempotencyRecord.operation_type == _IDEMPOTENCY_OPERATION,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing is None:
            # The conflicting transaction rolled back after the insert tried
            # to claim the key; retry the atomic insert.
            continue
        expires_at = existing.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            await session.delete(existing)
            await session.flush()
            continue
        wrapper = existing.result if isinstance(existing.result, dict) else {}
        if wrapper.get("request_sha256") != request_sha256:
            raise BpmnDomainError(
                "bpmn_idempotency_key_reused",
                "The client request ID was already used for a different normative mutation",
            )
        stored_result = wrapper.get("result")
        if not isinstance(stored_result, dict):
            raise BpmnDomainError(
                "bpmn_idempotency_request_in_progress",
                "The identical normative mutation is still committing",
            )
        try:
            return existing, BpmnNormativeMutationResultV1.model_validate(
                stored_result
            )
        except ValidationError as error:  # pragma: no cover - persisted invariant
            raise BpmnDomainError(
                "bpmn_idempotency_record_invalid",
                "The persisted normative mutation replay is invalid",
            ) from error


def _operation_error(
    code: str,
    message: str,
    *,
    diagnostics: list[dict[str, Any]] | None = None,
) -> BpmnDomainError:
    error = BpmnDomainError(code, message)
    if diagnostics is not None:
        error.details = bounded_public_diagnostics(diagnostics)
    return error


def _project_simple_element_edit(
    document: BpmnProcessDocument,
    authority: BpmnNormativeDocumentV1,
    operation: BpmnPublicEditElementV1 | BpmnPublicEditFlowLabelV1,
    *,
    process_occurrence_key: str,
    diagram_occurrence_key: str,
) -> BpmnProcessDocument | None:
    """Update the native projection for scalar edits without re-projecting the graph."""

    old_authority = document.normative_document
    selection = document.normative_projection_selection
    if old_authority is None or selection is None:
        return None
    old_by_key = {item.key: item for item in old_authority.occurrences}
    new_by_key = {item.key: item for item in authority.occurrences}
    new_by_xml_id: dict[str, list[str]] = {}
    for item in authority.occurrences:
        if item.xml_id:
            new_by_xml_id.setdefault(item.xml_id, []).append(item.key)

    keys_are_structurally_stable = (
        len(old_by_key) == len(new_by_key)
        and all(
            (new_item := new_by_key.get(old_key)) is not None
            and new_item.parent_key == old_item.parent_key
            and new_item.child_keys == old_item.child_keys
            and new_item.sibling_index == old_item.sibling_index
            and new_item.xml_id == old_item.xml_id
            for old_key, old_item in old_by_key.items()
        )
    )

    def rebound_occurrence_key(old_key: str, *, ordinal: int = 0) -> str | None:
        old_occurrence = old_by_key.get(old_key)
        if old_occurrence is None:
            return None
        if old_occurrence.xml_id:
            matches = new_by_xml_id.get(old_occurrence.xml_id, [])
            return matches[0] if len(matches) == 1 else None
        if keys_are_structurally_stable and old_key in new_by_key:
            return old_key
        old_parent = old_by_key.get(old_occurrence.parent_key or "")
        if old_parent is None or not old_parent.xml_id:
            return None
        parent_matches = new_by_xml_id.get(old_parent.xml_id, [])
        if len(parent_matches) != 1:
            return None
        new_parent = new_by_key[parent_matches[0]]
        matches = [
            child_key
            for child_key in new_parent.child_keys
            if new_by_key[child_key].name == old_occurrence.name
        ]
        return matches[ordinal] if ordinal < len(matches) else None

    rebound_bindings = []
    for binding in document.normative_projection_bindings:
        rebound_key = rebound_occurrence_key(
            binding.occurrence_key,
            ordinal=binding.ordinal,
        )
        if rebound_key is None:
            return None
        rebound_bindings.append(
            binding if rebound_key == binding.occurrence_key
            else binding.model_copy(update={"occurrence_key": rebound_key})
        )

    plane_occurrence_key = rebound_occurrence_key(selection.plane_occurrence_key)
    collaboration_occurrence_key = (
        rebound_occurrence_key(selection.collaboration_occurrence_key)
        if selection.collaboration_occurrence_key is not None
        else None
    )
    primary_participant_occurrence_key = (
        rebound_occurrence_key(selection.primary_participant_occurrence_key)
        if selection.primary_participant_occurrence_key is not None
        else None
    )
    if (
        plane_occurrence_key is None
        or (
            selection.collaboration_occurrence_key is not None
            and collaboration_occurrence_key is None
        )
        or (
            selection.primary_participant_occurrence_key is not None
            and primary_participant_occurrence_key is None
        )
    ):
        return None

    updates: dict[str, Any] = {
        "normative_document": authority,
        "normative_projection_selection": selection.model_copy(update={
            "process_occurrence_key": process_occurrence_key,
            "diagram_occurrence_key": diagram_occurrence_key,
            "plane_occurrence_key": plane_occurrence_key,
            "collaboration_occurrence_key": collaboration_occurrence_key,
            "primary_participant_occurrence_key": primary_participant_occurrence_key,
        }),
        "normative_projection_bindings": rebound_bindings,
    }
    if isinstance(operation, BpmnPublicEditFlowLabelV1):
        updates["flows"] = [item.model_copy(update={"name": operation.name}) if item.key == operation.semantic_edge_key else item for item in document.flows]
        return document.model_copy(update=updates)
    key = operation.semantic_node_key
    name = operation.name.strip()
    if key == document.process.key and operation.node_type == "bpmnContainer":
        process_updates: dict[str, Any] = {
            "name": name,
            "process_element_name": name,
        }
        if "primary_participant_name" in operation.model_fields_set:
            process_updates["primary_participant_name"] = operation.primary_participant_name
        if "catalogue_binding" in operation.model_fields_set:
            process_updates["catalogue_binding"] = operation.catalogue_binding
        if "view_binding" in operation.model_fields_set:
            process_updates["view_binding"] = operation.view_binding
        updates["process"] = document.process.model_copy(update=process_updates)
    elif operation.node_type == "bpmnPool" and any(item.key == key for item in document.pools):
        updates["pools"] = [
            item.model_copy(update={"name": name}) if item.key == key else item
            for item in document.pools
        ]
    elif operation.node_type == "bpmnLane" and any(item.key == key for item in document.lanes):
        lane_updates: dict[str, Any] = {"name": name}
        if "actor_binding" in operation.model_fields_set:
            lane_updates["actor_binding"] = operation.actor_binding
        updates["lanes"] = [
            item.model_copy(update=lane_updates) if item.key == key else item
            for item in document.lanes
        ]
    else:
        current = next((item for item in document.nodes if item.key == key), None)
        if current is None or current.node_type != operation.node_type:
            return None
        node_updates: dict[str, Any] = {"name": name}
        if operation.node_type == "bpmnTask":
            node_updates["task_type"] = operation.subtype or "task"
        elif operation.subtype:
            return None
        if "agent_binding" in operation.model_fields_set:
            node_updates["agent_binding"] = operation.agent_binding
        updated_node = type(current).model_validate({
            **current.model_dump(mode="python"),
            **node_updates,
        })
        updates["nodes"] = [
            updated_node if item.key == key else item for item in document.nodes
        ]
    return document.model_copy(update=updates)


async def commit_normative_operations(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition_id: UUID,
    user_id: UUID,
    request: BpmnNormativeMutationRequestV1,
    include_deleted_board: bool = False,
    _draft_materialization: "DraftMaterialization | None" = None,
) -> BpmnNormativeMutationCommit:
    """Validate and persist one exact public occurrence batch atomically."""

    performance_started = time.perf_counter()
    performance_previous = performance_started
    performance_phases: dict[str, float] = {}

    def record_phase(name: str) -> None:
        nonlocal performance_previous
        now = time.perf_counter()
        performance_phases[name] = round((now - performance_previous) * 1000, 2)
        performance_previous = now

    if _draft_materialization is not None:
        # Internal journal reduction can contain more than one public batch.
        # Each intent was typed at save time and is decoded again by the
        # materializer. Public operation-count and byte limits stay unchanged.
        request = request.model_copy(update={"operations": list(_draft_materialization.operations)})
    single_scalar_edit = _draft_materialization is None and sum(isinstance(op, (BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1)) for op in request.operations) == 1
    if len(request.model_dump_json().encode()) > MAX_NORMATIVE_PUBLIC_BATCH_BYTES:
        raise BpmnDomainError(
            "bpmn_normative_request_too_large",
            "The normative authoring request exceeds its aggregate byte limit",
        )
    organization_id = await session.scalar(
        select(Project.organization_id).where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
        )
    )
    if organization_id is None:
        raise BpmnDomainError("project_not_found", "The project was not found")
    organization = await session.scalar(
        select(Organization)
        .where(Organization.id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    project = await session.scalar(
        select(Project)
        .where(
            Project.id == project_id,
            Project.organization_id == organization_id,
            Project.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if organization is None or project is None:
        raise BpmnDomainError("project_not_found", "The project was not found")
    actor = await session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if actor is None or not actor.is_active:
        raise BpmnDomainError(
            "actor_inactive",
            "The normative mutation actor is no longer active",
        )
    if project.owner_id != user_id:
        membership = await session.scalar(
            select(ProjectMembership)
            .where(
                ProjectMembership.project_id == project_id,
                ProjectMembership.user_id == user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            membership is None
            or membership.role not in EDITOR_ROLES
            or not await organization_allows_nonowner_editors(
                session,
                project.organization_id,
            )
        ):
            raise BpmnDomainError(
                "bpmn_normative_authoring_forbidden",
                "The actor no longer has editor access to this BPMN project",
            )
    request_sha256 = _request_sha256(
        project_id=project_id,
        definition_id=definition_id,
        request=request,
    )
    if _draft_materialization is not None:
        from .draft_journal import canonical_draft_json
        request_sha256 = hashlib.sha256(request_sha256.encode() + canonical_draft_json({
            "rows": _draft_materialization.final_rows,
            "touched": {key: sorted(value) for key,value in _draft_materialization.touched.items()},
        })).hexdigest()
    idempotency, replay = await _claim_idempotency(
        session,
        user_id=user_id,
        request_id=request.client_request_id,
        request_sha256=request_sha256,
    )
    if replay is not None:
        return BpmnNormativeMutationCommit(
            result=replay,
            idempotent_replay=True,
        )

    state = await _load_authority_state(
        session,
        project_id=project_id,
        definition_id=definition_id,
        board_id=request.board_id,
        process_id=request.process_id,
        lock=True,
        read_only_canvas=(_draft_materialization is None and len(request.operations) == 1 and isinstance(request.operations[0], (
            BpmnPublicMoveDiShapeV1, BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1,
        ))),
        include_deleted_board=include_deleted_board,
    )
    record_phase("authority")
    _require_process_access(state.process, user_id)

    # Stable conflict precedence after the exact locked identity and replay
    # check: definition, board, graph, then signed placement authority.
    if state.definition.revision != request.expected_definition_revision:
        raise BpmnDomainError(
            "bpmn_definition_revision_conflict",
            "The BPMN definition revision changed before the normative mutation committed",
        )
    if state.board.revision != request.expected_board_revision:
        raise BpmnDomainError(
            "stale_board_revision",
            "The BPMN board revision changed before the normative mutation committed",
        )
    if state.graph_sha256 != request.expected_graph_sha256:
        raise BpmnDomainError(
            "bpmn_normative_graph_conflict",
            "The authoritative BPMN occurrence graph changed before commit",
        )
    restored_version_accepted_findings: frozenset[
        ValidationFindingIdentity
    ] = frozenset()
    draft_prepared_validation = None
    try:
        restore_operations = [operation for operation in request.operations if isinstance(operation, BpmnPublicRestoreDefinitionVersionV1)]
        pool_operations = [operation for operation in request.operations if isinstance(operation, BpmnPublicCreatePoolFromLanesV1)]
        edit_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicEditElementV1)
        ]
        flow_label_operations = [operation for operation in request.operations if isinstance(operation, BpmnPublicEditFlowLabelV1)]
        scalar_edits = [*edit_operations, *flow_label_operations]
        delete_lane_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicDeleteLanesV1)
        ]
        delete_pool_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicDeletePoolV1)
        ]
        route_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicSetDiEdgeRouteV1)
        ]
        create_flow_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicCreateFlowV1)
        ]
        rewire_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicRewireFlowV1)
        ]
        remove_element_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicRemoveElementV1)
        ]
        shape_operations = [
            operation for operation in request.operations
            if isinstance(
                operation,
                (BpmnPublicMoveDiShapeV1, BpmnPublicDetachBoundaryEventV1),
            )
        ]
        aggregate_operations = [
            operation for operation in request.operations
            if isinstance(operation, BpmnPublicTranslateDiAggregateV1)
        ]
        if _draft_materialization is not None:
            candidate, draft_xml, draft_parsed_xml, draft_prepared_validation = await run_bpmn_cpu(
                _draft_materialization.build_checked, state)
            batch = None
        elif create_flow_operations:
            if len(request.operations) != 1:
                raise BpmnDomainError("bpmn_flow_creation_batch_mixed", "Connector creation must be the only operation in its batch")
            operation = create_flow_operations[0]
            source = state.nodes_by_key.get(operation.source_node_key)
            target = state.nodes_by_key.get(operation.target_node_key)
            if state.process.locked or source is None or target is None:
                raise BpmnDomainError("bpmn_flow_creation_invalid", "The BPMN connector endpoints are no longer available")
            if source.locked or source.hidden or target.locked or target.hidden:
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the BPMN connector endpoints before connecting them")
            from .flow_creation import create_normative_flow
            candidate, created_flow_key = create_normative_flow(state.document, operation)
            batch = None
        elif restore_operations:
            if len(request.operations) != 1:
                raise BpmnDomainError("bpmn_restore_batch_mixed", "Definition history must be the only operation in its batch")
            if state.process.locked or any(node.locked or node.hidden for node in state.nodes_by_key.values()):
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the process contents before restoring pool history")
            version = await session.scalar(select(ProjectVersion).where(ProjectVersion.id == restore_operations[0].version_id, ProjectVersion.project_id == project_id))
            if version is None:
                raise BpmnDomainError("bpmn_version_missing", "This BPMN version is no longer available")
            version_state = await reconstruct_version_state(session, version)
            saved = version_state.get("sections", {}).get("bpmn_definitions", {}).get(str(definition_id))
            if not saved or str(saved.get("process_model_object_id")) != str(state.definition.process_model_object_id):
                raise BpmnDomainError("bpmn_version_definition_mismatch", "The version does not contain this BPMN definition")
            saved_document = BpmnProcessDocument.model_validate(
                classification_only_semantic_document(saved["semantic_document"])
            )
            candidate = saved_document.normative_document
            if candidate is None:
                raise BpmnDomainError("bpmn_normative_authority_missing", "The version has no canonical BPMN authority")
            restored_version_accepted_findings = (
                _accepted_import_finding_identities_from_report(
                    saved.get("validation_report")
                )
            )
            batch = None
        elif pool_operations:
            if len(request.operations) != 1:
                raise BpmnDomainError("bpmn_pool_batch_mixed", "Pool creation must be the only operation in its batch")
            operation = pool_operations[0]
            if state.process.locked:
                raise BpmnDomainError("bpmn_process_locked", "Unlock this process before creating a pool")
            selected_nodes = {node.id for key, node in state.nodes_by_key.items() if key in operation.semantic_lane_keys}
            by_id = {node.id: node for node in state.nodes_by_key.values()}
            adopted_ids = set()
            for node in state.nodes_by_key.values():
                cursor, seen = node, set()
                adopted, protected = False, False
                while cursor is not None and cursor.id not in seen:
                    seen.add(cursor.id)
                    protected = protected or cursor.locked or cursor.hidden or cursor.layer_index != state.process.layer_index
                    if cursor.id in selected_nodes:
                        adopted = True
                    cursor = by_id.get(cursor.parent_node_id)
                if adopted: adopted_ids.add(node.id)
                if adopted and protected:
                    raise BpmnDomainError("bpmn_element_protected", "A chosen lane contains protected content")
            for edge in state.edges_by_key.values():
                if (edge.style or {}).get("locked") and (edge.source_node_id in adopted_ids or edge.target_node_id in adopted_ids):
                    raise BpmnDomainError("bpmn_element_protected", "A chosen lane has a locked connector")
            for shape in operation.shapes:
                node = state.nodes_by_key.get(shape.semantic_node_key)
                if node is not None and (node.locked or node.hidden or node.layer_index != state.process.layer_index):
                    raise BpmnDomainError("bpmn_element_protected", "A protected element would need to move")
            from .pool_from_lanes import create_pool_from_lanes
            candidate = create_pool_from_lanes(state.document, operation)
            batch = None
        elif delete_pool_operations:
            if len(request.operations) != 1:
                raise BpmnNormativePublicOperationError(
                    "bpmn_pool_delete_batch_mixed",
                    "Pool deletion must be the only operation in its batch",
                )
            delete_pool = delete_pool_operations[0]
            if state.process.locked:
                raise BpmnDomainError(
                    "bpmn_process_locked",
                    "Unlock this BPMN process before deleting a pool",
                )
            pool_node = state.nodes_by_key.get(delete_pool.semantic_pool_key)
            if pool_node is None or pool_node.node_type != "bpmnPool":
                raise BpmnDomainError("bpmn_pool_not_found", "The BPMN pool no longer exists")
            by_id = {node.id: node for node in state.nodes_by_key.values()}
            for node in state.nodes_by_key.values():
                cursor = node
                seen: set[UUID] = set()
                inside_pool = False
                while cursor is not None and cursor.id not in seen:
                    seen.add(cursor.id)
                    if cursor.id == pool_node.id:
                        inside_pool = True
                        break
                    cursor = by_id.get(cursor.parent_node_id)
                if inside_pool and (node.locked or node.hidden):
                    raise BpmnDomainError(
                        "bpmn_element_protected",
                        "Unlock and show the pool contents before deleting it",
                    )
            from .pool_deletion import delete_normative_pool
            candidate = delete_normative_pool(state.document, delete_pool)
            batch = None
        elif delete_lane_operations:
            if len(request.operations) != 1:
                raise BpmnNormativePublicOperationError(
                    "bpmn_lane_delete_batch_mixed",
                    "Lane deletion must be the only operation in its batch",
                )
            delete_lane = delete_lane_operations[0]
            if state.process.locked:
                raise BpmnDomainError(
                    "bpmn_process_locked",
                    "Unlock this BPMN process before deleting a lane",
                )
            lane_ids = {
                state.nodes_by_key[key].id
                for key in delete_lane.semantic_lane_keys
                if key in state.nodes_by_key
                and state.nodes_by_key[key].node_type == "bpmnLane"
            }
            by_id = {node.id: node for node in state.nodes_by_key.values()}
            for node in state.nodes_by_key.values():
                cursor = node
                seen: set[UUID] = set()
                inside_deleted_lane = False
                while cursor is not None and cursor.id not in seen:
                    seen.add(cursor.id)
                    if cursor.id in lane_ids:
                        inside_deleted_lane = True
                        break
                    cursor = by_id.get(cursor.parent_node_id)
                if inside_deleted_lane and (node.locked or node.hidden):
                    raise BpmnDomainError(
                        "bpmn_element_protected",
                        "Unlock and show the lane contents before deleting it",
                    )
            candidate = delete_normative_lanes(
                state.document,
                delete_lane.semantic_lane_keys,
            )
            batch = None
        elif flow_label_operations:
            if len(request.operations) != 1:
                raise BpmnDomainError("bpmn_flow_label_batch_mixed", "A connector label edit must be saved separately")
            edit_flow = flow_label_operations[0]
            edge = state.edges_by_key.get(edit_flow.semantic_edge_key)
            if edge is None:
                raise BpmnDomainError("bpmn_flow_not_found", "This BPMN connector no longer exists")
            if state.process.locked or (edge.style or {}).get("locked") or (edge.style or {}).get("hidden"):
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the connector before editing it")
            candidate = edit_normative_flow_label(state.document, edit_flow, canonical_xml=state.definition.canonical_xml)
            batch = None
        elif edit_operations:
            if len(request.operations) != 1:
                raise BpmnNormativePublicOperationError(
                    "bpmn_element_edit_batch_mixed",
                    "An element edit must be the only operation in its batch",
                )
            edit = edit_operations[0]
            canvas_node = state.nodes_by_key.get(edit.semantic_node_key)
            if canvas_node is None and edit.semantic_node_key == state.document.process.key:
                canvas_node = state.process
            if canvas_node is not None and canvas_node.locked:
                raise BpmnDomainError("bpmn_element_locked", "Unlock this BPMN element before editing it")
            if state.process.locked:
                raise BpmnDomainError("bpmn_process_locked", "Unlock this BPMN process before editing its elements")
            if canvas_node is not None and (canvas_node.payload or {}).get("bpmn_financial_controls") and edit.node_type not in {"bpmnTask", "bpmnGateway"}:
                raise BpmnDomainError("bpmn_element_controls_incompatible", "Remove or reassign this element's governance controls before changing its type")
            if edit.node_type != "bpmnTask" and any(
                node.node_type == "bpmnBoundaryEvent" and node.attached_to_key == edit.semantic_node_key
                for node in state.document.nodes
            ):
                raise BpmnDomainError("bpmn_element_boundary_incompatible", "Detach this task's boundary events before changing its type")
            candidate = edit_normative_element(
                state.document,
                edit,
                canonical_xml=state.definition.canonical_xml,
            )
            if "actor_binding" in edit.model_fields_set:
                if edit.node_type != "bpmnLane":
                    raise BpmnDomainError(
                        "bpmn_lane_actor_binding_invalid",
                        "Actor bindings can only be attached to BPMN lanes",
                    )
                lane = next(
                    (item for item in state.document.lanes if item.key == edit.semantic_node_key),
                    None,
                )
                if lane is None:
                    raise BpmnDomainError(
                        "bpmn_lane_not_found",
                        "The BPMN lane no longer exists",
                    )
                # edit_normative_element already wrote and checked this actor extension.
            batch = None
        elif aggregate_operations:
            if len(request.operations) != 1:
                raise BpmnNormativePublicOperationError(
                    "bpmn_di_aggregate_batch_mixed",
                    "A whole-process translation must be the only operation in its batch",
                )
            if state.process.locked or any(
                node.locked or node.hidden or node.layer_index != state.process.layer_index
                for node in state.nodes_by_key.values()
            ):
                raise BpmnDomainError(
                    "bpmn_element_protected",
                    "Unlock and show the complete BPMN process before moving it",
                )
            if any((edge.style or {}).get("locked") or (edge.style or {}).get("hidden") for edge in state.edges_by_key.values()):
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the process connectors before moving it")
            batch = compile_public_di_aggregate_translation(
                state.document,
                aggregate_operations[0],
                expected_graph_sha256=state.graph_sha256,
            )
        elif remove_element_operations:
            if len(remove_element_operations) != len(request.operations):
                raise BpmnNormativePublicOperationError(
                    "bpmn_element_removal_batch_mixed",
                    "BPMN element deletion cannot be mixed with other operation kinds",
                )
            if state.process.locked:
                raise BpmnDomainError(
                    "bpmn_process_locked",
                    "Unlock this BPMN process before deleting its elements",
                )
            for operation in remove_element_operations:
                if operation.element_kind == "node":
                    node = state.nodes_by_key.get(operation.semantic_element_key)
                    if node is None:
                        raise BpmnDomainError(
                            "bpmn_element_removal_not_found",
                            "The BPMN node no longer exists",
                        )
                    if node.locked or node.hidden:
                        raise BpmnDomainError(
                            "bpmn_element_protected",
                            "Unlock and show the BPMN node before deleting it",
                        )
                else:
                    edge = state.edges_by_key.get(operation.semantic_element_key)
                    if edge is None:
                        raise BpmnDomainError(
                            "bpmn_element_removal_not_found",
                            "The BPMN connector no longer exists",
                        )
                    if (edge.style or {}).get("locked"):
                        raise BpmnDomainError(
                            "bpmn_element_protected",
                            "Unlock the BPMN connector before deleting it",
                        )
            batch = compile_public_element_removal_operations(
                state.document,
                remove_element_operations,
                expected_graph_sha256=state.graph_sha256,
            )
        elif rewire_operations:
            if len(request.operations) != 1:
                raise BpmnNormativePublicOperationError(
                    "bpmn_flow_reconnection_batch_mixed",
                    "A connector reattachment must be the only operation in its batch",
                )
            operation = rewire_operations[0]
            edge = state.edges_by_key.get(operation.semantic_edge_key)
            source = state.nodes_by_key.get(operation.source_node_key)
            target = state.nodes_by_key.get(operation.target_node_key)
            if state.process.locked or edge is None or source is None or target is None:
                raise BpmnDomainError(
                    "bpmn_flow_reconnection_invalid",
                    "The BPMN connector or one of its endpoints is no longer available",
                )
            if (edge.style or {}).get("locked") or source.locked or source.hidden or target.locked or target.hidden:
                raise BpmnDomainError(
                    "bpmn_element_protected",
                    "Unlock and show the BPMN connector endpoints before reattaching it",
                )
            batch = compile_public_flow_reconnection_operation(
                state.document,
                operation,
                expected_graph_sha256=state.graph_sha256,
            )
        elif route_operations or shape_operations:
            if len(route_operations) + len(shape_operations) != len(request.operations):
                raise BpmnNormativePublicOperationError(
                    "bpmn_di_batch_mixed",
                    "DI intents cannot be mixed with occurrence-graph edits in one batch",
                )
            if route_operations and shape_operations:
                raise BpmnNormativePublicOperationError(
                    "bpmn_di_intent_kinds_mixed",
                    "Shape and connector DI intents must use separate batches",
                )
            if route_operations:
                batch = compile_public_di_edge_route_operations(
                    state.document,
                    route_operations,
                    expected_graph_sha256=state.graph_sha256,
                    _verified_graph_sha256=state.graph_sha256,
                )
            else:
                batch = compile_public_di_shape_operations(
                    state.document,
                    shape_operations,
                    expected_graph_sha256=state.graph_sha256,
                    _verified_graph_sha256=state.graph_sha256,
                    automatic_route_keys=frozenset(key for key, edge in state.edges_by_key.items() if not (edge.style or {}).get("manualRoute")),
                )
        else:
            placement_secret = derive_normative_signing_secret(
                settings.jwt_secret,
                purpose="placement",
            )
            batch = compile_public_normative_operations(
                state.normative,
                request.operations,
                definition_id=definition_id,
                definition_revision=state.definition.revision,
                board_id=state.board.id,
                process_id=state.process.id,
                expected_graph_sha256=state.graph_sha256,
                secret=placement_secret,
            )
    except BpmnNormativePublicOperationError as error:
        raise _operation_error(
            error.code,
            str(error),
            diagnostics=[error.to_dict()],
        ) from error
    di_operations = [*route_operations, *rewire_operations, *shape_operations, *aggregate_operations]
    verified_di_delta = False
    if _draft_materialization is not None or create_flow_operations or scalar_edits or delete_lane_operations or pool_operations or restore_operations:
        applied = BpmnGraphOperationResultV1(
            document=candidate,
            base_graph_sha256=state.graph_sha256,
            result_graph_sha256="" if scalar_edits else normative_authoring_graph_sha256(candidate),
            applied=True,
            serialized_xml=draft_xml if _draft_materialization is not None else None,
        )
    elif di_operations and not batch.operations:
        applied = BpmnGraphOperationResultV1(
            document=state.normative,
            base_graph_sha256=state.graph_sha256,
            result_graph_sha256=state.graph_sha256,
            applied=True,
        )
    else:
        from .normative_operations import apply_verified_di_operations
        applied = apply_verified_di_operations(
            state.normative, batch,
            _verified_graph_sha256=state.graph_sha256,
            _defer_result_digest=True,
        ) if di_operations else None
        verified_di_delta = applied is not None
        if applied is None:
            applied = apply_bpmn_normative_operations(state.normative, batch)
    if not applied.applied:
        diagnostics = [item.to_dict() for item in applied.diagnostics]
        raise _operation_error(
            (
                diagnostics[0]["code"]
                if len(diagnostics) == 1
                and isinstance(diagnostics[0].get("code"), str)
                else "bpmn_normative_operation_rejected"
            ),
            truncate_utf8(
                "The normative BPMN operation batch was rejected atomically",
                768,
            ),
            diagnostics=diagnostics,
        )
    marker_change_required = any(
        ((state.edges_by_key[operation.semantic_edge_key].style or {}).get(
            "manualRoute"
        ) is True)
        != bool(operation.waypoints)
        for operation in route_operations
    )
    marker_change_required = marker_change_required or any(
        ((state.edges_by_key[operation.semantic_edge_key].style or {}).get(
            "manualRoute"
        ) is True)
        != bool(operation.waypoints)
        for operation in rewire_operations
    )
    routing_repair_required = bool(legacy_straight_route_keys(state.document, state.edges_by_key))
    if _draft_materialization is None and di_operations and not batch.operations and not marker_change_required and not routing_repair_required:
        current_version_id = state.definition.validated_version_id
        if current_version_id is None:  # pragma: no cover - authority invariant
            raise BpmnDomainError(
                "bpmn_normative_authority_drift",
                "The BPMN authority has no immutable validated version",
            )
        result = BpmnNormativeMutationResultV1(
            project_id=project_id,
            definition_id=state.definition.id,
            definition_revision=state.definition.revision,
            board_id=state.board.id,
            board_revision=state.board.revision,
            process_id=request.process_id,
            base_graph_sha256=state.graph_sha256,
            result_graph_sha256=state.graph_sha256,
            semantic_sha256=state.semantic_sha256,
            diagram_sha256=state.diagram_sha256,
            current_version_id=current_version_id,
            canvas_changed=False,
            project_sequence=None,
            changed_edges=[_changed_edge_view(state.edges_by_key[op.semantic_edge_key]) for op in [*route_operations, *rewire_operations]],
        )
        idempotency.result = {
            "request_sha256": request_sha256,
            "result": result.model_dump(mode="json"),
        }
        idempotency.expires_at = datetime.now(timezone.utc) + _IDEMPOTENCY_TTL
        await session.flush()
        return BpmnNormativeMutationCommit(result=result)
    selection = state.document.normative_projection_selection
    if selection is None:  # pragma: no cover - authority verification invariant
        raise BpmnDomainError(
            "bpmn_normative_projection_selection_missing",
            "The BPMN definition has no persisted projection selection",
        )
    process_occurrence_key = selection.process_occurrence_key
    diagram_occurrence_key = selection.diagram_occurrence_key
    if _draft_materialization is not None or create_flow_operations or scalar_edits or delete_lane_operations or pool_operations or restore_operations:
        before_by_key = {item.key: item for item in state.normative.occurrences}
        for old_key, label in (
            (selection.process_occurrence_key, "process"),
            (selection.diagram_occurrence_key, "diagram"),
        ):
            xml_id = before_by_key[old_key].xml_id
            matches = [item.key for item in applied.document.occurrences if item.xml_id == xml_id] if xml_id else []
            if (not xml_id and label == "diagram" and (_draft_materialization is not None or aggregate_operations)
                and old_key in state.normative.di_root_keys
                and _diagram_container_identity(state.normative) == _diagram_container_identity(applied.document)):
                # Only these internal builders preserve the ordered diagram
                # containers; do not infer identity across structural restores.
                index = state.normative.di_root_keys.index(old_key)
                matches = [applied.document.di_root_keys[index]]
            if len(matches) != 1:
                raise BpmnDomainError(
                    "bpmn_normative_projection_selection_missing",
                    f"The selected BPMN {label} lost its canonical identity",
                )
            if label == "process":
                process_occurrence_key = matches[0]
            else:
                diagram_occurrence_key = matches[0]
    projected = draft_prepared_validation.projected if draft_prepared_validation else (
        _project_simple_element_edit(
            state.document,
            applied.document,
            scalar_edits[0],
            process_occurrence_key=process_occurrence_key,
            diagram_occurrence_key=diagram_occurrence_key,
        )
        if single_scalar_edit
        else None
    )
    fast_di_projection = False
    if projected is None and di_operations:
        from .di_edit import project_existing_di_edit
        projected = project_existing_di_edit(state.document, applied.document)
        fast_di_projection = projected is not None
    if projected is None:
        try:
            projected = (await run_bpmn_cpu(
                project_bpmn_normative_document, applied.document,
                selected_process_occurrence_key=process_occurrence_key,
                selected_diagram_occurrence_key=diagram_occurrence_key,
                verified_serialized_xml=applied.serialized_xml,
            )).document
        except (BpmnXmlCodecError, BpmnNormativeDocumentError, ValueError) as error:
            raise BpmnDomainError(
                "bpmn_normative_projection_failed",
                f"The accepted normative graph cannot be projected to the governed canvas: {error}",
            ) from error
    accepted_import_findings = _accepted_import_finding_identities(
        state.definition
    )
    # A verified name delta changes no topology, references or geometry. Keep
    # existing draft findings until explicit validation, while the serializer
    # still proves the exact delta and checks XSD/reference integrity.
    candidate_semantic_sha256 = (
        state.semantic_sha256 if verified_di_delta
        else normative_semantic_graph_sha256(applied.document)
    )
    verified_name_edit = single_scalar_edit and _only_existing_names_changed(state.normative, applied.document)
    # A compiled DI-only change has already passed exact serialization, XSD and
    # reference checks. Geometry findings remain advisory until Validate; do
    # not re-run whole-process collision checks or parse this same XML again.
    diagram_only_edit = bool(_draft_materialization is None and di_operations and applied.serialized_xml is not None
                             and candidate_semantic_sha256 == state.semantic_sha256)
    reused_validation_reports = None
    if verified_name_edit or diagram_only_edit:
        persisted_report = state.definition.validation_report or {}
        try:
            old_pre = _load_persisted_validation_report(persisted_report["pre_validation"])
            old_post = _load_persisted_validation_report(persisted_report["post_validation"])
            old_xml = _load_persisted_validation_report(persisted_report["xml_validation"])
            xsd = persisted_report["xsd_validation"]
            if old_pre.valid and old_post.valid and old_xml.valid and xsd.get("performed") and xsd.get("normative_schema_url"):
                reused_validation_reports = (old_pre, old_post, BpmnXmlValidationResult(report=old_xml,
                    parsed_element_count=len(applied.document.occurrences), xsd_validation_performed=True,
                    xsd_validator=xsd.get("validator"), normative_schema_url=xsd["normative_schema_url"]))
        except (KeyError, TypeError, ValueError):
            pass
    raw_pre_report = (draft_prepared_validation.raw_pre_report if draft_prepared_validation
        else reused_validation_reports[0] if reused_validation_reports
        else await run_bpmn_cpu(validate_document, projected))
    accepted_mutation_findings = (
        accepted_import_findings | restored_version_accepted_findings
    )
    if delete_lane_operations and not projected.nodes and not projected.conversations:
        accepted_mutation_findings = accepted_mutation_findings | frozenset(
            _validation_finding_identity(finding)
            for finding in raw_pre_report.findings
            if finding.code == "empty_process_model"
        )
    if shape_operations or scalar_edits:
        accepted_mutation_findings |= frozenset(
            _validation_finding_identity(finding) for finding in raw_pre_report.findings
            if finding.code in LAYOUT_ADVISORY_CODES
        )
    pre_report = _accepted_findings_as_warnings(
        raw_pre_report,
        accepted_findings=accepted_mutation_findings,
    )
    _raise_if_invalid(pre_report, code="bpmn_normative_projection_failed")
    layout = draft_prepared_validation.layout if draft_prepared_validation else await run_bpmn_cpu(layout_document, projected)
    canonical = draft_prepared_validation.canonical if draft_prepared_validation else (
        BpmnCanonicalXml(
            xml=applied.serialized_xml or serialize_bpmn_normative_document(applied.document, verified_name_edit_from=state.normative, _reuse_verified_reference_checks=verified_name_edit, _check_storage_at_persistence=verified_name_edit),
            semantic_sha256=candidate_semantic_sha256,
            diagram_sha256=state.diagram_sha256 if verified_name_edit else normative_di_graph_sha256(applied.document),
            element_ids={
                item.key: item.xml_id
                for item in applied.document.occurrences
                if item.xml_id is not None
            },
            semantic_document=projected,
            document=projected,
        )
        if single_scalar_edit or applied.serialized_xml is not None
        else serialize_bpmn_document(projected, layout)
    )
    if single_scalar_edit:
        canonical_bytes = canonical.xml.encode("utf-8")
        applied.document.source_sha256 = hashlib.sha256(canonical_bytes).hexdigest()
        applied.document.source_bytes = len(canonical_bytes)
        projected.normative_document = applied.document
        from dataclasses import replace
        # The persistence path hashes its already-serialized authority below.
    catalog = normative_import_catalog(applied.document)
    xml_result = draft_prepared_validation.xml_result if draft_prepared_validation else (
        reused_validation_reports[2] if reused_validation_reports else await run_bpmn_cpu(
            validate_bpmn_xml, canonical.xml,
            import_catalog=catalog,
            normative_authority=True,
        ))
    record_phase("project_validate")
    if shape_operations or scalar_edits:
        accepted_mutation_findings |= frozenset(
            _validation_finding_identity(finding) for finding in xml_result.report.findings
            if finding.code in LAYOUT_ADVISORY_CODES
        )
    candidate_xml_report = _accepted_findings_as_warnings(
        xml_result.report,
        accepted_findings=accepted_mutation_findings,
    )
    _raise_if_invalid(
        candidate_xml_report,
        code="bpmn_normative_validation_failed",
    )
    # This re-parses canonical XML, reprojects the graph, and requires exact
    # graph/native parity before any persistent row is touched.
    di_error_codes = {
        item.code for item in xml_result.report.findings
        if item.severity == "error"
        and (item.code.startswith("di_") or item.code == "flow_di_missing")
    }
    validation_evidence = draft_prepared_validation.evidence if draft_prepared_validation else (
        {
            "di_validation": {
                "passed": not di_error_codes,
                "shape_count": len(layout.nodes) + len(layout.participants),
                "edge_count": len(layout.flows) + len(layout.conversation_links),
                "error_codes": sorted(di_error_codes),
                "sha256": canonical.diagram_sha256,
            },
            "semantic_round_trip": {
                "passed": True,
                "semantic_sha256": canonical.semantic_sha256,
                "parsed_sha256": canonical.semantic_sha256,
                "native_projection_sha256": _projection_sha256(projected),
            },
        }
        if single_scalar_edit or diagram_only_edit
        else await run_bpmn_cpu(
            _canonical_validation_evidence, projected,
            canonical,
            layout,
            xml_result,
            _parsed_xml=draft_parsed_xml if _draft_materialization is not None else None,
        )
    )

    fast_di_keys = None
    if fast_di_projection:
        old_shapes = {(shape.shape_kind, shape.key): shape for shape in state.document.diagram.shapes}
        old_edges = {(edge.edge_kind, edge.key): edge for edge in state.document.diagram.edges}
        fast_di_keys = frozenset({
            *[shape.key for shape in projected.diagram.shapes if old_shapes.get((shape.shape_kind, shape.key)) != shape],
            *[edge.key for edge in projected.diagram.edges if old_edges.get((edge.edge_kind, edge.key)) != edge],
            # A no-distance move can still repair an old routing flag. The
            # authority check has already required exact endpoint geometry.
            *legacy_straight_route_keys(projected, state.edges_by_key),
        })
    draft_canvas_keys = (_draft_materialization.changed_canvas_keys(state, projected, layout)
        if _draft_materialization is not None else None)
    before_canvas_sha256 = state.canvas_sha256
    if _draft_materialization is not None:
        for key, edge in state.edges_by_key.items():
            if str(edge.id) in _draft_materialization.touched["edges"] and str(edge.id) in _draft_materialization.final_rows["edges"]:
                desired = _draft_materialization.final_rows["edges"][str(edge.id)]["style"] or {}
                style = dict(edge.style or {})
                if desired.get("manualRoute"):
                    style["manualRoute"] = True
                else:
                    style.pop("manualRoute", None)
                edge.style = style
    for operation in ([] if _draft_materialization is not None else [*route_operations, *rewire_operations]):
        edge = state.edges_by_key.get(operation.semantic_edge_key)
        if edge is None:  # pragma: no cover - canonical projection invariant
            raise BpmnDomainError(
                "bpmn_di_edge_projection_missing",
                "The committed DI route has no canonical canvas edge projection",
            )
        style = dict(edge.style or {})
        if operation.waypoints:
            style["manualRoute"] = True
        else:
            style.pop("manualRoute", None)
        if edge.style != style:
            edge.style = style
            edge.revision += 1
    if route_operations or rewire_operations:
        await session.flush()
    try:
        claimed_board = await claim_board_revision(
            session,
            board_id=state.board.id,
            project_id=project_id,
            expected_revision=request.expected_board_revision,
            include_deleted=include_deleted_board,
        )
    except BoardRevisionConflict as conflict:
        raise BpmnDomainError(
            "stale_board_revision",
            (
                "The BPMN board revision changed before the normative mutation "
                f"could claim it (current={conflict.current_revision})"
            ),
        ) from None

    # Reuse the governed projector/persistence path, but with a preclaimed
    # Board revision and diff-aware row updates.  The outer Project lock was
    # acquired before Board/Definition/projection locks.
    from .service import BpmnValidatedProjection, _CanvasState, patch_bpmn_process

    patched = await patch_bpmn_process(
        session,
        project_id=project_id,
        user_id=user_id,
        command=BpmnProcessPatch(
            board_id=request.board_id,
            process_id=request.process_id,
            expected_board_revision=request.expected_board_revision,
        ),
        authoritative_document=projected,
        expected_definition_revision=request.expected_definition_revision,
        expected_normative_graph_sha256=request.expected_graph_sha256,
        board_revision_claimed=True,
        allowed_semantic_type_changes=frozenset(
            [
                (
                    operation.semantic_node_key,
                    "bpmnBoundaryEvent",
                    "bpmnIntermediateEvent",
                )
                for operation in shape_operations
                if isinstance(operation, BpmnPublicDetachBoundaryEventV1)
            ] + [
                (
                    operation.semantic_node_key,
                    state.nodes_by_key[operation.semantic_node_key].node_type,
                    operation.node_type,
                )
                for operation in edit_operations
                if operation.semantic_node_key in state.nodes_by_key
            ]
        ),
        accepted_validation_findings=accepted_mutation_findings,
        validated_projection=BpmnValidatedProjection(
            document=projected,
            pre_report=pre_report,
            layout=layout,
            canonical=canonical,
            xml_result=xml_result,
            validation_evidence=validation_evidence,
            post_report=reused_validation_reports[1] if reused_validation_reports else None,
            layout_checks_deferred=diagram_only_edit or bool(reused_validation_reports and (state.definition.validation_report or {}).get("layout_validation", {}).get("status") == "pending"),
        ),
        changed_semantic_keys=(
            draft_canvas_keys if _draft_materialization is not None
            else frozenset({scalar_edits[0].semantic_edge_key if isinstance(scalar_edits[0], BpmnPublicEditFlowLabelV1) else scalar_edits[0].semantic_node_key})
            if single_scalar_edit
            else fast_di_keys if fast_di_projection
            else frozenset() if normative_native_projection_equivalent(state.document, projected)
            else None
        ),
        changed_geometry=fast_di_projection or draft_canvas_keys is not None,
        preferred_edge_ids=(
            _draft_materialization.preferred_edge_ids(state) if _draft_materialization is not None
            else {created_flow_key: create_flow_operations[0].client_edge_id} if create_flow_operations else None
        ),
        recoverable_edge_ids=(frozenset(_draft_materialization.preferred_edge_ids(state).values()) if _draft_materialization is not None else frozenset()),
        created_draft_rows=(_draft_materialization.final_rows if _draft_materialization is not None else None),
        recoverable_node_ids=(frozenset(UUID(key) for key in _draft_materialization.archived_nodes) if _draft_materialization is not None else frozenset()),
        verified_canvas_state=_CanvasState(
            document=state.document, process=state.process, definition=state.definition,
            nodes_by_key=state.nodes_by_key, edges_by_key=state.edges_by_key,
            model_objects_by_id=state.model_objects_by_id,
        ),
        include_deleted_board=include_deleted_board,
    )
    if _draft_materialization is not None:
        from .draft_flow_creation import preserve_deleted_flows
        await preserve_deleted_flows(session,_draft_materialization)
        from .draft_node_deletion import preserve_deleted_nodes
        await preserve_deleted_nodes(session,_draft_materialization)
        from .draft_node_recovery import preserve_draft_appearance
        await preserve_draft_appearance(session,_draft_materialization)
    record_phase("canvas_patch")
    definition = await session.get(BpmnDefinition, definition_id)
    if definition is None:  # pragma: no cover - locked identity invariant
        raise BpmnDomainError(
            "bpmn_definition_not_found",
            "The BPMN definition disappeared during its normative mutation",
        )
    if patched.definition_id != definition_id:
        raise BpmnDomainError(
            "bpmn_definition_projection_mismatch",
            "The persisted mutation updated a different BPMN definition",
        )
    if not applied.result_graph_sha256:
        # patch_bpmn_process already hashes the exact serialized authority that
        # it stores. Reuse it rather than dumping the complete graph again.
        from dataclasses import replace
        applied = replace(applied, result_graph_sha256=definition.validation_report["normative_authoring_graph_sha256"])
    definition.validation_report = {
        **(definition.validation_report or {}),
        "normative_authoring_graph_sha256": applied.result_graph_sha256,
    }
    await session.flush()
    if single_scalar_edit or fast_di_projection or draft_canvas_keys is not None:
        # An element edit cannot add/remove graph rows. Refresh only the rows
        # the projector changed and retain the already-verified process scope.
        # Reloading the whole process here made this phase contend with every
        # board-load request in the browser.
        refreshed_nodes = list(await session.scalars(
            select(CanvasNode)
            .where(CanvasNode.id.in_({
                *patched.created_node_ids,
                *patched.updated_node_ids,
            }))
            .execution_options(populate_existing=True)
        ))
        refreshed_by_id = {node.id: node for node in refreshed_nodes}
        state.nodes_by_key = {
            key: refreshed_by_id.get(node.id, node)
            for key, node in state.nodes_by_key.items()
        }
        state.document = patched.document
        state.definition = definition
        current_state = state
    else:
        current_state = await _load_canvas_state(
            session,
            board=claimed_board,
            process_id=request.process_id,
            lock=False,
            include_deleted_model_objects=include_deleted_board,
        )
    record_phase("canvas_reload")
    # patch_bpmn_process computed this receipt after writing these exact rows.
    after_canvas_sha256 = definition.validation_report["canvas_state"]["sha256"]
    canvas_changed = before_canvas_sha256 != after_canvas_sha256
    changed_node_ids = {
        *patched.created_node_ids,
        *patched.updated_node_ids,
    }
    changed_nodes = [
        _changed_node_view(node)
        for node in current_state.nodes_by_key.values()
        if node.id in changed_node_ids
    ]
    version_overrides = await bpmn_mutation_version_overrides(
        session,
        board=claimed_board,
        definition=definition,
        node_ids=list({
            *patched.created_node_ids,
            *patched.updated_node_ids,
            *patched.deleted_node_ids,
        }),
        edge_ids=list({
            *patched.created_edge_ids,
            *patched.updated_edge_ids,
            *patched.deleted_edge_ids,
        }),
    )
    record_phase("version_rows")
    version = await create_project_version(
        session,
        project_id,
        actor,
        request.version_label
        or f"Edit BPMN: {projected.process.name}"[:200],
        commit=False,
        batch_key=request.version_batch_key,
        state_overrides=version_overrides,
        integrity_evidence={
            "kind": "bpmn_normative_binding.v2",
            "definition_id": str(definition.id),
            "definition_sha256": _binding_json_sha256(_definition_binding_row(
                definition, (
                "id", "project_id", "process_model_object_id", "standard_version",
                "conformance_class", "revision", "semantic_document", "canonical_xml",
                "validation_report", "updated_by_id",
            ))),
            "projection_sha256": bpmn_canvas_projection_digest(
                current_state.process, current_state.nodes_by_key,
                current_state.edges_by_key, current_state.model_objects_by_id,
                encoding="orjson",
            ),
        },
    )
    record_phase("version_write")
    definition.validated_version_id = version.id
    definition.updated_by_id = user_id
    await session.flush()
    await _cache_verified_authority(
        session,
        project_id=project_id,
        board=claimed_board,
        state=current_state,
        canvas_sha256=after_canvas_sha256,
        graph_sha256=applied.result_graph_sha256,
        semantic_sha256=patched.semantic_sha256,
        diagram_sha256=canonical.diagram_sha256,
        metadata_already_shared=verified_name_edit or verified_di_delta,
    )
    changed_edge_ids = {*patched.created_edge_ids, *patched.updated_edge_ids}
    reported_route_keys = {op.semantic_edge_key for op in [*route_operations, *rewire_operations]}
    project_sequence = await next_project_sequence(session, project_id)
    result = BpmnNormativeMutationResultV1(
        project_id=project_id,
        definition_id=definition.id,
        definition_revision=definition.revision,
        board_id=claimed_board.id,
        board_revision=claimed_board.revision,
        process_id=request.process_id,
        base_graph_sha256=applied.base_graph_sha256,
        result_graph_sha256=applied.result_graph_sha256,
        semantic_sha256=patched.semantic_sha256,
        diagram_sha256=canonical.diagram_sha256,
        current_version_id=version.id,
        canvas_changed=canvas_changed,
        project_sequence=project_sequence,
        changed_nodes=changed_nodes,
        changed_edges=[_changed_edge_view(edge) for key, edge in current_state.edges_by_key.items()
            if edge.id in changed_edge_ids or key in reported_route_keys],
    )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type="bpmn.normative.committed",
        entity_type="bpmn_definition",
        entity_id=definition.id,
        request_id=request.client_request_id,
        data={
            "request_sha256": request_sha256,
            "board_id": str(claimed_board.id),
            "process_id": str(request.process_id),
            "version_id": str(version.id),
            "base_definition_revision": request.expected_definition_revision,
            "result_definition_revision": definition.revision,
            "base_board_revision": request.expected_board_revision,
            "result_board_revision": claimed_board.revision,
            "base_graph_sha256": applied.base_graph_sha256,
            "result_graph_sha256": applied.result_graph_sha256,
            "canvas_changed": canvas_changed,
            "project_sequence": project_sequence,
        },
    )
    idempotency.result = {
        "request_sha256": request_sha256,
        "result": result.model_dump(mode="json"),
    }
    idempotency.expires_at = datetime.now(timezone.utc) + _IDEMPOTENCY_TTL
    await session.flush()
    record_phase("audit_flush")
    performance_logger.info(json.dumps({
        "event": "bpmn_normative_performance",
        "project_id": str(project_id),
        "definition_id": str(definition_id),
        "total_ms": round((time.perf_counter() - performance_started) * 1000, 2),
        "phases_ms": performance_phases,
    }, separators=(",", ":")))
    return BpmnNormativeMutationCommit(result=result)


__all__ = (
    "BpmnNormativeMutationCommit",
    "commit_normative_operations",
    "read_normative_authority_page",
    "read_normative_occurrence_detail",
    "resolve_normative_placement_template",
)
