from __future__ import annotations

from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.bpmn.io_service import (
    commit_bpmn_xml_import,
    export_bpmn_definition_xml,
    preview_bpmn_xml_import,
)
from app.bpmn.element_edit import edit_normative_element
from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
from app.bpmn.normative_codec import (
    normative_graph_equivalent,
    parse_bpmn_normative_document,
)
from app.bpmn.standard_import import (
    normative_native_projection_equivalent,
    parse_standard_bpmn_document,
    project_bpmn_normative_document,
)
from app.bpmn.service import apply_bpmn_operation, patch_bpmn_process
from app.bpmn.schemas import BpmnDomainError, BpmnProcessDocument, BpmnProcessPatch
from app.bpmn.validator import CanvasEdgeSnapshot, CanvasNodeSnapshot, validate_canvas_state
from app.database import SessionLocal
from app.models import BpmnDefinition, Board, CanvasEdge, CanvasNode, Organization, Project, User


def extension_free_bpmn(*, task_attributes: str = "") -> str:
    return f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI" targetNamespace="urn:import">
 <bpmn:process id="P" name="Imported process" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/>
  <bpmn:task id="Task" name="Do work" {task_attributes}/>
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="Plane" bpmnElement="P">
  <bpmndi:BPMNShape id="S1" bpmnElement="Start"><dc:Bounds x="100" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="S2" bpmnElement="Task"><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="S3" bpmnElement="End"><dc:Bounds x="400" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="E1" bpmnElement="F1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="E2" bpmnElement="F2"><di:waypoint x="320" y="138"/><di:waypoint x="400" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _frontend_canonical_io_fixture() -> str:
    source = (Path(__file__).parents[2] / "frontend/e2e/bpmn-canonical-io.spec.ts").read_text()
    marker = "const losslessBpmnXml = `"
    start = source.index(marker) + len(marker)
    return source[start:source.index("`\n\ntest(", start)]


def test_multi_process_collaboration_regression_fixture_is_ingestible_as_one_view():
    fixture = Path(__file__).parent / "fixtures/multi-process-collaboration.bpmn"
    xml = fixture.read_text()

    preview = preview_bpmn_xml_import(xml, error_policy="allow_errors")

    assert preview["ingestible"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert preview["process_count"] == 6
    assert len(preview["available_views"]) == 1
    view = preview["selected_view"]
    assert view is not None
    assert view["projection_scope"] == "collaboration"
    assert view["fidelity"] == "exact"
    assert len(view["participating_process_xml_ids"]) == 6
    assert len(view["participant_xml_ids"]) == 6
    assert len(preview["semantic_document"]["pools"]) == 6
    assert len(preview["semantic_document"]["nodes"]) == 57
    assert len(preview["semantic_document"]["flows"]) == 66

    root = ElementTree.fromstring(xml)
    assert len(root.findall(".//{http://www.omg.org/spec/BPMN/20100524/DI}BPMNShape")) == 63
    assert len(root.findall(".//{http://www.omg.org/spec/BPMN/20100524/DI}BPMNEdge")) == 66
    assert preview["canonical_xml"] is not None
    reimport = preview_bpmn_xml_import(preview["canonical_xml"], error_policy="allow_errors")
    assert reimport["supported_for_commit"] is True, reimport["validation_report"]
    assert reimport["selected_view"]["participating_process_xml_ids"] == view["participating_process_xml_ids"]


def test_vendor_drawable_elements_use_generic_nodes_and_edges_without_blocking():
    source = '''<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
 xmlns:vendor="urn:vendor" targetNamespace="urn:generic">
 <bpmn:process id="P" name="Generic projection">
  <bpmn:extensionElements>
   <vendor:customNode id="A" name="Alpha"/>
   <vendor:customNode id="B" name="Beta"/>
   <vendor:customEdge id="F" sourceRef="A" targetRef="B" mode="special"/>
  </bpmn:extensionElements>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="Plane" bpmnElement="P">
  <bpmndi:BPMNShape id="SA" bpmnElement="A"><dc:Bounds x="100" y="100" width="100" height="70"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="SB" bpmnElement="B"><dc:Bounds x="320" y="100" width="100" height="70"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="EF" bpmnElement="F"><di:waypoint x="200" y="135"/><di:waypoint x="320" y="135"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''

    preview = preview_bpmn_xml_import(source, error_policy="allow_errors")

    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert [(item["name"], item["node_type"]) for item in preview["semantic_document"]["nodes"]] == [
        ("Alpha", "bpmnTask"),
        ("Beta", "bpmnTask"),
    ]
    assert len(preview["semantic_document"]["flows"]) == 1
    assert 'vendor:customNode' in preview["canonical_xml"]
    assert 'mode="special"' in preview["canonical_xml"]


@pytest_asyncio.fixture
async def import_project():
    async with SessionLocal() as session:
        user = User(email="bpmn-import@example.com", display_name="Importer", password_hash="unused")
        session.add(user)
        await session.flush()
        organization = Organization(name="Import workspace")
        session.add(organization)
        await session.flush()
        project = Project(name="Import project", owner_id=user.id, organization_id=organization.id)
        session.add(project)
        await session.flush()
        board = Board(project_id=project.id, name="Import target", camera={}, layers=[])
        session.add(board)
        await session.commit()
        return user.id, project.id, board.id


def test_preview_accepts_extension_free_xml_and_retains_scalar_native_attributes():
    preview = preview_bpmn_xml_import(
        extension_free_bpmn(task_attributes='startQuantity="2" completionQuantity="3"')
    )

    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert preview["process_count"] == 1
    assert preview["validation_report"]["xsd_validation"]["performed"] is True
    assert 'startQuantity="2"' in preview["canonical_xml"]
    assert 'completionQuantity="3"' in preview["canonical_xml"]
    assert 'targetNamespace="urn:import"' in preview["canonical_xml"]
    assert preview["semantic_document"]["definitions_target_namespace"] == "urn:import"
    assert preview["semantic_document"]["diagram"] is not None
    assert preview["diagram"]["shapes"]
    canonical_root = ElementTree.fromstring(preview["canonical_xml"])
    assert "id" not in canonical_root.attrib
    second_preview = preview_bpmn_xml_import(preview["canonical_xml"])
    assert second_preview["supported_for_commit"] is True, second_preview["validation_report"]
    assert second_preview["canonical_xml"] == preview["canonical_xml"]
    assert second_preview["semantic_sha256"] == preview["semantic_sha256"]
    assert second_preview["diagram_sha256"] == preview["diagram_sha256"]


@pytest.mark.parametrize(
    "unsafe_xml",
    [
        (
            '<?xml version="1.0"?>'
            + " " * 12_000
            + '<!DOCTYPE bpmn:definitions [<!ELEMENT ignored ANY>]>'
            + extension_free_bpmn().split("?>", 1)[1]
        ).encode(),
        (
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<!DOCTYPE bpmn:definitions [<!ENTITY probe "expanded">]>'
            + extension_free_bpmn().split("?>", 1)[1]
        ).encode("utf-16"),
    ],
    ids=("late_ascii_doctype", "utf16_doctype_entity"),
)
def test_preview_rejects_dtd_before_any_legacy_xml_parser(unsafe_xml: bytes):
    preview = preview_bpmn_xml_import(unsafe_xml)
    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert preview["process_count"] == 0
    assert "unsafe_xml_declaration" in preview["blocker_codes"]
    assert preview["validation_report"]["parse_error"] is None

    permissive = preview_bpmn_xml_import(unsafe_xml, error_policy="allow_errors")
    assert permissive["supported_for_commit"] is False
    assert "unsafe_xml_declaration" in permissive["blocker_codes"]
    assert permissive["accepted_error_codes"] == []


@pytest.mark.parametrize("error_policy", ["strict", "repair_layout", "allow_errors"])
def test_preview_preserves_authored_diagonal_routes(error_policy):
    source = extension_free_bpmn().replace(
        '<di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/>',
        '<di:waypoint x="136" y="138"/><di:waypoint x="178" y="120"/><di:waypoint x="220" y="138"/>',
    )
    preview = preview_bpmn_xml_import(source, error_policy=error_policy)
    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True
    assert preview["accepted_error_codes"] == []
    assert preview["layout_repaired"] is False
    edge = next(edge for edge in preview["diagram"]["edges"] if edge["key"] == "F1")
    assert edge["waypoints"] == [{"x": 178.0, "y": 120.0}]
    assert edge["routing"] == "straight"


@pytest.mark.parametrize("error_policy", ["repair_layout", "allow_errors"])
async def test_diagonal_import_records_valid_source_without_repairs(import_project, error_policy):
    user_id, project_id, board_id = import_project
    source = extension_free_bpmn().replace(
        '<bpmndi:BPMNEdge id="E1" bpmnElement="F1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>',
        '<bpmndi:BPMNEdge id="E1" bpmnElement="F1"><di:waypoint x="136" y="138"/>'
        '<di:waypoint x="178" y="120"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>',
    )

    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": source,
                "error_policy": error_policy,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        definition = await session.get(BpmnDefinition, UUID(result["definition_id"]))
        assert definition is not None
        source_import = definition.validation_report["source_import"]
        assert source_import["error_policy"] == error_policy
        assert source_import["source_valid"] is True
        assert source_import["layout_repaired"] is False
        expected_codes = set()
        assert set(source_import["accepted_error_codes"]) == expected_codes
        assert set(result["accepted_error_codes"]) == expected_codes
        await session.rollback()


async def test_multi_process_collaboration_fixture_commits_and_exports(import_project):
    user_id, project_id, board_id = import_project
    xml = (Path(__file__).parent / "fixtures/multi-process-collaboration.bpmn").read_text()

    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": xml,
                "error_policy": "allow_errors",
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))
        assert len(nodes) == 64  # one canvas root plus all 63 source shapes
        assert len(edges) == 66
        assert sum(node.node_type == "bpmnPool" for node in nodes) == 6

        exported = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=UUID(result["definition_id"]),
        )
        source_graph = parse_bpmn_normative_document(xml)
        exported_graph = parse_bpmn_normative_document(exported["xml"])
        assert normative_graph_equivalent(source_graph, exported_graph)
        reimport = preview_bpmn_xml_import(exported["xml"], error_policy="allow_errors")
        assert reimport["supported_for_commit"] is True, reimport["validation_report"]
        await session.rollback()


def test_preview_retains_condition_language_and_root_data_store_authority():
    conditional = extension_free_bpmn().replace(
        '<bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End"/>',
        '<bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End">'
        '<bpmn:conditionExpression '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:type="bpmn:tFormalExpression" language="urn:feel">approved</bpmn:conditionExpression>'
        '</bpmn:sequenceFlow>',
    )
    preview = preview_bpmn_xml_import(conditional)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert 'language="urn:feel"' in preview["canonical_xml"]
    flow = next(item for item in preview["semantic_document"]["flows"] if item["key"] == "F2")
    assert flow["condition"] == "approved"
    assert flow["condition_language"] == "urn:feel"

    data_store = extension_free_bpmn().replace(
        ' <bpmn:process id="P"',
        ' <bpmn:dataStore id="Store" name="Archive" capacity="100" isUnlimited="false"/>\n'
        ' <bpmn:process id="P"',
    )
    store_preview = preview_bpmn_xml_import(data_store)
    assert store_preview["valid"] is True
    assert store_preview["supported_for_commit"] is True, store_preview["validation_report"]
    assert (
        '<bpmn:dataStore id="Store" name="Archive" capacity="100" isUnlimited="false"/>'
        in store_preview["canonical_xml"]
    )
    assert store_preview["normative_authority"]["occurrence_count"] > 0
    assert "normative_document" not in store_preview["semantic_document"]


def test_preview_canvas_root_encloses_imported_edge_waypoint_extents():
    routed = extension_free_bpmn().replace(
        '<bpmndi:BPMNEdge id="E1" bpmnElement="F1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>',
        '<bpmndi:BPMNEdge id="E1" bpmnElement="F1">'
        '<di:waypoint x="118" y="120"/><di:waypoint x="118" y="-200"/>'
        '<di:waypoint x="270" y="-200"/><di:waypoint x="270" y="98"/>'
        '</bpmndi:BPMNEdge>',
    )
    preview = preview_bpmn_xml_import(routed)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    root = next(
        item for item in preview["diagram"]["shapes"]
        if item["shape_kind"] == "canvas_root"
    )
    assert root["y"] == -224
    assert root["y"] + root["height"] >= 202
    edge = next(item for item in preview["diagram"]["edges"] if item["key"] == "F1")
    assert min(point["y"] for point in edge["waypoints"]) == -200

    document = parse_standard_bpmn_document(routed)
    assert document.diagram is not None
    typed_nodes = {item.key: item for item in document.nodes}
    shape_by_key = {
        item.key: item for item in document.diagram.shapes
        if item.shape_kind == "element" and item.key in typed_nodes
    }
    canvas_nodes = {
        document.process.key: CanvasNodeSnapshot(
            id="process-root",
            semantic_key=document.process.key,
            node_type="bpmnContainer",
            parent_id=None,
            process_id="process-root",
            lane_id=None,
            x=76,
            y=74,
            width=384,
            height=240,
        ),
        **{
            key: CanvasNodeSnapshot(
                id=f"node-{key}",
                semantic_key=key,
                node_type=typed_nodes[key].node_type,
                parent_id="process-root",
                process_id="process-root",
                lane_id=None,
                x=shape.x,
                y=shape.y,
                width=shape.width,
                height=shape.height,
            )
            for key, shape in shape_by_key.items()
        },
    }
    flow_by_key = {item.key: item for item in document.flows}
    canvas_edges = {
        edge.key: CanvasEdgeSnapshot(
            id=f"edge-{edge.key}",
            semantic_key=edge.key,
            source_key=flow_by_key[edge.key].source_key,
            target_key=flow_by_key[edge.key].target_key,
            source_port=edge.source_port,
            target_port=edge.target_port,
            waypoints=tuple((point.x, point.y) for point in edge.waypoints),
            routing="smoothstep",
            flow_kind=flow_by_key[edge.key].flow_kind,
        )
        for edge in document.diagram.edges
    }
    tampered = validate_canvas_state(
        document,
        process_id="process-root",
        nodes=canvas_nodes,
        edges=canvas_edges,
    )
    assert "bpmn_route_outside_canvas_root" in {item.code for item in tampered.findings}


def test_exact_frontend_canonical_io_fixture_is_lossless_and_round_trip_valid():
    source = _frontend_canonical_io_fixture()
    preview = preview_bpmn_xml_import(source)
    assert preview["valid"] is True
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert preview["validation_report"]["canonical_xml"]["valid"] is True
    canonical_xml = preview["canonical_xml"]
    for token in (
        'id="Defs_VisualAudit"',
        'targetNamespace="urn:costruct:e2e:canonical-io"',
        'completionQuantity="2"',
        'completionQuantity="3"',
        "conversationLink",
        "childLaneSet",
        "subProcess",
        "BPMNShape",
    ):
        assert token in canonical_xml
    source_document = parse_standard_bpmn_document(source)
    canonical_document = parse_standard_bpmn_document(canonical_xml)
    assert source_document.definitions_id == canonical_document.definitions_id == "Defs_VisualAudit"
    assert source_document.definitions_target_namespace == canonical_document.definitions_target_namespace
    for document in (source_document, canonical_document):
        assert document.collaboration_element_id == "Collaboration_Order"
        assert document.collaboration_element_name is None
        assert document.process.key == "Participant_Buyer"
        assert document.process.name == "Buyer"
        assert document.process.process_element_id == "Process_Order"
        assert document.process.process_element_name == "Lossless order approval"
        assert document.process.primary_participant_id == "Participant_Buyer"
        assert document.process.primary_participant_name == "Buyer"
        assert document.diagram is not None
        assert document.diagram.diagram_element_id == "Diagram_Order"
        assert document.diagram.plane_element_id == "Plane_Order"
    model_namespace = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"
    source_root = ElementTree.fromstring(source)
    canonical_root = ElementTree.fromstring(canonical_xml)
    source_ids = {
        item.attrib["id"]: item
        for item in source_root.iter()
        if "id" in item.attrib
    }
    canonical_ids = {
        item.attrib["id"]: item
        for item in canonical_root.iter()
        if "id" in item.attrib
    }
    assert len(source_ids) == len(canonical_ids) == 41
    assert set(source_ids) == set(canonical_ids)
    costruct_namespace = "https://costruct.app/schema/bpmn/1.0"

    def interoperable_attributes(item):
        return {
            key: value
            for key, value in item.attrib.items()
            if key != "id"
            and not key.startswith(f"{{{costruct_namespace}}}")
            and key not in {"exporter", "exporterVersion"}
        }

    for xml_id, source_item in source_ids.items():
        canonical_item = canonical_ids[xml_id]
        assert canonical_item.tag == source_item.tag, xml_id
        assert interoperable_attributes(canonical_item) == interoperable_attributes(source_item), xml_id
    process = canonical_root.find(f"{{{model_namespace}}}process")
    participant = canonical_root.find(
        f"{{{model_namespace}}}collaboration/{{{model_namespace}}}participant"
    )
    collaboration = canonical_root.find(f"{{{model_namespace}}}collaboration")
    diagram_element = canonical_root.find(f"{{{di_namespace}}}BPMNDiagram")
    plane_element = canonical_root.find(
        f"{{{di_namespace}}}BPMNDiagram/{{{di_namespace}}}BPMNPlane"
    )
    assert process is not None
    assert process.attrib["id"] == "Process_Order"
    assert process.attrib["name"] == "Lossless order approval"
    assert participant is not None
    assert participant.attrib["id"] == "Participant_Buyer"
    assert participant.attrib["name"] == "Buyer"
    assert participant.attrib["processRef"] == "Process_Order"
    assert collaboration is not None
    assert collaboration.attrib["id"] == "Collaboration_Order"
    assert "name" not in collaboration.attrib
    assert diagram_element is not None and diagram_element.attrib["id"] == "Diagram_Order"
    assert plane_element is not None
    assert plane_element.attrib == {
        "id": "Plane_Order",
        "bpmnElement": "Collaboration_Order",
    }
    participant_shape = next(
        item
        for item in canonical_root.findall(f".//{{{di_namespace}}}BPMNShape")
        if item.attrib.get("bpmnElement") == "Participant_Buyer"
    )
    assert participant_shape.attrib["bpmnElement"] == "Participant_Buyer"
    assert source_document.diagram is not None and canonical_document.diagram is not None
    assert source_document.normative_document is not None
    assert canonical_document.normative_document is not None
    assert normative_graph_equivalent(
        source_document.normative_document,
        canonical_document.normative_document,
    )
    assert normative_native_projection_equivalent(source_document, canonical_document)
    source_diagram = source_document.diagram.model_dump(mode="json")
    canonical_diagram = canonical_document.diagram.model_dump(mode="json")
    for diagram in (source_diagram, canonical_diagram):
        diagram["xml_id_bindings"].sort(key=lambda item: (item["category"], item["key"]))
        diagram["shapes"].sort(key=lambda item: (item["shape_kind"], item["key"]))
        diagram["edges"].sort(key=lambda item: (item["edge_kind"], item["key"]))
    assert source_diagram == canonical_diagram
    source_edges = {item.key: item for item in source_document.diagram.edges}
    canonical_edges = {item.key: item for item in canonical_document.diagram.edges}
    assert canonical_edges == source_edges


def test_normative_process_edit_keeps_title_and_renames_primary_participant():
    document = parse_standard_bpmn_document(_frontend_canonical_io_fixture())
    operation = BpmnPublicEditElementV1(
        semantic_node_key=document.process.key,
        node_type="bpmnContainer",
        name=document.process.process_element_name,
        subtype="",
        primary_participant_name="Client roles",
    )

    authority = edit_normative_element(document, operation)
    selection = document.normative_projection_selection
    assert selection is not None
    projected = project_bpmn_normative_document(
        authority,
        selected_process_occurrence_key=selection.process_occurrence_key,
        selected_diagram_occurrence_key=selection.diagram_occurrence_key,
    ).document

    assert projected.process.name == "Client roles"
    assert projected.process.process_element_name == "Lossless order approval"
    assert projected.process.primary_participant_name == "Client roles"


async def test_exact_frontend_fixture_preview_and_unchanged_commit_share_canvas_acceptance(
    import_project,
):
    user_id, project_id, board_id = import_project
    source = _frontend_canonical_io_fixture()
    preview = preview_bpmn_xml_import(source)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["validation_report"]["projected_canvas"]["valid"] is True

    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": source,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        assert result["current_version_id"]
        post_report = result["validation_report"]["post_validation"]
        assert post_report["valid"] is True, post_report
        assert not {
            "lane_header_clearance_invalid",
            "flow_route_crossing",
        } & {item["code"] for item in post_report["findings"]}
        definition = await session.get(BpmnDefinition, UUID(result["definition_id"]))
        assert definition is not None
        process_node = await session.scalar(select(CanvasNode).where(
            CanvasNode.model_object_id == definition.process_model_object_id,
            CanvasNode.node_type == "bpmnContainer",
        ))
        assert process_node is not None
        assert process_node.label["text"] == "Lossless order approval"
        assert definition.semantic_document["process"]["primary_participant_name"] == "Buyer"
        process_node.layer_index = 4
        await session.flush()
        board = await session.get(Board, board_id)
        assert board is not None
        await patch_bpmn_process(
            session,
            project_id=project_id,
            user_id=user_id,
            command=BpmnProcessPatch(
                board_id=board_id,
                process_id=process_node.id,
                expected_board_revision=board.revision,
            ),
            authoritative_document=parse_standard_bpmn_document(source),
            expected_definition_revision=definition.revision,
        )
        await session.refresh(process_node)
        assert process_node.label["text"] == "Lossless order approval"
        process_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        )))
        assert process_nodes and {item.layer_index for item in process_nodes} == {4}
        exported = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=UUID(result["definition_id"]),
        )
        assert exported["xml"] == preview["canonical_xml"]
        await session.rollback()


async def test_exact_frontend_fixture_fractional_click_anchor_round_trips_exactly(
    import_project,
):
    """Browser click coordinates can require all binary64 round-trip digits."""

    user_id, project_id, board_id = import_project
    source = _frontend_canonical_io_fixture()
    preview = preview_bpmn_xml_import(source)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    selected_view = preview["selected_view"]
    assert selected_view is not None

    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": source,
                "selection": {"view_token": selected_view["view_token"]},
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                    "anchor": {
                        "x": 974.96,
                        "y": 285.25759033203127,
                        "layer_index": 0,
                    },
                },
                "target": {"kind": "new_process"},
            },
        )
        definition = await session.get(BpmnDefinition, UUID(result["definition_id"]))
        assert definition is not None
        stored = BpmnProcessDocument.model_validate(definition.semantic_document)
        assert stored.normative_document is not None
        assert stored.normative_projection_selection is not None
        authoritative = project_bpmn_normative_document(
            stored.normative_document,
            selected_process_occurrence_key=(
                stored.normative_projection_selection.process_occurrence_key
            ),
            selected_diagram_occurrence_key=(
                stored.normative_projection_selection.diagram_occurrence_key
            ),
        ).document
        assert normative_native_projection_equivalent(stored, authoritative)
        assert stored.process.x == 974.96
        assert stored.process.y == 285.25759033203127
        await session.rollback()


@pytest.mark.parametrize(
    "xml",
    [
        extension_free_bpmn().replace(
            '  <bpmn:startEvent id="Start"',
            '  <bpmn:dataObject id="UnreferencedData" name="Data" isCollection="true"/>\n'
            '  <bpmn:startEvent id="Start"',
        ),
        extension_free_bpmn().replace(
            ' <bpmn:process id="P"',
            ' <bpmn:category id="Category"><bpmn:categoryValue id="Value" value="Controls"/></bpmn:category>\n'
            ' <bpmn:process id="P"',
        ),
        extension_free_bpmn().replace(' name="Do work"', ""),
        extension_free_bpmn().replace(
            '<bpmn:task id="Task" name="Do work" />',
            '<bpmn:intermediateCatchEvent id="Task" name="Wait">'
            '<bpmn:timerEventDefinition><bpmn:timeDuration '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:type="bpmn:tFormalExpression" language="urn:feel">PT1M</bpmn:timeDuration>'
            '</bpmn:timerEventDefinition></bpmn:intermediateCatchEvent>',
        ),
        extension_free_bpmn().replace(
            '<bpmn:startEvent id="Start" name="Start"/>',
            '<bpmn:startEvent id="Start" name="Start"><bpmn:outgoing>F1</bpmn:outgoing></bpmn:startEvent>',
        ).replace(
            '<bpmn:task id="Task" name="Do work" />',
            '<bpmn:task id="Task" name="Do work"><bpmn:incoming>F1</bpmn:incoming><bpmn:outgoing>F2</bpmn:outgoing></bpmn:task>',
        ).replace(
            '<bpmn:endEvent id="End" name="End"/>',
            '<bpmn:endEvent id="End" name="End"><bpmn:incoming>F2</bpmn:incoming></bpmn:endEvent>',
        ),
        extension_free_bpmn().replace(
            '  <bpmn:startEvent id="Start"',
            '  <bpmn:dataObjectReference id="DataRef" name="Data"/>\n'
            '  <bpmn:startEvent id="Start"',
        ).replace(
            ' </bpmndi:BPMNPlane>',
            '  <bpmndi:BPMNShape id="SData" bpmnElement="DataRef">'
            '<dc:Bounds x="500" y="220" width="80" height="80"/>'
            '</bpmndi:BPMNShape>\n </bpmndi:BPMNPlane>',
        ),
        extension_free_bpmn().replace(
            '  <bpmn:startEvent id="Start"',
            '  <bpmn:dataStoreReference id="StoreRef" name="Store"/>\n'
            '  <bpmn:startEvent id="Start"',
        ).replace(
            ' </bpmndi:BPMNPlane>',
            '  <bpmndi:BPMNShape id="SStore" bpmnElement="StoreRef">'
            '<dc:Bounds x="500" y="220" width="100" height="70"/>'
            '</bpmndi:BPMNShape>\n </bpmndi:BPMNPlane>',
        ),
        extension_free_bpmn().replace(
            ' </bpmn:process>',
            '  <bpmn:group id="Group"/>\n </bpmn:process>',
        ).replace(
            ' </bpmndi:BPMNPlane>',
            '  <bpmndi:BPMNShape id="SGroup" bpmnElement="Group">'
            '<dc:Bounds x="500" y="220" width="120" height="80"/>'
            '</bpmndi:BPMNShape>\n </bpmndi:BPMNPlane>',
        ),
    ],
)
def test_preview_preserves_structured_semantics_without_native_invention(xml: str):
    source_graph = parse_bpmn_normative_document(xml)
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    exported_graph = parse_bpmn_normative_document(preview["canonical_xml"])
    assert normative_graph_equivalent(source_graph, exported_graph)


def test_preview_rejects_inconsistent_explicit_flow_node_associations():
    xml = extension_free_bpmn().replace(
        '<bpmn:startEvent id="Start" name="Start"/>',
        '<bpmn:startEvent id="Start" name="Start"><bpmn:outgoing>F2</bpmn:outgoing></bpmn:startEvent>',
    )

    preview = preview_bpmn_xml_import(xml)

    assert preview["valid"] is False
    assert preview["supported_for_commit"] is False
    assert "xml_flow_node_outgoing_source_mismatch" in preview["blocker_codes"]
    assert "bpmn_import_not_lossless" not in preview["blocker_codes"]
    findings = preview["validation_report"]["source_xml"]["findings"]
    mismatch = next(
        item
        for item in findings
        if item["code"] == "xml_flow_node_outgoing_source_mismatch"
    )
    assert mismatch["severity"] == "error"
    assert mismatch["element_refs"] == ["xml:Start", "xml:F2", "xml:Task"]


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        (
            extension_free_bpmn().replace(
                ' <bpmn:process id="P"',
                ' <bpmn:message id="M" name="Message"/>\n <bpmn:process id="P"',
            ).replace(
                '<bpmn:startEvent id="Start" name="Start"/>',
                '<bpmn:startEvent id="Start" name="Start" parallelMultiple="true">'
                '<bpmn:messageEventDefinition messageRef="M"/>'
                '</bpmn:startEvent>',
            ),
            "sets parallelMultiple without multiple concrete definitions",
        ),
        (
            _frontend_canonical_io_fixture().replace(
                '<bpmn:childLaneSet id="LaneSet_Teams">',
                '<bpmn:childLaneSet id="LaneSet_Teams" name="Teams">',
            ),
            "Named or attributed childLaneSets are not losslessly representable",
        ),
    ],
)
def test_preview_never_silently_drops_unbound_standard_semantic_tokens(xml: str, message: str):
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True
    assert preview["supported_for_commit"] is False
    assert "bpmn_import_not_lossless" in preview["blocker_codes"]
    assert message in (preview["validation_report"]["parse_error"] or "")


def test_preview_preserves_multiple_processes_and_unprojected_di_appearance():
    multiple = extension_free_bpmn().replace(
        ' <bpmndi:BPMNDiagram id="D">',
        ' <bpmn:process id="P2" name="Second"><bpmn:task id="Other"/></bpmn:process>\n'
        ' <bpmndi:BPMNDiagram id="D">',
    ).replace(
        "</bpmn:definitions>",
        '<bpmndi:BPMNDiagram id="D2"><bpmndi:BPMNPlane id="Plane2" bpmnElement="P2">'
        '<bpmndi:BPMNShape id="SOther" bpmnElement="Other">'
        '<dc:Bounds x="700" y="100" width="100" height="80"/>'
        '</bpmndi:BPMNShape></bpmndi:BPMNPlane></bpmndi:BPMNDiagram>'
        '</bpmn:definitions>',
    )
    multi_preview = preview_bpmn_xml_import(multiple)
    assert multi_preview["supported_for_commit"] is True, multi_preview["validation_report"]
    assert multi_preview["process_count"] == 2
    assert len(multi_preview["available_views"]) == 2
    assert {item["process_xml_id"] for item in multi_preview["available_views"]} == {
        "P", "P2",
    }

    appearance = extension_free_bpmn().replace(
        '<bpmndi:BPMNDiagram id="D">',
        '<bpmndi:BPMNDiagram id="D" name="View">',
    ).replace(
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task"><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>',
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task" isHorizontal="true">'
        '<dc:Bounds x="220" y="98" width="100" height="80"/>'
        '<bpmndi:BPMNLabel><dc:Bounds x="220" y="180" width="100" height="20"/></bpmndi:BPMNLabel>'
        '</bpmndi:BPMNShape>',
    )
    appearance_preview = preview_bpmn_xml_import(appearance)
    assert appearance_preview["supported_for_commit"] is True, appearance_preview["validation_report"]
    assert appearance_preview["blocker_codes"] == []
    assert 'name="View"' in appearance_preview["canonical_xml"]
    assert 'isHorizontal="true"' in appearance_preview["canonical_xml"]


def test_preview_accepts_standard_bpmn_shape_marker_visibility():
    source = extension_free_bpmn().replace(
        '<bpmn:task id="Task" name="Do work" />',
        '<bpmn:exclusiveGateway id="Task" name="Choose"/>',
    ).replace(
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task">',
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task" isMarkerVisible="true">',
    )

    preview = preview_bpmn_xml_import(source)

    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert 'isMarkerVisible="true"' in preview["canonical_xml"]


def test_preview_preserves_explicit_bpmn_label_bounds_in_the_normative_graph():
    labelled = extension_free_bpmn().replace(
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task"><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>',
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task">'
        '<dc:Bounds x="220" y="98" width="100" height="80"/>'
        '<bpmndi:BPMNLabel id="Label_Task">'
        '<dc:Bounds x="220" y="180" width="100" height="20"/>'
        '</bpmndi:BPMNLabel>'
        '</bpmndi:BPMNShape>',
    )

    preview = preview_bpmn_xml_import(labelled)

    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert normative_graph_equivalent(
        parse_bpmn_normative_document(labelled),
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )


@pytest.mark.parametrize("event_tag", ["intermediateCatchEvent", "intermediateThrowEvent"])
def test_preview_preserves_independent_link_event_definition_name(event_tag: str):
    xml = extension_free_bpmn().replace(
        '<bpmn:task id="Task" name="Do work" />',
        f'<bpmn:{event_tag} id="Task" name="Node name">'
        '<bpmn:linkEventDefinition name="Link semantic name"/>'
        f'</bpmn:{event_tag}>',
    )
    source_graph = parse_bpmn_normative_document(xml)
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert normative_graph_equivalent(
        source_graph,
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )


@pytest.mark.parametrize("event_tag", ["startEvent", "intermediateCatchEvent"])
def test_preview_fails_closed_for_parallel_multiple_without_definitions(event_tag: str):
    original = (
        '<bpmn:startEvent id="Start" name="Start"/>'
        if event_tag == "startEvent"
        else '<bpmn:task id="Task" name="Do work" />'
    )
    replacement_id = "Start" if event_tag == "startEvent" else "Task"
    replacement_name = "Start" if event_tag == "startEvent" else "Wait"
    xml = extension_free_bpmn().replace(
        original,
        f'<bpmn:{event_tag} id="{replacement_id}" name="{replacement_name}" parallelMultiple="true"/>',
    )
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is False
    assert "bpmn_import_not_lossless" in preview["blocker_codes"]
    assert "sets parallelMultiple=true without multiple concrete event definitions" in (
        preview["validation_report"]["parse_error"]
    )


def test_preview_preserves_named_conversation_link_in_normative_authority():
    xml = _frontend_canonical_io_fixture().replace(
        'id="ConversationLink_Buyer"',
        'id="ConversationLink_Buyer" name="Buyer discussion link"',
    )
    source_graph = parse_bpmn_normative_document(xml)
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert normative_graph_equivalent(
        source_graph,
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )


def test_preview_preserves_present_but_empty_condition_expression():
    xml = extension_free_bpmn().replace(
        '<bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End"/>',
        '<bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End">'
        '<bpmn:conditionExpression/>'
        '</bpmn:sequenceFlow>',
    )
    source_graph = parse_bpmn_normative_document(xml)
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert normative_graph_equivalent(
        source_graph,
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )


@pytest.mark.parametrize("timer_branch", ["timeDate", "timeDuration", "timeCycle"])
def test_preview_preserves_explicit_empty_timer_branch(timer_branch: str):
    xml = extension_free_bpmn().replace(
        '<bpmn:task id="Task" name="Do work" />',
        '<bpmn:intermediateCatchEvent id="Task" name="Wait">'
        f'<bpmn:timerEventDefinition><bpmn:{timer_branch}/></bpmn:timerEventDefinition>'
        '</bpmn:intermediateCatchEvent>',
    )
    source_graph = parse_bpmn_normative_document(xml)
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert normative_graph_equivalent(
        source_graph,
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )


def test_preview_preserves_empty_lane_set_identity_in_normative_authority():
    xml = extension_free_bpmn().replace(
        ' <bpmn:process id="P" name="Imported process" isExecutable="false">',
        ' <bpmn:process id="P" name="Imported process" isExecutable="false">\n'
        '  <bpmn:laneSet id="EmptyLaneSet"/>',
    )
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert normative_graph_equivalent(
        parse_bpmn_normative_document(xml),
        parse_bpmn_normative_document(preview["canonical_xml"]),
    )


@pytest.mark.parametrize(
    "definition_xml",
    [
        '<bpmn:messageEventDefinition id="ReusableDef"/>',
        '<bpmn:timerEventDefinition id="ReusableDef"/>',
        '<bpmn:signalEventDefinition id="ReusableDef"/>',
        '<bpmn:errorEventDefinition id="ReusableDef"/>',
        '<bpmn:conditionalEventDefinition id="ReusableDef"><bpmn:condition/></bpmn:conditionalEventDefinition>',
        '<bpmn:escalationEventDefinition id="ReusableDef"/>',
        '<bpmn:compensateEventDefinition id="ReusableDef"/>',
        '<bpmn:terminateEventDefinition id="ReusableDef"/>',
        '<bpmn:cancelEventDefinition id="ReusableDef"/>',
        '<bpmn:linkEventDefinition id="ReusableDef" name="Reusable link"/>',
    ],
)
def test_preview_preserves_reusable_root_event_definitions_in_normative_authority(
    definition_xml: str,
):
    xml = extension_free_bpmn().replace(
        ' <bpmn:process id="P"',
        f' {definition_xml}\n <bpmn:process id="P"',
    )
    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert preview["canonical_xml"] is not None
    source = ElementTree.fromstring(xml)
    canonical = ElementTree.fromstring(preview["canonical_xml"])
    source_definition = next(
        item for item in source
        if item.attrib.get("id") == "ReusableDef"
    )
    canonical_definition = next(
        item for item in canonical
        if item.attrib.get("id") == "ReusableDef"
    )
    assert canonical_definition.tag == source_definition.tag
    assert canonical_definition.attrib == source_definition.attrib
    assert [child.tag for child in canonical_definition] == [
        child.tag for child in source_definition
    ]


@pytest.mark.parametrize(
    ("attribute", "expected", "canonical_token"),
    [
        (None, None, None),
        ('triggeredByEvent="false"', False, 'triggeredByEvent="false"'),
        ('triggeredByEvent="0"', False, 'triggeredByEvent="0"'),
        ('triggeredByEvent="true"', True, 'triggeredByEvent="true"'),
        ('triggeredByEvent="1"', True, 'triggeredByEvent="1"'),
    ],
)
def test_subprocess_triggered_by_event_presence_round_trips(
    attribute: str | None,
    expected: bool | None,
    canonical_token: str | None,
):
    suffix = f" {attribute}" if attribute else ""
    xml = extension_free_bpmn().replace(
        '<bpmn:task id="Task" name="Do work" />',
        f'<bpmn:subProcess id="Task" name="Do work"{suffix}/>',
    ).replace(
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task">',
        '<bpmndi:BPMNShape id="S2" bpmnElement="Task" isExpanded="true">',
    )
    preview = preview_bpmn_xml_import(xml)
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    node = next(item for item in preview["semantic_document"]["nodes"] if item["key"] == "Task")
    assert node["triggered_by_event"] is expected
    process_body = preview["canonical_xml"].split('<bpmn:subProcess id="Task"', 1)[1].split(">", 1)[0]
    if canonical_token is None:
        assert "triggeredByEvent" not in process_body
    else:
        assert canonical_token in process_body


async def test_unicode_xml_ids_round_trip_through_commit_and_versioned_export(
    import_project,
):
    long_process_id = "Prøcess_订单_" + ("x" * 180)
    replacements = {
        # xsd:ID/NCName has no 160-character lexical limit.  This stays well
        # inside the canonical import document-byte resource boundary.
        "P": long_process_id,
        "Start": "Début_α",
        "Task": "任务_β",
        "End": "Énd_γ",
        "F1": "流_一",
        "F2": "流_二",
        "D": "图_一",
        "Plane": "平面_一",
        "S1": "形_开始",
        "S2": "形_任务",
        "S3": "形_结束",
        "E1": "边_一",
        "E2": "边_二",
    }
    xml = extension_free_bpmn()
    for source_id, unicode_id in replacements.items():
        xml = xml.replace(f'"{source_id}"', f'"{unicode_id}"')

    preview = preview_bpmn_xml_import(xml)
    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]

    expected_ids = set(replacements.values())

    def xml_ids(raw: str) -> set[str]:
        return {
            item.attrib["id"]
            for item in ElementTree.fromstring(raw).iter()
            if "id" in item.attrib
        }

    assert xml_ids(xml) == expected_ids
    assert xml_ids(preview["canonical_xml"]) == expected_ids
    assert "id" not in ElementTree.fromstring(preview["canonical_xml"]).attrib
    for unicode_id in replacements.values():
        assert unicode_id in preview["canonical_xml"]

    user_id, project_id, board_id = import_project
    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": xml,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])

    async with SessionLocal() as session:
        current = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
        )
        versioned = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current["xml"] == versioned["xml"] == preview["canonical_xml"]
        assert xml_ids(current["xml"]) == expected_ids
        assert current["semantic_sha256"] == versioned["semantic_sha256"]
        assert current["diagram_sha256"] == versioned["diagram_sha256"]


async def test_commit_is_atomic_version_bound_click_placed_and_historically_exportable(import_project):
    user_id, project_id, board_id = import_project
    xml = extension_free_bpmn(task_attributes='completionQuantity="2"')
    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": xml,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                    "anchor": {"x": 800, "y": 600, "layer_index": 4},
                },
                "target": {"kind": "new_process"},
            },
        )
        assert result["current_version_id"]
        assert result["click_target"]["x"] == 800
        assert result["click_target"]["y"] == 600
        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])
        nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == board_id)))
        assert nodes and {item.layer_index for item in nodes} == {4}
        current_export = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition_id,
        )
        historical = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition_id, version_id=version_id,
        )
        assert current_export["xml"] == historical["xml"]
        assert current_export["content_type"] == "application/xml; charset=utf-8"
        assert "completionQuantity=\"2\"" in historical["xml"]

        definition = await session.get(BpmnDefinition, definition_id)
        assert definition is not None and definition.validated_version_id == version_id
        original = historical["xml"]
        definition.canonical_xml = "<changed/>"
        await session.flush()
        historical_again = await export_bpmn_definition_xml(
            session, project_id=project_id, definition_id=definition_id, version_id=version_id,
        )
        assert historical_again["xml"] == original
        await session.rollback()


async def test_new_board_import_rolls_back_board_and_content_on_version_failure(import_project, monkeypatch):
    user_id, project_id, _board_id = import_project

    async def fail_version(*_args, **_kwargs):
        raise RuntimeError("fault injected after BPMN persistence")

    monkeypatch.setattr("app.bpmn.io_service.create_project_version", fail_version)
    async with SessionLocal() as session:
        with pytest.raises(RuntimeError, match="fault injected"):
            await commit_bpmn_xml_import(
                session,
                project_id=project_id,
                user_id=user_id,
                command={
                    "xml": extension_free_bpmn(),
                    "destination": {"kind": "new_board", "name": "Atomic import"},
                    "target": {"kind": "new_process"},
                },
            )
        boards = list(await session.scalars(select(Board).where(Board.name == "Atomic import")))
        assert boards == []


async def test_typed_patch_fails_closed_for_normative_graph_authority(import_project):
    user_id, project_id, board_id = import_project
    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": extension_free_bpmn(),
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        definition_id = UUID(result["definition_id"])
        original = await session.get(BpmnDefinition, definition_id)
        assert original is not None
        original_xml = original.canonical_xml
        original_revision = original.revision

        with pytest.raises(BpmnDomainError) as error:
            await apply_bpmn_operation(
                session,
                project_id=project_id,
                user_id=user_id,
                operation="patch_bpmn_process",
                payload={
                    "board_id": str(board_id),
                    "process_id": result["process_id"],
                    "expected_board_revision": result["board_revision"],
                    "process": {"name": "Silently divergent name"},
                },
            )
        assert error.value.code == "normative_graph_patch_not_supported"
        await session.rollback()

    async with SessionLocal() as session:
        board = await session.get(Board, board_id)
        definition = await session.get(BpmnDefinition, definition_id)
        assert board is not None and board.revision == result["board_revision"]
        assert definition is not None
        assert definition.revision == original_revision
        assert definition.canonical_xml == original_xml
