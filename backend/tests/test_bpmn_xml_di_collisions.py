from __future__ import annotations

import pytest

from app.bpmn.xml_validation import validate_bpmn_xml


DEFINITIONS_OPEN = """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions
    xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
    xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
    xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
    xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
    targetNamespace="https://costruct.app/test/xml-di-collisions">
"""


def _codes(xml: str) -> set[str]:
    result = validate_bpmn_xml(xml)
    assert result.xsd_validation_performed is True
    codes = {finding.code for finding in result.report.findings}
    assert "normative_xsd_validation_failed" not in codes
    return codes


def _peer_shape_xml(*, second_kind: str, second_x: int) -> str:
    second_element = (
        '<bpmn:textAnnotation id="second"><bpmn:text>Review note</bpmn:text></bpmn:textAnnotation>'
        if second_kind == "textAnnotation"
        else '<bpmn:task id="second"/>'
    )
    return f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="first"/>
    {second_element}
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_first" bpmnElement="first">
        <dc:Bounds x="0" y="0" width="100" height="80"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_second" bpmnElement="second">
        <dc:Bounds x="{second_x}" y="20" width="100" height="80"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


@pytest.mark.parametrize("second_kind", ["task", "textAnnotation"])
def test_peer_flow_node_and_artifact_shape_overlap_is_rejected(second_kind: str) -> None:
    clean_codes = _codes(_peer_shape_xml(second_kind=second_kind, second_x=100))
    assert "di_shape_overlap" not in clean_codes

    codes = _codes(_peer_shape_xml(second_kind=second_kind, second_x=60))
    assert "di_shape_overlap" in codes

    # DI DiagramElement IDs are optional in the normative schema; collision
    # checks key geometry by the semantic bpmnElement rather than requiring
    # vendor-generated shape IDs.
    idless_codes = _codes(
        _peer_shape_xml(second_kind=second_kind, second_x=60)
        .replace(' id="shape_first"', "")
        .replace(' id="shape_second"', "")
    )
    assert "di_shape_overlap" in idless_codes


def test_expanded_container_child_and_valid_boundary_attachment_are_not_peer_overlaps() -> None:
    subprocess_xml = f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:subProcess id="container">
      <bpmn:task id="child"/>
    </bpmn:subProcess>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_container" bpmnElement="container" isExpanded="true">
        <dc:Bounds x="0" y="0" width="300" height="220"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_child" bpmnElement="child">
        <dc:Bounds x="80" y="90" width="100" height="80"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""
    assert "di_shape_overlap" not in _codes(subprocess_xml)

    boundary_xml = f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="activity"/>
    <bpmn:boundaryEvent id="boundary" attachedToRef="activity"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_activity" bpmnElement="activity">
        <dc:Bounds x="0" y="0" width="100" height="80"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_boundary" bpmnElement="boundary">
        <dc:Bounds x="82" y="22" width="36" height="36"/>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""
    boundary_codes = _codes(boundary_xml)
    assert "di_boundary_event_not_on_perimeter" not in boundary_codes
    assert "di_boundary_event_overlap_invalid" not in boundary_codes
    assert "di_shape_overlap" not in boundary_codes


def _crossing_edges_xml(*, crossing: bool) -> str:
    vertical_x = 180 if crossing else 450
    route_x = vertical_x + 30
    return f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="left"/>
    <bpmn:task id="right"/>
    <bpmn:task id="top"/>
    <bpmn:task id="bottom"/>
    <bpmn:sequenceFlow id="horizontal" sourceRef="left" targetRef="right"/>
    <bpmn:sequenceFlow id="vertical" sourceRef="top" targetRef="bottom"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_left" bpmnElement="left">
        <dc:Bounds x="0" y="80" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_right" bpmnElement="right">
        <dc:Bounds x="320" y="80" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_top" bpmnElement="top">
        <dc:Bounds x="{vertical_x}" y="0" width="60" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_bottom" bpmnElement="bottom">
        <dc:Bounds x="{vertical_x}" y="180" width="60" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="edge_horizontal" bpmnElement="horizontal">
        <di:waypoint x="80" y="110"/>
        <di:waypoint x="320" y="110"/>
      </bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="edge_vertical" bpmnElement="vertical">
        <di:waypoint x="{route_x}" y="60"/>
        <di:waypoint x="{route_x}" y="180"/>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def test_unrelated_edge_crossing_is_rejected_plane_locally() -> None:
    clean_codes = _codes(_crossing_edges_xml(crossing=False))
    assert "di_edge_route_crossing" not in clean_codes

    codes = _codes(_crossing_edges_xml(crossing=True))
    assert "di_edge_route_crossing" in codes


def _shared_endpoint_stub_xml(*, stub_length: int) -> str:
    branch_x = 80 + stub_length
    target_x = branch_x - 40
    return f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="source"/>
    <bpmn:task id="upper"/>
    <bpmn:task id="lower"/>
    <bpmn:sequenceFlow id="to_upper" sourceRef="source" targetRef="upper"/>
    <bpmn:sequenceFlow id="to_lower" sourceRef="source" targetRef="lower"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_source" bpmnElement="source">
        <dc:Bounds x="0" y="100" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_upper" bpmnElement="upper">
        <dc:Bounds x="{target_x}" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_lower" bpmnElement="lower">
        <dc:Bounds x="{target_x}" y="200" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="edge_upper" bpmnElement="to_upper">
        <di:waypoint x="80" y="130"/>
        <di:waypoint x="{branch_x}" y="130"/>
        <di:waypoint x="{branch_x}" y="60"/>
      </bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="edge_lower" bpmnElement="to_lower">
        <di:waypoint x="80" y="130"/>
        <di:waypoint x="{branch_x}" y="130"/>
        <di:waypoint x="{branch_x}" y="200"/>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def test_only_short_common_stub_at_coincident_shared_semantic_endpoint_is_allowed() -> None:
    short_codes = _codes(_shared_endpoint_stub_xml(stub_length=24))
    assert "di_edge_route_overlap" not in short_codes
    assert "di_edge_route_crossing" not in short_codes

    long_codes = _codes(_shared_endpoint_stub_xml(stub_length=40))
    assert "di_edge_route_overlap" in long_codes


def _unrelated_edge_overlap_xml() -> str:
    return f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="left"/>
    <bpmn:task id="right"/>
    <bpmn:task id="upper_left"/>
    <bpmn:task id="upper_right"/>
    <bpmn:sequenceFlow id="straight" sourceRef="left" targetRef="right"/>
    <bpmn:sequenceFlow id="detour" sourceRef="upper_left" targetRef="upper_right"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_left" bpmnElement="left">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_right" bpmnElement="right">
        <dc:Bounds x="320" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_upper_left" bpmnElement="upper_left">
        <dc:Bounds x="80" y="-100" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_upper_right" bpmnElement="upper_right">
        <dc:Bounds x="160" y="-100" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="edge_straight" bpmnElement="straight">
        <di:waypoint x="80" y="30"/>
        <di:waypoint x="320" y="30"/>
      </bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="edge_detour" bpmnElement="detour">
        <di:waypoint x="120" y="-40"/>
        <di:waypoint x="120" y="30"/>
        <di:waypoint x="200" y="30"/>
        <di:waypoint x="200" y="-40"/>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def test_unrelated_edges_cannot_share_an_interior_route_segment() -> None:
    codes = _codes(_unrelated_edge_overlap_xml())
    assert "di_edge_route_overlap" in codes


def _edge_label_xml(*, label_y: int) -> str:
    return f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="left"/>
    <bpmn:task id="right"/>
    <bpmn:sequenceFlow id="flow" sourceRef="left" targetRef="right"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_left" bpmnElement="left">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_right" bpmnElement="right">
        <dc:Bounds x="320" y="0" width="80" height="60"/>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="edge" bpmnElement="flow">
        <di:waypoint x="80" y="30"/>
        <di:waypoint x="320" y="30"/>
        <bpmndi:BPMNLabel id="label_flow">
          <dc:Bounds x="160" y="{label_y}" width="80" height="20"/>
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def test_edges_treat_even_their_own_explicit_label_bounds_as_obstacles() -> None:
    clean_codes = _codes(_edge_label_xml(label_y=70))
    assert "di_edge_intersects_label" not in clean_codes

    codes = _codes(_edge_label_xml(label_y=20))
    assert "di_edge_intersects_label" in codes


def _shape_labels_xml(*, first_label: tuple[int, int], second_label: tuple[int, int]) -> str:
    return f"""{DEFINITIONS_OPEN}
  <bpmn:process id="process" isExecutable="false">
    <bpmn:task id="first"/>
    <bpmn:task id="second"/>
  </bpmn:process>
  <bpmndi:BPMNDiagram id="diagram">
    <bpmndi:BPMNPlane id="plane" bpmnElement="process">
      <bpmndi:BPMNShape id="shape_first" bpmnElement="first">
        <dc:Bounds x="0" y="0" width="80" height="60"/>
        <bpmndi:BPMNLabel id="label_first">
          <dc:Bounds x="{first_label[0]}" y="{first_label[1]}" width="60" height="20"/>
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="shape_second" bpmnElement="second">
        <dc:Bounds x="200" y="0" width="80" height="60"/>
        <bpmndi:BPMNLabel id="label_second">
          <dc:Bounds x="{second_label[0]}" y="{second_label[1]}" width="60" height="20"/>
        </bpmndi:BPMNLabel>
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>"""


def test_labels_collide_with_non_owner_shapes_and_other_labels() -> None:
    own_shape_codes = _codes(_shape_labels_xml(first_label=(10, 10), second_label=(210, 10)))
    assert "di_shape_intersects_label" not in own_shape_codes
    assert "di_label_overlap" not in own_shape_codes

    node_collision_codes = _codes(_shape_labels_xml(first_label=(10, 10), second_label=(10, 20)))
    assert "di_shape_intersects_label" in node_collision_codes

    label_collision_codes = _codes(_shape_labels_xml(first_label=(100, 100), second_label=(120, 100)))
    assert "di_label_overlap" in label_collision_codes
