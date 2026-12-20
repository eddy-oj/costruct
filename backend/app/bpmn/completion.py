from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import BpmnDefinition, Board, CanvasEdge, CanvasNode, ProjectVersion
from ..project_versions import reconstruct_version_state
from .agent_classification import classification_only_semantic_document
from .conformance import process_modeling_conformance_status
from .schemas import BpmnDomainError, BpmnGoalCompletionGateResult, BpmnProcessDocument
from .service import (
    _load_canvas_state,
    _post_report,
    bpmn_canvas_state_digest,
    bpmn_canonical_persisted_projection,
    bpmn_canonical_version_projection,
)
from .standard_import import (
    normative_native_projection_equivalent,
    normative_native_projection_payload,
    project_bpmn_normative_document,
)
from .normative_codec import (
    normative_di_graph_sha256,
    normative_graph_equivalent,
    normative_graph_sha256,
    normative_import_catalog,
    normative_semantic_graph_sha256,
    parse_bpmn_normative_document,
)
from .xml_codec import BpmnXmlCodecError, parse_bpmn_document, semantic_document_sha256
from .xml_validation import validate_bpmn_xml


def _canonical_value(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _report_valid(report: dict[str, Any], section: str) -> bool:
    value = report.get(section)
    return bool(isinstance(value, dict) and value.get("valid") is True)


def _report_conformance_ready(report: dict[str, Any], section: str) -> bool:
    value = report.get(section)
    return bool(
        isinstance(value, dict)
        and value.get("process_modeling_conformance_ready") is True
        and not value.get("conformance_gap_codes")
    )


async def evaluate_bpmn_goal_completion_gate(
    session: AsyncSession,
    *,
    project_id: UUID,
    current_version_id: UUID | None,
    affected_definition_ids: Iterable[UUID] | None = None,
) -> BpmnGoalCompletionGateResult:
    """Authoritatively decide whether a BPMN-routed Goal may report objective_met.

    This function is read-only and makes no prompt/provider assumptions.  The
    operational ``validated_version_id`` is intentionally excluded from version
    artifacts, avoiding an impossible self-reference.  Instead, the gate proves
    that the linked current version contains byte-equivalent canonical BPMN
    content and report evidence for every affected definition.
    """

    blockers: set[str] = set()
    details: dict[str, Any] = {}
    conformance = process_modeling_conformance_status()
    if conformance.get("ready") is not True or conformance.get("gap_codes"):
        blockers.add("bpmn_process_modeling_conformance_not_ready")
        details["conformance_gap_codes"] = list(conformance.get("gap_codes") or [])

    current_version = None
    latest_version = await session.scalar(
        select(ProjectVersion)
        .where(ProjectVersion.project_id == project_id)
        .order_by(ProjectVersion.sequence.desc())
        .limit(1)
    )
    if current_version_id is None:
        blockers.add("bpmn_current_version_missing")
    else:
        current_version = await session.scalar(select(ProjectVersion).where(
            ProjectVersion.id == current_version_id,
            ProjectVersion.project_id == project_id,
        ))
        if current_version is None:
            blockers.add("bpmn_current_version_missing")
        if latest_version is None or latest_version.id != current_version_id:
            blockers.add("bpmn_version_is_not_current")

    requested_ids = set(affected_definition_ids or [])
    query = select(BpmnDefinition).where(BpmnDefinition.project_id == project_id)
    if affected_definition_ids is not None:
        if not requested_ids:
            blockers.add("bpmn_affected_definition_missing")
        else:
            query = query.where(BpmnDefinition.id.in_(requested_ids))
    definitions = list(await session.scalars(query.order_by(BpmnDefinition.id)))
    found_ids = {item.id for item in definitions}
    if requested_ids - found_ids:
        blockers.add("bpmn_affected_definition_missing")
        details["missing_definition_ids"] = sorted(str(item) for item in requested_ids - found_ids)
    if not definitions:
        blockers.add("bpmn_affected_definition_missing")

    version_definition_rows: dict[str, dict[str, Any]] = {}
    version_sections: dict[str, Any] = {}
    if current_version is not None:
        try:
            version_state = await reconstruct_version_state(session, current_version)
            version_sections = version_state.get("sections", {})
            rows = version_sections.get("bpmn_definitions", {})
            if isinstance(rows, dict):
                version_definition_rows = rows
            else:
                blockers.add("bpmn_version_definition_state_invalid")
        except (KeyError, TypeError, ValueError):
            blockers.add("bpmn_version_definition_state_invalid")

    definition_details: dict[str, list[str]] = {}
    for definition in definitions:
        item_blockers: set[str] = set()
        authoritative_projection: BpmnProcessDocument | None = None
        if definition.standard_version != "2.0.2" or definition.conformance_class != "process_modeling":
            item_blockers.add("bpmn_definition_profile_invalid")
        if current_version_id is None or definition.validated_version_id != current_version_id:
            item_blockers.add("bpmn_definition_version_link_mismatch")
        try:
            semantic = BpmnProcessDocument.model_validate(
                classification_only_semantic_document(definition.semantic_document)
            )
            normative = semantic.normative_document
            import_catalog = (
                normative_import_catalog(normative) if normative is not None else None
            )
            if normative is not None:
                parsed_normative = parse_bpmn_normative_document(
                    definition.canonical_xml,
                    import_catalog=import_catalog,
                )
                if not normative_graph_equivalent(normative, parsed_normative) or any((
                    normative_graph_sha256(normative)
                    != normative_graph_sha256(parsed_normative),
                    normative_semantic_graph_sha256(normative)
                    != normative_semantic_graph_sha256(parsed_normative),
                    normative_di_graph_sha256(normative)
                    != normative_di_graph_sha256(parsed_normative),
                )):
                    item_blockers.add("bpmn_semantic_xml_mismatch")
                selection = semantic.normative_projection_selection
                if selection is None:
                    item_blockers.add("bpmn_normative_projection_mismatch")
                else:
                    projection_result = project_bpmn_normative_document(
                        normative,
                        selected_process_occurrence_key=(
                            selection.process_occurrence_key
                        ),
                        selected_diagram_occurrence_key=(
                            selection.diagram_occurrence_key
                        ),
                    )
                    authoritative_projection = projection_result.document
                    if not normative_native_projection_equivalent(
                        semantic,
                        authoritative_projection,
                    ):
                        item_blockers.add("bpmn_normative_projection_mismatch")
            else:
                parsed = parse_bpmn_document(definition.canonical_xml)
                if (
                    parsed.model_copy(update={"diagram": None}).model_dump(mode="json")
                    != semantic.model_copy(update={"diagram": None}).model_dump(mode="json")
                ):
                    item_blockers.add("bpmn_semantic_xml_mismatch")
        except (ValidationError, BpmnXmlCodecError, ValueError):
            semantic = None
            import_catalog = None
            item_blockers.add("bpmn_semantic_xml_mismatch")

        xml_result = validate_bpmn_xml(
            definition.canonical_xml,
            import_catalog=import_catalog,
            normative_authority=bool(
                semantic is not None and semantic.normative_document is not None
            ),
        )
        if (
            xml_result.report.valid is not True
            or xml_result.xsd_validation_performed is not True
        ):
            item_blockers.add("bpmn_current_xml_validation_failed")

        report = definition.validation_report if isinstance(definition.validation_report, dict) else {}
        if not all(_report_valid(report, section) for section in (
            "pre_validation", "post_validation", "xml_validation",
        )):
            item_blockers.add("bpmn_persisted_validation_failed")
        if not all(_report_conformance_ready(report, section) for section in (
            "pre_validation", "post_validation", "xml_validation",
        )):
            item_blockers.add("bpmn_persisted_conformance_not_ready")
        xsd = report.get("xsd_validation")
        if not isinstance(xsd, dict) or xsd.get("performed") is not True:
            item_blockers.add("bpmn_persisted_xsd_evidence_missing")
        di = report.get("di_validation")
        if not isinstance(di, dict) or di.get("passed") is not True or di.get("error_codes"):
            item_blockers.add("bpmn_persisted_di_evidence_missing")
        elif (
            semantic is not None
            and semantic.normative_document is not None
            and di.get("sha256")
            != normative_di_graph_sha256(semantic.normative_document)
        ):
            item_blockers.add("bpmn_persisted_di_hash_mismatch")
        round_trip = report.get("semantic_round_trip")
        if not isinstance(round_trip, dict) or round_trip.get("passed") is not True:
            item_blockers.add("bpmn_persisted_round_trip_evidence_missing")
        elif semantic is not None:
            digest = semantic_document_sha256(semantic)
            if (
                report.get("semantic_sha256") != digest
                or round_trip.get("semantic_sha256") != digest
                or round_trip.get("parsed_sha256") != digest
            ):
                item_blockers.add("bpmn_persisted_round_trip_hash_mismatch")
            if semantic.normative_document is not None:
                projection_digest = hashlib.sha256(
                    _canonical_value(
                        normative_native_projection_payload(semantic)
                    ).encode()
                ).hexdigest()
                if round_trip.get("native_projection_sha256") != projection_digest:
                    item_blockers.add("bpmn_persisted_round_trip_hash_mismatch")

        process_row = (await session.execute(
            select(CanvasNode, Board)
            .join(Board, Board.id == CanvasNode.board_id)
            .where(
                CanvasNode.model_object_id == definition.process_model_object_id,
                CanvasNode.node_type == "bpmnContainer",
                CanvasNode.deleted_at.is_(None),
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
            )
            .order_by(CanvasNode.id)
        )).first()
        if process_row is None:
            item_blockers.add("bpmn_current_canvas_missing")
        else:
            process, board = process_row
            try:
                canvas_state = await _load_canvas_state(
                    session,
                    board=board,
                    process_id=process.id,
                    lock=False,
                )
                current_canvas_report = _post_report(
                    canvas_state.document,
                    canvas_state.process,
                    canvas_state.nodes_by_key,
                    canvas_state.edges_by_key,
                )
                if (
                    authoritative_projection is not None
                    and not normative_native_projection_equivalent(
                        canvas_state.document,
                        authoritative_projection,
                    )
                ):
                    item_blockers.add("bpmn_normative_projection_mismatch")
                if current_canvas_report.valid is not True:
                    item_blockers.add("bpmn_current_canvas_validation_failed")
                    details.setdefault("current_canvas_findings", {})[str(definition.id)] = [
                        item.code
                        for item in current_canvas_report.findings
                        if item.severity == "error"
                    ]

                if authoritative_projection is not None:
                    authoritative_canvas_report = _post_report(
                        authoritative_projection,
                        canvas_state.process,
                        canvas_state.nodes_by_key,
                        canvas_state.edges_by_key,
                    )
                    if authoritative_canvas_report.valid is not True:
                        item_blockers.add("bpmn_normative_projection_mismatch")
                        details.setdefault(
                            "normative_projection_canvas_findings",
                            {},
                        )[str(definition.id)] = [
                            item.code
                            for item in authoritative_canvas_report.findings
                            if item.severity == "error"
                        ]

                current_digest = bpmn_canvas_state_digest(
                    canvas_state.process,
                    canvas_state.nodes_by_key,
                    canvas_state.edges_by_key,
                    canvas_state.model_objects_by_id,
                )
                canvas_evidence = report.get("canvas_state")
                if not isinstance(canvas_evidence, dict):
                    item_blockers.add("bpmn_canvas_state_evidence_missing")
                else:
                    if (
                        canvas_evidence.get("board_id") != str(board.id)
                        or canvas_evidence.get("process_id") != str(process.id)
                    ):
                        item_blockers.add("bpmn_canvas_identity_mismatch")
                    if canvas_evidence.get("sha256") != current_digest:
                        item_blockers.add("bpmn_canvas_digest_mismatch")

                live_projection = bpmn_canonical_persisted_projection(
                    canvas_state.process,
                    canvas_state.nodes_by_key,
                    canvas_state.edges_by_key,
                    canvas_state.model_objects_by_id,
                )
                try:
                    version_projection = bpmn_canonical_version_projection(
                        version_sections,
                        live_projection,
                    )
                except (KeyError, TypeError, ValueError):
                    item_blockers.add("bpmn_current_version_canvas_mismatch")
                else:
                    if version_projection != live_projection:
                        item_blockers.add("bpmn_current_version_canvas_mismatch")
            except (BpmnDomainError, ValidationError, KeyError, TypeError, ValueError) as exc:
                item_blockers.add("bpmn_current_canvas_validation_failed")
                details.setdefault("current_canvas_errors", {})[str(definition.id)] = str(exc)

        version_row = version_definition_rows.get(str(definition.id))
        if not isinstance(version_row, dict):
            item_blockers.add("bpmn_definition_missing_from_current_version")
        else:
            comparable = {
                "id": str(definition.id),
                "project_id": str(definition.project_id),
                "process_model_object_id": str(definition.process_model_object_id),
                "standard_version": definition.standard_version,
                "conformance_class": definition.conformance_class,
                "revision": definition.revision,
                "semantic_document": definition.semantic_document,
                "canonical_xml": definition.canonical_xml,
                "validation_report": definition.validation_report,
                "updated_by_id": str(definition.updated_by_id) if definition.updated_by_id else None,
            }
            if _canonical_value(version_row) != _canonical_value(comparable):
                item_blockers.add("bpmn_current_version_content_mismatch")

        if item_blockers:
            definition_details[str(definition.id)] = sorted(item_blockers)
            blockers.update(item_blockers)

    if definition_details:
        details["definitions"] = definition_details
    return BpmnGoalCompletionGateResult(
        allowed=not blockers,
        project_id=project_id,
        current_version_id=current_version_id,
        definition_ids=sorted(found_ids, key=str),
        blocker_codes=sorted(blockers),
        details=details,
    )
