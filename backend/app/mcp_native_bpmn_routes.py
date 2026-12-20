"""Bounded native route editing with explicit validation and immutable readback."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from lxml import etree
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .bpmn.draft_journal import _draft_writer_access, ensure_no_pending_draft_edits
from .bpmn.draft_service import (
    materialize_draft_base,
    prepare_draft_base,
    save_draft_operations,
)
from .bpmn.draft_write_retry import _begin_sqlite_write, draft_writer_queue
from .bpmn.normative_authoring_contract import BpmnPublicSetDiEdgeRouteV1
from .bpmn.normative_authoring_service import _definition_projections, _load_authority_state
from .bpmn.normative_codec import normative_import_catalog
from .bpmn.xml_validation import validate_bpmn_xml
from .mcp_bpmn import MCP_BPMN_MARKER_KEY
from .mcp_content import write_mcp_mutation
from .mcp_process_sources import version_process_source
from .models import BpmnDefinition, ModelObject, ProjectVersion
from .project_versions import filter_version_state_for_user, reconstruct_version_state

_BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"


class NativeBpmnRouteEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    board_id: UUID
    definition_id: UUID
    expected_board_revision: int = Field(ge=0, strict=True)
    expected_definition_revision: int = Field(ge=1, strict=True)
    expected_source_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    route: BpmnPublicSetDiEdgeRouteV1


def _preserved_xml_identity(xml: str) -> tuple[Any, tuple[str, ...]]:
    """Compare every business element, extension and ID, ignoring only BPMN DI.

    Namespace prefixes and indentation are serializer details. Expanded names,
    attribute values, meaningful text, child order and all IDs remain exact.
    """
    root = etree.fromstring(
        xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True)
    )

    def business_tree(element):
        if not isinstance(element.tag, str):
            return None
        if element.tag == f"{{{_BPMNDI}}}BPMNDiagram":
            return None
        return (
            element.tag,
            tuple(sorted(element.attrib.items())),
            element.text if element.text and element.text.strip() else None,
            tuple(
                (child_tree, child.tail if child.tail and child.tail.strip() else None)
                for child in element
                if (child_tree := business_tree(child)) is not None
            ),
        )

    identities = tuple(sorted(element.attrib["id"] for element in root.iter()
                              if "id" in element.attrib))
    return business_tree(root), identities


def _checked_route_layout(xml, normative, edge_xml_id):
    """A warning-level crossing is still an unresolved route repair.

    Native canvas authoring deliberately permits advisory layout findings.
    This narrowly scoped operation promises a corrected connector, so its
    affected DI findings must be absent regardless of their severity.
    """
    root = etree.fromstring(xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True))
    selected = [edge for edge in root.iter(f"{{{_BPMNDI}}}BPMNEdge")
                if edge.get("id") == edge_xml_id]
    if len(selected) != 1 or not selected[0].get("bpmnElement"):
        raise ValueError("The edited connector has no exact XML diagram identity")
    refs = {"xml:" + edge_xml_id,
            "xml:" + selected[0].get("bpmnElement").split(":")[-1]}
    checked = validate_bpmn_xml(xml, import_catalog=normative_import_catalog(normative),
                                normative_authority=True)
    findings = checked.report.findings
    if any(f.code.startswith("di_") and (
            f.code.endswith("_truncated") or "budget_exceeded" in f.code)
           for f in findings):
        raise ValueError("Complete connector geometry analysis is unavailable")
    affected = [f for f in findings if f.code.startswith("di_")
                and refs.intersection(f.element_refs)]
    if affected:
        raise ValueError("The edited connector still has diagram findings: "
                         + ", ".join(sorted({f.code for f in affected})))
    return {
        "edited_edge_xml_id": edge_xml_id,
        "fresh_xml_checked": True,
        "affected_di_finding_count": 0,
        "unrelated_di_finding_count": sum(f.code.startswith("di_") for f in findings),
        "report_digest": "sha256:" + hashlib.sha256(json.dumps(
            checked.report.model_dump(mode="json"), sort_keys=True,
            separators=(",", ":"), ensure_ascii=False).encode()).hexdigest(),
    }


async def set_native_bpmn_edge_route(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    edit = NativeBpmnRouteEdit.model_validate(payload)
    scope = dict(project_id=project_id, definition_id=edit.definition_id,
                 board_id=edit.board_id)

    @asynccontextmanager
    async def access_boundary(session):
        async with draft_writer_queue(session):
            # Establish the outer SQLite transaction before native savepoints.
            # Do not retry only a nested callback after claiming MCP idempotency.
            await _begin_sqlite_write(session)
            await _draft_writer_access(session, SimpleNamespace(**scope), user_id)
            yield

    async def mutation(session):
        definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.id == edit.definition_id,
            BpmnDefinition.project_id == project_id,
        ).with_for_update().execution_options(populate_existing=True))
        if definition is None:
            raise ValueError("The native process is unavailable in this project")
        model = await session.get(ModelObject, definition.process_model_object_id)
        if model is None or MCP_BPMN_MARKER_KEY in (model.metadata_values or {}):
            raise ValueError("Use the managed process successor operation for this source")
        projections = await _definition_projections(
            session, project_id=project_id, definition=definition, lock=True
        )
        if len(projections) != 1 or projections[0].board_id != edit.board_id:
            raise ValueError("The native process has no unique placement in this board")
        process_id = projections[0].id
        await ensure_no_pending_draft_edits(session, project_id=project_id,
                                          definition_id=edit.definition_id)
        state = await _load_authority_state(session, **scope,
                                            process_id=process_id, lock=True)
        if (state.board.revision != edit.expected_board_revision
                or definition.revision != edit.expected_definition_revision
                or "sha256:" + hashlib.sha256(definition.canonical_xml.encode()).hexdigest()
                != edit.expected_source_digest):
            raise ValueError("The native process changed; read its current source before editing")
        before_identity = _preserved_xml_identity(definition.canonical_xml)
        before_semantic = state.semantic_sha256
        edge_occurrences = {binding.occurrence_key
                            for binding in state.document.normative_projection_bindings
                            if binding.native_kind == "edge"
                            and binding.native_key == edit.route.semantic_edge_key}
        edge_ids = [item.xml_id for item in state.normative.occurrences
                    if item.key in edge_occurrences and item.xml_id]
        if len(edge_ids) != 1:
            raise ValueError("The edited connector has no exact native diagram binding")
        base = await prepare_draft_base(session, **scope, process_id=process_id,
                                        user_id=user_id)
        saved = await save_draft_operations(
            session, base=base, user_id=user_id,
            client_request_id="mcp-route:" + hashlib.sha256(
                f"{token_id}:{idempotency_key}".encode()).hexdigest(),
            expected_board_revision=edit.expected_board_revision,
            operations=[edit.route],
        )
        validated = await materialize_draft_base(
            session, base=base, user_id=user_id,
            expected_board_revision=saved["board_revision"],
        )
        await session.refresh(definition)
        if (validated.get("validated") is not True
                or validated.get("requires_validation") is not False
                or validated.get("semantic_sha256") != before_semantic
                or _preserved_xml_identity(definition.canonical_xml) != before_identity):
            raise ValueError("The route edit changed process meaning or stable identities")
        route_validation = await asyncio.to_thread(
            _checked_route_layout, definition.canonical_xml, state.normative, edge_ids[0]
        )
        version = await session.get(ProjectVersion, UUID(validated["current_version_id"]))
        if (version is None or version.project_id != project_id
                or definition.validated_version_id != version.id):
            raise ValueError("The route edit has no exact saved validation version")
        retained = await reconstruct_version_state(session, version)
        visible, _protected = await filter_version_state_for_user(
            session, project_id, user_id, retained
        )
        # Strict native proof is required before the transaction can commit.
        # An incomplete DI/XSD/report or hidden source rolls back every row,
        # version, journal entry and idempotency receipt together.
        source = await asyncio.to_thread(version_process_source, version, visible,
                                         edit.board_id, edit.definition_id)
        if (source["definition_revision"] != definition.revision
                or source["source_digest"] != "sha256:" + hashlib.sha256(
                    definition.canonical_xml.encode()).hexdigest()
                or source["semantic_digest"] != "sha256:" + before_semantic):
            raise ValueError("The saved source differs from the validated route edit")
        return {
            "boardId": str(edit.board_id), "boardRevision": source["board_revision"],
            "definitionId": str(edit.definition_id), "processId": str(process_id),
            "projectVersionId": str(version.id),
            "semanticSha256": before_semantic,
            "diagramSha256": source["diagram_digest"].removeprefix("sha256:"),
            "source": {key: value for key, value in source.items()
                       if key not in {"canonical_xml", "semantic_document"}},
            "routeValidation": route_validation,
        }

    return await write_mcp_mutation(
        project_id=project_id, user_id=user_id, token_id=token_id,
        operation="set_native_bpmn_edge_route", idempotency_key=idempotency_key,
        payload=edit.model_dump(mode="json"), mutation=mutation,
        access_boundary=access_boundary,
    )
