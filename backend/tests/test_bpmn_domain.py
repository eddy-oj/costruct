from __future__ import annotations

import json
import hashlib
from dataclasses import replace
from uuid import UUID, uuid4
from xml.etree import ElementTree

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.canvas_placement import CanvasPlacementPolicy, CanvasRect
from app.bpmn.conformance import (
    BPMN_PROCESS_MODELING_PROFILE,
    SUPPORTED_ELEMENT_MATRIX,
    process_modeling_conformance_status,
)
from app.bpmn.capabilities import process_modeling_capability_manifest
from app.bpmn.contract import bpmn_specialist_contract
from app.bpmn.completion import evaluate_bpmn_goal_completion_gate
from app.bpmn.geometry_translation import translate_bpmn_document_geometry
from app.bpmn.layout import BpmnLayoutResult, diagram_from_layout, layout_document
from app.bpmn.normalization import normalize_role_lanes
from app.bpmn.rollout import (
    apply_legacy_create_bpmn_process_adapter,
    backfill_bpmn_definitions,
)
from app.bpmn.schemas import BpmnDomainError, BpmnProcessDocument, BpmnValidationFinding
from app.bpmn.service import (
    _provider_validation_message,
    apply_bpmn_operation,
    validate_bpmn_operation,
)
from app.bpmn.validator import (
    CanvasEdgeSnapshot,
    CanvasNodeSnapshot,
    validate_canvas_state,
    validate_document,
)
from app.bpmn.xml_codec import (
    BpmnXmlCodecError,
    canonical_semantic_document,
    parse_bpmn_document,
    serialize_bpmn_document,
)
from app.bpmn.xml_validation import validate_bpmn_xml
from app.bpmn.xsd_validation import verify_pinned_schema_bundle
from app.database import SessionLocal
from app.models import BpmnDefinition, Board, CanvasEdge, CanvasNode, ModelObject, Organization, Project, User
from app.project_versions import create_project_version, reconstruct_version_state


def refund_document() -> dict:
    return {
        "process": {"key": "refund", "name": "Customer refund", "primary_participant_name": "Customer service team"},
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Refund requested", "role": "Customer"},
            {"key": "review", "node_type": "bpmnTask", "name": "Review request", "role": "Support", "task_type": "userTask"},
            {"key": "decision", "node_type": "bpmnGateway", "name": "Eligible?", "role": "Support", "gateway_type": "exclusive"},
            {"key": "issue", "node_type": "bpmnTask", "name": "Issue refund", "role": "Finance", "task_type": "serviceTask"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "Customer notified", "role": "Customer"},
        ],
        "flows": [
            {"key": "request-review", "source_key": "start", "target_key": "review"},
            {"key": "review-decision", "source_key": "review", "target_key": "decision"},
            {"key": "approve", "source_key": "decision", "target_key": "issue", "name": "Approved", "condition": "Eligible"},
            {"key": "decline", "source_key": "decision", "target_key": "end", "name": "Declined", "is_default": True},
            {"key": "issue-end", "source_key": "issue", "target_key": "end"},
        ],
        "lane_inference": {
            "defaults": [
                {"role": "Customer", "lane_key": "customer", "lane_name": "Customer", "order": 0},
                {"role": "Support", "lane_key": "support", "lane_name": "Customer support", "order": 1},
                {"role": "Finance", "lane_key": "finance", "lane_name": "Finance", "order": 2},
            ]
        },
    }


def collaboration_document() -> dict:
    return {
        "process": {"key": "order", "name": "Order collaboration", "primary_participant_name": "Customer"},
        "pools": [{"key": "supplier", "name": "Supplier", "order": 1}],
        "lanes": [
            {"key": "customer", "name": "Customer", "role": "Customer", "order": 0},
            {"key": "supplier-sales", "name": "Sales", "pool_key": "supplier", "role": "Sales", "order": 0},
        ],
        "nodes": [
            {"key": "send", "node_type": "bpmnTask", "name": "Send order", "lane_key": "customer", "role": "Customer"},
            {"key": "receive", "node_type": "bpmnTask", "name": "Receive order", "lane_key": "supplier-sales", "pool_key": "supplier", "role": "Sales"},
        ],
        "flows": [{"key": "order-message", "source_key": "send", "target_key": "receive", "flow_kind": "message"}],
        "lane_inference": {"enabled": False},
    }


def expanded_process_modeling_document() -> dict:
    return {
        "process": {"key": "fulfilment", "name": "Order fulfilment", "primary_participant_name": "Fulfilment team", "minimum_width": 1_500},
        "pools": [{"key": "supplier", "name": "Supplier", "order": 1, "black_box": True}],
        "lanes": [
            {"key": "operations", "name": "Operations", "role": "Operations"},
            {
                "key": "checks-team", "name": "Checks team", "role": "Operations",
                "owner_subprocess_key": "checks",
            },
        ],
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Order received", "lane_key": "operations"},
            {
                "key": "checks", "node_type": "bpmnSubProcess", "name": "Run checks", "lane_key": "operations",
                "loop_characteristic": "multi_instance_sequential", "is_for_compensation": True,
            },
            {
                "key": "check-start", "node_type": "bpmnStartEvent", "name": "Checks start", "lane_key": "checks-team",
                "parent_subprocess_key": "checks",
            },
            {
                "key": "review", "node_type": "bpmnTask", "name": "Human review", "task_type": "userTask",
                "lane_key": "checks-team", "parent_subprocess_key": "checks",
            },
            {
                "key": "check-end", "node_type": "bpmnEndEvent", "name": "Checks complete", "lane_key": "checks-team",
                "parent_subprocess_key": "checks",
            },
            {
                "key": "timeout", "node_type": "bpmnBoundaryEvent", "name": "Review timeout", "lane_key": "operations",
                "attached_to_key": "checks", "event_definition": "timer", "cancel_activity": False,
            },
            {
                "key": "invoke", "node_type": "bpmnCallActivity", "name": "Invoke shipping", "lane_key": "operations",
                "loop_characteristic": "standard", "called_element": "fulfilment",
            },
            {
                "key": "route", "node_type": "bpmnGateway", "name": "Select route", "lane_key": "operations",
                "gateway_type": "complex",
            },
            {"key": "end", "node_type": "bpmnEndEvent", "name": "Order complete", "lane_key": "operations"},
            {
                "key": "order-data", "node_type": "bpmnDataObject", "name": "Order", "lane_key": "operations",
                "collection": True, "data_state": "verified",
            },
            {"key": "archive", "node_type": "bpmnDataStore", "name": "Order archive", "lane_key": "operations", "capacity": 10000},
            {"key": "review-input", "node_type": "bpmnDataInput", "name": "Review input", "lane_key": "operations"},
            {"key": "review-output", "node_type": "bpmnDataOutput", "name": "Review outcome", "lane_key": "operations"},
            {"key": "note", "node_type": "bpmnAnnotation", "name": "Apply refund controls", "lane_key": "operations"},
            {"key": "control-group", "node_type": "bpmnGroup", "name": "Financial controls", "lane_key": "operations", "category_value": "Controls"},
        ],
        "flows": [
            {"key": "start-checks", "source_key": "start", "target_key": "checks"},
            {"key": "checks-invoke", "source_key": "checks", "target_key": "invoke"},
            {"key": "invoke-route", "source_key": "invoke", "target_key": "route"},
            {"key": "primary-route", "source_key": "route", "target_key": "end", "name": "Primary", "condition": "available"},
            {"key": "fallback-route", "source_key": "route", "target_key": "end", "name": "Fallback", "is_default": True},
            {"key": "timeout-end", "source_key": "timeout", "target_key": "end"},
            {"key": "check-start-review", "source_key": "check-start", "target_key": "review"},
            {"key": "review-check-end", "source_key": "review", "target_key": "check-end"},
            {
                "key": "review-data-in", "source_key": "order-data", "target_key": "review",
                "flow_kind": "data_input", "activity_item_key": "review-order-input",
            },
            {
                "key": "review-data-out", "source_key": "review", "target_key": "review-output",
                "flow_kind": "data_output", "activity_item_key": "review-decision-output",
            },
            {
                "key": "note-association", "source_key": "note", "target_key": "invoke", "flow_kind": "association",
                "association_direction": "one",
            },
        ],
        "resources": [{"key": "analyst-resource", "name": "Risk analyst"}],
        "performers": [{
            "key": "review-owner", "activity_key": "review", "performer_type": "potentialOwner",
            "name": "Review owner", "resource_key": "analyst-resource",
        }],
        "messages": [{"key": "supplier-message", "name": "Supplier update"}],
        "correlations": [{"key": "order-correlation", "name": "Order identifier"}],
        "conversations": [{
            "key": "supplier-conversation", "name": "Supplier coordination",
            "participant_keys": ["fulfilment", "supplier"], "correlation_keys": ["order-correlation"],
        }],
        "conversation_links": [
            {"key": "buyer-conversation-link", "conversation_key": "supplier-conversation", "participant_key": "fulfilment"},
            {"key": "supplier-conversation-link", "conversation_key": "supplier-conversation", "participant_key": "supplier"},
        ],
        "lane_inference": {"enabled": False},
    }


@pytest_asyncio.fixture
async def project_board():
    async with SessionLocal() as session:
        user = User(email="bpmn-owner@example.com", display_name="BPMN Owner", password_hash="unused")
        session.add(user)
        await session.flush()
        organization = Organization(name="BPMN workspace")
        session.add(organization)
        await session.flush()
        project = Project(name="BPMN project", owner_id=user.id, organization_id=organization.id)
        session.add(project)
        await session.flush()
        board = Board(project_id=project.id, name="Processes", camera={}, layers=[])
        session.add(board)
        await session.commit()
        return user.id, project.id, board.id


@pytest.mark.asyncio
async def test_ai_bpmn_create_avoids_non_bpmn_canvas_content(project_board) -> None:
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        board = await session.get(Board, board_id)
        board.camera = {"focusX": 450, "focusY": 300}
        session.add(CanvasNode(
            board_id=board_id,
            node_type="container",
            x=0,
            y=0,
            width=900,
            height=600,
            style={},
            label={"text": "Existing architecture"},
            payload={},
            sort_order=0,
        ))
        await session.flush()

        result = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={
                "board_id": str(board_id),
                "expected_board_revision": 0,
                "document": refund_document(),
            },
            placement_policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        )

        resolved = CanvasRect(**{
            "x": result["placement"]["resolvedBounds"]["x"],
            "y": result["placement"]["resolvedBounds"]["y"],
            "width": result["placement"]["resolvedBounds"]["width"],
            "height": result["placement"]["resolvedBounds"]["height"],
        })
        assert result["placement"]["moved"] is True
        assert not resolved.overlaps(CanvasRect(0, 0, 900, 600).expanded(80))
        assert result["post_validation"]["valid"] is True
        assert result["xml_validation"]["valid"] is True
        await session.rollback()


def test_role_defaults_materialize_explicit_lanes_and_assign_nodes():
    document = BpmnProcessDocument.model_validate(refund_document())
    normalized = normalize_role_lanes(document)

    assert [lane.key for lane in normalized.document.lanes] == ["customer", "support", "finance"]
    assert {node.key: node.lane_key for node in normalized.document.nodes} == {
        "start": "customer",
        "review": "support",
        "decision": "support",
        "issue": "finance",
        "end": "customer",
    }
    assert normalized.inferred_lane_keys == ("customer", "support", "finance")
    assert validate_document(normalized.document).valid is True


def test_bpmn_rigid_translation_preserves_diagram_geometry_and_validation() -> None:
    normalized = normalize_role_lanes(BpmnProcessDocument.model_validate(refund_document())).document
    source_layout = layout_document(normalized)
    source = normalized.model_copy(update={"diagram": diagram_from_layout(normalized, source_layout)})

    translated = translate_bpmn_document_geometry(source, dx=750, dy=-320)
    translated_layout = layout_document(translated)

    assert translated.process.x == source.process.x + 750
    assert translated.process.y == source.process.y - 320
    assert translated.diagram is not None and source.diagram is not None
    for source_shape, shape in zip(source.diagram.shapes, translated.diagram.shapes, strict=True):
        assert shape.key == source_shape.key
        assert shape.x == source_shape.x + 750
        assert shape.y == source_shape.y - 320
    assert translated_layout.nodes["review"].x == source_layout.nodes["review"].x + 750
    assert translated_layout.nodes["review"].y == source_layout.nodes["review"].y - 320
    assert validate_document(translated).valid is True


def test_sequence_and_message_flow_participant_rules_are_errors():
    document = collaboration_document()
    document["flows"] = [
        {"key": "bad-sequence", "source_key": "send", "target_key": "receive", "flow_kind": "sequence"},
        {"key": "bad-message", "source_key": "send", "target_key": "send", "flow_kind": "message"},
    ]
    report = validate_document(BpmnProcessDocument.model_validate(document))
    codes = {finding.code for finding in report.findings}

    assert report.valid is False
    assert "sequence_flow_crosses_participant" in codes
    assert "message_flow_inside_participant" in codes


def test_event_based_gateway_requires_catching_event_or_receive_task_targets():
    valid = {
        "process": {"key": "wait", "name": "Wait for outcome"},
        "lanes": [{"key": "owner", "name": "Owner"}],
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Start", "lane_key": "owner"},
            {"key": "choice", "node_type": "bpmnGateway", "name": "Wait", "gateway_type": "event_based", "lane_key": "owner"},
            {
                "key": "timer", "node_type": "bpmnIntermediateEvent", "name": "Timer", "event_definition": "timer",
                "event_behavior": "catch", "lane_key": "owner",
            },
            {"key": "receive", "node_type": "bpmnTask", "name": "Receive", "task_type": "receiveTask", "lane_key": "owner"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End", "lane_key": "owner"},
        ],
        "flows": [
            {"key": "to-choice", "source_key": "start", "target_key": "choice"},
            {"key": "to-timer", "source_key": "choice", "target_key": "timer"},
            {"key": "to-receive", "source_key": "choice", "target_key": "receive"},
            {"key": "timer-end", "source_key": "timer", "target_key": "end"},
            {"key": "receive-end", "source_key": "receive", "target_key": "end"},
        ],
        "lane_inference": {"enabled": False},
    }
    assert validate_document(BpmnProcessDocument.model_validate(valid)).valid is True

    valid["nodes"][3] = {"key": "receive", "node_type": "bpmnTask", "name": "Work", "task_type": "userTask", "lane_key": "owner"}
    report = validate_document(BpmnProcessDocument.model_validate(valid))
    assert "event_based_gateway_target_invalid" in {finding.code for finding in report.findings}


def _port_point(geometry, port: str, offset: float = 0.5) -> tuple[float, float]:
    if port == "left":
        return geometry.x, geometry.y + geometry.height * offset
    if port == "right":
        return geometry.x + geometry.width, geometry.y + geometry.height * offset
    if port == "top":
        return geometry.x + geometry.width * offset, geometry.y
    return geometry.x + geometry.width * offset, geometry.y + geometry.height


def _assert_minimal_orthogonal_route(points: list[tuple[float, float]]) -> None:
    assert all(
        first[0] == second[0] or first[1] == second[1]
        for first, second in zip(points, points[1:], strict=False)
    )
    assert all(first != second for first, second in zip(points, points[1:], strict=False))
    assert all(
        not (
            (first[0] == middle[0] == last[0])
            or (first[1] == middle[1] == last[1])
        )
        for first, middle, last in zip(points, points[1:], points[2:], strict=False)
    )


def test_layout_persists_minimal_orthogonal_elbows():
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(refund_document())).document
    layout = layout_document(document)

    assert all(flow.routing == "smoothstep" for flow in layout.flows.values())
    for flow in document.flows:
        route = layout.flows[flow.key]
        assert route.source_port in {"left", "right", "top", "bottom"}
        assert route.target_port in {"left", "right", "top", "bottom"}
        points = [
            _port_point(layout.nodes[flow.source_key], route.source_port),
            *((point.x, point.y) for point in route.waypoints),
            _port_point(layout.nodes[flow.target_key], route.target_port),
        ]
        _assert_minimal_orthogonal_route(points)
    assert layout.nodes["start"].parent_key == "customer"
    assert layout.nodes["issue"].parent_key == "finance"


def test_bpmn_route_anchor_offsets_round_trip_through_di_and_canonical_xml() -> None:
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "anchors", "name": "Anchor offsets"},
        "nodes": [
            {"key": "a", "node_type": "bpmnTask", "name": "A", "rank": 0},
            {"key": "b", "node_type": "bpmnTask", "name": "B", "rank": 1},
        ],
        "flows": [{
            "key": "a-b",
            "source_key": "a",
            "target_key": "b",
            "source_port": "right",
            "target_port": "left",
            "source_offset": 0.25,
            "target_offset": 0.75,
        }],
        "lane_inference": {"enabled": False},
    })

    layout = layout_document(document)
    route = layout.flows["a-b"]
    assert route.source_offset == 0.25
    assert route.target_offset == 0.75
    assert _port_point(layout.nodes["a"], route.source_port, route.source_offset) == (
        layout.nodes["a"].x + layout.nodes["a"].width,
        layout.nodes["a"].y + layout.nodes["a"].height * 0.25,
    )
    diagram = diagram_from_layout(document, layout)
    persisted = layout_document(document.model_copy(update={"diagram": diagram}))
    assert persisted.flows["a-b"].source_offset == 0.25
    assert persisted.flows["a-b"].target_offset == 0.75

    canonical = serialize_bpmn_document(document, layout)
    decoded = parse_bpmn_document(canonical.xml)
    decoded_edge = next(edge for edge in decoded.diagram.edges if edge.key == "a-b")
    assert decoded_edge.source_offset == 0.25
    assert decoded_edge.target_offset == 0.75


def test_bpmn_route_anchor_offsets_accept_only_twelve_point_grid_values() -> None:
    payload = {
        "process": {"key": "anchors", "name": "Anchor offsets"},
        "nodes": [
            {"key": "a", "node_type": "bpmnTask", "name": "A"},
            {"key": "b", "node_type": "bpmnTask", "name": "B"},
        ],
        "flows": [{
            "key": "a-b",
            "source_key": "a",
            "target_key": "b",
            "source_offset": 0.33,
        }],
        "lane_inference": {"enabled": False},
    }

    with pytest.raises(ValueError, match="source_offset"):
        BpmnProcessDocument.model_validate(payload)


def test_layout_routes_around_unconnected_rank_obstacle_and_validator_rejects_direct_crossing():
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "route", "name": "Obstacle routing"},
        "lanes": [{"key": "work", "name": "Work"}],
        "nodes": [
            {"key": "a", "node_type": "bpmnTask", "name": "A", "lane_key": "work", "rank": 0},
            {"key": "block", "node_type": "bpmnTask", "name": "Block", "lane_key": "work", "rank": 1},
            {"key": "z", "node_type": "bpmnTask", "name": "Z", "lane_key": "work", "rank": 2},
        ],
        "flows": [{"key": "a-z", "source_key": "a", "target_key": "z"}],
        "lane_inference": {"enabled": False},
    })
    layout = layout_document(document)
    route = layout.flows["a-z"]
    points = [
        _port_point(layout.nodes["a"], route.source_port),
        *((point.x, point.y) for point in route.waypoints),
        _port_point(layout.nodes["z"], route.target_port),
    ]
    _assert_minimal_orthogonal_route(points)
    block = layout.nodes["block"]
    for first, second in zip(points, points[1:], strict=False):
        if first[1] == second[1]:
            assert not (
                block.y - 8 < first[1] < block.y + block.height + 8
                and max(min(first[0], second[0]), block.x - 8)
                < min(max(first[0], second[0]), block.x + block.width + 8)
            )
        else:
            assert not (
                block.x - 8 < first[0] < block.x + block.width + 8
                and max(min(first[1], second[1]), block.y - 8)
                < min(max(first[1], second[1]), block.y + block.height + 8)
            )

    node_types = {document.process.key: "bpmnContainer", "work": "bpmnLane", **{
        node.key: node.node_type for node in document.nodes
    }}
    snapshots = {
        key: CanvasNodeSnapshot(
            id=key,
            semantic_key=key,
            node_type=node_types[key],
            parent_id=geometry.parent_key,
            process_id="route",
            lane_id="work" if key in {"a", "block", "z"} else None,
            x=geometry.x,
            y=geometry.y,
            width=geometry.width,
            height=geometry.height,
        )
        for key, geometry in layout.nodes.items()
    }
    crossing = CanvasEdgeSnapshot(
        id="a-z",
        semantic_key="a-z",
        source_key="a",
        target_key="z",
        source_port="right",
        target_port="left",
        waypoints=(),
        routing="smoothstep",
        flow_kind="sequence",
    )
    report = validate_canvas_state(
        document,
        process_id="route",
        nodes=snapshots,
        edges={"a-z": crossing},
    )
    assert "flow_route_intersects_element" in {finding.code for finding in report.findings}


def test_collaboration_participants_are_peer_non_overlapping_di_bands():
    document = BpmnProcessDocument.model_validate(collaboration_document())
    layout = layout_document(document)
    buyer = layout.participants["order"]
    seller = layout.participants["supplier"]

    assert buyer.y + buyer.height <= seller.y or seller.y + seller.height <= buyer.y
    assert layout.nodes["order"].y <= buyer.y
    assert layout.nodes["order"].y + layout.nodes["order"].height >= seller.y + seller.height

    canonical = serialize_bpmn_document(document, layout)
    result = validate_bpmn_xml(canonical.xml)
    assert result.report.valid is True, [item.model_dump() for item in result.report.findings]

    root = ElementTree.fromstring(canonical.xml)
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"
    dc_namespace = "http://www.omg.org/spec/DD/20100524/DC"
    buyer_id = canonical.element_ids["participant:order"]
    seller_id = canonical.element_ids["participant:supplier"]
    shapes = {
        item.attrib.get("bpmnElement"): item
        for item in root.findall(f".//{{{di_namespace}}}BPMNShape")
    }
    buyer_bounds = shapes[buyer_id].find(f"{{{dc_namespace}}}Bounds")
    seller_bounds = shapes[seller_id].find(f"{{{dc_namespace}}}Bounds")
    assert buyer_bounds is not None and seller_bounds is not None
    seller_bounds.attrib.update(buyer_bounds.attrib)
    overlap_result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))
    assert "di_participant_overlap" in {item.code for item in overlap_result.report.findings}


def test_primary_process_and_participant_xml_identities_round_trip_separately():
    document = BpmnProcessDocument.model_validate({
        "definitions_id": "Definitions_Order",
        "process": {
            "key": "buyer",
            "name": "Buyer",
            "process_element_id": "Process_Order",
            "process_element_name": "Lossless order approval",
            "primary_participant_id": "Participant_Buyer",
            "primary_participant_name": "Buyer",
        },
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Start"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End"},
        ],
        "flows": [{"key": "finish", "source_key": "start", "target_key": "end"}],
        "lane_inference": {"enabled": False},
    })
    canonical = serialize_bpmn_document(document, layout_document(document))
    root = ElementTree.fromstring(canonical.xml)
    model_namespace = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"

    process = root.find(f"{{{model_namespace}}}process")
    participant = root.find(
        f"{{{model_namespace}}}collaboration/{{{model_namespace}}}participant"
    )
    assert process is not None
    assert process.attrib["id"] == "Process_Order"
    assert process.attrib["name"] == "Lossless order approval"
    assert participant is not None
    assert participant.attrib == {
        "id": "Participant_Buyer",
        "name": "Buyer",
        "processRef": "Process_Order",
        "{https://costruct.app/schema/bpmn/1.0}key": "buyer",
    }
    assert canonical.element_ids["process:buyer"] == "Process_Order"
    assert canonical.element_ids["participant:buyer"] == "Participant_Buyer"
    assert any(
        shape.attrib.get("bpmnElement") == "Participant_Buyer"
        for shape in root.findall(f".//{{{di_namespace}}}BPMNShape")
    )
    assert validate_bpmn_xml(canonical.xml).report.valid is True
    parsed = parse_bpmn_document(canonical.xml)
    assert canonical_semantic_document(parsed) == canonical_semantic_document(document)


def test_xml_di_rejects_lane_outside_participant_and_edges_detached_from_endpoints():
    document = BpmnProcessDocument.model_validate(collaboration_document())
    canonical = serialize_bpmn_document(document, layout_document(document))
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"
    dc_namespace = "http://www.omg.org/spec/DD/20100524/DC"
    waypoint_namespace = "http://www.omg.org/spec/DD/20100524/DI"

    root = ElementTree.fromstring(canonical.xml)
    lane_id = canonical.element_ids["lane:customer"]
    lane_shape = next(
        item for item in root.findall(f".//{{{di_namespace}}}BPMNShape")
        if item.attrib.get("bpmnElement") == lane_id
    )
    lane_bounds = lane_shape.find(f"{{{dc_namespace}}}Bounds")
    assert lane_bounds is not None
    lane_bounds.set("x", str(float(lane_bounds.attrib["x"]) + 10_000))
    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))
    assert "di_lane_outside_container" in {item.code for item in result.report.findings}

    root = ElementTree.fromstring(canonical.xml)
    task_id = canonical.element_ids["node:send"]
    task_shape = next(
        item for item in root.findall(f".//{{{di_namespace}}}BPMNShape")
        if item.attrib.get("bpmnElement") == task_id
    )
    task_bounds = task_shape.find(f"{{{dc_namespace}}}Bounds")
    assert task_bounds is not None
    task_bounds.set("x", "999999")
    task_bounds.set("y", "999999")
    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))
    assert "di_element_outside_container" in {item.code for item in result.report.findings}

    root = ElementTree.fromstring(canonical.xml)
    edge = root.find(f".//{{{di_namespace}}}BPMNEdge")
    assert edge is not None
    for point in edge.findall(f"{{{waypoint_namespace}}}waypoint"):
        point.set("x", str(float(point.attrib["x"]) + 10_000))
        point.set("y", str(float(point.attrib["y"]) + 10_000))
    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))
    codes = {item.code for item in result.report.findings}
    assert "di_edge_source_not_anchored" in codes
    assert "di_edge_target_not_anchored" in codes


def test_black_box_participant_is_a_typed_message_flow_endpoint_with_di():
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "pizza-shop", "name": "Pizza Shop"},
        "pools": [{"key": "customer", "name": "Customer", "black_box": True}],
        "lanes": [{"key": "service", "name": "Customer Service"}],
        "nodes": [
            {"key": "receive-order", "node_type": "bpmnTask", "name": "Receive order", "lane_key": "service"},
        ],
        "flows": [
            {"key": "customer-order", "source_key": "customer", "target_key": "receive-order", "flow_kind": "message"},
        ],
        "lane_inference": {"enabled": False},
    })
    assert validate_document(document).valid is True
    layout = layout_document(document)
    route = layout.flows["customer-order"]
    assert route.routing == "smoothstep"
    assert layout.participants["customer"].key == "customer"

    canonical = serialize_bpmn_document(document, layout)
    customer_id = canonical.element_ids["participant:customer"]
    task_id = canonical.element_ids["node:receive-order"]
    root = ElementTree.fromstring(canonical.xml)
    model_namespace = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    message_flow = root.find(f".//{{{model_namespace}}}messageFlow")
    assert message_flow is not None
    assert message_flow.attrib["sourceRef"] == customer_id
    assert message_flow.attrib["targetRef"] == task_id
    assert validate_bpmn_xml(canonical.xml).report.valid is True


def test_pizza_shop_and_customer_pool_bands_do_not_overlap_lanes_or_each_other():
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "pizza-shop", "name": "Pizza Shop"},
        "pools": [{"key": "customer", "name": "Customer", "black_box": True}],
        "lanes": [
            {"key": "customer-service", "name": "Customer Service", "role": "Customer Service", "order": 0},
            {"key": "finance", "name": "Finance", "role": "Finance", "order": 1},
        ],
        "nodes": [
            {"key": "order", "node_type": "bpmnStartEvent", "name": "Order", "lane_key": "customer-service"},
            {"key": "prepare", "node_type": "bpmnTask", "name": "Prepare", "lane_key": "customer-service"},
            {"key": "charge", "node_type": "bpmnTask", "name": "Charge", "lane_key": "finance"},
            {"key": "done", "node_type": "bpmnEndEvent", "name": "Done", "lane_key": "finance"},
        ],
        "flows": [
            {"key": "order-prepare", "source_key": "order", "target_key": "prepare"},
            {"key": "prepare-charge", "source_key": "prepare", "target_key": "charge"},
            {"key": "charge-done", "source_key": "charge", "target_key": "done"},
        ],
        "lane_inference": {"enabled": False},
    })
    layout = layout_document(document)
    shop = layout.participants["pizza-shop"]
    customer = layout.participants["customer"]
    assert shop.y + shop.height <= customer.y
    for lane_key in ("customer-service", "finance"):
        lane = layout.nodes[lane_key]
        assert lane.y >= shop.y + 48
        assert lane.y + lane.height <= shop.y + shop.height
    canonical = serialize_bpmn_document(document, layout)
    assert validate_bpmn_xml(canonical.xml).report.valid is True


def nested_lane_document() -> dict:
    return {
        "process": {"key": "nested-lanes", "name": "Nested responsibility lanes", "primary_participant_name": "Operations team"},
        "lanes": [
            {"key": "operations", "name": "Operations", "order": 0},
            {
                "key": "customer-service", "name": "Customer Service",
                "parent_lane_key": "operations", "role": "Customer Service", "order": 0,
            },
            {
                "key": "finance", "name": "Finance",
                "parent_lane_key": "operations", "role": "Finance", "order": 1,
            },
        ],
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Request", "lane_key": "customer-service"},
            {"key": "review", "node_type": "bpmnTask", "name": "Review", "lane_key": "customer-service"},
            {"key": "refund", "node_type": "bpmnTask", "name": "Refund", "lane_key": "finance"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "Done", "lane_key": "finance"},
        ],
        "flows": [
            {"key": "start-review", "source_key": "start", "target_key": "review"},
            {"key": "review-refund", "source_key": "review", "target_key": "refund"},
            {"key": "refund-end", "source_key": "refund", "target_key": "end"},
        ],
        "lane_inference": {"enabled": False},
    }


def test_nested_lane_sets_validate_layout_and_xml_round_trip():
    document = BpmnProcessDocument.model_validate(nested_lane_document())
    assert validate_document(document).valid is True
    layout = layout_document(document)
    parent = layout.nodes["operations"]
    for child_key in ("customer-service", "finance"):
        child = layout.nodes[child_key]
        assert child.parent_key == "operations"
        assert child.x >= parent.x and child.y >= parent.y
        assert child.x + child.width <= parent.x + parent.width
        assert child.y + child.height <= parent.y + parent.height
    canonical = serialize_bpmn_document(document, layout)
    assert "childLaneSet" in canonical.xml
    assert validate_bpmn_xml(canonical.xml).report.valid is True
    assert parse_bpmn_document(canonical.xml).model_copy(update={"diagram": None}).model_dump(mode="json") == canonical_semantic_document(document).model_dump(mode="json")


def test_deep_expanded_subprocesses_layout_and_round_trip_without_flattening():
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "deep", "name": "Deep process"},
        "lanes": [
            {"key": "owner", "name": "Owner"},
            {"key": "outer-lane", "name": "Outer team", "owner_subprocess_key": "outer"},
            {"key": "inner-lane", "name": "Inner team", "owner_subprocess_key": "inner"},
            {"key": "inner-specialist", "name": "Specialist", "parent_lane_key": "inner-lane"},
        ],
        "nodes": [
            {"key": "outer", "node_type": "bpmnSubProcess", "name": "Outer", "lane_key": "owner"},
            {
                "key": "inner", "node_type": "bpmnSubProcess", "name": "Inner",
                "lane_key": "outer-lane", "parent_subprocess_key": "outer",
            },
            {
                "key": "work", "node_type": "bpmnTask", "name": "Work",
                "lane_key": "inner-specialist", "parent_subprocess_key": "inner",
            },
        ],
        "lane_inference": {"enabled": False},
    })
    report = validate_document(document)
    assert report.valid is True, [item.model_dump() for item in report.findings if item.severity == "error"]
    layout = layout_document(document)
    outer = layout.nodes["outer"]
    outer_lane = layout.nodes["outer-lane"]
    inner = layout.nodes["inner"]
    inner_lane = layout.nodes["inner-lane"]
    inner_specialist = layout.nodes["inner-specialist"]
    work = layout.nodes["work"]
    assert outer_lane.parent_key == "outer" and inner.parent_key == "outer-lane"
    assert inner_lane.parent_key == "inner" and inner_specialist.parent_key == "inner-lane"
    assert work.parent_key == "inner-specialist"
    assert outer_lane.x >= outer.x and outer_lane.x + outer_lane.width <= outer.x + outer.width
    assert inner.x >= outer_lane.x and inner.x + inner.width <= outer_lane.x + outer_lane.width
    assert work.x >= inner_lane.x and work.x + work.width <= inner_lane.x + inner_lane.width
    canonical = serialize_bpmn_document(document, layout)
    assert canonical.xml.count("<bpmn:subProcess") == 2
    assert "childLaneSet" in canonical.xml
    assert canonical.xml.count('isExpanded="true"') == 2
    assert validate_bpmn_xml(canonical.xml).report.valid is True
    assert parse_bpmn_document(canonical.xml).model_copy(update={"diagram": None}).model_dump(mode="json") == canonical_semantic_document(document).model_dump(mode="json")


def test_nested_subprocess_direct_io_is_semantically_forbidden():
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "nested-io", "name": "Nested IO"},
        "lanes": [
            {"key": "owner", "name": "Owner"},
            {"key": "outer-lane", "name": "Outer team", "owner_subprocess_key": "outer"},
        ],
        "nodes": [
            {"key": "outer", "node_type": "bpmnSubProcess", "name": "Outer", "lane_key": "owner"},
            {
                "key": "request", "node_type": "bpmnDataInput", "name": "Request", "lane_key": "outer-lane",
                "parent_subprocess_key": "outer", "data_state": "verified",
            },
            {
                "key": "work", "node_type": "bpmnTask", "name": "Work", "lane_key": "outer-lane",
                "parent_subprocess_key": "outer",
            },
            {
                "key": "response", "node_type": "bpmnDataOutput", "name": "Response", "lane_key": "outer-lane",
                "parent_subprocess_key": "outer",
            },
        ],
        "flows": [
            {
                "key": "input", "source_key": "request", "target_key": "work", "flow_kind": "data_input",
                "activity_item_key": "work-request-input", "name": "request data",
            },
            {
                "key": "output", "source_key": "work", "target_key": "response", "flow_kind": "data_output",
                "activity_item_key": "work-response-output", "name": "response data",
            },
        ],
        "lane_inference": {"enabled": False},
    })
    report = validate_document(document)
    assert report.valid is False
    assert "activity_io_embedded_subprocess_forbidden" in {
        item.code for item in report.findings if item.severity == "error"
    }


async def test_nested_lane_canvas_parentage_is_persisted(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        result = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={
                "board_id": str(board_id),
                "expected_board_revision": 0,
                "document": nested_lane_document(),
            },
        )
        await session.commit()
        lanes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.node_type == "bpmnLane",
            CanvasNode.deleted_at.is_(None),
        )))

    by_key = {lane.payload["bpmn_semantic_key"]: lane for lane in lanes}
    assert by_key["customer-service"].parent_node_id == by_key["operations"].id
    assert by_key["finance"].parent_node_id == by_key["operations"].id
    assert result["post_validation"]["valid"] is True
    assert result["xml_validation"]["valid"] is True


def test_expanded_process_modeling_families_validate_and_round_trip_canonically():
    document = BpmnProcessDocument.model_validate(expanded_process_modeling_document())
    report = validate_document(document)
    assert report.valid is True, [finding.model_dump() for finding in report.findings if finding.severity == "error"]

    layout = layout_document(document)
    canonical = serialize_bpmn_document(document, layout)
    decoded = parse_bpmn_document(canonical.xml)
    xml_report = validate_bpmn_xml(canonical.xml).report

    assert decoded.model_copy(update={"diagram": None}).model_dump(mode="json") == canonical_semantic_document(document).model_dump(mode="json")
    assert serialize_bpmn_document(decoded, layout).xml == canonical.xml
    assert xml_report.valid is True, [finding.model_dump() for finding in xml_report.findings if finding.severity == "error"]
    assert layout.nodes["review"].parent_key == "checks-team"
    assert layout.nodes["timeout"].parent_key == "checks"
    assert set(layout.conversation_links) == {"buyer-conversation-link", "supplier-conversation-link"}
    root = ElementTree.fromstring(canonical.xml)
    model_namespace = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    call_activity = root.find(f".//{{{model_namespace}}}callActivity")
    process = root.find(f".//{{{model_namespace}}}process")
    data_store = root.find(f".//{{{model_namespace}}}dataStore")
    assert call_activity is not None and process is not None
    assert call_activity.attrib["calledElement"] == process.attrib["id"]
    assert data_store is not None
    assert data_store.attrib["capacity"] == "10000"
    assert data_store.attrib["isUnlimited"] == "false"


def test_node_subtype_metadata_rejects_unrepresentable_combinations():
    base = {
        "process": {"key": "strict", "name": "Strict"},
        "lane_inference": {"enabled": False},
    }
    with pytest.raises(ValueError, match="both ad hoc and a transaction"):
        BpmnProcessDocument.model_validate(base | {"nodes": [{
            "key": "sub", "node_type": "bpmnSubProcess", "name": "Sub",
            "is_ad_hoc": True, "is_transaction": True,
        }]})
    with pytest.raises(ValueError, match="collection is only valid"):
        BpmnProcessDocument.model_validate(base | {"nodes": [{
            "key": "store", "node_type": "bpmnDataStore", "name": "Store",
            "collection": True,
        }]})
    for node_type in ("bpmnDataObject", "bpmnDataInput", "bpmnDataOutput"):
        with pytest.raises(ValueError, match="capacity is only valid"):
            BpmnProcessDocument.model_validate(base | {"nodes": [{
                "key": "data", "node_type": node_type, "name": "Data",
                "capacity": 10,
            }]})


def test_pinned_xsd_capability_inventory_is_contextual_and_exhaustive():
    manifest = process_modeling_capability_manifest()

    assert manifest["schema_bundle_sha256"] == "69ad0e70b82a2ae1481ccb4b8448834bc9be43c4ec3c62fb09d48538864e0a87"
    assert manifest["manifest_sha256"] == "f79f406e995b91436f71bb08928a88e680dc5fbc4f77b51f1ea82f38e34f5b86"
    assert manifest["counts"] == {
        "global_elements": 154,
        "effective_element_placements": 1266,
        "effective_attribute_placements": 456,
        "effective_compositors": 352,
        "effective_wildcards": 146,
        "classified_rows": 2374,
        "complete_evidence_rows": 0,
        "missing_evidence_rows": 2374,
    }
    assert manifest["conformance_ready"] is False
    assert len(manifest["gap_evidence_ids"]) == 2123
    assert all(item["source_line"] > 0 for item in manifest["element_placements"])
    assert all(item["evidence"]["evidence_id"] for item in manifest["element_placements"])


def test_structured_semantic_passthrough_and_native_attributes_round_trip_and_pass_xsd():
    payload = refund_document()
    payload["messages"] = [{
        "key": "ExternalRefundMessage",
        "name": "External refund message",
    }]
    message_xml_id = "message_ExternalRefundMessage_" + hashlib.sha256(
        b"message:ExternalRefundMessage"
    ).hexdigest()[:10]
    payload["semantic_extensions"] = [
        {
            "key": "refund-interface",
            "anchor_key": "definitions",
            "element": {
                "local_name": "interface",
                "attributes": [
                    {"local_name": "id", "value": "Interface_Refund"},
                    {"local_name": "name", "value": "Refund service"},
                ],
                "children": [{
                    "local_name": "operation",
                    "attributes": [
                        {"local_name": "id", "value": "Operation_Refund"},
                        {"local_name": "name", "value": "Issue refund"},
                    ],
                        "children": [{"local_name": "inMessageRef", "text": message_xml_id}],
                }],
            },
        },
        {
            "key": "case-property",
            "anchor_key": "refund",
            "element": {
                "local_name": "property",
                "attributes": [
                    {"local_name": "id", "value": "Property_Case"},
                    {"local_name": "name", "value": "Case identifier"},
                ],
            },
        },
    ]
    payload["native_attribute_bindings"] = [{
        "key": "gateway-direction",
        "target_key": "decision",
        "attributes": [{"local_name": "gatewayDirection", "value": "Diverging"}],
    }]
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(payload)).document
    report = validate_document(document)
    assert report.valid is True
    canonical = serialize_bpmn_document(document, layout_document(document))
    xml_report = validate_bpmn_xml(canonical.xml).report

    assert xml_report.valid is True, [item.model_dump() for item in xml_report.findings if item.severity == "error"]
    assert "<bpmn:interface" in canonical.xml
    assert "gatewayDirection=\"Diverging\"" in canonical.xml
    assert parse_bpmn_document(canonical.xml).model_copy(update={"diagram": None}).model_dump(mode="json") == canonical_semantic_document(document).model_dump(mode="json")


def test_unclassified_or_native_passthrough_fails_closed():
    payload = refund_document()
    payload["semantic_extensions"] = [{
        "key": "bad-extension",
        "anchor_key": "refund",
        "element": {"local_name": "notInPinnedSchema"},
    }]
    report = validate_document(BpmnProcessDocument.model_validate(payload))
    assert "semantic_extension_element_unclassified" in {item.code for item in report.findings}

    payload["semantic_extensions"][0]["element"] = {"local_name": "task"}
    report = validate_document(BpmnProcessDocument.model_validate(payload))
    assert "semantic_extension_native_element_duplicate" in {item.code for item in report.findings}

    payload["semantic_extensions"][0]["element"] = {
        "local_name": "flowElement",
        "attributes": [{"local_name": "id", "value": "Abstract_Flow_Element"}],
    }
    report = validate_document(BpmnProcessDocument.model_validate(payload))
    assert "semantic_extension_abstract_element" in {item.code for item in report.findings}


def test_semantic_passthrough_parent_context_and_native_attribute_enums_fail_pre_validation():
    payload = refund_document()
    payload["semantic_extensions"] = [{
        "key": "misplaced-interface",
        "anchor_key": "review",
        "element": {
            "local_name": "interface",
            "attributes": [
                {"local_name": "id", "value": "Interface_Misplaced"},
                {"local_name": "name", "value": "Misplaced service"},
            ],
            "children": [{
                "local_name": "operation",
                "attributes": [
                    {"local_name": "id", "value": "Operation_Misplaced"},
                    {"local_name": "name", "value": "Misplaced operation"},
                ],
                "children": [{"local_name": "inMessageRef", "text": "ExternalMessage"}],
            }],
        },
    }]
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(payload)).document
    report = validate_document(document)
    assert "semantic_extension_context_invalid" in {item.code for item in report.findings}
    with pytest.raises(BpmnXmlCodecError, match="not permitted below"):
        serialize_bpmn_document(document, layout_document(document))

    payload = refund_document()
    payload["native_attribute_bindings"] = [{
        "key": "bad-gateway-direction",
        "target_key": "decision",
        "attributes": [{"local_name": "gatewayDirection", "value": "Banana"}],
    }]
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(payload)).document
    report = validate_document(document)
    assert "native_attribute_value_invalid" in {item.code for item in report.findings}
    with pytest.raises(BpmnXmlCodecError, match="must be one of"):
        serialize_bpmn_document(document, layout_document(document))


def test_native_attribute_bindings_cannot_override_typed_semantics_or_duplicate_targets():
    payload = refund_document()
    payload["nodes"][1]["is_for_compensation"] = True
    payload["native_attribute_bindings"] = [
        {
            "key": "typed-overrides",
            "target_key": "review",
            "attributes": [
                {"local_name": "name", "value": "XML Name"},
                {"local_name": "isForCompensation", "value": "false"},
            ],
        },
        {
            "key": "duplicate-name",
            "target_key": "review",
            "attributes": [{"local_name": "name", "value": "Last Wins"}],
        },
    ]
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(payload)).document
    report = validate_document(document)
    codes = {item.code for item in report.findings}
    assert "native_owned_attribute_override_denied" in codes
    assert "native_attribute_binding_duplicate" in codes
    with pytest.raises(BpmnXmlCodecError, match="owned by the typed BPMN model"):
        serialize_bpmn_document(document, layout_document(document))


def test_native_xml_corner_cases_are_validated_before_or_by_pinned_xsd():
    conditional = {
        "process": {"key": "conditional", "name": "Conditional"},
        "nodes": [
            {"key": "wait", "node_type": "bpmnStartEvent", "name": "Wait", "event_definition": "conditional"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End"},
        ],
        "flows": [{"key": "finish", "source_key": "wait", "target_key": "end"}],
        "lane_inference": {"enabled": False},
    }
    report = validate_document(BpmnProcessDocument.model_validate(conditional))
    assert "conditional_event_expression_missing" in {item.code for item in report.findings}
    conditional["nodes"][0]["event_expression"] = "approved = true"
    document = BpmnProcessDocument.model_validate(conditional)
    canonical = serialize_bpmn_document(document, layout_document(document))
    assert validate_bpmn_xml(canonical.xml).report.valid is True
    assert "<bpmn:condition>approved = true</bpmn:condition>" in canonical.xml

    parallel = refund_document()
    parallel["nodes"][2]["gateway_type"] = "parallel"
    report = validate_document(normalize_role_lanes(BpmnProcessDocument.model_validate(parallel)).document)
    assert "invalid_default_flow" in {item.code for item in report.findings}

    link = {
        "process": {"key": "link", "name": "Link"},
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Start"},
            {"key": "jump", "node_type": "bpmnIntermediateEvent", "name": "Jump", "event_definition": "link"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End"},
        ],
        "flows": [
            {"key": "to-jump", "source_key": "start", "target_key": "jump"},
            {"key": "to-end", "source_key": "jump", "target_key": "end"},
        ],
        "lane_inference": {"enabled": False},
    }
    document = BpmnProcessDocument.model_validate(link)
    canonical = serialize_bpmn_document(document, layout_document(document))
    assert validate_bpmn_xml(canonical.xml).report.valid is True
    assert "linkEventDefinition" in canonical.xml and "name=\"Jump\"" in canonical.xml

    expanded = BpmnProcessDocument.model_validate(expanded_process_modeling_document())
    canonical = serialize_bpmn_document(expanded, layout_document(expanded))
    assert '<bpmn:dataState name="verified"' in canonical.xml
    assert validate_bpmn_xml(canonical.xml).report.valid is True

    missing_message = link | {
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Start"},
            {
                "key": "wait", "node_type": "bpmnIntermediateEvent", "name": "Wait",
                "event_definition": "message", "event_reference": "undeclared-message",
            },
            {"key": "end", "node_type": "bpmnEndEvent", "name": "End"},
        ],
        "flows": [
            {"key": "to-wait", "source_key": "start", "target_key": "wait"},
            {"key": "to-end", "source_key": "wait", "target_key": "end"},
        ],
    }
    report = validate_document(BpmnProcessDocument.model_validate(missing_message))
    assert "message_event_reference_missing" in {item.code for item in report.findings}


def test_multiple_events_emit_each_concrete_definition_and_parallel_marker():
    with pytest.raises(ValueError, match="at least two concrete"):
        BpmnProcessDocument.model_validate({
            "process": {"key": "bad-multiple", "name": "Bad Multiple"},
            "nodes": [{
                "key": "wait", "node_type": "bpmnStartEvent", "name": "Wait",
                "event_definition": "multiple",
            }],
            "lane_inference": {"enabled": False},
        })

    document = BpmnProcessDocument.model_validate({
        "process": {"key": "multiple", "name": "Multiple Event"},
        "messages": [{"key": "order", "name": "Order"}],
        "nodes": [
            {
                "key": "wait", "node_type": "bpmnStartEvent", "name": "Wait for order or timeout",
                "event_definition": "parallel_multiple",
                "event_definitions": [
                    {"definition": "message", "reference": "order"},
                    {"definition": "timer", "expression": "PT5M", "timer_expression_type": "timeDuration"},
                ],
            },
            {"key": "done", "node_type": "bpmnEndEvent", "name": "Done"},
        ],
        "flows": [{"key": "finish", "source_key": "wait", "target_key": "done"}],
        "lane_inference": {"enabled": False},
    })
    assert validate_document(document).valid is True
    canonical = serialize_bpmn_document(document, layout_document(document))
    root = ElementTree.fromstring(canonical.xml)
    model_namespace = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    event = root.find(f".//{{{model_namespace}}}startEvent")
    assert event is not None and event.attrib["parallelMultiple"] == "true"
    assert len(event.findall(f"{{{model_namespace}}}messageEventDefinition")) == 1
    assert len(event.findall(f"{{{model_namespace}}}timerEventDefinition")) == 1
    assert validate_bpmn_xml(canonical.xml).report.valid is True
    assert parse_bpmn_document(canonical.xml).model_copy(update={"diagram": None}) == canonical_semantic_document(document)


def test_canonical_xml_rejects_tampered_semantic_extension():
    document = BpmnProcessDocument.model_validate(refund_document())
    normalized = normalize_role_lanes(document).document
    canonical = serialize_bpmn_document(normalized, layout_document(normalized))
    tampered = canonical.xml.replace('"name":"Customer refund"', '"name":"Changed refund"', 1)

    with pytest.raises(BpmnXmlCodecError, match="digest does not match"):
        parse_bpmn_document(tampered)

    tampered_body = canonical.xml.replace('name="Review request"', 'name="TAMPERED"', 1)
    assert validate_bpmn_xml(tampered_body).report.valid is True
    with pytest.raises(BpmnXmlCodecError, match="model/DI body does not match"):
        parse_bpmn_document(tampered_body)


def test_semantic_hash_and_document_are_independent_of_authoritative_di_geometry():
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(refund_document())).document
    layout = layout_document(document)
    first = serialize_bpmn_document(document, layout)
    moved_nodes = dict(layout.nodes)
    moved_nodes["review"] = replace(moved_nodes["review"], x=moved_nodes["review"].x + 37)
    moved = BpmnLayoutResult(
        nodes=moved_nodes,
        flows=layout.flows,
        conversation_links=layout.conversation_links,
        participants=layout.participants,
    )
    second = serialize_bpmn_document(document, moved)

    assert first.semantic_sha256 == second.semantic_sha256
    assert first.diagram_sha256 != second.diagram_sha256
    assert first.semantic_document.diagram is None
    assert second.semantic_document.diagram is None
    assert first.document.diagram is not None and second.document.diagram is not None


def test_xml_validation_requires_one_di_shape_for_each_visible_semantic_element():
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(refund_document())).document
    canonical = serialize_bpmn_document(document, layout_document(document))
    root = ElementTree.fromstring(canonical.xml)
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"
    plane = root.find(f".//{{{di_namespace}}}BPMNPlane")
    assert plane is not None
    shape_id = canonical.element_ids["shape:review"]
    review_shape = next(item for item in plane if item.attrib.get("id") == shape_id)
    plane.remove(review_shape)

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))
    assert result.report.valid is False
    assert "di_shape_missing" in {item.code for item in result.report.findings}


def test_xml_di_rejects_non_scope_plane_and_non_renderable_shape_targets():
    payload = refund_document()
    payload["messages"] = [{"key": "notice", "name": "Notice"}]
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(payload)).document
    canonical = serialize_bpmn_document(document, layout_document(document))
    root = ElementTree.fromstring(canonical.xml)
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"
    plane = root.find(f".//{{{di_namespace}}}BPMNPlane")
    shape = root.find(f".//{{{di_namespace}}}BPMNShape")
    assert plane is not None and shape is not None
    plane.set("bpmnElement", canonical.element_ids["node:review"])
    shape.set("bpmnElement", canonical.element_ids["message:notice"])

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))
    codes = {item.code for item in result.report.findings}
    assert "di_plane_semantic_kind_invalid" in codes
    assert "di_shape_semantic_kind_invalid" in codes


def test_xml_validation_rejects_dangling_native_qname_and_idref_attributes():
    payload = refund_document()
    payload["messages"] = [{"key": "notice", "name": "Refund notice"}]
    payload["nodes"].insert(4, {
        "key": "wait-notice", "node_type": "bpmnIntermediateEvent", "name": "Wait for notice",
        "role": "Customer", "event_definition": "message", "event_reference": "notice",
    })
    payload["flows"] = [
        flow for flow in payload["flows"] if flow["key"] != "issue-end"
    ] + [
        {"key": "issue-wait", "source_key": "issue", "target_key": "wait-notice"},
        {"key": "wait-end", "source_key": "wait-notice", "target_key": "end"},
    ]
    document = normalize_role_lanes(BpmnProcessDocument.model_validate(payload)).document
    canonical = serialize_bpmn_document(document, layout_document(document))
    message_id = canonical.element_ids["message:notice"]
    dangling_message = canonical.xml.replace(
        f'messageRef="{message_id}"', 'messageRef="DOES_NOT_EXIST"', 1,
    )
    result = validate_bpmn_xml(dangling_message)
    assert result.report.valid is False
    assert "xml_typed_reference_unresolved" in {item.code for item in result.report.findings}

    unresolved_supports = """<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
      id="Defs" targetNamespace="urn:local">
      <bpmn:process id="Process"><bpmn:supports>MISSING_PROCESS</bpmn:supports></bpmn:process>
    </bpmn:definitions>"""
    result = validate_bpmn_xml(unresolved_supports)
    assert result.report.valid is False
    assert "bpmn_reference_unresolved" in {item.code for item in result.report.findings}

    default_id = canonical.element_ids["flow:decline"]
    dangling_default = canonical.xml.replace(
        f'default="{default_id}"', 'default="DOES_NOT_EXIST"', 1,
    )
    result = validate_bpmn_xml(dangling_default)
    assert result.report.valid is False
    assert "xml_typed_reference_unresolved" in {item.code for item in result.report.findings}


def test_create_preflight_requires_snapshot_board_revision():
    errors = validate_bpmn_operation("create_bpmn_process_v2", {
        "board_id": "00000000-0000-0000-0000-000000000001",
        "document": refund_document(),
    })

    assert any("expected_board_revision" in message and "required" in message.lower() for message in errors)


def test_create_preflight_requires_a_distinct_primary_participant():
    missing = refund_document()
    missing["process"].pop("primary_participant_name")
    errors = validate_bpmn_operation("create_bpmn_process_v2", {
        "board_id": "00000000-0000-0000-0000-000000000001",
        "expected_board_revision": 0,
        "document": missing,
    })
    assert any("primary_participant_name" in message and "required" in message.lower() for message in errors)

    duplicate = refund_document()
    duplicate["process"]["primary_participant_name"] = " customer REFUND "
    errors = validate_bpmn_operation("create_bpmn_process_v2", {
        "board_id": "00000000-0000-0000-0000-000000000001",
        "expected_board_revision": 0,
        "document": duplicate,
    })
    assert any("not repeat the process title" in message for message in errors)


def test_provider_validation_message_preserves_actionable_edge_identities():
    message = _provider_validation_message(BpmnValidationFinding(
        code="flow_route_crossing",
        severity="error",
        message="BPMN edges cross without a shared semantic endpoint.",
        element_refs=["edge:approve", "edge:decline"],
        suggested_fix="Rejoin the branches before continuing.",
    ))

    assert "edge:approve, edge:decline" in message
    assert "Rejoin the branches before continuing." in message


def test_specialist_contract_avoids_phase_lanes_and_crossing_prone_fan_in():
    contract = bpmn_specialist_contract()

    assert "not process phases" in contract
    assert "lane_inference.enabled=false" in contract
    assert "explicit merge gateway" in contract


async def test_create_service_persists_lanes_semantics_and_elbow_routes(project_board):
    user_id, project_id, board_id = project_board
    payload = {"board_id": str(board_id), "expected_board_revision": 0, "document": refund_document()}

    async with SessionLocal() as session:
        result = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload=payload,
        )
        await session.commit()
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        ).order_by(CanvasNode.sort_order)))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        )))

    lanes = {node.payload["bpmn_semantic_key"]: node for node in nodes if node.node_type == "bpmnLane"}
    contents = {node.payload["bpmn_semantic_key"]: node for node in nodes if node.node_type not in {"bpmnContainer", "bpmnLane", "bpmnPool"}}
    assert result["pre_validation"]["valid"] is True
    assert result["post_validation"]["valid"] is True
    assert set(lanes) == {"customer", "support", "finance"}
    assert contents["review"].parent_node_id == lanes["support"].id
    assert contents["review"].payload["bpmn_lane_id"] == str(lanes["support"].id)
    assert all(edge.routing == "smoothstep" for edge in edges)
    assert all(len(edge.waypoints) <= 4 for edge in edges)
    assert all(edge.waypoints for edge in edges)
    assert all((edge.source or {}).get("port") and (edge.target or {}).get("port") for edge in edges)
    assert all((edge.source or {}).get("offset") == 0.5 for edge in edges)
    assert all((edge.target or {}).get("offset") == 0.5 for edge in edges)


async def test_bpmn_goal_completion_gate_fails_closed_and_version_binding_is_content_consistent(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        created = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={
                "board_id": str(board_id),
                "expected_board_revision": 0,
                "document": refund_document(),
            },
        )
        user = await session.get(User, user_id)
        assert user is not None
        version = await create_project_version(
            session, project_id, user, "BPMN Goal candidate", commit=False,
        )
        definition = await session.get(BpmnDefinition, UUID(created["definition_id"]))
        assert definition is not None
        definition.validated_version_id = version.id
        await session.flush()

        state = await reconstruct_version_state(session, version)
        stored = state["sections"]["bpmn_definitions"][str(definition.id)]
        assert "validated_version_id" not in stored
        assert stored["canonical_xml"] == definition.canonical_xml

        gate = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version.id,
            affected_definition_ids=[definition.id],
        )
        assert gate.allowed is False
        assert "bpmn_process_modeling_conformance_not_ready" in gate.blocker_codes
        assert "bpmn_persisted_conformance_not_ready" in gate.blocker_codes
        assert "bpmn_definition_version_link_mismatch" not in gate.blocker_codes
        assert "bpmn_current_version_content_mismatch" not in gate.blocker_codes

        definition.validation_report = {**definition.validation_report, "tampered": True}
        await session.flush()
        gate = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version.id,
            affected_definition_ids=[definition.id],
        )
        assert "bpmn_current_version_content_mismatch" in gate.blocker_codes


async def test_bpmn_goal_completion_gate_revalidates_current_canvas_and_version_state(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        created = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={
                "board_id": str(board_id),
                "expected_board_revision": 0,
                "document": refund_document(),
            },
        )
        user = await session.get(User, user_id)
        assert user is not None
        version = await create_project_version(
            session, project_id, user, "BPMN Goal canvas candidate", commit=False,
        )
        definition = await session.get(BpmnDefinition, UUID(created["definition_id"]))
        assert definition is not None
        definition.validated_version_id = version.id

        task = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.node_type == "bpmnTask",
            CanvasNode.deleted_at.is_(None),
        ).order_by(CanvasNode.id))
        board = await session.get(Board, board_id)
        assert task is not None and board is not None
        task.x = 999_999
        task.y = 999_999
        task.revision += 1
        board.revision += 1
        await session.flush()

        gate = await evaluate_bpmn_goal_completion_gate(
            session,
            project_id=project_id,
            current_version_id=version.id,
            affected_definition_ids=[definition.id],
        )
        assert gate.allowed is False
        # Draft layout findings are warnings. The independent stored-state
        # and immutable-version checks must still block this tampered canvas.
        assert "bpmn_current_canvas_validation_failed" not in gate.blocker_codes
        assert "bpmn_canvas_digest_mismatch" in gate.blocker_codes
        assert "bpmn_current_version_canvas_mismatch" in gate.blocker_codes


async def test_legacy_create_adapter_uses_one_canonical_lane_for_one_release(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        result = await apply_legacy_create_bpmn_process_adapter(
            session,
            project_id=project_id,
            user_id=user_id,
            payload={
                    "board_id": str(board_id),
                    "name": "Legacy refund",
                    "primary_participant_name": "Refund operations team",
                "nodes": [
                    {"key": "start", "node_type": "bpmnStartEvent", "label": "Request", "x": 0, "y": 0},
                    {"key": "review", "node_type": "bpmnTask", "label": "Review", "x": 260, "y": 0},
                    {"key": "end", "node_type": "bpmnEndEvent", "label": "Done", "x": 520, "y": 0},
                ],
                "edges": [
                    {"source_key": "start", "target_key": "review"},
                    {"source_key": "review", "target_key": "end"},
                ],
            },
        )
        await session.commit()
        definition = await session.get(BpmnDefinition, UUID(result["definition_id"]))

    assert result["legacy_adapter"] == {
        "operation": "create_bpmn_process",
        "translated_to": "create_bpmn_process_v2",
        "lane_policy": "single_inferred_process_lane",
        "sunset": "one_release",
    }
    assert result["post_validation"]["valid"] is True
    assert definition is not None
    document = BpmnProcessDocument.model_validate(definition.semantic_document)
    assert [(lane.name, lane.inferred) for lane in document.lanes] == [("Process", True)]
    assert {node.lane_key for node in document.nodes} == {document.lanes[0].key}
    assert validate_bpmn_xml(definition.canonical_xml).xsd_validation_performed is True


async def _seed_legacy_canvas(session, *, project_id: UUID, board_id: UUID) -> UUID:
    process_object = ModelObject(
        project_id=project_id,
        object_type="bpmnContainer",
        name="Legacy refund",
        metadata_values={},
    )
    session.add(process_object)
    await session.flush()
    process_id = uuid4()
    root = CanvasNode(
        id=process_id,
        model_object_id=process_object.id,
        board_id=board_id,
        node_type="bpmnContainer",
        x=100,
        y=100,
        width=900,
        height=480,
        style={"fill": "#09111f"},
        label={"text": "Legacy refund", "anchor": "header"},
        payload={"bpmn_process_container_id": str(process_id)},
        sort_order=0,
    )
    session.add(root)
    content: list[CanvasNode] = []
    for order, (node_type, name, x) in enumerate((
        ("bpmnStartEvent", "Request", 180),
        ("bpmnTask", "Review", 390),
        ("bpmnEndEvent", "Done", 650),
    ), start=1):
        model_object = ModelObject(
            project_id=project_id,
            object_type=node_type,
            name=name,
            metadata_values={"bpmn_task_type": "task"} if node_type == "bpmnTask" else {},
        )
        session.add(model_object)
        await session.flush()
        node = CanvasNode(
            model_object_id=model_object.id,
            board_id=board_id,
            node_type=node_type,
            x=x,
            y=260,
            width=160 if node_type == "bpmnTask" else 64,
            height=90 if node_type == "bpmnTask" else 64,
            style={"stroke": "#2647ff"},
            label={"text": name, "anchor": "inside"},
            parent_node_id=process_id,
            payload={
                "bpmn_process_container_id": str(process_id),
                **({"bpmn_task_type": "task"} if node_type == "bpmnTask" else {}),
            },
            sort_order=order,
        )
        session.add(node)
        content.append(node)
    await session.flush()
    for order, (source, target) in enumerate(zip(content, content[1:], strict=False)):
        session.add(CanvasEdge(
            board_id=board_id,
            source_node_id=source.id,
            target_node_id=target.id,
            source={},
            target={},
            waypoints=[],
            routing="curved",
            style={"stroke": "#2647ff", "bpmnFlow": True},
            directed=True,
            sort_order=order,
        ))
    board = await session.get(Board, board_id)
    assert board is not None
    board.revision = 1
    await session.flush()
    return process_id


def _canvas_fingerprint(nodes: list[CanvasNode], edges: list[CanvasEdge]) -> str:
    payload = {
        "nodes": [{
            "id": str(node.id), "type": node.node_type, "x": node.x, "y": node.y,
            "width": node.width, "height": node.height,
            "parent": str(node.parent_node_id) if node.parent_node_id else None,
            "payload": node.payload,
        } for node in nodes],
        "edges": [{
            "id": str(edge.id), "source": str(edge.source_node_id), "target": str(edge.target_node_id),
            "sourcePort": edge.source, "targetPort": edge.target, "waypoints": edge.waypoints,
            "routing": edge.routing, "style": edge.style,
        } for edge in edges],
    }
    return json.dumps(payload, sort_keys=True)


async def test_backfill_is_idempotent_preserves_canvas_and_marks_legacy_routes_for_repair(project_board):
    _user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        process_id = await _seed_legacy_canvas(session, project_id=project_id, board_id=board_id)
        await session.commit()
        before_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        ).order_by(CanvasNode.sort_order, CanvasNode.id)))
        before_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        ).order_by(CanvasEdge.sort_order, CanvasEdge.id)))
        before = _canvas_fingerprint(before_nodes, before_edges)

        first = await backfill_bpmn_definitions(session, project_id=project_id)
        await session.commit()
        second = await backfill_bpmn_definitions(session, project_id=project_id)
        await session.commit()
        definitions = list(await session.scalars(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
        )))
        after_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.deleted_at.is_(None),
        ).order_by(CanvasNode.sort_order, CanvasNode.id)))
        after_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.deleted_at.is_(None),
        ).order_by(CanvasEdge.sort_order, CanvasEdge.id)))

    assert first.scanned == first.created == first.repair_required == 1
    assert first.items[0].process_id == process_id
    assert {
        "flow_port_missing", "flow_waypoints_missing", "flow_kind_persistence_mismatch",
    }.issubset(set(first.items[0].repair_codes))
    assert second.scanned == second.repair_required == 1
    assert second.created == 0
    assert len(definitions) == 1
    assert definitions[0].semantic_document["lanes"] == []
    assert definitions[0].validation_report["rollout"]["canvas_preserved"] is True
    assert definitions[0].validation_report["rollout"]["status"] == "repair_required"
    assert _canvas_fingerprint(after_nodes, after_edges) == before


async def test_backfill_flushes_without_committing_caller_transaction(project_board):
    _user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        await _seed_legacy_canvas(session, project_id=project_id, board_id=board_id)
        await session.commit()
        result = await backfill_bpmn_definitions(session, project_id=project_id)
        assert result.created == 1
        assert len(list(await session.scalars(select(BpmnDefinition)))) == 1
        await session.rollback()

    async with SessionLocal() as session:
        assert list(await session.scalars(select(BpmnDefinition))) == []


async def test_create_service_persists_canonical_definition_and_conversation_canvas(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        result = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={
                "board_id": str(board_id),
                "expected_board_revision": 0,
                "document": expanded_process_modeling_document(),
            },
        )
        await session.commit()
        definition = await session.get(BpmnDefinition, UUID(result["definition_id"]))
        conversation = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.node_type == "bpmnConversation",
            CanvasNode.deleted_at.is_(None),
        ))
        conversation_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id,
            CanvasEdge.style["bpmnFlowKind"].as_string() == "conversation_link",
            CanvasEdge.deleted_at.is_(None),
        )))

    assert definition is not None
    assert definition.revision == 1
    assert definition.semantic_document["process"]["key"] == "fulfilment"
    assert parse_bpmn_document(definition.canonical_xml).process.key == "fulfilment"
    assert definition.validation_report["xml_validation"]["valid"] is True
    assert definition.validation_report["xsd_validation"]["performed"] is True
    assert definition.validation_report["xsd_validation"]["validator"].startswith("omg-bpmn-2.0.2-dtc-10-05-04:")
    assert definition.validation_report["di_validation"]["passed"] is True
    assert definition.validation_report["di_validation"]["shape_count"] > 0
    assert definition.validation_report["semantic_round_trip"] == {
        "passed": True,
        "semantic_sha256": result["semantic_sha256"],
        "parsed_sha256": result["semantic_sha256"],
    }
    assert result["xml_validation"]["valid"] is True
    assert conversation is not None
    assert len(conversation_edges) == 2
    assert all(edge.routing == "smoothstep" and edge.waypoints for edge in conversation_edges)
    assert all({"port", "x", "y"}.issubset(edge.source) for edge in conversation_edges)
    assert all({"port", "x", "y"}.issubset(edge.target) for edge in conversation_edges)


async def test_patch_service_repairs_graph_atomically_and_keeps_semantic_keys(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        created = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={"board_id": str(board_id), "expected_board_revision": 0, "document": refund_document()},
        )
        await session.commit()
        patched = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="patch_bpmn_process",
            payload={
                "board_id": str(board_id),
                "process_id": created["process_id"],
                "expected_board_revision": 1,
                "upsert_nodes": [
                    {"key": "notify", "node_type": "bpmnTask", "name": "Send confirmation", "role": "Support", "task_type": "serviceTask"},
                ],
                "upsert_flows": [
                    {"key": "issue-notify", "source_key": "issue", "target_key": "notify"},
                    {"key": "notify-end", "source_key": "notify", "target_key": "end"},
                ],
                "remove": {"flow_keys": ["issue-end"]},
            },
        )
        await session.commit()
        notify = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == board_id,
            CanvasNode.payload["bpmn_semantic_key"].as_string() == "notify",
            CanvasNode.deleted_at.is_(None),
        ))
        definition = await session.get(BpmnDefinition, UUID(patched["definition_id"]))

    assert patched["board_revision"] == 2
    assert patched["post_validation"]["valid"] is True
    assert notify is not None
    assert notify.payload["bpmn_lane_id"]
    assert definition is not None
    assert definition.revision == 2
    assert any(node.key == "notify" for node in parse_bpmn_document(definition.canonical_xml).nodes)


async def test_invalid_patch_does_not_advance_board_revision(project_board):
    user_id, project_id, board_id = project_board
    async with SessionLocal() as session:
        created = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={"board_id": str(board_id), "expected_board_revision": 0, "document": collaboration_document()},
        )
        await session.commit()
        with pytest.raises(BpmnDomainError) as error:
            await apply_bpmn_operation(
                session,
                project_id=project_id,
                user_id=user_id,
                operation="patch_bpmn_process",
                payload={
                    "board_id": str(board_id),
                    "process_id": created["process_id"],
                    "expected_board_revision": 1,
                    "upsert_flows": [{"key": "order-message", "source_key": "send", "target_key": "receive", "flow_kind": "sequence"}],
                },
            )
        board = await session.get(Board, board_id)
        definition = await session.get(BpmnDefinition, UUID(created["definition_id"]))

    assert error.value.code == "bpmn_pre_validation_failed"
    assert board.revision == 1
    assert definition is not None and definition.revision == 1


async def test_preflight_saves_diagonal_draft_with_reviewable_warning(project_board):
    user_id, project_id, board_id = project_board
    document = refund_document()
    document["flows"][0]["source_port"] = "right"
    document["flows"][0]["target_port"] = "left"
    document["flows"][0]["waypoints"] = [{"x": 1, "y": 2}, {"x": 20, "y": 30}]
    preflight_errors = validate_bpmn_operation("create_bpmn_process_v2", {
        "board_id": str(board_id),
        "expected_board_revision": 0,
        "document": document,
    })
    assert preflight_errors == []
    async with SessionLocal() as session:
        result = await apply_bpmn_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_bpmn_process_v2",
            payload={"board_id": str(board_id), "expected_board_revision": 0, "document": document},
        )
        nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == board_id)))
        definitions = list(await session.scalars(select(BpmnDefinition).where(BpmnDefinition.project_id == project_id)))
        board = await session.get(Board, board_id)
        findings = [finding for phase in ("pre_validation", "post_validation", "xml_validation") for finding in result[phase]["findings"]]
        assert any(f["severity"] == "warning" and "orthogonal" in f["code"] for f in findings)
        assert nodes and len(definitions) == 1
        assert board.revision == 1


def test_stable_operation_preflight_rejects_cross_participant_sequence():
    document = collaboration_document()
    document["flows"][0]["flow_kind"] = "sequence"
    errors = validate_bpmn_operation("create_bpmn_process_v2", {
        "board_id": "00000000-0000-0000-0000-000000000001",
        "expected_board_revision": 0,
        "document": document,
    })
    assert any("crosses participant boundaries" in message for message in errors)


def test_xml_di_validator_runs_pinned_offline_omg_schema_set():
    xml = """<?xml version="1.0"?>
    <bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
      xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
      xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
      xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Defs" targetNamespace="https://example.test/bpmn">
      <bpmn:collaboration id="Collab"><bpmn:participant id="Participant" processRef="Process" /></bpmn:collaboration>
      <bpmn:process id="Process"><bpmn:startEvent id="Start"/><bpmn:endEvent id="End"/><bpmn:sequenceFlow id="Flow" sourceRef="Start" targetRef="End"/></bpmn:process>
      <bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="Collab">
        <bpmndi:BPMNShape id="Shape_Participant" bpmnElement="Participant" isHorizontal="true"><dc:Bounds x="-40" y="-40" width="320" height="120"/></bpmndi:BPMNShape>
        <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start"><dc:Bounds x="0" y="0" width="36" height="36"/></bpmndi:BPMNShape>
        <bpmndi:BPMNShape id="Shape_End" bpmnElement="End"><dc:Bounds x="200" y="0" width="36" height="36"/></bpmndi:BPMNShape>
        <bpmndi:BPMNEdge id="Edge" bpmnElement="Flow"><di:waypoint x="36" y="18"/><di:waypoint x="200" y="18"/></bpmndi:BPMNEdge>
      </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
    </bpmn:definitions>"""
    result = validate_bpmn_xml(xml)

    assert result.report.valid is True
    assert result.xsd_validation_performed is True
    assert result.xsd_validator.startswith("omg-bpmn-2.0.2-dtc-10-05-04:")
    assert result.report.findings == []


def test_official_omg_schema_bundle_matches_pinned_checksums():
    assert verify_pinned_schema_bundle() == "69ad0e70b82a2ae1481ccb4b8448834bc9be43c4ec3c62fb09d48538864e0a87"


def test_normative_xsd_failure_is_a_blocking_validation_finding():
    xml = """<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" id="Defs">
      <bpmn:process id="Process"/>
    </bpmn:definitions>"""
    result = validate_bpmn_xml(xml)

    assert result.xsd_validation_performed is True
    assert result.report.valid is False
    assert "normative_xsd_validation_failed" in {finding.code for finding in result.report.findings}


def test_xml_validator_checks_conversation_participant_references():
    xml = """<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" id="Defs">
      <bpmn:collaboration id="Collab">
        <bpmn:participant id="Buyer" processRef="Process"/>
        <bpmn:conversation id="Conversation" name="Order"/>
      </bpmn:collaboration>
      <bpmn:process id="Process"/>
    </bpmn:definitions>"""
    result = validate_bpmn_xml(xml)

    assert result.report.valid is False
    assert "conversation_participant_refs_invalid" in {finding.code for finding in result.report.findings}


def test_supported_matrix_is_honest_about_conformance_and_planned_elements():
    assert BPMN_PROCESS_MODELING_PROFILE.formal_conformance_claimed is False
    assert any(item.element.startswith("Sub-process") and item.support == "supported_with_constraints" for item in SUPPORTED_ELEMENT_MATRIX)
    assert any(item.element.startswith("Conversation") and item.support == "supported_with_constraints" for item in SUPPORTED_ELEMENT_MATRIX)
    assert any(item.element.startswith("Choreography") and item.support == "unsupported" for item in SUPPORTED_ELEMENT_MATRIX)
    status = process_modeling_conformance_status()
    assert status["ready"] is False
    assert "conversation_package_incomplete" in status["gap_codes"]


def test_conversation_semantics_are_typed_and_reference_validated():
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "buyer", "name": "Buyer conversation"},
        "pools": [{"key": "seller", "name": "Seller"}],
        "messages": [{"key": "order-message", "name": "Order"}],
        "correlations": [{"key": "order-id", "name": "Order ID"}],
        "conversations": [{
            "key": "order-conversation",
            "name": "Order negotiation",
            "participant_keys": ["buyer", "seller"],
            "correlation_keys": ["order-id"],
        }],
        "conversation_links": [
            {"key": "buyer-link", "conversation_key": "order-conversation", "participant_key": "buyer"},
            {"key": "seller-link", "conversation_key": "order-conversation", "participant_key": "seller"},
        ],
    })
    report = validate_document(document)

    assert report.valid is True
    assert report.process_modeling_conformance_ready is False
    assert {finding.code for finding in report.findings if finding.severity == "error"} == set()

    semantic_only_participants = document.model_copy(
        update={"conversation_links": []},
    )
    assert validate_document(semantic_only_participants).valid is True

    undeclared_visual_link = document.model_copy(
        update={
            "conversations": [
                document.conversations[0].model_copy(
                    update={"participant_keys": ["buyer"]},
                ),
            ],
        },
    )
    assert "conversation_link_set_mismatch" in {
        finding.code
        for finding in validate_document(undeclared_visual_link).findings
        if finding.severity == "error"
    }

    optional_call_target = document.model_copy(
        update={
            "conversations": [
                document.conversations[0].model_copy(
                    update={
                        "conversation_type": "callConversation",
                        "called_collaboration_ref": None,
                    },
                ),
            ],
        },
    )
    assert validate_document(optional_call_target).valid is True

    repeated_participant_ref = document.model_copy(
        update={
            "conversations": [
                document.conversations[0].model_copy(
                    update={"participant_keys": ["buyer", "seller", "buyer"]},
                ),
            ],
        },
    )
    assert validate_document(repeated_participant_ref).valid is True

    outer = document.conversations[0].model_copy(
        update={
            "key": "outer-conversation",
            "conversation_type": "subConversation",
        },
    )
    inner = document.conversations[0].model_copy(
        update={
            "key": "inner-conversation",
            "parent_subconversation_key": "outer-conversation",
        },
    )
    nested = document.model_copy(update={
        "conversations": [outer, inner],
        "conversation_links": [],
    })
    assert validate_document(nested).valid is True
    canonical = serialize_bpmn_document(nested, layout_document(nested))
    root = ElementTree.fromstring(canonical.xml)
    model_namespace = "http://www.omg.org/spec/BPMN/20100524/MODEL"
    outer_element = root.find(f".//{{{model_namespace}}}subConversation")
    assert outer_element is not None
    inner_element = outer_element.find(f"{{{model_namespace}}}conversation")
    assert inner_element is not None

    missing_parent = nested.model_copy(update={
        "conversations": [
            outer,
            inner.model_copy(update={"parent_subconversation_key": "missing"}),
        ],
    })
    assert "conversation_parent_missing" in {
        item.code for item in validate_document(missing_parent).findings
    }
    wrong_parent = nested.model_copy(update={
        "conversations": [
            outer.model_copy(update={"conversation_type": "conversation"}),
            inner,
        ],
    })
    assert "conversation_parent_type_invalid" in {
        item.code for item in validate_document(wrong_parent).findings
    }
    cycle = nested.model_copy(update={
        "conversations": [
            outer.model_copy(update={"parent_subconversation_key": "inner-conversation"}),
            inner,
        ],
    })
    assert "conversation_parent_cycle" in {
        item.code for item in validate_document(cycle).findings
    }


def test_specialist_contract_is_compact_and_covers_both_operations():
    contract = bpmn_specialist_contract()
    assert "create_bpmn_process_v2" in contract
    assert "patch_bpmn_process" in contract
    assert "Sequence flow must remain within one participant" in contract
    assert "process is the implicit primary white-box participant" in contract
    assert "smoothstep" in contract
    assert len(contract) < 3_500
