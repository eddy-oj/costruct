from __future__ import annotations

"""Governed, transaction-aware BPMN XML preview/commit/export services."""

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import BpmnDefinition, Board, CanvasNode, ProjectVersion, User
from ..project_versions import create_project_version, reconstruct_version_state
from .layout import layout_document
from .normative_codec import (
    parse_bpmn_normative_document,
    safe_bpmn_xml_root,
    translate_bpmn_normative_di,
)
from .schemas import BpmnDiagramSpec, BpmnDomainError, BpmnProcessCreate
from .service import create_bpmn_process_v2
from .standard_import import (
    BpmnProjectionViewBudgetError,
    MODEL_NS,
    normative_projection_views,
    parse_standard_bpmn_document,
)
from .validator import validate_document, validate_projected_canvas_state
from .xml_codec import BpmnXmlCodecError, serialize_bpmn_document
from .xml_validation import validate_bpmn_xml


def _report_codes(report) -> list[str]:
    return sorted({item.code for item in report.findings if item.severity == "error"})


def _unaccepted_report_codes(report, accepted_codes: Sequence[str]) -> list[str]:
    """Return only errors that the selected import policy has not accepted."""

    accepted = set(accepted_codes)
    return sorted(
        {
            item.code
            for item in report.findings
            if item.severity == "error" and item.code not in accepted
        }
    )


BpmnImportErrorPolicy = Literal["strict", "repair_layout", "allow_errors"]
_NON_REPAIRABLE_DI_CODES = {
    "di_collision_analysis_budget_exceeded",
    "di_completeness_analysis_budget_exceeded",
    "di_edge_duplicate",
    "di_edge_reference_missing",
    "di_plane_semantic_kind_invalid",
    "di_shape_duplicate",
    "di_shape_plane_missing",
    "di_shape_reference_missing",
    "di_shape_semantic_kind_invalid",
}
_NON_BYPASSABLE_SOURCE_CODES = {
    "unsafe_xml_declaration",
    "xml_parse_error",
    "xml_too_large",
}
_RENDERABLE_LAYOUT_CODES = {
    "bpmn_route_outside_canvas_root",
    "conversation_link_route_intersects_element",
    "conversation_link_route_invalid",
    "conversation_link_route_not_orthogonal",
    "conversation_link_route_redundant",
    "flow_not_smoothstep",
    "flow_route_crossing",
    "flow_route_intersects_element",
    "flow_route_overlap",
    "flow_waypoint_duplicate",
    "flow_waypoint_redundant",
    "flow_waypoints_missing",
    "flow_waypoints_not_orthogonal",
    "node_overlap",
    "normative_projection_geometry_mismatch",
    "normative_projection_route_mismatch",
}


def _is_repairable_di_error(code: str) -> bool:
    return (code.startswith("di_") or code == "flow_di_missing") and code not in _NON_REPAIRABLE_DI_CODES


def _is_renderable_layout_error(code: str) -> bool:
    return _is_repairable_di_error(code) or code in _RENDERABLE_LAYOUT_CODES


def _accept_report_findings(report, accepted_codes: Sequence[str]) -> list[str]:
    """Treat post-parse validation findings as advisory during ingestion.

    Once the hardened source boundary has accepted a BPMN definitions graph,
    semantic, conformance, layout, and round-trip reports describe projection
    fidelity; they are not reasons to discard an otherwise usable diagram.
    """

    return sorted({*accepted_codes, *_report_codes(report)})


def _repair_import_layout(document):
    """Build a clean native DI projection while retaining supported BPMN semantics and XML IDs."""

    native = document.model_copy(update={
        "diagram": None,
        "normative_document": None,
        "normative_projection_selection": None,
        "normative_projection_bindings": [],
    }, deep=True)
    return serialize_bpmn_document(native, layout_document(native)).document


def preview_bpmn_xml_import(
    xml: str | bytes,
    *,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    selected_process_xml_id: str | None = None,
    selected_diagram_xml_id: str | None = None,
    selected_view_token: str | None = None,
    error_policy: BpmnImportErrorPolicy = "strict",
) -> dict[str, Any]:
    """Validate and map an uploaded BPMN document without writes."""

    if error_policy not in {"strict", "repair_layout", "allow_errors"}:
        raise ValueError("error_policy must be strict, repair_layout, or allow_errors")

    source_result = validate_bpmn_xml(
        xml,
        import_catalog=import_catalog,
        normative_authority=True,
    )
    source_error_codes = _report_codes(source_result.report)
    repairable_error_codes = sorted(code for code in source_error_codes if _is_repairable_di_error(code))
    if error_policy == "strict":
        blocker_codes = list(source_error_codes)
    elif error_policy == "repair_layout":
        blocker_codes = sorted(set(source_error_codes) - set(repairable_error_codes))
    else:
        blocker_codes = sorted(set(source_error_codes) & _NON_BYPASSABLE_SOURCE_CODES)
    candidate_accepted_codes = sorted(set(source_error_codes) - set(blocker_codes))
    semantic_report = None
    projected_canvas_report = None
    canonical_result = None
    document = None
    projection_views = ()
    projection_selection = None
    parse_error: str | None = None
    if not blocker_codes:
        try:
            document = parse_standard_bpmn_document(
                xml,
                import_catalog=import_catalog,
                selected_process_xml_id=selected_process_xml_id,
                selected_diagram_xml_id=selected_diagram_xml_id,
                selected_view_token=selected_view_token,
                allow_schema_errors=error_policy == "allow_errors",
            )
            if document.normative_document is not None:
                projection_views = normative_projection_views(
                    document.normative_document,
                )
                projection_selection = document.normative_projection_selection
            if candidate_accepted_codes and error_policy == "repair_layout":
                document = _repair_import_layout(document)
            semantic_report = validate_document(document)
            if error_policy == "allow_errors":
                candidate_accepted_codes = _accept_report_findings(
                    semantic_report,
                    candidate_accepted_codes,
                )
            blocker_codes.extend(
                _unaccepted_report_codes(semantic_report, candidate_accepted_codes)
            )
            if not blocker_codes:
                projected_canvas_report = validate_projected_canvas_state(document)
                if error_policy == "allow_errors":
                    candidate_accepted_codes = _accept_report_findings(
                        projected_canvas_report,
                        candidate_accepted_codes,
                    )
                blocker_codes.extend(
                    _unaccepted_report_codes(
                        projected_canvas_report,
                        candidate_accepted_codes,
                    )
                )
            if not blocker_codes:
                canonical = serialize_bpmn_document(document, layout_document(document))
                canonical_result = validate_bpmn_xml(
                    canonical.xml,
                    import_catalog=import_catalog,
                    normative_authority=True,
                )
                if error_policy == "allow_errors":
                    candidate_accepted_codes = _accept_report_findings(
                        canonical_result.report,
                        candidate_accepted_codes,
                    )
                blocker_codes.extend(
                    _unaccepted_report_codes(
                        canonical_result.report,
                        candidate_accepted_codes,
                    )
                )
        except (BpmnXmlCodecError, ValueError) as error:
            parse_error = str(error)
            blocker_codes.append(
                error.code
                if isinstance(error, BpmnProjectionViewBudgetError)
                else "bpmn_import_not_lossless"
            )
            # View discovery is graph-authoritative and remains useful even
            # when every candidate is currently outside the native/canvas
            # projection profile. The source already passed the hardened XML,
            # XSD, and reference boundary above, so this error-path parse does
            # not expose a legacy parser to untrusted bytes.
            if isinstance(error, BpmnProjectionViewBudgetError):
                projection_views = error.available_views
            else:
                try:
                    graph = parse_bpmn_normative_document(
                        xml,
                        import_catalog=import_catalog,
                    )
                    projection_views = normative_projection_views(graph)
                except BpmnProjectionViewBudgetError as budget_error:
                    projection_views = budget_error.available_views
                    blocker_codes.append(budget_error.code)
                except ValueError:
                    projection_views = ()

    process_count = 0
    if source_result.parsed_element_count:
        try:
            root = safe_bpmn_xml_root(xml)
            process_count = len(root.findall(f"{{{MODEL_NS}}}process"))
        except ValueError:
            # The source validation report already contains the stable
            # security/parse finding; never fall back to an unsafe parser.
            pass

    blocker_codes = sorted(set(blocker_codes))
    semantic_document = None
    diagram = None
    suggested_name = "Imported BPMN process"
    canonical_xml = None
    semantic_sha256 = None
    diagram_sha256 = None
    normative_authority = None
    available_views: list[dict[str, object]] = []
    selected_view: dict[str, object] | None = None
    if document is not None:
        suggested_name = document.process.name
        diagram = document.diagram.model_dump(mode="json") if document.diagram else None
    for view in projection_views:
        payload: dict[str, object] = {
            "process_xml_id": view.process_xml_id,
            "diagram_xml_id": view.diagram_xml_id,
            "plane_xml_id": view.plane_xml_id,
            "collaboration_xml_id": view.collaboration_xml_id,
            "primary_participant_xml_id": view.primary_participant_xml_id,
            "process_name": view.process_name,
            "diagram_name": view.diagram_name,
            "collaboration_name": view.collaboration_name,
            "primary_participant_name": view.primary_participant_name,
            "projection_scope": view.projection_scope,
            "participating_process_xml_ids": list(view.participating_process_xml_ids),
            "participant_xml_ids": list(view.participant_xml_ids),
            "fidelity": view.fidelity,
            "view_token": view.view_token,
        }
        available_views.append(payload)
        selection = projection_selection
        if (
            selection is not None
            and selection.process_occurrence_key
            == view.process_occurrence_key
            and selection.diagram_occurrence_key
            == view.diagram_occurrence_key
            and selection.collaboration_occurrence_key
            == view.collaboration_occurrence_key
            and selection.primary_participant_occurrence_key
            == view.primary_participant_occurrence_key
        ):
            selected_view = payload
    supported_for_commit = document is not None and not blocker_codes
    accepted_error_codes = candidate_accepted_codes if supported_for_commit else []
    if supported_for_commit:
        canonical = serialize_bpmn_document(document, layout_document(document))
        semantic_document = canonical.semantic_document.model_dump(mode="json")
        normative_payload = semantic_document.pop("normative_document", None)
        if isinstance(normative_payload, dict):
            normative_authority = {
                "format": normative_payload.get("format"),
                "occurrence_count": len(normative_payload.get("occurrences") or []),
                "semantic_sha256": canonical.semantic_sha256,
                "diagram_sha256": canonical.diagram_sha256,
            }
        canonical_xml = canonical.xml
        semantic_sha256 = canonical.semantic_sha256
        diagram_sha256 = canonical.diagram_sha256

    return {
        "valid": source_result.report.valid,
        "ingestible": supported_for_commit,
        "supported_for_commit": supported_for_commit,
        "error_policy": error_policy,
        "source_error_codes": source_error_codes,
        "repairable_error_codes": repairable_error_codes,
        "accepted_error_codes": accepted_error_codes,
        "layout_repaired": bool(accepted_error_codes and error_policy == "repair_layout"),
        "validation_report": {
            "source_xml": source_result.report.model_dump(mode="json"),
            "semantic": semantic_report.model_dump(mode="json") if semantic_report else None,
            "projected_canvas": (
                projected_canvas_report.model_dump(mode="json")
                if projected_canvas_report else None
            ),
            "canonical_xml": canonical_result.report.model_dump(mode="json") if canonical_result else None,
            "xsd_validation": {
                "performed": source_result.xsd_validation_performed,
                "validator": source_result.xsd_validator,
                "normative_schema_url": source_result.normative_schema_url,
            },
            "parse_error": parse_error,
        },
        "semantic_document": semantic_document,
        "diagram": diagram,
        "canonical_xml": canonical_xml,
        "semantic_sha256": semantic_sha256,
        "diagram_sha256": diagram_sha256,
        "normative_authority": normative_authority,
        "available_views": available_views,
        "selected_view": selected_view,
        "projection_fidelity": (
            "approximated" if supported_for_commit and error_policy == "repair_layout"
            else selected_view.get("fidelity") if selected_view is not None
            else None
        ),
        "process_count": process_count,
        "suggested_name": suggested_name,
        "blocker_codes": sorted(set(blocker_codes)),
    }


def _translated_diagram(
    diagram: BpmnDiagramSpec | None,
    *,
    process_key: str,
    anchor: Mapping[str, object] | None,
) -> tuple[BpmnDiagramSpec | None, int]:
    if not anchor:
        return diagram, 0
    if diagram is None:
        raise BpmnDomainError(
            "bpmn_import_di_missing",
            "Click placement requires a complete BPMN DI diagram",
        )
    x = anchor.get("x")
    y = anchor.get("y")
    layer_index = anchor.get("layer_index", 0)
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        raise BpmnDomainError("bpmn_import_anchor_invalid", "anchor.x must be a finite number")
    if not isinstance(y, (int, float)) or isinstance(y, bool):
        raise BpmnDomainError("bpmn_import_anchor_invalid", "anchor.y must be a finite number")
    if not isinstance(layer_index, int) or isinstance(layer_index, bool) or not -1_000 <= layer_index <= 1_000:
        raise BpmnDomainError("bpmn_import_anchor_invalid", "anchor.layer_index must be an integer from -1000 to 1000")
    root = next(
        (
            item for item in diagram.shapes
            if item.shape_kind == "canvas_root" and item.key == process_key
        ),
        None,
    )
    if root is None:
        raise BpmnDomainError("bpmn_import_di_missing", "BPMN DI has no canvas-root geometry")
    dx = float(x) - root.x
    dy = float(y) - root.y
    translated = diagram.model_copy(
        update={
            "shapes": [
                item.model_copy(update={"x": item.x + dx, "y": item.y + dy})
                for item in diagram.shapes
            ],
            "edges": [
                item.model_copy(update={
                    "source_point": (
                        item.source_point.model_copy(update={
                            "x": item.source_point.x + dx,
                            "y": item.source_point.y + dy,
                        })
                        if item.source_point is not None else None
                    ),
                    "target_point": (
                        item.target_point.model_copy(update={
                            "x": item.target_point.x + dx,
                            "y": item.target_point.y + dy,
                        })
                        if item.target_point is not None else None
                    ),
                    "waypoints": [
                        point.model_copy(update={"x": point.x + dx, "y": point.y + dy})
                        for point in item.waypoints
                    ],
                })
                for item in diagram.edges
            ],
        },
        deep=True,
    )
    return translated, layer_index


async def commit_bpmn_xml_import(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    command: Mapping[str, object],
    create_version: bool = True,
    prepare_drafts: bool = True,
) -> dict[str, Any]:
    """Atomically import canonical canvas+definition into an existing/new board.

    The service flushes only.  The owning API/change-set transaction decides
    whether to commit or roll back.
    """

    xml = command.get("xml")
    if not isinstance(xml, (str, bytes)):
        raise BpmnDomainError("bpmn_import_xml_missing", "The import command requires xml")
    import_catalog = command.get("imports")
    if import_catalog is not None and (
        not isinstance(import_catalog, list)
        or not all(isinstance(item, dict) for item in import_catalog)
    ):
        raise BpmnDomainError("bpmn_import_catalog_invalid", "imports must be a list of offline import documents")
    selection = command.get("selection")
    if selection is not None and not isinstance(selection, Mapping):
        raise BpmnDomainError(
            "bpmn_import_selection_invalid",
            "selection must be an object containing Process/Diagram XML IDs",
        )
    selected_process_xml_id = (
        selection.get("process_xml_id") if isinstance(selection, Mapping) else None
    )
    selected_diagram_xml_id = (
        selection.get("diagram_xml_id") if isinstance(selection, Mapping) else None
    )
    selected_view_token = (
        selection.get("view_token") if isinstance(selection, Mapping) else None
    )
    if selected_process_xml_id is not None and not isinstance(selected_process_xml_id, str):
        raise BpmnDomainError("bpmn_import_selection_invalid", "process_xml_id must be a string")
    if selected_diagram_xml_id is not None and not isinstance(selected_diagram_xml_id, str):
        raise BpmnDomainError("bpmn_import_selection_invalid", "diagram_xml_id must be a string")
    if selected_view_token is not None and not isinstance(selected_view_token, str):
        raise BpmnDomainError("bpmn_import_selection_invalid", "view_token must be a string")
    error_policy = command.get("error_policy", "allow_errors")
    if error_policy not in {"strict", "repair_layout", "allow_errors"}:
        raise BpmnDomainError("bpmn_import_error_policy_invalid", "error_policy must be strict, repair_layout, or allow_errors")
    preview = preview_bpmn_xml_import(
        xml,
        import_catalog=import_catalog,  # type: ignore[arg-type]
        selected_process_xml_id=selected_process_xml_id,
        selected_diagram_xml_id=selected_diagram_xml_id,
        selected_view_token=selected_view_token,
        error_policy=error_policy,
    )
    if not preview["supported_for_commit"]:
        raise BpmnDomainError(
            "bpmn_import_validation_failed",
            "; ".join(preview["blocker_codes"]) or "The BPMN import is not lossless",
        )
    destination = command.get("destination")
    target = command.get("target")
    if not isinstance(destination, Mapping) or not isinstance(target, Mapping):
        raise BpmnDomainError("bpmn_import_destination_invalid", "destination and target objects are required")
    target_kind = target.get("kind")
    if target_kind != "new_process":
        raise BpmnDomainError(
            "bpmn_import_replace_not_supported",
            "replace_process remains fail-closed until identity-preserving whole-process replacement is implemented",
        )

    document = parse_standard_bpmn_document(
        xml,
        import_catalog=import_catalog,  # type: ignore[arg-type]
        selected_process_xml_id=selected_process_xml_id,
        selected_diagram_xml_id=selected_diagram_xml_id,
        selected_view_token=selected_view_token,
        allow_schema_errors=error_policy == "allow_errors",
    )
    if preview["accepted_error_codes"] and error_policy == "repair_layout":
        document = _repair_import_layout(document)
    translated, layer_index = _translated_diagram(
        document.diagram,
        process_key=document.process.key,
        anchor=destination.get("anchor") if isinstance(destination.get("anchor"), Mapping) else None,
    )
    normative = document.normative_document
    translated_process = document.process
    translated_root = next(
        (
            item for item in (translated.shapes if translated is not None else [])
            if item.shape_kind == "canvas_root" and item.key == document.process.key
        ),
        None,
    )
    if translated_root is not None:
        translated_process = document.process.model_copy(update={
            "x": translated_root.x,
            "y": translated_root.y,
            "minimum_width": translated_root.width,
            "minimum_height": translated_root.height,
        })
    if normative is not None and document.diagram is not None and translated is not None:
        source_root = next(
            item for item in document.diagram.shapes
            if item.shape_kind == "canvas_root" and item.key == document.process.key
        )
        translated_root = next(
            item for item in translated.shapes
            if item.shape_kind == "canvas_root" and item.key == document.process.key
        )
        dx = translated_root.x - source_root.x
        dy = translated_root.y - source_root.y
        # A no-anchor/no-op import must retain exact source numeric lexicals
        # (for example ``820.0`` rather than canonicalizing it to ``820``).
        # Translate only when placement actually changes coordinates.
        if dx != 0.0 or dy != 0.0:
            normative = translate_bpmn_normative_di(
                normative,
                dx=dx,
                dy=dy,
                diagram_occurrence_key=(
                    document.normative_projection_selection.diagram_occurrence_key
                    if document.normative_projection_selection is not None
                    else None
                ),
            )
    document = document.model_copy(
        update={
            "process": translated_process,
            "diagram": translated,
            "normative_document": normative,
        },
        deep=True,
    )
    kind = destination.get("kind")
    board_created = False
    async with session.begin_nested():
        if kind == "new_board":
            name = destination.get("name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200:
                raise BpmnDomainError("bpmn_import_board_name_invalid", "new_board requires a 1-200 character name")
            board = Board(project_id=project_id, name=name.strip(), camera={}, layers=[])
            session.add(board)
            await session.flush()
            expected_revision = 0
            board_created = True
        elif kind in {"current_board", "existing_board"}:
            try:
                board_id = UUID(str(destination.get("board_id")))
            except (TypeError, ValueError) as error:
                raise BpmnDomainError("bpmn_import_board_invalid", "destination.board_id must be a UUID") from error
            expected_revision = destination.get("expected_board_revision")
            if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
                raise BpmnDomainError(
                    "bpmn_import_board_revision_invalid",
                    "Existing-board import requires expected_board_revision",
                )
            board = await session.get(Board, board_id)
            if not board or board.project_id != project_id or board.deleted_at is not None:
                raise BpmnDomainError("board_not_found", "The BPMN destination board was not found")
        else:
            raise BpmnDomainError("bpmn_import_destination_invalid", f"Unsupported destination kind: {kind!r}")

        result = await create_bpmn_process_v2(
            session,
            project_id=project_id,
            user_id=user_id,
            command=BpmnProcessCreate(
                board_id=board.id,
                expected_board_revision=expected_revision,
                document=document,
            ),
            accepted_validation_codes=(
                {*preview["accepted_error_codes"], *_RENDERABLE_LAYOUT_CODES}
                if error_policy == "allow_errors"
                else ()
            ),
        )
        if layer_index:
            imported_nodes = list(await session.scalars(select(CanvasNode).where(
                CanvasNode.id.in_(result.created_node_ids),
            )))
            for node in imported_nodes:
                node.layer_index = layer_index
            await session.flush()
        definition = await session.get(BpmnDefinition, result.definition_id)
        if definition is None:  # pragma: no cover - create invariant
            raise BpmnDomainError("bpmn_definition_missing", "Canonical definition was not persisted")
        actor = await session.get(User, user_id)
        if actor is None:  # pragma: no cover - create already enforces actor
            raise BpmnDomainError("actor_inactive", "The BPMN import actor is unavailable")
        definition.validation_report = {
            **(definition.validation_report or {}),
            "source_import": {
                "error_policy": error_policy,
                "source_valid": preview["valid"],
                "layout_repaired": preview["layout_repaired"],
                "accepted_error_codes": preview["accepted_error_codes"],
                "source_error_codes": preview["source_error_codes"],
                "source_xml": preview["validation_report"]["source_xml"],
            },
        }
        version = None
        if create_version:
            version = await create_project_version(
                session,
                project_id,
                actor,
                f"Import BPMN: {result.document.process.name}"[:500],
                commit=False,
            )
            definition.validated_version_id = version.id
        await session.flush()
        if prepare_drafts and version is not None:
            from .draft_service import seed_verified_draft_base
            await seed_verified_draft_base(session, definition=definition,
                board_id=result.board_id, process_id=result.process_id)
        process_shape = next(
            item for item in (result.document.diagram.shapes if result.document.diagram else [])
            if item.shape_kind == "canvas_root" and item.key == result.document.process.key
        )

    report = definition.validation_report or {}
    return {
        "operation": "import",
        "project_id": str(project_id),
        "board_id": str(result.board_id),
        "board_revision": result.board_revision,
        "board_created": board_created,
        "process_id": str(result.process_id),
        "definition_id": str(result.definition_id),
        "definition_revision": result.definition_revision,
        "semantic_sha256": result.semantic_sha256,
        "diagram_sha256": (report.get("di_validation") or {}).get("sha256"),
        "validation_report": report,
        "current_version_id": str(version.id) if version is not None else None,
        "selected_view": preview.get("selected_view"),
        "error_policy": error_policy,
        "accepted_error_codes": preview["accepted_error_codes"],
        "layout_repaired": preview["layout_repaired"],
        "click_target": {
            "board_id": str(result.board_id),
            "process_id": str(result.process_id),
            "x": process_shape.x,
            "y": process_shape.y,
        },
    }


def _export_filename(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-._")
    return f"{(clean or 'process')[:120]}-bpmn-2.0.2.bpmn"


async def export_bpmn_definition_xml(
    session: AsyncSession,
    *,
    project_id: UUID,
    definition_id: UUID,
    version_id: UUID | None = None,
) -> dict[str, Any]:
    """Return canonical XML and safe HTTP metadata for the current definition."""

    if version_id is None:
        from .draft_journal import ensure_no_pending_draft_edits
        await ensure_no_pending_draft_edits(session, project_id=project_id, definition_id=definition_id)

    if version_id is not None:
        version = await session.scalar(select(ProjectVersion).where(
            ProjectVersion.id == version_id,
            ProjectVersion.project_id == project_id,
        ))
        if version is None:
            raise BpmnDomainError("bpmn_export_version_not_found", "The requested project version was not found")
        state = await reconstruct_version_state(session, version)
        stored = (state.get("sections", {}).get("bpmn_definitions", {}) or {}).get(str(definition_id))
        if not isinstance(stored, dict):
            raise BpmnDomainError(
                "bpmn_definition_not_in_version",
                "The requested BPMN definition does not exist in that immutable project version",
            )
        canonical_xml = str(stored.get("canonical_xml") or "")
        semantic_document = stored.get("semantic_document") or {}
        report = stored.get("validation_report") or {}
        definition_revision = int(stored.get("revision") or 0)
        validated_version_id = str(version.id)
    else:
        definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.id == definition_id,
            BpmnDefinition.project_id == project_id,
        ))
        if definition is None:
            raise BpmnDomainError("bpmn_definition_not_found", "The BPMN definition was not found")
        canonical_xml = definition.canonical_xml
        semantic_document = definition.semantic_document or {}
        report = definition.validation_report or {}
        definition_revision = definition.revision
        validated_version_id = str(definition.validated_version_id) if definition.validated_version_id else None
    try:
        process_name = str(semantic_document["process"]["name"])
    except (KeyError, TypeError):
        process_name = "process"
    semantic_sha = str(report.get("semantic_sha256") or "")
    diagram_sha = str((report.get("di_validation") or {}).get("sha256") or "")
    return {
        "xml": canonical_xml,
        "content_type": "application/xml; charset=utf-8",
        "content_disposition": f'attachment; filename="{_export_filename(process_name)}"',
        "etag": f'"{semantic_sha}.{diagram_sha}"',
        "definition_id": str(definition_id),
        "definition_revision": definition_revision,
        "validated_version_id": validated_version_id,
        "semantic_sha256": semantic_sha,
        "diagram_sha256": diagram_sha,
    }
