from __future__ import annotations

from dataclasses import replace
from xml.etree import ElementTree

import pytest

from app.bpmn.layout import layout_document
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.validator import CanvasNodeSnapshot, validate_canvas_state
from app.bpmn.xml_codec import serialize_bpmn_document
from app.bpmn.xml_validation import validate_bpmn_xml


BPMN_DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
OMG_DC_NS = "http://www.omg.org/spec/DD/20100524/DC"


def _geometry_document() -> BpmnProcessDocument:
    return BpmnProcessDocument.model_validate({
        "process": {"key": "geometry", "name": "Geometry integrity"},
        "pools": [{"key": "supplier", "name": "Supplier"}],
        "lanes": [
            {"key": "outer", "name": "Operations", "order": 0},
            {"key": "nested", "name": "Review", "parent_lane_key": "outer", "order": 0},
            {"key": "supplier-lane", "name": "Supplier work", "pool_key": "supplier", "order": 0},
            {"key": "sub-lane", "name": "Subprocess work", "owner_subprocess_key": "checks", "order": 0},
        ],
        "nodes": [
            {"key": "work", "node_type": "bpmnTask", "name": "Work", "lane_key": "nested"},
            {
                "key": "boundary", "node_type": "bpmnBoundaryEvent", "name": "Timeout",
                "lane_key": "nested", "attached_to_key": "work", "event_definition": "timer",
                "event_expression": "PT1H",
            },
            {"key": "checks", "node_type": "bpmnSubProcess", "name": "Checks", "lane_key": "nested"},
            {
                "key": "check", "node_type": "bpmnTask", "name": "Check",
                "lane_key": "sub-lane", "parent_subprocess_key": "checks",
            },
            {
                "key": "supply", "node_type": "bpmnTask", "name": "Supply",
                "lane_key": "supplier-lane", "pool_key": "supplier",
            },
        ],
        "lane_inference": {"enabled": False},
    })


def _canonical_state():
    document = _geometry_document()
    layout = layout_document(document)
    canonical = serialize_bpmn_document(document, layout)
    root = ElementTree.fromstring(canonical.xml)
    return document, layout, canonical, root


def _bounds(root: ElementTree.Element, canonical, key: str) -> ElementTree.Element:
    shape_id = canonical.element_ids[f"shape:{key}"]
    shape = next(
        item
        for item in root.findall(f".//{{{BPMN_DI_NS}}}BPMNShape")
        if item.attrib.get("id") == shape_id
    )
    result = shape.find(f"{{{OMG_DC_NS}}}Bounds")
    assert result is not None
    return result


def _codes(result) -> set[str]:
    return {finding.code for finding in result.report.findings}


def _assert_xsd_green(result) -> None:
    assert result.xsd_validation_performed is True
    assert "normative_xsd_validation_failed" not in _codes(result)


def _canvas_nodes(document: BpmnProcessDocument) -> dict[str, CanvasNodeSnapshot]:
    layout = layout_document(document)
    node_types = {node.key: node.node_type for node in document.nodes}
    pool_keys = {pool.key for pool in document.pools}
    return {
        key: CanvasNodeSnapshot(
            id=key,
            semantic_key=key,
            node_type=(
                "bpmnContainer"
                if key == document.process.key
                else "bpmnPool"
                if key in pool_keys
                else node_types.get(key, "bpmnLane")
            ),
            parent_id=geometry.parent_key,
            process_id=document.process.key,
            lane_id=geometry.lane_key,
            x=geometry.x,
            y=geometry.y,
            width=geometry.width,
            height=geometry.height,
        )
        for key, geometry in layout.nodes.items()
    }


def test_canonical_boundary_and_lane_clearances_pass_xml_di_and_canvas_validation():
    document, _, canonical, _ = _canonical_state()
    xml_result = validate_bpmn_xml(canonical.xml)
    canvas_result = validate_canvas_state(
        document,
        process_id=document.process.key,
        nodes=_canvas_nodes(document),
        edges={},
    )

    _assert_xsd_green(xml_result)
    assert xml_result.report.valid is True, [item.model_dump() for item in xml_result.report.findings]
    assert canvas_result.valid is True, [item.model_dump() for item in canvas_result.findings]


@pytest.mark.parametrize(
    ("placement", "expected_codes"),
    [
        ("inside", {"di_boundary_event_not_on_perimeter", "di_boundary_event_overlap_invalid"}),
        ("detached", {"di_boundary_event_detached", "di_boundary_event_not_on_perimeter"}),
        ("mostly_outside", {"di_boundary_event_not_on_perimeter", "di_boundary_event_overlap_invalid"}),
    ],
)
def test_xml_di_rejects_invalid_boundary_event_attachment_geometry(placement: str, expected_codes: set[str]):
    _, _, canonical, root = _canonical_state()
    activity = _bounds(root, canonical, "work")
    boundary = _bounds(root, canonical, "boundary")
    activity_x = float(activity.attrib["x"])
    activity_y = float(activity.attrib["y"])
    activity_width = float(activity.attrib["width"])

    if placement == "inside":
        boundary.set("x", str(activity_x + 30.0))
        boundary.set("y", str(activity_y + 20.0))
    elif placement == "detached":
        boundary.set("x", str(activity_x + activity_width + 30.0))
        boundary.set("y", str(activity_y + 20.0))
    else:
        boundary.set("x", str(activity_x + activity_width - 3.0))
        boundary.set("y", str(activity_y + 20.0))

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))

    _assert_xsd_green(result)
    assert expected_codes <= _codes(result)


@pytest.mark.parametrize(
    ("placement", "expected_codes"),
    [
        ("inside", {"boundary_event_not_on_perimeter", "boundary_event_overlap_invalid"}),
        ("detached", {"boundary_event_detached", "boundary_event_not_on_perimeter"}),
        ("mostly_outside", {"boundary_event_not_on_perimeter", "boundary_event_overlap_invalid"}),
    ],
)
def test_canvas_rejects_invalid_boundary_event_attachment_geometry(placement: str, expected_codes: set[str]):
    document = _geometry_document()
    nodes = _canvas_nodes(document)
    activity = nodes["work"]
    boundary = nodes["boundary"]
    if placement == "inside":
        nodes["boundary"] = replace(boundary, x=activity.x + 30.0, y=activity.y + 20.0)
    elif placement == "detached":
        nodes["boundary"] = replace(boundary, x=activity.x + activity.width + 30.0, y=activity.y + 20.0)
    else:
        nodes["boundary"] = replace(boundary, x=activity.x + activity.width - 3.0, y=activity.y + 20.0)

    report = validate_canvas_state(
        document,
        process_id=document.process.key,
        nodes=nodes,
        edges={},
    )

    assert expected_codes <= {finding.code for finding in report.findings}


@pytest.mark.parametrize(
    ("lane_key", "container_key", "axis", "offset", "expected_code"),
    [
        ("outer", "geometry", "y", 12.0, "di_lane_header_clearance_invalid"),
        ("supplier-lane", "supplier", "y", 12.0, "di_lane_header_clearance_invalid"),
        ("nested", "outer", "x", 0.0, "di_nested_lane_inset_invalid"),
        ("sub-lane", "checks", "y", 12.0, "di_subprocess_lane_clearance_invalid"),
    ],
)
def test_xml_di_rejects_lane_label_and_container_clearance_encroachment(
    lane_key: str,
    container_key: str,
    axis: str,
    offset: float,
    expected_code: str,
):
    _, _, canonical, root = _canonical_state()
    lane = _bounds(root, canonical, lane_key)
    container = _bounds(root, canonical, container_key)
    lane.set(axis, str(float(container.attrib[axis]) + offset))
    if axis == "x":
        lane.set("width", container.attrib["width"])

    result = validate_bpmn_xml(ElementTree.tostring(root, encoding="unicode"))

    _assert_xsd_green(result)
    assert expected_code in _codes(result)


@pytest.mark.parametrize(
    ("lane_key", "container_key", "axis", "offset", "expected_code"),
    [
        ("outer", "geometry", "y", 12.0, "lane_header_clearance_invalid"),
        ("supplier-lane", "supplier", "y", 12.0, "lane_header_clearance_invalid"),
        ("nested", "outer", "x", 0.0, "nested_lane_inset_invalid"),
        ("sub-lane", "checks", "y", 12.0, "subprocess_lane_clearance_invalid"),
    ],
)
def test_canvas_rejects_lane_label_and_container_clearance_encroachment(
    lane_key: str,
    container_key: str,
    axis: str,
    offset: float,
    expected_code: str,
):
    document = _geometry_document()
    nodes = _canvas_nodes(document)
    lane = nodes[lane_key]
    container = nodes[container_key]
    if axis == "x":
        nodes[lane_key] = replace(lane, x=container.x + offset, width=container.width)
    else:
        nodes[lane_key] = replace(lane, y=container.y + offset)

    report = validate_canvas_state(
        document,
        process_id=document.process.key,
        nodes=nodes,
        edges={},
    )

    assert expected_code in {finding.code for finding in report.findings}
