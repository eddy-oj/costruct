from __future__ import annotations

import asyncio
import hashlib
import json
import xml.etree.ElementTree as ET
from copy import deepcopy
from uuid import UUID, uuid4

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.main import app
from app.mcp_bpmn import MAX_MCP_BPMN_XML_BYTES, MCP_BPMN_MARKER_KEY
from app.models import (
    BpmnDefinition,
    Board,
    CanvasEdge,
    CanvasNode,
    ModelObject,
    ProjectAuditEvent,
    ProjectVersion,
)
from test_api import enable_team_collaboration
from test_content_access import register_member


VALID_BPMN = '''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI" targetNamespace="urn:mcp:test">
 <bpmn:process id="Process_MCP" name="MCP governed process" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/>
  <bpmn:task id="Task" name="Do governed work"/>
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="Flow_1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="Flow_2" sourceRef="Task" targetRef="End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram_MCP"><bpmndi:BPMNPlane id="Plane_MCP" bpmnElement="Process_MCP">
  <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start"><dc:Bounds x="100" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="Shape_Task" bpmnElement="Task"><dc:Bounds x="220" y="98" width="120" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="Shape_End" bpmnElement="End"><dc:Bounds x="420" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="Edge_1" bpmnElement="Flow_1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="Edge_2" bpmnElement="Flow_2"><di:waypoint x="340" y="138"/><di:waypoint x="420" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def create_project(client: AsyncClient, auth: dict[str, str], name: str = "BPMN MCP project") -> dict:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": name, "description": "Canonical MCP import tests"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_token(
    client: AsyncClient,
    auth: dict[str, str],
    project_id: str,
    *,
    access_level: str,
    capabilities: list[str] | None,
) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/mcp-tokens",
        headers=auth,
        json={
            "name": f"BPMN {access_level}",
            "access_level": access_level,
            "capabilities": capabilities,
            "expires_in_days": 30,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def mcp_session(project_id: str, token: str):
    http_client = AsyncClient(
        transport=ASGITransport(app=app),
        headers={"Authorization": f"Bearer {token}"},
    )
    return http_client, streamable_http_client(
        f"http://localhost:8000/mcp/{project_id}/mcp",
        http_client=http_client,
    )


async def preview(session: ClientSession, xml: str = VALID_BPMN) -> dict:
    result = await session.call_tool("preview_canonical_bpmn_import", {"xml": xml})
    assert not result.isError, result.content
    return result.structuredContent


def import_args(preview_result: dict, *, idempotency_key: str = "canonical-bpmn-1") -> dict:
    selected = preview_result["selectedView"]
    return {
        "external_key": "clinical-trial-onboarding-v1",
        "board_name": "Clinical trial onboarding",
        "process_xml_id": selected["processXmlId"],
        "diagram_xml_id": selected["diagramXmlId"],
        "view_token": selected["viewToken"],
        "xml": VALID_BPMN,
        "idempotency_key": idempotency_key,
    }


def purchase_threshold_control() -> dict:
    return {
        "element_xml_id": "Task",
        "control_id": "PROC-PURCHASE-APPROVAL-THRESHOLD",
        "control_key": "procurement.purchase.client-approval-threshold",
        "control_version": 1,
        "process_version": "1.0.0",
        "name": "Client-reserved purchase approval threshold",
        "description": (
            "Route an MSP-prepared purchase to an independently authenticated client-business "
            "approver when the configured threshold is met."
        ),
        "owner_label": "Client Governance — Authority Policy — Control Owner",
        "frequency": "Per purchase",
        "risk_level": "high",
        "evidence_url": "https://evidence.example/s05/purchase-threshold",
        "status": "active",
        "key_control": True,
        "control_type": "preventive",
        "execution_type": "automated",
        "assertions": ["authorization", "segregation_of_duties", "threshold_accuracy"],
        "testing_status": "passed",
        "last_tested_date": "2026-08-29",
        "effective_from": "2026-08-29T00:00:00Z",
        "effective_to": "2027-08-29T00:00:00Z",
        "parameter_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "urn:costruct:control:procurement.purchase.client-approval-threshold:1",
            "title": "Purchase approval authority parameters",
            "type": "object",
            "additionalProperties": False,
            "required": [
                "legal_entity_key",
                "purchase_category",
                "threshold_minor_units",
                "currency",
                "threshold_boundary",
            ],
            "properties": {
                "legal_entity_key": {
                    "type": "string",
                    "pattern": "^[a-z0-9-]{1,80}$",
                },
                "purchase_category": {
                    "type": "string",
                    "enum": ["goods", "services"],
                },
                "threshold_minor_units": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 9_000_000_000_000_000,
                },
                "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
                "threshold_boundary": {
                    "type": "string",
                    "enum": ["at_or_above", "above"],
                },
            },
        },
        "parameter_values": {
            "legal_entity_key": "client-reference-legal-entity",
            "purchase_category": "goods",
            "threshold_minor_units": 1_000_000,
            "currency": "GBP",
            "threshold_boundary": "at_or_above",
        },
    }


async def test_bpmn_tool_discovery_and_capability_ceiling(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Invalid BPMN elevation",
            "access_level": "read",
            "capabilities": ["bpmn.propose"],
        },
    )
    assert invalid.status_code == 422

    default_write = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=None,
    )
    assert "bpmn.read" in default_write["capabilities"]
    assert "bpmn.propose" in default_write["capabilities"]
    assert "bpmn.write" not in default_write["capabilities"]

    read = await create_token(
        client,
        auth,
        project["id"],
        access_level="read",
        capabilities=["bpmn.read"],
    )
    http_client, transport = await mcp_session(project["id"], read["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "preview_canonical_bpmn_import",
                    "preview_canonical_bpmn_relocation",
                }

    propose = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["bpmn.propose"],
    )
    http_client, transport = await mcp_session(project["id"], propose["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "import_canonical_bpmn",
                    "relocate_canonical_bpmn",
                }


async def test_bpmn_preview_is_validating_read_only_and_bounded(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="read",
        capabilities=["bpmn.read"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                valid = await preview(session)
                assert valid["validBpmn20Xml"] is True
                assert valid["supported"] is True
                assert valid["selectedView"] == valid["availableViews"][0]
                assert valid["selectedView"]["processXmlId"] == "Process_MCP"
                assert valid["selectedView"]["diagramXmlId"] == "Diagram_MCP"
                assert valid["selectedView"]["viewToken"].startswith("bpmn-view-v1:")
                assert len(valid["semanticSha256"]) == len(valid["diagramSha256"]) == 64
                encoded_valid = json.dumps(valid)
                assert "<bpmn:" not in encoded_valid
                assert "canonicalXml" not in valid
                assert "semanticDocument" not in valid
                assert len(json.dumps(valid).encode()) < 20_000

                invalid = await session.call_tool(
                    "preview_canonical_bpmn_import",
                    {"xml": "<not-bpmn/>", "max_findings": 1, "max_views": 1},
                )
                assert not invalid.isError
                invalid_view = invalid.structuredContent
                assert invalid_view["supported"] is False
                assert invalid_view["blockerCount"] >= 1
                assert len(invalid_view["blockers"]) <= 1
                assert len(invalid_view["availableViews"]) <= 1
                assert len(json.dumps(invalid_view).encode()) < 20_000

                oversized = await session.call_tool(
                    "preview_canonical_bpmn_import",
                    {"xml": " " * (MAX_MCP_BPMN_XML_BYTES + 1)},
                )
                assert oversized.isError
                assert str(MAX_MCP_BPMN_XML_BYTES) in oversized.content[0].text

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(BpmnDefinition.id)).where(
            BpmnDefinition.project_id == project_id,
        )) or 0) == 0


async def test_direct_canonical_bpmn_import_replays_and_rejects_duplicates_and_drift(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                available = await preview(session)
                args = import_args(available)
                first = await session.call_tool("import_canonical_bpmn", args)
                assert not first.isError, first.content
                replay = await session.call_tool("import_canonical_bpmn", args)
                assert replay.structuredContent == first.structuredContent
                created = first.structuredContent
                assert created["externalKey"] == args["external_key"]
                assert created["processXmlId"] == "Process_MCP"
                assert created["boardRevision"] == 1
                assert created["canonicalImportVersionId"]
                assert created["projectVersionId"]
                assert created["projectSequence"] == 1

                changed_key = deepcopy(args)
                changed_key["board_name"] = "Changed request"
                reused = await session.call_tool("import_canonical_bpmn", changed_key)
                assert reused.isError
                assert "different input" in reused.content[0].text

                drift = deepcopy(args)
                drift["idempotency_key"] = "canonical-bpmn-drift"
                drift["xml"] = VALID_BPMN.replace("Do governed work", "Do changed work")
                changed_preview = await preview(session, drift["xml"])
                drift["view_token"] = changed_preview["selectedView"]["viewToken"]
                drifted = await session.call_tool("import_canonical_bpmn", drift)
                assert drifted.isError
                assert "drift" in drifted.content[0].text.casefold()

                duplicate_process = deepcopy(args)
                duplicate_process.update({
                    "external_key": "another-managed-process",
                    "board_name": "Another process board",
                    "idempotency_key": "canonical-bpmn-duplicate-process",
                })
                duplicate = await session.call_tool("import_canonical_bpmn", duplicate_process)
                assert duplicate.isError
                assert "process_xml_id already exists" in duplicate.content[0].text

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        definitions = list(await session.scalars(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
        )))
        assert len(definitions) == 1
        process_object = await session.get(ModelObject, definitions[0].process_model_object_id)
        assert process_object is not None
        marker = process_object.metadata_values[MCP_BPMN_MARKER_KEY]
        assert marker["externalKey"] == "clinical-trial-onboarding-v1"
        assert marker["processXmlId"] == "Process_MCP"
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == project_id,
        )) or 0) == 2
        event_types = set(await session.scalars(select(ProjectAuditEvent.event_type).where(
            ProjectAuditEvent.project_id == project_id,
        )))
        assert "bpmn.mcp_import.committed" in event_types


async def test_direct_canonical_bpmn_successor_preserves_identity_and_checks_predecessor(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Revision checked BPMN successor")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                shifted = ET.fromstring(VALID_BPMN)
                for element in shifted.iter():
                    if "y" in element.attrib:
                        element.set("y", str(float(element.get("y")) + 1600))
                initial_xml = ET.tostring(shifted, encoding="unicode")
                initial_preview = await preview(session, initial_xml)
                created = await session.call_tool(
                    "import_canonical_bpmn", {**import_args(initial_preview), "xml": initial_xml}
                )
                assert not created.isError, created.content
                predecessor = created.structuredContent
                async with SessionLocal() as db:
                    root = await db.get(CanvasNode, UUID(predecessor["processId"]))
                    original_anchor = (root.x, root.y)

                successor_xml = VALID_BPMN.replace("Do governed work", "Do reviewed work")
                successor_preview = await preview(session, successor_xml)
                selected = successor_preview["selectedView"]
                successor_args = {
                    "external_key": predecessor["externalKey"],
                    "board_name": predecessor["boardName"],
                    "process_xml_id": predecessor["processXmlId"],
                    "diagram_xml_id": predecessor["diagramXmlId"],
                    "view_token": selected["viewToken"],
                    "xml": successor_xml,
                    "expected_definition_revision": predecessor["definitionRevision"],
                    "expected_predecessor_semantic_sha256": predecessor["semanticSha256"],
                    "successor_version": "1.1.0",
                    "idempotency_key": "canonical-bpmn-successor-1",
                }
                revised = await session.call_tool("revise_canonical_bpmn", successor_args)
                assert not revised.isError, revised.content
                successor = revised.structuredContent
                assert successor["boardId"] == predecessor["boardId"]
                assert successor["processId"] == predecessor["processId"]
                assert successor["definitionId"] == predecessor["definitionId"]
                assert successor["definitionRevision"] > predecessor["definitionRevision"]
                assert successor["semanticSha256"] != predecessor["semanticSha256"]
                async with SessionLocal() as db:
                    root = await db.get(CanvasNode, UUID(successor["processId"]))
                    assert (root.x, root.y) == original_anchor
                    definition = await db.get(BpmnDefinition, UUID(successor["definitionId"]))
                    assert 'y="1698' in definition.canonical_xml

                replay = await session.call_tool("revise_canonical_bpmn", successor_args)
                assert replay.structuredContent == successor

                stale = deepcopy(successor_args)
                stale["idempotency_key"] = "canonical-bpmn-successor-stale"
                stale_result = await session.call_tool("revise_canonical_bpmn", stale)
                assert stale_result.isError
                assert "predecessor changed" in stale_result.content[0].text

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        event_types = set(await session.scalars(select(ProjectAuditEvent.event_type).where(
            ProjectAuditEvent.project_id == project_id,
        )))
        assert "bpmn.mcp_successor.committed" in event_types


async def test_adopting_an_editor_created_bpmn_process_enables_checked_successors(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Adopt editor-created BPMN")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("import_canonical_bpmn", import_args(await preview(session)))
                assert not created.isError, created.content
                imported = created.structuredContent
                # Editor and REST imports carry no MCP ownership marker.
                async with SessionLocal() as db:
                    definition = await db.get(BpmnDefinition, UUID(imported["definitionId"]))
                    process_object = await db.get(ModelObject, definition.process_model_object_id)
                    metadata = dict(process_object.metadata_values)
                    metadata.pop(MCP_BPMN_MARKER_KEY)
                    process_object.metadata_values = metadata
                    before_xml = definition.canonical_xml
                    before_revision = definition.revision
                    await db.commit()

                adopt_args = {
                    "external_key": "adopted-editor-process",
                    "board_id": imported["boardId"],
                    "definition_id": imported["definitionId"],
                    "process_xml_id": "Process_MCP",
                    "expected_definition_revision": before_revision,
                    "idempotency_key": "adopt-editor-process-1",
                }
                wrong_process = await session.call_tool(
                    "adopt_canonical_bpmn",
                    {**adopt_args, "process_xml_id": "Process_Other", "idempotency_key": "adopt-wrong"},
                )
                assert wrong_process.isError
                assert "does not match" in wrong_process.content[0].text

                adopted = await session.call_tool("adopt_canonical_bpmn", adopt_args)
                assert not adopted.isError, adopted.content
                result = adopted.structuredContent
                assert result["definitionRevision"] == before_revision
                replay = await session.call_tool("adopt_canonical_bpmn", adopt_args)
                assert replay.structuredContent == result
                again = await session.call_tool(
                    "adopt_canonical_bpmn",
                    {**adopt_args, "external_key": "adopted-twice", "idempotency_key": "adopt-again"},
                )
                assert again.isError
                assert "already managed" in again.content[0].text
                async with SessionLocal() as db:
                    definition = await db.get(BpmnDefinition, UUID(imported["definitionId"]))
                    assert definition.canonical_xml == before_xml
                    assert definition.revision == before_revision

                successor_xml = VALID_BPMN.replace("Do governed work", "Do adopted work")
                selected = (await preview(session, successor_xml))["selectedView"]
                successor_args = {
                    "external_key": result["externalKey"],
                    "board_name": result["boardName"],
                    "process_xml_id": result["processXmlId"],
                    "diagram_xml_id": result["diagramXmlId"],
                    "view_token": selected["viewToken"],
                    "xml": successor_xml,
                    "expected_definition_revision": result["definitionRevision"],
                    "expected_predecessor_semantic_sha256": result["semanticSha256"],
                    "successor_version": "1.1.0",
                    "idempotency_key": "adopted-successor-1",
                }
                revised = await session.call_tool("revise_canonical_bpmn", successor_args)
                assert not revised.isError, revised.content
                assert revised.structuredContent["definitionId"] == result["definitionId"]
                assert revised.structuredContent["definitionRevision"] > before_revision

    async with SessionLocal() as session:
        event_types = set(await session.scalars(select(ProjectAuditEvent.event_type).where(
            ProjectAuditEvent.project_id == UUID(project["id"]),
        )))
        assert {"bpmn.mcp_adoption.committed", "bpmn.mcp_successor.committed"} <= event_types


CHILD_NAMESPACE = "urn:mcp:test"
BPMN_MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
COSTRUCT_BPMN_NS = "https://costruct.app/schema/bpmn/1.0"


def parent_bpmn(child_location: str, *, extension: str = "") -> str:
    """A parent whose call activity runs Process_MCP from another stored BPMN definition."""

    return f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
 xmlns:costruct="{COSTRUCT_BPMN_NS}"
 xmlns:child="{CHILD_NAMESPACE}" targetNamespace="urn:mcp:parent">
 <bpmn:import namespace="{CHILD_NAMESPACE}" location="{child_location}" importType="{BPMN_MODEL_NS}"/>
 <bpmn:process id="Process_Parent" name="MCP parent process" isExecutable="false">{extension}
  <bpmn:startEvent id="Parent_Start" name="Start"/>
  <bpmn:callActivity id="Call_Child" name="Run child process" calledElement="child:Process_MCP"/>
  <bpmn:endEvent id="Parent_End" name="End"/>
  <bpmn:sequenceFlow id="Parent_Flow_1" sourceRef="Parent_Start" targetRef="Call_Child"/>
  <bpmn:sequenceFlow id="Parent_Flow_2" sourceRef="Call_Child" targetRef="Parent_End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram_Parent"><bpmndi:BPMNPlane id="Plane_Parent" bpmnElement="Process_Parent">
  <bpmndi:BPMNShape id="Shape_Parent_Start" bpmnElement="Parent_Start"><dc:Bounds x="100" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="Shape_Call_Child" bpmnElement="Call_Child"><dc:Bounds x="220" y="98" width="120" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="Shape_Parent_End" bpmnElement="Parent_End"><dc:Bounds x="420" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="Edge_Parent_1" bpmnElement="Parent_Flow_1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="Edge_Parent_2" bpmnElement="Parent_Flow_2"><di:waypoint x="340" y="138"/><di:waypoint x="420" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def catalogue_binding_extension(revision: int) -> str:
    payload = json.dumps({
        "schema_version": 1,
        "source_id": str(UUID(int=1)),
        "identity_id": str(UUID(int=2)),
        "revision_id": str(UUID(int=100 + revision)),
        "semantic_key": "catalogue:process.run-parent",
        "source_version": str(revision),
        "semantic_digest": "sha256:" + "a" * 64,
        "digest_contract_version": 1,
        "catalogue_key": "catalogue",
        "service_key": "application-administration",
        "process_definition_key": None,
        "process_definition_version": None,
        "process_definition_digest": None,
    }, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode()).hexdigest()
    return (
        "<bpmn:extensionElements><costruct:processCatalogueBinding encoding=\"canonical-json\" "
        f"schemaVersion=\"1\" sha256=\"{digest}\">{payload}</costruct:processCatalogueBinding>"
        "</bpmn:extensionElements>"
    )


async def test_parent_with_call_activity_uses_the_stored_import_catalog(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Parent BPMN with child call activity")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("import_canonical_bpmn", import_args(await preview(session)))
                assert not created.isError, created.content
                child = created.structuredContent
                async with SessionLocal() as db:
                    child_xml = (await db.get(BpmnDefinition, UUID(child["definitionId"]))).canonical_xml
                child_location = f"urn:costruct:bpmn-definition:{child['definitionId']}"
                parent_xml = parent_bpmn(child_location)

                # The editor/REST path records the offline catalog as normative import receipts.
                committed = await client.post(
                    f"/api/v1/projects/{project['id']}/bpmn/import/commit",
                    headers=auth,
                    json={
                        "xml": parent_xml,
                        "imports": [{
                            "namespace": CHILD_NAMESPACE,
                            "location": child_location,
                            "xml": child_xml,
                        }],
                        "error_policy": "strict",
                        "destination": {"kind": "new_board", "name": "Parent onboarding"},
                        "target": {"kind": "new_process"},
                    },
                )
                assert committed.status_code == 201, committed.text
                parent = committed.json()
                async with SessionLocal() as db:
                    stored = await db.get(BpmnDefinition, UUID(parent["definition_id"]))
                    parent_revision = stored.revision
                    receipts = stored.semantic_document["normative_document"]["import_receipts"]
                    assert [item["location"] for item in receipts] == [child_location]

                # Without a catalog the parent's imports cannot be verified.
                uncatalogued = await preview(session, parent_xml)
                assert uncatalogued["supported"] is False
                assert {"bpmn_import_content_missing", "bpmn_external_reference_unverified"} <= {
                    item["code"] for item in uncatalogued["blockers"]
                }
                catalogued = await session.call_tool("preview_canonical_bpmn_import", {
                    "xml": parent_xml, "catalog_definition_id": parent["definition_id"],
                })
                assert not catalogued.isError, catalogued.content
                assert catalogued.structuredContent["supported"] is True
                assert catalogued.structuredContent["blockers"] == []
                assert catalogued.structuredContent["selectedView"]["processXmlId"] == "Process_Parent"
                for bad_id, message in (("not-a-uuid", "must be a UUID"), (str(uuid4()), "not found")):
                    rejected = await session.call_tool("preview_canonical_bpmn_import", {
                        "xml": parent_xml, "catalog_definition_id": bad_id,
                    })
                    assert rejected.isError
                    assert message in rejected.content[0].text

                adopted = await session.call_tool("adopt_canonical_bpmn", {
                    "external_key": "parent-with-child-call",
                    "board_id": parent["board_id"],
                    "definition_id": parent["definition_id"],
                    "process_xml_id": "Process_Parent",
                    "expected_definition_revision": parent_revision,
                    "idempotency_key": "adopt-parent-1",
                })
                assert not adopted.isError, adopted.content
                managed = adopted.structuredContent

                async def successor_args(xml: str, predecessor: dict, version: str) -> dict:
                    selected = await session.call_tool("preview_canonical_bpmn_import", {
                        "xml": xml, "catalog_definition_id": parent["definition_id"],
                    })
                    assert not selected.isError, selected.content
                    return {
                        "external_key": managed["externalKey"],
                        "board_name": managed["boardName"],
                        "process_xml_id": "Process_Parent",
                        "diagram_xml_id": managed["diagramXmlId"],
                        "view_token": selected.structuredContent["selectedView"]["viewToken"],
                        "xml": xml,
                        "expected_definition_revision": predecessor["definitionRevision"],
                        "expected_predecessor_semantic_sha256": predecessor["semanticSha256"],
                        "successor_version": version,
                        "idempotency_key": f"parent-successor-{version}",
                    }

                first_xml = parent_bpmn(child_location, extension=catalogue_binding_extension(1))
                first = await session.call_tool(
                    "revise_canonical_bpmn", await successor_args(first_xml, managed, "1.1.0"),
                )
                assert not first.isError, first.content
                first_result = first.structuredContent
                assert first_result["definitionId"] == parent["definition_id"]
                assert first_result["definitionRevision"] > parent_revision
                async with SessionLocal() as db:
                    stored = await db.get(BpmnDefinition, UUID(parent["definition_id"]))
                    assert "processCatalogueBinding" in stored.canonical_xml
                    receipts = stored.semantic_document["normative_document"]["import_receipts"]
                    assert [item["location"] for item in receipts] == [child_location]

                # The stored successor keeps its receipts, so a further successor still validates.
                second_xml = parent_bpmn(child_location, extension=catalogue_binding_extension(2))
                second = await session.call_tool(
                    "revise_canonical_bpmn", await successor_args(second_xml, first_result, "1.2.0"),
                )
                assert not second.isError, second.content
                assert second.structuredContent["definitionRevision"] > first_result["definitionRevision"]

                # A successor is validated only with its own predecessor's catalog. The child
                # definition records no imports, so the parent's catalog cannot be borrowed.
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert "catalog" not in json.dumps(tools["revise_canonical_bpmn"].inputSchema)
                borrowed = await session.call_tool("revise_canonical_bpmn", {
                    **await successor_args(second_xml, child, "2.0.0"),
                    "external_key": child["externalKey"],
                    "board_name": child["boardName"],
                    "idempotency_key": "child-borrows-parent-catalog",
                })
                assert borrowed.isError
                assert "bpmn_import_content_missing" in borrowed.content[0].text
                async with SessionLocal() as db:
                    unchanged = await db.get(BpmnDefinition, UUID(child["definitionId"]))
                    assert unchanged.revision == child["definitionRevision"]


async def test_direct_bpmn_import_atomically_persists_parameterized_governance_release(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Parameterized BPMN controls")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="bpmn-control-release-1")
                args["governance_controls"] = [purchase_threshold_control()]
                imported = await session.call_tool("import_canonical_bpmn", args)
                assert not imported.isError, imported.content
                result = imported.structuredContent
                assert result["governanceControlCount"] == 1
                release = result["governanceControls"][0]
                assert release["elementXmlId"] == "Task"
                assert release["controlKey"] == "procurement.purchase.client-approval-threshold"
                assert release["parameterSha256"].startswith("sha256:")
                assert len(release["parameterReleaseId"]) == 36

                replay = await session.call_tool("import_canonical_bpmn", args)
                assert replay.structuredContent == result

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
        ))
        assert definition is not None
        process_node = await session.scalar(select(CanvasNode).where(
            CanvasNode.model_object_id == definition.process_model_object_id,
            CanvasNode.node_type == "bpmnContainer",
        ))
        assert process_node is not None
        node = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == process_node.board_id,
            CanvasNode.node_type == "bpmnTask",
        ))
        assert node is not None
        control = node.payload["bpmn_financial_controls"][0]
        marker = control["_costruct_governance_release"]
        assert marker["parameterValues"] == {
            "legal_entity_key": "client-reference-legal-entity",
            "purchase_category": "goods",
            "threshold_minor_units": 1_000_000,
            "currency": "GBP",
            "threshold_boundary": "at_or_above",
        }
        assert marker["parameterReleaseId"] == release["parameterReleaseId"]
        assert marker["parameterSha256"] == release["parameterSha256"]
        assert str(definition.validated_version_id) == result["projectVersionId"]


async def test_bpmn_governance_release_validation_fails_closed(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Invalid BPMN controls")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                base = import_args(await preview(session), idempotency_key="bad-bpmn-control")

                wrong_target = deepcopy(purchase_threshold_control())
                wrong_target["element_xml_id"] = "Start"
                invalid_target = await session.call_tool(
                    "import_canonical_bpmn",
                    {**base, "governance_controls": [wrong_target]},
                )
                assert invalid_target.isError
                assert "task or gateway" in invalid_target.content[0].text

                extra_value = deepcopy(purchase_threshold_control())
                extra_value["parameter_values"]["unreviewed_override"] = True
                invalid_values = await session.call_tool(
                    "import_canonical_bpmn",
                    {
                        **base,
                        "idempotency_key": "bad-bpmn-control-values",
                        "governance_controls": [extra_value],
                    },
                )
                assert invalid_values.isError
                assert "exactly the declared" in invalid_values.content[0].text

                stale_hash = deepcopy(purchase_threshold_control())
                stale_hash["parameter_sha256"] = "sha256:" + "0" * 64
                invalid_hash = await session.call_tool(
                    "import_canonical_bpmn",
                    {
                        **base,
                        "idempotency_key": "bad-bpmn-control-hash",
                        "governance_controls": [stale_hash],
                    },
                )
                assert invalid_hash.isError
                assert "release hash changed" in invalid_hash.content[0].text

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(BpmnDefinition.id)).where(
            BpmnDefinition.project_id == project_id,
        )) or 0) == 0


async def test_bpmn_proposal_is_inert_until_approved_and_omits_source_xml(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["bpmn.read", "bpmn.propose"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="bpmn-proposal-1")
                args["governance_controls"] = [purchase_threshold_control()]
                proposed = await session.call_tool("import_canonical_bpmn", args)
                assert not proposed.isError, proposed.content
                assert proposed.structuredContent["requiresApproval"] is True
                proposal = proposed.structuredContent["proposal"]
                proposal_id = proposal["id"]
                assert proposal["payload"]["xml_omitted"] is True
                assert "<bpmn:" not in json.dumps(proposal)
                assert proposal["validation_reports"][0]["supported"] is True
                proposed_release = proposal["payload"]["governance_controls"][0]["control"]
                assert proposed_release["_costruct_governance_release"]["parameterValues"] == {
                    "legal_entity_key": "client-reference-legal-entity",
                    "purchase_category": "goods",
                    "threshold_minor_units": 1_000_000,
                    "currency": "GBP",
                    "threshold_boundary": "at_or_above",
                }
                replay = await session.call_tool("import_canonical_bpmn", args)
                assert replay.structuredContent["proposal"]["id"] == proposal_id

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(BpmnDefinition.id)).where(
            BpmnDefinition.project_id == project_id,
        )) or 0) == 0

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Canonical XML and hashes reviewed."},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "applied"
    assert body["result"]["before_version_id"]
    assert body["result"]["applied_version_id"]
    mutation = body["result"]["mutation"]
    assert mutation["definitionId"]
    assert mutation["governanceControlCount"] == 1
    assert mutation["projectSequence"] == 1

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        definition = await session.scalar(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
        ))
        assert definition is not None
        process_node = await session.scalar(select(CanvasNode).where(
            CanvasNode.model_object_id == definition.process_model_object_id,
            CanvasNode.node_type == "bpmnContainer",
        ))
        assert process_node is not None
        governed_node = next(
            node
            for node in await session.scalars(select(CanvasNode).where(
                CanvasNode.board_id == process_node.board_id,
                CanvasNode.node_type == "bpmnTask",
            ))
            if node.payload.get("bpmn_semantic_key") == "Task"
        )
        assert governed_node is not None
        assert governed_node.payload["bpmn_financial_controls"][0][
            "_costruct_governance_release"
        ]["parameterReleaseId"] == mutation["governanceControls"][0]["parameterReleaseId"]
        assert str(definition.validated_version_id) == body["result"]["applied_version_id"]
        assert int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == project_id,
        )) or 0) == 1
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == project_id,
        )) or 0) == 3
        event_types = set(await session.scalars(select(ProjectAuditEvent.event_type).where(
            ProjectAuditEvent.project_id == project_id,
        )))
        assert {
            "change_proposal.created",
            "bpmn.mcp_import.committed",
            "change_proposal.applied",
        } <= event_types


async def test_existing_board_import_and_identity_preserving_relocation_are_atomic_and_idempotent(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "BPMN relocation")
    source_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Source"},
    )
    destination_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Destination"},
    )
    assert source_response.status_code == destination_response.status_code == 201
    source = source_response.json()
    destination = destination_response.json()
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["boards.read", "bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="existing-board-import")
                args.update({
                    "destination": "existing_board",
                    "board_id": source["id"],
                    "expected_board_revision": source["revision"],
                    "anchor": {"x": 250, "y": 300, "layer_index": 2},
                })
                imported_result = await session.call_tool("import_canonical_bpmn", args)
                assert not imported_result.isError, imported_result.content
                imported = imported_result.structuredContent
                assert imported["boardId"] == source["id"]
                assert imported["boardName"] == "Source"
                assert imported["boardRevision"] == 1

                move = {
                    "definition_id": imported["definitionId"],
                    "source_board_id": source["id"],
                    "destination_board_id": destination["id"],
                    "expected_definition_revision": imported["definitionRevision"],
                    "expected_source_board_revision": imported["boardRevision"],
                    "expected_destination_board_revision": destination["revision"],
                    "destination_anchor": {"x": 900, "y": 700, "layer_index": 7},
                }
                previewed_result = await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": [move]}
                )
                assert not previewed_result.isError, previewed_result.content
                previewed = previewed_result.structuredContent
                assert previewed["canApply"] is True
                assert previewed["blockers"] == []
                planned = previewed["moves"][0]
                assert planned["rootContainerId"] == imported["processId"]
                before_node_ids = [item["id"] for item in planned["nodes"]]
                before_edge_ids = [item["id"] for item in planned["edges"]]

                bad_digest = await session.call_tool("relocate_canonical_bpmn", {
                    "moves": [move],
                    "plan_sha256": "0" * 64,
                    "idempotency_key": "relocation-bad-digest",
                })
                assert bad_digest.isError

                request = {
                    "moves": [move],
                    "plan_sha256": previewed["planSha256"],
                    "idempotency_key": "relocation-one",
                }
                relocated_result = await session.call_tool("relocate_canonical_bpmn", request)
                assert not relocated_result.isError, relocated_result.content
                relocated = relocated_result.structuredContent
                replay = await session.call_tool("relocate_canonical_bpmn", request)
                assert replay.structuredContent == relocated
                readback = relocated["moves"][0]
                assert readback["nodeIds"] == before_node_ids
                assert readback["edgeIds"] == before_edge_ids
                assert readback["semanticSha256"] == planned["semanticSha256"]
                assert readback["diagramSha256"] != planned["diagramSha256"]
                assert readback["sourceBoardRevision"] == 2
                assert readback["destinationBoardRevision"] == 1
                source_snapshot = await session.call_tool(
                    "get_board_snapshot", {"board_id": source["id"]}
                )
                destination_snapshot = await session.call_tool(
                    "get_board_snapshot", {"board_id": destination["id"]}
                )
                assert not source_snapshot.isError and not destination_snapshot.isError
                assert source_snapshot.structuredContent["board"]["revision"] == 2
                assert destination_snapshot.structuredContent["board"]["revision"] == 1
                rendered = await session.call_tool("render_board_preview", {
                    "board_id": destination["id"],
                    "expected_board_revision": 1,
                })
                assert not rendered.isError, rendered.content
                assert rendered.structuredContent["mimeType"] == "image/png"
                assert rendered.structuredContent["byteSize"] > 0

    authority = await client.get(
        f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definitionId']}/normative/authority",
        headers=auth,
        params={"board_id": destination["id"], "process_id": imported["processId"], "limit": 1},
    )
    assert authority.status_code == 200, authority.text

    exported = await client.get(
        f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definitionId']}/export",
        headers=auth,
    )
    assert exported.status_code == 200, exported.text
    assert hashlib.sha256(exported.content).hexdigest() == readback["canonicalXmlSha256"]

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        definition = await session.get(BpmnDefinition, UUID(imported["definitionId"]))
        assert definition is not None
        assert definition.revision == imported["definitionRevision"] + 1
        canonical_xml = definition.canonical_xml
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.id.in_([UUID(value) for value in before_node_ids]),
        ).order_by(CanvasNode.id)))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.id.in_([UUID(value) for value in before_edge_ids]),
        ).order_by(CanvasEdge.id)))
        assert {str(item.id) for item in nodes} == set(before_node_ids)
        assert {str(item.id) for item in edges} == set(before_edge_ids)
        assert {str(item.board_id) for item in [*nodes, *edges]} == {destination["id"]}
        root = next(item for item in nodes if item.id == UUID(imported["processId"]))
        assert (root.x, root.y, root.layer_index) == (900, 700, 7)
        process_object = await session.get(ModelObject, definition.process_model_object_id)
        assert process_object is not None
        marker = process_object.metadata_values[MCP_BPMN_MARKER_KEY]
        assert marker["boardId"] == destination["id"]
        assert marker["boardName"] == "Destination"
        assert definition.canonical_xml == canonical_xml
        boards = {
            str(item.id): item
            for item in await session.scalars(select(Board).where(
                Board.id.in_([UUID(source["id"]), UUID(destination["id"])]),
            ))
        }
        assert boards[source["id"]].revision == 2
        assert boards[destination["id"]].revision == 1
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == project_id,
        )) or 0) == 3
        assert int(await session.scalar(select(func.count(ProjectAuditEvent.id)).where(
            ProjectAuditEvent.project_id == project_id,
            ProjectAuditEvent.event_type == "bpmn.mcp_relocation.committed",
        )) or 0) == 1


async def test_relocation_requires_process_edit_access_before_revealing_geometry(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Restricted BPMN relocation")
    await enable_team_collaboration(project)
    editor, editor_auth = await register_member(
        client,
        auth,
        project["id"],
        email="restricted-relocation@example.com",
        role="editor",
    )
    source = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Restricted source"},
    )).json()
    destination = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Restricted destination"},
    )).json()
    owner_token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], owner_token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="restricted-import")
                args.update({
                    "destination": "existing_board",
                    "board_id": source["id"],
                    "expected_board_revision": 0,
                    "anchor": {"x": 100, "y": 100, "layer_index": 0},
                })
                imported = (await session.call_tool(
                    "import_canonical_bpmn", args
                )).structuredContent

    async with SessionLocal() as database_session:
        definition = await database_session.get(
            BpmnDefinition, UUID(imported["definitionId"])
        )
        assert definition is not None
        process_model_object_id = str(definition.process_model_object_id)

    protected_folder = (await client.post(
        f"/api/v1/projects/{project['id']}/model-object-folders",
        headers=auth,
        json={"name": "Restricted process"},
    )).json()
    filed = await client.patch(
        f"/api/v1/projects/{project['id']}/model-objects/{process_model_object_id}",
        headers=auth,
        json={"folder_id": protected_folder["id"]},
    )
    assert filed.status_code == 200, filed.text
    restricted = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/model_object_folder/{protected_folder['id']}",
        headers=auth,
        json={"mode": "restricted", "grants": [
            {"user_id": editor["id"], "permission": "view"},
        ]},
    )
    assert restricted.status_code == 200, restricted.text
    editor_token = await create_token(
        client, editor_auth, project["id"], access_level="propose",
        capabilities=["bpmn.read", "bpmn.propose"],
    )
    move = {
        "definition_id": imported["definitionId"],
        "source_board_id": source["id"],
        "destination_board_id": destination["id"],
        "expected_definition_revision": imported["definitionRevision"],
        "expected_source_board_revision": imported["boardRevision"],
        "expected_destination_board_revision": destination["revision"],
        "destination_anchor": {"x": 500, "y": 500, "layer_index": 1},
    }
    http_client, transport = await mcp_session(project["id"], editor_token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                denied = await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": [move]}
                )
                assert denied.isError
                rendered = " ".join(
                    getattr(item, "text", "") for item in denied.content
                )
                assert "available with edit permission" in rendered
                assert "beforeBounds" not in rendered
                assert process_model_object_id not in rendered


async def test_relocation_proposal_is_inert_and_approval_creates_one_version(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Reviewed BPMN relocation")
    source = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Reviewed source"},
    )).json()
    destination = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Reviewed destination"},
    )).json()
    direct_token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], direct_token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="reviewed-source-import")
                args.update({
                    "destination": "existing_board",
                    "board_id": source["id"],
                    "expected_board_revision": 0,
                    "anchor": {"x": 100, "y": 100, "layer_index": 0},
                })
                imported_result = await session.call_tool("import_canonical_bpmn", args)
                assert not imported_result.isError, imported_result.content
                imported = imported_result.structuredContent

    proposal_token = await create_token(
        client, auth, project["id"], access_level="propose",
        capabilities=["bpmn.read", "bpmn.propose"],
    )
    move = {
        "definition_id": imported["definitionId"],
        "source_board_id": source["id"],
        "destination_board_id": destination["id"],
        "expected_definition_revision": imported["definitionRevision"],
        "expected_source_board_revision": 1,
        "expected_destination_board_revision": 0,
        "destination_anchor": {"x": 500, "y": 450, "layer_index": 3},
    }
    http_client, transport = await mcp_session(project["id"], proposal_token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                previewed = (await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": [move]}
                )).structuredContent
                proposed_result = await session.call_tool("relocate_canonical_bpmn", {
                    "moves": [move],
                    "plan_sha256": previewed["planSha256"],
                    "idempotency_key": "reviewed-relocation",
                })
                assert not proposed_result.isError, proposed_result.content
                proposal = proposed_result.structuredContent["proposal"]
                assert proposed_result.structuredContent["requiresApproval"] is True
                assert proposal["payload"]["preview"]["planSha256"] == previewed["planSha256"]
                proposal_id = proposal["id"]

    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(source["id"]))).revision == 1
        assert (await session.get(Board, UUID(destination["id"]))).revision == 0
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0) == 2

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Relocation plan and link warnings reviewed."},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "applied"
    mutation = body["result"]["mutation"]
    assert body["result"]["applied_version_id"] == mutation["projectVersionId"]
    assert mutation["moves"][0]["sourceBoardRevision"] == 2
    assert mutation["moves"][0]["destinationBoardRevision"] == 1

    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(source["id"]))).revision == 2
        assert (await session.get(Board, UUID(destination["id"]))).revision == 1
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0) == 3


async def test_relocation_preview_refuses_a_stacked_destination(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "BPMN collision preview")
    source = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Collision source"},
    )).json()
    destination = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Collision destination"},
    )).json()
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="collision-source-import")
                args.update({
                    "destination": "existing_board",
                    "board_id": source["id"],
                    "expected_board_revision": 0,
                    "anchor": {"x": 100, "y": 100, "layer_index": 0},
                })
                imported = (await session.call_tool(
                    "import_canonical_bpmn", args
                )).structuredContent
                obstacle_id = uuid4()
                async with SessionLocal() as database_session:
                    board = await database_session.get(Board, UUID(destination["id"]))
                    database_session.add(CanvasNode(
                        id=obstacle_id,
                        board_id=board.id,
                        node_type="container",
                        x=650,
                        y=450,
                        width=900,
                        height=700,
                        style={},
                        label={"text": "Existing content"},
                        payload={},
                    ))
                    board.revision = 1
                    await database_session.commit()
                move = {
                    "definition_id": imported["definitionId"],
                    "source_board_id": source["id"],
                    "destination_board_id": destination["id"],
                    "expected_definition_revision": imported["definitionRevision"],
                    "expected_source_board_revision": imported["boardRevision"],
                    "expected_destination_board_revision": 1,
                    "destination_anchor": {"x": 700, "y": 500, "layer_index": 1},
                }
                previewed = (await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": [move]}
                )).structuredContent
                assert previewed["canApply"] is False
                blocker = next(
                    item for item in previewed["blockers"]
                    if item["code"] == "bpmn_relocation_destination_collision"
                )
                assert blocker["items"][0]["nodeId"] == str(obstacle_id)


async def test_multi_process_relocation_claims_shared_boards_once_and_stale_plan_rolls_back(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "BPMN batch relocation")
    source = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Batch source"},
    )).json()
    destination = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Batch destination"},
    )).json()
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    second_xml = VALID_BPMN
    for before, after in (
        ("Process_MCP", "Process_MCP_Two"),
        ("Diagram_MCP", "Diagram_MCP_Two"),
        ("Plane_MCP", "Plane_MCP_Two"),
        ("Flow_1", "Flow_Two_1"),
        ("Flow_2", "Flow_Two_2"),
        ("Shape_Start", "Shape_Two_Start"),
        ("Shape_Task", "Shape_Two_Task"),
        ("Shape_End", "Shape_Two_End"),
        ("Edge_1", "Edge_Two_1"),
        ("Edge_2", "Edge_Two_2"),
        ('id="Start"', 'id="Start_Two"'),
        ('id="Task"', 'id="Task_Two"'),
        ('id="End"', 'id="End_Two"'),
        ('sourceRef="Start"', 'sourceRef="Start_Two"'),
        ('sourceRef="Task"', 'sourceRef="Task_Two"'),
        ('targetRef="Task"', 'targetRef="Task_Two"'),
        ('targetRef="End"', 'targetRef="End_Two"'),
        ('bpmnElement="Start"', 'bpmnElement="Start_Two"'),
        ('bpmnElement="Task"', 'bpmnElement="Task_Two"'),
        ('bpmnElement="End"', 'bpmnElement="End_Two"'),
    ):
        second_xml = second_xml.replace(before, after)

    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                imports = []
                for index, xml in enumerate((VALID_BPMN, second_xml), start=1):
                    selected = (await preview(session, xml))["selectedView"]
                    result = await session.call_tool("import_canonical_bpmn", {
                        "external_key": f"batch-process-{index}",
                        "board_name": "Batch source",
                        "process_xml_id": selected["processXmlId"],
                        "diagram_xml_id": selected["diagramXmlId"],
                        "view_token": selected["viewToken"],
                        "xml": xml,
                        "destination": "existing_board",
                        "board_id": source["id"],
                        "expected_board_revision": index - 1,
                        "anchor": {"x": index * 200, "y": index * 150, "layer_index": index},
                        "idempotency_key": f"batch-import-{index}",
                    })
                    assert not result.isError, result.content
                    imports.append(result.structuredContent)
                moves = [
                    {
                        "definition_id": imported["definitionId"],
                        "source_board_id": source["id"],
                        "destination_board_id": destination["id"],
                        "expected_definition_revision": imported["definitionRevision"],
                        "expected_source_board_revision": 2,
                        "expected_destination_board_revision": 0,
                        "destination_anchor": {
                            "x": 700 + index * 500,
                            "y": 500,
                            "layer_index": 4 + index,
                        },
                    }
                    for index, imported in enumerate(imports)
                ]
                first_preview = (await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": moves}
                )).structuredContent

                async with SessionLocal() as database_session:
                    board = await database_session.get(Board, UUID(destination["id"]))
                    board.revision = 1
                    await database_session.commit()
                stale = await session.call_tool("relocate_canonical_bpmn", {
                    "moves": moves,
                    "plan_sha256": first_preview["planSha256"],
                    "idempotency_key": "batch-stale",
                })
                assert stale.isError

                for move in moves:
                    move["expected_destination_board_revision"] = 1
                refreshed = (await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": moves}
                )).structuredContent
                applied_result = await session.call_tool("relocate_canonical_bpmn", {
                    "moves": moves,
                    "plan_sha256": refreshed["planSha256"],
                    "idempotency_key": "batch-apply",
                })
                assert not applied_result.isError, applied_result.content
                applied = applied_result.structuredContent
                assert len(applied["moves"]) == 2
                assert {item["sourceBoardRevision"] for item in applied["moves"]} == {3}
                assert {item["destinationBoardRevision"] for item in applied["moves"]} == {2}

    async with SessionLocal() as session:
        source_board = await session.get(Board, UUID(source["id"]))
        destination_board = await session.get(Board, UUID(destination["id"]))
        assert source_board.revision == 3
        assert destination_board.revision == 2
        assert int(await session.scalar(select(func.count(CanvasNode.id)).where(
            CanvasNode.board_id == source_board.id,
            CanvasNode.deleted_at.is_(None),
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(BpmnDefinition.id)).where(
            BpmnDefinition.project_id == UUID(project["id"]),
        )) or 0) == 2
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0) == 5


async def test_relocation_boundary_connector_fails_closed_without_partial_changes(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, "Blocked BPMN relocation")
    source = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Blocked source"},
    )).json()
    destination = (await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Blocked destination"},
    )).json()
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["bpmn.read", "bpmn.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = import_args(await preview(session), idempotency_key="blocked-import")
                args.update({
                    "destination": "existing_board",
                    "board_id": source["id"],
                    "expected_board_revision": 0,
                    "anchor": {"x": 100, "y": 100, "layer_index": 0},
                })
                imported_result = await session.call_tool("import_canonical_bpmn", args)
                assert not imported_result.isError, imported_result.content
                imported = imported_result.structuredContent

                external_node_id = uuid4()
                external_edge_id = uuid4()
                async with SessionLocal() as database_session:
                    board = await database_session.get(Board, UUID(source["id"]))
                    database_session.add(CanvasNode(
                        id=external_node_id,
                        board_id=board.id,
                        node_type="text",
                        x=800,
                        y=800,
                        width=200,
                        height=80,
                        style={},
                        label={"text": "External"},
                        payload={},
                    ))
                    await database_session.flush()
                    database_session.add(CanvasEdge(
                        id=external_edge_id,
                        board_id=board.id,
                        source_node_id=UUID(imported["processId"]),
                        target_node_id=external_node_id,
                        source={},
                        target={},
                        waypoints=[],
                        routing="straight",
                        style={},
                        label="Boundary",
                    ))
                    board.revision = 2
                    await database_session.commit()

                move = {
                    "definition_id": imported["definitionId"],
                    "source_board_id": source["id"],
                    "destination_board_id": destination["id"],
                    "expected_definition_revision": imported["definitionRevision"],
                    "expected_source_board_revision": 2,
                    "expected_destination_board_revision": 0,
                    "destination_anchor": {"x": 700, "y": 700, "layer_index": 5},
                }
                previewed = (await session.call_tool(
                    "preview_canonical_bpmn_relocation", {"moves": [move]}
                )).structuredContent
                assert previewed["canApply"] is False
                assert previewed["moves"][0]["externalConnectors"] == [{
                    "edgeId": str(external_edge_id),
                    "sourceNodeId": imported["processId"],
                    "targetNodeId": str(external_node_id),
                    "bpmnFlow": False,
                }]
                rejected = await session.call_tool("relocate_canonical_bpmn", {
                    "moves": [move],
                    "plan_sha256": previewed["planSha256"],
                    "idempotency_key": "blocked-relocation",
                })
                assert rejected.isError

    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(source["id"]))).revision == 2
        assert (await session.get(Board, UUID(destination["id"]))).revision == 0
        root = await session.get(CanvasNode, UUID(imported["processId"]))
        assert str(root.board_id) == source["id"]
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0) == 2
