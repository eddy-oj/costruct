#!/usr/bin/env python3
"""Repair selected BPMN layouts and refresh their exact canvas evidence.

This recovery command uses the same typed BPMN projector and revision checks as
normal normative authoring. It repairs invalid-but-renderable BPMN DI routes,
then aligns every projected child with its process layer.
"""

from __future__ import annotations

import argparse
import asyncio
from uuid import UUID

from lxml import etree
from sqlalchemy import select

from app.audit import record_project_event
from app.bpmn.agent_classification import classification_only_semantic_document
from app.bpmn.normative_authoring_service import (
    _accepted_import_finding_identities,
)
from app.bpmn.normative_operations import normative_authoring_graph_sha256
from app.bpmn.normative_codec import (
    normative_import_catalog,
    parse_bpmn_normative_document,
)
from app.bpmn.io_service import _is_repairable_di_error, _repair_import_layout
from app.bpmn.schemas import BpmnProcessDocument, BpmnProcessPatch
from app.bpmn.standard_import import project_bpmn_normative_document
from app.bpmn.service import (
    _load_canvas_state,
    patch_bpmn_process,
)
from app.bpmn.layout import layout_document
from app.bpmn.xml_codec import serialize_bpmn_document
from app.bpmn.xml_validation import validate_bpmn_xml
from app.database import SessionLocal
from app.events import next_project_sequence
from app.models import Board, BpmnDefinition, CanvasNode, Project, User
from app.project_versions import create_project_version
from app.bpmn.xsd_registry import BPMN_DI_NS

PROJECT_ID = UUID("942e27ea-d525-4f7e-91a6-e7b9b7f4f3e1")


def _replace_selected_diagram(
    source_xml: str,
    repaired_xml: str,
    *,
    diagram_xml_id: str,
) -> bytes:
    source_root = etree.fromstring(source_xml.encode())
    repaired_root = etree.fromstring(repaired_xml.encode())
    diagram_tag = f"{{{BPMN_DI_NS}}}BPMNDiagram"
    source_diagram = next(
        (
            item
            for item in source_root.iter(diagram_tag)
            if item.get("id") == diagram_xml_id
        ),
        None,
    )
    repaired_diagram = next(
        (
            item
            for item in repaired_root.iter(diagram_tag)
            if item.get("id") == diagram_xml_id
        ),
        None,
    )
    if repaired_diagram is None:
        repaired_diagrams = list(repaired_root.iter(diagram_tag))
        repaired_diagram = (
            repaired_diagrams[0] if len(repaired_diagrams) == 1 else None
        )
    if source_diagram is None or repaired_diagram is None:
        raise SystemExit(
            f"Selected BPMN diagram {diagram_xml_id!r} is unavailable for repair"
        )
    repaired_diagram.set("id", diagram_xml_id)
    plane_tag = f"{{{BPMN_DI_NS}}}BPMNPlane"
    source_plane = source_diagram.find(plane_tag)
    repaired_plane = repaired_diagram.find(plane_tag)
    if source_plane is None or repaired_plane is None:
        raise SystemExit("Selected BPMN diagram has no repairable plane")
    if source_plane.get("id"):
        repaired_plane.set("id", source_plane.get("id"))
    source_di_ids = {
        (item.tag, item.get("bpmnElement")): item.get("id")
        for item in source_plane
        if item.get("bpmnElement") and item.get("id")
    }
    for item in repaired_plane:
        source_id = source_di_ids.get((item.tag, item.get("bpmnElement")))
        if source_id:
            item.set("id", source_id)
    parent = source_diagram.getparent()
    if parent is None:
        raise SystemExit("Selected BPMN diagram has no definitions parent")
    parent.replace(source_diagram, repaired_diagram)
    return etree.tostring(source_root, encoding="UTF-8", xml_declaration=True)


async def repair(board_ids: list[UUID], *, email: str, label: str) -> None:
    async with SessionLocal() as session:
        project = await session.scalar(
            select(Project).where(
                Project.id == PROJECT_ID,
                Project.deleted_at.is_(None),
            )
        )
        actor = await session.scalar(
            select(User).where(User.email == email, User.is_active.is_(True))
        )
        if project is None or actor is None:
            raise SystemExit("The project or requested active user is unavailable")

        repaired_definition_ids: list[UUID] = []
        for board_id in board_ids:
            board = await session.scalar(
                select(Board).where(
                    Board.id == board_id,
                    Board.project_id == PROJECT_ID,
                    Board.deleted_at.is_(None),
                )
            )
            if board is None:
                raise SystemExit(f"Board {board_id} is unavailable in the project")
            roots = list(
                await session.scalars(
                    select(CanvasNode).where(
                        CanvasNode.board_id == board.id,
                        CanvasNode.node_type == "bpmnContainer",
                        CanvasNode.deleted_at.is_(None),
                    )
                )
            )
            definitions = list(
                await session.scalars(
                    select(BpmnDefinition).where(
                        BpmnDefinition.project_id == PROJECT_ID,
                        BpmnDefinition.process_model_object_id.in_(
                            [root.model_object_id for root in roots if root.model_object_id]
                        ),
                    )
                )
            )
            definition_by_model = {
                definition.process_model_object_id: definition
                for definition in definitions
            }
            selected = [
                (root, definition_by_model[root.model_object_id])
                for root in roots
                if root.model_object_id in definition_by_model
            ]
            if not selected:
                raise SystemExit(f"Board {board_id} contains no managed BPMN definitions")

            for root, definition in selected:
                await session.refresh(board)
                await session.refresh(definition)
                document = BpmnProcessDocument.model_validate(
                    classification_only_semantic_document(
                        definition.semantic_document
                    )
                )
                if document.normative_document is None:
                    raise SystemExit(
                        f"Definition {definition.id} has no normative occurrence authority"
                    )
                expected_normative_graph_sha256 = normative_authoring_graph_sha256(
                    document.normative_document
                )
                source_xml_result = validate_bpmn_xml(
                    definition.canonical_xml,
                    import_catalog=normative_import_catalog(
                        document.normative_document
                    ),
                    normative_authority=True,
                )
                source_error_codes = sorted({
                    finding.code
                    for finding in source_xml_result.report.findings
                    if finding.severity == "error"
                })
                non_repairable_codes = [
                    code
                    for code in source_error_codes
                    if not _is_repairable_di_error(code)
                ]
                if non_repairable_codes:
                    raise SystemExit(
                        f"Definition {definition.id} has non-repairable errors: "
                        + ", ".join(non_repairable_codes)
                    )
                if source_error_codes:
                    if document.diagram is None:
                        raise SystemExit(
                            f"Definition {definition.id} has no selected BPMN diagram"
                        )
                    selection = document.normative_projection_selection
                    if selection is None:
                        raise SystemExit(
                            f"Definition {definition.id} has no normative projection selection"
                        )
                    repaired_native = _repair_import_layout(document)
                    repaired_canonical = serialize_bpmn_document(
                        repaired_native,
                        layout_document(repaired_native),
                    )
                    repaired_authority = parse_bpmn_normative_document(
                        _replace_selected_diagram(
                            definition.canonical_xml,
                            repaired_canonical.xml,
                            diagram_xml_id=document.diagram.diagram_element_id,
                        ),
                        import_catalog=normative_import_catalog(
                            document.normative_document
                        ),
                    )
                    document = project_bpmn_normative_document(
                        repaired_authority,
                        selected_process_occurrence_key=(
                            selection.process_occurrence_key
                        ),
                        selected_diagram_occurrence_key=(
                            selection.diagram_occurrence_key
                        ),
                    ).document

                state = await _load_canvas_state(
                    session,
                    board=board,
                    process_id=root.id,
                    lock=False,
                )
                accepted_findings = set(
                    _accepted_import_finding_identities(definition)
                )
                canonical = serialize_bpmn_document(
                    document,
                    layout_document(document),
                )
                xml_result = validate_bpmn_xml(
                    canonical.xml,
                    import_catalog=normative_import_catalog(
                        document.normative_document
                    ),
                    normative_authority=True,
                )
                remaining_errors = [
                    finding.code
                    for finding in xml_result.report.findings
                    if finding.severity == "error"
                ]
                if remaining_errors:
                    raise SystemExit(
                        f"Definition {definition.id} still has layout errors after repair: "
                        + ", ".join(sorted(set(remaining_errors)))
                    )
                await patch_bpmn_process(
                    session,
                    project_id=PROJECT_ID,
                    user_id=actor.id,
                    command=BpmnProcessPatch(
                        board_id=board.id,
                        process_id=root.id,
                        expected_board_revision=board.revision,
                    ),
                    authoritative_document=document,
                    expected_definition_revision=definition.revision,
                    expected_normative_graph_sha256=expected_normative_graph_sha256,
                    accepted_validation_findings=accepted_findings,
                )
                repaired_definition_ids.append(definition.id)
                await session.flush()

        version = await create_project_version(
            session,
            PROJECT_ID,
            actor,
            label,
            commit=False,
        )
        definitions = list(
            await session.scalars(
                select(BpmnDefinition).where(
                    BpmnDefinition.id.in_(repaired_definition_ids)
                )
            )
        )
        for definition in definitions:
            definition.validated_version_id = version.id
            definition.updated_by_id = actor.id
        record_project_event(
            session,
            project_id=PROJECT_ID,
            actor_id=actor.id,
            event_type="bpmn.canvas.evidence.repaired",
            entity_type="project_version",
            entity_id=version.id,
            data={
                "board_ids": [str(board_id) for board_id in board_ids],
                "definition_ids": [
                    str(definition_id) for definition_id in repaired_definition_ids
                ],
            },
        )
        await next_project_sequence(session, PROJECT_ID)
        await session.commit()
        print(
            f"Reprojected {len(repaired_definition_ids)} definitions; "
            f"saved project version {version.id}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--board-id", action="append", required=True, type=UUID)
    parser.add_argument("--email", default="demo@example.com")
    parser.add_argument(
        "--label",
        default="Repair BPMN canvas validation evidence before layout correction",
    )
    arguments = parser.parse_args()
    asyncio.run(
        repair(arguments.board_id, email=arguments.email, label=arguments.label)
    )


if __name__ == "__main__":
    main()
