"""Read one exact managed BPMN source from an immutable project version."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select

from .bpmn.io_service import preview_bpmn_xml_import
from .database import SessionLocal
from .mcp_bpmn import MCP_BPMN_MARKER_KEY, bounded_bpmn_preview
from .models import ProjectVersion
from .project_versions import filter_version_state_for_user, reconstruct_version_state

MAX_SOURCE_BYTES = 2_000_000
MAX_EXPORT_BYTES = 8_000_000


def _digest(value: Any) -> str:
    data = (
        value
        if isinstance(value, bytes)
        else json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    )
    return "sha256:" + hashlib.sha256(data).hexdigest()


def version_process_source(
    version, state, board_id: UUID, definition_id: UUID
) -> dict[str, Any]:
    """Use only retained version content, never a current working-board fallback."""
    sections = state.get("sections", {})
    board = sections.get("boards", {}).get(str(board_id))
    definition = sections.get("bpmn_definitions", {}).get(str(definition_id))
    if not isinstance(board, dict) or not isinstance(definition, dict):
        raise ValueError(
            "The board or process is unavailable in this exact project version."
        )
    model_id = str(definition.get("process_model_object_id"))
    model = sections.get("model_objects", {}).get(model_id)
    if not isinstance(model, dict):
        raise ValueError(
            "The process object is unavailable in this exact project version."
        )
    metadata = model.get("metadata_values") or {}
    if not isinstance(metadata, dict):
        raise ValueError("The retained process metadata is malformed.")
    managed = MCP_BPMN_MARKER_KEY in metadata
    marker = metadata.get(MCP_BPMN_MARKER_KEY, {})
    if not isinstance(marker, dict):
        raise ValueError("The retained managed process marker is malformed.")
    placements = [
        row
        for row in sections.get("canvas_nodes", {}).values()
        if str(row.get("board_id")) == str(board_id)
        and str(row.get("model_object_id")) == model_id
        and row.get("node_type") == "bpmnContainer"
    ]
    if (
        (managed and (marker.get("boardId") != str(board_id)
                      or marker.get("definitionId") != str(definition_id)))
        or not placements
        or str(board.get("project_id")) != str(version.project_id)
        or str(definition.get("project_id")) != str(version.project_id)
    ):
        raise ValueError(
            "The saved process does not belong to the selected project and board."
        )
    xml = definition.get("canonical_xml")
    semantic = definition.get("semantic_document")
    if (
        not isinstance(xml, str)
        or not 0 < len(xml.encode()) <= MAX_SOURCE_BYTES
        or not isinstance(semantic, dict)
        or not isinstance(definition.get("revision"), int)
        or definition["revision"] < 1
        or not isinstance(definition.get("validation_report"), dict)
    ):
        raise ValueError("The retained process has no supported validated source.")
    process_key = marker.get("processXmlId")
    diagram_key = marker.get("diagramXmlId")
    if not managed:
        # Native browser-authored definitions share the same immutable version
        # chain. Their authority is the retained definition/model/placement join,
        # not an MCP import marker which those definitions never owned.
        process = semantic.get("process")
        if (not isinstance(process, dict)
                or str(model.get("project_id")) != str(version.project_id)
                or str(model.get("id")) != model_id
                or model.get("object_type") != "bpmnContainer"
                or metadata.get("bpmn_semantic_key") != process.get("key")):
            raise ValueError("The native process has no exact retained semantic ownership.")
        process_key = process.get("process_element_id") or process.get("key")
        if not isinstance(process_key, str) or not process_key:
            raise ValueError("The native source has no exact process selection.")
        report = definition["validation_report"]
        for section, flag in (("post_validation", "valid"), ("xml_validation", "valid"),
                              ("semantic_round_trip", "passed"), ("di_validation", "passed"),
                              ("xsd_validation", "performed")):
            check = report.get(section)
            if not isinstance(check, dict) or check.get(flag) is not True:
                raise ValueError("The native source has no complete saved validation evidence.")
    preview = preview_bpmn_xml_import(
        xml,
        selected_process_xml_id=process_key,
        selected_diagram_xml_id=diagram_key,
    )
    summary = bounded_bpmn_preview(
        preview,
        source_bytes=len(xml.encode()),
        source_sha256=hashlib.sha256(xml.encode()).hexdigest(),
    )
    if not summary["supported"]:
        codes = ", ".join(
            str(row.get("code", "invalid")) for row in summary.get("blockers", [])
        )[:500]
        raise ValueError(
            "The retained BPMN source does not pass current validation: " + codes
        )
    if not managed:
        # Preview selects a diagram only when the exact process has an unambiguous
        # matching retained view. It never selects the first diagram as a fallback.
        selected = summary.get("selectedView") or {}
        diagram_key = selected.get("diagramXmlId")
    if not process_key or not diagram_key:
        raise ValueError(
            "The immutable source has no exact process and diagram selection."
        )
    # Managed import markers retain the incoming source identity. Successor
    # publication preserves the board placement, so its canonical DI can differ
    # from the imported DI. Verify against the report retained with this exact
    # definition, never against a working-board report or freshly invented pin.
    report = definition["validation_report"]
    saved_semantic = report.get("semantic_sha256", marker.get("semanticSha256"))
    saved_di = report.get("di_validation", {})
    if not isinstance(saved_di, dict):
        raise ValueError("The retained diagram validation report is malformed.")
    saved_diagram = saved_di.get("sha256", marker.get("diagramSha256"))
    if summary.get("semanticSha256") != saved_semantic:
        raise ValueError(
            "The immutable BPMN source differs from its saved semantic identity."
        )
    if summary.get("diagramSha256") != saved_diagram:
        raise ValueError(
            "The immutable BPMN source differs from its saved diagram identity."
        )
    result = {
        "schema_version": "costruct-process-source/1.0.0",
        "project_id": str(version.project_id),
        "project_version_id": str(version.id),
        "project_version_sequence": version.sequence,
        "release_status": version.release_status,
        "board_id": str(board_id),
        "board_revision": board["revision"],
        "definition_id": str(definition_id),
        "definition_revision": definition["revision"],
        "process_model_object_id": model_id,
        "bpmn_process_key": process_key,
        "source_digest": _digest(xml.encode()),
        "semantic_digest": "sha256:" + summary["semanticSha256"],
        "diagram_digest": "sha256:" + summary["diagramSha256"],
        "semantic_document_digest": _digest(semantic),
        "saved_validation_report_digest": _digest(definition["validation_report"]),
        "source_revalidated": True,
        "canonical_xml": xml,
        "semantic_document": semantic,
    }
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_EXPORT_BYTES:
        raise ValueError("The retained process exceeds the supported export size.")
    return {**result, "content_digest": _digest(result)}


async def read_project_version_bpmn(
    project_id: UUID,
    user_id: UUID,
    project_version_id: str,
    board_id: str,
    definition_id: str,
) -> dict[str, Any]:
    version_id, board, definition = (
        UUID(project_version_id),
        UUID(board_id),
        UUID(definition_id),
    )
    async with SessionLocal() as session:
        version = await session.scalar(
            select(ProjectVersion).where(
                ProjectVersion.id == version_id,
                ProjectVersion.project_id == project_id,
            )
        )
        if version is None:
            raise ValueError(
                "The exact project version is unavailable in this project."
            )
        state = await reconstruct_version_state(session, version)
        visible, _protected = await filter_version_state_for_user(
            session, project_id, user_id, state
        )
        return await asyncio.to_thread(
            version_process_source, version, visible, board, definition
        )
