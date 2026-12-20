from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.orm import undefer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.bpmn.normative_authoring_contract import (
    BpmnNormativeAuthorityPageV1,
    BpmnNormativeMutationResultV1,
    BpmnNormativeOccurrenceDetailV1,
    BpmnNormativePlacementTemplateV1,
    BpmnPublicTranslateDiAggregateV1,
    MAX_NORMATIVE_PUBLIC_BATCH_BYTES,
)
from app.bpmn.normative_document import BpmnExpandedNameV1
from app.bpmn.normative_operations import (
    normative_authoring_graph_sha256,
    resolve_normative_child_placement,
    resolve_normative_schema_placement,
)
from app.bpmn.normative_public_operations import (
    _shape_anchor_point,
    compile_public_di_aggregate_translation,
)
from app.bpmn.schemas import (
    BpmnDiagramShapeSpec,
    BpmnDomainError,
    BpmnProcessDocument,
)
from app.bpmn.xsd_registry import BPMN_MODEL_NS
from app.database import SessionLocal
from app.models import (
    BpmnDefinition,
    Board,
    CanvasEdge,
    CanvasNode,
    IdempotencyRecord,
    ModelObject,
    Project,
    ProjectAuditEvent,
    ProjectEventSequence,
    ProjectVersion,
    ProjectVersionArtifact,
)
from app.project_versions import (
    reconstruct_version_state,
    serialize_project_state,
)


BASE_XML = f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
 id="Definitions" targetNamespace="urn:costruct:normative-authoring-api">
 <bpmn:process id="Process" name="Normative authoring" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/>
  <bpmn:task id="Activity" name="Do work"/>
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="Flow_1" sourceRef="Start" targetRef="Activity"/>
  <bpmn:sequenceFlow id="Flow_2" sourceRef="Activity" targetRef="End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram">
  <bpmndi:BPMNPlane id="Plane" bpmnElement="Process">
   <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start">
    <dc:Bounds x="100" y="120" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Activity" bpmnElement="Activity">
    <dc:Bounds x="220" y="98" width="100" height="80"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End" bpmnElement="End">
    <dc:Bounds x="400" y="120" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="Edge_1" bpmnElement="Flow_1">
    <di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/>
   </bpmndi:BPMNEdge>
   <bpmndi:BPMNEdge id="Edge_2" bpmnElement="Flow_2">
    <di:waypoint x="320" y="138"/><di:waypoint x="400" y="138"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''

BOUNDARY_LANE_XML = f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 id="BoundaryDefinitions" targetNamespace="urn:costruct:normative-boundary-detach">
 <bpmn:process id="BoundaryProcess" name="Boundary detach" isExecutable="false">
  <bpmn:laneSet id="LaneSet">
   <bpmn:lane id="Operations" name="Operations">
    <bpmn:flowNodeRef>Verify</bpmn:flowNodeRef>
    <bpmn:flowNodeRef>ReceiptError</bpmn:flowNodeRef>
   </bpmn:lane>
  </bpmn:laneSet>
  <bpmn:task id="Verify" name="Verify receipts"/>
  <bpmn:boundaryEvent id="ReceiptError" name="Receipt error" attachedToRef="Verify" cancelActivity="true">
   <bpmn:errorEventDefinition id="ReceiptErrorDefinition"/>
  </bpmn:boundaryEvent>
 </bpmn:process>
 <bpmn:collaboration id="BoundaryCollaboration">
  <bpmn:participant id="BoundaryParticipant" name="Operations" processRef="BoundaryProcess"/>
 </bpmn:collaboration>
 <bpmndi:BPMNDiagram id="BoundaryDiagram">
  <bpmndi:BPMNPlane id="BoundaryPlane" bpmnElement="BoundaryCollaboration">
   <bpmndi:BPMNShape id="Shape_BoundaryParticipant" bpmnElement="BoundaryParticipant" isHorizontal="true">
    <dc:Bounds x="0" y="0" width="600" height="320"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Operations" bpmnElement="Operations">
    <dc:Bounds x="0" y="50" width="600" height="270"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Verify" bpmnElement="Verify">
    <dc:Bounds x="180" y="110" width="120" height="90"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_ReceiptError" bpmnElement="ReceiptError">
    <dc:Bounds x="282" y="137" width="36" height="36"/>
   </bpmndi:BPMNShape>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _expanded(local_name: str) -> dict[str, str]:
    return {"namespace": BPMN_MODEL_NS, "local_name": local_name}


def _scalar_name_operation(occurrence_key: str, lexical: str) -> dict[str, object]:
    return _scalar_attribute_operation(
        occurrence_key,
        local_name="name",
        lexical=lexical,
    )


def _scalar_attribute_operation(
    occurrence_key: str,
    *,
    local_name: str,
    lexical: str,
) -> dict[str, object]:
    return {
        "kind": "set_attribute",
        "occurrence_key": occurrence_key,
        "name": {"namespace": "", "local_name": local_name},
        "lexical": lexical,
        "preferred_prefix": "",
    }


def _insert_operation(
    template: BpmnNormativePlacementTemplateV1,
    *,
    sibling_index: int,
) -> dict[str, object]:
    return {
        "kind": "insert_occurrence",
        "occurrence_key": template.occurrence_key,
        "parent_key": template.parent_occurrence_key,
        "sibling_index": sibling_index,
        "placement_token": template.placement_token,
    }


def _tamper_token(token: str) -> str:
    index = len(token) // 2
    replacement = "A" if token[index] != "A" else "B"
    return f"{token[:index]}{replacement}{token[index + 1:]}"


async def _create_project_board(
    client: AsyncClient,
    auth: dict[str, str],
) -> tuple[dict, dict]:
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Normative authoring API", "description": ""},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Authoring target"},
    )
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


async def _import_definition(
    client: AsyncClient,
    auth: dict[str, str],
    *,
    xml: str = BASE_XML,
) -> tuple[dict, dict, dict]:
    project, board = await _create_project_board(client, auth)
    response = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/commit",
        headers=auth,
        json={
            "xml": xml,
            "destination": {
                "kind": "current_board",
                "board_id": board["id"],
                "expected_board_revision": 0,
            },
            "target": {"kind": "new_process"},
        },
    )
    assert response.status_code == 201, response.text
    return project, board, response.json()


def _definition_path(project: dict, imported: dict) -> str:
    return (
        f"/api/v1/projects/{project['id']}/bpmn/definitions/"
        f"{imported['definition_id']}"
    )


async def _authority_page(
    client: AsyncClient,
    auth: dict[str, str],
    project: dict,
    board: dict,
    imported: dict,
    *,
    limit: int = 256,
    cursor: str | None = None,
) -> tuple[object, BpmnNormativeAuthorityPageV1]:
    params: dict[str, object] = {
        "board_id": board["id"],
        "process_id": imported["process_id"],
        "limit": limit,
    }
    if cursor is not None:
        params["cursor"] = cursor
    response = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params=params,
    )
    assert response.status_code == 200, response.text
    return response, BpmnNormativeAuthorityPageV1.model_validate(response.json())


async def _all_authority_occurrences(
    client: AsyncClient,
    auth: dict[str, str],
    project: dict,
    board: dict,
    imported: dict,
    *,
    limit: int = 3,
) -> tuple[BpmnNormativeAuthorityPageV1, list[object]]:
    pages: list[BpmnNormativeAuthorityPageV1] = []
    cursor: str | None = None
    while True:
        _response, page = await _authority_page(
            client,
            auth,
            project,
            board,
            imported,
            limit=limit,
            cursor=cursor,
        )
        pages.append(page)
        if page.next_cursor is None:
            break
        assert page.next_cursor.startswith("bpmn-authority-cursor-v1.")
        cursor = page.next_cursor
    return pages[0], [item for page in pages for item in page.occurrences]


async def _persisted_document(
    definition_id: str,
) -> tuple[int, BpmnProcessDocument]:
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(definition_id))
        assert definition is not None
        definition_revision = definition.revision
        # Copy an immutable snapshot from the session used for the lookup.
        document = BpmnProcessDocument.model_validate(
            json.loads(json.dumps(definition.semantic_document))
        )
    assert document.normative_document is not None
    return definition_revision, document


def _snapshot_value(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return {"hex": value.hex()}
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): _snapshot_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_snapshot_value(item) for item in value]
    return value


def _snapshot_row(row: Any) -> dict[str, Any]:
    return {
        column.name: _snapshot_value(getattr(row, column.name))
        for column in row.__table__.columns
    }


async def _stored_mutation_state(
    *,
    project_id: str,
    board_id: str,
    definition_id: str,
) -> str:
    """Exact durable-state snapshot used to prove rejected requests are atomic."""

    async with SessionLocal() as session:
        project_uuid = UUID(project_id)
        project = await session.get(Project, project_uuid)
        assert project is not None
        boards = list(await session.scalars(
            select(Board)
            .where(Board.project_id == project_uuid)
            .order_by(Board.id)
        ))
        definitions = list(await session.scalars(
            select(BpmnDefinition)
            .where(BpmnDefinition.project_id == project_uuid)
            .order_by(BpmnDefinition.id)
        ))
        assert any(item.id == UUID(board_id) for item in boards)
        assert any(item.id == UUID(definition_id) for item in definitions)
        board_ids = [item.id for item in boards]
        nodes = list(await session.scalars(
            select(CanvasNode).options(undefer("*"))
            .where(CanvasNode.board_id.in_(board_ids))
            .order_by(CanvasNode.id)
        ))
        edges = list(await session.scalars(
            select(CanvasEdge).options(undefer("*"))
            .where(CanvasEdge.board_id.in_(board_ids))
            .order_by(CanvasEdge.id)
        ))
        model_objects = list(await session.scalars(
            select(ModelObject).options(undefer("*"))
            .where(ModelObject.project_id == project_uuid)
            .order_by(ModelObject.id)
        ))
        versions = list(await session.scalars(
            select(ProjectVersion).options(undefer("*"))
            .where(ProjectVersion.project_id == project_uuid)
            .order_by(ProjectVersion.sequence, ProjectVersion.id)
        ))
        artifacts = list(await session.scalars(
            select(ProjectVersionArtifact).options(undefer("*"))
            .join(
                ProjectVersion,
                ProjectVersion.id == ProjectVersionArtifact.version_id,
            )
            .where(ProjectVersion.project_id == project_uuid)
            .order_by(ProjectVersionArtifact.id)
        ))
        audit_events = list(await session.scalars(
            select(ProjectAuditEvent)
            .where(ProjectAuditEvent.project_id == project_uuid)
            .order_by(ProjectAuditEvent.created_at, ProjectAuditEvent.id)
        ))
        event_sequence = await session.get(
            ProjectEventSequence,
            project_uuid,
        )
        idempotency_records = list(await session.scalars(
            select(IdempotencyRecord).order_by(
                IdempotencyRecord.user_id,
                IdempotencyRecord.request_id,
                IdempotencyRecord.operation_type,
            )
        ))
        payload = {
            "target_board_id": board_id,
            "target_definition_id": definition_id,
            "project": _snapshot_row(project),
            "boards": [_snapshot_row(item) for item in boards],
            "definitions": [_snapshot_row(item) for item in definitions],
            "nodes": [_snapshot_row(item) for item in nodes],
            "edges": [_snapshot_row(item) for item in edges],
            "model_objects": [_snapshot_row(item) for item in model_objects],
            "project_versions": [_snapshot_row(item) for item in versions],
            "project_version_artifacts": [
                _snapshot_row(item) for item in artifacts
            ],
            "audit_events": [_snapshot_row(item) for item in audit_events],
            "project_event_sequence": (
                _snapshot_row(event_sequence)
                if event_sequence is not None
                else None
            ),
            "idempotency_records": [
                _snapshot_row(item) for item in idempotency_records
            ],
        }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


async def _stored_projection_state(
    *,
    project_id: str,
    board_id: str,
    definition_id: str,
) -> str:
    state = json.loads(await _stored_mutation_state(
        project_id=project_id,
        board_id=board_id,
        definition_id=definition_id,
    ))
    return json.dumps(
        {
            "nodes": state["nodes"],
            "edges": state["edges"],
            "model_objects": state["model_objects"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )


async def test_set_di_edge_route_updates_normative_di_and_canvas_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    edge_occurrence = next(
        item for item in authority.occurrences if item.xml_id == "Edge_1"
    )
    original_waypoint_keys = [
        item.key for item in sorted(authority.occurrences, key=lambda item: item.sibling_index)
        if item.parent_key == edge_occurrence.key and item.name.local_name == "waypoint"
    ]

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "set_di_edge_route",
                "semantic_edge_key": "Flow_1",
                "source_side": "right",
                "source_offset": 0.25,
                "target_side": "left",
                "target_offset": 0.75,
                "waypoints": [
                    {"x": 180, "y": 145},
                ],
            }],
            version_label="Route Flow 1",
        ),
    )

    assert committed.status_code == 200, committed.text
    result = BpmnNormativeMutationResultV1.model_validate(committed.json())
    assert result.base_graph_sha256 == authority.graph_sha256
    assert result.result_graph_sha256 != result.base_graph_sha256
    assert result.board_revision == authority.board_revision + 1
    async with SessionLocal() as session:
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.style["bpmn_semantic_key"].as_string() == "Flow_1",
            CanvasEdge.deleted_at.is_(None),
        ))
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        assert edge is not None and definition is not None
        assert edge.source == {
            "port": "right", "offset": 0.25, "x": 133.588457, "y": 129.0,
        }
        assert edge.target == {
            "port": "left", "offset": 0.75, "x": 220.0, "y": 158.0,
        }
        assert edge.waypoints == [
            {"x": 180.0, "y": 129.0},
            {"x": 180.0, "y": 145.0},
            {"x": 220.0, "y": 145.0},
        ]
        assert edge.style["manualRoute"] is True
        assert definition.validation_report["normative_authoring_graph_sha256"] == (
            result.result_graph_sha256
        )

    snapshot = await client.get(
        f"/api/v1/boards/{board['id']}/snapshot",
        headers=auth,
    )
    assert snapshot.status_code == 200, snapshot.text
    snapshot_definition = next(
        item for item in snapshot.json()["bpmnDefinitions"]
        if item["id"] == imported["definition_id"]
    )
    assert snapshot_definition["normativeAuthority"]["graphSha256"] == (
        result.result_graph_sha256
    )

    _response, reset_authority = await _authority_page(
        client, auth, project, board, imported
    )
    routed_waypoint_keys = [
        item.key for item in sorted(
            reset_authority.occurrences,
            key=lambda item: item.sibling_index,
        )
        if item.parent_key == edge_occurrence.key and item.name.local_name == "waypoint"
    ]
    assert len(routed_waypoint_keys) == 5
    assert routed_waypoint_keys[:2] == original_waypoint_keys
    reset = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=reset_authority,
            operations=[{
                "kind": "set_di_edge_route",
                "semantic_edge_key": "Flow_1",
                "source_side": "right",
                "source_offset": 0.25,
                "target_side": "left",
                "target_offset": 0.75,
                "waypoints": [],
            }],
            version_label="Reset Flow 1 route",
        ),
    )
    assert reset.status_code == 200, reset.text
    async with SessionLocal() as session:
        reset_edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.style["bpmn_semantic_key"].as_string() == "Flow_1",
            CanvasEdge.deleted_at.is_(None),
        ))
        assert reset_edge is not None
        assert reset_edge.waypoints == [
            {"x": 176.794229, "y": 129.0},
            {"x": 176.794229, "y": 158.0},
        ]
        assert "manualRoute" not in reset_edge.style
    _response, final_authority = await _authority_page(
        client, auth, project, board, imported
    )
    final_waypoint_keys = [
        item.key for item in sorted(
            final_authority.occurrences,
            key=lambda item: item.sibling_index,
        )
        if item.parent_key == edge_occurrence.key and item.name.local_name == "waypoint"
    ]
    assert final_waypoint_keys == routed_waypoint_keys[:4]


async def test_create_flow_persists_semantics_di_and_requested_canvas_identity(client: AsyncClient, auth: dict[str, str]) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(client, auth, project, board, imported)
    client_edge_id = uuid4()
    committed = await client.post(f"{_definition_path(project, imported)}/normative/operations", headers=auth, json=_mutation_payload(board=board, imported=imported, authority=authority, operations=[{"kind": "create_flow", "client_edge_id": str(client_edge_id), "flow_kind": "sequence", "source_node_key": "Start", "target_node_key": "End", "source_side": "right", "source_offset": 0.5, "target_side": "left", "target_offset": 0.5, "waypoints": [{"x": 270, "y": 60}], "label": "Fast path"}], version_label="Create BPMN connector"))
    assert committed.status_code == 200, committed.text
    semantic_key = f"Flow_{client_edge_id.hex}"
    async with SessionLocal() as session:
        edge = await session.get(CanvasEdge, client_edge_id)
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        assert edge is not None and definition is not None
        assert edge.style["bpmn_semantic_key"] == semantic_key
        assert f'id="{semantic_key}"' in definition.canonical_xml
        document = BpmnProcessDocument.model_validate(definition.semantic_document)
        created = next(item for item in document.flows if item.key == semantic_key)
        assert (created.source_key, created.target_key, created.name) == ("Start", "End", "Fast path")


async def test_rewire_flow_updates_semantic_endpoints_and_di_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "rewire_flow",
                "semantic_edge_key": "Flow_1",
                "source_node_key": "Start",
                "target_node_key": "End",
                "source_side": "right",
                "source_offset": 0.5,
                "target_side": "top",
                "target_offset": 0.5,
                "waypoints": [
                    {"x": 170, "y": 60},
                    {"x": 418, "y": 60},
                ],
            }],
            version_label="Reattach Flow 1",
        ),
    )

    assert committed.status_code == 200, committed.text
    async with SessionLocal() as session:
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.style["bpmn_semantic_key"].as_string() == "Flow_1",
            CanvasEdge.deleted_at.is_(None),
        ))
        nodes = list((await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == UUID(board["id"]),
            CanvasNode.deleted_at.is_(None),
        ))).all())
        by_key = {
            node.payload.get("bpmn_semantic_key"): node
            for node in nodes
        }
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        assert edge is not None and definition is not None
        assert edge.source_node_id == by_key["Start"].id
        assert edge.target_node_id == by_key["End"].id
        assert 'sourceRef="Start" targetRef="End"' in definition.canonical_xml


async def test_remove_bpmn_element_deletes_semantic_di_and_canvas_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[
                {
                    "kind": "remove_bpmn_element",
                    "semantic_element_key": "Flow_1",
                    "element_kind": "edge",
                },
                {
                    "kind": "remove_bpmn_element",
                    "semantic_element_key": "Start",
                    "element_kind": "node",
                },
            ],
            version_label="Delete Start",
        ),
    )

    assert committed.status_code == 200, committed.text
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        assert definition is not None
        assert 'id="Start"' not in definition.canonical_xml
        assert 'id="Flow_1"' not in definition.canonical_xml
        document = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert all(item.key != "Start" for item in document.nodes)
        assert all(item.key != "Flow_1" for item in document.flows)
        assert all(
            binding.native_key not in {"Start", "Flow_1"}
            for binding in document.normative_projection_bindings
        )
        node = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == UUID(board["id"]),
            CanvasNode.payload["bpmn_semantic_key"].as_string() == "Start",
            CanvasNode.deleted_at.is_(None),
        ))
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.style["bpmn_semantic_key"].as_string() == "Flow_1",
            CanvasEdge.deleted_at.is_(None),
        ))
        assert node is None
        assert edge is None


async def test_remove_bpmn_element_cleans_obsolete_lane_reference(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(
        client, auth, xml=BOUNDARY_LANE_XML
    )
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "remove_bpmn_element",
                "semantic_element_key": "ReceiptError",
                "element_kind": "node",
            }],
        ),
    )

    assert committed.status_code == 200, committed.text
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        assert definition is not None
        assert "ReceiptError" not in definition.canonical_xml
        assert "<bpmn:flowNodeRef>Verify</bpmn:flowNodeRef>" in definition.canonical_xml


async def test_move_di_shape_updates_normative_bounds_and_canvas_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "move_di_shape",
                "semantic_node_key": "Activity",
                "x": 260,
                "y": 210,
                "width": 130,
                "height": 92,
                "target_lane_key": None,
            }],
            version_label="Move Activity",
        ),
    )

    assert committed.status_code == 200, committed.text
    result = BpmnNormativeMutationResultV1.model_validate(committed.json())
    assert result.board_revision == authority.board_revision + 1
    _revision, document = await _persisted_document(imported["definition_id"])
    shape = next(item for item in document.diagram.shapes if item.key == "Activity")
    assert (shape.x, shape.y, shape.width, shape.height) == (260, 210, 130, 92)
    async with SessionLocal() as session:
        node = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == UUID(board["id"]),
            CanvasNode.payload["bpmn_semantic_key"].as_string() == "Activity",
            CanvasNode.deleted_at.is_(None),
        ))
        assert node is not None
        assert (node.x, node.y, node.width, node.height) == (260, 210, 130, 92)


async def test_move_di_shape_keeps_two_waypoints_when_connected_anchors_coincide(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "move_di_shape",
                "semantic_node_key": "Activity",
                "x": 136,
                "y": 98,
                "width": 100,
                "height": 80,
                "target_lane_key": None,
            }],
            version_label="Move Activity against Start",
        ),
    )

    assert committed.status_code == 200, committed.text
    _response, committed_authority = await _authority_page(
        client, auth, project, board, imported
    )
    edge_occurrence = next(
        item for item in committed_authority.occurrences if item.xml_id == "Edge_1"
    )
    waypoints = [
        item for item in committed_authority.occurrences
        if item.parent_key == edge_occurrence.key and item.name.local_name == "waypoint"
    ]
    assert len(waypoints) >= 2


async def test_translate_di_aggregate_moves_every_shape_and_route_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    _revision, before = await _persisted_document(imported["definition_id"])
    before_shapes = {
        item.key: (item.x, item.y, item.width, item.height)
        for item in before.diagram.shapes
    }
    before_routes = {
        item.key: [(point.x, point.y) for point in item.waypoints]
        for item in before.diagram.edges
    }
    assert before.normative_document is not None
    compiled = compile_public_di_aggregate_translation(
        before,
        BpmnPublicTranslateDiAggregateV1(
            semantic_root_key=before.process.key,
            dx=640,
            dy=420,
        ),
        expected_graph_sha256=normative_authoring_graph_sha256(
            before.normative_document
        ),
    )
    assert len(compiled.operations) == 1
    assert compiled.operations[0].kind == "translate_di_subtree"

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "translate_di_aggregate",
                "semantic_root_key": before.process.key,
                "dx": 640,
                "dy": 420,
            }],
            version_label="Move complete BPMN process",
        ),
    )

    assert committed.status_code == 200, committed.text
    _revision, after = await _persisted_document(imported["definition_id"])
    assert {
        item.key: (item.x, item.y, item.width, item.height)
        for item in after.diagram.shapes
    } == {
        key: (x + 640, y + 420, width, height)
        for key, (x, y, width, height) in before_shapes.items()
    }
    assert {
        item.key: [(point.x, point.y) for point in item.waypoints]
        for item in after.diagram.edges
    } == {
        key: [(x + 640, y + 420) for x, y in points]
        for key, points in before_routes.items()
    }


async def test_move_di_shape_preserves_exact_allow_errors_import_exceptions(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    # The target waypoint is deliberately not anchored to End. Imports made
    # with the default allow_errors policy persist this exact exception so the
    # otherwise usable diagram can still be edited.
    imported_with_layout_error = BASE_XML.replace(
        '<di:waypoint x="400" y="138"/>',
        '<di:waypoint x="390" y="138"/>',
    )
    project, board, imported = await _import_definition(
        client,
        auth,
        xml=imported_with_layout_error,
    )
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    for x, y, width, height in (
        (260, 210, 130, 92),
        (220, 98.0000004, 100, 80),
    ):
        committed = await client.post(
            f"{_definition_path(project, imported)}/normative/operations",
            headers=auth,
            json=_mutation_payload(
                board=board,
                imported=imported,
                authority=authority,
                operations=[{
                    "kind": "move_di_shape",
                    "semantic_node_key": "Activity",
                    "x": x,
                    "y": y,
                    "width": width,
                    "height": height,
                    "target_lane_key": None,
                }],
                version_label="Move Activity with accepted import finding",
            ),
        )
        assert committed.status_code == 200, committed.text
        _response, authority = await _authority_page(
            client, auth, project, board, imported
        )

    async with SessionLocal() as session:
        definition = await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        )
        assert definition is not None
        source_import = definition.validation_report["source_import"]
        assert source_import["error_policy"] == "allow_errors"
        # A loose endpoint is a layout warning, rather than a blocking-error
        # exception. Moving a shape may repair it entirely.
        assert "di_edge_target_not_anchored" not in source_import["accepted_error_codes"]


async def test_spacing_batch_moves_external_di_label_and_rejects_stale_revision(client: AsyncClient, auth: dict[str, str]) -> None:
    xml = BASE_XML.replace(
        '<dc:Bounds x="100" y="120" width="36" height="36"/>',
        '<dc:Bounds x="100" y="120" width="36" height="36"/><bpmndi:BPMNLabel><dc:Bounds x="80" y="165" width="76" height="24"/></bpmndi:BPMNLabel>',
    )
    project, board, imported = await _import_definition(client, auth, xml=xml)
    _, authority = await _authority_page(client, auth, project, board, imported)
    payload = _mutation_payload(board=board, imported=imported, authority=authority, operations=[
        {"kind": "move_di_shape", "semantic_node_key": "Start", "x": 160, "y": 120, "width": 36, "height": 36, "target_lane_key": None},
        {"kind": "move_di_shape", "semantic_node_key": "Activity", "x": 280, "y": 98, "width": 100, "height": 80, "target_lane_key": None},
    ], version_label="Repair header spacing")
    response = await client.post(f"{_definition_path(project, imported)}/normative/operations", headers=auth, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["board_revision"] == authority.board_revision + 1
    _, document = await _persisted_document(imported["definition_id"])
    occurrences = {item.key: item for item in document.normative_document.occurrences}
    label = next(item for item in occurrences.values() if item.name.local_name == "BPMNLabel")
    bounds = next(occurrences[key] for key in label.child_keys if occurrences[key].name.local_name == "Bounds")
    attributes = {item.name.local_name: float(item.value.lexical) for item in bounds.attributes}
    assert attributes == {"x": 140, "y": 165, "width": 76, "height": 24}
    payload["client_request_id"] = str(uuid4())
    stale = await client.post(f"{_definition_path(project, imported)}/normative/operations", headers=auth, json=payload)
    assert stale.status_code == 409


async def test_move_boundary_event_to_busy_activity_side_reroutes_without_detaching(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    fixture = (
        Path(__file__).parents[2]
        / "frontend/e2e/fixtures/boundary-timer-production-regression.bpmn"
    ).read_text(encoding="utf-8")
    project, board, imported = await _import_definition(client, auth, xml=fixture)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "move_di_shape",
                "semantic_node_key": "Event_Provider_Deadline",
                "x": 732,
                "y": 620,
                "width": 36,
                "height": 36,
                "target_lane_key": None,
            }],
            version_label="Move boundary timer to activity right edge",
        ),
    )

    assert committed.status_code == 200, committed.text
    _revision, document = await _persisted_document(imported["definition_id"])
    event = next(
        item for item in document.nodes
        if item.key == "Event_Provider_Deadline"
    )
    shape = next(
        item for item in document.diagram.shapes
        if item.key == "Event_Provider_Deadline"
    )
    timeout = next(
        item for item in document.diagram.edges
        if item.key == "Flow_Timeout_Evidence"
    )
    normal_flow = next(
        item for item in document.diagram.edges
        if item.key == "Flow_Task_End"
    )
    assert event.node_type == "bpmnBoundaryEvent"
    assert event.attached_to_key == "Task_Execute_P2P_001"
    assert (shape.x, shape.y, shape.width, shape.height) == (732, 620, 36, 36)
    assert timeout.source_port == "right"
    assert normal_flow.source_port in {"top", "bottom"}


async def test_detach_boundary_event_converts_semantics_and_preserves_event_definition(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(
        client, auth, xml=BOUNDARY_LANE_XML
    )
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "detach_boundary_event",
                "semantic_node_key": "ReceiptError",
                "target_lane_key": "Operations",
                "x": 350,
                "y": 150,
                "width": 36,
                "height": 36,
            }],
            version_label="Detach receipt error",
        ),
    )

    assert committed.status_code == 200, committed.text
    _revision, document = await _persisted_document(imported["definition_id"])
    detached = next(item for item in document.nodes if item.key == "ReceiptError")
    assert detached.node_type == "bpmnIntermediateEvent"
    assert detached.lane_key == "Operations"
    assert detached.event_definition == "error"
    occurrence = next(
        item for item in document.normative_document.occurrences
        if item.xml_id == "ReceiptError"
    )
    assert occurrence.name.local_name == "intermediateCatchEvent"
    assert all(item.name.local_name != "attachedToRef" for item in occurrence.attributes)
    assert any(
        child.name.local_name == "errorEventDefinition"
        for child in document.normative_document.occurrences
        if child.parent_key == occurrence.key
    )
    async with SessionLocal() as session:
        node = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == UUID(board["id"]),
            CanvasNode.payload["bpmn_semantic_key"].as_string() == "ReceiptError",
            CanvasNode.deleted_at.is_(None),
        ))
        assert node is not None
        assert node.node_type == "bpmnIntermediateEvent"
        assert node.parent_node_id is not None
        assert node.payload.get("bpmn_attached_to_key") is None


def test_managed_route_gateway_offsets_follow_the_diamond_border() -> None:
    shape = BpmnDiagramShapeSpec(
        key="Gateway",
        x=10,
        y=20,
        width=200,
        height=100,
    )

    assert _shape_anchor_point(
        shape, "top", 0.25, node_type="bpmnGateway",
    ) == (85.0, 32.5)
    assert _shape_anchor_point(
        shape, "right", 0.75, node_type="bpmnGateway",
    ) == (185.0, 82.5)
    assert len({
        _shape_anchor_point(shape, side, offset, node_type="bpmnGateway")
        for side in ("top", "right", "bottom", "left")
        for offset in (0.25, 0.5, 0.75)
    }) == 12


async def test_set_di_edge_route_preserves_collinear_handle_and_accepts_noop_reset(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    added = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "set_di_edge_route",
                "semantic_edge_key": "Flow_1",
                "source_side": "right",
                "source_offset": 0.5,
                "target_side": "left",
                "target_offset": 0.5,
                "waypoints": [{"x": 178, "y": 138}],
            }],
            version_label="Add Flow 1 bendpoint",
        ),
    )
    assert added.status_code == 200, added.text
    async with SessionLocal() as session:
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.style["bpmn_semantic_key"].as_string() == "Flow_1",
            CanvasEdge.deleted_at.is_(None),
        ))
        assert edge is not None
        assert edge.waypoints == [{"x": 178.0, "y": 138.0}]
        assert edge.style["manualRoute"] is True

    _response, reset_authority = await _authority_page(
        client, auth, project, board, imported
    )
    reset = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=reset_authority,
            operations=[{
                "kind": "set_di_edge_route",
                "semantic_edge_key": "Flow_1",
                "source_side": "right",
                "source_offset": 0.5,
                "target_side": "left",
                "target_offset": 0.5,
                "waypoints": [],
            }],
            version_label="Reset Flow 1 route",
        ),
    )
    assert reset.status_code == 200, reset.text
    async with SessionLocal() as session:
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.style["bpmn_semantic_key"].as_string() == "Flow_1",
            CanvasEdge.deleted_at.is_(None),
        ))
        assert edge is not None
        assert edge.waypoints == []
        assert "manualRoute" not in edge.style

    _response, noop_authority = await _authority_page(
        client, auth, project, board, imported
    )
    noop = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=noop_authority,
            operations=[{
                "kind": "set_di_edge_route",
                "semantic_edge_key": "Flow_1",
                "source_side": "right",
                "source_offset": 0.5,
                "target_side": "left",
                "target_offset": 0.5,
                "waypoints": [],
            }],
            version_label="Reset Flow 1 route again",
        ),
    )
    assert noop.status_code == 200, noop.text
    noop_result = BpmnNormativeMutationResultV1.model_validate(noop.json())
    assert noop_result.base_graph_sha256 == noop_result.result_graph_sha256
    assert noop_result.canvas_changed is False
    assert noop_result.board_revision == noop_authority.board_revision
    assert noop_result.definition_revision == noop_authority.definition_revision
    assert noop_result.current_version_id == UUID(
        reset.json()["current_version_id"]
    )
    assert noop_result.project_sequence is None


async def _resolve_placement(
    client: AsyncClient,
    auth: dict[str, str],
    project: dict,
    board: dict,
    imported: dict,
    *,
    graph_sha256: str,
    occurrence_key: str,
    parent_occurrence_key: str,
    element_local_name: str,
    parent_placement_token: str | None = None,
) -> tuple[object, BpmnNormativePlacementTemplateV1]:
    body: dict[str, object] = {
        "board_id": board["id"],
        "process_id": imported["process_id"],
        "expected_graph_sha256": graph_sha256,
        "occurrence_key": occurrence_key,
        "parent_occurrence_key": parent_occurrence_key,
        "element_name": _expanded(element_local_name),
    }
    if parent_placement_token is not None:
        body["parent_placement_token"] = parent_placement_token
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/placements:resolve",
        headers=auth,
        json=body,
    )
    assert response.status_code == 200, response.text
    return response, BpmnNormativePlacementTemplateV1.model_validate(
        response.json()
    )


def _mutation_payload(
    *,
    board: dict,
    imported: dict,
    authority: BpmnNormativeAuthorityPageV1,
    operations: list[dict[str, object]],
    client_request_id: str | None = None,
    version_label: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "format": "costruct.bpmn.normative-mutation-request.v1",
        "board_id": board["id"],
        "process_id": imported["process_id"],
        "client_request_id": client_request_id or str(uuid4()),
        "expected_board_revision": authority.board_revision,
        "expected_definition_revision": authority.definition_revision,
        "expected_graph_sha256": authority.graph_sha256,
        "operations": operations,
    }
    if version_label is not None:
        payload["version_label"] = version_label
    return payload


async def test_edit_element_ignores_visual_badge_attached_to_bpmn_task(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        activity = await session.scalar(
            select(CanvasNode).where(
                CanvasNode.board_id == UUID(board["id"]),
                CanvasNode.deleted_at.is_(None),
                CanvasNode.node_type == "bpmnTask",
            )
        )
        assert activity is not None
        activity_id = activity.id

    badge_id = uuid4()
    attached = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": imported["board_revision"],
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": str(badge_id),
                "data": {
                    "node_type": "rect",
                    "x": 20,
                    "y": 20,
                    "width": 44,
                    "height": 24,
                    "style": {},
                    "label": {"text": "AI"},
                    "layer_index": 0,
                    "parent_node_id": str(activity_id),
                    "payload": {
                        "parentRelation": "visual_attachment",
                        "attachmentRole": "badge",
                        "badge": {
                            "version": 1,
                            "source": "manual",
                            "anchor": "bottom-left",
                        },
                    },
                },
            }],
        },
    )
    assert attached.status_code == 200, attached.text

    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    changed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "edit_element",
                "semantic_node_key": "Activity",
                "node_type": "bpmnTask",
                "name": "Edited with badge intact",
                "subtype": "task",
            }],
        ),
    )
    assert changed.status_code == 200, changed.text

    async with SessionLocal() as session:
        badge = await session.get(CanvasNode, badge_id)
        assert badge is not None
        assert badge.deleted_at is None
        assert badge.parent_node_id == activity_id
        assert badge.payload["attachmentRole"] == "badge"


async def test_edit_element_changes_task_subtype_and_rejects_incompatible_shape(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    xml = BASE_XML.replace('<bpmn:task id="Activity" name="Do work"/>', '<bpmn:userTask id="Activity" name="Do work"/>')
    project, board, imported = await _import_definition(client, auth, xml=xml)
    _response, authority = await _authority_page(client, auth, project, board, imported)
    before = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    task = next(item for item in before["nodes"] if item["payload"].get("bpmn_semantic_key") == "Activity")
    path = f"{_definition_path(project, imported)}/normative/operations"
    changed = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=authority,
        operations=[{
            "kind": "edit_element", "semantic_node_key": "Activity",
            "node_type": "bpmnTask", "name": "Review changed", "subtype": "serviceTask",
        }],
    ))
    assert changed.status_code == 200, changed.text
    after = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    saved_task = next(item for item in after["nodes"] if item["id"] == task["id"])
    assert saved_task["payload"]["bpmn_task_type"] == "serviceTask"
    assert saved_task["label"]["text"] == "Review changed"
    _revision, document = await _persisted_document(imported["definition_id"])
    assert next(item for item in document.nodes if item.key == "Activity").task_type == "serviceTask"
    assert "<bpmn:serviceTask" in after["definitions"][0]["canonical_xml"]

    _response, current = await _authority_page(client, auth, project, board, imported)
    converted = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=current,
        operations=[{
            "kind": "edit_element", "semantic_node_key": "Activity",
            "node_type": "bpmnGateway", "name": "Review decision", "subtype": "exclusive",
        }],
    ))
    assert converted.status_code == 200, converted.text
    after = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    saved_gateway = next(item for item in after["nodes"] if item["id"] == task["id"])
    assert saved_gateway["node_type"] == "bpmnGateway"
    assert saved_gateway["payload"]["bpmn_gateway_type"] == "exclusive"
    assert "bpmn_task_type" not in saved_gateway["payload"]
    assert "<bpmn:exclusiveGateway" in after["definitions"][0]["canonical_xml"]

    _response, current = await _authority_page(client, auth, project, board, imported)
    rejected = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=current,
        operations=[{
            "kind": "edit_element", "semantic_node_key": "Activity",
            "node_type": "bpmnDataObject", "name": "Review changed", "subtype": "",
        }],
    ))
    assert rejected.status_code == 422, rejected.text
    unchanged = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    assert unchanged == after

    stale = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=authority,
        operations=[{
            "kind": "edit_element", "semantic_node_key": "Activity",
            "node_type": "bpmnTask", "name": "Stale edit", "subtype": "serviceTask",
        }],
    ))
    assert stale.status_code == 409, stale.text


async def test_edit_element_round_trips_process_view_binding(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    xml = BOUNDARY_LANE_XML.replace(
        ' <bpmn:process id="BoundaryProcess" name="Boundary detach" isExecutable="false">\n',
        ' <bpmn:process id="BoundaryProcess" name="Boundary detach" isExecutable="false">\n'
        '  <bpmn:documentation>Existing process documentation.</bpmn:documentation>\n',
    )
    project, board, imported = await _import_definition(
        client,
        auth,
        xml=xml,
    )
    _revision, before_document = await _persisted_document(imported["definition_id"])
    path = f"{_definition_path(project, imported)}/normative/operations"
    _response, authority = await _authority_page(client, auth, project, board, imported)

    changed = await client.post(path, headers=auth, json=_mutation_payload(
        board=board,
        imported=imported,
        authority=authority,
        operations=[{
            "kind": "edit_element",
            "semantic_node_key": before_document.process.key,
            "node_type": "bpmnContainer",
            "name": before_document.process.name,
            "primary_participant_name": "Operations team",
            "subtype": "",
            "view_binding": {
                "schema_version": 1,
                "view_kind": "execution_detail",
                "lane_basis": "execution_actor",
            },
        }],
    ))
    assert changed.status_code == 200, changed.text

    _revision, after_document = await _persisted_document(imported["definition_id"])
    assert after_document.process.view_binding is not None
    assert after_document.process.view_binding.view_kind == "execution_detail"
    async with SessionLocal() as session:
        process = await session.get(CanvasNode, UUID(imported["process_id"]))
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
    assert process is not None
    assert definition is not None
    assert process.payload["bpmn_process_view_binding"] == {
        "schema_version": 1,
        "view_kind": "execution_detail",
        "lane_basis": "execution_actor",
    }
    assert "processViewBinding" in definition.canonical_xml


async def test_edit_element_adds_and_removes_event_definition(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    path = f"{_definition_path(project, imported)}/normative/operations"
    _response, authority = await _authority_page(client, auth, project, board, imported)
    added = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=authority,
        operations=[{
            "kind": "edit_element", "semantic_node_key": "Start",
            "node_type": "bpmnStartEvent", "name": "Received", "subtype": "message",
        }],
    ))
    assert added.status_code == 200, added.text
    after = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    start = next(item for item in after["nodes"] if item["payload"].get("bpmn_semantic_key") == "Start")
    assert start["payload"]["bpmn_event_definition"] == "message"
    assert "<bpmn:messageEventDefinition" in after["definitions"][0]["canonical_xml"]
    _response, authority = await _authority_page(client, auth, project, board, imported)
    removed = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=authority,
        operations=[{
            "kind": "edit_element", "semantic_node_key": "Start",
            "node_type": "bpmnStartEvent", "name": "Start again", "subtype": "",
        }],
    ))
    assert removed.status_code == 200, removed.text
    final = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    assert "<bpmn:messageEventDefinition" not in final["definitions"][0]["canonical_xml"]
    assert next(item for item in final["nodes"] if item["id"] == start["id"])["label"]["text"] == "Start again"


async def test_edit_element_round_trips_annotation_text_and_shape(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    xml = BASE_XML.replace(
        " </bpmn:process>",
        '  <bpmn:textAnnotation id="Note"><bpmn:text>Remember</bpmn:text></bpmn:textAnnotation>\n </bpmn:process>',
    ).replace(
        '   <bpmndi:BPMNShape id="Shape_Activity"',
        '   <bpmndi:BPMNShape id="Shape_Note" bpmnElement="Note"><dc:Bounds x="220" y="250" width="160" height="80"/></bpmndi:BPMNShape>\n   <bpmndi:BPMNShape id="Shape_Activity"',
    )
    project, board, imported = await _import_definition(client, auth, xml=xml)
    path = f"{_definition_path(project, imported)}/normative/operations"
    before = json.loads(await _stored_mutation_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ))
    note = next(item for item in before["nodes"] if item["payload"].get("bpmn_semantic_key") == "Note")
    for node_type, name in (("bpmnDataObject", "Record"), ("bpmnAnnotation", "Remember this")):
        _response, authority = await _authority_page(client, auth, project, board, imported)
        changed = await client.post(path, headers=auth, json=_mutation_payload(
            board=board, imported=imported, authority=authority,
            operations=[{
                "kind": "edit_element", "semantic_node_key": "Note",
                "node_type": node_type, "name": name, "subtype": "",
            }],
        ))
        assert changed.status_code == 200, changed.text
        saved = json.loads(await _stored_mutation_state(
            project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
        ))
        node = next(item for item in saved["nodes"] if item["id"] == note["id"])
        assert node["node_type"] == node_type
        assert node["label"]["text"] == name
    assert "<bpmn:text>Remember this</bpmn:text>" in saved["definitions"][0]["canonical_xml"]


async def test_normative_authority_pages_and_occurrence_detail_are_exact(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    first, occurrences = await _all_authority_occurrences(
        client, auth, project, board, imported, limit=3
    )
    definition_revision, stored = await _persisted_document(
        imported["definition_id"]
    )
    normative = stored.normative_document
    assert normative is not None

    assert first.project_id == UUID(project["id"])
    assert first.definition_id == UUID(imported["definition_id"])
    assert first.definition_revision == imported["definition_revision"]
    assert first.definition_revision == definition_revision
    assert first.board_id == UUID(board["id"])
    assert first.board_revision == imported["board_revision"]
    assert first.process_id == UUID(imported["process_id"])
    assert first.graph_sha256 == normative_authoring_graph_sha256(normative)
    assert first.semantic_sha256 == imported["semantic_sha256"]
    assert first.diagram_sha256 == imported["diagram_sha256"]
    assert first.selection == stored.normative_projection_selection
    assert first.total_occurrences == len(normative.occurrences)
    assert [item.key for item in occurrences] == [
        item.key for item in normative.occurrences
    ]
    assert len({item.key for item in occurrences}) == len(occurrences)

    task = next(item for item in occurrences if item.xml_id == "Activity")
    detail_response = await client.get(
        f"{_definition_path(project, imported)}/normative/occurrences/{task.key}",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "expected_graph_sha256": first.graph_sha256,
        },
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = BpmnNormativeOccurrenceDetailV1.model_validate(
        detail_response.json()
    )
    assert detail.graph_sha256 == first.graph_sha256
    assert detail.definition_revision == first.definition_revision
    assert detail.board_revision == first.board_revision
    assert detail.occurrence == next(
        item for item in normative.occurrences if item.key == task.key
    )

    assert first.next_cursor is not None
    tampered_cursor = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "limit": 3,
            "cursor": _tamper_token(first.next_cursor),
        },
    )
    assert tampered_cursor.status_code == 422, tampered_cursor.text
    assert tampered_cursor.json()["detail"]["code"] == (
        "bpmn_authority_cursor_invalid"
    )

    mismatched_cursor = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "limit": 4,
            "cursor": first.next_cursor,
        },
    )
    assert mismatched_cursor.status_code == 422, mismatched_cursor.text
    assert mismatched_cursor.json()["detail"]["code"] == (
        "bpmn_authority_cursor_mismatch"
    )


async def test_normative_reads_and_placement_require_explicit_projection_scope(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )

    authority_without_process = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={"board_id": board["id"]},
    )
    assert authority_without_process.status_code == 422

    detail_without_process = await client.get(
        f"{_definition_path(project, imported)}/normative/occurrences/{task.key}",
        headers=auth,
        params={
            "board_id": board["id"],
            "expected_graph_sha256": authority.graph_sha256,
        },
    )
    assert detail_without_process.status_code == 422

    placement_without_projection = await client.post(
        f"{_definition_path(project, imported)}/normative/placements:resolve",
        headers=auth,
        json={
            "expected_graph_sha256": authority.graph_sha256,
            "occurrence_key": "occ_09000000",
            "parent_occurrence_key": task.key,
            "element_name": _expanded("property"),
        },
    )
    assert placement_without_projection.status_code == 422
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_delete_lane_cascades_its_nodes_and_di_shapes(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    xml = BOUNDARY_LANE_XML.replace(
        " </bpmn:process>",
        '  <bpmn:task id="Keep" name="Keep process alive"/>\n </bpmn:process>',
    ).replace(
        "  </bpmndi:BPMNPlane>",
        '   <bpmndi:BPMNShape id="Shape_Keep" bpmnElement="Keep">\n'
        '    <dc:Bounds x="380" y="220" width="120" height="80"/>\n'
        '   </bpmndi:BPMNShape>\n'
        "  </bpmndi:BPMNPlane>",
    )
    project, board, imported = await _import_definition(
        client,
        auth,
        xml=xml,
    )
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "delete_lanes",
                "semantic_lane_keys": ["Operations"],
            }],
            version_label="Delete Operations lane",
        ),
    )

    assert committed.status_code == 200, committed.text
    _revision, document = await _persisted_document(imported["definition_id"])
    assert document.lanes == []
    assert [node.key for node in document.nodes] == ["Keep"]
    assert document.diagram is not None
    assert all(
        shape.key not in {"Operations", "Verify", "ReceiptError"}
        for shape in document.diagram.shapes
    )
    async with SessionLocal() as session:
        remaining = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == UUID(board["id"]),
            CanvasNode.deleted_at.is_(None),
        )))
        assert all(
            (node.payload or {}).get("bpmn_semantic_key")
            not in {"Operations", "Verify", "ReceiptError"}
            for node in remaining
        )


async def test_deleted_lane_can_restore_a_saved_import_with_accepted_layout_findings(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    xml = BOUNDARY_LANE_XML.replace(
        " </bpmn:process>",
        '  <bpmn:task id="Keep" name="Keep process alive"/>\n </bpmn:process>',
    ).replace(
        '<dc:Bounds x="180" y="110" width="120" height="90"/>',
        '<dc:Bounds x="650" y="110" width="120" height="90"/>',
    ).replace(
        "  </bpmndi:BPMNPlane>",
        '   <bpmndi:BPMNShape id="Shape_Keep" bpmnElement="Keep">\n'
        '    <dc:Bounds x="380" y="220" width="120" height="80"/>\n'
        '   </bpmndi:BPMNShape>\n'
        "  </bpmndi:BPMNPlane>",
    )
    project, board, imported = await _import_definition(
        client,
        auth,
        xml=xml,
    )
    initial_version_id = imported["current_version_id"]
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    deleted = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{
                "kind": "delete_lanes",
                "semantic_lane_keys": ["Operations"],
            }],
            version_label="Delete Operations lane",
        ),
    )
    assert deleted.status_code == 200, deleted.text
    _response, after_delete = await _authority_page(
        client, auth, project, board, imported
    )

    restored = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=after_delete,
            operations=[{
                "kind": "restore_definition_version",
                "version_id": initial_version_id,
            }],
            version_label="Restore Operations lane",
        ),
    )

    assert restored.status_code == 200, restored.text
    _revision, document = await _persisted_document(imported["definition_id"])
    assert [lane.key for lane in document.lanes] == ["Operations"]
    assert {node.key for node in document.nodes} == {
        "Verify", "ReceiptError", "Keep",
    }
    async with SessionLocal() as session:
        live_keys = {
            (node.payload or {}).get("bpmn_semantic_key")
            for node in await session.scalars(select(CanvasNode).where(
                CanvasNode.board_id == UUID(board["id"]),
                CanvasNode.deleted_at.is_(None),
            ))
        }
    assert {"Operations", "Verify", "ReceiptError"} <= live_keys





async def test_normative_authority_detail_and_placement_are_viewer_readable_but_mutation_is_not(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )

    registration = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "normative-viewer@example.com",
            "password": "strong-test-password",
            "display_name": "Normative Viewer",
        },
    )
    assert registration.status_code == 201, registration.text
    viewer_auth = {
        "Authorization": f"Bearer {registration.json()['access_token']}"
    }
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": "normative-viewer@example.com", "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text

    authority_response = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=viewer_auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
        },
    )
    assert authority_response.status_code == 200, authority_response.text
    detail_response = await client.get(
        f"{_definition_path(project, imported)}/normative/occurrences/{task.key}",
        headers=viewer_auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "expected_graph_sha256": authority.graph_sha256,
        },
    )
    assert detail_response.status_code == 200, detail_response.text
    placement_response = await client.post(
        f"{_definition_path(project, imported)}/normative/placements:resolve",
        headers=viewer_auth,
        json={
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "expected_graph_sha256": authority.graph_sha256,
            "occurrence_key": "occ_09000000",
            "parent_occurrence_key": task.key,
            "element_name": _expanded("property"),
        },
    )
    assert placement_response.status_code == 200, placement_response.text
    placement = BpmnNormativePlacementTemplateV1.model_validate(
        placement_response.json()
    )

    denied = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=viewer_auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_insert_operation(placement, sibling_index=0)],
        ),
    )
    assert denied.status_code == 403, denied.text

    anonymous = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
        },
    )
    assert anonymous.status_code == 401, anonymous.text

    outsider_registration = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "normative-outsider@example.com",
            "password": "strong-test-password",
            "display_name": "Normative Outsider",
        },
    )
    assert outsider_registration.status_code == 201, outsider_registration.text
    outsider_auth = {
        "Authorization": f"Bearer {outsider_registration.json()['access_token']}"
    }
    hidden = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=outsider_auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
        },
    )
    assert hidden.status_code == 404, hidden.text


async def test_existing_and_prospective_parent_placement_templates_are_server_resolved(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    _definition, stored = await _persisted_document(imported["definition_id"])
    assert stored.normative_document is not None

    _response, property_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000000",
        parent_occurrence_key=task.key,
        element_local_name="property",
    )
    expected_property = resolve_normative_child_placement(
        stored.normative_document,
        parent_key=task.key,
        element_name=BpmnExpandedNameV1(**_expanded("property")),
    )
    assert property_template.placement == expected_property
    assert property_template.placement_token.startswith("bpmn-placement-v1.")
    assert property_template.definition_id == UUID(imported["definition_id"])
    assert property_template.definition_revision == authority.definition_revision
    assert property_template.board_id == UUID(board["id"])
    assert property_template.board_revision == authority.board_revision
    assert property_template.process_id == UUID(imported["process_id"])
    assert property_template.graph_sha256 == authority.graph_sha256

    _response, io_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000001",
        parent_occurrence_key=task.key,
        element_local_name="ioSpecification",
    )
    _response, input_set_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000002",
        parent_occurrence_key=io_template.occurrence_key,
        element_local_name="inputSet",
        parent_placement_token=io_template.placement_token,
    )
    _response, output_set_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000003",
        parent_occurrence_key=io_template.occurrence_key,
        element_local_name="outputSet",
        parent_placement_token=io_template.placement_token,
    )
    assert io_template.placement.declared_type is not None
    expected_input_set = resolve_normative_schema_placement(
        parent_type=io_template.placement.declared_type,
        element_name=BpmnExpandedNameV1(**_expanded("inputSet")),
    )
    expected_output_set = resolve_normative_schema_placement(
        parent_type=io_template.placement.declared_type,
        element_name=BpmnExpandedNameV1(**_expanded("outputSet")),
    )
    assert input_set_template.placement == expected_input_set
    assert output_set_template.placement == expected_output_set
    assert input_set_template.parent_occurrence_key == io_template.occurrence_key
    assert output_set_template.parent_occurrence_key == io_template.occurrence_key
    assert len({
        property_template.placement_token,
        io_template.placement_token,
        input_set_template.placement_token,
        output_set_template.placement_token,
    }) == 4


async def test_placement_token_tamper_mismatch_reuse_and_state_staleness_are_atomic(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    _response, property_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000000",
        parent_occurrence_key=task.key,
        element_local_name="property",
    )
    _response, io_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000001",
        parent_occurrence_key=task.key,
        element_local_name="ioSpecification",
    )
    _response, input_set_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000002",
        parent_occurrence_key=io_template.occurrence_key,
        element_local_name="inputSet",
        parent_placement_token=io_template.placement_token,
    )
    _response, output_set_template = await _resolve_placement(
        client,
        auth,
        project,
        board,
        imported,
        graph_sha256=authority.graph_sha256,
        occurrence_key="occ_09000003",
        parent_occurrence_key=io_template.occurrence_key,
        element_local_name="outputSet",
        parent_placement_token=io_template.placement_token,
    )
    original_state = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )

    tampered_operation = _insert_operation(property_template, sibling_index=0)
    tampered_operation["placement_token"] = _tamper_token(
        property_template.placement_token
    )
    tampered = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[tampered_operation],
        ),
    )
    assert tampered.status_code == 422, tampered.text
    assert tampered.json()["detail"]["code"] == "bpmn_placement_token_invalid"
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == original_state

    mismatched_operation = _insert_operation(property_template, sibling_index=0)
    mismatched_operation["occurrence_key"] = "occ_09000009"
    mismatched = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[mismatched_operation],
        ),
    )
    assert mismatched.status_code == 422, mismatched.text
    assert mismatched.json()["detail"]["code"] == (
        "bpmn_placement_token_mismatch"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == original_state

    # The ioSpecification token is verified, but the pure graph rejects the
    # incomplete candidate because its required InputSet/OutputSet are absent.
    # That failure cannot consume or stale a server-issued token.
    incomplete = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_insert_operation(io_template, sibling_index=0)],
        ),
    )
    assert incomplete.status_code == 422, incomplete.text
    assert incomplete.json()["detail"]["code"] == (
        "bpmn_normative_operation_rejected"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == original_state

    accepted = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[
                _insert_operation(io_template, sibling_index=0),
                _insert_operation(input_set_template, sibling_index=0),
                _insert_operation(output_set_template, sibling_index=1),
            ],
        ),
    )
    assert accepted.status_code == 200, accepted.text
    result = BpmnNormativeMutationResultV1.model_validate(accepted.json())
    assert result.base_graph_sha256 == authority.graph_sha256
    assert result.result_graph_sha256 != result.base_graph_sha256
    assert result.definition_revision == authority.definition_revision + 1
    assert result.board_revision == authority.board_revision + 1
    assert result.canvas_changed is False

    _response, current = await _authority_page(
        client, auth, project, board, imported
    )
    state_after_success = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    stale = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=current,
            operations=[_insert_operation(property_template, sibling_index=1)],
        ),
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "bpmn_placement_token_stale"
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == state_after_success


async def test_semantic_only_commit_binds_exact_version_and_normalized_replay(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    authority, occurrences = await _all_authority_occurrences(
        client, auth, project, board, imported, limit=3
    )
    process = next(
        item for item in occurrences if item.xml_id == "Process"
    )
    assert authority.next_cursor is not None
    operation = _scalar_attribute_operation(
        process.key,
        local_name="isExecutable",
        lexical="true",
    )

    before_blank = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    blank_label = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[operation],
            version_label=" \t ",
        ),
    )
    assert blank_label.status_code == 422, blank_label.text
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before_blank

    projection_before = await _stored_projection_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    request_id = str(uuid4())
    payload = _mutation_payload(
        board=board,
        imported=imported,
        authority=authority,
        operations=[operation],
        client_request_id=request_id,
        version_label="  Executable process  ",
    )
    accepted = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=payload,
    )
    assert accepted.status_code == 200, accepted.text
    result = BpmnNormativeMutationResultV1.model_validate(accepted.json())
    assert result.canvas_changed is False
    assert result.definition_revision == authority.definition_revision + 1
    assert result.board_revision == authority.board_revision + 1
    assert await _stored_projection_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == projection_before

    stale_cursor = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "limit": 3,
            "cursor": authority.next_cursor,
        },
    )
    assert stale_cursor.status_code == 409, stale_cursor.text
    assert stale_cursor.json()["detail"]["code"] == (
        "bpmn_authority_cursor_stale"
    )

    async with SessionLocal() as session:
        definition = await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        )
        version = await session.get(ProjectVersion, result.current_version_id)
        project_row = await session.get(Project, UUID(project["id"]))
        assert definition is not None
        assert version is not None
        assert project_row is not None
        assert definition.validated_version_id == result.current_version_id
        assert version.label == "Executable process"
        artifacts = list(await session.scalars(
            select(ProjectVersionArtifact).where(
                ProjectVersionArtifact.version_id == version.id
            )
        ))
        assert len(artifacts) == 1
        immutable_state = await reconstruct_version_state(session, version)
        immutable_state = await reconstruct_version_state(session, version, hydrate_bpmn_authority=False)
        assert immutable_state == await serialize_project_state(session, project_row)
        audit_events = list(await session.scalars(
            select(ProjectAuditEvent).where(
                ProjectAuditEvent.project_id == UUID(project["id"]),
                ProjectAuditEvent.request_id == request_id,
            )
        ))
        assert len(audit_events) == 1
        assert audit_events[0].event_type == "bpmn.normative.committed"
        assert audit_events[0].entity_id == UUID(imported["definition_id"])
        assert len(audit_events[0].data["request_sha256"]) == 64
        assert audit_events[0].data == {
            "request_sha256": audit_events[0].data["request_sha256"],
            "board_id": board["id"],
            "process_id": imported["process_id"],
            "version_id": str(result.current_version_id),
            "base_definition_revision": authority.definition_revision,
            "result_definition_revision": result.definition_revision,
            "base_board_revision": authority.board_revision,
            "result_board_revision": result.board_revision,
            "base_graph_sha256": result.base_graph_sha256,
            "result_graph_sha256": result.result_graph_sha256,
            "canvas_changed": False,
            "project_sequence": result.project_sequence,
        }
        idempotency = list(await session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.request_id == request_id,
                IdempotencyRecord.operation_type
                == "bpmn_normative_operations_v1",
            )
        ))
        assert len(idempotency) == 1
        assert idempotency[0].result["result"] == accepted.json()
        assert len(idempotency[0].result["request_sha256"]) == 64

    state_after_success = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    normalized_replay_payload = json.loads(json.dumps(payload))
    normalized_replay_payload["version_label"] = "Executable process"
    replay = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=normalized_replay_payload,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json() == accepted.json()
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == state_after_success

    reused_payload = json.loads(json.dumps(normalized_replay_payload))
    reused_payload["version_label"] = "Different release"
    reused = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=reused_payload,
    )
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "bpmn_idempotency_key_reused"
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == state_after_success


async def test_visible_label_commit_updates_only_its_canonical_rows(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    before = json.loads(await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ))
    before_nodes = {item["id"]: item for item in before["nodes"]}
    before_edges = {item["id"]: item for item in before["edges"]}
    before_models = {
        item["id"]: item for item in before["model_objects"]
    }
    task_node = next(
        item for item in before_nodes.values()
        if item["payload"].get("bpmn_semantic_key") == "Activity"
    )
    task_model_id = task_node["model_object_id"]
    assert task_model_id is not None

    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_name_operation(task.key, "Review refund")],
        ),
    )
    assert response.status_code == 200, response.text
    result = BpmnNormativeMutationResultV1.model_validate(response.json())
    assert result.canvas_changed is True

    after = json.loads(await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ))
    after_nodes = {item["id"]: item for item in after["nodes"]}
    after_edges = {item["id"]: item for item in after["edges"]}
    after_models = {item["id"]: item for item in after["model_objects"]}

    changed_node_ids = {
        key for key in before_nodes if before_nodes[key] != after_nodes[key]
    }
    changed_edge_ids = {
        key for key in before_edges if before_edges[key] != after_edges[key]
    }
    changed_model_ids = {
        key for key in before_models if before_models[key] != after_models[key]
    }
    assert changed_node_ids == {task_node["id"]}
    assert changed_edge_ids == set()
    assert changed_model_ids == {task_model_id}
    assert after_nodes[task_node["id"]]["revision"] == (
        task_node["revision"] + 1
    )
    assert after_nodes[task_node["id"]]["label"]["text"] == "Review refund"
    assert after_models[task_model_id]["name"] == "Review refund"


async def test_concurrent_identical_requests_commit_once_and_replay_exactly(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    process = next(
        item for item in authority.occurrences if item.xml_id == "Process"
    )
    request_id = str(uuid4())
    payload = _mutation_payload(
        board=board,
        imported=imported,
        authority=authority,
        operations=[_scalar_attribute_operation(
            process.key,
            local_name="isExecutable",
            lexical="true",
        )],
        client_request_id=request_id,
        version_label="Concurrent exact replay",
    )

    first, second = await asyncio.wait_for(
        asyncio.gather(
            client.post(
                f"{_definition_path(project, imported)}/normative/operations",
                headers=auth,
                json=payload,
            ),
            client.post(
                f"{_definition_path(project, imported)}/normative/operations",
                headers=auth,
                json=payload,
            ),
        ),
        timeout=30,
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json() == second.json()
    result = BpmnNormativeMutationResultV1.model_validate(first.json())
    assert result.definition_revision == authority.definition_revision + 1
    assert result.board_revision == authority.board_revision + 1

    async with SessionLocal() as session:
        definition = await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        )
        assert definition is not None
        assert definition.revision == result.definition_revision
        versions = list(await session.scalars(
            select(ProjectVersion).where(
                ProjectVersion.project_id == UUID(project["id"]),
                ProjectVersion.label == "Concurrent exact replay",
            )
        ))
        events = list(await session.scalars(
            select(ProjectAuditEvent).where(
                ProjectAuditEvent.project_id == UUID(project["id"]),
                ProjectAuditEvent.request_id == request_id,
            )
        ))
        records = list(await session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.request_id == request_id,
                IdempotencyRecord.operation_type
                == "bpmn_normative_operations_v1",
            )
        ))
        assert len(versions) == 1
        assert len(events) == 1
        assert len(records) == 1
        assert records[0].result["result"] == first.json()


async def test_concurrent_reused_key_with_different_payload_has_one_winner(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    request_id = str(uuid4())

    def request_payload(label: str) -> dict[str, object]:
        return _mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_name_operation(task.key, label)],
            client_request_id=request_id,
            version_label="Concurrent differing payload",
        )

    responses = await asyncio.wait_for(
        asyncio.gather(
            client.post(
                f"{_definition_path(project, imported)}/normative/operations",
                headers=auth,
                json=request_payload("Winner A"),
            ),
            client.post(
                f"{_definition_path(project, imported)}/normative/operations",
                headers=auth,
                json=request_payload("Winner B"),
            ),
        ),
        timeout=30,
    )
    assert sorted(item.status_code for item in responses) == [200, 409]
    rejected = next(item for item in responses if item.status_code == 409)
    accepted = next(item for item in responses if item.status_code == 200)
    assert rejected.json()["detail"]["code"] == "bpmn_idempotency_key_reused"
    result = BpmnNormativeMutationResultV1.model_validate(accepted.json())
    assert result.definition_revision == authority.definition_revision + 1
    assert result.board_revision == authority.board_revision + 1

    async with SessionLocal() as session:
        versions = list(await session.scalars(
            select(ProjectVersion).where(
                ProjectVersion.project_id == UUID(project["id"]),
                ProjectVersion.label == "Concurrent differing payload",
            )
        ))
        events = list(await session.scalars(
            select(ProjectAuditEvent).where(
                ProjectAuditEvent.project_id == UUID(project["id"]),
                ProjectAuditEvent.request_id == request_id,
            )
        ))
        records = list(await session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.request_id == request_id,
                IdempotencyRecord.operation_type
                == "bpmn_normative_operations_v1",
            )
        ))
        assert len(versions) == 1
        assert len(events) == 1
        assert len(records) == 1
        assert records[0].result["result"] == accepted.json()


async def test_oversized_raw_body_is_rejected_before_any_write(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers={**auth, "content-type": "application/json"},
        content=b"{" + (b"x" * MAX_NORMATIVE_PUBLIC_BATCH_BYTES),
    )
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == (
        "bpmn_normative_request_too_large"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_invalid_request_diagnostics_are_sanitized_and_bounded(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[{} for _ in range(256)],
        ),
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "bpmn_normative_request_invalid"
    assert detail["error_count"] >= 256
    assert len(detail["errors"]) == 16
    assert len(response.content) < 16_384
    assert all(
        set(item) <= {"loc", "type", "msg"}
        for item in detail["errors"]
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_stalled_post_commit_broadcast_is_bounded_and_replay_is_silent(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    process = next(
        item for item in authority.occurrences if item.xml_id == "Process"
    )
    request_id = str(uuid4())
    payload = _mutation_payload(
        board=board,
        imported=imported,
        authority=authority,
        operations=[_scalar_attribute_operation(
            process.key,
            local_name="isExecutable",
            lexical="true",
        )],
        client_request_id=request_id,
        version_label="Bounded broadcast",
    )

    from app.routers import bpmn_io

    broadcast_calls = 0

    async def stalled_broadcast(*_args: object, **_kwargs: object) -> None:
        nonlocal broadcast_calls
        broadcast_calls += 1
        await asyncio.Event().wait()

    monkeypatch.setattr(bpmn_io.connections, "broadcast", stalled_broadcast)
    loop = asyncio.get_running_loop()
    helper_started = loop.time()
    await asyncio.wait_for(
        bpmn_io._bounded_post_commit_broadcast(
            UUID(project["id"]),
            {"type": "timeout-control"},
        ),
        timeout=2.5,
    )
    assert loop.time() - helper_started < 2.0
    assert broadcast_calls == 1
    broadcast_calls = 0

    started = loop.time()
    accepted = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=payload,
    )
    elapsed = loop.time() - started
    assert accepted.status_code == 200, accepted.text
    assert elapsed < 10.0
    assert broadcast_calls == 1

    after_commit = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    replay_started = loop.time()
    replay = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=payload,
    )
    replay_elapsed = loop.time() - replay_started
    assert replay.status_code == 200, replay.text
    assert replay.json() == accepted.json()
    assert replay_elapsed < 1.0
    assert broadcast_calls == 1
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == after_commit


async def test_normalized_no_effect_is_rejected_without_any_durable_claim(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_name_operation(task.key, "Do work")],
        ),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == (
        "normative_operation_batch_no_effect"
    )
    assert [
        item["code"]
        for item in response.json()["detail"]["diagnostics"]
    ] == ["normative_operation_batch_no_effect"]
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_semantic_only_commit_preserves_ui_and_financial_control_state(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    process_id = UUID(imported["process_id"])
    async with SessionLocal() as session:
        process_node = await session.get(CanvasNode, process_id)
        assert process_node is not None
        all_nodes = list(await session.scalars(
            select(CanvasNode).where(
                CanvasNode.board_id == UUID(board["id"]),
                CanvasNode.deleted_at.is_(None),
            )
        ))
        task_node = next(item for item in all_nodes if item.node_type == "bpmnTask")
        edge = await session.scalar(
            select(CanvasEdge).options(undefer("*"))
            .where(
                CanvasEdge.board_id == UUID(board["id"]),
                CanvasEdge.deleted_at.is_(None),
            )
            .order_by(CanvasEdge.id)
        )
        assert edge is not None
        assert task_node.model_object_id is not None
        task_model = await session.get(ModelObject, task_node.model_object_id)
        assert task_model is not None

        process_node.style = {
            **(process_node.style or {}),
            "clientOutline": "violet",
        }
        process_node.label = {
            **(process_node.label or {}),
            "clientCollapsed": True,
        }
        process_node.payload = {
            **(process_node.payload or {}),
            "client_ui_note": "preserve me",
            "bpmn_financial_controls_access": {
                "enabled": False,
                "authorized_user_ids": [],
            },
            "bpmnControlsAccess": {
                "enabled": False,
                "authorizedUserIds": [],
            },
        }
        # Keep the fixture's nested canvas items on their process layer.
        for item in await session.scalars(select(CanvasNode).where(CanvasNode.board_id == UUID(board["id"]))):
            item.layer_index = 37
        process_node.layer_index = 37
        process_node.locked = True
        process_node.hidden = True
        task_node.style = {
            **(task_node.style or {}),
            "clientBadge": "manual-review",
        }
        task_node.label = {
            **(task_node.label or {}),
            "clientFontScale": 1.25,
        }
        task_node.payload = {
            **(task_node.payload or {}),
            "client_annotation": {"owner": "finance"},
        }
        task_model.metadata_values = {
            **(task_model.metadata_values or {}),
            "client_catalogue_tag": "controlled",
        }
        edge.style = {
            **(edge.style or {}),
            "clientDashOffset": 7,
        }
        await session.commit()
        task_id = task_node.id
        task_model_id = task_model.id
        edge_id = edge.id

    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    process = next(
        item for item in authority.occurrences if item.xml_id == "Process"
    )
    projection_before = await _stored_projection_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_attribute_operation(
                process.key,
                local_name="isExecutable",
                lexical="true",
            )],
        ),
    )
    assert response.status_code == 200, response.text
    result = BpmnNormativeMutationResultV1.model_validate(response.json())
    assert result.canvas_changed is False
    assert await _stored_projection_state(
        project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"],
    ) == projection_before


    async with SessionLocal() as session:
        process_node = await session.get(CanvasNode, process_id)
        task_node = await session.get(CanvasNode, task_id)
        task_model = await session.get(ModelObject, task_model_id)
        edge = await session.get(CanvasEdge, edge_id)
        assert process_node is not None
        assert task_node is not None
        assert task_model is not None
        assert edge is not None
        assert process_node.style["clientOutline"] == "violet"
        assert process_node.label["clientCollapsed"] is True
        assert process_node.payload["client_ui_note"] == "preserve me"
        assert process_node.payload["bpmn_financial_controls_access"] == {
            "enabled": False,
            "authorized_user_ids": [],
        }
        assert process_node.payload["bpmnControlsAccess"] == {
            "enabled": False,
            "authorizedUserIds": [],
        }
        assert process_node.layer_index == 37
        assert process_node.locked is True
        assert process_node.hidden is True
        assert task_node.style["clientBadge"] == "manual-review"
        assert task_node.label["clientFontScale"] == 1.25
        assert task_node.payload["client_annotation"] == {"owner": "finance"}
        assert task_model.metadata_values["client_catalogue_tag"] == (
            "controlled"
        )
        assert edge.style["clientDashOffset"] == 7


async def test_non_bpmn_relationship_is_ignored_and_preserved_by_graph_commit(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        nodes = list(await session.scalars(
            select(CanvasNode).where(
                CanvasNode.board_id == UUID(board["id"]),
                CanvasNode.deleted_at.is_(None),
            )
        ))
        start = next(
            item for item in nodes
            if (item.payload or {}).get("bpmn_semantic_key") == "Start"
        )
        activity = next(
            item for item in nodes
            if (item.payload or {}).get("bpmn_semantic_key") == "Activity"
        )

    relationship_id = uuid4()
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": imported["board_revision"],
            "operations": [{
                "entity": "edge",
                "action": "create",
                "id": str(relationship_id),
                "data": {
                    "source_node_id": str(start.id),
                    "target_node_id": str(activity.id),
                    "source": {},
                    "target": {},
                    "waypoints": [],
                    "routing": "smoothstep",
                    "style": {"evidenceRelationship": True},
                    "label": "Evidence link",
                    "directed": False,
                    "rewirable": True,
                    "sort_order": 99,
                },
            }],
        },
    )
    assert created.status_code == 200, created.text

    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    assert authority.board_revision == imported["board_revision"] + 1
    process = next(
        item for item in authority.occurrences if item.xml_id == "Process"
    )
    projection_before = await _stored_projection_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_attribute_operation(
                process.key,
                local_name="isExecutable",
                lexical="true",
            )],
        ),
    )
    assert committed.status_code == 200, committed.text
    result = BpmnNormativeMutationResultV1.model_validate(committed.json())
    assert result.canvas_changed is False
    assert await _stored_projection_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == projection_before
    async with SessionLocal() as session:
        relationship = await session.get(CanvasEdge, relationship_id)
        assert relationship is not None
        assert relationship.deleted_at is None
        assert relationship.style == {"evidenceRelationship": True}
        assert relationship.revision == 0


async def test_complete_canvas_delete_removes_governed_bpmn_process_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    board_id = UUID(board["id"])
    async with SessionLocal() as session:
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        process = next(node for node in nodes if node.id == UUID(imported["process_id"]))
        owned_model_object_ids = {
            item.model_object_id
            for item in [*nodes, *edges]
            if item.model_object_id is not None
        }

    incomplete = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": imported["board_revision"],
            "operations": [{
                "entity": "node",
                "action": "delete",
                "id": str(process.id),
            }],
        },
    )
    assert incomplete.status_code == 422, incomplete.text
    assert incomplete.json()["detail"]["code"] == "canvas_parent_delete_requires_descendants"

    nodes_by_id = {node.id: node for node in nodes}

    def depth(node: CanvasNode) -> int:
        value = 0
        parent_id = node.parent_node_id
        while parent_id in nodes_by_id:
            value += 1
            parent_id = nodes_by_id[parent_id].parent_node_id
        return value

    operations = [
        *[
            {"entity": "edge", "action": "delete", "id": str(edge.id)}
            for edge in edges
        ],
        *[
            {"entity": "node", "action": "delete", "id": str(node.id)}
            for node in sorted(nodes, key=depth, reverse=True)
        ],
    ]
    deleted = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": imported["board_revision"],
            "operations": operations,
        },
    )
    assert deleted.status_code == 200, deleted.text
    assert set(deleted.json()["deletedIds"]) == {
        operation["id"] for operation in operations
    }

    async with SessionLocal() as session:
        assert await session.get(BpmnDefinition, UUID(imported["definition_id"])) is None
        assert not list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        assert not list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        remaining_model_objects = set(await session.scalars(select(ModelObject.id).where(
            ModelObject.id.in_(owned_model_object_ids),
            ModelObject.deleted_at.is_(None),
        )))
        assert remaining_model_objects == set()


async def test_board_delete_retires_governed_bpmn_process_atomically(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    board_id = UUID(board["id"])
    async with SessionLocal() as session:
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        owned_model_object_ids = {
            item.model_object_id
            for item in [*nodes, *edges]
            if item.model_object_id is not None
        }

    deleted = await client.delete(f"/api/v1/boards/{board['id']}", headers=auth)
    assert deleted.status_code == 204, deleted.text
    boards = (await client.get(
        f"/api/v1/projects/{project['id']}/boards",
        headers=auth,
    )).json()
    assert board["id"] not in {item["id"] for item in boards}

    async with SessionLocal() as session:
        stored_board = await session.get(Board, board_id)
        assert stored_board is not None and stored_board.deleted_at is not None
        assert await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        ) is None
        remaining_model_objects = set(await session.scalars(select(ModelObject.id).where(
            ModelObject.id.in_(owned_model_object_ids),
            ModelObject.deleted_at.is_(None),
        )))
        assert remaining_model_objects == set()


async def test_recursive_board_folder_delete_retires_governed_bpmn_process(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    folder = (await client.post(
        f"/api/v1/projects/{project['id']}/board-folders",
        headers=auth,
        json={"name": "Governed maps"},
    )).json()
    moved = await client.patch(
        f"/api/v1/boards/{board['id']}",
        headers=auth,
        json={"folder_id": folder["id"]},
    )
    assert moved.status_code == 200, moved.text

    deleted = await client.delete(
        f"/api/v1/projects/{project['id']}/board-folders/{folder['id']}?recursive=true",
        headers=auth,
    )
    assert deleted.status_code == 204, deleted.text

    async with SessionLocal() as session:
        stored_board = await session.get(Board, UUID(board["id"]))
        assert stored_board is not None and stored_board.deleted_at is not None
        assert await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        ) is None


async def test_cross_process_bpmn_flow_is_rejected_and_detected_as_drift(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        activity = await session.scalar(
            select(CanvasNode).where(
                CanvasNode.board_id == UUID(board["id"]),
                CanvasNode.deleted_at.is_(None),
                CanvasNode.node_type == "bpmnTask",
            )
        )
        assert activity is not None

    external_id = uuid4()
    external = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": imported["board_revision"],
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": str(external_id),
                "data": {
                    "node_type": "rect",
                    "x": 900,
                    "y": 100,
                    "width": 160,
                    "height": 80,
                    "style": {},
                    "label": {"text": "Outside process"},
                    "payload": {},
                },
            }],
        },
    )
    assert external.status_code == 200, external.text
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )

    before_rejected = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    rejected_edge_id = uuid4()
    rejected = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": authority.board_revision,
            "operations": [{
                "entity": "edge",
                "action": "create",
                "id": str(rejected_edge_id),
                "data": {
                    "source_node_id": str(activity.id),
                    "target_node_id": str(external_id),
                    "source": {},
                    "target": {},
                    "waypoints": [],
                    "routing": "smoothstep",
                    "style": {
                        "bpmnFlow": True,
                        "bpmnFlowKind": "sequence",
                        "bpmn_semantic_key": "CrossingFlow",
                    },
                    "label": "",
                    "directed": True,
                    "rewirable": True,
                },
            }],
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["detail"]["code"] == "normative_graph_patch_required"
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before_rejected

    tampered_edge_id = uuid4()
    async with SessionLocal() as session:
        session.add(CanvasEdge(
            id=tampered_edge_id,
            board_id=UUID(board["id"]),
            source_node_id=activity.id,
            target_node_id=external_id,
            source={},
            target={},
            waypoints=[],
            routing="smoothstep",
            style={
                "bpmnFlow": True,
                "bpmnFlowKind": "sequence",
                "bpmn_semantic_key": "CrossingFlow",
            },
            label="",
            directed=True,
            rewirable=True,
            sort_order=999,
        ))
        await session.commit()

    tampered_state = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    drifted_read = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
        },
    )
    assert drifted_read.status_code == 422, drifted_read.text
    assert drifted_read.json()["detail"]["code"] == (
        "bpmn_canvas_flow_scope_invalid"
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    drifted_mutation = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_name_operation(task.key, "Must not persist")],
        ),
    )
    assert drifted_mutation.status_code == 422, drifted_mutation.text
    assert drifted_mutation.json()["detail"]["code"] == (
        "bpmn_canvas_flow_scope_invalid"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == tampered_state


async def test_stale_validated_version_pointer_fails_closed_and_is_atomic(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    process = next(
        item for item in authority.occurrences if item.xml_id == "Process"
    )
    committed = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_attribute_operation(
                process.key,
                local_name="isExecutable",
                lexical="true",
            )],
        ),
    )
    assert committed.status_code == 200, committed.text
    current_result = BpmnNormativeMutationResultV1.model_validate(
        committed.json()
    )
    _response, current = await _authority_page(
        client, auth, project, board, imported
    )

    async with SessionLocal() as session:
        definition = await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        )
        assert definition is not None
        assert definition.validated_version_id == current_result.current_version_id
        assert UUID(imported["current_version_id"]) != current_result.current_version_id
        definition.validated_version_id = UUID(imported["current_version_id"])
        await session.commit()

    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    drifted_read = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
        },
    )
    assert drifted_read.status_code == 422, drifted_read.text
    assert drifted_read.json()["detail"]["code"] == (
        "bpmn_normative_authority_drift"
    )

    task = next(item for item in current.occurrences if item.xml_id == "Activity")
    drifted_mutation = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=current,
            operations=[_scalar_name_operation(task.key, "Must not persist")],
        ),
    )
    assert drifted_mutation.status_code == 422, drifted_mutation.text
    assert drifted_mutation.json()["detail"]["code"] == (
        "bpmn_normative_authority_drift"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_corrupt_validated_version_artifact_fails_closed_and_is_atomic(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    async with SessionLocal() as session:
        definition = await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        )
        assert definition is not None
        assert definition.validated_version_id is not None
        artifact = await session.scalar(
            select(ProjectVersionArtifact).where(
                ProjectVersionArtifact.version_id
                == definition.validated_version_id
            )
        )
        assert artifact is not None
        artifact.checksum = "0" * 64
        await session.commit()

    corrupted = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    read = await client.get(
        f"{_definition_path(project, imported)}/normative/authority",
        headers=auth,
        params={
            "board_id": board["id"],
            "process_id": imported["process_id"],
        },
    )
    assert read.status_code == 422, read.text
    assert read.json()["detail"]["code"] == "bpmn_normative_authority_drift"

    mutation = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_name_operation(task.key, "Must not persist")],
        ),
    )
    assert mutation.status_code == 422, mutation.text
    assert mutation.json()["detail"]["code"] == (
        "bpmn_normative_authority_drift"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == corrupted


@pytest.mark.parametrize("fault_target", ("version", "sequence"))
async def test_injected_post_projection_fault_rolls_back_every_resource(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    fault_target: str,
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    from app.bpmn import normative_authoring_service

    async def injected_fault(*_args: object, **_kwargs: object) -> None:
        raise BpmnDomainError(
            "bpmn_normative_fault_injected",
            f"Injected {fault_target} failure",
        )

    monkeypatch.setattr(
        normative_authoring_service,
        "create_project_version" if fault_target == "version" else "next_project_sequence",
        injected_fault,
    )
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=_mutation_payload(
            board=board,
            imported=imported,
            authority=authority,
            operations=[_scalar_name_operation(task.key, "Must roll back")],
            version_label=f"Injected {fault_target}",
        ),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == (
        "bpmn_normative_fault_injected"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_governed_bpmn_board_can_be_duplicated_as_an_independent_copy(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    options = await client.get(
        f"/api/v1/boards/{board['id']}/duplicate-options", headers=auth,
    )
    assert options.status_code == 200, options.text
    assert options.json()["processes"] == [{
        "id": imported["process_id"],
        "name": "Normative authoring",
        "governed": True,
    }]
    independent_copy = await client.post(
        f"/api/v1/boards/{board['id']}/duplicate",
        headers=auth,
        json={"bpmn_mode": "independent"},
    )
    assert independent_copy.status_code == 201, independent_copy.text
    copied_snapshot = (await client.get(
        f"/api/v1/boards/{independent_copy.json()['id']}/snapshot", headers=auth,
    )).json()
    copied_process = next(
        node for node in copied_snapshot["nodes"]
        if node["node_type"] == "bpmnContainer"
    )
    assert copied_process["id"] != imported["process_id"]
    async with SessionLocal() as session:
        copied_definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.process_model_object_id == UUID(copied_process["model_object_id"]),
        ))
        assert copied_definition is not None
        assert copied_definition.validated_version_id is None
        assert copied_definition.validation_report["canvas_state"]["board_id"] == independent_copy.json()["id"]


async def test_duplicate_live_definition_projection_is_rejected_by_api_and_database(
    client: AsyncClient,
    auth: dict[str, str],
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    second_board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={
            "project_id": project["id"],
            "name": "Ambiguous projection",
        },
    )
    assert second_board_response.status_code == 201, second_board_response.text
    second_board = second_board_response.json()

    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    async with SessionLocal() as session:
        definition = await session.get(
            BpmnDefinition,
            UUID(imported["definition_id"]),
        )
        assert definition is not None
        process_model_object_id = definition.process_model_object_id

    duplicate_id = uuid4()
    public_duplicate = await client.post(
        f"/api/v1/boards/{second_board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": second_board["revision"],
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": str(duplicate_id),
                "data": {
                    "node_type": "bpmnContainer",
                    "model_object_id": str(process_model_object_id),
                    "x": 0,
                    "y": 0,
                    "width": 720,
                    "height": 360,
                    "style": {},
                    "label": {"text": "Duplicate projection"},
                    "payload": {
                        "bpmn_kind": "container",
                        "bpmn_semantic_key": "Process",
                        "bpmn_process_container_id": str(duplicate_id),
                    },
                },
            }],
        },
    )
    assert public_duplicate.status_code == 422, public_duplicate.text
    assert public_duplicate.json()["detail"]["code"] == (
        "bpmn_definition_projection_ambiguous"
    )
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before

    database_duplicate_id = uuid4()
    async with SessionLocal() as session:
        session.add(CanvasNode(
            id=database_duplicate_id,
            board_id=UUID(second_board["id"]),
            model_object_id=process_model_object_id,
            node_type="bpmnContainer",
            x=0,
            y=0,
            width=720,
            height=360,
            style={},
            label={"text": "Duplicate projection"},
            payload={
                "bpmn_kind": "container",
                "bpmn_semantic_key": "Process",
                "bpmn_process_container_id": str(database_duplicate_id),
            },
            sort_order=0,
        ))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before

    # Both prevention layers leave the sole governed projection usable.
    _response, after = await _authority_page(
        client, auth, project, board, imported
    )
    assert after.graph_sha256 == authority.graph_sha256


@pytest.mark.parametrize(
    ("conflict", "expected_code"),
    (
        ("definition", "bpmn_definition_revision_conflict"),
        ("board", "stale_board_revision"),
        ("graph", "bpmn_normative_graph_conflict"),
    ),
)
async def test_normative_mutation_independent_cas_conflicts_roll_back_every_resource(
    client: AsyncClient,
    auth: dict[str, str],
    conflict: str,
    expected_code: str,
) -> None:
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(
        client, auth, project, board, imported
    )
    task = next(
        item for item in authority.occurrences if item.xml_id == "Activity"
    )
    payload = _mutation_payload(
        board=board,
        imported=imported,
        authority=authority,
        operations=[_scalar_name_operation(task.key, f"Rejected {conflict}")],
    )
    if conflict == "definition":
        payload["expected_definition_revision"] = authority.definition_revision + 1
    elif conflict == "board":
        payload["expected_board_revision"] = authority.board_revision + 1
    else:
        payload["expected_graph_sha256"] = "0" * 64

    before = await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    )
    response = await client.post(
        f"{_definition_path(project, imported)}/normative/operations",
        headers=auth,
        json=payload,
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == expected_code
    assert await _stored_mutation_state(
        project_id=project["id"],
        board_id=board["id"],
        definition_id=imported["definition_id"],
    ) == before


async def test_edit_element_bootstraps_legacy_authority_without_validated_version(client, auth):
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        definition.validated_version_id = None
        await session.commit()
    _response, authority = await _authority_page(client, auth, project, board, imported)
    response = await client.post(f"{_definition_path(project, imported)}/normative/operations", headers=auth,
        json=_mutation_payload(board=board, imported=imported, authority=authority, operations=[{
            "kind": "edit_element", "semantic_node_key": "Activity", "node_type": "bpmnTask", "name": "Legacy edit saved", "subtype": "task",
        }]))
    assert response.status_code == 200, response.text
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        assert definition.validated_version_id is not None
        assert "Legacy edit saved" in definition.canonical_xml


async def test_move_di_shape_persists_layout_advisories_for_later_validation(client, auth):
    project, board, imported = await _import_definition(client, auth)
    _response, authority = await _authority_page(client, auth, project, board, imported)
    response = await client.post(f"{_definition_path(project, imported)}/normative/operations", headers=auth,
        json=_mutation_payload(board=board, imported=imported, authority=authority, operations=[{
            "kind": "move_di_shape", "semantic_node_key": "Activity", "x": 105, "y": 125, "width": 100, "height": 80, "target_lane_key": None,
        }]))
    assert response.status_code == 200, response.text
    async with SessionLocal() as session:
        node = await session.scalar(select(CanvasNode).where(CanvasNode.board_id == UUID(board["id"]), CanvasNode.payload["bpmn_semantic_key"].as_string() == "Activity"))
        assert (node.x, node.y) == (105, 125)
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        reports = [definition.validation_report.get(key) or {} for key in ("pre_validation", "post_validation", "xml_validation")]
        findings = [finding for report in reports for finding in report.get("findings", [])]
        assert definition.validation_report["layout_validation"]["status"] == "pending"
        # Full layout review is explicit. It still finds the overlap without
        # undoing the draft that was just saved.
        from app.bpmn.service import _load_canvas_state, _post_report
        from app.models import Board
        saved_board = await session.get(Board, UUID(board["id"]))
        state = await _load_canvas_state(session, board=saved_board, process_id=UUID(imported["process_id"]))
        review = _post_report(state.document, state.process, state.nodes_by_key, state.edges_by_key)
        assert any(f.code in {"node_overlap", "di_shape_overlap"} for f in review.findings)


async def test_connector_label_edits_round_trip_and_keep_canonical_authority(client, auth):
    project, board, imported = await _import_definition(client, auth)
    path = f"{_definition_path(project, imported)}/normative/operations"
    for name in ("Approved by reviewer", "Révision & approval", ""):
        _response, authority = await _authority_page(client, auth, project, board, imported)
        result = await client.post(path, headers=auth, json=_mutation_payload(
            board=board, imported=imported, authority=authority,
            operations=[{"kind": "edit_flow_label", "semantic_edge_key": "Flow_1", "name": name}],
        ))
        assert result.status_code == 200, result.text
        async with SessionLocal() as session:
            definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
            assert definition is not None
            flow = next(f for f in definition.semantic_document["flows"] if f["key"] == "Flow_1")
            assert flow["name"] == name
            edge = await session.scalar(select(CanvasEdge).where(CanvasEdge.board_id == UUID(board["id"]), CanvasEdge.deleted_at.is_(None), CanvasEdge.label == name))
            assert edge is not None
    # The next independent edit must use the exact authority returned after a
    # connector edit, including source receipts and immutable version evidence.
    _response, authority = await _authority_page(client, auth, project, board, imported)
    result = await client.post(path, headers=auth, json=_mutation_payload(
        board=board, imported=imported, authority=authority,
        operations=[{"kind": "edit_element", "semantic_node_key": "Activity", "node_type": "bpmnTask", "name": "Next edit", "subtype": "task"}],
    ))
    assert result.status_code == 200, result.text

async def test_repeated_geometry_edit_preserves_other_rows_and_next_save_authority(client, auth):
    project, board, imported = await _import_definition(client, auth)
    async with SessionLocal() as session:
        nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == UUID(board['id']))))
        untouched = {str(n.id): (n.revision, n.x, n.y, n.sort_order) for n in nodes if (n.payload or {}).get('bpmn_semantic_key') in {'Start', 'End'}}
    for x, y in ((250, 108), (260, 118), (240, 98)):
        _, authority = await _authority_page(client, auth, project, board, imported)
        response = await client.post(f'{_definition_path(project, imported)}/normative/operations', headers=auth, json=_mutation_payload(
            board=board, imported=imported, authority=authority, operations=[{'kind': 'move_di_shape', 'semantic_node_key': 'Activity', 'x': x, 'y': y, 'width': 100, 'height': 80, 'target_lane_key': None}]))
        assert response.status_code == 200, response.text
        assert {edge["style"]["bpmn_semantic_key"] for edge in response.json()["changed_edges"]} == {"Flow_1", "Flow_2"}
        async with SessionLocal() as session:
            nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == UUID(board['id']))))
            for n in nodes:
                if str(n.id) in untouched:
                    assert (n.revision, n.x, n.y, n.sort_order) == untouched[str(n.id)]
            edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == UUID(board['id']))))
            by_key = {(e.style or {}).get('bpmn_semantic_key'): e for e in edges}
            assert by_key['Flow_1'].target['x'] == x
            assert by_key['Flow_2'].source['x'] == x + 100
            assert all(len(e.waypoints) <= 2 for e in edges)  # at most four points including endpoints
            definition = await session.get(BpmnDefinition, UUID(imported['definition_id']))
            from app.bpmn.schemas import BpmnProcessDocument
            from app.bpmn.standard_import import project_bpmn_normative_document, normative_native_projection_equivalent
            saved = BpmnProcessDocument.model_validate(definition.semantic_document)
            assert normative_native_projection_equivalent(saved, project_bpmn_normative_document(saved.normative_document).document)


@pytest.mark.parametrize(("node_type", "subtype", "warning"), [
    ("bpmnStartEvent", "", "start_has_incoming_sequence"),
    ("bpmnEndEvent", "", "end_has_outgoing_sequence"),
    ("bpmnGateway", "event_based", "event_based_gateway_target_invalid"),
])
async def test_connected_type_changes_save_as_drafts_and_can_be_repaired(client, auth, node_type, subtype, warning):
    project, board, imported = await _import_definition(client, auth)
    path = f"{_definition_path(project, imported)}/normative/operations"
    for kind, selected_subtype in [(node_type, subtype), ("bpmnTask", "task")]:
        _, authority = await _authority_page(client, auth, project, board, imported)
        response = await client.post(path, headers=auth, json=_mutation_payload(
            board=board, imported=imported, authority=authority,
            operations=[{"kind": "edit_element", "semantic_node_key": "Activity", "node_type": kind, "subtype": selected_subtype, "name": "Editable draft"}],
        ))
        assert response.status_code == 200, response.text
        async with SessionLocal() as session:
            definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
            nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == UUID(board["id"]), CanvasNode.deleted_at.is_(None))))
            node = next(n for n in nodes if (n.payload or {}).get("bpmn_semantic_key") == "Activity")
            assert node.node_type == kind
            findings = [f for phase in ("pre_validation", "post_validation", "xml_validation") for f in definition.validation_report[phase]["findings"]]
            relevant = [f for f in findings if f["code"] == warning]
            if kind == node_type:
                assert relevant and all(f["severity"] == "warning" for f in relevant)
            else:
                assert not relevant
            # A type transition must not remove the existing connectors.
            edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == UUID(board["id"]), CanvasEdge.deleted_at.is_(None))))
            assert len(edges) == 2


@pytest.mark.parametrize("geometry", [False, True])
async def test_deferred_storage_boundary_rolls_back_the_entire_edit(client, auth, monkeypatch, geometry):
    import app.bpmn.service as service
    project, board, imported = await _import_definition(client, auth)
    _, authority = await _authority_page(client, auth, project, board, imported)
    before = await _stored_mutation_state(project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"])
    monkeypatch.setattr(service, "MAX_NORMATIVE_PERSISTED_BYTES", 1)
    operation = {"kind": "move_di_shape", "semantic_node_key": "Activity", "x": 280, "y": 108, "width": 100, "height": 80, "target_lane_key": None} if geometry else {"kind": "edit_element", "semantic_node_key": "Activity", "node_type": "bpmnTask", "name": "Must not persist", "subtype": "task"}
    response = await client.post(f"{_definition_path(project, imported)}/normative/operations", headers=auth, json=_mutation_payload(board=board, imported=imported, authority=authority, operations=[operation]))
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "normative_graph_storage_limit_exceeded"
    after = await _stored_mutation_state(project_id=project["id"], board_id=board["id"], definition_id=imported["definition_id"])
    assert after == before


async def test_small_edit_receipt_tracks_current_catalogue_and_next_save(client, auth):
    from app.models import ModelObject
    project, board, imported = await _import_definition(client, auth)
    path = f"{_definition_path(project, imported)}/normative/operations"
    for name in ("Reviewer changed this", "Révision 日本語"):
        _, authority = await _authority_page(client, auth, project, board, imported)
        response = await client.post(path, headers=auth, json=_mutation_payload(
            board=board, imported=imported, authority=authority,
            operations=[{"kind": "edit_element", "semantic_node_key": "Activity", "node_type": "bpmnTask", "subtype": "task", "name": name}],
        ))
        assert response.status_code == 200, response.text
        async with SessionLocal() as session:
            nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == UUID(board["id"]), CanvasNode.deleted_at.is_(None))))
            node = next(n for n in nodes if (n.payload or {}).get("bpmn_semantic_key") == "Activity")
            catalogue = await session.get(ModelObject, node.model_object_id)
            assert catalogue.name == name
        # This read independently checks the exact canvas/catalogue/version
        # receipt; a stale read snapshot must never become saved authority.
        followup, _ = await _authority_page(client, auth, project, board, imported)
        assert followup.status_code == 200, followup.text


async def test_bpmn_checkpoint_preserves_binding_for_the_next_edit(client, auth, monkeypatch):
    from app import project_versions as history
    from app.models import ProjectVersion, ProjectVersionArtifact
    project, board, imported = await _import_definition(client, auth)
    monkeypatch.setattr(history, "SNAPSHOT_CHAIN_CAP", 1)
    path = f"{_definition_path(project, imported)}/normative/operations"
    for name in ("Checkpoint edit", "Révision 日本語"):
        _, authority = await _authority_page(client, auth, project, board, imported)
        response = await client.post(path, headers=auth, json=_mutation_payload(
            board=board, imported=imported, authority=authority,
            operations=[{"kind": "edit_element", "semantic_node_key": "Activity", "node_type": "bpmnTask", "subtype": "task", "name": name}],
        ))
        assert response.status_code == 200, response.text
        async with SessionLocal() as session:
            definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
            version = await session.get(ProjectVersion, definition.validated_version_id)
            artifact = await session.scalar(select(ProjectVersionArtifact).where(ProjectVersionArtifact.version_id == version.id))
            assert version.artifact_kind == "snapshot" and version.chain_length == 0
            evidence = history.artifact_integrity_evidence(artifact)
            assert evidence["kind"] == "bpmn_normative_binding.v2"
            assert evidence["definition_id"] == imported["definition_id"]
        followup, _ = await _authority_page(client, auth, project, board, imported)
        assert followup.status_code == 200, followup.text
